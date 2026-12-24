"""Setting up from nothing: the first session, the new tracker and the local page."""

import io
import json
from datetime import date

import pytest

from jobsearch import db, desk, live, new_tracker, prefs, prefs_edit, start, submit_lock, sync
from jobsearch import workspace as places
from jobsearch.cli import main
from jobsearch.commands.workspace import initialize
from tests.test_desk import Desk

RESUME = "# Morgan Vale\n\n## Experience\n\n### Chief Revenue Officer, Globex\n- Led 80 people\n"
IDS = ("--document", "doc-1", "--node", "node-1", "--link", "https://claude.ai/artifact/x")


class Blank(Desk):
    """A spreadsheet as the connector makes it: one empty sheet."""

    def __init__(self):
        super().__init__()
        self.revision = 1
        self.sheets = {"Sheet1": [None, []]}
        self.sent = []

    def send(self, update):
        self.sent.append(update)
        edits = []
        for edit in update["payload"]["edits"]:
            if edit["kind"] == "renameSheet":
                assert self.sheets.pop(edit["sheet"]) == [None, []]
                self.sheets = {edit["name"]: [None, [None]], **self.sheets}
            elif edit["kind"] == "addSheet":
                self.sheets[edit["name"]] = [None, [None]]
            elif edit["kind"] == "writeCells" and edit["sheet"] not in desk.TABS:
                rows = self.sheets[edit["sheet"]]
                top = live.parse_range(edit["topLeft"])[0]
                rows += [[] for _ in range(top + len(edit["rows"]) - len(rows))]
                edits.append(edit)
            else:
                edits.append(edit)
        super().send({"payload": {**update["payload"], "edits": edits}})

    def answer(self, payload):
        if payload["kind"] == "readSheets" and self.sheets.get("Sheet1") == [None, []]:
            value = {"revision": self.revision, "sheets": [{"name": "Sheet1", "rowCount": 1000}]}
            return [{"type": "text", "text": json.dumps({"value": value})}]
        return super().answer(payload)

    def shown(self, name, cells, at):
        cell = cells[at] if at < len(cells) else None
        if name == "Funnel" and isinstance(cell, str) and "COUNTIF" in cell:
            rows = self.sheets["Applications"][2:]
            return {"formula": cell, "value": float(sum(f'"{r[2]}"' in cell for r in rows if r))}
        return super().shown(name, cells, at)


@pytest.fixture
def book():
    return Blank()


@pytest.fixture
def run(workspace, book, capsys):
    def _run(*args, code=0):
        live.expire(workspace)
        for _ in range(5):
            got = main([*args, "--json"])
            out = capsys.readouterr()
            if got != 3:
                assert got == code, out.err or out.out
                return json.loads(out.out) if out.out else out.err
            for payload in json.loads(out.out)["reads"]:
                asked = {"ref": {"object": "node", "id": "node-1"}, "payload": payload}
                live.note_answer(asked, book.answer(payload))
        raise AssertionError("it never stopped asking for reads")

    return _run


@pytest.fixture
def made(run, book):
    """A new tracker, laid out."""
    for args in (IDS, ()):
        book.send(run("new-tracker", *args)["update"])
    assert run("new-tracker") == {"ready": True, "update": None, "link": IDS[-1]}
    return book


def stands(ws):
    conn = db.open_workspace_db(ws.db_path, ws.backups_dir)
    try:
        found = start.rows(ws, conn, prefs.load(ws.prefs_path))
        return [row[2] for row in found][:-1]
    finally:
        conn.close()


def greet(monkeypatch, capsys, folder):
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"cwd": str(folder)})))
    assert main(["hook", "start"]) == 0
    out = capsys.readouterr().out
    return json.loads(out) if out else None


# --- The first session ---


def test_a_new_user_is_set_up_from_their_first_message(tmp_path, monkeypatch, capsys):
    said = greet(monkeypatch, capsys, tmp_path)
    assert said["hookSpecificOutput"]["hookEventName"] == "SessionStart"
    assert "/jobsearch:setup" in said["hookSpecificOutput"]["additionalContext"]
    assert 'Say "start"' in said["systemMessage"]


def test_the_offer_stops_after_a_few_sessions(tmp_path, monkeypatch, capsys):
    said = [greet(monkeypatch, capsys, tmp_path) for _ in range(start.OFFERS + 1)]
    assert all(said[:-1]) and said[-1] is None


def test_a_half_finished_setup_is_picked_up_from_any_folder(
    workspace, tmp_path_factory, monkeypatch, capsys
):
    elsewhere = tmp_path_factory.mktemp("elsewhere")
    said = greet(monkeypatch, capsys, elsewhere)
    text = said["hookSpecificOutput"]["additionalContext"]
    assert str(workspace.root) in text and "their resume" in text
    assert "systemMessage" not in said
    (workspace.profile_dir / "resume.md").write_text(RESUME)
    assert "titles" in greet(monkeypatch, capsys, elsewhere)["hookSpecificOutput"][
        "additionalContext"]  # fmt: skip
    prefs_edit.update(workspace.prefs_path, "search.titles", ["Chief Revenue Officer"])
    assert greet(monkeypatch, capsys, elsewhere) is None
    assert greet(monkeypatch, capsys, workspace.root) is None


def test_a_search_from_before_the_list_counts_as_one(tmp_path, monkeypatch, capsys):
    home = places.Path.home()
    (home / "jobsearch").mkdir()
    (home / "jobsearch" / "jobsearch.toml").write_text("")
    # With a second one, no search is "the" search, and nothing is said.
    initialize(tmp_path)
    away = home / "away"
    away.mkdir()
    assert len(places.known()) == 2
    assert greet(monkeypatch, capsys, away) is None


def test_the_untouched_template_isnt_a_resume(workspace):
    assert not start.has_resume(workspace)
    (workspace.profile_dir / "resume.md").write_text(RESUME)
    assert start.has_resume(workspace)


# --- Finding the workspace ---


def test_the_only_workspace_is_found_from_anywhere(workspace, tmp_path_factory):
    away = tmp_path_factory.mktemp("away")
    assert places.find(away, environ={}).root == workspace.root
    other = tmp_path_factory.mktemp("other")
    initialize(other)
    with pytest.raises(places.WorkspaceError):
        places.find(away, environ={})
    # One that's gone doesn't count.
    (other / "jobsearch.toml").unlink()
    assert places.find(away, environ={}).root == workspace.root


def test_init_makes_the_folder_when_asked(tmp_path, capsys):
    folder = tmp_path / "a" / "search"
    assert main(["init", str(folder)]) == 1
    assert main(["init", str(folder), "--create"]) == 0
    assert (folder / "jobsearch.toml").is_file()


# --- The new tracker ---


def test_a_blank_spreadsheet_becomes_a_tracker_the_audit_passes(made, run, workspace):
    assert list(made.sheets) == [*new_tracker.FIRST, "Applications", "Funnel"]
    assert made.sheets["Applications"][1] == list(sync.HEADINGS.values())
    assert run("audit")["passed"]
    # Nothing to add the first time the tabs are read, but the report.
    update = run("desk")["update"]
    assert {e["sheet"] for e in update["payload"]["edits"]} <= {desk.REPORT, desk.START}
    made.send(update)
    assert run("desk")["update"] is None
    settings = prefs.load(workspace.prefs_path).tracker
    assert settings.desk and settings.link == IDS[-1] and settings.tabs == []


def test_each_update_is_small_enough_to_send(made):
    # The connector takes at most 64 edits at a time.
    assert [len(u["payload"]["edits"]) <= 64 for u in made.sent] == [True, True]


def test_a_spreadsheet_with_something_in_it_is_refused(run, book):
    book.sheets = {"Budget": [None, ["Rent", 1200]]}
    assert "already has something" in run("new-tracker", *IDS, code=1)


def test_a_workspace_keeps_the_tracker_it_has(made, run, workspace):
    before = workspace.prefs_path.read_text()
    other = ("--document", "doc-2", "--node", "node-2", "--link", "https://claude.ai/artifact/y")
    assert "already has a live tracker" in run("new-tracker", *other, code=1)
    assert workspace.prefs_path.read_text() == before


def add(run, company, status, grade="B+", category=None):
    app = run("track", "--company", company, "--title", "VP Sales", "--status", status,
              "--url", f"https://x.example.com/{company}")["application_id"]  # fmt: skip
    more = ("--category", category) if category else ()
    run("grade", str(app), "--grade", grade, "--reason", "Fits", "--level", "right",
        "--pay", "250000-300000", *more)  # fmt: skip
    return app


def test_the_first_applications_go_right_below_the_headings(made, run):
    add(run, "Globex", "approved", category="Sales")
    passed = add(run, "Initech", "found")
    run("set-status", str(passed), "skipped", "--note", "Too small")
    update = run("sync")["update"]
    assert all(e["kind"] == "writeCells" for e in update["payload"]["edits"])
    made.send(update)
    rows = made.sheets["Applications"]
    assert [r[0] for r in rows[2:]] == ["Globex", "Initech"]
    assert 'C2="Rejected"' in rows[2][10] and "TODAY()-D2>7" in rows[2][10]
    # A category with no sheet of its own to go on isn't a mismatch.
    assert run("audit")["passed"]
    # Later ones go in below, and get the same formula.
    add(run, "Hooli", "approved")
    update = run("sync")["update"]
    assert update["payload"]["edits"][0]["kind"] == "insertRows"
    made.send(update)
    assert [r[0] for r in rows[2:]] == ["Globex", "Hooli", "Initech"]
    assert "TODAY()-D3>7" in rows[3][10]
    assert run("audit")["passed"]


def test_a_pick_on_a_new_tracker_starts_the_work(made, run, workspace):
    app = add(run, "Globex", "found")
    made.send(run("desk")["update"])
    assert [e["range"] for e in made.looks if e["kind"] == "makeDropdown"] == ["D2:D2"]
    assert made.table(desk.START)[4]["Where it stands"] == start.LATER
    made.put(desk.REVIEW, 2, "Your pick", desk.APPLY)
    got = run("desk")
    assert [p["application_id"] for p in got["prepare"]] == [app]
    made.send(got["update"])
    made.send(run("sync")["update"])
    assert run("audit")["passed"]


# --- Where it stands ---


def test_skipping_on_the_tracker_is_a_pick(made, run, workspace):
    add(run, "Globex", "found")
    made.send(run("desk")["update"])
    made.put(desk.REVIEW, 2, "Your pick", desk.SKIP)
    made.send(run("desk")["update"])
    (workspace.profile_dir / "resume.md").write_text(RESUME)
    prefs_edit.update(workspace.prefs_path, "search.titles", ["VP Sales"])
    assert stands(workspace)[4] == start.DONE


def test_the_steps_follow_what_is_there(made, run, workspace):
    assert stands(workspace) == [start.DONE, start.YOURS, *[start.LATER] * 4]
    (workspace.profile_dir / "resume.md").write_text(RESUME)
    assert stands(workspace)[1:3] == [start.DONE, start.YOURS]
    prefs_edit.update(workspace.prefs_path, "search.titles", ["VP Sales"])
    assert stands(workspace)[2:4] == [start.DONE, start.CLAUDES]
    app = add(run, "Globex", "found")
    assert stands(workspace)[3:5] == [start.DONE, start.YOURS]
    run("set-status", str(app), "approved")
    assert stands(workspace)[4:] == [start.DONE, start.CLAUDES]
    run("review", str(app), "--progress", desk.READY)
    assert stands(workspace)[4:] == [start.DONE, start.YOURS]
    made.send(run("sync")["update"])
    assert run("audit")["passed"]
    run("set-status", str(app), "applied", "--on", date.today().isoformat())
    assert stands(workspace) == [start.DONE] * 6
    assert run("start")["steps"][5] == {"step": "6. Your applications", "stands": start.DONE}


def test_a_role_ruled_out_in_the_search_isnt_the_users_pick(workspace, run):
    app = add(run, "Globex", "found")
    run("set-status", str(app), "skipped", "--in-search", "--note", "Too junior")
    assert stands(workspace)[4] != start.DONE


def test_a_title_passed_over_isnt_the_users_pick(workspace, run):
    app = add(run, "Globex", "found")
    # How `learn titles --skip` leaves one.
    run("set-status", str(app), "skipped", "--note", "Title doesn't match")
    assert stands(workspace)[4] != start.DONE


# --- With no connector ---


def test_the_page_shows_the_same_without_a_connector(workspace, run):
    add(run, "Globex <b>", "found")
    run("ask", "Why this & that?")
    page = start.Path(run("page")["page"])
    text = page.read_text()
    assert page.parent == workspace.root
    assert "Globex &lt;b&gt;" in text and "Why this &amp; that?" in text
    assert "<script" not in text and "tell Claude which to Apply or Skip" in text
    assert stands(workspace)[0] == start.DONE


@pytest.mark.parametrize("works", [True, False])
def test_the_page_opens_only_when_asked(workspace, run, monkeypatch, works):
    opened = []
    monkeypatch.setattr("webbrowser.open", lambda url: opened.append(url) or works)
    assert run("page")["opened"] is False and opened == []
    made = run("page", "--open")
    assert made["opened"] is works
    assert opened == [start.Path(made["page"]).as_uri()]


def test_the_page_isnt_a_second_tracker(made, run):
    assert "there's a live tracker" in run("page", code=1)


def test_the_page_only_links_to_web_addresses():
    assert "<a" not in start._html_cell({"markdown": "[x](javascript:alert(1))"})
    assert 'href="https://a.example.com"' in start._html_cell(
        {"markdown": "[x](https://a.example.com)"}
    )


def test_setting_up_never_opens_the_submit_lock(tmp_path, monkeypatch, capsys):
    greet(monkeypatch, capsys, tmp_path)
    app = submit_lock.App(1, "Globex", "VP Sales")
    with pytest.raises(submit_lock.SubmitLocked):
        submit_lock.require(app, [])
