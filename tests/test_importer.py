import json

import pytest

from jobsearch import importer, prefs_edit, submit_lock, tracker
from jobsearch.cli import main


def item(row, company="Globex", role="Director of Renewals", status="Applied", **more):
    base = {"row": row, "company": company, "role": role, "status": status,
            "date_applied": "2026-11-20"}  # fmt: skip
    return {**base, **more}


def load(tmp_path, *items):
    path = tmp_path / "snap.json"
    path.write_text(json.dumps({"source": "sheet", "rows": list(items)}))
    return importer.load(path)


def one(conn):
    [row] = tracker.applications(conn)
    return row


def test_a_new_row_brings_its_date_grade_and_pay(conn, tmp_path, clock):
    source, rows = load(tmp_path, item(
        2, fit="B+ | Ran renewals", pay="Est. $300-340K on-target earnings", pay_low=300.0,
        pay_high=340.0, category="Sales", contact="Dana", notes="Remote",
    ))  # fmt: skip
    assert importer.first_import(conn)
    importer.apply(conn, source, rows, clock)
    assert not importer.first_import(conn)
    row = one(conn)
    assert (row["status"], row["applied_on"]) == ("applied", "2026-11-20")
    assert (row["grade"], row["grade_reason"], row["category"]) == ("B+", "Ran renewals", "Sales")
    assert (row["pay_min"], row["pay_basis"], row["pay_estimated"]) == (300000, "ote", 1)
    assert tracker.custom_fields(conn)[row["id"]]["contact"] == "Dana"
    assert tracker.status_drift(conn) == []


@pytest.mark.parametrize(("status", "expected"), [
    ("Resume ready", "approved"), ("Recruiter screen", "screen"), ("Interviewing", "interview"),
    ("Rejected", "rejected"), ("Not applying", "skipped"),
])  # fmt: skip
def test_statuses_map_and_the_sent_date_survives(conn, tmp_path, clock, status, expected):
    importer.apply(conn, *load(tmp_path, item(2, status=status)), clock)
    row = one(conn)
    assert row["status"] == expected
    sent = expected not in ("approved", "skipped")
    assert row["applied_on"] == ("2026-11-20" if sent else None)


def test_the_tracker_wins_even_backward(conn, tmp_path, clock):
    posting = tracker.Posting("Globex", "Director of Renewals", "https://x.example.com/1", "manual")
    role = tracker.record_posting(conn, posting, clock).role_id
    app = tracker.track(conn, role, clock, status="applied", occurred_on="2026-10-01")
    tracker.set_status(conn, app, "rejected", clock)
    source, rows = load(tmp_path, item(2))
    plan = importer.plan(conn, source, rows)
    assert [(c["from"], c["to"]) for c in plan.changed] == [("rejected", "applied")]
    assert one(conn)["status"] == "rejected"  # planning changed nothing
    importer.apply(conn, source, rows, clock)
    assert (one(conn)["status"], one(conn)["applied_on"]) == ("applied", "2026-11-20")


def test_loading_twice_changes_nothing(conn, tmp_path, clock):
    source, rows = load(tmp_path, item(2, notes="n", next_step="x" * 600, status="Rejected"))
    importer.apply(conn, source, rows, clock)
    events = conn.execute("SELECT count(*) FROM events").fetchone()[0]
    plan = importer.apply(conn, source, rows, clock)
    assert (plan.same, plan.new, plan.changed) == (1, [], [])
    assert conn.execute("SELECT count(*) FROM events").fetchone()[0] == events


def test_another_title_at_the_company_is_asked_about_and_remembered(conn, tmp_path, clock):
    posting = tracker.Posting("Globex", "Head of Renewals", "https://x.example.com/1", "manual")
    app = tracker.track(conn, tracker.record_posting(conn, posting, clock).role_id, clock)
    source, rows = load(tmp_path, item(2))
    with pytest.raises(importer.ImportProblem, match="ROW=ID"):
        importer.apply(conn, source, rows, clock)
    importer.apply(conn, source, rows, clock, same={2: app})
    assert one(conn)["status"] == "applied"
    assert importer.plan(conn, source, rows).same == 1
    # The real posting's link still shows.
    assert one(conn)["url"] == "https://x.example.com/1"


def test_a_separate_row_is_a_role_of_its_own(conn, tmp_path, clock):
    posting = tracker.Posting("Globex", "Head of Renewals", "https://x.example.com/1", "manual")
    tracker.track(conn, tracker.record_posting(conn, posting, clock).role_id, clock)
    importer.apply(conn, *load(tmp_path, item(2)), clock, separate={2})
    assert len(tracker.applications(conn)) == 2


@pytest.mark.parametrize("bad", [
    [item(2, status="Maybe")], [item(2, company="")], [item(2, date_applied="Nov 20")],
    [item(2), item(3)], [item(2, colour="red")],
])  # fmt: skip
def test_a_bad_snapshot_is_refused_whole(tmp_path, bad):
    with pytest.raises(importer.ImportProblem):
        load(tmp_path, *bad)


def test_the_command_shows_first_and_later_loads_meet_the_lock(workspace, capsys):
    prefs_edit.update(workspace.prefs_path, "apply.submit_lock", True)
    load(workspace.root, item(2))
    assert main(["import-tracker", "snap.json"]) == 0
    assert "Would load 1 rows" in capsys.readouterr().out
    assert main(["import-tracker", "snap.json", "--apply"]) == 0
    load(workspace.root, item(2), item(3, company="Initech"))
    assert main(["import-tracker", "snap.json", "--apply"]) == 1
    assert "Initech" in capsys.readouterr().err
    submit_lock.remember("I applied to Initech today")
    assert main(["import-tracker", "snap.json", "--apply"]) == 0
