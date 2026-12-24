"""What the live tracker said the last time Claude read it.

The live tracker is a spreadsheet only Claude's connector can reach. A hook
saves each answer the connector gives, word for word, so every comparison and
every number comes from the sheet and never from a retyped copy.

Cells are kept for one revision of the sheet. A read of a newer revision, or
an edit, drops everything older.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from jobsearch import submit_lock
from jobsearch.errors import JobsearchError
from jobsearch.files import write_atomic
from jobsearch.workspace import Workspace

FRESH_FOR = timedelta(minutes=5)
EXPIRED = "expired"
REGISTRY = "trackers.json"
# A result too long for the conversation is saved to a file, and only this is left.
_SAVED = re.compile(r"saved to (/\S.*?/tool-results/[\w.-]+?\.(?:txt|json))")
_RANGE = re.compile(r"^([A-Z]+)(\d+)(?::([A-Z]+)(\d+))?$")


class LiveError(JobsearchError):
    pass


def column_number(letters: str) -> int:
    number = 0
    for letter in letters:
        number = number * 26 + ord(letter) - 64
    return number


def column_letters(number: int) -> str:
    letters = ""
    while number:
        number, rest = divmod(number - 1, 26)
        letters = chr(65 + rest) + letters
    return letters


def parse_range(text: str) -> tuple[int, int, int, int]:
    """`B2:D9` as (first row, last row, first column, last column)."""
    match = _RANGE.match(text)
    if not match:
        raise LiveError(f"{text!r} isn't a range such as A1:C9")
    left, top, right, bottom = match.groups()
    first, row = column_number(left), int(top)
    return row, int(bottom or row), first, column_number(right) if right else first


def plain(cell: Any) -> Any:
    """What a cell shows a person, as text, a number or None."""
    if isinstance(cell, list):
        return ", ".join(str(plain(item)) for item in cell)
    if isinstance(cell, str):
        return cell[1:] if cell.startswith("'") else cell
    if not isinstance(cell, dict):
        return cell
    if "markdown" in cell:
        text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", cell["markdown"])
        text = re.sub(r"(?<!\\)(\*\*|~~|</?u>|\*)", "", text)
        return re.sub(r"\\(.)", r"\1", text)
    if "error" in cell:
        return cell["error"]
    for key in ("value", "number", "date", "dateTime", "time", "name"):
        if key in cell:
            return plain(cell[key])
    return None


def formula(cell: Any) -> str | None:
    return cell.get("formula") if isinstance(cell, dict) else None


@dataclass
class Live:
    node: str
    revision: int = 0
    read_at: str = ""
    # Reads from before this don't count: an edit was about to be sent.
    expired_at: str = ""
    # Each sheet's size, as (last filled row, last filled column).
    sizes: dict[str, list[int]] = field(default_factory=dict)
    # Ranges read, as parse_range gives them.
    ranges: dict[str, list[list[int]]] = field(default_factory=dict)
    rows: dict[str, dict[str, dict[str, Any]]] = field(default_factory=dict)

    def cell(self, sheet: str, row: int, column: int) -> Any:
        return self.rows.get(sheet, {}).get(str(row), {}).get(str(column))

    def has(self, sheet: str, needed: tuple[int, int, int, int]) -> bool:
        """Whether reads of this revision cover `needed`, row by row."""
        top, bottom, left, right = needed
        parts = [r for r in self.ranges.get(sheet, []) if r[2] <= left and r[3] >= right]
        row = top
        for part in sorted(parts):
            if part[0] <= row <= part[1]:
                row = part[1] + 1
        return row > bottom

    def fresh(self, now: datetime | None = None) -> bool:
        """Whether the newest revision was read just now.

        Reading any part again shows the revision hasn't moved, which makes
        every other part of it current too.
        """
        if not self.read_at or self.read_at <= self.expired_at:
            return False
        return (now or datetime.now(UTC)) - datetime.fromisoformat(self.read_at) <= FRESH_FOR

    def take(self, value: dict, now: str, asked: str | None = None) -> bool:
        """Keep one answer. False when it's older than what's here.

        An answer leaves out blank rows and columns at the end, so `asked`, the
        range that was asked for, says how much of the sheet it covers.
        """
        revision = value.get("revision")
        if not isinstance(revision, int) or revision < self.revision:
            return False
        if revision > self.revision:
            self.revision, self.sizes, self.ranges, self.rows = revision, {}, {}, {}
        self.read_at = now
        if isinstance(value.get("sheets"), list):
            self.sizes = {}
            for sheet in value["sheets"]:
                filled = sheet.get("filledRange")
                size = parse_range(filled) if filled else (0, 0, 0, 0)
                self.sizes[sheet["name"]] = [size[1], size[3]]
        if isinstance(value.get("rows"), dict) and (asked or value.get("range")):
            area, name = parse_range(asked or value["range"]), value["sheet"]
            held = self.rows.setdefault(name, {})
            for row in range(area[0], area[1] + 1):
                cells = value["rows"].get(str(row), [])
                mine = held.setdefault(str(row), {})
                for column in range(area[2], area[3] + 1):
                    at = column - area[2]
                    mine[str(column)] = cells[at] if at < len(cells) else None
            self.ranges.setdefault(name, []).append(list(area))
        return True


def _folder(ws: Workspace) -> Path:
    return ws.root / ".cache" / "live-tracker"


def load(ws: Workspace, node: str) -> Live:
    """Everything read at the newest revision."""
    parts = []
    for path in _folder(ws).glob("*.json"):
        try:
            parts.append((json.loads(path.read_text(encoding="utf-8")), path))
        except (FileNotFoundError, json.JSONDecodeError):
            continue
    live = Live(node)
    with contextlib.suppress(FileNotFoundError):
        live.expired_at = (_folder(ws) / EXPIRED).read_text(encoding="utf-8")
    for part, _ in sorted(parts, key=lambda p: (p[0]["value"]["revision"], p[0]["at"])):
        if part["node"] == node:
            live.take(part["value"], part["at"], part["asked"])
    for part, path in parts:
        if part["node"] != node or part["value"]["revision"] < live.revision:
            path.unlink(missing_ok=True)
    return live


def expire(ws: Workspace) -> None:
    """Ask for a new read before anything is compared again."""
    _folder(ws).mkdir(parents=True, exist_ok=True)
    write_atomic(_folder(ws) / EXPIRED, datetime.now(UTC).isoformat())


def register(ws: Workspace, node: str) -> None:
    """Tell the hook, which runs in any folder, whose tracker this is."""
    known = submit_lock._read(REGISTRY, {})
    if known.get(node) != str(ws.root):
        submit_lock._write(REGISTRY, {**known, node: str(ws.root)})


def _objects(response: Any) -> Iterator[dict]:
    """Every JSON object in a tool's answer, however it's wrapped."""
    if isinstance(response, dict):
        yield response
        for key in ("content", "text", "result"):
            if key in response:
                yield from _objects(response[key])
    elif isinstance(response, list):
        for item in response:
            yield from _objects(item)
    elif isinstance(response, str):
        text = response.strip()
        if text[:1] in "{[" and text:
            with contextlib.suppress(json.JSONDecodeError):
                yield from _objects(json.loads(text))
        elif saved := _SAVED.search(text):
            path = Path(saved.group(1))
            if path.is_file():
                yield from _objects(path.read_text(encoding="utf-8"))


def answers(response: Any) -> list[dict]:
    """The read or edit results in a connector's answer."""
    found = []
    for item in _objects(response):
        for key in ("value", "data"):
            inner = item.get(key)
            if isinstance(inner, dict) and isinstance(inner.get("revision"), int):
                found.append(inner)
    return found


def remember(ws: Workspace, node: str, response: Any, asked: str | None = None) -> int:
    """Keep what an answer says. Returns how many parts it had.

    Each part is a file of its own, so reads that finish together don't
    overwrite each other.
    """
    found = answers(response)
    folder = _folder(ws)
    for value in found:
        about = f"{node}|{value['revision']}|{value.get('sheet')}|{asked or value.get('range')}"
        about += "|sheets" if "sheets" in value else ""
        name = hashlib.sha256(about.encode()).hexdigest()[:16]
        folder.mkdir(parents=True, exist_ok=True)
        part = {"node": node, "at": datetime.now(UTC).isoformat(), "asked": asked, "value": value}
        write_atomic(folder / f"{name}.json", json.dumps(part))
    return len(found)


def note_answer(tool_input: dict, response: Any) -> None:
    """The hook's part: keep an answer about a tracker some workspace uses."""
    ref = tool_input.get("ref")
    node = ref.get("id") if isinstance(ref, dict) else None
    root = submit_lock._read(REGISTRY, {}).get(node) if node else None
    if root and (Path(root) / "jobsearch.toml").is_file():
        payload = tool_input.get("payload")
        asked = payload.get("range") if isinstance(payload, dict) else None
        remember(Workspace(Path(root)), node, response, asked)
