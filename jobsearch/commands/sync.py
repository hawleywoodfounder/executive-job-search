"""Commands that keep the database and the user's live tracker the same."""

from __future__ import annotations

import argparse
import json
from datetime import date, timedelta
from pathlib import Path

from jobsearch import followups, importer, live, prefs, submit_lock, sync, tracker
from jobsearch.commands import lock
from jobsearch.commands.common import CommandError, emit, open_tracker, row_pairs
from jobsearch.db import transaction
from jobsearch.workspace import Workspace
from jobsearch.workspace import find as find_workspace

# The exit code that says "read these cells of the tracker, then run me again".
READ_FIRST = 3


def _settings() -> tuple[Workspace, prefs.Prefs]:
    ws = find_workspace()
    loaded = prefs.load(ws.prefs_path)
    if not loaded.tracker.node:
        raise CommandError("no live tracker is set up: see [tracker] in jobsearch.toml")
    live.register(ws, loaded.tracker.node)
    return ws, loaded


def _address(settings: prefs.Tracker) -> dict:
    return {
        "ref": {"object": "node", "id": settings.node},
        "container": {"kind": "project", "id": settings.document},
        "engine": "workbook",
    }


def _read_first(args: argparse.Namespace, settings: prefs.Tracker, reads: list[dict]) -> int:
    where = _address(settings)
    lines = ["Read the live tracker first, then run this again.", f"Each read: {json.dumps(where)}"]
    lines += [f"  payload: {json.dumps(payload)}" for payload in reads]
    emit({**where, "reads": reads}, args.json, "\n".join(lines))
    return READ_FIRST


def cmd_audit(args: argparse.Namespace) -> int:
    ws, loaded = _settings()
    cells = live.load(ws, loaded.tracker.node)
    if reads := sync.needs(cells, loaded.tracker):
        return _read_first(args, loaded.tracker, reads)
    sheet = sync.read(cells, loaded.tracker)
    with open_tracker(ws) as conn:
        result, pairs = sync.compare(conn, sheet, lock.confirms(conn, ws))
        sync.settle(conn, sheet, result, pairs, tracker.Clock().now)
    emit(result.to_dict(), args.json, render(result))
    return 1 if result.total else 0


def render(result: sync.Audit) -> str:
    lines = [
        f"PASS: {result.rows} tracker rows, zero mismatches."
        if result.total == 0
        else f"FAIL: {result.total} mismatches across {result.rows} tracker rows."
    ]
    says = {
        "database": "not on the tracker yet",
        "tracker": "changed on the tracker",
        "both": "changed on both sides, so the user decides",
    }
    for m in result.mismatches:
        lines.append(
            f"  row {m.row} {m.name} (application {m.application_id}), {m.field}: tracker "
            f"{m.tracker!r}, database {m.database!r}. {says[m.side]}"
        )
    for item in result.to_add:
        lines.append(
            f"  application {item['application_id']} {item['name']} has no row ({item['status']})"
        )
    lines += [f"  row {r['row']} {r['name']} isn't in the database" for r in result.unknown]
    lines += [f"  {problem}" for problem in result.problems]
    for gap in result.counts:
        name = gap["count"].replace("_", " ")
        lines.append(f"  {name}: tracker {gap['tracker']}, database {gap['database']}")
    lines += waiting_lines(result)
    if result.skipped_in_search:
        lines.append(f"Only in the database: {result.skipped_in_search} roles skipped in searches.")
    if result.undecided:
        lines.append(f"Waiting for a decision: {result.undecided} found roles.")
    if result.total:
        lines.append("Run `jobsearch sync`.")
    return "\n".join(lines)


def waiting_lines(result: sync.Audit) -> list[str]:
    """What the user has to say in chat before these rows count as sent here."""
    return [
        f"Waiting for the user's word: row {item['row']} {item['company']}: {item['title']} says "
        f"{item['status']} on the tracker. It isn't recorded as sent until they say "
        f'"I applied to {item["company"]} {item["title"]}". Nothing else waits for it.'
        for item in result.unconfirmed
    ]


def cmd_sync(args: argparse.Namespace) -> int:
    ws, loaded = _settings()
    settings, clock = loaded.tracker, tracker.Clock()
    cells = live.load(ws, settings.node)
    if reads := sync.needs(cells, settings):
        return _read_first(args, settings, reads)
    sheet = sync.read(cells, settings)
    with open_tracker(ws) as conn:
        result, pairs = sync.compare(conn, sheet, lock.confirms(conn, ws))
        with transaction(conn):
            for app_id in args.tracker_wins:
                sync.choose(conn, result, app_id, "tracker")
            for app_id in args.database_wins:
                sync.choose(conn, result, app_id, "database")
        result, pairs = sync.compare(conn, sheet, lock.confirms(conn, ws))
        pulled = _pull(conn, ws, loaded, sheet, result, pairs, args)
        result, pairs = sync.compare(conn, sheet, lock.confirms(conn, ws))
        sync.settle(conn, sheet, result, pairs, clock.now)
        unsettled = [m for m in result.mismatches if m.side == "both"]
        changes = [] if unsettled else sync.edits(conn, sheet, result, settings, clock)
    update = None
    if changes:
        update = {
            **_address(settings),
            "payload": {"kind": "applyEdits", "base": cells.revision, "edits": changes},
        }
        live.expire(ws)
    lines = [f"Loaded {pulled} rows changed on the tracker."] if pulled else []
    if unsettled:
        ids = ", ".join(str(i) for i in sorted({m.application_id for m in unsettled}))
        lines.append(render(result))
        lines.append(
            f"Nothing was written. Ask the user which side is right for {ids}, then use "
            "--tracker-wins ID or --database-wins ID."
        )
    elif update:
        lines += [
            "Send this one update to the tracker, exactly as it is. Then run `jobsearch audit`.",
            json.dumps(update, ensure_ascii=False),
        ]
        lines += waiting_lines(result)
    else:
        lines.append(render(result))
    data = {
        "loaded": pulled,
        "update": update,
        "unsettled": [vars(m) for m in unsettled],
        "audit": result.to_dict(),
    }
    emit(data, args.json, "\n".join(lines))
    return 1 if unsettled else 0


def _pull(conn, ws, loaded, sheet, result, pairs, args) -> int:
    """Load the rows the user changed on the tracker, which wins."""
    rows, same = sync.pull(sheet, result, pairs)
    if not rows:
        return 0
    same |= row_pairs(args.same)
    separate = set(args.separate)
    source = loaded.tracker.link or "tracker"
    with transaction(conn):
        if not importer.first_import(conn):
            # A role that turns up as sent has to be one the user named.
            planned = importer.plan(conn, source, rows, same=same, separate=separate)
            for item in planned.newly_sent:
                app = submit_lock.App(item["application_id"] or 0, item["company"], item["title"])
                lock.check(conn, ws, app, item["to"])
        importer.apply(
            conn, source, rows, tracker.Clock(),
            currency=loaded.search.currency, same=same, separate=separate,
        )  # fmt: skip
        sync.pulled(conn, sheet, rows)
    return len(rows)


def cmd_scoreboard(args: argparse.Namespace) -> int:
    ws, loaded = _settings()
    cells = live.load(ws, loaded.tracker.node)
    if reads := sync.needs(cells, loaded.tracker):
        return _read_first(args, loaded.tracker, reads)
    sheet = sync.read(cells, loaded.tracker)
    with open_tracker(ws) as conn:
        result, pairs = sync.compare(conn, sheet, lock.confirms(conn, ws))
        sync.settle(conn, sheet, result, pairs, tracker.Clock().now)
    board = sync.scoreboard(
        sheet, cells, result, loaded.goals, loaded.tracker.follow_up_days, date.today()
    )
    emit(board, args.json, _board_text(board))
    return 0


def _board_text(board: dict) -> str:
    lines = []
    for row in board["goals"]:
        text = f"{row['goal'].replace('_', ' ').capitalize()}: {row['done']}"
        text += f" of {row['target']}" if row["target"] else ""
        if row["per_day"]:
            daily = row["per_day"] >= 1
            pace = row["per_day"] if daily else round(row["per_day"] * 7, 1)
            text += f", {pace} a {'day' if daily else 'week'} needed"
        lines.append(text)
    if board["days_left"] is not None:
        lines.insert(1, f"Days left: {board['days_left']}, to {board['by']}")
    lines += [
        f"In process: {board['in_process']}. Waiting: {board['waiting']}. "
        f"Closed: {board['closed']}. Not sent yet: {board['ready']}.",
        f"Follow-ups due today: {len(board['due_today'])}. Overdue: {len(board['overdue'])}.",
    ]
    lines += [f"  due today: {item['name']}" for item in board["due_today"]]
    audit = board["audit"]
    lines.append(
        "Audit: passed, zero mismatches."
        if audit["passed"]
        else f"Audit: FAILED, {audit['mismatches']} mismatches. Run `jobsearch audit`."
    )
    return "\n".join(lines)


def cmd_load(args: argparse.Namespace) -> int:
    ws, loaded = _settings()
    try:
        text = Path(args.file).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise CommandError(f"can't read {args.file}: {error}") from None
    used = live.remember(ws, loaded.tracker.node, text)
    if not used:
        raise CommandError(f"{args.file} has no current read of the tracker in it")
    emit({"used": used}, args.json, f"Kept {used} reads of the tracker.")
    return 0


def cmd_follow_ups(args: argparse.Namespace) -> int:
    ws = find_workspace()
    days = prefs.load(ws.prefs_path).tracker.follow_up_days
    until = (date.today() + timedelta(days=args.ahead)).isoformat()
    with open_tracker(ws) as conn:
        rows = [item for item in followups.listing(conn, days) if item["due_on"] <= until]
    lines = [f"{len(rows)} follow-ups due by {until}."]
    lines += [
        f"{r['application_id']:>4}  {r['due_on']}  {r['grade'] or '':<2}  {r['company']}: "
        f"{r['title']}"
        for r in rows
    ]
    emit(rows, args.json, "\n".join(lines))
    return 0


def cmd_followed_up(args: argparse.Namespace) -> int:
    ws = find_workspace()
    days = prefs.load(ws.prefs_path).tracker.follow_up_days
    clock = tracker.Clock()
    on = tracker.check_date(args.on or clock.today)
    step = f"Followed up {followups.short(on)}. Wait for response; "
    if args.last:
        step += "do not follow up again."
    else:
        again = followups.add_business_days(date.fromisoformat(on), days).isoformat()
        again = tracker.check_date(args.next_on or again)
        step += f"follow up {followups.short(again)}."
    with open_tracker(ws) as conn, transaction(conn):
        app = next((a for a in tracker.applications(conn) if a["id"] == args.application), None)
        if app is None:
            raise CommandError(f"no application {args.application}")
        if app["status"] != "applied":
            raise CommandError(f"application {app['id']} is {app['status']}, not applied")
        note = f"Followed up. {args.note}" if args.note else "Followed up"
        tracker.add_note(conn, app["id"], note, clock, occurred_on=on)
        tracker.store_field(conn, app["id"], "next_step", step, clock)
    emit({"application_id": app["id"], "next_step": step}, args.json, step)
    return 0


def cmd_recruiter_notes(args: argparse.Namespace) -> int:
    ws = find_workspace()
    daily = prefs.load(ws.prefs_path).daily
    clock = tracker.Clock()
    with open_tracker(ws) as conn:
        if args.drafted is not None:
            app = next((a for a in tracker.applications(conn) if a["id"] == args.drafted), None)
            if app is None:
                raise CommandError(f"no application {args.drafted}")
            with transaction(conn):
                tracker.store_field(conn, app["id"], followups.NOTE, clock.today, clock)
            text = f"Noted: a recruiter note for {app['company']} is in drafts."
            emit({"application_id": app["id"], "drafted_on": clock.today}, args.json, text)
            return 0
        today = date.fromisoformat(clock.today)
        fields = tracker.custom_fields(conn).values()
        # A second run on one day finishes the day's share and doesn't start another.
        done = sum(own.get(followups.NOTE) == clock.today for own in fields)
        rows = followups.notes_due(conn, today, max(0, daily.backlog_notes - done))
    lines = [f"{len(rows)} recruiter notes to draft."]
    lines += [
        f"{r['application_id']:>4}  {'new' if r['new'] else 'older'}  {r['grade'] or '':<2}  "
        f"{r['company']}: {r['title']}" + (f"  [{r['contact']}]" if r["contact"] else "")
        for r in rows
    ]
    emit(rows, args.json, "\n".join(lines))
    return 0


def register(command) -> None:
    command("audit", cmd_audit, "Compare the database with the live tracker, row by row")
    command("scoreboard", cmd_scoreboard, "Where the search stands, read from the live tracker")

    p = command("sync", cmd_sync, "Bring the database and the live tracker together")
    p.add_argument(
        "--tracker-wins", action="append", default=[], type=int, metavar="ID",
        help="both sides changed this application, and the tracker is right",
    )  # fmt: skip
    p.add_argument(
        "--database-wins", action="append", default=[], type=int, metavar="ID",
        help="both sides changed this application, and the database is right",
    )  # fmt: skip
    p.add_argument(
        "--same", action="append", default=[], metavar="ROW=ID",
        help="this new row is that application, under another title",
    )  # fmt: skip
    p.add_argument(
        "--separate", action="append", default=[], type=int, metavar="ROW",
        help="this new row is a role of its own",
    )  # fmt: skip

    p = command("tracker-load", cmd_load, "Keep a read of the live tracker saved in a file")
    p.add_argument("file", help="the connector's answer, word for word")

    p = command("follow-ups", cmd_follow_ups, "List applications due a follow-up")
    p.add_argument("--ahead", type=int, default=0, metavar="DAYS", help="look this far ahead")

    p = command("recruiter-notes", cmd_recruiter_notes, "List today's recruiter notes to draft")
    p.add_argument(
        "--drafted", type=int, metavar="ID", help="this application's note is in drafts now"
    )

    p = command("followed-up", cmd_followed_up, "Record a follow-up, and set the next one")
    p.add_argument("application", type=int)
    p.add_argument("--on", metavar="YYYY-MM-DD", help="when (default: today)")
    p.add_argument("--next-on", metavar="YYYY-MM-DD", help="when to follow up again")
    p.add_argument("--last", action="store_true", help="don't follow up again")
    p.add_argument("--note")
