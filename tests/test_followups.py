"""Who gets a recruiter note each day."""

import json
from datetime import date, timedelta

import pytest

from jobsearch import prefs_edit
from jobsearch.cli import main


@pytest.fixture
def run(workspace, capsys):
    prefs_edit.update(workspace.prefs_path, "apply.submit_lock", False)
    prefs_edit.update(workspace.prefs_path, "daily.backlog_notes", 2)

    def call(*args):
        capsys.readouterr()
        assert main([*args, "--json"]) == 0
        return json.loads(capsys.readouterr().out)

    return call


def sent(run, company, grade=None, ago=30, **fields):
    on = (date.today() - timedelta(days=ago)).isoformat()
    url = f"https://x.example.com/{company.split()[0]}"
    app = run("track", "--company", company, "--title", "Head of Support", "--status", "applied",
              "--on", on, "--url", url)["application_id"]  # fmt: skip
    if grade:
        run("grade", str(app), "--grade", grade, "--reason", "Ran support", "--level", "right",
            "--pay", "200000-250000", "--category", "Support")  # fmt: skip
    if fields:
        run("set", str(app), *(f"{key}={value}" for key, value in fields.items()))
    return app


def due(run):
    return [row["company"] for row in run("recruiter-notes")]


def test_new_ones_first_then_the_best_of_the_rest(run):
    sent(run, "Initech", "C")
    sent(run, "Vandelay", "B", ago=40)
    sent(run, "Hooli", "B", ago=20)
    sent(run, "Umbrella", "A-", ago=50)
    sent(run, "Globex", "D", ago=1)
    assert due(run) == ["Globex", "Umbrella", "Hooli"]


def test_each_application_gets_one_and_the_day_has_a_limit(run):
    first = sent(run, "Initech", "A-")
    for company in ("Hooli", "Umbrella", "Vandelay"):
        sent(run, company, "B")
    assert len(due(run)) == 2 and due(run)[0] == "Initech"
    run("recruiter-notes", "--drafted", str(first))
    assert len(due(run)) == 1 and "Initech" not in due(run)


def test_none_for_closed_unnamed_or_unwanted_ones(run):
    closed = sent(run, "Initech")
    run("set-status", str(closed), "rejected")
    sent(run, "Unnamed company (via Hooli)")
    sent(run, "Umbrella", next_step="Do not follow up")
    assert due(run) == []


def test_an_application_that_isnt_there(run, capsys):
    assert main(["recruiter-notes", "--drafted", "99"]) != 0
    assert "no application 99" in capsys.readouterr().err
