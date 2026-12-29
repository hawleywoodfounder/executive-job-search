"""Keeping the live tracker and the database the same, against a small stand-in sheet."""

import json
import re
from datetime import UTC, date, datetime, timedelta

import pytest

from jobsearch import db, followups, live, people, prefs_edit, submit_lock, sync, tracker
from jobsearch.cli import main

NODE = "node-1"
HEAD = list(sync.HEADINGS.values())
RESPONSE = (
    '=IF(C{n}="Rejected","Rejected",IF(C{n}="Applied","Applied, waiting",'
    'IF(OR(C{n}="",C{n}="Not applying"),"","In process")))'
)
TOTAL = '=COUNTIF(C2:C{n},"Applied")'
TABS = ["Support", "Sales"]


def shift(text, sheet, own, at, count):
    """A formula after `count` rows go in at row `at` of `sheet` (negative: come out)."""

    def move(number, end=False):
        # A range that covered every row takes in one added right below its last.
        return number + count if number >= at - (1 if end and count > 0 else 0) else number

    def one(match):
        name, first, top, last, bottom = match.groups()
        if (name or own) != sheet:
            return match.group()
        lead = f"{name}!" if name else ""
        if not last:
            return f"{lead}{first}{move(int(top))}"
        same_row = top == bottom
        return f"{lead}{first}{move(int(top))}:{last}{move(int(bottom), not same_row)}"

    return re.sub(r"(?:(\w+)!)?\b([A-Z]+)(\d+)(?::([A-Z]+)(\d+))?", one, text)


class Book:
    """Enough of a spreadsheet to take the edits and answer reads."""

    def __init__(self):
        self.revision = 7
        self.sheets = {"Applications": [None, HEAD[:]], "Funnel": [None, ["Stage", "", "Actual"]]}
        for tab in TABS:
            self.sheets[tab] = [None, ["Company", "Role"]]
        self.sheets["Funnel"] += [["Applications", 500, "=SENT"], ["Outreaches", 60, 3],
                                  ["Calls", 25, None]]  # fmt: skip

    def add(self, company, role, status="Applied", tab="Support", **more):
        rows = self.sheets["Applications"]
        values = {"company": company, "role": role, "status": status, "fit": "B | Ran support",
                  "grade_points": 3.0, "next_step": "Wait for response; follow up Dec 16",
                  "pay": "Posted: $200-250K", "pay_low": 200.0, "pay_high": 250.0,
                  "notes": f"Notes on {company}", **more}  # fmt: skip
        if status in sync.SENT:
            values.setdefault("date_applied", {"date": "2026-12-01"})
        rows.append([values.get(key) for key in sync.HEADINGS])
        number = len(rows) - 1
        rows[number][HEAD.index("Response")] = RESPONSE.replace("{n}", str(number))
        if tab:
            self.sheets[tab].append([f"=ARRAYFORMULA(Applications!A{number}:N{number})"])
        return number

    def finish(self):
        for name in ("Applications", *TABS):
            rows = self.sheets[name]
            last = len(rows) - 1
            if last > 1:
                rows += [[], ["TOTALS", TOTAL.replace("{n}", str(last))]]
        return self

    def set(self, row, name, value):
        cells = self.sheets["Applications"][row]
        cells += [None] * (len(HEAD) - len(cells))
        cells[HEAD.index(sync.HEADINGS[name])] = value
        self.revision += 1

    def get(self, row, name):
        return live.plain(self.sheets["Applications"][row][HEAD.index(sync.HEADINGS[name])])

    def _shift(self, sheet, at, count):
        for name, rows in self.sheets.items():
            for cells in rows[1:]:
                cells[:] = [
                    shift(c, sheet, name, at, count)
                    if isinstance(c, str) and c.startswith("=") else c for c in cells
                ]  # fmt: skip

    def send(self, update):
        payload = update["payload"]
        assert payload["kind"] == "applyEdits"
        assert payload["base"] == self.revision
        for edit in payload["edits"]:
            rows = self.sheets[edit["sheet"]]
            if edit["kind"] == "insertRows":
                assert edit["side"] == "below"
                at = edit["besideRow"] + 1
                self._shift(edit["sheet"], at, edit["count"])
                rows[at:at] = [[] for _ in range(edit["count"])]
            elif edit["kind"] == "deleteRows":
                at = int(edit["rows"])
                del rows[at]
                self._shift(edit["sheet"], at + 1, -1)
            else:
                assert edit["kind"] == "writeCells"
                top, _, left, _ = live.parse_range(edit["topLeft"])
                for down, values in enumerate(edit["rows"]):
                    cells = rows[top + down]
                    cells += [None] * (left - 1 + len(values) - len(cells))
                    cells[left - 1 : left - 1 + len(values)] = values
        self.revision += 1

    def shown(self, name, cells, at):
        cell = cells[at] if at < len(cells) else None
        if cell == "=SENT":
            sent = sum(len(r) > 2 and r[2] in sync.SENT for r in self.sheets["Applications"][2:])
            return {"formula": "=SENT", "value": float(sent)}
        if isinstance(cell, str) and cell.startswith("=ARRAY"):
            row = int(re.search(r"!A(\d+)", cell).group(1))
            return {"formula": cell, "value": self.sheets["Applications"][row][0]}
        if isinstance(cell, str) and cell.startswith("="):
            return {"formula": cell, "value": "x"}
        return float(cell) if isinstance(cell, int) else cell

    def answer(self, payload):
        if payload["kind"] == "readSheets":
            sheets = [
                {"name": name, "filledRange": f"A1:{live.column_letters(max(map(len, rows[1:])))}"
                                              f"{len(rows) - 1}"}
                for name, rows in self.sheets.items()
            ]  # fmt: skip
            value = {"revision": self.revision, "sheets": sheets}
        else:
            top, bottom, left, right = live.parse_range(payload["range"])
            rows = self.sheets[payload["sheet"]]
            value = {
                "revision": self.revision, "sheet": payload["sheet"], "range": payload["range"],
                "rows": {str(n): [self.shown(payload["sheet"], rows[n], c)
                                  for c in range(left - 1, right)]
                         for n in range(top, bottom + 1)},
            }  # fmt: skip
        text = json.dumps({"verdict": "allow", "value": value})
        return [{"type": "text", "text": "a notice"}, {"type": "text", "text": text}]


@pytest.fixture
def book():
    return Book()


@pytest.fixture
def ws(workspace):
    path = workspace.root / "jobsearch.toml"
    for key, value in {
        "tracker.node": NODE, "tracker.document": "doc-1", "tracker.tabs": TABS,
        "tracker.applications_cell": "C2", "tracker.outreaches_cell": "C3",
        "tracker.recruiter_calls_cell": "C4", "goals.applications": 500,
        "goals.by": (date.today() + timedelta(days=50)).isoformat(),
    }.items():  # fmt: skip
        prefs_edit.update(path, key, value)
    return workspace


@pytest.fixture
def run(ws, book, capsys):
    """Run a command, doing any reads it asks for the way the hook would."""

    def _run(*args, code=0):
        live.expire(ws)
        for _ in range(4):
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
def seeded(run, book):
    """Three rows on both sides, compared and equal."""
    book.add("Globex", "Head of Support")
    book.add("Initech", "Support Director", "Rejected")
    book.add("Vandelay", "Sales Lead", "Not applying", tab=None)
    book.finish()
    run("sync")
    assert run("audit")["passed"]
    return book


def ids(ws):
    conn = db.open_workspace_db(ws.db_path, ws.backups_dir)
    try:
        return {a["company"]: a["id"] for a in tracker.applications(conn)}
    finally:
        conn.close()


def push(run, book):
    update = run("sync")["update"]
    book.send(update)
    return update


def test_the_first_sync_loads_every_row(run, book, ws):
    book.add("Globex", "Head of Support")
    book.finish()
    first = run("audit", code=1)
    assert [r["name"] for r in first["unknown"]] == ["Globex: Head of Support"]
    done = run("sync")
    assert (done["loaded"], done["update"]) == (1, None)
    assert run("audit")["passed"]


def test_a_status_goes_to_the_tracker(run, seeded, ws):
    app = ids(ws)["Globex"]
    moved = run("set-status", str(app), "rejected", "--on", "2026-12-18", "--note", "By email")
    assert moved["sync_needed"]
    found = run("audit", code=1)["mismatches"]
    assert {m["field"] for m in found} == {"status", "next_step", "notes"}
    assert {m["side"] for m in found} == {"database"}
    push(run, seeded)
    assert run("audit")["passed"]
    assert seeded.get(2, "status") == "Rejected"
    assert seeded.get(2, "next_step") == "Closed. Rejected Dec 18."
    assert seeded.get(2, "notes") == "Notes on Globex Rejected Dec 18: By email"


def track(run, company, title, status="approved", **more):
    """A graded role, tracked the way the skills do it."""
    url = f"https://jobs.example.com/{company.lower()}"
    made = run("track", "--company", company, "--title", title, "--url", url)
    app = str(made["application_id"])
    run("grade", app, "--grade", "B", "--reason", "Ran support", "--level", "right",
        "--pay", "200000-250000", *more.get("extra", ()))  # fmt: skip
    if status != "found":
        run("set-status", app, status, *more.get("note", ()))
    return app


def test_new_roles_go_on_both_sheets_and_totals_cover_them(run, seeded, ws):
    track(run, "Hooli", "VP Support")
    track(run, "Umbrella", "Support Lead", "skipped", note=("--note", "Too junior"))
    track(run, "Soylent", "Undecided Role", "found")
    for app, tab in ((ids(ws)["Hooli"], "Sales"),):
        conn = db.open_workspace_db(ws.db_path, ws.backups_dir)
        conn.execute("UPDATE applications SET category = ? WHERE id = ?", (tab, app))
        conn.close()
    before = run("audit", code=1)
    assert [a["status"] for a in before["to_add"]] == ["Applying", "Not applying"]
    assert before["undecided"] == 1
    # The other sheet starts empty, so the new row goes right under its heading.
    push(run, seeded)
    after = run("audit")
    assert after["passed"], after
    # Under the last role that wasn't passed on, and above the ones that were.
    assert [seeded.get(n, "company") for n in range(2, 7)] == [
        "Globex", "Initech", "Hooli", "Vandelay", "Umbrella"]  # fmt: skip
    assert seeded.sheets["Sales"][2] == ["=ARRAYFORMULA(Applications!A4:N4)"]
    assert seeded.get(4, "pay") == "Posted: $200-250K base."
    assert seeded.get(4, "grade_points") == 3.0
    assert 'C4="Applying"' in seeded.sheets["Applications"][4][HEAD.index("Response")]
    assert "Skipped" in seeded.get(6, "notes")
    assert "Too junior" in seeded.get(6, "notes")
    assert seeded.sheets["Applications"][8][1] == TOTAL.replace("{n}", "6")


def test_an_edit_on_the_tracker_wins(run, seeded, ws):
    seeded.set(2, "status", "Recruiter screen")
    seeded.set(2, "next_step", "Call Dana Tuesday")
    found = run("audit", code=1)["mismatches"]
    assert {m["side"] for m in found} == {"tracker"}
    done = run("sync")
    assert (done["loaded"], done["update"]) == (1, None)
    assert run("audit")["passed"]
    [app] = [a for a in run("list") if a["company"] == "Globex"]
    assert (app["status"], app["fields"]["next_step"]) == ("screen", "Call Dana Tuesday")


@pytest.mark.parametrize("winner", ["tracker", "database"])
def test_the_user_settles_what_changed_on_both_sides(run, seeded, ws, winner):
    app = str(ids(ws)["Globex"])
    run("set", app, "next_step=Ask Sam")
    seeded.set(2, "next_step", "Ask Dana")
    stuck = run("sync", code=1)
    assert stuck["update"] is None
    assert [m["field"] for m in stuck["unsettled"]] == ["next_step"]
    done = run("sync", f"--{winner}-wins", app)
    if winner == "database":
        seeded.send(done["update"])
    assert run("audit")["passed"]
    assert seeded.get(2, "next_step") == {"tracker": "Ask Dana", "database": "Ask Sam"}[winner]


def test_changing_category_moves_the_row_between_sheets(run, seeded, ws):
    conn = db.open_workspace_db(ws.db_path, ws.backups_dir)
    conn.execute("UPDATE applications SET category = 'Sales' WHERE id = ?", (ids(ws)["Globex"],))
    conn.close()
    push(run, seeded)
    assert run("audit")["passed"]
    assert seeded.sheets["Support"][2] == ["=ARRAYFORMULA(Applications!A3:N3)"]
    assert seeded.sheets["Sales"][2] == ["=ARRAYFORMULA(Applications!A2:N2)"]


def test_a_change_left_on_one_side_stops_the_next(run, seeded, ws, monkeypatch):
    apps = ids(ws)
    run("set-status", str(apps["Globex"]), "screen")
    # Changes made together can go to the tracker together.
    run("set", str(apps["Initech"]), "contact=Sam")
    monkeypatch.setattr(sync, "WAIT", timedelta(seconds=-1))
    error = run("set-status", str(apps["Globex"]), "interview", code=1)
    assert "nothing was recorded" in error
    assert "Globex" in error
    push(run, seeded)
    run("audit")
    run("set-status", str(apps["Globex"]), "interview")


def test_counts_the_user_typed_are_never_lowered(run, seeded, ws):
    conn = db.open_workspace_db(ws.db_path, ws.backups_dir)
    assert run("audit")["counts"] == []  # 3 typed there, nobody here
    person = people.add(conn, "Dana Lee", "outreach", tracker.Clock())
    people.log(conn, person, "sent", tracker.Clock())
    conn.close()
    assert run("audit", code=1)["counts"] == [{"count": "outreaches", "tracker": 3, "database": 4}]
    push(run, seeded)
    assert seeded.sheets["Funnel"][3][2] == 4
    assert run("audit")["passed"]


def test_the_audit_checks_the_sheet_itself(run, seeded):
    seeded.sheets["Applications"][-1][1] = TOTAL.replace("{n}", "3")
    seeded.sheets["Support"][3] = ["=ARRAYFORMULA(Applications!A2:N2)"]
    seeded.set(2, "grade_points", 2.0)
    problems = "\n".join(run("audit", code=1)["problems"])
    assert "totals rows 2-3, not 2-4" in problems
    assert "Globex: Head of Support is on Support and Support" in problems
    assert "B is 3.0 points, not 2.0" in problems


@pytest.fixture
def marked(run, seeded, ws):
    """A row the user marked as sent, with the lock on and nothing said in chat."""
    prefs_edit.update(ws.root / "jobsearch.toml", "apply.submit_lock", True)
    seeded.set(4, "date_applied", {"date": "2026-12-20"})
    seeded.set(4, "status", "Applied")
    return seeded


def status_of(run, company):
    return next(a["status"] for a in run("list") if a["company"] == company)


def test_a_role_the_user_never_named_waits_by_itself(run, marked, ws):
    run("set", str(ids(ws)["Globex"]), "contact=Sam")
    marked.set(3, "contact", "Dana")
    done = run("sync")
    # The rest goes both ways, and the row that waits isn't touched on either side.
    assert done["loaded"] == 1
    marked.send(done["update"])
    assert marked.get(2, "contact") == "Sam"
    assert marked.get(4, "status") == "Applied"
    assert status_of(run, "Vandelay") == "skipped"
    after = run("audit")
    assert after["passed"]
    assert [(w["company"], w["status"]) for w in after["unconfirmed"]] == [("Vandelay", "Applied")]


def test_naming_it_in_chat_settles_it(run, marked, ws):
    run("sync")
    submit_lock.remember("I applied to Vandelay.")
    assert run("sync")["loaded"] == 1
    assert status_of(run, "Vandelay") == "applied"
    after = run("audit")
    assert (after["passed"], after["unconfirmed"]) == (True, [])


def test_a_new_row_marked_as_sent_waits_too(run, seeded, ws):
    prefs_edit.update(ws.root / "jobsearch.toml", "apply.submit_lock", True)
    seeded.sheets["Applications"][5] = ["Hooli", "VP Support", "Applied", {"date": "2026-12-20"}]
    seeded.revision += 1
    after = run("sync")
    assert (after["loaded"], after["update"]) == (0, None)
    assert [w["application_id"] for w in after["audit"]["unconfirmed"]] == [None]
    assert "Hooli" not in ids(ws)


def test_a_row_that_waits_doesnt_stop_other_changes(run, marked, ws, monkeypatch):
    run("sync")
    run("set", str(ids(ws)["Vandelay"]), "contact=Lee")
    monkeypatch.setattr(sync, "WAIT", timedelta(seconds=-1))
    run("set-status", str(ids(ws)["Globex"]), "screen")


def test_taking_the_mark_off_settles_it(run, marked, ws):
    run("sync")
    marked.set(4, "status", "Not applying")
    after = run("sync")["audit"]
    assert (after["passed"], after["unconfirmed"]) == (True, [])
    conn = db.open_workspace_db(ws.db_path, ws.backups_dir)
    assert sync.unconfirmed(conn) == set()
    conn.close()


def test_a_correction_here_isnt_taken_for_the_users_mark(run, seeded, ws):
    prefs_edit.update(ws.root / "jobsearch.toml", "apply.submit_lock", True)
    app = track(run, "Hooli", "VP Support")
    push(run, seeded)
    assert run("audit")["passed"]
    submit_lock.remember("I applied to Hooli.")
    run("set-status", app, "applied")
    push(run, seeded)
    assert run("audit")["passed"]
    run("set-status", app, "approved", "--correct", "--note", "It never went out")
    conn = db.open_workspace_db(ws.db_path, ws.backups_dir)
    assert sync.unconfirmed(conn) == set()
    conn.close()
    # The tracker still says what this side said before, so this side's change goes there.
    found = run("audit", code=1)
    assert found["unconfirmed"] == []
    assert {m["side"] for m in found["mismatches"]} == {"database"}


def test_withdrawn_and_silent_applications_still_count(run, seeded, ws):
    app = str(ids(ws)["Globex"])
    run("set-status", app, "no_response")
    push(run, seeded)
    assert run("audit")["passed"]
    assert seeded.get(2, "status") == "Applied"
    seeded.set(2, "contact", "Dana")
    run("sync")
    [row] = [a for a in run("list") if a["company"] == "Globex"]
    assert (row["status"], row["fields"]["contact"]) == ("no_response", "Dana")


def test_old_reads_are_not_trusted(ws, book, run, seeded):
    cells = live.load(ws, NODE)
    assert cells.fresh()
    assert not cells.fresh(datetime.now(UTC) + timedelta(minutes=6))
    # An edit moves the sheet on, so everything read before it is dropped.
    live.note_answer({"ref": {"id": NODE}}, {"verdict": "allow", "data": {"revision": 99}})
    assert live.load(ws, NODE).sizes == {}
    # A read of an older revision that arrives late changes nothing.
    live.note_answer({"ref": {"id": NODE}}, book.answer({"kind": "readSheets"}))
    assert live.load(ws, NODE).revision == 99


def test_only_the_users_own_tracker_is_kept(ws, book, run, seeded):
    live.note_answer({"ref": {"id": "someone-else"}}, {"value": {"revision": 500}})
    live.note_answer({"ref": "odd"}, "not json")
    assert live.load(ws, NODE).revision == seeded.revision


def test_a_long_answer_is_read_from_the_file_it_was_saved_to(ws, book, run, seeded, tmp_path):
    folder = tmp_path / "tool-results"
    folder.mkdir()
    seeded.revision += 1
    (folder / "read-1.txt").write_text(json.dumps(seeded.answer({"kind": "readSheets"})))
    text = f"Error: too long. Output has been saved to {folder}/read-1.txt.\nFormat: JSON"
    live.note_answer({"ref": {"id": NODE}}, [{"type": "text", "text": text}])
    assert live.load(ws, NODE).revision == seeded.revision
    assert run("tracker-load", str(folder / "read-1.txt")) == {"used": 1}
    (folder / "other.txt").write_text("hello")
    assert "no current read" in run("tracker-load", str(folder / "other.txt"), code=1)


def test_the_hook_command_keeps_an_answer(ws, book, run, seeded, monkeypatch):
    import io

    seeded.revision += 1
    event = {"tool_name": "mcp__docs__read", "tool_input": {"ref": {"id": NODE}},
             "tool_response": seeded.answer({"kind": "readSheets"})}  # fmt: skip
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(event)))
    assert main(["hook", "tracker"]) == 0
    assert live.load(ws, NODE).revision == seeded.revision


def test_the_scoreboard_counts_the_trackers_rows(run, seeded, capsys):
    board = run("scoreboard")
    goals = {g["goal"]: g for g in board["goals"]}
    assert goals["applications"]["done"] == 2
    assert goals["applications"]["per_day"] == 10.0
    assert goals["outreaches"]["done"] == 3
    assert (board["days_left"], board["waiting"], board["closed"]) == (50, 1, 1)
    assert board["audit"] == {"passed": True, "mismatches": 0}
    assert main(["scoreboard"]) == 0
    text = capsys.readouterr().out
    assert "Applications: 2 of 500, 10.0 a day needed" in text
    assert "Audit: passed" in text


def test_commands_need_a_tracker(workspace, capsys):
    assert main(["audit"]) == 1
    assert "no live tracker is set up" in capsys.readouterr().err


@pytest.mark.parametrize(("cell", "shown"), [
    (None, None), (3.0, 3.0), ("'02139", "02139"), ({"number": 0.5, "shown": "50%"}, 0.5),
    ({"formula": "=A1", "value": {"date": "2026-12-01"}}, "2026-12-01"),
    ({"spilledFrom": "A2", "value": "Globex"}, "Globex"), ({"error": "#REF!"}, "#REF!"),
    ({"markdown": r"**Ask** [Dana](https://x.example.com) \*now\*"}, "Ask Dana *now*"),
    ([{"user": "u", "name": "Dana"}, {"user": "v", "name": "Sam"}], "Dana, Sam"),
])  # fmt: skip
def test_cells_read_as_people_see_them(cell, shown):
    assert live.plain(cell) == shown


@pytest.mark.parametrize(("step", "due"), [
    ("Wait for response; follow up Dec 16", "2026-12-16"),
    ("Follow up with Sam Fri Dec 11 if no word", "2026-12-11"),
    ("Followed up Dec 14. Wait for response; follow up Jan 5.", "2027-01-05"),
    ("Submitted Dec 18 with one answer. Follow up Dec 29 if no reply.", "2026-12-29"),
    ("DO NOT follow up by email", None),
    # Seven business days after Tuesday, December 1.
    ("Wait for response", "2026-12-10"),
    (None, "2026-12-10"),
])  # fmt: skip
def test_follow_up_dates(step, due):
    found = followups.due_on(step, "2026-12-01", 7)
    assert (found.isoformat() if found else None) == due


def test_applying_sets_a_follow_up_and_doing_it_sets_the_next(run, seeded, ws):
    app = track(run, "Hooli", "VP Support")
    run("set-status", app, "applied", "--on", "2026-12-01")
    assert [r["due_on"] for r in run("follow-ups", "--ahead", "9999")
            if r["company"] == "Hooli"] == ["2026-12-10"]  # fmt: skip
    done = run("followed-up", app, "--on", "2026-12-10")
    assert done["next_step"] == "Followed up Dec 10. Wait for response; follow up Dec 21."
    assert "do not follow up again" in run("followed-up", app, "--last")["next_step"]
    assert "Hooli" not in {r["company"] for r in run("follow-ups", "--ahead", "9999")}
    assert "is rejected, not applied" in run("followed-up", str(ids(ws)["Initech"]), code=1)


def test_roles_a_search_ruled_out_stay_off_the_tracker(run, seeded):
    app = track(run, "Umbrella", "Support Lead", "found")
    run("set-status", app, "skipped", "--in-search", "--note", "Below the bar")
    after = run("audit")
    assert after["passed"], after
    assert after["to_add"] == []
    # Once the user wants it after all, it goes on like any other.
    run("set-status", app, "approved")
    assert [a["status"] for a in run("audit", code=1)["to_add"]] == ["Applying"]
