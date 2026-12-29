"""The tabs of the live tracker where the user reviews roles, answers and edits.

Each run reads what the user picked, acts on it here, and works out the one
update that brings the tabs up to date. Whatever the user typed and hasn't
submitted yet is written back as it was. The update names the revision it was
worked out from, so it's refused if they typed something meanwhile.

A pick on a tab never sends an application. That takes the user's own message:
see `submit_lock`.
"""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from typing import Any

from jobsearch import entries, live, model, tracker, watchlist
from jobsearch.followups import short

START = "Start Here"
REVIEW, QUESTIONS, REPORT = "To Review", "Questions", "Daily Report"
WATCH = "Companies to Watch"
FACTS, RULES = "Fact Bank", "Applied Rules"
# These hold what the user would never want strangers to read.
PRIVATE = (FACTS, RULES)
APPLY, SKIP, LATER = "Apply", "Skip", "Ask me later"
SUBMIT, REMOVE = "Submit changes", "Remove this"
READY = "Ready to submit"
# How a progress line starts. The next step on the main sheet follows it, as long as
# it still says something the plugin wrote.
PROGRESS = (READY, "Resume built", "Form filled", "Needs you", "Can't start")
STEPS = ("Approved. Build the resume.", "Resume ready.", *PROGRESS)
UNSAVED = "Not saved yet: pick Submit changes"
# How long an answered question stays in view.
SHOWN_FOR = timedelta(days=7)


@dataclass(frozen=True)
class Tab:
    name: str
    # Each column's heading and width.
    columns: tuple[tuple[str, int], ...]
    # The column with a dropdown, counted from 1, and its options.
    pick: int = 0
    options: tuple[tuple[str, str], ...] = ()
    # Blank rows with the dropdown, for the user to add their own.
    spare: int = 0


_SAVE = ((SUBMIT, "green"),)
TABS = {
    tab.name: tab
    for tab in (
        # Only on trackers the plugin made: it's never added to a user's own.
        Tab(START, (("Step", 170), ("What happens", 460), ("Where it stands", 140))),
        Tab(REVIEW, (("Company", 150), ("Role", 230), ("Category", 140), ("Your pick", 130),
                     ("Grade", 60), ("Pay", 190), ("Job link", 90), ("Pros", 300), ("Cons", 300),
                     ("Progress", 230), ("Resume file", 260), ("ID", 50)),
            4, ((APPLY, "green"), (SKIP, "red"), (LATER, "gray"))),
        Tab(QUESTIONS, (("Question", 380), ("Your answer", 380), ("Submit", 140), ("About", 200),
                        ("Asked", 80), ("Result", 240), ("ID", 50)), 3, _SAVE),
        Tab(REPORT, (("Section", 170), ("What", 640))),
        Tab(WATCH, (("Company", 180), ("What they do", 300), ("Latest funding", 220),
                    ("Careers page", 110), ("Submit", 140), ("Last checked", 100),
                    ("Result", 240), ("Key", 80)), 5, (*_SAVE, (REMOVE, "red")), 10),
        Tab(FACTS, (("Section", 240), ("Fact", 560), ("Submit", 140), ("Result", 240),
                    ("Key", 80)), 3, (*_SAVE, (REMOVE, "red")), 10),
        Tab(RULES, (("Applies to", 180), ("Rule", 560), ("Submit", 140), ("Result", 240),
                    ("Key", 80)), 3, (*_SAVE, (REMOVE, "red")), 10),
    )
}  # fmt: skip


@dataclass
class Desk:
    """What a run found, and what every tab should say."""

    events: list[str] = field(default_factory=list)
    rows: dict[str, list[list[Any]]] = field(default_factory=dict)
    # New text for the profile files.
    files: dict[str, str] = field(default_factory=dict)
    # The companies to watch, when the user changed them.
    watch: list[watchlist.Company] | None = None


def _area(cells: live.Live, tab: Tab) -> tuple[int, int, int, int]:
    last, right = cells.sizes[tab.name]
    return (1, max(1, last), 1, min(len(tab.columns), max(1, right)))


def _missing(cells: live.Live, tab: Tab) -> int | None:
    """The column, counted from 1, that a tab made by an older version doesn't have."""
    names = [name for name, _ in tab.columns]
    now = [entries.flat(live.plain(cells.cell(tab.name, 1, n))) for n in range(1, len(names))]
    if now == names[:-1]:
        return None
    return next((n for n in range(1, len(names)) if names[: n - 1] + names[n:] == now), None)


def shown(private: bool) -> list[Tab]:
    return [tab for tab in TABS.values() if private or tab.name not in PRIVATE]


def needs(cells: live.Live, private: bool) -> list[dict]:
    """The reads of these tabs still missing."""
    wanted = []
    for tab in shown(private):
        if tab.name in cells.sizes and not cells.has(tab.name, _area(cells, tab)):
            _, last, _, right = _area(cells, tab)
            area = f"A1:{live.column_letters(right)}{last}"
            wanted.append({"kind": "readCells", "sheet": tab.name, "range": area})
    return wanted


def _raw(cells: live.Live, tab: Tab) -> list[list[Any]]:
    if tab.name not in cells.sizes:
        return []
    width: list[int | None] = list(range(1, len(tab.columns) + 1))
    if gap := _missing(cells, tab):
        width = [*width[: gap - 1], None, *width[gap - 1 : -1]]
    return [
        [cells.cell(tab.name, row, column) if column else None for column in width]
        for row in range(2, _area(cells, tab)[1] + 1)
    ]


def _typed(cells: live.Live, tab: Tab) -> list[list[str]]:
    """What each row says, as one line of text a cell."""
    return [[entries.flat(live.plain(cell)) for cell in row] for row in _raw(cells, tab)]


def _number(text: str) -> int | None:
    match = re.fullmatch(r"(\d+)(?:\.0)?", text)
    return int(match.group(1)) if match else None


# --- Roles to review ---


def review(conn: sqlite3.Connection, app_id: int) -> dict:
    row = conn.execute("SELECT * FROM desk_reviews WHERE application_id = ?", (app_id,)).fetchone()
    names = ("pros", "cons", "progress", "decision")
    return {name: row[name] if row else None for name in names}


def keep_review(conn: sqlite3.Connection, app_id: int, **values: str | None) -> None:
    conn.execute("INSERT OR IGNORE INTO desk_reviews (application_id) VALUES (?)", (app_id,))
    for name, value in values.items():
        conn.execute(
            f"UPDATE desk_reviews SET {name} = ? WHERE application_id = ?", (value, app_id)
        )


def undecided(conn: sqlite3.Connection) -> list[dict]:
    """Roles that could still be sent, best grade first."""
    order = {grade: i for i, grade in enumerate(("A", *model.GRADES))}
    found = [
        app
        for app in tracker.applications(conn)
        if app["status"] == "approved" or (app["status"] == "found" and app["grade"])
    ]
    return sorted(found, key=lambda app: (order.get(app["grade"], len(order)), app["id"]))


def to_prepare(conn: sqlite3.Connection) -> list[dict]:
    """Roles the user picked Apply for that aren't ready for them yet."""
    from jobsearch.sync import unconfirmed  # the sync reads this module's tabs too

    found, aside = [], unconfirmed(conn)
    for app in undecided(conn):
        state = review(conn, app["id"])
        if app["id"] in aside:
            continue  # the user says it went out, so nothing is built or filled again
        if state["decision"] == APPLY and not (state["progress"] or "").startswith(READY):
            found.append(app)
    return found


def _picks(conn, cells, desk: Desk, clock: tracker.Clock, cap: int | None) -> None:
    apps = {app["id"]: app for app in undecided(conn)}
    for row in _typed(cells, TABS[REVIEW]):
        app, pick = apps.get(_number(row[11]) or 0), row[3]
        if app is None:
            continue
        name = f"{app['id']} {app['company']}: {app['title']}"
        before = review(conn, app["id"])["decision"]
        if pick == SKIP:
            tracker.set_status(conn, app["id"], "skipped", clock, note="Skipped on the tracker")
            keep_review(conn, app["id"], decision=SKIP, decided_at=clock.now)
            desk.events.append(f"Skipped {name}.")
        elif pick != (before or ""):
            if pick == APPLY and app["status"] == "found":
                try:
                    tracker.set_status(conn, app["id"], "approved", clock, cap=cap)
                except tracker.TrackerError as error:
                    keep_review(conn, app["id"], progress=f"Can't start: {error}")
                    desk.events.append(f"Couldn't approve {name}: {error}")
                    continue
            keep_review(conn, app["id"], decision=pick or None, decided_at=clock.now)
            desk.events.append(f"Picked {pick or 'nothing'} for {name}.")


def _next_steps(conn: sqlite3.Connection, clock: tracker.Clock) -> None:
    """Bring each role's next step on the main sheet along with its progress."""
    from jobsearch.sync import _cut, unconfirmed  # the sync reads this module's tabs too

    fields, aside = tracker.custom_fields(conn), unconfirmed(conn)
    for app in undecided(conn):
        progress = review(conn, app["id"])["progress"] or ""
        now = fields.get(app["id"], {}).get("next_step")
        if app["status"] != "approved" or app["id"] in aside or _cut(progress) == now:
            continue
        # A step in the user's own words stays.
        if progress.startswith(PROGRESS) and (not now or now.startswith(STEPS)):
            tracker.store_field(conn, app["id"], "next_step", _cut(progress), clock)


def _link(url: str | None, label: str = "Open job") -> Any:
    if not url or not re.match(r"https?://", url):
        return None
    safe = re.sub(r"[()\s\\]", lambda m: f"%{ord(m.group()):02X}", url)
    return {"markdown": f"[{label}]({safe})"}


def _review_rows(conn: sqlite3.Connection) -> list[list[Any]]:
    from jobsearch.sync import _pay_text, unconfirmed  # the sync reads this module's tabs too

    fields, rows, aside = tracker.custom_fields(conn), [], unconfirmed(conn)
    for app in undecided(conn):
        state, own = review(conn, app["id"]), fields.get(app["id"], {})
        waiting = "Waiting for your pick" if state["decision"] is None else None
        progress = waiting or state["progress"]
        if state["decision"] == APPLY:
            progress = state["progress"] or "Next: build the resume"
        if app["id"] in aside:
            progress = "Marked as sent. Name it in chat to confirm"
        rows.append([
            app["company"], app["title"], app["category"] or "Not set yet",
            state["decision"], app["grade"],
            own.get("pay_note") or _pay_text(app) or "Not posted", _link(app["url"]),
            state["pros"] or app["grade_reason"], state["cons"], progress,
            own.get("resume_file"), str(app["id"]),
        ])  # fmt: skip
    return rows


# --- Questions ---


def ask(conn, question: str, clock: tracker.Clock, app_id: int | None, about: str | None) -> int:
    question = entries.flat(question)
    if not question:
        raise entries.EntryError("a question needs text")
    same = conn.execute(
        "SELECT id FROM desk_questions WHERE question = ? AND application_id IS ?"
        " AND done_on IS NULL",
        (question, app_id),
    ).fetchone()
    if same:
        return same["id"]
    return conn.execute(
        "INSERT INTO desk_questions (application_id, about, question, asked_on)"
        " VALUES (?, ?, ?, ?)",
        (app_id, about, question, clock.today),
    ).lastrowid


def questions(conn: sqlite3.Connection) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM desk_questions ORDER BY id")]


def _answers(conn, cells, desk: Desk, clock: tracker.Clock) -> None:
    typed = {_number(row[6]): row for row in _typed(cells, TABS[QUESTIONS])}
    names = {app["id"]: f"{app['company']}: {app['title']}" for app in tracker.applications(conn)}
    today, rows = date.fromisoformat(clock.today), []
    for item in questions(conn):
        done = item["done_on"]
        row = typed.get(item["id"]) or [""] * 7
        draft, submitted = row[1], row[2] == SUBMIT
        result = item["result"]
        if submitted and draft and draft != (item["answer"] or ""):
            conn.execute(
                "UPDATE desk_questions SET answer = ?, answered_on = ?, done_on = NULL,"
                " result = NULL WHERE id = ?",
                (draft, clock.today, item["id"]),
            )
            desk.events.append(f"Answered question {item['id']}: {item['question']}")
            item |= {"answer": draft, "answered_on": clock.today}
            done = result = None
        if done and today - date.fromisoformat(done) > SHOWN_FOR:
            continue
        if draft and draft != (item["answer"] or ""):
            result = UNSAVED
        elif item["answer"] and not result:
            result = f"Received {short(item['answered_on'])}"
        elif submitted and not draft:
            result = "Type an answer first"
        rows.append([
            item["question"], draft or item["answer"], None,
            item["about"] or names.get(item["application_id"]), short(item["asked_on"]),
            result, str(item["id"]),
        ])  # fmt: skip
    # What's still open comes first.
    rows.sort(key=lambda r: bool(r[1]) and r[5] != UNSAVED)
    desk.rows[QUESTIONS] = rows


# --- Facts and rules ---


def _edits_to(cells, tab: Tab, text: str, desk: Desk, today: str) -> str:
    """Make the changes the user submitted, and lay out the tab to match."""
    rules, book = tab.name == RULES, entries.parse(text, rules=tab.name == RULES)
    keys = {entry.key: entry for entry in book.entries}
    results: dict[tuple[str, str], str] = {}
    drafts: dict[str, list[str]] = {}
    loose = []
    for group, words, pick, result, key in _typed(cells, tab):
        if not any((group, words, pick)):
            continue
        entry = keys.get(key)
        same = (
            entry and entry.text == words and (not rules or entry.group == (group or entry.group))
        )
        if same and pick != REMOVE:
            if result and result != UNSAVED:
                results[entry.group, entry.text] = result
            continue
        if entry and pick == REMOVE:
            text = entries.remove(text, _again(text, entry, rules))
            desk.events.append(f"Removed from {tab.name}: {entry.text}")
            continue
        if pick != SUBMIT:
            row = [group, words, None, UNSAVED if words else "Not saved: it's empty", key]
            if entry:
                drafts[key] = row
            elif words:
                loose.append([*row[:4], None])
            continue
        try:
            if entry:
                text = entries.replace(text, _again(text, entry, rules), group, words, rules=rules)
                desk.events.append(f"Changed in {tab.name}: {entry.text} -> {words}")
            elif key:
                raise entries.EntryError("The original changed since. Clear its key to add this")
            else:
                text = entries.add(text, group, words, rules=rules)
                desk.events.append(f"Added to {tab.name}: {words}")
        except entries.EntryError as error:
            row = [group, words, None, f"Not saved: {error}", key]
            if entry:
                drafts[key] = row
            else:
                loose.append(row)
            continue
        results["", words] = f"Saved {short(today)}"
    rows = []
    for entry in entries.parse(text, rules=rules).entries:
        result = results.get(("", entry.text)) or results.get((entry.group, entry.text))
        rows.append(
            drafts.get(entry.key) or [entry.group, entry.text, None, result, entry.key]
        )  # fmt: skip
    desk.rows[tab.name] = rows + loose
    return text


def _again(text: str, entry: entries.Entry, rules: bool) -> entries.Entry:
    """Where an entry is now, after other changes to the same file."""
    return next(e for e in entries.parse(text, rules=rules).entries if e.key == entry.key)


# --- Companies to watch ---


def _watch(cells, items: list[watchlist.Company], desk: Desk) -> None:
    """Take off and add the companies the user asked for, and lay out the tab."""
    tab, kept, loose = TABS[WATCH], {item.key: item for item in items}, []
    for name, what, funding, careers, pick, _, _, key in _typed(cells, tab):
        if key:
            if pick == REMOVE and key in kept:
                desk.events.append(f"Stopped watching {kept.pop(key).company}.")
            continue
        if not any((name, what, funding, careers, pick)):
            continue
        row = [name, what, funding, careers, None, None, UNSAVED, None]
        new = watchlist.Company(name, what, funding, careers, result="Being looked up")
        if pick == SUBMIT and not name:
            row[6] = "Not saved: type the company's name"
        elif pick == SUBMIT and new.key in kept:
            row[6] = "It's already on the list"
        elif pick == SUBMIT:
            kept[new.key] = new
            desk.events.append(f"Added a company to watch: {name}")
            continue
        loose.append(row)
    now = sorted(kept.values(), key=lambda item: item.company.casefold())
    if {item.key for item in now} != {item.key for item in items}:
        desk.watch = now
    desk.rows[WATCH] = [
        [item.company, item.what, item.round, _link(item.careers, "Open page") or item.careers,
         None, short(item.checked) if item.checked else "Not yet", item.result, item.key]
        for item in now
    ] + loose  # fmt: skip


def finish_watch(items: list[watchlist.Company], name: str, **values: str) -> list:
    """Fill in what's known about a company, adding it when it's new."""
    new = watchlist.Company(name)
    known = {item.key: item for item in items}
    known[new.key] = replace(known.get(new.key, new), **values)
    return list(known.values())


# --- The report ---


def report_rows(board: list[str], notes: str, waiting: list[str]) -> list[list[Any]]:
    """The scoreboard's lines, then what the last run wrote under its headings."""
    rows = [["Needs you", line] for line in waiting] + [["Scoreboard", line] for line in board]
    heading = "Notes"
    for line in notes.splitlines():
        if line.startswith("#"):
            heading = entries.flat(line.lstrip("#"))
        elif line.strip():
            rows.append([heading, entries.flat(re.sub(r"^\s*[-*]\s+", "", line))])
    last = None
    for row in rows:
        row[0], last = (None if row[0] == last else row[0]), row[0]
    return rows


def _waiting(conn: sqlite3.Connection) -> list[str]:
    from jobsearch.sync import unconfirmed  # the sync reads this module's tabs too

    aside = unconfirmed(conn)
    marked = [app for app in undecided(conn) if app["id"] in aside]
    states = [(a, review(conn, a["id"])) for a in undecided(conn) if a["id"] not in aside]
    ready = [
        app["company"] for app, s in states
        if s["decision"] == APPLY and (s["progress"] or "").startswith(READY)
    ]  # fmt: skip
    picks = sum(s["decision"] is None for _, s in states)
    open_ones = sum(q["answer"] is None for q in questions(conn))
    lines = []
    if ready:
        lines.append(f"Ready to submit, by name in chat: {', '.join(ready)}")
    if marked:
        names = "; ".join(f"{app['company']} {app['title']}" for app in marked)
        lines.append(f"Marked as sent, to confirm by name in chat: {names}")
    if picks:
        lines.append(f"Roles waiting for your pick on To Review: {picks}")
    if open_ones:
        lines.append(f"Questions waiting for an answer: {open_ones}")
    return lines or ["Nothing right now"]


# --- One run ---


def collect(
    conn: sqlite3.Connection,
    cells: live.Live,
    files: dict[str, str],
    clock: tracker.Clock,
    *,
    private: bool,
    cap: int | None = None,
    watched: list[watchlist.Company] | None = None,
) -> Desk:
    """Act on what the user picked and typed. `files` is the text of facts and rules."""
    desk = Desk()
    _picks(conn, cells, desk, clock, cap)
    _answers(conn, cells, desk, clock)
    if watched is not None:
        _watch(cells, watched, desk)
    if private:
        for name in PRIVATE:
            changed = _edits_to(cells, TABS[name], files[name], desk, clock.today)
            if changed != files[name] and any(name in event for event in desk.events):
                desk.files[name] = changed
    _next_steps(conn, clock)
    desk.rows[REVIEW] = _review_rows(conn)
    return desk


def add_report(conn, cells, desk: Desk, board: list[str], notes: str, stamp: str) -> None:
    rows = report_rows(board, notes, _waiting(conn))
    now = _raw(cells, TABS[REPORT])
    same = len(now) == len(rows) + 1 and all(
        _same(a, b) for old, new in zip(now[1:], rows, strict=True)
        for a, b in zip(old, new, strict=True)
    )  # fmt: skip
    # A new time alone isn't a change worth sending.
    desk.rows[REPORT] = [[live.plain(c) for c in now[0]] if same else ["Updated", stamp], *rows]


def _same(cell: Any, wanted: Any) -> bool:
    if isinstance(wanted, dict):
        return isinstance(cell, dict) and cell.get("markdown") == wanted["markdown"]
    return entries.flat(live.plain(cell)) == entries.flat(wanted)


def _cell(value: Any, pick: bool) -> Any:
    if value is None or value == "" or isinstance(value, dict):
        return value or None
    # The mark keeps text as text: "Dec 23" and "13+" would turn into something else.
    return value if pick else f"'{value}"


def _new_tab(tab: Tab) -> list[dict]:
    right = live.column_letters(len(tab.columns))
    long = [
        f"{live.column_letters(n)}2:{live.column_letters(n)}400"
        for n, (_, width) in enumerate(tab.columns, start=1)
        if width >= 150
    ]
    found = [
        {"kind": "addSheet", "name": tab.name},
        {"kind": "writeCells", "sheet": tab.name, "topLeft": "A1",
         "rows": [[name for name, _ in tab.columns]]},
        {"kind": "formatCells", "sheet": tab.name, "ranges": [f"A1:{right}1"],
         "format": {"fillColor": {"kind": "rgb", "hex": "#f3f3f3"}}},
        {"kind": "setCellTable", "sheet": tab.name,
         "cellTable": {"columns": f"A:{right}", "headerRows": "1", "footerRows": None}},
        {"kind": "formatCells", "sheet": tab.name, "ranges": long,
         "format": {"alignment": {"wrap": "wrap"}}},
    ]  # fmt: skip
    for number, (_, width) in enumerate(tab.columns, start=1):
        letters = live.column_letters(number)
        found.append(
            {"kind": "setColumnWidths", "sheet": tab.name, "columns": letters,
             "widthInPixels": width}
        )  # fmt: skip
    return found


def edits(cells: live.Live, desk: Desk) -> list[dict]:
    """The edits that make each tab say what it should."""
    found = []
    for name, tab in TABS.items():
        if name not in desk.rows:
            continue
        rows = desk.rows[name]
        now, width = _raw(cells, tab), len(tab.columns)
        if name not in cells.sizes:
            found += _new_tab(tab)
        elif gap := _missing(cells, tab):
            # The new column takes its look from its neighbor, and the dropdown moves along.
            letters, (heading, wide) = live.column_letters(gap), tab.columns[gap - 1]
            beside, side = (gap - 1, "right") if gap > 1 else (1, "left")
            found += [
                {"kind": "insertColumns", "sheet": name,
                 "besideColumn": live.column_letters(beside), "side": side, "count": 1},
                {"kind": "writeCells", "sheet": name, "topLeft": f"{letters}1",
                 "rows": [[heading]]},
                {"kind": "setColumnWidths", "sheet": name, "columns": letters,
                 "widthInPixels": wide},
            ]  # fmt: skip
        blank: list[Any] = [None] * width
        wanted = rows + [blank] * (len(now) - len(rows))
        differ = [
            n
            for n, row in enumerate(wanted)
            if n >= len(now) or not all(_same(a, b) for a, b in zip(now[n], row, strict=True))
        ]
        if differ:
            first, last = differ[0], differ[-1]
            block = [
                [_cell(value, n == tab.pick) for n, value in enumerate(row, start=1)]
                for row in wanted[first : last + 1]
            ]
            found.append(
                {"kind": "writeCells", "sheet": name, "topLeft": f"A{first + 2}", "rows": block}
            )
        if tab.pick and rows and (len(rows) > len(now) or name not in cells.sizes):
            letters = live.column_letters(tab.pick)
            options = [
                {"label": label, "color": {"kind": "standard", "hue": hue, "shade": 200}}
                for label, hue in tab.options
            ]
            area = f"{letters}2:{letters}{len(rows) + 1 + tab.spare}"
            found.append({"kind": "makeDropdown", "sheet": name, "range": area, "options": options})
    return found


def summary(conn: sqlite3.Connection) -> dict:
    """What there is to do after a run."""
    return {
        "prepare": [
            {"application_id": a["id"], "company": a["company"], "title": a["title"]}
            for a in to_prepare(conn)
        ],
        "answered": [
            json.loads(json.dumps(q))
            for q in questions(conn)
            if q["answer"] is not None and q["done_on"] is None
        ],
    }
