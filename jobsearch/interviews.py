"""Interviews: when they happened, what was claimed in them, and objections raised."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from jobsearch import claims, model
from jobsearch.db import transaction
from jobsearch.errors import JobsearchError
from jobsearch.tracker import Clock, check_date


class InterviewError(JobsearchError):
    pass


def _application(conn: sqlite3.Connection, application_id: int) -> None:
    if (
        conn.execute("SELECT 1 FROM applications WHERE id = ?", (application_id,)).fetchone()
        is None
    ):
        raise InterviewError(f"no application {application_id}")


def _inside(root: Path, name: str | None) -> str | None:
    """A file's path relative to the workspace. Transcripts stay in the workspace."""
    if name is None:
        return None
    path = (root / name).resolve()
    if not path.is_file():
        raise InterviewError(f"{name} doesn't exist")
    try:
        return path.relative_to(root.resolve()).as_posix()
    except ValueError:
        raise InterviewError(f"{name} is outside the workspace; copy it in first") from None


def add(
    conn: sqlite3.Connection,
    root: Path,
    application_id: int,
    clock: Clock,
    *,
    held_on: str | None = None,
    round_: str | None = None,
    interviewers: str | None = None,
    transcript: str | None = None,
) -> int:
    with transaction(conn):
        _application(conn, application_id)
        return conn.execute(
            "INSERT INTO interviews (application_id, held_on, round, interviewers, transcript,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (
                application_id, check_date(held_on or clock.today), round_, interviewers,
                _inside(root, transcript), clock.now,
            ),
        ).lastrowid  # fmt: skip


def update(
    conn: sqlite3.Connection,
    root: Path,
    interview_id: int,
    *,
    grade: str | None = None,
    debrief: str | None = None,
    transcript: str | None = None,
) -> None:
    if grade is not None and grade not in model.GRADES:
        raise InterviewError(f"grade must be one of {', '.join(model.GRADES)}, not {grade!r}")
    values = {
        "grade": grade,
        "debrief": _inside(root, debrief),
        "transcript": _inside(root, transcript),
    }
    values = {key: value for key, value in values.items() if value is not None}
    if not values:
        raise InterviewError("give --grade, --debrief or --transcript")
    with transaction(conn):
        _interview(conn, interview_id)
        names = ", ".join(f"{name} = ?" for name in values)
        conn.execute(
            f"UPDATE interviews SET {names} WHERE id = ?", (*values.values(), interview_id)
        )


def _interview(conn: sqlite3.Connection, interview_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM interviews WHERE id = ?", (interview_id,)).fetchone()
    if row is None:
        raise InterviewError(f"no interview {interview_id}")
    return row


def listing(conn: sqlite3.Connection, application_id: int | None = None) -> list[dict]:
    rows = conn.execute(
        "SELECT i.*, c.name AS company, r.title FROM interviews i"
        " JOIN applications a ON a.id = i.application_id JOIN roles r ON r.id = a.role_id"
        " JOIN companies c ON c.id = r.company_id"
        " WHERE ? IS NULL OR i.application_id = ? ORDER BY i.held_on, i.id",
        (application_id, application_id),
    )
    return [dict(row) for row in rows]


def read_claims(path: Path) -> list[dict]:
    """The transcript auditor's reply: one JSON object per line."""
    found = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        raise InterviewError(f"{path} doesn't exist") from None
    for number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            raise InterviewError(f"line {number} isn't JSON") from None
        if not isinstance(item, dict) or not str(item.get("claim") or "").strip():
            raise InterviewError(f"line {number} has no claim")
        if item.get("verdict") not in model.VERDICTS:
            raise InterviewError(
                f"line {number}: verdict must be one of {', '.join(model.VERDICTS)}"
            )
        found.append(item)
    if not found:
        raise InterviewError(f"{path} has no claims")
    return found


def log_claims(
    conn: sqlite3.Connection, profile_dir: Path, interview_id: int, items: list[dict], clock: Clock
) -> list[dict]:
    """Record what was claimed. The mechanical check can only make a verdict worse.

    A claim marked as a match is downgraded when its words are on the "Not to
    claim" list, or when it holds a number the profile doesn't.
    """
    facts, _ = claims.load_facts(profile_dir)
    barred = claims.load_forbidden(profile_dir)
    recorded = []
    with transaction(conn):
        interview = _interview(conn, interview_id)
        if conn.execute(
            "SELECT 1 FROM spoken_claims WHERE interview_id = ? LIMIT 1", (interview_id,)
        ).fetchone():
            raise InterviewError(f"interview {interview_id} already has its claims logged")
        for item in items:
            verdict, note = item["verdict"], item.get("note") or ""
            report = claims.check(f"{item['claim']}\n{item.get('quote') or ''}", facts,
                                  forbidden=barred)  # fmt: skip
            if report.forbidden:
                verdict = "mismatch"
                note = f"Not to claim: {report.forbidden[0]['rule']['text']}. {note}".strip()
            elif verdict == "match" and report.untraced:
                verdict = "unsupported"
                numbers = ", ".join(dict.fromkeys(u["text"] for u in report.untraced))
                note = f"Not in the profile: {numbers}. {note}".strip()
            row = {
                "claim": str(item["claim"]).strip(),
                "quote": item.get("quote"),
                "heard_by": item.get("heard_by") or interview["interviewers"],
                "verdict": verdict,
                "source": item.get("source"),
                "note": note or None,
            }
            conn.execute(
                "INSERT INTO spoken_claims (interview_id, claim, quote, heard_by, verdict, source,"
                " note, recorded_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (interview_id, *row.values(), clock.now),
            )
            recorded.append(row)
    return recorded


def spoken(
    conn: sqlite3.Connection, *, application_id: int | None = None, problems: bool = False
) -> list[dict]:
    """Claims made out loud, mismatches first, then newest interviews first."""
    rows = conn.execute(
        "SELECT s.id, s.claim, s.quote, s.heard_by, s.verdict, s.source, s.note,"
        " i.id AS interview_id, i.held_on, i.application_id, c.name AS company, r.title"
        " FROM spoken_claims s JOIN interviews i ON i.id = s.interview_id"
        " JOIN applications a ON a.id = i.application_id JOIN roles r ON r.id = a.role_id"
        " JOIN companies c ON c.id = r.company_id"
        " WHERE (? IS NULL OR i.application_id = ?) AND (NOT ? OR s.verdict != 'match')"
        " ORDER BY CASE s.verdict WHEN 'mismatch' THEN 0 WHEN 'unsupported' THEN 1 ELSE 2 END,"
        " i.held_on DESC, s.id",
        (application_id, application_id, problems),
    )
    return [dict(row) for row in rows]


def add_objection(
    conn: sqlite3.Connection,
    application_id: int,
    objection: str,
    clock: Clock,
    *,
    raised_by: str | None = None,
    raised_on: str | None = None,
    interview_id: int | None = None,
    answer: str | None = None,
) -> int:
    if not objection.strip():
        raise InterviewError("an objection needs text")
    with transaction(conn):
        _application(conn, application_id)
        if (
            interview_id is not None
            and _interview(conn, interview_id)["application_id"] != application_id
        ):
            raise InterviewError(f"interview {interview_id} is for another application")
        return conn.execute(
            "INSERT INTO objections (application_id, interview_id, objection, raised_by, raised_on,"
            " answer, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                application_id, interview_id, objection.strip(), raised_by,
                check_date(raised_on or clock.today), answer, clock.now,
            ),
        ).lastrowid  # fmt: skip


def answer_objection(conn: sqlite3.Connection, objection_id: int, answer: str) -> None:
    with transaction(conn):
        done = conn.execute(
            "UPDATE objections SET answer = ? WHERE id = ?", (answer.strip() or None, objection_id)
        )
        if not done.rowcount:
            raise InterviewError(f"no objection {objection_id}")


def objections(conn: sqlite3.Connection, application_id: int | None = None) -> list[dict]:
    rows = conn.execute(
        "SELECT o.*, c.name AS company, r.title FROM objections o"
        " JOIN applications a ON a.id = o.application_id JOIN roles r ON r.id = a.role_id"
        " JOIN companies c ON c.id = r.company_id"
        " WHERE ? IS NULL OR o.application_id = ? ORDER BY c.name, o.raised_on, o.id",
        (application_id, application_id),
    )
    return [dict(row) for row in rows]
