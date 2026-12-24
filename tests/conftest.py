import pytest

from jobsearch import db, model, prefs_edit, submit_lock, tracker
from jobsearch.commands.workspace import initialize
from jobsearch.workspace import Workspace


@pytest.fixture(autouse=True)
def _cold_title_cache():
    """Start every test with no cached titles, so mutation testing sees each mutant."""
    model._title_words.cache_clear()


@pytest.fixture
def clock():
    return tracker.Clock(now="2026-12-01T17:00:00+00:00", today="2026-12-01")


@pytest.fixture
def conn(tmp_path):
    connection = db.open_workspace_db(tmp_path / "jobsearch.db", tmp_path / "backups")
    yield connection
    connection.close()


@pytest.fixture(autouse=True)
def lock_state(tmp_path_factory, monkeypatch):
    """The submit lock's state, away from the real one in the user's folder."""
    folder = tmp_path_factory.mktemp("lock")
    monkeypatch.setenv(submit_lock.STATE_ENV, str(folder))
    # A search in the real home folder would count as the user's own.
    monkeypatch.setenv("HOME", str(tmp_path_factory.mktemp("home")))
    return folder


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    """An initialized workspace, with the current folder set to it.

    The submit lock is off, so tests can record applications as sent. The
    lock's own tests turn it on.
    """
    initialize(tmp_path)
    prefs_edit.update(tmp_path / "jobsearch.toml", "apply.submit_lock", False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("JOBSEARCH_WORKSPACE", raising=False)
    return Workspace(tmp_path.resolve())
