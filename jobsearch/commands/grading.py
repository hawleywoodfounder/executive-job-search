"""Commands for pasted postings, letter grades, reply rates and goals."""

from __future__ import annotations

import argparse
import sys
from dataclasses import asdict
from datetime import date
from math import ceil
from pathlib import Path

from jobsearch import grading, intake, model, outcomes, people, prefs, tracker
from jobsearch.commands.common import CommandError, emit, open_tracker
from jobsearch.workspace import find as find_workspace


def cmd_paste(args: argparse.Namespace) -> int:
    ws = find_workspace()
    if args.file == "-":
        text = sys.stdin.read()
    else:
        try:
            text = Path(args.file).read_text(encoding="utf-8")
        except FileNotFoundError:
            raise CommandError(f"{args.file} doesn't exist") from None
    with open_tracker(ws) as conn:
        if args.check:
            result = intake.check(conn, args.company, args.title, text, args.url)
        else:
            result = intake.add(
                conn, ws.root, text, tracker.Clock(),
                company=args.company, title=args.title, url=args.url,
                location=args.location, workplace=args.workplace, separate=args.separate,
            )  # fmt: skip

    def line(match: intake.Match) -> str:
        sent = f", sent {match.applied_on}" if match.applied_on else ""
        return (
            f"  {match.application_id}  {match.company}: {match.title} "
            f"({match.status}{sent}): {match.why}"
        )

    if result.duplicate:
        lines = ["DUPLICATE, not added:", line(result.duplicate)]
    elif result.similar and not result.application_id:
        lines = ["Maybe a duplicate, not added. Pass --separate if it's another role:"]
        lines += [line(match) for match in result.similar]
    elif result.application_id:
        lines = [f"Added as application {result.application_id}. Text: {result.posting}"]
    else:
        lines = ["No duplicate found."]
    if result.same_company:
        lines.append("Also at this company:")
        lines += [line(match) for match in result.same_company]
    emit(result.to_dict(), args.json, "\n".join(lines))
    return 0


def _span(name: str, text: str) -> tuple[int, int]:
    try:
        return tracker.parse_pay_range(text)
    except tracker.TrackerError as error:
        raise CommandError(f"--{name}: {error}") from None


def cmd_grade(args: argparse.Namespace) -> int:
    ws = find_workspace()
    loaded = prefs.load(ws.prefs_path)
    allowed = loaded.grading.categories
    if args.category and allowed and args.category not in allowed:
        raise CommandError(f"--category must be one of {', '.join(allowed)}")
    low, high = _span("pay", args.pay)
    base = _span("base", args.base) if args.base else (None, None)
    pay = grading.Pay(low, high, "ote" if args.ote else "base", args.estimated, *base)
    currency = loaded.search.currency
    with open_tracker(ws) as conn:
        stopped = outcomes.stopped(outcomes.by_category(conn), loaded.stop_loss.rejections)
        decision = grading.decide(
            args.grade, args.reason, args.level, pay, loaded,
            exception=args.exception, stopped=args.category in stopped,
        )  # fmt: skip
        paid = grading.pay_text(pay, currency)
        tracker.record_grade(
            conn, args.application, tracker.Clock(),
            application={
                "grade": decision.grade, "grade_reason": decision.reason,
                "level": decision.level, "call": decision.call,
                **({"category": args.category} if args.category else {}),
            },
            role={
                "pay_min": low, "pay_max": high, "pay_currency": currency, "pay_period": "year",
                "pay_basis": pay.basis, "pay_estimated": int(pay.estimated),
                "base_min": pay.base_low, "base_max": pay.base_high,
            },
            note=f"Graded {decision.line}. {paid}. Level: {decision.level}. "
            f"{decision.call.capitalize()}: {decision.why}",
        )  # fmt: skip
    result = {
        "application_id": args.application, **asdict(decision), "line": decision.line, "pay": paid,
    }  # fmt: skip
    text = (
        f"{decision.line}\nPay: {paid}\nLevel: {decision.level}\n"
        f"{decision.call.upper()}: {decision.why}"
    )
    emit(result, args.json, text)
    return 0


def cmd_rates(args: argparse.Namespace) -> int:
    ws = find_workspace()
    limit = prefs.load(ws.prefs_path).stop_loss.rejections
    with open_tracker(ws) as conn:
        data = outcomes.report(conn, limit)
    emit(data, args.json, outcomes.render(data))
    return 0


def cmd_goals(args: argparse.Namespace) -> int:
    ws = find_workspace()
    goals = prefs.load(ws.prefs_path).goals
    today = date.today()
    with open_tracker(ws) as conn:
        sent = outcomes.sent_rows(conn)
        done = {
            "applications": len(sent),
            "first_conversations": sum(row["screened"] for row in sent),
            "interviews": sum(row["status"] in ("interview", "offer") for row in sent),
            "offers": sum(row["status"] == "offer" for row in sent),
            **people.counts(conn),
        }
    days = (date.fromisoformat(goals.by) - today).days if goals.by else None
    rows = []
    for name, count in done.items():
        target = getattr(goals, name)
        left = max(0, target - count)
        pace = round(left / days, 1) if left and days and days > 0 else None
        rows.append({"goal": name, "done": count, "target": target, "left": left, "per_day": pace})
    lines = [f"{days} days left, to {goals.by}."] if days is not None else []
    for row in rows:
        text = f"  {row['goal'].replace('_', ' '):<20} {row['done']}"
        if row["target"]:
            text += f" of {row['target']}"
        if row["per_day"]:
            text += f", {row['per_day']} a day" if row["per_day"] >= 1 else (
                f", {ceil(row['left'] / days * 7)} a week"
            )  # fmt: skip
        lines.append(text)
    emit({"by": goals.by or None, "days_left": days, "goals": rows}, args.json, "\n".join(lines))
    return 0


def register(command) -> None:
    p = command("paste", cmd_paste, "Track a role from posting text the user pasted")
    p.add_argument("file", help="a file with the text, or - to read it from standard input")
    p.add_argument("--company", required=True)
    p.add_argument("--title", required=True)
    p.add_argument("--url", default="", help="the posting's link, when there is one")
    p.add_argument("--location")
    p.add_argument("--workplace", choices=model.WORKPLACES)
    p.add_argument("--check", action="store_true", help="only look for a duplicate")
    p.add_argument(
        "--separate", action="store_true", help="the user says it isn't one of the similar roles"
    )

    p = command("grade", cmd_grade, "Record a role's letter grade, pay, level and build or skip")
    p.add_argument("application", type=int)
    p.add_argument("--grade", required=True, choices=model.GRADES)
    p.add_argument("--reason", required=True, help="one line")
    p.add_argument("--level", required=True, choices=model.LEVELS)
    p.add_argument("--pay", required=True, help="yearly, like 200k-250k")
    p.add_argument("--estimated", action="store_true", help="the posting doesn't state this pay")
    p.add_argument("--ote", action="store_true", help="--pay is on-target earnings")
    p.add_argument("--base", help="the base part of on-target earnings, stated or estimated")
    p.add_argument("--category", help="the user's group for it, such as Operations")
    p.add_argument(
        "--exception", choices=grading.EXCEPTIONS, help="a reason to build a borderline grade"
    )

    command("rates", cmd_rates, "Show reply rates, and categories to stop applying in")
    command("goals", cmd_goals, "Show progress on your targets")
