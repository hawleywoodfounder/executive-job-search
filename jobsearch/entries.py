"""Changing one bullet of `profile/facts.md` or `profile/rules.md` at a time.

Everything else in the file, comments and headings included, stays as it is.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

from jobsearch import profile
from jobsearch.errors import JobsearchError

LONGEST = 600
EVERYWHERE = "everywhere"
_BULLET = re.compile(r"^[-*]\s+(.*)$")
_HEADING = re.compile(r"^##\s+(.*?)\s*$")
_SCOPE = re.compile(r"^\[([^\]]*)\](?!\()\s*(.*)$")


class EntryError(JobsearchError):
    pass


@dataclass(frozen=True)
class Entry:
    key: str
    # A fact's heading, or where a rule applies.
    group: str
    text: str
    # Its first line, and the line after its last.
    start: int
    end: int


@dataclass(frozen=True)
class Book:
    """The bullets of one file, and where a new one goes under each heading."""

    entries: list[Entry]
    sections: dict[str, int]


def flat(text: object) -> str:
    return " ".join(str(text or "").split())


def _key(group: str, text: str, seen: set[str]) -> str:
    number = 0
    while True:
        key = hashlib.sha256(f"{group}|{text}|{number}".encode()).hexdigest()[:8]
        # All digits, or digits with one "e", would turn into a number in a cell.
        key = f"k{key}"
        if key not in seen:
            seen.add(key)
            return key
        number += 1


def parse(text: str, *, rules: bool = False) -> Book:
    entries: list[Entry] = []
    sections: dict[str, int] = {}
    seen: set[str] = set()
    heading, comment = "", False
    lines = text.splitlines()
    number = 0
    while number < len(lines):
        line = lines[number]
        if comment or line.lstrip().startswith("<!--"):
            comment = "-->" not in line
            number += 1
            continue
        if match := _HEADING.match(line):
            heading = match.group(1)
            sections[heading] = number + 1
        elif match := _BULLET.match(line):
            start, words = number, [match.group(1)]
            while number + 1 < len(lines) and re.match(r"^\s+\S", lines[number + 1]):
                number += 1
                words.append(lines[number].strip())
            group, body = heading, flat(" ".join(words))
            if rules:
                scope = _SCOPE.match(body)
                group, body = (scope.group(1), scope.group(2)) if scope else (EVERYWHERE, body)
            entries.append(Entry(_key(group, body, seen), group, body, start, number + 1))
            sections[heading] = number + 1
        number += 1
    return Book(entries, sections)


def _checked(text: str) -> str:
    text = flat(text)
    if not text:
        raise EntryError("It's empty")
    if len(text) > LONGEST:
        raise EntryError(f"Keep it under {LONGEST} characters")
    if "<!--" in text or "-->" in text or text.startswith("#"):
        raise EntryError("It has marks that would hide other lines")
    return text


def _scope(group: str) -> str:
    """A rule's opening, checked, so a typo doesn't make it apply everywhere."""
    group = flat(group).strip("[]")
    if not group or group.casefold() == EVERYWHERE:
        return ""
    if profile.parse_scope(group).unknown:
        raise EntryError(f"'{group}' isn't a place a rule can apply")
    return f"[{group}] "


def _splice(text: str, start: int, end: int, new: list[str]) -> str:
    lines = text.splitlines()
    lines[start:end] = new
    return "\n".join(lines) + "\n"


def replace(text: str, entry: Entry, group: str, new: str, *, rules: bool = False) -> str:
    lead = _scope(group) if rules else ""
    return _splice(text, entry.start, entry.end, [f"- {lead}{_checked(new)}"])


def remove(text: str, entry: Entry) -> str:
    return _splice(text, entry.start, entry.end, [])


def add(text: str, group: str, new: str, *, rules: bool = False) -> str:
    new, book = _checked(new), parse(text, rules=rules)
    if rules:
        lead = _scope(group)
        at = max(book.sections.values(), default=len(text.splitlines()))
        return _splice(text, at, at, [f"- {lead}{new}"])
    wanted = flat(group).casefold()
    found = [name for name in book.sections if flat(name).casefold() == wanted]
    if not found:
        raise EntryError("Copy a section name from another row")
    at = book.sections[found[0]]
    return _splice(text, at, at, [f"- {new}"])
