"""When to follow up on each application, kept in its "next step" text.

The next step is what the user reads on their tracker, so the date lives there
and nowhere else: "Wait for response; follow up Jan 5."
"""

from __future__ import annotations

import re
import sqlite3
from datetime import date, timedelta

from jobsearch import model, tracker

MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_DATE = re.compile(rf"\b({'|'.join(MONTHS)})[a-z]*\.?\s+(\d{{1,2}})\b", re.IGNORECASE)
_PLAN = re.compile(r"\bfollow[ -]up\b[^.;]*", re.IGNORECASE)
_NEVER = re.compile(r"\b(?:do not|don't|never) follow[ -]up\b", re.IGNORECASE)

# The field that says when a recruiter note was drafted.
NOTE = "recruiter_note"
# Long enough that a weekend, or a morning the computer was off, misses none.
NEW_FOR = timedelta(days=4)


def short(day: str | date) -> str:
    day = date.fromisoformat(day) if isinstance(day, str) else day
    return f"{MONTHS[day.month - 1]} {day.day}"


def add_business_days(start: date, days: int) -> date:
    """`days` weekdays after `start`. Public holidays count as working days."""
    while days > 0:
        start += timedelta(days=1)
        days -= start.weekday() < 5
    return start


def _nearest(month: int, day: int, near: date) -> date | None:
    """That day in whichever year puts it closest to `near`."""
    found = []
    for year in (near.year - 1, near.year, near.year + 1):
        try:
            found.append(date(year, month, day))
        except ValueError:
            continue
    return min(found, key=lambda d: abs(d - near), default=None)


def due_on(next_step: str | None, applied_on: str | None, days: int) -> date | None:
    """When to follow up: the date in the next step, or `days` after applying."""
    text = next_step or ""
    if not applied_on or _NEVER.search(text):
        return None
    applied = date.fromisoformat(applied_on)
    dates = []
    for plan in _PLAN.finditer(text):
        for month, day in _DATE.findall(plan.group()):
            when = _nearest(MONTHS.index(month[:3].title()) + 1, int(day), applied)
            if when and when >= applied:
                dates.append(when)
    return max(dates) if dates else add_business_days(applied, days)


def listing(conn: sqlite3.Connection, days: int) -> list[dict]:
    """Applications waiting on a reply that have a follow-up date, soonest first."""
    fields = tracker.custom_fields(conn)
    found = []
    for app in tracker.applications(conn):
        if app["status"] != "applied":
            continue
        step = fields.get(app["id"], {}).get("next_step")
        due = due_on(step, app["applied_on"], days)
        if due:
            found.append(
                {
                    "application_id": app["id"],
                    "company": app["company"],
                    "title": app["title"],
                    "grade": app["grade"],
                    "due_on": due.isoformat(),
                    "next_step": step,
                }
            )
    return sorted(found, key=lambda item: (item["due_on"], item["application_id"]))


def notes_due(conn: sqlite3.Connection, today: date, backlog: int) -> list[dict]:
    """Applications to draft a recruiter note for: every new one, then the best of the rest.

    An application gets one note. Ones the user said not to follow up on, and
    ones at a company the posting didn't name, get none.
    """
    fields = tracker.custom_fields(conn)
    order = {grade: i for i, grade in enumerate(("A", *model.GRADES))}
    new, older = [], []
    for app in tracker.applications(conn):
        own = fields.get(app["id"], {})
        if app["status"] != "applied" or not app["applied_on"] or own.get(NOTE):
            continue
        if _NEVER.search(own.get("next_step") or "") or app["company"].startswith("Unnamed"):
            continue
        item = {
            "application_id": app["id"],
            "company": app["company"],
            "title": app["title"],
            "grade": app["grade"],
            "applied_on": app["applied_on"],
            "contact": own.get("contact"),
            "new": today - date.fromisoformat(app["applied_on"]) <= NEW_FOR,
        }
        (new if item["new"] else older).append(item)
    new.sort(key=lambda a: (a["applied_on"], a["application_id"]))
    # Within a grade, the latest application is the likeliest to still be open.
    older.sort(key=lambda a: (a["applied_on"], a["application_id"]), reverse=True)
    older.sort(key=lambda a: order.get(a["grade"], len(order)))
    return new + older[:backlog]


def next_step(status: str, on: str, days: int) -> str | None:
    """The next step a new status calls for, or None to leave the user's own."""
    day = short(on)
    return {
        "applied": f"Wait for response; follow up "
        f"{short(add_business_days(date.fromisoformat(on), days))}.",
        "rejected": f"Closed. Rejected {day}.",
        "no_response": f"Closed. No response by {day}.",
        "withdrawn": f"Closed. Withdrawn {day}.",
        "skipped": f"None. Skipped {day}.",
    }.get(status)
