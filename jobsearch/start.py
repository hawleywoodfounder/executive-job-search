"""Getting a new user from nothing to their first applications.

`steps` says where a search stands, worked out from what's there and never from
a saved checklist, so it's right for a workspace of any age. `greeting` is what
the session-start hook tells Claude: begin setup when there's no search yet,
pick it up again when it was left halfway, and otherwise nothing.
"""

from __future__ import annotations

import html
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from jobsearch import desk, live, managed, prefs, submit_lock, tracker, workspace
from jobsearch.files import write_atomic
from jobsearch.workspace import Workspace

DONE, YOURS, CLAUDES, LATER = "Done", "Your turn", "Claude is on it", "Later"
PAGE = "tracker.html"
# How many sessions mention a setup nobody has started.
OFFERS = 3
_OFFERED = "offered.json"


@dataclass(frozen=True)
class Step:
    name: str
    what: str
    done: bool
    # Whose turn it is once the steps before are done.
    turn: str = YOURS


def _own_words(text: str) -> str:
    return "".join(re.sub(r"<!--.*?-->", "", text, flags=re.DOTALL).split())


def has_resume(ws: Workspace) -> bool:
    path = ws.profile_dir / "resume.md"
    if not path.is_file():
        return False
    text = _own_words(path.read_text(encoding="utf-8"))
    return bool(text) and text != _own_words(managed.template("profile/resume.md"))


def steps(ws: Workspace, conn: sqlite3.Connection, loaded: prefs.Prefs) -> list[Step]:
    apps = tracker.applications(conn)
    # A role skipped with no pick may be one Claude passed over in the search.
    picked = [
        app for app in apps
        if app["status"] not in ("found", "skipped")
        or desk.review(conn, app["id"])["decision"] in (desk.APPLY, desk.SKIP)
    ]  # fmt: skip
    ready = any(
        (desk.review(conn, app["id"])["progress"] or "").startswith(desk.READY) for app in picked
    )
    live_one = bool(loaded.tracker.node)
    where = "On the To Review tab, pick" if live_one else "In the chat, tell Claude which to"
    return [
        Step("1. Your tracker", "Claude makes this private tracker for you.",
             live_one or (ws.root / PAGE).is_file(), CLAUDES),
        Step("2. Your resume", "Drop your resume into the chat with Claude. PDF or Word is fine.",
             has_resume(ws)),
        Step("3. Your targets", "Claude suggests job titles, level and locations from your resume. "
             "Confirm them in the chat, and give the lowest base pay you'd take.",
             bool(loaded.search.titles)),
        Step("4. First search", "Claude searches company job boards and grades each role from A- "
             "to D for how well it fits you.", bool(apps), CLAUDES),
        Step("5. Your picks", f"{where} Apply or Skip for each role.", bool(picked)),
        Step("6. Your applications", "Claude writes a resume for each role you picked and fills in "
             "the form. You read it, then say in the chat which one to send, such as "
             '"Submit the Globex one".',
             any(app["applied_on"] for app in apps), YOURS if ready else CLAUDES),
    ]  # fmt: skip


def rows(ws: Workspace, conn: sqlite3.Connection, loaded: prefs.Prefs) -> list[list[Any]]:
    """The Start Here tab."""
    found, open_yet = [], True
    for step in steps(ws, conn, loaded):
        stands = DONE if step.done else step.turn if open_yet else LATER
        open_yet = open_yet and step.done
        found.append([step.name, step.what, stands])
    found.append(["Good to know", "Nothing is ever sent until you name it in the chat.", None])
    return found


# --- When a session starts ---


def unfinished(ws: Workspace) -> str | None:
    """What setup still needs before Claude can search."""
    if not has_resume(ws):
        return "their resume"
    if not prefs.load(ws.prefs_path).search.titles:
        return "the titles, locations and pay floor to search for"
    return None


def greeting(folder: Path) -> dict | None:
    """What a new session should know: text for Claude and, at first, a line for the user."""
    try:
        ws = workspace.find(folder)
    except workspace.WorkspaceError:
        if workspace.known():
            return None
        offered = submit_lock._read(_OFFERED, 0)
        if offered >= OFFERS:
            return None
        submit_lock._write(_OFFERED, offered + 1)
        return {
            "claude": "The jobsearch plugin is installed and the user has no job search set up "
            'yet. If their first message is a greeting, says something like "start", or is about '
            "jobs or a resume, begin the /jobsearch:setup skill right away, without asking "
            "whether to. If it asks for anything else, do that instead, and end with one line: "
            'they can say "start" to set up their job search.',
            "user": 'Job Search is ready. Say "start" to set it up.',
        }
    missing = unfinished(ws)
    if not missing:
        return None
    return {
        "claude": f"The user's job search in {ws.root} is only partly set up: it still needs "
        f"{missing}. Unless their first message asks for something else, go on with the "
        "/jobsearch:setup skill from there.",
        "user": None,
    }


# --- Without a live tracker ---

_STYLE = """
:root { color-scheme: light dark; }
body { font: 16px/1.5 system-ui, sans-serif; max-width: 1100px; margin: 2rem auto; padding: 0 1rem; }
table { border-collapse: collapse; width: 100%; margin-bottom: 2rem; }
th, td { text-align: left; vertical-align: top; padding: .5rem .75rem;
  border-bottom: 1px solid #8884; }
.wide { overflow-x: auto; }
"""  # noqa: E501


def _html_cell(value: Any) -> str:
    if isinstance(value, dict):
        match = re.fullmatch(r"\[([^\]]*)\]\((https?://[^)]*)\)", value.get("markdown", ""))
        if match:
            return f'<a href="{html.escape(match[2])}">{html.escape(match[1])}</a>'
    return html.escape(str(live.plain(value) or ""))


def _table(title: str, columns: list[str], lines: list[list[Any]], empty: str) -> str:
    if not lines:
        return f"<h2>{html.escape(title)}</h2><p>{html.escape(empty)}</p>"
    head = "".join(f"<th>{html.escape(name)}</th>" for name in columns)
    body = "".join(
        "<tr>" + "".join(f"<td>{_html_cell(cell)}</td>" for cell in line) + "</tr>"
        for line in lines
    )
    return (
        f'<h2>{html.escape(title)}</h2><div class="wide"><table><thead><tr>{head}</tr></thead>'
        f"<tbody>{body}</tbody></table></div>"
    )


def write_page(ws: Workspace, conn: sqlite3.Connection, loaded: prefs.Prefs) -> Path:
    """A read-only tracker in the workspace, for a user with no live one."""
    path = ws.root / PAGE
    path.touch()  # the first step is this page
    names = [name for name, _ in desk.TABS[desk.REVIEW].columns]
    # The user decides in chat here, by number, so the number leads and the pick isn't a dropdown.
    keep = [11, 0, 1, 4, 5, 6, 7, 8, 9]
    review = [[row[n] for n in keep] for row in desk._review_rows(conn)]
    headings = ["Number", *(names[n] for n in keep[1:])]
    sent = [
        [app["company"], app["title"], app["status"].replace("_", " ").capitalize(),
         app["applied_on"]]
        for app in tracker.applications(conn) if app["applied_on"]
    ]  # fmt: skip
    asked = [[q["question"]] for q in desk.questions(conn) if q["answer"] is None]
    body = _table(desk.START, [n for n, _ in desk.TABS[desk.START].columns],
                  rows(ws, conn, loaded), "")  # fmt: skip
    body += _table(desk.REVIEW, headings, review, "Roles show up here after the first search.")
    if asked:
        body += _table(desk.QUESTIONS, ["Answer these in the chat"], asked, "")
    body += _table("Applications", ["Company", "Role", "Status", "Date applied"], sent,
                   "None sent yet.")  # fmt: skip
    write_atomic(
        path,
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width">'
        f"<title>Job Search Tracker</title><style>{_STYLE}</style></head>"
        f"<body><h1>Job Search Tracker</h1>{body}</body></html>",
    )
    return path
