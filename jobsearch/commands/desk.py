"""Commands for the tabs of the live tracker where the user decides and answers."""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict
from datetime import date, datetime

from jobsearch import desk, live, start, sync, tracker, watchlist
from jobsearch.commands import lock
from jobsearch.commands.common import CommandError, emit, open_tracker
from jobsearch.commands.sync import _address, _board_text, _read_first, _settings, render
from jobsearch.commands.tracker import _company_cap
from jobsearch.db import transaction
from jobsearch.files import write_atomic
from jobsearch.workspace import Workspace
from jobsearch.workspace import find as find_workspace

NOTES = "daily-report.md"


def _files(ws: Workspace) -> dict:
    return {
        desk.FACTS: ws.profile_dir / "facts.md",
        desk.RULES: ws.profile_dir / "rules.md",
    }


def _save(ws: Workspace, changed: dict[str, str]) -> None:
    """Replace a profile file, keeping the old one in backups."""
    stamp = datetime.now().strftime("%Y%m%dT%H%M%S")
    for name, text in changed.items():
        path = _files(ws)[name]
        ws.backups_dir.mkdir(parents=True, exist_ok=True)
        write_atomic(ws.backups_dir / f"{path.stem}-{stamp}.md", path.read_text(encoding="utf-8"))
        write_atomic(path, text)


def _save_watch(ws: Workspace, items: list[watchlist.Company]) -> None:
    path = ws.root / watchlist.NAME
    if path.is_file():
        stamp = datetime.now().strftime("%Y%m%dT%H%M%S%f")
        ws.backups_dir.mkdir(parents=True, exist_ok=True)
        write_atomic(ws.backups_dir / f"{path.stem}-{stamp}.csv", path.read_text(encoding="utf-8"))
    watchlist.save(ws.root, items)


def cmd_desk(args: argparse.Namespace) -> int:
    ws, loaded = _settings()
    settings, clock = loaded.tracker, tracker.Clock()
    if not settings.desk:
        raise CommandError("the review tabs are off: set tracker.desk to true to add them")
    cells = live.load(ws, settings.node)
    reads = sync.needs(cells, settings)
    if cells.sizes and cells.fresh():
        reads += desk.needs(cells, args.private)
    if reads:
        return _read_first(args, settings, reads)
    sheet = sync.read(cells, settings)
    files = {}
    if args.private:
        for name, path in _files(ws).items():
            files[name] = path.read_text(encoding="utf-8") if path.is_file() else ""
    with open_tracker(ws) as conn:
        result, pairs = sync.compare(conn, sheet, lock.confirms(conn, ws))
        if result.total:
            raise CommandError("run `jobsearch sync` first.\n" + render(result))
        sync.settle(conn, sheet, result, pairs, clock.now)
        with transaction(conn):
            watched = watchlist.load(ws.root)
            found = desk.collect(
                conn, cells, files, clock, private=args.private, cap=_company_cap(ws, False),
                watched=watched,
            )  # fmt: skip
            board = sync.scoreboard(
                sheet, cells, result, loaded.goals, settings.follow_up_days, date.today()
            )
            notes = ws.root / ".cache" / NOTES
            text = notes.read_text(encoding="utf-8") if notes.is_file() else ""
            stamp = datetime.now().strftime("%b %-d, %-I:%M %p")
            if desk.START in cells.sizes:
                found.rows[desk.START] = start.rows(ws, conn, loaded)
            desk.add_report(conn, cells, found, _board_text(board).splitlines(), text, stamp)
        _save(ws, found.files)
        if found.watch is not None:
            _save_watch(ws, found.watch)
        todo = desk.summary(conn)
    listed = found.watch if found.watch is not None else watched or []
    todo["look_up"] = [item.company for item in listed if not item.round]
    changes = desk.edits(cells, found)
    update = None
    if changes:
        update = {
            **_address(settings),
            "payload": {"kind": "applyEdits", "base": cells.revision, "edits": changes},
        }
        live.expire(ws)
    lines = found.events or ["Nothing new from the user."]
    if not args.private and any(name in cells.sizes for name in desk.PRIVATE):
        lines.append("Fact Bank and Applied Rules were left alone: run with --private to use them.")
    lines += [f"To prepare: {p['application_id']} {p['company']}: {p['title']}"
              for p in todo["prepare"]]  # fmt: skip
    lines += [f"To use: answer to question {q['id']}, {q['question']!r}: {q['answer']!r}"
              for q in todo["answered"]]  # fmt: skip
    lines += [f"To look up: {name!r}, for Companies to Watch" for name in todo["look_up"]]
    if update:
        lines += [
            "Send this one update to the tracker, exactly as it is. Then run `jobsearch sync` "
            "and `jobsearch audit`.",
            json.dumps(update, ensure_ascii=False),
        ]
    else:
        lines.append("The tabs are up to date.")
    emit({"events": found.events, **todo, "update": update}, args.json, "\n".join(lines))
    return 0


def cmd_review(args: argparse.Namespace) -> int:
    given = {name: getattr(args, name) for name in ("pros", "cons", "progress")}
    given = {name: value for name, value in given.items() if value is not None}
    if not given:
        raise CommandError("give --pros, --cons or --progress")
    with open_tracker(find_workspace()) as conn, transaction(conn):
        if all(app["id"] != args.application for app in tracker.applications(conn)):
            raise CommandError(f"no application {args.application}")
        desk.keep_review(conn, args.application, **given)
        state = desk.review(conn, args.application)
    text = f"Kept for application {args.application}: {', '.join(given)}."
    emit({"application_id": args.application, **state}, args.json, text)
    return 0


def cmd_ask(args: argparse.Namespace) -> int:
    with open_tracker(find_workspace()) as conn, transaction(conn):
        apps = {app["id"] for app in tracker.applications(conn)}
        if args.application is not None and args.application not in apps:
            raise CommandError(f"no application {args.application}")
        number = desk.ask(conn, args.question, tracker.Clock(), args.application, args.about)
    emit({"question_id": number}, args.json, f"Question {number} goes on the Questions tab.")
    return 0


def cmd_answered(args: argparse.Namespace) -> int:
    with open_tracker(find_workspace()) as conn, transaction(conn):
        found = {q["id"]: q for q in desk.questions(conn)}
        if args.question not in found:
            raise CommandError(f"no question {args.question}")
        if found[args.question]["answer"] is None:
            raise CommandError(f"question {args.question} has no answer yet")
        conn.execute(
            "UPDATE desk_questions SET done_on = ?, result = ? WHERE id = ?",
            (tracker.Clock().today, args.result, args.question),
        )
    emit({"question_id": args.question, "result": args.result}, args.json, args.result)
    return 0


def cmd_watch(args: argparse.Namespace) -> int:
    ws = find_workspace()
    items = watchlist.load(ws.root) or []
    given = {name: getattr(args, name) for name in ("what", "round", "careers", "source", "result")}
    given = {name: " ".join(value.split()) for name, value in given.items() if value is not None}
    if args.starter:
        if args.company or given:
            raise CommandError("--starter adds the whole list, so give nothing else with it")
        known = {item.key for item in items}
        new = [item for item in watchlist.starter() if item.key not in known]
        if new:
            _save_watch(ws, items + new)
        emit({"added": len(new)}, args.json, f"Watching {len(new)} more companies.")
        return 0
    if args.company is None:
        if given:
            raise CommandError("name the company to change")
        text = "\n".join(f"{i.company}: {i.round or '?'}; checked {i.checked or 'never'}"
                         for i in items)  # fmt: skip
        emit([asdict(i) for i in items], args.json, text or "No companies to watch yet.")
        return 0
    given.setdefault("result", "")
    items = desk.finish_watch(items, args.company, **given)
    _save_watch(ws, items)
    emit({"company": args.company, **given}, args.json, f"Watching {args.company}.")
    return 0


def register(command) -> None:
    p = command("desk", cmd_desk, "Read what the user picked on the tracker, and update its tabs")
    p.add_argument(
        "--private", action="store_true",
        help="nobody else can open the tracker, so include the facts and rules",
    )  # fmt: skip

    p = command("review", cmd_review, "Set what the To Review tab says about a role")
    p.add_argument("application", type=int)
    p.add_argument("--pros")
    p.add_argument("--cons")
    p.add_argument("--progress", help=f"where it stands, such as '{desk.READY}'")

    p = command("ask", cmd_ask, "Put a question for the user on the Questions tab")
    p.add_argument("question")
    p.add_argument("--application", type=int, metavar="ID")
    p.add_argument("--about", help="what it's about, when not an application")

    p = command("answered", cmd_answered, "Say an answer was used, and how")
    p.add_argument("question", type=int, metavar="QUESTION_ID")
    p.add_argument("--result", required=True, help="what was done with it")

    p = command("watch", cmd_watch, "List the companies to watch, or add or fill in one")
    p.add_argument("company", nargs="?")
    p.add_argument(
        "--starter", action="store_true", help="add the plugin's list of growing software companies"
    )
    p.add_argument("--what", help="what it does, in a few words")
    p.add_argument("--round", help="its latest funding, such as 'Series C, Mar 2026, $50M'")
    p.add_argument("--careers", help="its careers page")
    p.add_argument("--source", help="the page that says so")
    p.add_argument("--result", help="what the tab says about it, when something needs saying")
