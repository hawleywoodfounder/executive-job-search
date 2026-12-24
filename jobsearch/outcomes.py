"""Reply rates by category, grade and resume version, and the stop-loss rule."""

from __future__ import annotations

import sqlite3
from collections import Counter
from collections.abc import Callable
from dataclasses import asdict, dataclass

from jobsearch import model, status, tracker


@dataclass(frozen=True)
class Rate:
    value: str | None
    sent: int
    screen: int
    rejected: int
    waiting: int

    @property
    def replied(self) -> int:
        """Applications that got any answer. A rejection after a screen counts once."""
        return self.sent - self.silent

    silent: int = 0  # no answer yet, or never


def _reached(conn: sqlite3.Connection) -> dict[int, set[str]]:
    found: dict[int, set[str]] = {}
    for event in conn.execute(
        "SELECT application_id, to_status FROM events WHERE to_status IS NOT NULL"
    ):
        found.setdefault(event["application_id"], set()).add(event["to_status"])
    return found


def sent_rows(conn: sqlite3.Connection) -> list[dict]:
    """Applications that went out, each with `screened` and its own fields.

    "Sent" and "screened" mean what they do in `status.outcomes`.
    """
    reached = _reached(conn)
    fields = tracker.custom_fields(conn)
    rows = []
    for row in tracker.applications(conn):
        now = row["status"]
        ever = reached.get(row["id"], set()) | {now}
        if not ever & set(status.AWAITING_REPLY) and now not in status.SENT_CLOSED:
            continue
        row["screened"] = now in status.REACHED_SCREEN or (
            bool(ever & set(status.REACHED_SCREEN)) and now in model.CLOSED
        )
        mine = fields.get(row["id"], {})
        row["resume"], row["resume_file"] = mine.get("resume"), mine.get("resume_file")
        rows.append(row)
    # Without a version, a file sent more than once is a version of its own, and
    # one sent once was written for that role.
    times = Counter(row["resume_file"] for row in rows)
    for row in rows:
        if not row["resume"] and row["resume_file"]:
            many = times[row["resume_file"]] > 1
            row["resume"] = row["resume_file"] if many else "tailored to the role"
    return rows


def rates(rows: list[dict], key: Callable[[dict], str | None]) -> list[Rate]:
    """One row per value, most sent first. Values never recorded are under None."""
    tallies: dict[str | None, Counter] = {}
    for row in rows:
        tally = tallies.setdefault(key(row), Counter())
        tally["sent"] += 1
        tally["screen"] += row["screened"]
        tally["rejected"] += row["status"] == "rejected"
        tally["waiting"] += row["status"] == "applied"
        tally["silent"] += not row["screened"] and row["status"] != "rejected"
    names = ("sent", "screen", "rejected", "waiting", "silent")
    return [
        Rate(value, **{name: tally[name] for name in names})
        for value, tally in sorted(
            tallies.items(), key=lambda kv: (-kv[1]["sent"], kv[0] is None, kv[0] or "")
        )
    ]


def by_category(conn: sqlite3.Connection) -> list[Rate]:
    return rates(sent_rows(conn), lambda row: row["category"])


def stopped(categories: list[Rate], limit: int) -> list[str]:
    """Categories with `limit` or more rejections and not one screen."""
    if not limit:
        return []
    return [
        rate.value
        for rate in categories
        if rate.value and rate.rejected >= limit and rate.screen == 0
    ]


def report(conn: sqlite3.Connection, limit: int) -> dict:
    rows = sent_rows(conn)
    categories = rates(rows, lambda row: row["category"])
    grades = rates(rows, lambda row: row["grade"])
    order = {grade: i for i, grade in enumerate(("A", *model.GRADES))}
    grades.sort(key=lambda rate: order.get(rate.value, len(order)))

    def plain(items: list[Rate]) -> list[dict]:
        return [{**asdict(item), "replied": item.replied} for item in items]

    return {
        "sent": len(rows),
        "by_category": plain(categories),
        "by_grade": plain(grades),
        "by_resume": plain(rates(rows, lambda row: row["resume"])),
        "stop_after": limit,
        "stopped": stopped(categories, limit),
    }


def render(data: dict) -> str:
    lines = [f"{data['sent']} applications sent."]
    for key, title in (("by_category", "Category"), ("by_grade", "Grade"), ("by_resume", "Resume")):
        items = data[key]
        if not any(item["value"] for item in items):
            continue
        width = max(len(str(item["value"] or "not recorded")) for item in items)
        lines.append(f"\nBy {title.lower()}:")
        for item in items:
            lines.append(
                f"  {item['value'] or 'not recorded':<{width}}  {item['sent']} sent, "
                f"{item['replied']} replied ({item['replied'] / item['sent']:.0%}), "
                f"{item['screen']} screen, {item['rejected']} rejected"
            )
    for name in data["stopped"]:
        lines.append(
            f"\nSTOP: {name} has {data['stop_after']} or more rejections and no screens. "
            "New roles in it are a skip."
        )
    return "\n".join(lines)
