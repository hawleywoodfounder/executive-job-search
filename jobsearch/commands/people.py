"""Commands for recruiters, referrals and warm outreach."""

from __future__ import annotations

import argparse
from datetime import date
from functools import partial

from jobsearch import model, people, prefs, tracker
from jobsearch.commands.common import add_command, emit, open_tracker
from jobsearch.workspace import find as find_workspace


def cmd_add(args: argparse.Namespace) -> int:
    ws = find_workspace()
    with open_tracker(ws) as conn:
        person = people.add(
            conn, args.name, args.kind, tracker.Clock(),
            company=args.company, application_id=args.application,
        )  # fmt: skip
    emit({"person_id": person}, args.json, f"Added person {person}: {args.name}")
    return 0


def cmd_log(args: argparse.Namespace) -> int:
    ws = find_workspace()
    with open_tracker(ws) as conn:
        event = people.log(
            conn, args.person, args.event, tracker.Clock(), occurred_on=args.on, note=args.note,
            next_step=args.next, next_on=args.next_on,
        )  # fmt: skip
    emit({"event_id": event}, args.json, f"Logged {args.event} for person {args.person}")
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    ws = find_workspace()
    goals = prefs.load(ws.prefs_path).goals
    today = date.today().isoformat()
    with open_tracker(ws) as conn:
        rows = people.listing(conn, args.kind)
        done = people.counts(conn)
        due = people.due(conn, today)
    lines = [
        f"Warm outreaches: {done['outreaches']}"
        + (f" of {goals.outreaches}" if goals.outreaches else "")
        + f". Recruiter calls: {done['recruiter_calls']}"
        + (f" of {goals.recruiter_calls}" if goals.recruiter_calls else "")
        + f". Due now: {len(due)}."
    ]
    for r in rows:
        where = f" ({r['company']})" if r["company"] else ""
        last = f"{r['last_event']} {r['last_on']}" if r["last_event"] else "nothing yet"
        step = f"; next: {r['next_step'] or 'follow up'} {r['next_on'] or ''}".rstrip()
        flag = "DUE " if r["next_on"] and r["next_on"] <= today else ""
        lines.append(
            f"{r['id']:>4}  {flag}{r['name']}{where}, {r['kind']}: {last}"
            + (step if r["next_step"] or r["next_on"] else "")
        )
    emit({"progress": done, "due": due, "people": rows}, args.json, "\n".join(lines))
    return 0


def register(command) -> None:
    parent = command("people", None, "Recruiters, referrals and warm outreach", json_flag=False)
    sub = parent.add_subparsers(dest="people_command", metavar="<command>", required=True)
    add = partial(add_command, sub)

    p = add("add", cmd_add, "Add a person")
    p.add_argument("name")
    p.add_argument("--kind", required=True, choices=model.PERSON_KINDS)
    p.add_argument("--company")
    p.add_argument("--application", type=int, help="the application they're connected to")

    p = add("log", cmd_log, "Record what happened with a person")
    p.add_argument("person", type=int)
    p.add_argument("event", choices=model.PERSON_EVENTS)
    p.add_argument("--on", metavar="YYYY-MM-DD", help="when (default: today)")
    p.add_argument("--note")
    p.add_argument("--next", help="the next step")
    p.add_argument("--next-on", metavar="YYYY-MM-DD", help="when the next step is due")

    p = add("list", cmd_list, "List people, the ones due first")
    p.add_argument("--kind", choices=model.PERSON_KINDS)
