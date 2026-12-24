"""Writing a two-column resume as a Word document, with the standard library.

A .docx file is a zip of XML parts. This writes only the parts a resume needs.
Sizes are Word's own units: twentieths of a point for spacing and widths, half
points for font sizes, and eighths of a point for borders.
"""

from __future__ import annotations

import io
import xml.etree.ElementTree as ET
import zipfile
from xml.sax.saxutils import escape, quoteattr

from jobsearch.bank import Job, Resume
from jobsearch.errors import JobsearchError

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_TYPES = "application/vnd.openxmlformats-officedocument.wordprocessingml"
_RELS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PACKAGE = "http://schemas.openxmlformats.org/package/2006"
_HEAD = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
_CORE = f"{_PACKAGE}/metadata/core-properties"

PAGE_WIDTH, PAGE_HEIGHT, SIDE_MARGIN = 12240, 15840, 820
TOP, BOTTOM = 640, 700
SIDE, MAIN = 2900, 7700
_MAIN_LIST, _SIDE_LIST = 1, 2


class DocxError(JobsearchError):
    pass


class _Writer:
    def __init__(self, resume: Resume):
        self.resume = resume

    def run(
        self, text: str, size: int, *, bold: bool = False, italic: bool = False, color: str = ""
    ) -> str:
        font = quoteattr(self.resume.font)
        style = f"<w:rFonts w:ascii={font} w:hAnsi={font} w:eastAsia={font} w:cs={font}/>"
        style += "<w:b/><w:bCs/>" if bold else ""
        style += "<w:i/><w:iCs/>" if italic else ""
        style += f'<w:color w:val="{color}"/>' if color else ""
        style += f'<w:sz w:val="{size}"/><w:szCs w:val="{size}"/>'
        held = f'<w:t xml:space="preserve">{escape(_clean(text))}</w:t>'
        return f"<w:r><w:rPr>{style}</w:rPr>{held}</w:r>"

    def rich(self, text: str, size: int) -> str:
        """Runs for text with `**bold**` spans."""
        parts = text.split("**")
        return "".join(
            self.run(part, size, bold=i % 2 == 1) for i, part in enumerate(parts) if part
        )

    @staticmethod
    def paragraph(
        runs: str,
        *,
        before: int = 0,
        after: int = 0,
        line: int = 0,
        keep: bool = False,
        listed: int = 0,
        rule: str = "",
        center: bool = False,
    ) -> str:
        # Word needs these in this order.
        style = "<w:keepNext/>" if keep else ""
        if listed:
            style += f'<w:numPr><w:ilvl w:val="0"/><w:numId w:val="{listed}"/></w:numPr>'
        style += rule
        spacing = f'<w:spacing w:before="{before}" w:after="{after}"'
        style += spacing + (f' w:line="{line}" w:lineRule="auto"/>' if line else "/>")
        style += '<w:jc w:val="center"/>' if center else ""
        return f"<w:p><w:pPr>{style}</w:pPr>{runs}</w:p>"

    def rule(self, size: int, space: int) -> str:
        return (
            f'<w:pBdr><w:bottom w:val="single" w:sz="{size}" w:space="{space}"'
            f' w:color="{self.resume.accent}"/></w:pBdr>'
        )

    def heading(self, text: str, *, first: bool = False) -> str:
        run = self.run(text.upper(), 20, bold=True, color=self.resume.accent)
        return self.paragraph(
            run, before=0 if first else 170, after=90, keep=True, rule=self.rule(6, 3)
        )

    def job(self, job: Job) -> str:
        muted = self.resume.muted
        place = f"{job.company}  |  {job.dates}" if job.dates else job.company
        out = self.paragraph(self.run(job.title, 21, bold=True), before=130, after=10, keep=True)
        out += self.paragraph(self.run(place, 19, color=muted), after=10, keep=True)
        if job.about:
            about = self.run(job.about, 19, italic=True, color=muted)
            out += self.paragraph(about, after=40, keep=True)
        for bullet in job.bullets:
            out += self.paragraph(self.rich(bullet, 20), after=50, line=260, listed=_MAIN_LIST)
        return out

    def header(self) -> str:
        r = self.resume
        return (
            self.paragraph(self.run(r.name, 44, bold=True, color=r.accent), after=30, center=True)
            + self.paragraph(
                self.run(r.headline_line, 20, bold=True, color=r.muted), after=50, center=True
            )
            + self.paragraph(
                self.run(r.contact_line, 19), after=110, rule=self.rule(8, 8), center=True
            )
            + self.paragraph(self.run("", 4), after=140)
        )

    def first_side(self) -> str:
        r = self.resume
        out = ""
        if r.education:
            out += self.heading("Education", first=True)
            last = len(r.education) - 1
            for i, line in enumerate(r.education):
                run = self.run(line, 19, bold=i == 0, color=r.muted if i > 1 else "")
                out += self.paragraph(run, after=60 if i == last else 20)
        if r.skills:
            out += self.heading("Key Skills", first=not r.education)
            for title, items in r.skills:
                label = self.run(title, 19, bold=True, color=r.muted)
                out += self.paragraph(label, before=20, after=62, keep=True)
                for item in items:
                    out += self.paragraph(self.run(item, 19), after=62, listed=_SIDE_LIST)
        return out

    def second_side(self) -> str:
        out = ""
        for i, panel in enumerate(self.resume.panels):
            out += self.heading(panel.title, first=i == 0)
            for name, detail in panel.items:
                bold = self.run(name, 19, bold=True)
                out += self.paragraph(bold, before=40, after=20, keep=True)
                out += self.paragraph(self.run(detail, 19, color=self.resume.muted), after=70)
        return out

    @staticmethod
    def grid(side: str, main: str) -> str:
        none = "".join(f'<w:{edge} w:val="nil"/>' for edge in ("top", "left", "bottom", "right"))
        inside = '<w:insideH w:val="nil"/><w:insideV w:val="nil"/>'

        def cell(width: int, body: str, borders: str, left: int, right: int) -> str:
            margins = (
                f'<w:top w:w="0" w:type="dxa"/><w:left w:w="{left}" w:type="dxa"/>'
                f'<w:bottom w:w="0" w:type="dxa"/><w:right w:w="{right}" w:type="dxa"/>'
            )
            return (
                f'<w:tc><w:tcPr><w:tcW w:w="{width}" w:type="dxa"/>'
                f"<w:tcBorders>{borders}</w:tcBorders><w:tcMar>{margins}</w:tcMar></w:tcPr>"
                f"{body or '<w:p/>'}</w:tc>"
            )

        line = none.replace(
            '<w:left w:val="nil"/>',
            '<w:left w:val="single" w:sz="6" w:space="0" w:color="999999"/>',
        )
        return (
            f'<w:tbl><w:tblPr><w:tblW w:w="{SIDE + MAIN}" w:type="dxa"/>'
            f"<w:tblBorders>{none}{inside}</w:tblBorders>"
            '<w:tblLayout w:type="fixed"/></w:tblPr>'
            f'<w:tblGrid><w:gridCol w:w="{SIDE}"/><w:gridCol w:w="{MAIN}"/></w:tblGrid>'
            f"<w:tr>{cell(SIDE, side, none, 0, 220)}{cell(MAIN, main, line, 260, 0)}</w:tr></w:tbl>"
        )

    def body(self) -> str:
        r = self.resume
        first, rest = r.jobs[: r.page_one_jobs], r.jobs[r.page_one_jobs :]
        main = self.heading("Professional Summary", first=True)
        main += self.paragraph(self.rich(r.summary, 20), after=60, line=268)
        main += self.heading("Professional Experience") + "".join(map(self.job, first))
        out = self.header() + self.grid(self.first_side(), main)
        if rest or r.panels:
            page_break = '<w:r><w:rPr><w:sz w:val="2"/></w:rPr><w:br w:type="page"/></w:r>'
            out += self.paragraph(page_break)
            more = ""
            if rest:
                more = self.heading("Professional Experience Continued", first=True)
                more += "".join(map(self.job, rest))
            out += self.grid(self.second_side(), more)
        # Word needs a paragraph after a table; one point high, so it adds no page.
        out += (
            '<w:p><w:pPr><w:spacing w:before="0" w:after="0" w:line="20" w:lineRule="exact"/>'
            '<w:rPr><w:sz w:val="2"/></w:rPr></w:pPr></w:p>'
        )
        return out


def _clean(text: str) -> str:
    """Text without control characters, which XML can't hold."""
    return "".join(c for c in text if c >= " " or c == "\t")


def _numbering() -> str:
    lists = ""
    for number, indent in ((_MAIN_LIST, 300), (_SIDE_LIST, 260)):
        lists += (
            f'<w:abstractNum w:abstractNumId="{number}">'
            '<w:multiLevelType w:val="hybridMultilevel"/>'
            '<w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="bullet"/>'
            '<w:lvlText w:val="\u2022"/><w:lvlJc w:val="left"/>'
            f'<w:pPr><w:ind w:left="{indent}" w:hanging="200"/></w:pPr></w:lvl></w:abstractNum>'
        )
    for number in (_MAIN_LIST, _SIDE_LIST):
        lists += f'<w:num w:numId="{number}"><w:abstractNumId w:val="{number}"/></w:num>'
    return f'{_HEAD}<w:numbering xmlns:w="{W}">{lists}</w:numbering>'


def _styles(font: str) -> str:
    name = quoteattr(font)
    return (
        f'{_HEAD}<w:styles xmlns:w="{W}"><w:docDefaults><w:rPrDefault><w:rPr>'
        f"<w:rFonts w:ascii={name} w:hAnsi={name} w:eastAsia={name} w:cs={name}/>"
        '<w:sz w:val="20"/><w:szCs w:val="20"/><w:lang w:val="en-US"/></w:rPr></w:rPrDefault>'
        '<w:pPrDefault/></w:docDefaults><w:style w:type="paragraph" w:default="1"'
        ' w:styleId="Normal"><w:name w:val="Normal"/><w:qFormat/></w:style></w:styles>'
    )


# Without this, Word opens the file in its compatibility mode.
_SETTINGS = (
    f'{_HEAD}<w:settings xmlns:w="{W}"><w:compat><w:compatSetting'
    ' w:name="compatibilityMode" w:uri="http://schemas.microsoft.com/office/word" w:val="15"/>'
    "</w:compat></w:settings>"
)


def render(resume: Resume) -> bytes:
    """The resume as .docx bytes. The same resume always gives the same bytes."""
    section = (
        f'<w:sectPr><w:pgSz w:w="{PAGE_WIDTH}" w:h="{PAGE_HEIGHT}"/>'
        f'<w:pgMar w:top="{TOP}" w:right="{SIDE_MARGIN}" w:bottom="{BOTTOM}"'
        f' w:left="{SIDE_MARGIN}" w:header="0" w:footer="0" w:gutter="0"/></w:sectPr>'
    )
    title = escape(_clean(f"{resume.name} - {resume.headline}"))
    creator = escape(_clean(resume.name))
    parts = {
        "[Content_Types].xml": (
            f'{_HEAD}<Types xmlns="{_PACKAGE}/content-types">'
            '<Default Extension="rels"'
            ' ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            f'<Override PartName="/word/document.xml" ContentType="{_TYPES}.document.main+xml"/>'
            f'<Override PartName="/word/styles.xml" ContentType="{_TYPES}.styles+xml"/>'
            f'<Override PartName="/word/numbering.xml" ContentType="{_TYPES}.numbering+xml"/>'
            f'<Override PartName="/word/settings.xml" ContentType="{_TYPES}.settings+xml"/>'
            '<Override PartName="/docProps/core.xml"'
            ' ContentType="application/vnd.openxmlformats-package.core-properties+xml"/></Types>'
        ),
        "_rels/.rels": (
            f'{_HEAD}<Relationships xmlns="{_PACKAGE}/relationships">'
            f'<Relationship Id="rId1" Type="{_RELS}/officeDocument" Target="word/document.xml"/>'
            f'<Relationship Id="rId2" Type="{_PACKAGE}/relationships/metadata/core-properties"'
            ' Target="docProps/core.xml"/></Relationships>'
        ),
        "docProps/core.xml": (
            f'{_HEAD}<cp:coreProperties xmlns:cp="{_CORE}"'
            ' xmlns:dc="http://purl.org/dc/elements/1.1/">'
            f"<dc:title>{title}</dc:title><dc:creator>{creator}</dc:creator></cp:coreProperties>"
        ),
        "word/document.xml": (
            f'{_HEAD}<w:document xmlns:w="{W}"><w:body>{_Writer(resume).body()}{section}'
            "</w:body></w:document>"
        ),
        "word/_rels/document.xml.rels": (
            f'{_HEAD}<Relationships xmlns="{_PACKAGE}/relationships">'
            f'<Relationship Id="rId1" Type="{_RELS}/styles" Target="styles.xml"/>'
            f'<Relationship Id="rId2" Type="{_RELS}/numbering" Target="numbering.xml"/>'
            f'<Relationship Id="rId3" Type="{_RELS}/settings" Target="settings.xml"/>'
            "</Relationships>"
        ),
        "word/styles.xml": _styles(resume.font),
        "word/numbering.xml": _numbering(),
        "word/settings.xml": _SETTINGS,
    }
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, text in parts.items():
            info = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, text.encode("utf-8"))
    return out.getvalue()


def paragraphs(data: bytes) -> list[str]:
    """Each paragraph's text, read back from .docx bytes.

    Raises `DocxError` when the file isn't a sound Word document.
    """
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if archive.testzip() is not None:
                raise DocxError("the Word file is damaged")
            parts = {
                n: archive.read(n) for n in archive.namelist() if n.endswith((".xml", ".rels"))
            }
        trees = {name: ET.fromstring(text) for name, text in parts.items()}
        body = trees["word/document.xml"]
    except (zipfile.BadZipFile, ET.ParseError, KeyError) as error:
        raise DocxError(f"the Word file isn't valid: {error}") from None
    found = []
    for paragraph in body.iter(f"{{{W}}}p"):
        text = "".join(t.text or "" for t in paragraph.iter(f"{{{W}}}t"))
        if text:
            found.append(text)
    return found


def validate(data: bytes, resume: Resume) -> None:
    """Check the file opens as Word XML and holds every line of the resume."""
    held = set(paragraphs(data))
    wanted = [resume.name, resume.contact_line, resume.summary.replace("**", "")]
    for job in resume.jobs:
        wanted += [job.title, *(b.replace("**", "") for b in job.bullets)]
    missing = [text for text in wanted if _clean(text) not in held]
    if missing:
        raise DocxError(f"the Word file is missing {len(missing)} line(s), first: {missing[0]!r}")
