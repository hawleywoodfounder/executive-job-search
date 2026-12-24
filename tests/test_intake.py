import json

import pytest

from jobsearch import intake, tracker
from jobsearch.cli import main

TEXT = "Globex is hiring a Director of Renewals to lead a team of managers across the US."


def add(conn, tmp_path, clock, text=TEXT, **kwargs):
    given = {"company": "Globex", "title": "Director of Renewals", **kwargs}
    return intake.add(conn, tmp_path, text, clock, **given)


def test_text_without_a_link_becomes_a_role(conn, tmp_path, clock):
    result = add(conn, tmp_path, clock)
    [row] = tracker.applications(conn)
    assert (row["id"], row["status"], row["url"]) == (result.application_id, "found", None)
    saved = (tmp_path / result.posting).read_text()
    assert saved.startswith("# Director of Renewals") and TEXT in saved


def test_a_link_is_kept(conn, tmp_path, clock):
    add(conn, tmp_path, clock, url="https://x.example.com/1")
    assert tracker.applications(conn)[0]["url"] == "https://x.example.com/1"


@pytest.mark.parametrize("change", [
    {"text": "  " + TEXT.upper().replace(" ", "\n")},
    {"text": TEXT + " Now with more words.", "title": "Director Of Renewals"},
    {"text": "Another text entirely, long enough to pass.", "title": "VP, Growth",
     "company": "Initech", "url": "https://x.example.com/1?utm_source=a"},
])  # fmt: skip
def test_duplicates_are_never_added(conn, tmp_path, clock, change):
    first = add(conn, tmp_path, clock, url="https://x.example.com/1")
    again = add(conn, tmp_path, clock, **change, separate=True)
    assert again.application_id is None
    assert again.duplicate.application_id == first.application_id
    assert len(tracker.applications(conn)) == 1


def test_a_similar_title_waits_for_the_user(conn, tmp_path, clock):
    add(conn, tmp_path, clock)
    other = {"text": TEXT + " East.", "title": "Senior Director, Renewals East"}
    held = add(conn, tmp_path, clock, **other)
    assert held.application_id is None and len(held.similar) == 1
    assert add(conn, tmp_path, clock, **other, separate=True).application_id


def test_another_role_at_the_company_is_added_and_mentioned(conn, tmp_path, clock):
    add(conn, tmp_path, clock)
    result = add(conn, tmp_path, clock, text=TEXT + " Other.", title="Chief of Staff")
    assert result.application_id and len(result.same_company) == 1


def test_two_roles_without_links_stay_apart(conn, tmp_path, clock):
    """An empty link never matches another empty link."""
    add(conn, tmp_path, clock)
    result = add(conn, tmp_path, clock, text=TEXT + " Finance.", title="Controller")
    assert result.role_id not in (None, 1)
    assert "" not in tracker.seen_keys(conn)


def test_too_little_text_is_refused(conn, tmp_path, clock):
    with pytest.raises(intake.IntakeError):
        add(conn, tmp_path, clock, text="Director role")
    with pytest.raises(intake.IntakeError):
        add(conn, tmp_path, clock, company=" ")


def test_paste_check_changes_nothing_and_prepare_finds_the_text(workspace, capsys):
    (workspace.root / "p.txt").write_text(TEXT)
    args = ["paste", "p.txt", "--company", "Globex", "--title", "Director of Renewals"]
    assert main([*args, "--check"]) == 0
    assert "No duplicate" in capsys.readouterr().out
    assert main(["list"]) == 0
    assert "No applications" in capsys.readouterr().out
    assert main([*args, "--json"]) == 0
    app = json.loads(capsys.readouterr().out)["application_id"]
    assert main(args) == 0
    assert "DUPLICATE" in capsys.readouterr().out
    assert main(["prepare", str(app), "--json"]) == 0
    folder = json.loads(capsys.readouterr().out)["folder"]
    assert TEXT in (workspace.root / folder / "posting.md").read_text()
