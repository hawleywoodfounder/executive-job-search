"""The submit lock's commands: the hooks Claude Code runs, and `form`."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from jobsearch import importer, live, prefs, start, submit_lock, tracker
from jobsearch.commands.common import CommandError, emit, open_tracker
from jobsearch.workspace import find as find_workspace

UNSENT = ("found", "approved", "skipped")


def unsent(conn) -> list[submit_lock.App]:
    """Applications that could still be sent, not counting roles passed on."""
    return [
        submit_lock.App(row["id"], row["company"], row["title"])
        for row in tracker.applications(conn)
        if row["status"] in ("found", "approved")
    ]


def check(conn, ws, app: submit_lock.App, status: str = "applied") -> str | None:
    """Refuse to record an application as sent unless the user named it."""
    if not prefs.load(ws.prefs_path).apply.submit_lock:
        return None
    others = [other for other in unsent(conn) if other.id != app.id]
    return submit_lock.require(app, others, reply=status != "applied")


def confirms(conn, ws):
    """Says whether the lock would let an application be recorded as sent, for `sync.compare`.

    None on the first load, which brings in history the user never named.
    """
    if importer.first_import(conn):
        return None

    def allowed(app_id: int | None, company: str, title: str, status: str) -> bool:
        try:
            check(conn, ws, submit_lock.App(app_id or 0, company, title), status)
        except submit_lock.SubmitLocked:
            return False
        return True

    return allowed


def _deny(reason: str) -> None:
    print(
        json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": reason,
                }
            }
        )
    )


def _greet(folder: str | None) -> None:
    said = start.greeting(Path(folder) if folder else Path.cwd())
    if said:
        answer = {
            "hookSpecificOutput": {
                "hookEventName": "SessionStart",
                "additionalContext": said["claude"],
            }
        }
        if said["user"]:
            answer["systemMessage"] = said["user"]
        print(json.dumps(answer))


def cmd_hook(args: argparse.Namespace) -> int:
    """Exit 2 blocks the action, so a guard that breaks never lets one through."""
    try:
        event = json.load(sys.stdin)
        tool, given = event.get("tool_name", ""), event.get("tool_input") or {}
        if args.event == "prompt":
            submit_lock.remember(event.get("prompt") or "")
        elif args.event == "guard":
            reason = submit_lock.forges(tool, given) or submit_lock.blocked(tool, given)
            if reason:
                _deny(reason)
        elif args.event == "start":
            _greet(event.get("cwd"))
        elif args.event == "tracker":
            live.note_answer(given, event.get("tool_response"))
        else:
            submit_lock.note_tabs(given, event.get("tool_response"))
    except Exception as error:
        print(f"jobsearch submit lock: {error!r}", file=sys.stderr)
        return 2 if args.event == "guard" else 1
    return 0


def cmd_form(args: argparse.Namespace) -> int:
    ws = find_workspace()
    with open_tracker(ws) as conn:
        row = next((r for r in tracker.applications(conn) if r["id"] == args.application), None)
        if row is None:
            raise CommandError(f"no application {args.application}")
        if row["status"] not in UNSENT:
            raise CommandError(f"application {row['id']} is already {row['status']}")
        app = submit_lock.App(row["id"], row["company"], row["title"])
        others = [other for other in unsent(conn) if other.id != app.id]
    if "://" not in args.url:
        raise CommandError("--url needs the form's full address")
    locked = prefs.load(ws.prefs_path).apply.submit_lock
    submit_lock.open_form(app, others, args.url, locked=locked)
    text = f"Form open for application {app.id}: {app.company}, {app.title}."
    text += " Locked until the user names it." if locked else ""
    emit({"application_id": app.id, "url": args.url, "locked": locked}, args.json, text)
    return 0


def register(command) -> None:
    p = command("form", cmd_form, "Say which application a browser form belongs to")
    p.add_argument("application", type=int)
    p.add_argument("--url", required=True, help="the form's address")

    p = command("hook", cmd_hook, "Run by Claude Code's hooks, never by hand", json_flag=False)
    p.add_argument("event", choices=("start", "prompt", "guard", "tabs", "tracker"))
