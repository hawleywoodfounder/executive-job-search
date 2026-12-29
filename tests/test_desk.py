"""The tracker's review, question, report, fact and rule tabs."""

import json
from datetime import date, timedelta

import pytest

from jobsearch import db, desk, entries, live, prefs_edit, sync, tracker, watchlist
from jobsearch.cli import main
from tests.test_sync import NODE, TABS, Book, ids, push

FACTS = """# Facts

<!--
- An example that isn't a fact.
-->

## Globex

- Led 12 people.
- Cut churn 5%,
  in one year.

## General

- Speaks Dutch.
"""
RULES = "## Rules\n\n- [answers] No colons.\n- Plain words.\n"


class Desk(Book):
    """The stand-in sheet, with new sheets and dropdowns."""

    def __init__(self):
        super().__init__()
        self.looks = []

    def send(self, update):
        ours, base = update["payload"]["edits"], update["payload"]["base"]
        for edit in ours:
            if edit["kind"] == "addSheet":
                self.sheets[edit["name"]] = [None, [None]]
            elif edit["kind"] == "insertColumns":
                assert (edit["side"], edit["count"]) == ("right", 1)
                at = live.parse_range(f"{edit['besideColumn']}1")[2]
                for row in self.sheets[edit["sheet"]][1:]:
                    row.insert(at, None)
            elif edit["kind"] == "writeCells" and edit["sheet"] in desk.TABS:
                top = live.parse_range(edit["topLeft"])[0]
                rows = self.sheets[edit["sheet"]]
                rows += [[] for _ in range(top + len(edit["rows"]) - len(rows))]
        self.looks += [e for e in ours if e["kind"] not in ("addSheet", "writeCells")]
        cells = [e for e in ours if e["kind"] in ("writeCells", "insertRows", "deleteRows")]
        super().send({"payload": {"kind": "applyEdits", "base": base, "edits": cells}})
        for name in desk.TABS:
            rows = self.sheets.get(name, [])
            while len(rows) > 2 and not any(rows[-1]):
                rows.pop()

    def put(self, tab, row, heading, value):
        names = [name for name, _ in desk.TABS[tab].columns]
        rows = self.sheets[tab]
        rows += [[] for _ in range(row + 1 - len(rows))]
        rows[row] += [None] * (len(names) - len(rows[row]))
        rows[row][names.index(heading)] = value
        self.revision += 1

    def table(self, tab):
        names = [name for name, _ in desk.TABS[tab].columns]
        return [
            dict(zip(names, [live.plain(c) for c in row], strict=False))
            for row in self.sheets[tab][2:]
        ]


@pytest.fixture
def book():
    return Desk()


@pytest.fixture
def ws(workspace):
    path = workspace.root / "jobsearch.toml"
    for key, value in {
        "tracker.node": NODE, "tracker.document": "doc-1", "tracker.tabs": TABS,
        "tracker.applications_cell": "C2", "tracker.outreaches_cell": "C3",
        "tracker.recruiter_calls_cell": "C4", "tracker.desk": True, "goals.applications": 500,
        "goals.by": (date.today() + timedelta(days=50)).isoformat(),
    }.items():  # fmt: skip
        prefs_edit.update(path, key, value)
    (workspace.profile_dir / "facts.md").write_text(FACTS)
    (workspace.profile_dir / "rules.md").write_text(RULES)
    return workspace


@pytest.fixture
def run(ws, book, capsys):
    def _run(*args, code=0):
        live.expire(ws)
        for _ in range(5):
            got = main([*args, "--json"])
            out = capsys.readouterr()
            if got != 3:
                assert got == code, out.err or out.out
                return json.loads(out.out) if out.out else out.err
            for payload in json.loads(out.out)["reads"]:
                asked = {"ref": {"object": "node", "id": NODE}, "payload": payload}
                live.note_answer(asked, book.answer(payload))
        raise AssertionError("it never stopped asking for reads")

    return _run


@pytest.fixture
def roles(run, book, ws):
    """Two roles to decide on, on both sides, with the tabs in place."""
    book.add("Vandelay", "Sales Lead")
    book.add("Umbrella", "Support Lead")
    book.finish()
    run("sync")
    for company, grade in (("Globex", "B"), ("Initech", "B+")):
        url = f"https://x.example.com/{company}"
        app = run("track", "--company", company, "--title", "Head of Support", "--status",
                  "approved", "--url", url)["application_id"]  # fmt: skip
        run("grade", str(app), "--grade", grade, "--reason", "Ran support", "--level", "right",
            "--pay", "200000-250000", "--category", "Support")  # fmt: skip
    push(run, book)
    turn(run, book)
    return ids(ws)


def turn(run, book, *flags):
    """One run of the desk, with its update sent."""
    got = run("desk", *flags)
    if got["update"]:
        book.send(got["update"])
    return got


def test_the_tabs_are_made_once_and_then_left_alone(run, book, roles):
    assert set(desk.TABS) - set(book.sheets) == {*desk.PRIVATE, desk.WATCH, desk.START}
    assert list(book.sheets)[-3:] == [desk.REVIEW, desk.QUESTIONS, desk.REPORT]
    rows = book.table(desk.REVIEW)
    assert [r["Company"] for r in rows] == ["Initech", "Globex"]
    assert rows[0]["Grade"] == "B+" and rows[0]["Pros"] == "Ran support"
    assert "$200-250K" in rows[0]["Pay"] and rows[0]["Progress"] == "Waiting for your pick"
    assert rows[0]["Category"] == "Support"
    link = book.sheets[desk.REVIEW][2][6]
    assert link == {"markdown": "[Open job](https://x.example.com/Initech)"}
    assert turn(run, book)["update"] is None
    assert run("audit")["passed"]


def test_a_dropdown_covers_every_row(run, book, roles):
    made = [e for e in book.looks if e["kind"] == "makeDropdown" and e["sheet"] == desk.REVIEW]
    assert [e["range"] for e in made] == ["D2:D3"]
    assert [o["label"] for o in made[0]["options"]] == [desk.APPLY, desk.SKIP, desk.LATER]


def test_a_tab_from_before_categories_gets_them_and_keeps_the_picks(run, book, roles, ws):
    for row in book.sheets[desk.REVIEW][1:]:
        del row[2]
    # The user's pick, where it was then.
    book.sheets[desk.REVIEW][3][2] = desk.APPLY
    book.revision += 1
    got = turn(run, book)
    assert [p["company"] for p in got["prepare"]] == ["Globex"]
    assert got["update"]["payload"]["edits"][0]["kind"] == "insertColumns"
    assert book.sheets[desk.REVIEW][1] == [name for name, _ in desk.TABS[desk.REVIEW].columns]
    rows = book.table(desk.REVIEW)
    assert [(r["Category"], r["Your pick"]) for r in rows] == [
        ("Support", None), ("Support", desk.APPLY)]  # fmt: skip
    assert turn(run, book)["update"] is None


def test_apply_asks_for_the_work_and_never_records_it_as_sent(run, book, roles, ws):
    book.put(desk.REVIEW, 3, "Your pick", desk.APPLY)
    got = turn(run, book)
    assert [p["company"] for p in got["prepare"]] == ["Globex"]
    assert book.table(desk.REVIEW)[1]["Progress"] == "Next: build the resume"
    assert statuses(ws)["Globex"] == "approved"
    # A second run says so again without a new event, until it's ready.
    assert turn(run, book)["events"] == []
    run("review", str(roles["Globex"]), "--progress", desk.READY, "--cons", "No agency work")
    got = turn(run, book)
    assert got["prepare"] == []
    row = book.table(desk.REVIEW)[1]
    assert (row["Progress"], row["Cons"], row["Your pick"]) == (
        desk.READY, "No agency work", desk.APPLY)  # fmt: skip
    assert "Ready to submit, by name in chat: Globex" in [r["What"] for r in report(book)]


def test_a_role_marked_as_sent_isnt_prepared_again(run, book, roles, ws):
    prefs_edit.update(ws.root / "jobsearch.toml", "apply.submit_lock", True)
    for row in (2, 3):
        book.put(desk.REVIEW, row, "Your pick", desk.APPLY)
    turn(run, book)
    place = next(n for n in range(2, 7) if book.get(n, "company") == "Globex")
    book.set(place, "status", "Applied")
    run("sync")
    got = turn(run, book)
    assert [p["company"] for p in got["prepare"]] == ["Initech"]
    rows = {r["Company"]: r["Progress"] for r in book.table(desk.REVIEW)}
    assert rows["Globex"] == "Marked as sent. Name it in chat to confirm"
    said = "Marked as sent, to confirm by name in chat: Globex Head of Support"
    assert said in [r["What"] for r in report(book)]
    assert statuses(ws)["Globex"] == "approved"


def test_the_next_step_follows_the_progress(run, book, roles):
    app = str(roles["Globex"])
    place = next(n for n in range(2, 7) if book.get(n, "company") == "Globex")
    for line in ("Needs you: the site asks for an account.", "Ready to submit. Tick the box."):
        run("review", app, "--progress", line)
        turn(run, book)
        push(run, book)
        assert run("audit")["passed"]
        assert book.get(place, "next_step") == line
    # The user's own words stay.
    book.set(place, "next_step", "Ask Dana first")
    run("sync")
    run("review", app, "--progress", "Ready to submit")
    turn(run, book)
    assert run("sync")["update"] is None
    assert book.get(place, "next_step") == "Ask Dana first"


def test_skip_moves_it_to_not_applying(run, book, roles, ws):
    book.put(desk.REVIEW, 2, "Your pick", desk.SKIP)
    assert turn(run, book)["events"][0].startswith("Skipped")
    assert statuses(ws)["Initech"] == "skipped"
    assert [r["Company"] for r in book.table(desk.REVIEW)] == ["Globex"]
    push(run, book)
    assert run("audit")["passed"]


def test_a_found_role_is_approved_by_picking_apply(run, book, roles, ws):
    app = run("track", "--company", "Hooli", "--title", "VP Support", "--status", "found",
              "--url", "https://x.example.com/h")["application_id"]  # fmt: skip
    run("grade", str(app), "--grade", "A-", "--reason", "Fits", "--level", "right",
        "--pay", "250000-260000", "--category", "Support")  # fmt: skip
    turn(run, book)
    assert book.table(desk.REVIEW)[0]["Company"] == "Hooli"
    book.put(desk.REVIEW, 2, "Your pick", desk.APPLY)
    turn(run, book)
    assert statuses(ws)["Hooli"] == "approved"
    push(run, book)
    assert run("audit")["passed"]


def test_a_question_is_answered_once_submitted(run, book, roles):
    run("ask", "Why this company?", "--application", str(roles["Globex"]))
    assert (
        run("ask", "Why this company?", "--application", str(roles["Globex"]))["question_id"] == 1
    )
    turn(run, book)
    row = book.table(desk.QUESTIONS)[0]
    assert (row["Question"], row["About"]) == ("Why this company?", "Globex: Head of Support")
    book.put(desk.QUESTIONS, 2, "Your answer", "I like support")
    got = turn(run, book)
    assert got["answered"] == [] and book.table(desk.QUESTIONS)[0]["Result"] == desk.UNSAVED
    assert book.table(desk.QUESTIONS)[0]["Your answer"] == "I like support"
    book.put(desk.QUESTIONS, 2, "Submit", desk.SUBMIT)
    assert turn(run, book)["answered"][0]["answer"] == "I like support"
    row = book.table(desk.QUESTIONS)[0]
    assert row["Submit"] is None and row["Result"].startswith("Received")
    run("answered", "1", "--result", "In the Globex answers")
    assert turn(run, book)["answered"] == []
    assert book.table(desk.QUESTIONS)[0]["Result"] == "In the Globex answers"


def test_an_answer_that_isnt_there_cant_be_used(run, roles):
    run("ask", "Why?")
    assert "no answer yet" in run("answered", "1", "--result", "x", code=1)


def test_facts_stay_off_until_the_tracker_is_private(run, book, roles):
    assert turn(run, book)["update"] is None
    turn(run, book, "--private")
    facts = book.table(desk.FACTS)
    assert [r["Fact"] for r in facts] == ["Led 12 people.", "Cut churn 5%, in one year.",
                                          "Speaks Dutch."]  # fmt: skip
    assert [r["Applies to"] for r in book.table(desk.RULES)] == ["answers", "everywhere"]
    assert turn(run, book, "--private")["update"] is None


def test_an_edit_waits_for_submit_and_then_changes_the_file(run, book, roles, ws):
    turn(run, book, "--private")
    path = ws.profile_dir / "facts.md"
    book.put(desk.FACTS, 3, "Fact", "Cut churn 6%.")
    turn(run, book, "--private")
    assert path.read_text() == FACTS
    row = book.table(desk.FACTS)[1]
    assert (row["Fact"], row["Result"]) == ("Cut churn 6%.", desk.UNSAVED)
    book.put(desk.FACTS, 3, "Submit", desk.SUBMIT)
    turn(run, book, "--private")
    assert path.read_text() == FACTS.replace("Cut churn 5%,\n  in one year.", "Cut churn 6%.")
    row = book.table(desk.FACTS)[1]
    assert row["Submit"] is None and row["Result"].startswith("Saved")
    assert [p.read_text() for p in ws.backups_dir.glob("facts-*.md")] == [FACTS]
    assert turn(run, book, "--private")["update"] is None


def test_rows_can_be_added_and_removed(run, book, roles, ws):
    turn(run, book, "--private")
    book.put(desk.FACTS, 2, "Submit", desk.REMOVE)
    book.put(desk.FACTS, 5, "Section", "general")
    book.put(desk.FACTS, 5, "Fact", "Speaks French.")
    book.put(desk.FACTS, 5, "Submit", desk.SUBMIT)
    book.put(desk.RULES, 4, "Applies to", "resume")
    book.put(desk.RULES, 4, "Rule", "Two pages.")
    book.put(desk.RULES, 4, "Submit", desk.SUBMIT)
    turn(run, book, "--private")
    facts = (ws.profile_dir / "facts.md").read_text()
    assert "Led 12" not in facts and "- Speaks Dutch.\n- Speaks French.\n" in facts
    assert "An example that isn't a fact." in facts
    assert (ws.profile_dir / "rules.md").read_text() == RULES + "- [resume] Two pages.\n"


@pytest.mark.parametrize(("section", "text", "why"), [
    ("Nowhere", "Speaks French.", "section name"), ("General", "x --> y", "hide other lines"),
    ("General", "word " * 200, "under 600"),
])  # fmt: skip
def test_what_cant_be_saved_is_kept_and_explained(run, book, roles, ws, section, text, why):
    turn(run, book, "--private")
    for heading, value in (("Section", section), ("Fact", text), ("Submit", desk.SUBMIT)):
        book.put(desk.FACTS, 5, heading, value)
    turn(run, book, "--private")
    assert (ws.profile_dir / "facts.md").read_text() == FACTS
    row = book.table(desk.FACTS)[3]
    assert why in row["Result"] and row["Fact"] == entries.flat(text)


def test_a_rule_with_a_typo_in_its_place_isnt_saved(run, book, roles, ws):
    turn(run, book, "--private")
    book.put(desk.RULES, 2, "Applies to", "anwsers")
    book.put(desk.RULES, 2, "Submit", desk.SUBMIT)
    turn(run, book, "--private")
    assert (ws.profile_dir / "rules.md").read_text() == RULES
    assert "isn't a place" in book.table(desk.RULES)[0]["Result"]


def test_the_report_has_the_scoreboard_and_the_notes(run, book, roles, ws):
    folder = ws.root / ".cache"
    (folder / "daily-report.md").write_text("## News\n\n- Globex wrote back\n- Dec 23\n")
    turn(run, book)
    rows = report(book)
    assert rows[0]["Section"] == "Updated" and rows[1]["Section"] == "Needs you"
    assert any(r["What"].startswith("Applications: 2 of 500") for r in rows)
    assert [r["What"] for r in rows[-2:]] == ["Globex wrote back", "Dec 23"]
    (folder / "daily-report.md").write_text("")
    turn(run, book)
    assert "Dec 23" not in [r["What"] for r in report(book)]


def test_the_tracker_has_to_match_first(run, book, roles):
    book.set(2, "status", "Interviewing")
    assert "run `jobsearch sync` first" in run("desk", code=1)


def test_its_off_until_asked_for(run, ws, roles):
    prefs_edit.update(ws.prefs_path, "tracker.desk", False)
    assert "the review tabs are off" in run("desk", code=1)


def report(book):
    return book.table(desk.REPORT)


def statuses(ws):
    conn = db.open_workspace_db(ws.db_path, ws.backups_dir)
    try:
        return {a["company"]: a["status"] for a in tracker.applications(conn)}
    finally:
        conn.close()


def test_the_pick_isnt_the_users_word_for_a_submit():
    assert not set(sync.SENT) & {desk.APPLY, desk.SKIP, desk.LATER}


@pytest.fixture
def watching(run, book, roles, ws):
    run("watch", "Hooli", "--what", "Search", "--round", "Series C", "--careers",
        "https://hooli.example.com/jobs")  # fmt: skip
    run("watch", "Umbrella", "--round", "Series B")
    turn(run, book)
    return book


def test_the_companies_to_watch_have_a_tab(run, watching):
    rows = watching.table(desk.WATCH)
    assert [(r["Company"], r["Last checked"]) for r in rows] == [
        ("Hooli", "Not yet"), ("Umbrella", "Not yet")]  # fmt: skip
    link = watching.sheets[desk.WATCH][2][3]
    assert link == {"markdown": "[Open page](https://hooli.example.com/jobs)"}
    assert turn(run, watching)["update"] is None


def test_the_starter_list_adds_only_companies_not_there_yet(run, ws):
    starter = watchlist.starter()
    assert len(starter) == len({item.key for item in starter}) >= 90
    assert all(item.careers.startswith("https://") and not item.checked for item in starter)
    run("watch", starter[0].company, "--what", "My own note")
    assert run("watch", "--starter")["added"] == len(starter) - 1
    kept = watchlist.load(ws.root)
    assert len(kept) == len(starter)
    assert next(i for i in kept if i.key == starter[0].key).what == "My own note"
    assert run("watch", "--starter")["added"] == 0


def test_the_user_adds_and_removes_companies_there(run, watching, ws):
    watching.put(desk.WATCH, 2, "Submit", desk.REMOVE)
    watching.put(desk.WATCH, 4, "Company", "Vandelay")
    turn(run, watching)
    assert [i.company for i in watchlist.load(ws.root)] == ["Umbrella"]
    row = watching.table(desk.WATCH)[1]
    assert (row["Company"], row["Result"]) == ("Vandelay", desk.UNSAVED)
    watching.put(desk.WATCH, 3, "Submit", desk.SUBMIT)
    got = turn(run, watching)
    assert got["look_up"] == ["Vandelay"]
    run("watch", "Vandelay", "--round", "Series D")
    assert turn(run, watching)["look_up"] == []
    assert [(r["Company"], r["Result"]) for r in watching.table(desk.WATCH)] == [
        ("Umbrella", None), ("Vandelay", None)]  # fmt: skip
    assert len(list(ws.backups_dir.glob("watchlist-*.csv"))) >= 2


def test_a_company_already_watched_isnt_added_twice(run, watching, ws):
    watching.put(desk.WATCH, 4, "Company", "Hooli, Inc.")
    watching.put(desk.WATCH, 4, "Submit", desk.SUBMIT)
    turn(run, watching)
    assert len(watchlist.load(ws.root)) == 2
    assert "already" in watching.table(desk.WATCH)[2]["Result"]


def test_only_boards_that_were_read_count_as_checked(ws):
    watchlist.save(ws.root, [watchlist.Company("Hooli"), watchlist.Company("Umbrella")])
    watchlist.mark_checked(ws.root, ["Hooli Inc"], "2026-12-23")
    assert [i.checked for i in watchlist.load(ws.root)] == ["2026-12-23", ""]
