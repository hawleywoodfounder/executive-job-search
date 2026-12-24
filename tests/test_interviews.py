import json
import sqlite3

import pytest

from jobsearch import interviews, people, tracker
from jobsearch.cli import main


@pytest.fixture
def app(conn, clock):
    posting = tracker.Posting("Globex", "Director", "https://x.example.com/1", "manual")
    role = tracker.record_posting(conn, posting, clock).role_id
    return tracker.track(conn, role, clock, status="interview")


@pytest.fixture
def profile(tmp_path):
    folder = tmp_path / "profile"
    folder.mkdir()
    (folder / "resume.md").write_text("# Avery\n- Led 40 people\n")
    (folder / "facts.md").write_text(
        '# Facts\n\n- Net retention was 112%\n\n## Not to claim\n\n- Never say "zero churn"\n'
    )
    return folder


def said(claim, verdict="match", **more):
    return {"claim": claim, "verdict": verdict, **more}


def log(conn, tmp_path, profile, app, clock, *items):
    held = interviews.add(conn, tmp_path, app, clock, interviewers="Dana, VP")
    return interviews.log_claims(conn, profile, held, list(items), clock)


def test_a_matching_claim_keeps_its_verdict_and_who_heard_it(conn, tmp_path, profile, app, clock):
    [row] = log(conn, tmp_path, profile, app, clock, said("Led 40 people"))
    assert (row["verdict"], row["heard_by"]) == ("match", "Dana, VP")


def test_a_number_the_profile_lacks_cant_match(conn, tmp_path, profile, app, clock):
    [row] = log(conn, tmp_path, profile, app, clock, said("Led 60 people"))
    assert row["verdict"] == "unsupported" and "60" in row["note"]


def test_the_quote_is_checked_too(conn, tmp_path, profile, app, clock):
    [row] = log(conn, tmp_path, profile, app, clock,
                said("Led the team", quote="I led 75 people"))  # fmt: skip
    assert row["verdict"] == "unsupported"


def test_forbidden_wording_is_always_a_mismatch(conn, tmp_path, profile, app, clock):
    [row] = log(conn, tmp_path, profile, app, clock, said("We had zero churn"))
    assert row["verdict"] == "mismatch" and "Not to claim" in row["note"]


def test_the_check_never_improves_a_verdict(conn, tmp_path, profile, app, clock):
    [row] = log(conn, tmp_path, profile, app, clock, said("Led 40 people", "mismatch"))
    assert row["verdict"] == "mismatch"


def test_mismatches_come_first_and_the_ledger_cant_be_edited(conn, tmp_path, profile, app, clock):
    log(conn, tmp_path, profile, app, clock, said("Led 40 people"),
        said("Used Excel", "unsupported"), said("Was CEO", "mismatch"))  # fmt: skip
    assert [r["verdict"] for r in interviews.spoken(conn)] == ["mismatch", "unsupported", "match"]
    assert len(interviews.spoken(conn, problems=True)) == 2
    for sql in ("DELETE FROM spoken_claims", "UPDATE spoken_claims SET verdict = 'match'"):
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            conn.execute(sql)


def test_an_interview_is_logged_once(conn, tmp_path, profile, app, clock):
    held = interviews.add(conn, tmp_path, app, clock)
    interviews.log_claims(conn, profile, held, [said("Led 40 people")], clock)
    with pytest.raises(interviews.InterviewError, match="already"):
        interviews.log_claims(conn, profile, held, [said("Led 40 people")], clock)


@pytest.mark.parametrize(
    "text", ["", "not json", '{"claim": "x"}', '{"claim": "", "verdict": "match"}']
)
def test_a_bad_claims_file_is_refused(tmp_path, text):
    path = tmp_path / "c.jsonl"
    path.write_text(text)
    with pytest.raises(interviews.InterviewError):
        interviews.read_claims(path)


def test_files_must_be_in_the_workspace(conn, tmp_path, app, clock):
    root = tmp_path / "ws"
    root.mkdir()
    (tmp_path / "outside.txt").write_text("x")
    with pytest.raises(interviews.InterviewError, match="outside"):
        interviews.add(conn, root, app, clock, transcript="../outside.txt")
    with pytest.raises(interviews.InterviewError, match="exist"):
        interviews.add(conn, root, app, clock, transcript="gone.txt")


def test_objections_keep_their_answers(conn, clock, app):
    number = interviews.add_objection(conn, app, "No retail background", clock, raised_by="Dana")
    interviews.answer_objection(conn, number, "Point at the grocery accounts")
    [row] = interviews.objections(conn)
    assert (row["company"], row["raised_by"]) == ("Globex", "Dana")
    assert row["answer"] == "Point at the grocery accounts"
    with pytest.raises(interviews.InterviewError):
        interviews.answer_objection(conn, 99, "x")


def test_the_commands_together(workspace, capsys):
    (workspace.root / "t.md").write_text("Dana: hello")
    (workspace.root / "c.jsonl").write_text(json.dumps(said("Led 987 people")) + "\n")
    main(["track", "--company", "Globex", "--title", "Director",
          "--url", "https://x.example.com/1", "--status", "interview"])  # fmt: skip
    assert main(["interview", "add", "1", "--with", "Dana", "--transcript", "t.md"]) == 0
    assert main(["interview", "claims", "1", "c.jsonl"]) == 0
    assert "UNSUPPORTED" in capsys.readouterr().out
    assert main(["interview", "update", "1", "--grade", "B+"]) == 0
    assert main(["interview", "update", "1"]) == 1
    assert main(["interview", "objection", "1", "Too senior", "--interview", "1"]) == 0
    capsys.readouterr()
    for command in (["interview", "list"], ["interview", "objections"], ["spoken"]):
        assert main(command) == 0
        assert "Globex" in capsys.readouterr().out


# --- People ---


def test_targets_count_people_reached_and_calls_held(conn, clock):
    recruiter = people.add(conn, "Dana Lee", "recruiter", clock, company="Initech")
    friend = people.add(conn, "Sam Roe", "outreach", clock)
    for _ in range(2):
        people.log(conn, friend, "sent", clock)
        people.log(conn, recruiter, "call", clock)
    people.log(conn, recruiter, "sent", clock)
    people.log(conn, friend, "call", clock)
    assert people.counts(conn) == {"outreaches": 1, "recruiter_calls": 2}


def test_the_same_person_isnt_added_twice(conn, clock):
    people.add(conn, "Dana Lee", "recruiter", clock, company="Initech")
    with pytest.raises(people.PeopleError, match="already person 1"):
        people.add(conn, "dana  lee", "outreach", clock, company="Initech, Inc.")
    assert people.add(conn, "Dana Lee", "recruiter", clock, company="Globex") == 2


def test_what_happens_next_settles_the_step_before(conn, clock):
    person = people.add(conn, "Sam Roe", "outreach", clock)
    people.log(conn, person, "sent", clock, next_step="nudge", next_on="2026-12-05")
    assert people.due(conn, "2026-12-04") == []
    assert len(people.due(conn, "2026-12-05")) == 1
    people.log(conn, person, "note", clock, note="on holiday")
    assert len(people.due(conn, "2026-12-05")) == 1
    people.log(conn, person, "reply", clock)
    assert people.due(conn, "2026-12-05") == []


def test_people_commands(workspace, capsys):
    assert main(["people", "add", "Sam Roe", "--kind", "outreach"]) == 0
    assert main(["people", "log", "1", "sent", "--next", "nudge", "--next-on", "2020-01-01"]) == 0
    capsys.readouterr()
    assert main(["people", "list"]) == 0
    out = capsys.readouterr().out
    assert "Warm outreaches: 1" in out and "DUE Sam Roe" in out
    assert main(["people", "log", "1", "note"]) == 1
