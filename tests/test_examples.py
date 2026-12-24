"""The example workspaces work as they are, since people copy them to try the plugin."""

from pathlib import Path

import pytest

from jobsearch import filters, prefs

EXAMPLES = Path(__file__).parent.parent / "examples"


@pytest.mark.parametrize("name", ["candidate", "executive"])
def test_an_example_loads_and_is_filled_in(name):
    folder = EXAMPLES / name
    assert prefs.load(folder / "jobsearch.toml").search.titles
    for file in ("resume", "facts", "answers", "voice", "rules"):
        assert (folder / "profile" / f"{file}.md").read_text(encoding="utf-8").strip()


@pytest.mark.parametrize(
    ("title", "wanted"),
    [
        ("Vice President, Global Customer Success", True),
        ("Head of Technical Support", True),
        ("Chief Customer Officer", True),
        ("Customer Success Manager", False),
        ("Director of Engineering", False),
    ],
)
def test_the_executives_titles_fit_an_executive(title, wanted):
    titles = prefs.load(EXAMPLES / "executive" / "jobsearch.toml").search.titles
    assert filters.title_matches(title, titles) is wanted
