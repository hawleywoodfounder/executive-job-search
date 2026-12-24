"""Recruiters, referrals and warm outreach, tracked apart from applications."""

from __future__ import annotations

import sqlite3

from jobsearch import model
from jobsearch.db import transaction
from jobsearch.errors import JobsearchError
from jobsearch.tracker import Clock, check_date


class PeopleError(JobsearchError):
    pass


def add(
    conn: sqlite3.Connection,
    name: str,
    kind: str,
    clock: Clock,
    *,
    company: str | None = None,
    application_id: int | None = None,
) -> int:
    """Add a person. The same name at the same company is the same person."""
    if kind not in model.PERSON_KINDS:
        raise PeopleError(f"kind must be one of {', '.join(model.PERSON_KINDS)}, not {kind!r}")
    if not name.strip():
        raise PeopleError("a person needs a name")
    key = model.name_key(name)
    company_key = model.company_key(company) if company else ""
    with transaction(conn):
        found = conn.execute(
            "SELECT id FROM people WHERE key = ? AND company_key = ?", (key, company_key)
        ).fetchone()
        if found:
            raise PeopleError(f"{name.strip()} is already person {found['id']}")
        if (
            application_id is not None
            and not conn.execute(
                "SELECT 1 FROM applications WHERE id = ?", (application_id,)
            ).fetchone()
        ):
            raise PeopleError(f"no application {application_id}")
        return conn.execute(
            "INSERT INTO people (name, key, company, company_key, kind, application_id, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (name.strip(), key, company, company_key, kind, application_id, clock.now),
        ).lastrowid


def _person(conn: sqlite3.Connection, person_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM people WHERE id = ?", (person_id,)).fetchone()
    if row is None:
        raise PeopleError(f"no person {person_id}")
    return row


def log(
    conn: sqlite3.Connection,
    person_id: int,
    kind: str,
    clock: Clock,
    *,
    occurred_on: str | None = None,
    note: str | None = None,
    next_step: str | None = None,
    next_on: str | None = None,
) -> int:
    """Record something that happened, and what comes next.

    Anything that happened settles the step before it, so an old follow-up
    never stays due.
    """
    if kind not in model.PERSON_EVENTS:
        raise PeopleError(f"event must be one of {', '.join(model.PERSON_EVENTS)}, not {kind!r}")
    if kind == "note" and not (note or "").strip():
        raise PeopleError("a note needs text")
    with transaction(conn):
        _person(conn, person_id)
        event = conn.execute(
            "INSERT INTO people_events (person_id, kind, note, occurred_on, recorded_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (person_id, kind, note, check_date(occurred_on or clock.today), clock.now),
        ).lastrowid
        if kind != "note" or next_step or next_on:
            conn.execute(
                "UPDATE people SET next_step = ?, next_on = ? WHERE id = ?",
                (next_step, check_date(next_on) if next_on else None, person_id),
            )
        return event


def listing(conn: sqlite3.Connection, kind: str | None = None) -> list[dict]:
    """Everyone, with their latest event. The next step due soonest comes first."""
    rows = conn.execute(
        "SELECT p.id, p.name, p.company, p.kind, p.application_id, p.next_step, p.next_on,"
        " e.kind AS last_event, e.occurred_on AS last_on, e.note AS last_note FROM people p"
        " LEFT JOIN people_events e ON e.id = (SELECT id FROM people_events"
        "   WHERE person_id = p.id AND kind != 'note' ORDER BY occurred_on DESC, id DESC LIMIT 1)"
        " WHERE ? IS NULL OR p.kind = ? ORDER BY p.next_on IS NULL, p.next_on, p.id",
        (kind, kind),
    )
    return [dict(row) for row in rows]


def counts(conn: sqlite3.Connection) -> dict[str, int]:
    """Progress on the two targets: people reached out to, and recruiter calls held."""
    outreaches = conn.execute(
        "SELECT count(DISTINCT p.id) FROM people p JOIN people_events e ON e.person_id = p.id"
        " WHERE e.kind = 'sent' AND p.kind IN ('outreach', 'referral')"
    ).fetchone()[0]
    calls = conn.execute(
        "SELECT count(*) FROM people p JOIN people_events e ON e.person_id = p.id"
        " WHERE e.kind = 'call' AND p.kind = 'recruiter'"
    ).fetchone()[0]
    return {"outreaches": outreaches, "recruiter_calls": calls}


def due(conn: sqlite3.Connection, today: str) -> list[dict]:
    return [p for p in listing(conn) if p["next_on"] and p["next_on"] <= today]
