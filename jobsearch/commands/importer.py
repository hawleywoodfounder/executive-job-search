"""`jobsearch import-tracker`: load the user's own tracker into the database."""

from __future__ import annotations

import argparse
from pathlib import Path

from jobsearch import importer, prefs, submit_lock, tracker
from jobsearch.commands import lock
from jobsearch.commands.common import emit, open_tracker, row_pairs
from jobsearch.db import transaction
from jobsearch.workspace import find as find_workspace


def cmd_import(args: argparse.Namespace) -> int:
    ws = find_workspace()
    loaded = prefs.load(ws.prefs_path)
    source, rows = importer.load(Path(args.file))
    same, separate = row_pairs(args.same), set(args.separate)
    with open_tracker(ws) as conn, transaction(conn):
        if args.apply:
            # The first load brings in history. After that, a role that turns up
            # as sent has to be one the user named, like any other.
            if not importer.first_import(conn):
                planned = importer.plan(conn, source, rows, same=same, separate=separate)
                for item in planned.newly_sent:
                    app = submit_lock.App(
                        item["application_id"] or 0, item["company"], item["title"]
                    )
                    lock.check(conn, ws, app, item["to"])
            plan = importer.apply(
                conn, source, rows, tracker.Clock(),
                currency=loaded.search.currency, same=same, separate=separate,
            )  # fmt: skip
        else:
            plan = importer.plan(conn, source, rows, same=same, separate=separate)
    verb = "Loaded" if args.apply else "Would load"
    lines = [
        f"{verb} {plan.rows} rows from {plan.source}: {len(plan.new)} new, "
        f"{len(plan.changed)} status changes, {plan.same} already the same. "
        f"{plan.only_here} applications are only in the database."
    ]
    for item in plan.changed:
        lines.append(
            f"  row {item['row']}  {item['company']}: {item['title']}: {item['from']} -> "
            f"{item['to']} (application {item['application_id']})"
        )
    for item in plan.unsure:
        lines.append(f"  row {item['row']}  UNSURE  {item['company']}: {item['title']}. Is it:")
        lines += [f"      {m['id']}  {m['title']} ({m['status']})" for m in item["maybe"]]
    emit({**plan.to_dict(), "applied": args.apply}, args.json, "\n".join(lines))
    return 0


def register(command) -> None:
    p = command("import-tracker", cmd_import, "Load a snapshot of your own tracker")
    p.add_argument("file", help="the snapshot, as JSON")
    p.add_argument("--apply", action="store_true", help="make the changes (default: show them)")
    p.add_argument(
        "--same", action="append", default=[], metavar="ROW=ID",
        help="this row is that application, under another title",
    )  # fmt: skip
    p.add_argument(
        "--separate", action="append", default=[], type=int, metavar="ROW",
        help="this row is a role of its own",
    )  # fmt: skip
