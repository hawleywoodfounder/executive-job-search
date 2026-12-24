import io
import json
import shutil
import tomllib
import zipfile
from pathlib import Path

import pytest

from jobsearch import bank, db, docx, library, page, prefs, prefs_edit, resume
from jobsearch.cli import main
from jobsearch.prefs import Resumes

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "resume-bank.toml"
PLAN = """
headline = "Director of Customer Success | Retention"
summary = "Leader in **billing** software."
professional_skills = ["Retention"]
technical_skills = ["Salesforce"]
file_role = "Director CS"
"""
FACTS = """# Facts
- Failed invoices down 43% in six months.
- 3 regional managers. Dashboard: 12,480 customer accounts. Reports for 40 internal teams.
- Globex Mar 2023 to present. Initech Jun 2021 to Feb 2023.

## Not to claim
- "market leading"
"""


def edit(path, old, new):
    text = path.read_text()
    assert old in text
    path.write_text(text.replace(old, new, 1))


@pytest.fixture
def held(tmp_path):
    path = tmp_path / "bank.toml"
    shutil.copy(EXAMPLE, path)
    return path


def plan_file(tmp_path, text=PLAN):
    path = tmp_path / "plan.toml"
    path.write_text(text)
    return path


def compose(held, tmp_path, text=PLAN):
    loaded = bank.load(held)
    return bank.compose(loaded, bank.load_plan(plan_file(tmp_path, text), loaded))


# --- The bank and the plan ---


def test_a_plan_uses_default_bullets_and_lists_new_wording(held, tmp_path):
    made = compose(held, tmp_path)
    assert [job.id for job in made.jobs] == ["globex", "initech"]
    assert made.jobs[0].bullets == (
        "Cut failed invoices 43% in six months.", "Led 3 regional managers.",
    )  # fmt: skip
    assert dict(made.new_text)["headline"] == "Director of Customer Success | Retention"
    assert not any("invoices" in text for _, text in made.new_text)


def test_a_plan_can_choose_order_and_add_wording(held, tmp_path):
    text = PLAN + (
        '[bullets]\nglobex = ["own", "churn"]\n[wording.globex]\nown = "Rebuilt invoicing."\n'
    )
    made = compose(held, tmp_path, text)
    assert made.jobs[0].bullets[0] == "Rebuilt invoicing."
    assert ("globex.own", "Rebuilt invoicing.") in made.new_text


@pytest.mark.parametrize(("old", "new", "problem"), [
    ('id = "initech"', 'id = "globex"', "share an id"),
    ('required = ["globex.churn"]', 'required = ["globex.nope"]', "required: no bullet"),
    ('default = ["reports"]', 'default = ["nope"]', "no bullet 'nope'"),
    ('name = "Avery Quinn"', 'name = ""', "name is missing"),
    ('name = "Avery Quinn"', 'nmae = "Avery Quinn"', "unknown: nmae"),
    ("pages = 2", "pages = 0", "at least 1"),
    ("pages = 2", 'accent = "red"', "accent must be a color"),
    ('[["Lakeview Prize", "For the billing dashboard"]]', '["Prize"]', "pairs"),
    ("pages = 2", "pages = ", "isn't valid TOML"),
])  # fmt: skip
def test_bank_problems_are_named(held, old, new, problem):
    edit(held, old, new)
    with pytest.raises(bank.BankError, match=problem):
        bank.load(held)


@pytest.mark.parametrize(("extra", "problem"), [
    ('[bullets]\nglobex = ["team"]', "every resume needs the bullet 'globex.churn'"),
    ('[bullets]\nglobex = ["churn", "nope"]', "no bullet 'nope'"),
    ('[bullets]\nglobex = ["churn", "churn"]', "listed twice"),
    ('[bullets]\nhooli = ["churn"]', "no job 'hooli'"),
    ('[wording.globex]\nchurn = "Other words."', "already in the bank"),
    ('[wording.globex]\nown = "Unused."', "isn't used"),
    ("sumary = 1", "unknown: sumary"),
])  # fmt: skip
def test_plan_problems_are_named(held, tmp_path, extra, problem):
    with pytest.raises(bank.BankError, match=problem):
        compose(held, tmp_path, PLAN + extra)


def test_the_headline_has_a_limit(held, tmp_path):
    fits = PLAN.replace("Director of Customer Success | Retention", "x" * 95)
    assert compose(held, tmp_path, fits)
    with pytest.raises(bank.BankError, match="96 characters; the most is 95"):
        compose(held, tmp_path, fits.replace("x" * 95, "x" * 96))


# --- The files ---


def test_the_word_file_holds_every_line(held, tmp_path):
    made = compose(held, tmp_path)
    data = docx.render(made)
    docx.validate(data, made)
    text = docx.paragraphs(data)
    assert text[:3] == [
        "Avery Quinn", "DIRECTOR OF CUSTOMER SUCCESS  |  RETENTION",
        "Columbus, OH  |  avery.quinn@example.com  |  linkedin.com/in/avery-example",
    ]  # fmt: skip
    assert "Leader in billing software." in text  # bold marks aren't printed
    assert "Lakeview Prize" in text and "PROFESSIONAL EXPERIENCE CONTINUED" in text
    assert data == docx.render(made)


def test_text_is_escaped_in_both_files(held, tmp_path):
    made = compose(held, tmp_path, PLAN.replace("Leader in", "R&D <b> leader\\u0007 in"))
    docx.validate(docx.render(made), made)
    assert "R&amp;D &lt;b&gt;" in page.render_html(made, faces="")


def test_a_damaged_word_file_is_caught(held, tmp_path):
    made = compose(held, tmp_path)
    data = docx.render(made)
    with pytest.raises(docx.DocxError, match="isn't valid"):
        docx.validate(data[:200], made)
    other = compose(held, tmp_path, PLAN.replace("billing", "energy"))
    with pytest.raises(docx.DocxError, match="missing 1 line"):
        docx.validate(data, other)
    cut = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as old, zipfile.ZipFile(cut, "w") as new:
        for name in old.namelist():
            if name != "word/document.xml":
                new.writestr(name, old.read(name))
    with pytest.raises(docx.DocxError, match="isn't valid"):
        docx.paragraphs(cut.getvalue())


def test_the_page_has_the_same_lines_and_breaks_once(held, tmp_path):
    html = page.render_html(compose(held, tmp_path), faces="")
    assert html.count("<table>") == 2
    assert "<b>billing</b>" in html
    assert html.index("Awards") > html.index("Cut failed invoices")
    assert "size: 8.5in 11in" in html


def test_fonts_come_from_office_only_when_all_are_there(tmp_path, monkeypatch):
    monkeypatch.setattr("sys.platform", "darwin")
    (tmp_path / "Calibri.ttf").write_bytes(b"x")
    assert page.font_faces("Calibri", (tmp_path,)) == ""
    for name in ("Calibrib.ttf", "Calibrii.ttf"):
        (tmp_path / name).write_bytes(b"x")
    assert page.font_faces("Calibri", (tmp_path,)).count("@font-face") == 3
    assert page.font_faces("Georgia", (tmp_path,)) == ""


def test_no_browser_says_what_to_install(held, tmp_path, monkeypatch):
    monkeypatch.setattr(resume, "find_browser", lambda: None)
    with pytest.raises(page.PdfError, match="Chrome"):
        page.to_pdf(compose(held, tmp_path))


# --- Names and settings ---


@pytest.mark.parametrize(("company", "role", "name"), [
    ("Globex", "Director CS", "Avery_Quinn_Globex_Director_CS"),
    ("Black & Co.", "VP, Ops/Support", "Avery_Quinn_Black_and_Co_VP_Ops_Support"),
    ("Société 8", "../x", "Avery_Quinn_Societe_8_x"),
])  # fmt: skip
def test_file_names(company, role, name):
    assert library.file_name(Resumes(file_prefix="Avery Quinn"), company, role) == name


def test_file_names_count_the_extension():
    settings = Resumes(file_prefix="A", name_max=20)
    assert library.file_name(settings, "B", "c" * 11) == "A_B_" + "c" * 11  # 15 + ".docx"
    with pytest.raises(library.LibraryError, match="21 characters"):
        library.file_name(settings, "B", "c" * 12)
    with pytest.raises(library.LibraryError, match="needs a company and a role"):
        library.file_name(settings, "B", "???")


@pytest.mark.parametrize("bad", ["", "..", "%m/%Y", "%"])
def test_the_month_format_has_to_name_one_folder(bad):
    with pytest.raises(prefs.PrefsError, match="month_format"):
        prefs.from_dict({"resumes": {"month_format": bad}})


# --- Building, filing and sending ---


@pytest.fixture
def app(workspace, tmp_path_factory, monkeypatch):
    """An approved application with a bank, a plan, and a resumes folder."""
    shelf = tmp_path_factory.mktemp("Resumes")
    for key, value in (("folder", str(shelf)), ("file_prefix", "Avery Quinn")):
        prefs_edit.update(workspace.prefs_path, f"resumes.{key}", value)
    shutil.copy(EXAMPLE, workspace.profile_dir / bank.BANK_FILE)
    (workspace.profile_dir / "facts.md").write_text(FACTS)
    assert main(["track", "--company", "Globex", "--title", "Director", "--status", "approved",
                 "--url", "https://x.example.com/1"]) == 0  # fmt: skip
    folder = workspace.applications_dir / "1-globex-director"
    folder.mkdir(parents=True)
    conn = db.open_workspace_db(workspace.db_path, workspace.backups_dir)
    conn.execute("UPDATE applications SET folder = 'applications/1-globex-director'")
    conn.commit()
    conn.close()
    (folder / bank.PLAN_FILE).write_text(PLAN)
    pages = {"count": 2}
    monkeypatch.setattr(
        page, "to_pdf", lambda made: b"/Type /Page\n" * pages["count"] + made.summary.encode()
    )
    return workspace, folder, shelf, pages


def built_on(folder, day):
    record = json.loads((folder / library.RECORD).read_text())
    (folder / library.RECORD).write_text(json.dumps({**record, "built_on": day}))


def status_of(capsys):
    capsys.readouterr()
    main(["list", "--json"])
    return json.loads(capsys.readouterr().out)[0]


NAME = "Avery_Quinn_Globex_Director_CS"


def test_build_then_file_then_send(app, capsys):
    _, folder, shelf, _ = app
    assert main(["build-resume", "1", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["pages"] == 2 and out["name"] == NAME
    assert not list(shelf.iterdir())  # a draft isn't filed
    built_on(folder, "2026-12-31")
    assert main(["file-resume", "1", "--traced"]) == 0
    assert sorted(p.name for p in (shelf / "12.2026").iterdir()) == [NAME + ".docx", NAME + ".pdf"]
    assert status_of(capsys)["fields"]["resume_file"] == NAME + ".pdf"
    assert main(["set-status", "1", "applied", "--on", "2027-01-04"]) == 0
    assert "01.2027" in capsys.readouterr().out
    assert (shelf / "01.2027" / (NAME + ".pdf")).read_bytes() == (
        folder / f"{NAME}.pdf"
    ).read_bytes()
    assert (shelf / "12.2026" / (NAME + ".pdf")).exists()


def test_sending_in_the_same_month_adds_nothing(app, capsys):
    _, folder, shelf, _ = app
    main(["build-resume", "1"])
    built_on(folder, "2026-12-02")
    main(["file-resume", "1", "--traced"])
    capsys.readouterr()
    assert main(["set-status", "1", "applied", "--on", "2026-12-20"]) == 0
    assert "Resume saved" not in capsys.readouterr().out
    assert [p.name for p in shelf.iterdir()] == ["12.2026"]


def test_filing_needs_the_wording_traced(app, capsys):
    main(["build-resume", "1"])
    assert main(["file-resume", "1"]) == 1
    assert "claim tracer" in capsys.readouterr().err
    assert not list(app[2].iterdir())


def test_a_file_already_there_is_never_replaced(app, capsys):
    _, folder, shelf, _ = app
    main(["build-resume", "1"])
    built_on(folder, "2026-12-02")
    month = shelf / "12.2026"
    month.mkdir()
    mine = month / (NAME + ".pdf")
    mine.write_text("the user's own")
    assert main(["file-resume", "1", "--traced"]) == 1
    assert "already exists" in capsys.readouterr().err
    assert mine.read_text() == "the user's own"
    assert [p.name for p in month.iterdir()] == [mine.name]  # and no half of the pair


def test_filing_twice_is_harmless(app, capsys):
    main(["build-resume", "1"])
    assert main(["file-resume", "1", "--traced"]) == 0
    capsys.readouterr()
    assert main(["file-resume", "1", "--traced"]) == 0
    assert "Already saved" in capsys.readouterr().out


def test_an_unfiled_resume_stops_the_send_from_being_recorded(app, capsys):
    main(["build-resume", "1"])
    assert main(["set-status", "1", "applied"]) == 1
    assert "file-resume" in capsys.readouterr().err
    assert status_of(capsys)["status"] == "approved"
    assert main(["set-status", "1", "applied", "--other-resume"]) == 0
    assert status_of(capsys)["status"] == "applied"


def test_a_taken_name_in_the_sent_month_undoes_the_status(app, capsys):
    _, folder, shelf, _ = app
    main(["build-resume", "1"])
    built_on(folder, "2026-12-31")
    main(["file-resume", "1", "--traced"])
    (shelf / "01.2027").mkdir()
    (shelf / "01.2027" / (NAME + ".docx")).write_text("another")
    assert main(["set-status", "1", "applied", "--on", "2027-01-04"]) == 1
    assert status_of(capsys)["status"] == "approved"


def test_a_draft_changed_by_hand_isnt_filed(app, capsys):
    main(["build-resume", "1"])
    (app[1] / f"{NAME}.docx").write_bytes(b"edited")
    assert main(["file-resume", "1", "--traced"]) == 1
    assert "changed after it was built" in capsys.readouterr().err


@pytest.mark.parametrize("pages", [1, 3])
def test_the_page_count_is_exact(app, capsys, pages):
    app[3]["count"] = pages
    assert main(["build-resume", "1"]) == 1
    assert "must be exactly 2" in capsys.readouterr().err
    assert not (app[1] / f"{NAME}.pdf").exists()


@pytest.mark.parametrize(("words", "found"), [
    ("Leader of 900 people in", "900"), ("Market leading in", "Market leading"),
])  # fmt: skip
def test_untraced_or_forbidden_wording_isnt_built(app, capsys, words, found):
    (app[1] / bank.PLAN_FILE).write_text(PLAN.replace("Leader in", words))
    assert main(["build-resume", "1"]) == 1
    assert found.lower() in capsys.readouterr().err.lower()
    assert not (app[1] / f"{NAME}.docx").exists()


def test_the_resumes_folder_is_never_guessed_or_created(app, capsys):
    ws, _, shelf, _ = app
    main(["build-resume", "1"])
    shelf.rmdir()
    assert main(["file-resume", "1", "--traced"]) == 1
    assert "doesn't exist" in capsys.readouterr().err
    assert not shelf.exists()
    prefs_edit.update(ws.prefs_path, "resumes.folder", "")
    assert main(["file-resume", "1", "--traced"]) == 1
    assert "no resumes folder is set" in capsys.readouterr().err


def test_doctor_checks_the_bank_and_the_folder(app, capsys, monkeypatch):
    ws, _, shelf, _ = app
    monkeypatch.setattr(resume, "find_browser", lambda: "/browser")
    from jobsearch import doctor

    assert [c.level for c in doctor.check_resumes(ws)] == ["ok"]
    shelf.rmdir()
    assert [c.level for c in doctor.check_resumes(ws)] == ["fail"]
    (ws.profile_dir / bank.BANK_FILE).unlink()
    assert doctor.check_resumes(ws) == []


def test_resume_bank_lists_bullets_by_key(app, capsys):
    capsys.readouterr()
    assert main(["resume-bank"]) == 0
    out = capsys.readouterr().out
    assert "! churn:" in out and "* team:" in out and "  dashboard:" in out


def test_the_documented_plan_works_with_the_example_bank(held, tmp_path):
    text = (EXAMPLE.parents[1] / "docs" / "resumes.md").read_text()
    sample = text.split("```toml\n")[1].split("```")[0]
    assert tomllib.loads(sample)
    assert compose(held, tmp_path, sample).jobs[0].bullets[-1] == "Rebuilt invoicing for utilities."
