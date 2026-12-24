"""Turning a blank spreadsheet into a live tracker.

Claude makes the blank one through its connector and passes on its IDs. This
module works out the updates that lay out every sheet the sync and the desk
need, in two parts so the user sees Start Here first. Each part is worked out
from what the spreadsheet has, so running it again never repeats one.
"""

from __future__ import annotations

import os
from typing import Any

from jobsearch import desk, live, sync
from jobsearch.errors import JobsearchError
from jobsearch.prefs import Goals

APPLICATIONS, FUNNEL = "Applications", "Funnel"
# The cells of the funnel the sync reads and writes.
CELLS = {"applications_cell": "C2", "outreaches_cell": "C3", "recruiter_calls_cell": "C4"}
FIRST = (desk.START, desk.REVIEW, desk.QUESTIONS, desk.REPORT)
_WIDTHS = {
    "company": 150, "role": 230, "status": 130, "date_applied": 110, "next_step": 260,
    "contact": 160, "pay": 190, "fit": 280, "resume_file": 260, "notes": 320, "response": 140,
    "pay_low": 100, "pay_high": 100, "grade_points": 100,
}  # fmt: skip


class NewTrackerError(JobsearchError):
    pass


def _time_zone() -> str | None:
    """This computer's time zone by name, so TODAY() is the user's today."""
    try:
        _, found, name = os.path.realpath("/etc/localtime").rpartition("zoneinfo/")
    except OSError:
        return None
    return name if found and "/" in name else None


def _applications() -> list[dict]:
    names = tuple((sync.HEADINGS[key], width) for key, width in _WIDTHS.items())
    return desk._new_tab(desk.Tab(APPLICATIONS, names))


def _count(*labels: str) -> str:
    return "=" + "+".join(f'COUNTIF({APPLICATIONS}!C:C,"{label}")' for label in labels)


def _funnel(goals: Goals) -> list[dict]:
    talks = ("Recruiter screen", "Interviewing", "Offer")
    typed = "Claude adds each person you tell it about. You can type a higher number."
    stages: list[tuple[str, int, Any, str]] = [
        ("Applications sent", goals.applications, _count(*sync.SENT),
         "Every role at Applied or later, including Rejected."),
        ("Warm outreaches sent", goals.outreaches, None, typed),
        ("Recruiter calls", goals.recruiter_calls, None, typed),
        ("First conversations", goals.first_conversations, _count(*talks),
         "Roles at Recruiter screen or later."),
        ("Interviews", goals.interviews, _count(*talks[1:]), "Roles at Interviewing or later."),
        ("Offers", goals.offers, _count(talks[2]), "Roles at Offer."),
    ]  # fmt: skip
    rows: list[list[Any]] = [
        [name, target or None, actual, f'=IF(N(B{n})=0,"",N(C{n})/B{n})', how]
        for n, (name, target, actual, how) in enumerate(stages, start=2)
    ]
    waits = (
        ("Waiting over 7 days", "Pending 7+ days", "Sent more than 7 days ago with no reply."),
        ("Waiting 7 days or less", "Applied, waiting", "Sent in the last 7 days."),
        ("Turned down", "Rejected", "Roles at Rejected."),
        ("In process", "In process", "Roles at Recruiter screen, Interviewing or Offer."),
    )
    rows += [
        [name, None, f'=COUNTIF({APPLICATIONS}!K:K,"{label}")', None, how]
        for name, label, how in waits
    ]
    columns = (("Stage", 200), ("Target", 90), ("Actual", 90), ("% of target", 110),
               ("How it's counted", 420))  # fmt: skip
    return [
        *desk._new_tab(desk.Tab(FUNNEL, columns)),
        {"kind": "writeCells", "sheet": FUNNEL, "topLeft": "A2", "rows": rows},
        {"kind": "formatCells", "sheet": FUNNEL, "ranges": [f"D2:D{len(rows) + 1}"],
         "format": {"numberFormat": {"pattern": "0%"}}},
    ]  # fmt: skip


def edits(cells: live.Live, start_rows: list[list[Any]], goals: Goals) -> list[dict]:
    """The next part to send, or nothing once every sheet is there."""
    missing = [name for name in FIRST if name not in cells.sizes]
    if missing:
        blank = [name for name, size in cells.sizes.items() if not any(size)]
        if missing != list(FIRST) or len(cells.sizes) != 1 or not blank:
            raise NewTrackerError(
                "this spreadsheet already has something in it. Make a new blank one, "
                "so nothing in it is changed."
            )
        rows = {name: start_rows if name == desk.START else [] for name in FIRST}
        found = desk.edits(cells, desk.Desk(rows=rows))
        # The sheet a new spreadsheet comes with becomes the first tab.
        assert found[0] == {"kind": "addSheet", "name": desk.START}
        found[0] = {"kind": "renameSheet", "sheet": blank[0], "name": desk.START}
        zone = _time_zone()
        return ([{"kind": "setTimeZone", "timeZone": zone}] if zone else []) + found
    found = [] if APPLICATIONS in cells.sizes else _applications()
    # Its formulas count the other sheet, which has to be there first.
    return found + ([] if FUNNEL in cells.sizes else _funnel(goals))
