"""Commands for resumes built from the bank: list the bank, build, and file."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from jobsearch import bank, claims, docx, library, page, prefs, resume, tracker
from jobsearch.commands.common import CommandError, emit, open_tracker
from jobsearch.files import write_atomic
from jobsearch.workspace import Workspace
from jobsearch.workspace import find as find_workspace

TEXT_FILE = "resume-text.md"


@dataclass(frozen=True)
class _Application:
    id: int
    company: str
    title: str
    folder: Path


def _application(conn, ws: Workspace, application_id: int) -> _Application:
    row = conn.execute(
        "SELECT a.folder, r.title, c.name AS company FROM applications a"
        " JOIN roles r ON r.id = a.role_id JOIN companies c ON c.id = r.company_id"
        " WHERE a.id = ?",
        (application_id,),
    ).fetchone()
    if row is None:
        raise CommandError(f"no application {application_id}")
    if not row["folder"] or not (ws.root / row["folder"]).is_dir():
        raise CommandError(
            f"application {application_id} has no folder yet; run: jobsearch prepare "
            f"{application_id}"
        )
    return _Application(application_id, row["company"], row["title"], ws.root / row["folder"])


def cmd_resume_bank(args: argparse.Namespace) -> int:
    held = bank.load(find_workspace().profile_dir / bank.BANK_FILE)
    data = {
        "name": held.name,
        "headline_max": held.headline_max,
        "pages": held.pages,
        "page_one_jobs": held.page_one_jobs,
        "required": held.required,
        "jobs": [
            {"id": j.id, "title": j.title, "company": j.company, "dates": j.dates,
             "default": j.default, "bullets": j.bullets}
            for j in held.jobs
        ],
    }  # fmt: skip
    lines = [f"{held.name}: {held.pages} pages, headline up to {held.headline_max} characters."]
    for job in held.jobs:
        lines.append(f"{job.id}: {job.title}, {job.company}")
        for key, text in job.bullets.items():
            mark = "!" if f"{job.id}.{key}" in held.required else "*" if key in job.default else " "
            lines.append(f"  {mark} {key}: {text}")
    lines.append("! on every resume, * used unless the plan says otherwise")
    emit(data, args.json, "\n".join(lines))
    return 0


def cmd_build_resume(args: argparse.Namespace) -> int:
    ws = find_workspace()
    settings = prefs.load(ws.prefs_path).resumes
    held = bank.load(ws.profile_dir / bank.BANK_FILE)
    with open_tracker(ws) as conn:
        app = _application(conn, ws, args.application)
    plan = bank.load_plan(app.folder / bank.PLAN_FILE, held)
    made = bank.compose(held, plan)
    name = library.file_name(
        settings, plan.file_company or app.company, plan.file_role or app.title
    )
    text = made.to_markdown()
    facts, _ = claims.load_facts(ws.profile_dir, [])
    forbidden = claims.load_forbidden(ws.profile_dir)
    report = claims.check(text, facts, draft=TEXT_FILE, kind="resume", forbidden=forbidden)
    if report.untraced or report.forbidden:
        found = [f"{i['text']} in {i['context']!r}" for i in (*report.forbidden, *report.untraced)]
        raise CommandError(
            "not built. These don't trace to the profile, or it rules them out: " + "; ".join(found)
        )
    document = docx.render(made)
    docx.validate(document, made)
    pdf = page.to_pdf(made)
    pages = resume.count_pages(pdf)
    if pages != held.pages:
        raise CommandError(
            f"not built. The PDF is {pages} page(s) and must be exactly {held.pages}. "
            "Change how many bullets the plan uses, or its page_one_jobs."
        )
    files = {".docx": document, ".pdf": pdf}
    write_atomic(app.folder / TEXT_FILE, text)
    for suffix, data in files.items():
        write_atomic(app.folder / f"{name}{suffix}", data)
    built = library.Build(
        name=name,
        built_on=date.today().isoformat(),
        pages=pages,
        hashes={suffix: library.digest(data) for suffix, data in files.items()},
    )
    built.save(app.folder)
    paths = {s.lstrip("."): str(app.folder / f"{name}{s}") for s in files}
    result = {
        "application_id": app.id, "name": name, "pages": pages, "draft": paths,
        "text": str(app.folder / TEXT_FILE), "numbers_checked": report.checked,
        "new_text": [{"where": where, "text": line} for where, line in made.new_text],
    }  # fmt: skip
    lines = [f"Built a {pages}-page draft for {app.company}: {app.title}"]
    lines += [f"  {path}" for path in paths.values()]
    lines.append(f"Every number traces ({report.checked} checked). Not from the bank, so trace it:")
    lines += [f"  {where}: {line}" for where, line in made.new_text]
    lines.append("Look at the PDF, then file it.")
    emit(result, args.json, "\n".join(lines))
    return 0


def cmd_file_resume(args: argparse.Namespace) -> int:
    ws = find_workspace()
    settings = prefs.load(ws.prefs_path).resumes
    if not args.traced:
        raise CommandError(
            "trace the new wording first: run the claim tracer on resume-text.md, look at the "
            "PDF's first page, then pass --traced"
        )
    with open_tracker(ws) as conn:
        app = _application(conn, ws, args.application)
        built, written = library.file(app.folder, settings)
        month = library.month_folder(settings, built.built_on)
        tracker.set_fields(
            conn, app.id, {"resume_file": f"{built.name}.pdf"}, tracker.Clock(), currency="USD"
        )
    files = [str(month / f"{built.name}{suffix}") for suffix in library.SUFFIXES]
    result = {"application_id": app.id, "files": files, "written": [str(p) for p in written]}
    head = "Saved:" if written else "Already saved:"
    emit(result, args.json, "\n".join([head, *(f"  {path}" for path in files)]))
    return 0


def register(command) -> None:
    command("resume-bank", cmd_resume_bank, "List the approved bullets a resume is built from")

    p = command(
        "build-resume",
        cmd_build_resume,
        "Build an application's two-column resume, as Word and PDF, from its resume-plan.toml",
    )
    p.add_argument("application", type=int, help="the application ID")

    p = command(
        "file-resume",
        cmd_file_resume,
        "Save a built resume to your resumes folder, under this month. Never replaces a file",
    )
    p.add_argument("application", type=int, help="the application ID")
    p.add_argument(
        "--traced",
        action="store_true",
        help="every claim in the new wording was traced to the profile and page one was looked at",
    )
