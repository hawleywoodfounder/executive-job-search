"""Turning a posting the user pasted into a tracked role.

The duplicate check comes first and changes nothing. It's stricter than the
one for job boards, because pasted postings often have no link and titles are
retyped: it also compares the text itself and lists similar roles.
"""

from __future__ import annotations

import hashlib
import sqlite3
from dataclasses import asdict, dataclass, field
from pathlib import Path

from jobsearch import model, tracker
from jobsearch.db import transaction
from jobsearch.errors import JobsearchError
from jobsearch.files import write_atomic
from jobsearch.find import slug

SOURCE = "pasted"
MIN_TEXT = 40
# Words a title must share with another at the same company to be worth asking about.
SIMILAR = 0.5


class IntakeError(JobsearchError):
    pass


@dataclass(frozen=True)
class Match:
    application_id: int
    company: str
    title: str
    status: str
    applied_on: str | None
    why: str


@dataclass
class Result:
    application_id: int | None = None
    role_id: int | None = None
    posting: str | None = None  # the saved text, relative to the workspace
    duplicate: Match | None = None
    similar: list[Match] = field(default_factory=list)
    # Other applications at this company, whatever the title.
    same_company: list[Match] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {**asdict(self), "added": self.application_id is not None}


def text_id(text: str) -> str:
    """The same for the same words, however they were spaced or wrapped."""
    words = " ".join(text.split()).casefold()
    return "text:" + hashlib.sha256(words.encode()).hexdigest()[:20]


def _match(row: dict, why: str) -> Match:
    return Match(row["id"], row["company"], row["title"], row["status"], row["applied_on"], why)


def check(conn: sqlite3.Connection, company: str, title: str, text: str, url: str = "") -> Result:
    """What the tracker already holds for this posting. Changes nothing."""
    result = Result()
    by_role = {}
    rows = [
        dict(row)
        for row in conn.execute(
            tracker.APPLICATIONS_VIEW.replace("SELECT\n    a.id,", "SELECT\n    a.id, a.role_id,")
            + " ORDER BY a.id"
        )
    ]
    for row in rows:
        by_role[row["role_id"]] = row

    def role_of(sql: str, value: str) -> dict | None:
        for found in conn.execute(sql, (value,)):
            if found["role_id"] in by_role:
                return by_role[found["role_id"]]
        return None

    same_text = role_of("SELECT role_id FROM postings WHERE external_id = ?", text_id(text))
    if same_text:
        result.duplicate = _match(same_text, "the same posting text")
    if url and not result.duplicate:
        same_url = role_of("SELECT role_id FROM postings WHERE url_key = ?", model.url_key(url))
        if same_url:
            result.duplicate = _match(same_url, "the same link")

    wanted, words = model.company_key(company), set(model.title_words(title))
    for row in rows:
        if model.company_key(row["company"]) != wanted:
            continue
        theirs = set(model.title_words(row["title"]))
        if model.title_key(row["title"]) == model.title_key(title):
            result.duplicate = result.duplicate or _match(row, "the same company and title")
        elif words and theirs and len(words & theirs) / min(len(words), len(theirs)) >= SIMILAR:
            result.similar.append(_match(row, "a similar title at the same company"))
        else:
            result.same_company.append(_match(row, "another role at the same company"))
    return result


def add(
    conn: sqlite3.Connection,
    root: Path,
    text: str,
    clock: tracker.Clock,
    *,
    company: str,
    title: str,
    url: str = "",
    location: str | None = None,
    workplace: str | None = None,
    separate: bool = False,
) -> Result:
    """Check for a duplicate, then track the role as found and save its text.

    A similar title stops it too, until the user says it's a separate role.
    A certain duplicate is never added.
    """
    if len(text.strip()) < MIN_TEXT:
        raise IntakeError("the posting text is too short to be a posting")
    if not company.strip() or not title.strip():
        raise IntakeError("a role needs a company and a title")
    with transaction(conn):
        result = check(conn, company, title, text, url)
        if result.duplicate or (result.similar and not separate):
            return result
        recorded = tracker.record_posting(
            conn,
            tracker.Posting(
                company=company,
                title=title,
                url=url,
                source=SOURCE,
                external_id=text_id(text),
                location=location,
                workplace=workplace,
            ),
            clock,
        )
        result.role_id = recorded.role_id
        result.application_id = tracker.track(conn, recorded.role_id, clock, note="Pasted posting")
        folder = root / "postings"
        folder.mkdir(exist_ok=True)
        # Named as `find` names them, so `prepare` picks the text up.
        name = f"{recorded.posting_id}-{slug(company, 30)}-{slug(title, 50)}.md"
        head = [f"# {title.strip()}", "", f"- Company: {company.strip()}"]
        head += [f"- Location: {location}"] if location else []
        head += [f"- Link: {url}"] if url else []
        write_atomic(folder / name, "\n".join(head) + "\n\n" + text.strip() + "\n")
        result.posting = f"postings/{name}"
    return result
