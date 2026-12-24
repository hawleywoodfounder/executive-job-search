"""A two-column resume built from a bank of approved bullets.

`profile/resume-bank.toml` holds what never changes from one application to the
next: the name and contact line, the education, the jobs with their dates, the
panels beside page two, and every bullet the user approved, each under a short
key. Each application has a `resume-plan.toml` that picks from it: a headline,
a summary, the skills to list, and which bullets go under each job. A plan can
add wording of its own, which `compose` lists as `new_text` so it's traced to
the profile before the resume is used.

See docs/resumes.md for both formats.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from jobsearch.errors import JobsearchError

BANK_FILE = "resume-bank.toml"
PLAN_FILE = "resume-plan.toml"
_COLOR = re.compile(r"[0-9A-Fa-f]{6}")


class BankError(JobsearchError):
    """Raised when the bank or a plan can't be used. Lists every problem found."""

    def __init__(self, source: str, problems: list[str]):
        self.problems = problems
        super().__init__(f"{source}: " + "; ".join(problems))


@dataclass(frozen=True)
class Job:
    id: str
    title: str
    company: str
    dates: str
    about: str
    bullets: tuple[str, ...]


@dataclass(frozen=True)
class Panel:
    title: str
    items: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class Resume:
    """Everything on the page, in order."""

    name: str
    contact: str
    headline: str
    summary: str
    education: tuple[str, ...]
    skills: tuple[tuple[str, tuple[str, ...]], ...]
    jobs: tuple[Job, ...]
    page_one_jobs: int
    panels: tuple[Panel, ...]
    pages: int = 2
    font: str = "Calibri"
    accent: str = "1F3A5F"
    muted: str = "555555"
    # Wording this plan wrote, which isn't in the bank: (where, text).
    new_text: tuple[tuple[str, str], ...] = field(default=(), compare=False)

    @property
    def headline_line(self) -> str:
        """The headline as printed: capitals, with room around the bar."""
        return self.headline.upper().replace(" | ", "  |  ")

    @property
    def contact_line(self) -> str:
        return self.contact.replace(" | ", "  |  ")

    def to_markdown(self) -> str:
        """The resume's text, one claim to a line, for the claim checks."""
        lines = [f"# {self.name}", self.contact, "", self.headline, "", self.summary]
        for job in self.jobs:
            lines += ["", f"## {job.title}, {job.company}"]
            lines += [part for part in (job.dates, job.about) if part]
            lines += [f"- {bullet}" for bullet in job.bullets]
        lines += ["", "## Education", *self.education]
        for title, items in self.skills:
            lines += ["", f"## {title}", *(f"- {item}" for item in items)]
        for panel in self.panels:
            lines += ["", f"## {panel.title}", *(f"- {a}: {b}" for a, b in panel.items)]
        return "\n".join(lines) + "\n"


class _Reader:
    """Reads typed values out of a table, collecting problems instead of stopping."""

    def __init__(self) -> None:
        self.problems: list[str] = []

    def text(self, table: dict, key: str, where: str, *, needed: bool = True) -> str:
        value = table.get(key, "")
        if not isinstance(value, str):
            self.problems.append(f"{where}{key} must be text")
            return ""
        value = " ".join(value.split())
        if needed and not value:
            self.problems.append(f"{where}{key} is missing")
        return value

    def texts(self, table: dict, key: str, where: str) -> tuple[str, ...]:
        value = table.get(key, [])
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            self.problems.append(f"{where}{key} must be a list of text")
            return ()
        return tuple(" ".join(v.split()) for v in value if v.strip())

    def count(self, table: dict, key: str, where: str, default: int) -> int:
        value = table.get(key, default)
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            self.problems.append(f"{where}{key} must be a whole number of at least 1")
            return default
        return value

    def table(self, table: dict, key: str, where: str) -> dict[str, Any]:
        value = table.get(key, {})
        if not isinstance(value, dict):
            self.problems.append(f"[{where}{key}] must be a table")
            return {}
        return value

    def tables(self, table: dict, key: str) -> list[dict[str, Any]]:
        value = table.get(key, [])
        if not isinstance(value, list) or not all(isinstance(v, dict) for v in value):
            self.problems.append(f"write each of the {key} as [[{key}]]")
            return []
        return value

    def unknown(self, table: dict, known: set[str], where: str) -> None:
        extra = sorted(set(table) - known)
        if extra:
            self.problems.append(f"{where}unknown: {', '.join(extra)}")


@dataclass(frozen=True)
class BankJob:
    id: str
    title: str
    company: str
    dates: str
    about: str
    bullets: dict[str, str]
    default: tuple[str, ...]


@dataclass(frozen=True)
class Bank:
    name: str
    contact: str
    education: tuple[str, ...]
    jobs: tuple[BankJob, ...]
    panels: tuple[Panel, ...]
    required: tuple[str, ...]  # "<job>.<bullet>" that every resume carries
    page_one_jobs: int
    pages: int
    headline_max: int
    font: str
    accent: str
    muted: str


def _read(path: Path) -> dict[str, Any]:
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise BankError(path.name, [f"{path} doesn't exist"]) from None
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as error:
        raise BankError(path.name, [f"isn't valid TOML: {error}"]) from None


def load(path: Path) -> Bank:
    data, read = _read(path), _Reader()
    read.unknown(
        data,
        {"name", "contact", "education", "required", "page_one_jobs", "pages", "headline_max",
         "font", "accent", "muted", "jobs", "panels"},
        "",
    )  # fmt: skip
    jobs = []
    for index, raw in enumerate(read.tables(data, "jobs"), start=1):
        job_id = read.text(raw, "id", f"job {index}: ")
        where = f"{job_id or f'job {index}'}: "
        read.unknown(raw, {"id", "title", "company", "dates", "about", "default", "bullets"}, where)
        table = read.table(raw, "bullets", where)
        bullets = {key: read.text(table, key, where) for key in table}
        default = read.texts(raw, "default", where)
        for key in default:
            if key not in bullets:
                read.problems.append(f"{where}no bullet {key!r}")
        jobs.append(
            BankJob(
                job_id,
                read.text(raw, "title", where),
                read.text(raw, "company", where),
                read.text(raw, "dates", where, needed=False),
                read.text(raw, "about", where, needed=False),
                bullets,
                default,
            )
        )
    ids = [job.id for job in jobs]
    if not jobs:
        read.problems.append("no [[jobs]]")
    if len(set(ids)) != len(ids):
        read.problems.append("two jobs share an id")
    panels = []
    for raw in read.tables(data, "panels"):
        title = read.text(raw, "title", "panel: ")
        items = raw.get("items", [])
        if not isinstance(items, list) or not all(
            isinstance(i, list) and len(i) == 2 and all(isinstance(t, str) for t in i)
            for i in items
        ):
            read.problems.append(f'panel {title}: write items as ["Name", "detail"] pairs')
            items = []
        panels.append(Panel(title, tuple((a, b) for a, b in items)))
    required = read.texts(data, "required", "")
    known = {f"{job.id}.{key}" for job in jobs for key in job.bullets}
    read.problems += [f"required: no bullet {name!r}" for name in required if name not in known]
    colors = {}
    for key, default in (("accent", "1F3A5F"), ("muted", "555555")):
        colors[key] = read.text(data, key, "", needed=False) or default
        if not _COLOR.fullmatch(colors[key]):
            read.problems.append(f"{key} must be a color such as 1F3A5F")
    bank = Bank(
        name=read.text(data, "name", ""),
        contact=read.text(data, "contact", ""),
        education=read.texts(data, "education", ""),
        jobs=tuple(jobs),
        panels=tuple(panels),
        required=required,
        page_one_jobs=read.count(data, "page_one_jobs", "", 2),
        pages=read.count(data, "pages", "", 2),
        headline_max=read.count(data, "headline_max", "", 95),
        font=read.text(data, "font", "", needed=False) or "Calibri",
        **colors,
    )
    if read.problems:
        raise BankError(path.name, read.problems)
    return bank


@dataclass(frozen=True)
class Plan:
    headline: str
    summary: str
    professional: tuple[str, ...]
    technical: tuple[str, ...]
    page_one_jobs: int
    bullets: dict[str, tuple[str, ...]]
    wording: dict[str, dict[str, str]]
    file_company: str
    file_role: str


def load_plan(path: Path, bank: Bank) -> Plan:
    data, read = _read(path), _Reader()
    read.unknown(
        data,
        {"headline", "summary", "professional_skills", "technical_skills", "page_one_jobs",
         "bullets", "wording", "file_company", "file_role"},
        "",
    )  # fmt: skip
    jobs = {job.id: job for job in bank.jobs}
    headline = read.text(data, "headline", "")
    if len(headline) > bank.headline_max:
        read.problems.append(
            f"the headline is {len(headline)} characters; the most is {bank.headline_max}"
        )
    bullets = {}
    chosen = read.table(data, "bullets", "")
    new = read.table(data, "wording", "")
    for name in sorted({*chosen, *new} - set(jobs)):
        read.problems.append(f"no job {name!r}; the bank has {', '.join(jobs)}")
    wording: dict[str, dict[str, str]] = {}
    for job_id, job in jobs.items():
        where = f"{job_id}: "
        table = read.table(new, job_id, "wording.") if job_id in new else {}
        wording[job_id] = {key: read.text(table, key, where) for key in table}
        for key in sorted(set(table) & set(job.bullets)):
            read.problems.append(
                f"{where}{key!r} is already in the bank; give new wording a new key"
            )
        bullets[job_id] = (
            read.texts(chosen, job_id, "bullets.") if job_id in chosen else job.default
        )
        known = {*job.bullets, *table}
        read.problems += [f"{where}no bullet {k!r}" for k in bullets[job_id] if k not in known]
        read.problems += [
            f"{where}new wording {k!r} isn't used" for k in table if k not in bullets[job_id]
        ]
        if len(set(bullets[job_id])) != len(bullets[job_id]):
            read.problems.append(f"{where}a bullet is listed twice")
    for name in bank.required:
        job_id, _, key = name.partition(".")
        if key not in bullets.get(job_id, ()):
            read.problems.append(f"every resume needs the bullet {name!r}")
    plan = Plan(
        headline=headline,
        summary=read.text(data, "summary", ""),
        professional=read.texts(data, "professional_skills", ""),
        technical=read.texts(data, "technical_skills", ""),
        page_one_jobs=read.count(data, "page_one_jobs", "", bank.page_one_jobs),
        bullets=bullets,
        wording=wording,
        file_company=read.text(data, "file_company", "", needed=False),
        file_role=read.text(data, "file_role", "", needed=False),
    )
    if read.problems:
        raise BankError(path.name, read.problems)
    return plan


def compose(bank: Bank, plan: Plan) -> Resume:
    jobs, new_text = [], [("headline", plan.headline), ("summary", plan.summary)]
    for job in bank.jobs:
        new = plan.wording[job.id]
        lines = {**job.bullets, **new}
        jobs.append(
            Job(job.id, job.title, job.company, job.dates, job.about,
                tuple(lines[key] for key in plan.bullets[job.id]))
        )  # fmt: skip
        new_text += [(f"{job.id}.{key}", text) for key, text in new.items()]
    skills = (("Professional Skills", plan.professional), ("Technical Skills", plan.technical))
    new_text += [("skill", item) for _, items in skills for item in items]
    return Resume(
        name=bank.name,
        contact=bank.contact,
        headline=plan.headline,
        summary=plan.summary,
        education=bank.education,
        skills=tuple((title, items) for title, items in skills if items),
        jobs=tuple(jobs),
        page_one_jobs=plan.page_one_jobs,
        panels=bank.panels,
        pages=bank.pages,
        font=bank.font,
        accent=bank.accent,
        muted=bank.muted,
        new_text=tuple(new_text),
    )
