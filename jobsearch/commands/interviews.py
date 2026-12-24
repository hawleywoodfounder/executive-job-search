"""Commands for interviews, claims made in them, and objections."""

from __future__ import annotations

import argparse
from functools import partial
from pathlib import Path

from jobsearch import interviews, model, tracker
from jobsearch.commands.common import add_command, emit, open_tracker
from jobsearch.workspace import find as find_workspace


def cmd_add(args: argparse.Namespace) -> int:
    ws = find_workspace()
    with open_tracker(ws) as conn:
        interview_id = interviews.add(
            conn, ws.root, args.application, tracker.Clock(), held_on=args.on, round_=args.round,
            interviewers=args.interviewers, transcript=args.transcript,
        )  # fmt: skip
    emit({"interview_id": interview_id}, args.json, f"Added interview {interview_id}")
    return 0


def cmd_update(args: argparse.Namespace) -> int:
    ws = find_workspace()
    with open_tracker(ws) as conn:
        interviews.update(
            conn, ws.root, args.interview,
            grade=args.grade, debrief=args.debrief, transcript=args.transcript,
        )  # fmt: skip
    emit({"interview_id": args.interview}, args.json, f"Updated interview {args.interview}")
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    ws = find_workspace()
    with open_tracker(ws) as conn:
        rows = interviews.listing(conn, args.application)
    lines = [
        f"{r['id']:>4}  {r['held_on']}  {r['company']}: {r['round'] or 'interview'}"
        f"{' with ' + r['interviewers'] if r['interviewers'] else ''}"
        f"{', graded ' + r['grade'] if r['grade'] else ''}"
        for r in rows
    ]
    emit(rows, args.json, "\n".join(lines) or "No interviews yet.")
    return 0


def _claim_lines(rows: list[dict]) -> list[str]:
    lines = []
    for row in rows:
        lines.append(f"  {row['verdict'].upper():<11} {row['claim']}")
        about = [f"heard by {row['heard_by']}"] if row["heard_by"] else []
        about += [row["note"]] if row["note"] else []
        about += [f"profile: {row['source']}"] if row["source"] else []
        if about:
            lines.append("              " + ". ".join(about))
    return lines


def cmd_claims(args: argparse.Namespace) -> int:
    ws = find_workspace()
    items = interviews.read_claims(Path(args.file))
    with open_tracker(ws) as conn:
        rows = interviews.log_claims(conn, ws.profile_dir, args.interview, items, tracker.Clock())
    counts = {v: sum(r["verdict"] == v for r in rows) for v in model.VERDICTS}
    head = f"Logged {len(rows)} claims: " + ", ".join(f"{n} {v}" for v, n in counts.items())
    bad = [row for row in rows if row["verdict"] != "match"]
    emit({"counts": counts, "claims": rows}, args.json, "\n".join([head, *_claim_lines(bad)]))
    return 0


def cmd_spoken(args: argparse.Namespace) -> int:
    ws = find_workspace()
    with open_tracker(ws) as conn:
        rows = interviews.spoken(conn, application_id=args.application, problems=args.problems)
    lines = []
    for row in rows:
        lines.append(f"{row['held_on']}  {row['company']}")
        lines += _claim_lines([row])
    emit(rows, args.json, "\n".join(lines) or "Nothing logged yet.")
    return 0


def cmd_objection(args: argparse.Namespace) -> int:
    ws = find_workspace()
    with open_tracker(ws) as conn:
        number = interviews.add_objection(
            conn, args.application, args.text, tracker.Clock(), raised_by=args.by,
            raised_on=args.on, interview_id=args.interview, answer=args.answer,
        )  # fmt: skip
    emit({"objection_id": number}, args.json, f"Added objection {number}")
    return 0


def cmd_answer(args: argparse.Namespace) -> int:
    ws = find_workspace()
    with open_tracker(ws) as conn:
        interviews.answer_objection(conn, args.objection, args.text)
    emit({"objection_id": args.objection}, args.json, f"Answered objection {args.objection}")
    return 0


def cmd_objections(args: argparse.Namespace) -> int:
    ws = find_workspace()
    with open_tracker(ws) as conn:
        rows = interviews.objections(conn, args.application)
    lines = []
    for row in rows:
        by = f", {row['raised_by']}" if row["raised_by"] else ""
        lines.append(
            f"{row['id']:>4}  {row['company']} ({row['raised_on']}{by}): {row['objection']}"
        )
        lines.append(f"      Answer: {row['answer'] or 'none yet'}")
    emit(rows, args.json, "\n".join(lines) or "No objections yet.")
    return 0


def register(command) -> None:
    parent = command("interview", None, "Interviews and what came up in them", json_flag=False)
    sub = parent.add_subparsers(dest="interview_command", metavar="<command>", required=True)
    add = partial(add_command, sub)

    p = add("add", cmd_add, "Record an interview")
    p.add_argument("application", type=int)
    p.add_argument("--on", metavar="YYYY-MM-DD", help="when it was (default: today)")
    p.add_argument("--round", help="such as first call or panel")
    p.add_argument("--with", dest="interviewers", help="who was there")
    p.add_argument("--transcript", help="a file in the workspace")

    p = add("update", cmd_update, "Add an interview's grade, debrief or transcript")
    p.add_argument("interview", type=int)
    p.add_argument("--grade", choices=model.GRADES)
    p.add_argument("--debrief", help="a file in the workspace")
    p.add_argument("--transcript", help="a file in the workspace")

    p = add("list", cmd_list, "List interviews")
    p.add_argument("application", nargs="?", type=int)

    p = add("claims", cmd_claims, "Log every claim the user made in an interview")
    p.add_argument("interview", type=int)
    p.add_argument("file", help="one JSON object per line, from the transcript-auditor agent")

    p = add("objection", cmd_objection, "Record an objection an employer raised")
    p.add_argument("application", type=int)
    p.add_argument("text")
    p.add_argument("--by", help="who raised it")
    p.add_argument("--on", metavar="YYYY-MM-DD", help="when (default: today)")
    p.add_argument("--interview", type=int)
    p.add_argument("--answer", help="the best answer so far")

    p = add("answer", cmd_answer, "Set the best answer to an objection")
    p.add_argument("objection", type=int)
    p.add_argument("text")

    p = add("objections", cmd_objections, "List objections by company")
    p.add_argument("application", nargs="?", type=int)

    p = command("spoken", cmd_spoken, "List claims made out loud, mismatches first")
    p.add_argument("application", nargs="?", type=int)
    p.add_argument("--problems", action="store_true", help="leave out claims that match")
