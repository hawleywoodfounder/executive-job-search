import json

import pytest

from jobsearch import grading, outcomes, prefs, prefs_edit, tracker
from jobsearch.cli import main
from jobsearch.grading import Pay


@pytest.fixture
def rules():
    return prefs.from_dict({"search": {"pay_floor": 180000}})


def decide(rules, grade="B+", pay=None, **kwargs):
    return grading.decide(
        grade, "Led renewals", "right", pay or Pay(200000, 250000), rules, **kwargs
    )


def test_a_grade_is_written_with_its_reason(rules):
    decision = decide(rules)
    assert decision.line == "B+ | Led renewals"
    assert (decision.call, decision.capped_from) == ("build", None)


@pytest.mark.parametrize("grade", ["A-", "B+"])
def test_a_base_that_tops_out_under_the_floor_caps_the_grade_at_b(rules, grade):
    decision = decide(rules, grade, Pay(150000, 179999))
    assert (decision.grade, decision.capped_from) == ("B", grade)
    assert decision.line == f"B | Led renewals (capped from {grade}: base is under $180K)"


def test_only_the_top_of_the_range_counts(rules):
    assert decide(rules, "A-", Pay(150000, 180000)).grade == "A-"


def test_the_cap_never_raises_a_grade(rules):
    decision = decide(rules, "C", Pay(100000, 120000))
    assert (decision.grade, decision.capped_from) == ("C", None)
    assert decide(rules, "B", Pay(100000, 120000)).capped_from is None


def test_sales_pay_is_capped_on_its_base_not_its_on_target_earnings(rules):
    pay = Pay(300000, 340000, "ote", True, 150000, 170000)
    assert decide(rules, "A-", pay).grade == "B"
    assert decide(rules, "A-", Pay(300000, 340000, "ote", True, 150000, 190000)).grade == "A-"
    with pytest.raises(grading.GradeError, match="base part"):
        decide(rules, "A-", Pay(300000, 340000, "ote"))


def test_no_floor_means_no_cap():
    assert decide(prefs.from_dict({}), "A-", Pay(50000, 60000)).grade == "A-"


@pytest.mark.parametrize(
    ("grade", "exception", "call"),
    [
        ("B-", None, "build"), ("C+", None, "skip"), ("C+", "referral", "build"),
        ("C+", "local", "build"), ("C", "referral", "skip"), ("D", "local", "skip"),
    ],
)  # fmt: skip
def test_build_or_skip(rules, grade, exception, call):
    assert decide(rules, grade, exception=exception).call == call


def test_a_stopped_category_is_a_skip_whatever_the_grade(rules):
    assert decide(rules, "A-", stopped=True).call == "skip"


@pytest.mark.parametrize(("grade", "level", "reason"), [
    ("A", "right", "x"), ("strong", "right", "x"), ("B", "senior", "x"),
    ("B", "right", " "), ("B", "right", "a\nb"),
])  # fmt: skip
def test_bad_values_are_refused(rules, grade, level, reason):
    with pytest.raises(grading.GradeError):
        grading.decide(grade, reason, level, Pay(1, 2), rules)


def test_pay_says_whether_its_posted_or_an_estimate():
    assert grading.pay_text(Pay(200000, 250000)) == "$200K-$250K base (posted)"
    assert grading.pay_text(Pay(182000, 250208)) == "$182K-$250.2K base (posted)"
    assert grading.pay_text(Pay(200000, 200000, estimated=True)) == "$200K base (estimate)"
    ote = Pay(292500, 382500, "ote", True, 190000, 230000)
    assert grading.pay_text(ote) == (
        "$292.5K-$382.5K on-target earnings, $190K-$230K base (estimate)"
    )


# --- The commands ---


def add(capsys, title="Director, Renewals", company="Globex"):
    capsys.readouterr()
    assert main(["track", "--company", company, "--title", title,
                 "--url", f"https://x.example.com/{title}", "--json"]) == 0  # fmt: skip
    return json.loads(capsys.readouterr().out)["application_id"]


def test_grade_records_everything_and_says_so_in_the_history(workspace, capsys):
    prefs_edit.update(workspace.prefs_path, "search.pay_floor", 180000)
    app = add(capsys)
    args = ["grade", str(app), "--grade", "A-", "--reason", "Ran renewals", "--level", "right",
            "--pay", "150k-170k", "--estimated", "--category", "Operations"]  # fmt: skip
    assert main([*args, "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert (out["grade"], out["call"]) == ("B", "build")
    assert main(["list", "--json"]) == 0
    [row] = json.loads(capsys.readouterr().out)
    assert (row["grade"], row["level"], row["call"], row["category"]) == (
        "B", "right", "build", "Operations",
    )  # fmt: skip
    assert (row["pay_min"], row["pay_max"], row["pay_estimated"]) == (150000, 170000, 1)
    assert main(["status", "--json"]) == 0
    assert "Graded B | Ran renewals (capped" in capsys.readouterr().out


def test_grade_refuses_a_category_the_user_doesnt_have(workspace, capsys):
    prefs_edit.update(workspace.prefs_path, "grading.categories", ["Operations"])
    app = add(capsys)
    args = ["grade", str(app), "--grade", "B", "--reason", "x", "--level", "right",
            "--pay", "200k", "--category", "Sales"]  # fmt: skip
    assert main(args) == 1
    assert "Operations" in capsys.readouterr().err


# --- Reply rates and the stop-loss rule ---


def outcome(conn, clock, title, status, category="Product", grade="B", then=None):
    posting = tracker.Posting("Globex", title, f"https://x.example.com/{title}", "manual")
    role = tracker.record_posting(conn, posting, clock).role_id
    app = tracker.track(conn, role, clock, status=status)
    if then:
        tracker.set_status(conn, app, then, clock)
    tracker.record_grade(conn, app, clock, application={"grade": grade, "category": category},
                         role={}, note=None)  # fmt: skip
    return app


def test_four_rejections_and_no_screens_stop_a_category(conn, clock):
    for n in range(3):
        outcome(conn, clock, f"Role {n}", "applied", then="rejected")
    assert outcomes.report(conn, 4)["stopped"] == []
    outcome(conn, clock, "Role 3", "applied", then="rejected")
    data = outcomes.report(conn, 4)
    assert data["stopped"] == ["Product"]
    assert "STOP: Product" in outcomes.render(data)
    assert outcomes.report(conn, 0)["stopped"] == []


def test_one_screen_ever_keeps_a_category_going(conn, clock):
    for n in range(5):
        outcome(conn, clock, f"Role {n}", "applied", then="rejected")
    outcome(conn, clock, "Role 9", "screen", then="rejected")
    assert outcomes.report(conn, 4)["stopped"] == []


def test_rates_count_only_what_was_sent(conn, clock):
    outcome(conn, clock, "Role A", "applied", grade="A-")
    outcome(conn, clock, "Role B", "skipped", grade="D")
    outcome(conn, clock, "Role C", "applied", grade="B", then="rejected")
    outcome(conn, clock, "Role D", "applied", grade="B", then="screen")
    data = outcomes.report(conn, 4)
    assert data["sent"] == 3
    assert [r["value"] for r in data["by_grade"]] == ["A-", "B"]
    [group] = data["by_category"]
    assert (group["sent"], group["replied"], group["waiting"]) == (3, 2, 1)


def test_uncategorized_roles_never_stop(conn, clock):
    for n in range(5):
        outcome(conn, clock, f"Role {n}", "applied", category=None, then="rejected")
    assert outcomes.report(conn, 4)["stopped"] == []


def test_a_resume_file_sent_twice_is_a_version(conn, clock):
    for n, name in enumerate(["base-one", "base-one", "Globex_only"]):
        app = outcome(conn, clock, f"Role {n}", "applied")
        tracker.set_fields(conn, app, {"resume_file": name}, clock, currency="USD")
    found = {r["value"]: r["sent"] for r in outcomes.report(conn, 4)["by_resume"]}
    assert found == {"base-one": 2, "tailored to the role": 1}


def test_a_new_role_in_a_stopped_category_is_a_skip(workspace, capsys):
    for n in range(4):
        app = add(capsys, title=f"Role {n}")
        main(["set-status", str(app), "applied"])
        main(["set-status", str(app), "rejected"])
        main(["grade", str(app), "--grade", "B", "--reason", "x", "--level", "right",
              "--pay", "200k", "--category", "Product"])  # fmt: skip
    app = add(capsys, title="Role Next")
    capsys.readouterr()
    main(["grade", str(app), "--grade", "A-", "--reason", "x", "--level", "right",
          "--pay", "200k", "--category", "Product"])  # fmt: skip
    assert "SKIP: this category has only brought rejections" in capsys.readouterr().out


def test_goals_show_progress_and_pace(workspace, capsys):
    prefs_edit.update(workspace.prefs_path, "goals.applications", 100)
    prefs_edit.update(workspace.prefs_path, "goals.by", "2999-01-01")
    main(["set-status", str(add(capsys)), "applied"])
    capsys.readouterr()
    assert main(["goals", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    [apps] = [g for g in data["goals"] if g["goal"] == "applications"]
    assert (apps["done"], apps["left"]) == (1, 99)
    assert main(["goals"]) == 0


def test_goals_by_must_be_a_date():
    with pytest.raises(prefs.PrefsError, match=r"goals\.by"):
        prefs.from_dict({"goals": {"by": "soon"}})
