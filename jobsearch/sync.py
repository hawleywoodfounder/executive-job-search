"""Comparing the database with the live tracker, and the edits that make them equal.

`compare` lists every difference. Each side is also compared with what both
said when they last agreed, so a difference says which side changed:
"database" has to be written to the tracker, "tracker" is the user's own edit
and wins, and "both" is the user's to settle.

A row the user marked as sent, which the submit lock won't accept yet, waits by
itself: it's listed apart, neither side of it changes, and the rest goes on.

This module only reads the live tracker's saved cells and works out edits.
Claude sends the edits, reads the sheet again, and audits.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections import Counter
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from jobsearch import followups, importer, live, model, people, tracker
from jobsearch.db import transaction
from jobsearch.errors import JobsearchError
from jobsearch.prefs import Goals, Tracker

HEADINGS = {
    "company": "Company", "role": "Role", "status": "Status", "date_applied": "Date applied",
    "next_step": "Next step", "contact": "Contact", "pay": "Pay", "fit": "Fit",
    "resume_file": "Resume file", "notes": "Notes", "response": "Response",
    "pay_low": "Pay low ($K)", "pay_high": "Pay high ($K)", "grade_points": "Grade points",
}  # fmt: skip
POINTS = {
    "A": 4.0, "A-": 3.7, "B+": 3.3, "B": 3.0, "B-": 2.7,
    "C+": 2.3, "C": 2.0, "C-": 1.7, "D+": 1.3, "D": 1.0,
}  # fmt: skip
LABELS = {
    "approved": "Applying", "applied": "Applied", "screen": "Recruiter screen",
    "interview": "Interviewing", "offer": "Offer", "rejected": "Rejected",
    "skipped": "Not applying",
}  # fmt: skip
READY = ("Resume ready", "Applying")
PASSED = "Not applying"
SENT = ("Applied", "Recruiter screen", "Interviewing", "Offer", "Rejected")
STATUS_OF = {label: status for status, label in LABELS.items() if label in SENT}
COUNTS = ("outreaches", "recruiter_calls")
# One read answers about 190 KB, which a few hundred long rows can pass.
ROWS_PER_READ = 150
# How long a change can wait for its place on the tracker before others stop.
WAIT = timedelta(minutes=15)


class SyncError(JobsearchError):
    pass


@dataclass
class Row:
    number: int
    raw: dict[str, Any]
    category: str | None = None

    @property
    def name(self) -> str:
        return f"{self.raw['company']}: {self.raw['role']}"


@dataclass
class Tab:
    """A category's sheet: each of its rows shows one row of the main sheet."""

    rows: dict[int, int] = field(default_factory=dict)  # its row -> the main sheet's
    last: int = 1


@dataclass
class Sheet:
    columns: dict[str, int]
    rows: list[Row] = field(default_factory=list)
    tabs: dict[str, Tab] = field(default_factory=dict)
    counts: dict[str, int | None] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)
    # The last row's Response formula, with {n} for its row number.
    response: str | None = None
    # Only the headings are there, as on a new tracker.
    blank: bool = False


@dataclass
class Mismatch:
    application_id: int
    row: int
    name: str
    field: str
    tracker: Any
    database: Any
    side: str


@dataclass
class Audit:
    rows: int = 0
    matched: int = 0
    mismatches: list[Mismatch] = field(default_factory=list)
    # Applications that belong on the tracker and have no row there.
    to_add: list[dict] = field(default_factory=list)
    # Rows the database doesn't have.
    unknown: list[dict] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    counts: list[dict] = field(default_factory=list)
    # Rows marked as sent that the user hasn't named in chat. They hold nothing else up.
    unconfirmed: list[dict] = field(default_factory=list)
    # Roles passed over in a search, never seen by the user. They stay in the database.
    skipped_in_search: int = 0
    undecided: int = 0

    @property
    def total(self) -> int:
        lists = (self.mismatches, self.to_add, self.unknown, self.problems, self.counts)
        return sum(len(items) for items in lists)

    def to_dict(self) -> dict:
        return {**asdict(self), "total": self.total, "passed": self.total == 0}


# What to read


def needs(cells: live.Live, settings: Tracker) -> list[dict]:
    """The reads still missing before anything can be compared."""
    if not cells.fresh() or not cells.sizes:
        return [{"kind": "readSheets"}]
    for name in (settings.applications, *settings.tabs):
        if name not in cells.sizes:
            raise SyncError(f"the tracker has no sheet named {name!r}")
    last, right = cells.sizes[settings.applications]
    wanted = [
        (settings.applications, (top, min(top + ROWS_PER_READ - 1, last), 1, right))
        for top in range(1, last + 1, ROWS_PER_READ)
    ]
    wanted += [(tab, (1, max(1, cells.sizes[tab][0]), 1, 2)) for tab in settings.tabs]
    spots = [live.parse_range(cell) for cell in _count_cells(settings).values()]
    if spots:
        area = (min(s[0] for s in spots), max(s[1] for s in spots),
                min(s[2] for s in spots), max(s[3] for s in spots))  # fmt: skip
        wanted.append((settings.funnel, area))
    letters = live.column_letters
    return [
        {
            "kind": "readCells",
            "sheet": name,
            "range": f"{letters(area[2])}{area[0]}:{letters(area[3])}{area[1]}",
        }
        for name, area in wanted
        if not cells.has(name, area)
    ]


def _count_cells(settings: Tracker) -> dict[str, str]:
    cells = {
        "applications": settings.applications_cell,
        "outreaches": settings.outreaches_cell,
        "recruiter_calls": settings.recruiter_calls_cell,
    }
    return {name: cell for name, cell in cells.items() if cell}


def _is_total(cell: Any) -> bool:
    return str(live.plain(cell) or "").upper().startswith("TOTALS")


def _total_problem(cells: live.Live, name: str, row: int, last: int) -> list[str]:
    """What's wrong with a TOTALS row, whose ranges should cover every row."""
    for column in range(1, cells.sizes[name][1] + 1):
        text = live.formula(cells.cell(name, row, column)) or ""
        for top, bottom in re.findall(r"\b[A-Z]+(\d+):[A-Z]+(\d+)\b", text):
            if int(top) > 2 or int(bottom) < last:
                return [f"{name} row {row} totals rows {top}-{bottom}, not 2-{last}"]
    return []


def read(cells: live.Live, settings: Tracker) -> Sheet:
    """The tracker's rows, from the saved cells."""
    main = settings.applications
    last, right = cells.sizes[main]
    found = {
        str(live.plain(cells.cell(main, 1, column)) or "").strip().lower(): column
        for column in range(1, right + 1)
    }
    missing = [name for name in HEADINGS.values() if name.lower() not in found]
    if missing:
        raise SyncError(f"{main} has no column named {', '.join(missing)}")
    sheet = Sheet({key: found[name.lower()] for key, name in HEADINGS.items()}, blank=last == 1)
    if sheet.blank:
        sheet.response = _first_response(sheet.columns)
    for number in range(2, last + 1):
        first = cells.cell(main, number, sheet.columns["company"])
        if _is_total(first):
            if sheet.rows:
                sheet.problems += _total_problem(cells, main, number, sheet.rows[-1].number)
            break
        if live.plain(first):
            raw = {k: live.plain(cells.cell(main, number, c)) for k, c in sheet.columns.items()}
            sheet.rows.append(Row(number, raw))
            text = live.formula(cells.cell(main, number, sheet.columns["response"]))
            if text:
                sheet.response = re.sub(rf"(?<=[A-Z]){number}\b", "{n}", text)
    _read_tabs(cells, settings, sheet)
    for name, cell in _count_cells(settings).items():
        row, _, column, _ = live.parse_range(cell)
        value = live.plain(cells.cell(settings.funnel, row, column))
        sheet.counts[name] = int(value) if isinstance(value, (int, float)) else None
    if settings.applications_cell:
        sent, shown = _sent(sheet), sheet.counts["applications"]
        if shown != sent:
            sheet.problems.append(
                f"{settings.funnel} counts {shown} applications, and {main} has {sent}"
            )
    return sheet


def _first_response(columns: dict[str, int]) -> str:
    """The Response formula for a new tracker, which later rows copy."""
    status = f"{live.column_letters(columns['status'])}{{n}}"
    sent = f"{live.column_letters(columns['date_applied'])}{{n}}"
    unsent = ",".join(f'{status}="{label}"' for label in ("", PASSED, *READY))
    return (
        f'=IF({status}="Rejected","Rejected",IF({status}="Applied",'
        f'IF(AND({sent}<>"",TODAY()-{sent}>7),"Pending 7+ days","Applied, waiting"),'
        f'IF(OR({unsent}),"","In process")))'
    )


def _sent(sheet: Sheet) -> int:
    return sum(row.raw["status"] in SENT for row in sheet.rows)


def _read_tabs(cells: live.Live, settings: Tracker, sheet: Sheet) -> None:
    by_number = {row.number: row for row in sheet.rows}
    for name in settings.tabs:
        tab = sheet.tabs[name] = Tab()
        for number in range(2, cells.sizes[name][0] + 1):
            cell = cells.cell(name, number, 1)
            if _is_total(cell):
                if tab.rows:
                    sheet.problems += _total_problem(cells, name, number, tab.last)
                break
            if cell is None:
                continue
            tab.last = number
            match = re.search(r"!\$?A\$?(\d+):", live.formula(cell) or "")
            target = by_number.get(int(match.group(1))) if match else None
            if target is None:
                sheet.problems.append(
                    f"{name} row {number} doesn't show a row of {settings.applications}"
                )
                continue
            if target.category:
                sheet.problems.append(f"{target.name} is on {target.category} and {name}")
            tab.rows[number] = target.number
            target.category = name


# The same values from each side


def _cut(text: Any) -> str | None:
    """Text as the database keeps it: longer text is cut, and whole in a note."""
    text = str(text or "").strip()
    limit = tracker.CUSTOM_FIELD_MAX
    return (text if len(text) <= limit else text[: limit - 3] + "...") or None


def _stem(name: str | None) -> str | None:
    return re.sub(r"\.(pdf|docx)$", "", name, flags=re.IGNORECASE) if name else None


def _fit(grade: str | None, reason: str | None) -> str | None:
    return " | ".join(part for part in (grade, reason) if part) or None


def seen(row: Row) -> dict[str, Any]:
    """What a tracker row says, in the terms both sides are compared in."""
    raw = row.raw
    pay = [raw["pay_low"], raw["pay_high"]]
    both = all(isinstance(p, (int, float)) and p for p in pay)
    low, high = sorted(round(p) for p in pay) if both else (None, None)
    return {
        "status": raw["status"],
        "date_applied": raw["date_applied"] if raw["status"] in SENT else None,
        "next_step": _cut(raw["next_step"]),
        "contact": _cut(raw["contact"]),
        "pay": _cut(raw["pay"]),
        "fit": _fit(*importer.grade_of(raw["fit"])),
        "resume_file": _stem(_cut(raw["resume_file"])),
        "notes": str(raw["notes"] or "").strip() or None,
        "pay_low": low,
        "pay_high": high,
        "category": row.category,
    }


def label_of(app: dict, state: dict | None) -> str:
    """The tracker's word for an application's status."""
    status = app["status"]
    if status == "approved" and state and state["label"] in READY:
        return state["label"]
    if status in ("withdrawn", "no_response"):
        # The tracker has no word for these. One that went out still counts.
        return "Applied" if app["applied_on"] else PASSED
    return LABELS.get(status, PASSED)


def held(app: dict, fields: dict[str, str], state: dict | None) -> dict[str, Any]:
    """What the database says, in the same terms as `seen`."""
    label = label_of(app, state)
    low, high = app["pay_min"], app["pay_max"]
    paid = bool(low and high)
    return {
        "status": label,
        "date_applied": app["applied_on"] if label in SENT else None,
        "next_step": fields.get("next_step"),
        "contact": fields.get("contact"),
        "pay": fields.get("pay_note"),
        "fit": _fit(app["grade"], app["grade_reason"]),
        "resume_file": _stem(fields.get("resume_file")),
        "notes": state["notes"] if state else None,
        "pay_low": round(low / 1000) if paid else None,
        "pay_high": round(high / 1000) if paid else None,
        "category": app["category"],
    }


def _states(conn: sqlite3.Connection) -> dict[int, dict]:
    return {r["application_id"]: dict(r) for r in conn.execute("SELECT * FROM tracker_rows")}


def _keep(conn: sqlite3.Connection, app_id: int, **values: Any) -> None:
    conn.execute("INSERT OR IGNORE INTO tracker_rows (application_id) VALUES (?)", (app_id,))
    names = ", ".join(f"{name} = ?" for name in values)
    conn.execute(
        f"UPDATE tracker_rows SET {names} WHERE application_id = ?", (*values.values(), app_id)
    )


def belongs(app: dict, state: dict | None, ruled_out: set[int]) -> bool:
    """Whether an application has a place on the tracker.

    Roles still waiting for a decision don't, nor do ones passed over in a
    search without a grade, or ruled out there before the user saw them.
    """
    if state and state["agreed"]:
        return True
    if app["status"] == "skipped":
        return bool(app["grade"]) and app["id"] not in ruled_out
    return app["status"] != "found"


# The audit


def _pair(conn: sqlite3.Connection, sheet: Sheet) -> tuple[dict[int, dict], list[str]]:
    """Which application each tracker row is, by row number, and any repeats."""
    apps = tracker.applications(conn)
    by_id = {app["id"]: app for app in apps}
    by_key = {(model.company_key(a["company"]), model.title_key(a["title"])): a for a in apps}
    known = importer.remembered(conn)
    pairs: dict[int, dict] = {}
    rows_of: dict[int, int] = {}
    repeats = []
    for row in sheet.rows:
        key = (model.company_key(str(row.raw["company"])), model.title_key(str(row.raw["role"])))
        app = by_id.get(known.get("|".join(key))) or by_key.get(key)
        if app is None:
            continue
        if app["id"] in rows_of:
            repeats.append(f"rows {rows_of[app['id']]} and {row.number} are both {row.name}")
            continue
        rows_of[app["id"]] = row.number
        pairs[row.number] = app
    return pairs, repeats


def _category(sheet: Sheet, row: Row, app: dict | None) -> str | None:
    """A row's category. The database's, where the tracker has no place to say it."""
    if row.category is None and app and (not sheet.tabs or row.raw["status"] == PASSED):
        return app["category"]
    return row.category


def _side(theirs: Any, ours: Any, agreed: dict | None, name: str) -> str:
    if agreed is None or name not in agreed or ours == agreed[name]:
        return "tracker"
    return "database" if theirs == agreed[name] else "both"


def _unsent(app: dict | None) -> bool:
    return app is None or not (app["applied_on"] or tracker.went_out(app["status"]))


def _newly_sent(row: Row, app: dict | None, agreed: dict | None) -> bool:
    """Whether the user's own edit to a row is the first to say it was sent."""
    status = row.raw["status"]
    return status in SENT and _unsent(app) and not (agreed and agreed["status"] == status)


# Says whether the submit lock lets an application be recorded as sent: given its
# ID, or None for a new row, its company, its title and the status.
Confirms = Callable[[int | None, str, str, str], bool]


def compare(
    conn: sqlite3.Connection, sheet: Sheet, confirms: Confirms | None = None
) -> tuple[Audit, dict[int, dict]]:
    """Every difference, without changing anything.

    `confirms` sets aside the rows the submit lock refuses. Without it, none are.
    """
    fields, states = tracker.custom_fields(conn), _states(conn)
    pairs, repeats = _pair(conn, sheet)
    result = Audit(rows=len(sheet.rows), matched=len(pairs), problems=sheet.problems + repeats)
    for row in sheet.rows:
        app = pairs.get(row.number)
        state = states.get(app["id"]) if app else None
        agreed = json.loads(state["agreed"]) if state and state["agreed"] else None
        if confirms and _newly_sent(row, app, agreed):
            # The names the database has, since the user's words are checked against those.
            company = app["company"] if app else str(row.raw["company"])
            title = app["title"] if app else str(row.raw["role"])
            status = row.raw["status"]
            if not confirms(app["id"] if app else None, company, title, STATUS_OF[status]):
                result.unconfirmed.append(
                    {
                        "application_id": app["id"] if app else None,
                        "row": row.number,
                        "company": company,
                        "title": title,
                        "status": status,
                    }
                )
                continue
        if app is None:
            result.unknown.append({"row": row.number, "name": row.name})
            continue
        theirs, ours = seen(row), held(app, fields.get(app["id"], {}), state)
        if state is None:
            # The first comparison is where the notes and the exact wording come from.
            ours["notes"] = theirs["notes"]
            if {theirs["status"], ours["status"]} <= set(READY):
                ours["status"] = theirs["status"]
        # A role passed on doesn't need a place on its category's sheet.
        theirs["category"] = _category(sheet, row, app)
        result.mismatches += [
            Mismatch(
                app["id"], row.number, row.name, name, value, ours[name],
                _side(value, ours[name], agreed, name),
            )
            for name, value in theirs.items()
            if value != ours[name]
        ]  # fmt: skip
        points, grade = row.raw["grade_points"], importer.grade_of(row.raw["fit"])[0]
        if grade and points != POINTS[grade]:
            result.problems.append(
                f"row {row.number} {row.name}: {grade} is {POINTS[grade]} points, not {points}"
            )
    paired = {app["id"] for app in pairs.values()}
    ruled_out = tracker.ruled_out(conn)
    for app in tracker.applications(conn):
        if app["id"] in paired:
            continue
        state = states.get(app["id"])
        if belongs(app, state, ruled_out):
            result.to_add.append(
                {
                    "application_id": app["id"],
                    "name": f"{app['company']}: {app['title']}",
                    "status": label_of(app, state),
                }
            )
        elif app["status"] == "found":
            result.undecided += 1
        else:
            result.skipped_in_search += 1
    result.counts = _count_gaps(conn, sheet)
    return result, pairs


def _count_gaps(conn: sqlite3.Connection, sheet: Sheet) -> list[dict]:
    """Counts of people that went up here and not on the tracker yet."""
    done = people.counts(conn)
    typed = {r["name"]: r["typed"] for r in conn.execute("SELECT * FROM tracker_counts")}
    gaps = []
    for name in COUNTS:
        if name in sheet.counts:
            shown, ours = sheet.counts[name] or 0, done[name] + typed.get(name, 0)
            if ours > shown:
                gaps.append({"count": name, "tracker": shown, "database": ours})
    return gaps


def settle(
    conn: sqlite3.Connection, sheet: Sheet, result: Audit, pairs: dict[int, dict], now: str
) -> None:
    """Remember every row both sides agree on, and the counts the user typed."""
    waiting = {item["application_id"]: item["status"] for item in result.unconfirmed}
    wrong = {m.application_id for m in result.mismatches} | set(waiting)
    done = people.counts(conn)
    with transaction(conn):
        for app_id, label in waiting.items():
            if app_id is not None:
                # Only the tracker's word is kept. The application stays unsent.
                _keep(conn, app_id, label=label)
        for row in sheet.rows:
            app = pairs.get(row.number)
            if app and app["id"] not in wrong:
                values = seen(row)
                values["category"] = _category(sheet, row, app)
                _keep(
                    conn, app["id"], label=values["status"], notes=values["notes"],
                    agreed=json.dumps(values), agreed_at=now,
                )  # fmt: skip
        for name in COUNTS:
            # A number above ours was typed by the user, for people not listed here.
            if name in sheet.counts:
                extra = max(0, (sheet.counts[name] or 0) - done[name])
                conn.execute(
                    "INSERT INTO tracker_counts (name, typed) VALUES (?, ?) ON CONFLICT (name)"
                    " DO UPDATE SET typed = max(typed, excluded.typed)",
                    (name, extra),
                )


def unconfirmed(conn: sqlite3.Connection) -> set[int]:
    """Applications the tracker says were sent, and the user hasn't named in chat."""
    states, found = _states(conn), set()
    for app in tracker.applications(conn):
        state = states.get(app["id"])
        if state and state["label"] in SENT and _unsent(app):
            agreed = json.loads(state["agreed"]) if state["agreed"] else None
            # One corrected here says "sent" there only until the next sync.
            if not (agreed and agreed["status"] == state["label"]):
                found.add(app["id"])
    return found


def choose(conn: sqlite3.Connection, result: Audit, app_id: int, winner: str) -> None:
    """Settle the differences where both sides changed, the way the user said."""
    mine = [m for m in result.mismatches if m.application_id == app_id and m.side == "both"]
    if not mine:
        raise SyncError(f"application {app_id} has nothing that changed on both sides")
    agreed = json.loads(_states(conn)[app_id]["agreed"])
    for item in mine:
        # The side that matches what was agreed is the one that didn't change.
        agreed[item.field] = item.tracker if winner == "database" else item.database
    _keep(conn, app_id, agreed=json.dumps(agreed))


# From the tracker to the database


def pull(
    sheet: Sheet, result: Audit, pairs: dict[int, dict]
) -> tuple[list[importer.Row], dict[int, int]]:
    """The tracker rows to load, and which application each one is."""
    changed = {m.row for m in result.mismatches if m.side == "tracker"}
    changed |= {item["row"] for item in result.unknown}
    items = []
    for row in sheet.rows:
        if row.number not in changed:
            continue
        app = pairs.get(row.number)
        items.append({"row": row.number, **row.raw, "category": _category(sheet, row, app)})
    same = {number: app["id"] for number, app in pairs.items() if number in changed}
    return importer.parse(items), same


def pulled(conn: sqlite3.Connection, sheet: Sheet, rows: list[importer.Row]) -> None:
    """Keep each loaded row's own wording of its status, and its notes."""
    numbers = {row.row for row in rows}
    pairs, _ = _pair(conn, sheet)
    for row in sheet.rows:
        if row.number in numbers and row.number in pairs:
            values = seen(row)
            _keep(conn, pairs[row.number]["id"], label=values["status"], notes=values["notes"])


# From the database to the tracker


# Text the sheet could take for a number, a date, a time or a formula.
_LOOKS_TYPED = re.compile(
    r"[=+\-@'\d$€£(.]|(?:true|false)$|(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)",
    re.IGNORECASE,
)


def _cell(name: str, value: Any) -> Any:
    if value is not None and name == "date_applied":
        return {"date": value}
    if isinstance(value, str) and _LOOKS_TYPED.match(value):
        return f"'{value}"
    return value


def _pay_text(app: dict) -> str:
    low, high = round(app["pay_min"] / 1000), round(app["pay_max"] / 1000)
    currency = (app["pay_currency"] or "USD").upper()
    span = f"{low}K" if low == high else f"{low}-{high}K"
    kind = "on-target earnings" if app["pay_basis"] == "ote" else "base"
    lead = "Not posted. Est." if app["pay_estimated"] else "Posted:"
    return f"{lead} {'$' if currency == 'USD' else currency + ' '}{span} {kind}."


def _prepare(conn: sqlite3.Connection, app: dict, clock: tracker.Clock) -> None:
    """Fill in what a new row needs and the application doesn't say yet."""
    fields, state = tracker.custom_fields(conn).get(app["id"], {}), _states(conn).get(app["id"])
    if not fields.get("next_step") and app["status"] == "approved":
        built = fields.get("resume_file")
        step = "Resume ready. Not submitted yet." if built else "Approved. Build the resume."
        tracker.store_field(conn, app["id"], "next_step", step, clock)
    if not fields.get("pay_note") and app["pay_min"] and app["pay_max"]:
        tracker.store_field(conn, app["id"], "pay_note", _pay_text(app), clock)
    if not (state and state["label"]):
        about = (
            f"{app['location'].rstrip('.')}." if app["location"] else None,
            app["url"],
            state["notes"] if state else None,
        )
        notes = " ".join(part for part in about if part) or None
        _keep(conn, app["id"], label=label_of(app, state), notes=notes)


def _response(sheet: Sheet, number: int) -> str | None:
    """The Response formula for a new row: blank until the application is sent."""
    if not sheet.response:
        return None
    text = sheet.response.replace("{n}", str(number))
    status = f"{live.column_letters(sheet.columns['status'])}{number}"
    if f'{status}="Applying"' not in text:
        ready = "".join(
            f',{status}="{label}"' for label in READY if f'{status}="{label}"' not in text
        )
        text = text.replace(f'{status}="{PASSED}"', f'{status}="{PASSED}"{ready}', 1)
    return text


def edits(
    conn: sqlite3.Connection,
    sheet: Sheet,
    result: Audit,
    settings: Tracker,
    clock: tracker.Clock,
) -> list[dict]:
    """The edits that bring the tracker up to date, in order, for one update."""
    main, columns = settings.applications, sheet.columns
    waiting = {item["application_id"] for item in result.to_add}
    with transaction(conn):
        for app in tracker.applications(conn):
            if app["id"] in waiting:
                _prepare(conn, app, clock)
    fields, states = tracker.custom_fields(conn), _states(conn)
    new = [app for app in tracker.applications(conn) if app["id"] in waiting]
    passed = [app for app in new if label_of(app, states[app["id"]]) == PASSED]
    active = [app for app in new if app not in passed]
    last = sheet.rows[-1].number if sheet.rows else 1
    # New applications go under the last one that wasn't passed on.
    under = max((r.number for r in sheet.rows if r.raw["status"] != PASSED), default=last)

    found, places = _changes(sheet, result, settings, under, len(active))
    # The lower block first, so the rows above it keep their numbers.
    blocks = ((passed, last), (active, under))
    if sheet.blank:
        # Nothing to move down, and rows put below the headings would look like them.
        blocks = ((active, last), (passed, last + len(active)))
    for group, beside in blocks:
        block = []
        for number, app in enumerate(group, start=beside + 1):
            values = held(app, fields.get(app["id"], {}), states[app["id"]])
            values |= {"company": app["company"], "role": app["title"]}
            cells: list[Any] = [None] * max(columns.values())
            for name, column in columns.items():
                cells[column - 1] = _cell(name, values.get(name))
            cells[columns["response"] - 1] = _response(sheet, number)
            cells[columns["grade_points"] - 1] = POINTS.get(app["grade"])
            block.append(cells)
            if group is active and app["category"] in sheet.tabs:
                places.append((app["category"], number))
        if block and not sheet.blank:
            found.append(
                {"kind": "insertRows", "sheet": main, "besideRow": beside, "side": "below",
                 "count": len(block)}
            )  # fmt: skip
        if block:
            found.append(
                {"kind": "writeCells", "sheet": main, "topLeft": f"A{beside + 1}", "rows": block}
            )
    leaving = Counter(edit["sheet"] for edit in found if edit["kind"] == "deleteRows")
    source = f"'{main}'" if re.search(r"\W", main) else main
    right = live.column_letters(max(columns.values()))
    for name, tab in sheet.tabs.items():
        numbers = [number for place, number in places if place == name]
        if numbers:
            beside = tab.last - leaving[name]
            rows = [[f"=ARRAYFORMULA({source}!A{n}:{right}{n})"] for n in numbers]
            found += [
                {"kind": "insertRows", "sheet": name, "besideRow": beside, "side": "below",
                 "count": len(numbers)},
                {"kind": "writeCells", "sheet": name, "topLeft": f"A{beside + 1}", "rows": rows},
            ]  # fmt: skip
    return found


def _changes(
    sheet: Sheet, result: Audit, settings: Tracker, under: int, added: int
) -> tuple[list[dict], list[tuple[str, int]]]:
    """Edits to rows already there, and the ones that need a place on a category's sheet.

    A place is the row's number once `added` rows go in below row `under`.
    """
    found: list[dict] = []
    leaving: list[dict] = []
    places: list[tuple[str, int]] = []

    def write(row: int, name: str, value: Any) -> None:
        at = f"{live.column_letters(sheet.columns[name])}{row}"
        found.append(
            {"kind": "writeCells", "sheet": settings.applications, "topLeft": at,
             "rows": [[value]]}
        )  # fmt: skip

    for item in result.mismatches:
        if item.side != "database":
            continue
        if item.field != "category":
            write(item.row, item.field, _cell(item.field, item.database))
            if item.field == "fit":
                write(item.row, "grade_points", POINTS.get(importer.grade_of(item.database)[0]))
            continue
        old = sheet.tabs[item.tracker].rows if item.tracker else {}
        leaving += [
            {"kind": "deleteRows", "sheet": item.tracker, "rows": str(number)}
            for number, target in old.items()
            if target == item.row
        ]
        if item.database in sheet.tabs:
            places.append((item.database, item.row + (added if item.row > under else 0)))
    # Of rows that go, the lowest first, so the others keep their numbers.
    found += sorted(leaving, key=lambda edit: -int(edit["rows"]))
    cells = _count_cells(settings)
    found += [
        {"kind": "writeCells", "sheet": settings.funnel, "topLeft": cells[gap["count"]],
         "rows": [[gap["database"]]]}
        for gap in result.counts
    ]  # fmt: skip
    return found, places


# While a change waits


def overdue(conn: sqlite3.Connection, now: datetime | None = None) -> list[str]:
    """Applications whose last change should be on the tracker by now and isn't."""
    states = _states(conn)
    if not any(state["agreed"] for state in states.values()):
        return []  # the two have never been compared
    fields = tracker.custom_fields(conn)
    latest = dict(
        conn.execute(
            "SELECT application_id, max(recorded_at) FROM events GROUP BY application_id"
        ).fetchall()
    )
    now = now or datetime.now(UTC)
    late, ruled_out, aside = [], tracker.ruled_out(conn), unconfirmed(conn)
    for app in tracker.applications(conn):
        state = states.get(app["id"])
        if (
            app["id"] in aside
            or not belongs(app, state, ruled_out)
            or now - datetime.fromisoformat(latest[app["id"]]) <= WAIT
        ):
            continue
        agreed = json.loads(state["agreed"]) if state and state["agreed"] else None
        if agreed != held(app, fields.get(app["id"], {}), state):
            late.append(f"{app['id']} ({app['company']}: {app['title']})")
    return late


def changed_status(
    conn: sqlite3.Connection,
    app_id: int,
    status: str,
    clock: tracker.Clock,
    *,
    on: str | None,
    note: str | None,
    days: int,
) -> None:
    """What a new status means for the row's next step and notes."""
    day = on or clock.today
    step = followups.next_step(status, day, days)
    if step:
        tracker.store_field(conn, app_id, "next_step", step, clock)
    if note and status in model.CLOSED:
        state = _states(conn).get(app_id)
        text = f"{status.replace('_', ' ').capitalize()} {followups.short(day)}: {note}"
        before = state["notes"] if state else None
        _keep(conn, app_id, notes=f"{before} {text}" if before else text)


# The scoreboard


def scoreboard(
    sheet: Sheet, cells: live.Live, result: Audit, goals: Goals, days: int, today: date
) -> dict:
    """Where the search stands, counted from the tracker's own rows."""
    count = Counter(row.raw["status"] for row in sheet.rows)
    due = []
    for row in sheet.rows:
        if row.raw["status"] != "Applied":
            continue
        when = followups.due_on(row.raw["next_step"], row.raw["date_applied"], days)
        if when and when <= today:
            due.append(
                {
                    "row": row.number,
                    "name": row.name,
                    "due_on": when.isoformat(),
                    "grade": importer.grade_of(row.raw["fit"])[0],
                }
            )
    due.sort(key=lambda item: (item["due_on"], item["row"]))
    talking = count["Recruiter screen"] + count["Interviewing"] + count["Offer"]
    done = {
        "applications": _sent(sheet),
        "first_conversations": talking,
        "interviews": count["Interviewing"] + count["Offer"],
        "offers": count["Offer"],
        **{name: sheet.counts[name] or 0 for name in COUNTS if name in sheet.counts},
    }
    left = (date.fromisoformat(goals.by) - today).days if goals.by else None
    rows = []
    for name, number in done.items():
        target = getattr(goals, name)
        short = max(0, target - number)
        pace = round(short / left, 1) if short and left and left > 0 else None
        rows.append({"goal": name, "done": number, "target": target, "per_day": pace})
    return {
        "read_at": cells.read_at,
        "revision": cells.revision,
        "by": goals.by or None,
        "days_left": left,
        "goals": rows,
        "in_process": talking,
        "waiting": count["Applied"],
        "closed": count["Rejected"],
        "ready": sum(count[label] for label in READY),
        "not_applying": count[PASSED],
        "due_today": [item for item in due if item["due_on"] == today.isoformat()],
        "overdue": [item for item in due if item["due_on"] < today.isoformat()],
        "audit": {"passed": result.total == 0, "mismatches": result.total},
    }
