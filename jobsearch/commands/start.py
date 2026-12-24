"""Commands for setting up: where it stands, the new tracker and the local page."""

from __future__ import annotations

import argparse
import json
import webbrowser

from jobsearch import live, new_tracker, prefs, prefs_edit, start
from jobsearch.commands.common import CommandError, emit, open_tracker
from jobsearch.commands.sync import _address, _read_first
from jobsearch.workspace import find as find_workspace


def cmd_start(args: argparse.Namespace) -> int:
    ws = find_workspace()
    with open_tracker(ws) as conn:
        rows = start.rows(ws, conn, prefs.load(ws.prefs_path))[:-1]
    lines = [f"Workspace: {ws.root}", *(f"  {name}: {stands}" for name, _, stands in rows)]
    data = {"workspace": str(ws.root), "steps": [{"step": r[0], "stands": r[2]} for r in rows]}
    emit(data, args.json, "\n".join(lines))
    return 0


def _keep(ws, args: argparse.Namespace) -> None:
    """Save a new tracker's address. A workspace that has one keeps it."""
    now = prefs.load(ws.prefs_path).tracker
    if now.node and now.node != args.node:
        raise CommandError(
            f"this workspace already has a live tracker: {now.link or now.node}. "
            "Nothing was changed."
        )
    if now.node:
        return
    # The node goes last: it's what turns the live tracker on.
    for key, value in {
        "document": args.document, "link": args.link, "desk": True, "tabs": [],
        "applications": new_tracker.APPLICATIONS, "funnel": new_tracker.FUNNEL,
        **new_tracker.CELLS, "node": args.node,
    }.items():  # fmt: skip
        prefs_edit.update(ws.prefs_path, f"tracker.{key}", value)


def cmd_new_tracker(args: argparse.Namespace) -> int:
    ws = find_workspace()
    given = (args.document, args.node, args.link)
    if any(given):
        if not all(given):
            raise CommandError("--document, --node and --link go together")
        _keep(ws, args)
    loaded = prefs.load(ws.prefs_path)
    if not loaded.tracker.node:
        raise CommandError("give the blank spreadsheet's --document, --node and --link")
    live.register(ws, loaded.tracker.node)
    cells = live.load(ws, loaded.tracker.node)
    if not cells.fresh() or not cells.sizes:
        return _read_first(args, loaded.tracker, [{"kind": "readSheets"}])
    with open_tracker(ws) as conn:
        found = new_tracker.edits(cells, start.rows(ws, conn, loaded), loaded.goals)
    if not found:
        text = f"The tracker is ready: {loaded.tracker.link}"
        emit({"ready": True, "update": None, "link": loaded.tracker.link}, args.json, text)
        return 0
    update = {
        **_address(loaded.tracker),
        "payload": {"kind": "applyEdits", "base": cells.revision, "edits": found},
    }
    live.expire(ws)
    text = "Send this one update to the tracker, exactly as it is. Then run "
    text += f"`jobsearch new-tracker` again.\n{json.dumps(update, ensure_ascii=False)}"
    emit({"ready": False, "update": update, "link": loaded.tracker.link}, args.json, text)
    return 0


def cmd_page(args: argparse.Namespace) -> int:
    ws = find_workspace()
    loaded = prefs.load(ws.prefs_path)
    if loaded.tracker.node:
        raise CommandError(f"there's a live tracker, so use that: {loaded.tracker.link}")
    with open_tracker(ws) as conn:
        path = start.write_page(ws, conn, loaded)
    opened = args.open and webbrowser.open(path.as_uri())
    text = f"Wrote {path}" + (" and opened it." if opened else ". Give the user its address.")
    emit({"page": str(path), "opened": opened}, args.json, text)
    return 0


def register(command) -> None:
    command("start", cmd_start, "Show which steps of setting up are done")

    p = command("new-tracker", cmd_new_tracker, "Lay out a blank spreadsheet as the live tracker")
    p.add_argument("--document", help="the connector's ID for the blank spreadsheet")
    p.add_argument("--node", help="the connector's ID for what's in it")
    p.add_argument("--link", help="its address, for the user")

    p = command("page", cmd_page, f"Write {start.PAGE}, a tracker to look at with no connector")
    p.add_argument("--open", action="store_true", help="open it in the user's browser")
