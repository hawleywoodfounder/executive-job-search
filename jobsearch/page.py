"""The two-column resume as a web page, for printing to PDF.

The page has the same measurements as the Word file in `docx.py`, so the two
match. A Chromium-based browser prints it headlessly, as it does the one-page
resume: no window opens, and nothing has to be clicked.
"""

from __future__ import annotations

import base64
import html
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path

from jobsearch import docx, resume
from jobsearch.bank import Job, Resume
from jobsearch.errors import JobsearchError

# Calibri ships inside Microsoft Office on a Mac and isn't installed for other
# programs. (weight, style): file name.
_CALIBRI = {
    ("400", "normal"): "Calibri.ttf",
    ("700", "normal"): "Calibrib.ttf",
    ("400", "italic"): "Calibrii.ttf",
}
_OFFICE_FONTS = (Path("/Applications/Microsoft Word.app/Contents/Resources/DFonts"),)
# Calibri's own line height, which Word multiplies by a paragraph's spacing.
_LINE = 1.2207


class PdfError(JobsearchError):
    pass


def _points(twips: float) -> str:
    return f"{twips / 20:g}pt"


def font_faces(font: str, folders: tuple[Path, ...] = _OFFICE_FONTS) -> str:
    """`@font-face` rules for Calibri from Office's copy, or nothing."""
    if font != "Calibri" or sys.platform != "darwin":
        return ""
    for folder in folders:
        files = {style: folder / name for style, name in _CALIBRI.items()}
        if all(path.is_file() for path in files.values()):
            return "".join(
                f'@font-face{{font-family:"Calibri";font-weight:{weight};font-style:{style};'
                "src:url(data:font/ttf;base64,"
                f"{base64.b64encode(path.read_bytes()).decode()})}}"
                for (weight, style), path in files.items()
            )
    return ""


def _css(r: Resume) -> str:
    font = r.font.replace("\\", "").replace('"', "").replace("<", "")
    margin = " ".join(
        _points(t) for t in (docx.TOP, docx.SIDE_MARGIN, docx.BOTTOM, docx.SIDE_MARGIN)
    )
    size = f"{docx.PAGE_WIDTH / 1440:g}in {docx.PAGE_HEIGHT / 1440:g}in"
    return f"""
@page {{ size: {size}; margin: {margin}; }}
* {{ box-sizing: border-box; margin: 0; padding: 0; }}
body {{ font: 10pt/{_LINE} "{font}", Carlito, Arial, sans-serif; color: #000;
  font-variant-ligatures: none; }}
header {{ text-align: center; }}
h1 {{ font-size: 22pt; color: #{r.accent}; margin-bottom: 1.5pt; }}
.headline {{ font-weight: 700; color: #{r.muted}; margin-bottom: 2.5pt; white-space: pre-wrap; }}
.contact {{ font-size: 9.5pt; white-space: pre-wrap; padding-bottom: 8pt;
  border-bottom: 1pt solid #{r.accent}; margin-bottom: 24.9pt; }}
table {{ width: {_points(docx.SIDE + docx.MAIN)}; border-collapse: collapse;
  table-layout: fixed; }}
table + table {{ break-before: page; }}
td {{ vertical-align: top; }}
.side {{ width: {_points(docx.SIDE)}; padding-right: 11pt; font-size: 9.5pt; }}
.main {{ width: {_points(docx.MAIN)}; padding-left: 13pt; border-left: .75pt solid #999; }}
h2 {{ font-size: 10pt; color: #{r.accent}; text-transform: uppercase; padding-bottom: 3pt;
  border-bottom: .75pt solid #{r.accent}; margin: 8.5pt 0 4.5pt; break-after: avoid; }}
td > h2:first-child {{ margin-top: 0; }}
.summary {{ line-height: {_LINE * 268 / 240:.4f}; margin-bottom: 3pt; }}
h3 {{ font-size: 10.5pt; margin: 6.5pt 0 .5pt; break-after: avoid; }}
.place, .about {{ font-size: 9.5pt; color: #{r.muted}; margin-bottom: .5pt;
  white-space: pre-wrap; break-after: avoid; }}
.about {{ font-style: italic; margin-bottom: 2pt; }}
ul {{ list-style: none; }}
li {{ position: relative; margin-bottom: 3.1pt; padding-left: 13pt; }}
li::before {{ content: "\\2022"; position: absolute; left: 3pt; }}
.main li {{ line-height: {_LINE * 260 / 240:.4f}; margin-bottom: 2.5pt; padding-left: 15pt; }}
.main li::before {{ left: 5pt; }}
.label {{ font-weight: 700; color: #{r.muted}; margin: 1pt 0 3.1pt; }}
.item {{ font-weight: 700; margin: 2pt 0 1pt; }}
.detail {{ color: #{r.muted}; margin-bottom: 3.5pt; }}
.school {{ margin-bottom: 1pt; }}
.school:first-of-type {{ font-weight: 700; }}
.school.more {{ color: #{r.muted}; }}
.school.last {{ margin-bottom: 3pt; }}
"""


def _rich(text: str) -> str:
    parts = html.escape(text).split("**")
    return "".join(f"<b>{part}</b>" if i % 2 else part for i, part in enumerate(parts))


def _div(name: str, text: str) -> str:
    return f'<div class="{name}">{html.escape(text)}</div>'


def _list(items: tuple[str, ...]) -> str:
    return "<ul>" + "".join(f"<li>{_rich(item)}</li>" for item in items) + "</ul>"


def _job(job: Job) -> str:
    place = f"{job.company}  |  {job.dates}" if job.dates else job.company
    about = _div("about", job.about) if job.about else ""
    return f"<h3>{html.escape(job.title)}</h3>{_div('place', place)}{about}{_list(job.bullets)}"


def _table(side: str, main: str) -> str:
    return f'<table><tr><td class="side">{side}</td><td class="main">{main}</td></tr></table>'


def render_html(r: Resume, *, faces: str | None = None) -> str:
    side = ""
    if r.education:
        side += "<h2>Education</h2>"
        for i, line in enumerate(r.education):
            extra = (" more" if i > 1 else "") + (" last" if i == len(r.education) - 1 else "")
            side += _div(f"school{extra}", line)
    if r.skills:
        side += "<h2>Key Skills</h2>"
        side += "".join(_div("label", title) + _list(items) for title, items in r.skills)
    first, rest = r.jobs[: r.page_one_jobs], r.jobs[r.page_one_jobs :]
    main = f'<h2>Professional Summary</h2><p class="summary">{_rich(r.summary)}</p>'
    main += "<h2>Professional Experience</h2>" + "".join(map(_job, first))
    body = _table(side, main)
    if rest or r.panels:
        side = "".join(
            f"<h2>{html.escape(panel.title)}</h2>"
            + "".join(_div("item", name) + _div("detail", detail) for name, detail in panel.items)
            for panel in r.panels
        )
        main = "<h2>Professional Experience Continued</h2>" + "".join(map(_job, rest))
        body += _table(side, main if rest else "")
    faces = font_faces(r.font) if faces is None else faces
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        f"<title>{html.escape(f'{r.name} - {r.headline}')}</title>"
        f"<style>{faces}{_css(r)}</style></head><body><header><h1>{html.escape(r.name)}</h1>"
        f"{_div('headline', r.headline_line)}{_div('contact', r.contact_line)}</header>"
        f"{body}</body></html>"
    )


def to_pdf(r: Resume, *, browser: str | None = None, run: Callable | None = None) -> bytes:
    browser = browser or resume.find_browser()
    if browser is None:
        raise PdfError(
            "making the PDF needs Chrome, Chromium, Edge or Brave, and none was found. "
            f"Install one, or set {resume.BROWSER_ENV} to its path."
        )
    with tempfile.TemporaryDirectory(prefix="jobsearch-page-") as folder:
        source, target = Path(folder) / "resume.html", Path(folder) / "resume.pdf"
        source.write_text(render_html(r), encoding="utf-8")
        try:
            resume.print_pdf(browser, source, target, run=run, timeout=60)
        except resume.PrintError as error:
            raise PdfError(str(error)) from None
        return target.read_bytes()
