"""Loading the user's own tracker into the database. The tracker wins.

The input is a JSON snapshot: `{"source": "...", "rows": [...]}`, one object per
row, with the keys in `FIELDS`. Claude writes it from whatever holds the
tracker, such as a spreadsheet. `plan` works out every change without making
any, so the user sees it first.
"""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import asdict, dataclass, field
from datetime import date
from pathlib import Path

from jobsearch import model, tracker
from jobsearch.db import transaction
from jobsearch.errors import JobsearchError

FIELDS = (
    "row", "company", "role", "status", "date_applied", "next_step", "contact", "pay", "fit",
    "resume_file", "notes", "response", "pay_low", "pay_high", "grade_points", "category",
)  # fmt: skip
STATUSES = {
    "resume ready": "approved",
    "applying": "approved",
    "applied": "applied",
    "recruiter screen": "screen",
    "interviewing": "interview",
    "offer": "offer",
    "rejected": "rejected",
    "not applying": "skipped",
}
# Text columns kept as fields of the user's own.
KEPT = ("contact", "next_step", "resume_file", "pay")
_GRADE = re.compile(r"^(A|A-|B\+|B|B-|C\+|C|C-|D\+|D)(?:\s*\|\s*(.*))?$", re.DOTALL)
SOURCE = "tracker"


class ImportProblem(JobsearchError):
    pass


@dataclass
class Row:
    row: int
    company: str
    title: str
    status: str
    applied_on: str | None
    values: dict


@dataclass
class Plan:
    source: str
    rows: int = 0
    new: list[dict] = field(default_factory=list)
    changed: list[dict] = field(default_factory=list)
    same: int = 0
    # Rows whose company is tracked under another title. The user says which.
    unsure: list[dict] = field(default_factory=list)
    # Applications the tracker doesn't have. They're left alone.
    only_here: int = 0
    # Applications this would record as sent for the first time, for the submit lock.
    newly_sent: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def load(path: Path) -> tuple[str, list[Row]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        raw = data["rows"]
    except FileNotFoundError:
        raise ImportProblem(f"{path} doesn't exist") from None
    except (json.JSONDecodeError, KeyError, TypeError):
        raise ImportProblem(f'{path} isn\'t a snapshot: it needs {{"rows": [...]}}') from None
    return str(data.get("source") or path.name), parse(raw)


def parse(raw: list[dict]) -> list[Row]:
    """Checked rows, or every problem with them at once."""
    rows, problems, seen = [], [], {}
    for index, item in enumerate(raw, start=1):
        number = item.get("row") or index
        unknown = set(item) - set(FIELDS)
        if unknown:
            problems.append(f"row {number}: unknown keys {', '.join(sorted(unknown))}")
            continue
        company, title = str(item.get("company") or "").strip(), str(item.get("role") or "").strip()
        status = STATUSES.get(str(item.get("status") or "").strip().lower())
        applied_on = item.get("date_applied") or None
        if not company or not title:
            problems.append(f"row {number}: needs a company and a role")
            continue
        if status is None:
            problems.append(f"row {number}: unknown status {item.get('status')!r}")
            continue
        if applied_on:
            try:
                date.fromisoformat(applied_on)
            except (TypeError, ValueError):
                problems.append(f"row {number}: {applied_on!r} isn't a date")
                continue
        key = (model.company_key(company), model.title_key(title))
        if key in seen:
            problems.append(f"rows {seen[key]} and {number} are the same company and role")
            continue
        seen[key] = number
        rows.append(Row(number, company, title, status, applied_on, item))
    if problems:
        raise ImportProblem("; ".join(problems))
    return rows


def _existing(conn: sqlite3.Connection) -> dict[tuple[str, str], dict]:
    return {
        (model.company_key(row["company"]), model.title_key(row["title"])): row
        for row in tracker.applications(conn)
    }


def _row_key(row: Row) -> str:
    return f"{model.company_key(row.company)}|{model.title_key(row.title)}"


def remembered(conn: sqlite3.Connection) -> dict[str, int]:
    """Rows matched by an earlier load, even under another title."""
    return {
        r["external_id"]: r["id"]
        for r in conn.execute(
            "SELECT p.external_id, a.id FROM postings p JOIN applications a"
            " ON a.role_id = p.role_id WHERE p.source = ?",
            (SOURCE,),
        )
    }


def _match(
    row: Row, existing: dict[tuple[str, str], dict], same: dict[int, int], separate: set[int]
) -> tuple[dict | None, list[dict]]:
    """The application a row is, or the ones it might be."""
    by_id = {app["id"]: app for app in existing.values()}
    if row.row in same:
        if same[row.row] not in by_id:
            raise ImportProblem(f"no application {same[row.row]}")
        return by_id[same[row.row]], []
    company = model.company_key(row.company)
    exact = existing.get((company, model.title_key(row.title)))
    if exact or row.row in separate:
        return exact, []
    return None, [app for key, app in existing.items() if key[0] == company]


def _settled(
    conn: sqlite3.Connection, rows: list[Row], same: dict[int, int] | None
) -> dict[int, int]:
    """Which application each row is, from earlier loads and from the user."""
    known = remembered(conn)
    found = {row.row: known[_row_key(row)] for row in rows if _row_key(row) in known}
    return {**found, **(same or {})}


def _remember(conn: sqlite3.Connection, app_id: int, row: Row, clock: tracker.Clock) -> None:
    conn.execute(
        "INSERT OR IGNORE INTO postings"
        " (role_id, source, external_id, url, url_key, first_seen_at, last_seen_at)"
        " SELECT role_id, ?, ?, '', '', ?, ? FROM applications WHERE id = ?",
        (SOURCE, _row_key(row), clock.now, clock.now, app_id),
    )


def grade_of(fit: str | None) -> tuple[str | None, str | None]:
    """The letter and the reason in a cell written as "B+ | reason"."""
    match = _GRADE.match((fit or "").strip())
    if not match:
        return None, (fit or "").strip() or None
    return match.group(1), (match.group(2) or "").strip() or None


def _agrees(app: dict, row: Row) -> bool:
    """Whether a row's status says the same as the application's.

    A tracker has no words for "withdrawn" or "no response", so those stay on it
    as applied.
    """
    quiet = row.status == "applied" and app["status"] in ("withdrawn", "no_response")
    return app["status"] == row.status or (quiet and bool(app["applied_on"]))


def plan(
    conn: sqlite3.Connection,
    source: str,
    rows: list[Row],
    *,
    same: dict[int, int] | None = None,
    separate: set[int] = frozenset(),
) -> Plan:
    existing = _existing(conn)
    same = _settled(conn, rows, same)
    # A row that names an application exactly settles it for every other row.
    taken: set[int] = set()
    for row in rows:
        app, _ = _match(row, existing, same, separate)
        if app:
            if app["id"] in taken:
                raise ImportProblem(f"two rows match application {app['id']}")
            taken.add(app["id"])
    result = Plan(source, rows=len(rows))
    for row in rows:
        app, maybe = _match(row, existing, same, separate)
        maybe = [other for other in maybe if other["id"] not in taken]
        entry = {"row": row.row, "company": row.company, "title": row.title, "to": row.status}
        if app is None and maybe:
            result.unsure.append(
                {**entry, "maybe": [{k: o[k] for k in ("id", "title", "status")} for o in maybe]}
            )
            continue
        if app is None:
            result.new.append(entry)
        elif not _agrees(app, row):
            result.changed.append({**entry, "application_id": app["id"], "from": app["status"]})
        else:
            result.same += 1
        if tracker.went_out(row.status) and not (
            app and (app["applied_on"] or tracker.went_out(app["status"]))
        ):
            result.newly_sent.append({**entry, "application_id": app["id"] if app else None})
    result.only_here = len(existing) - len(taken)
    return result


def _thousands(value: object) -> int | None:
    return round(float(value) * 1000) if isinstance(value, (int, float)) else None


def _create(conn: sqlite3.Connection, row: Row, clock: tracker.Clock) -> int:
    recorded = tracker.record_posting(
        conn,
        tracker.Posting(
            company=row.company,
            title=row.title,
            url="",
            source=SOURCE,
            external_id=_row_key(row),
        ),
        clock,
    )
    sent = row.applied_on and row.status not in ("approved", "skipped")
    first = "applied" if sent else row.status
    return tracker.track(
        conn,
        recorded.role_id,
        clock,
        status=first,
        occurred_on=row.applied_on if sent else None,
        note="Loaded from the tracker",
    )


def apply(
    conn: sqlite3.Connection,
    source: str,
    rows: list[Row],
    clock: tracker.Clock,
    *,
    currency: str = "USD",
    same: dict[int, int] | None = None,
    separate: set[int] = frozenset(),
) -> Plan:
    """Make the planned changes, all in one transaction."""
    with transaction(conn):
        planned = plan(conn, source, rows, same=same, separate=separate)
        if planned.unsure:
            raise ImportProblem(
                f"{len(planned.unsure)} rows might be roles already tracked under another title. "
                "Settle each with --same ROW=ID or --separate ROW."
            )
        existing = _existing(conn)
        settled = _settled(conn, rows, same)
        for row in rows:
            app, _ = _match(row, existing, settled, separate)
            app_id = app["id"] if app else _create(conn, row, clock)
            if app:
                _remember(conn, app_id, row, clock)
            _bring_level(conn, app_id, row, clock)
            _details(conn, app_id, row, clock, currency)
        conn.execute(
            "INSERT INTO tracker_imports (source, row_count, imported_at) VALUES (?, ?, ?)",
            (source, len(rows), clock.now),
        )
    return planned


def _bring_level(conn: sqlite3.Connection, app_id: int, row: Row, clock: tracker.Clock) -> None:
    """Move the application to the tracker's status and applied date."""
    app = next(a for a in tracker.applications(conn) if a["id"] == app_id)
    sent = row.applied_on and row.status not in ("approved", "skipped")
    if sent and not app["applied_on"] and app["status"] != "applied":
        tracker.set_status(
            conn, app_id, "applied", clock,
            occurred_on=row.applied_on, note="Tracker: sent on this date", correction=True,
        )  # fmt: skip
        app["status"] = "applied"
    if not _agrees(app, row):
        tracker.set_status(
            conn, app_id, row.status, clock,
            note=f"Tracker says {row.values['status']}; the day it changed isn't recorded there",
            correction=True,
        )  # fmt: skip
    if row.applied_on and app["applied_on"] and app["applied_on"] != row.applied_on:
        tracker.record_grade(
            conn, app_id, clock, application={"sent_on": row.applied_on}, role={},
            note=f"Tracker says this was sent on {row.applied_on}, not {app['applied_on']}",
        )  # fmt: skip


def _details(
    conn: sqlite3.Connection, app_id: int, row: Row, clock: tracker.Clock, currency: str
) -> None:
    values = row.values
    grade, reason = grade_of(values.get("fit"))
    pay_note = str(values.get("pay") or "")
    low, high = _thousands(values.get("pay_low")), _thousands(values.get("pay_high"))
    role = {}
    if low and high:
        about = f"{pay_note} {values.get('notes') or ''}".lower()
        role = {
            "pay_min": min(low, high),
            "pay_max": max(low, high),
            "pay_currency": currency,
            "pay_period": "year",
            "pay_basis": "ote" if re.search(r"on-target earnings|\bote\b", about) else "base",
            "pay_estimated": int(bool(re.search(r"\best\b|\bestimated?\b", pay_note.lower()))),
        }
    tracker.record_grade(
        conn,
        app_id,
        clock,
        application={"grade": grade, "grade_reason": reason, "category": values.get("category")},
        role=role,
        note=None,
    )
    long = [str(values["notes"])] if values.get("notes") else []
    fields = {}
    for key in KEPT:
        text = str(values.get(key) or "").strip()
        if len(text) > tracker.CUSTOM_FIELD_MAX:
            long.append(f"{key.replace('_', ' ').capitalize()}: {text}")
            text = text[: tracker.CUSTOM_FIELD_MAX - 3] + "..."
        fields["pay_note" if key == "pay" else key] = text
    current = tracker.custom_fields(conn).get(app_id, {})
    fields = {k: v for k, v in fields.items() if (current.get(k) or "") != v}
    for key, text in fields.items():
        tracker.store_field(conn, app_id, key, text or None, clock)
    held = {r["note"] for r in conn.execute(
        "SELECT note FROM events WHERE application_id = ?", (app_id,))}  # fmt: skip
    for text in long:
        if text not in held:
            tracker.add_note(conn, app_id, text, clock)


def first_import(conn: sqlite3.Connection) -> bool:
    return conn.execute("SELECT 1 FROM tracker_imports LIMIT 1").fetchone() is None
