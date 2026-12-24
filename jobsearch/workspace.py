"""Finding the workspace: the folder that holds `jobsearch.toml`."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from jobsearch import submit_lock
from jobsearch.errors import JobsearchError

MARKER = "jobsearch.toml"
ENV_VAR = "JOBSEARCH_WORKSPACE"
# Every workspace made on this computer, kept with the submit lock's state.
REGISTRY = "workspaces.json"


class WorkspaceError(JobsearchError):
    """Raised when no workspace can be found."""


@dataclass(frozen=True)
class Workspace:
    root: Path

    @property
    def prefs_path(self) -> Path:
        return self.root / MARKER

    @property
    def db_path(self) -> Path:
        return self.root / "jobsearch.db"

    @property
    def backups_dir(self) -> Path:
        return self.root / "backups"

    @property
    def profile_dir(self) -> Path:
        return self.root / "profile"

    @property
    def applications_dir(self) -> Path:
        return self.root / "applications"

    @property
    def claude_md_path(self) -> Path:
        return self.root / "CLAUDE.md"

    @property
    def gitignore_path(self) -> Path:
        return self.root / ".gitignore"


def known() -> list[Path]:
    """The workspaces on this computer, wherever the current folder is."""
    listed = [
        *submit_lock._read(REGISTRY, []),
        # Ones from before there was a list.
        *submit_lock._read("trackers.json", {}).values(),
        str(Path.home() / "jobsearch"),
    ]
    return sorted({Path(p).resolve() for p in listed if (Path(p) / MARKER).is_file()})


def note(root: Path) -> None:
    """Remember a workspace, and forget the ones that are gone."""
    listed = sorted({str(p) for p in (*known(), root.resolve())})
    if listed != submit_lock._read(REGISTRY, []):
        submit_lock._write(REGISTRY, listed)


def find(start: Path | None = None, environ: dict[str, str] | None = None) -> Workspace:
    """Return the workspace for `start`, which defaults to the current folder.

    The environment variable wins when set. Otherwise the nearest folder at or
    above `start` that holds `jobsearch.toml` is the workspace. From anywhere
    else it's the user's only one, when they have just one.
    """
    environ = os.environ if environ is None else environ
    override = environ.get(ENV_VAR)
    if override:
        root = Path(override).expanduser().resolve()
        if not (root / MARKER).is_file():
            raise WorkspaceError(f"{ENV_VAR} is set to {root}, which has no {MARKER}")
        return Workspace(root)

    here = (start or Path.cwd()).resolve()
    for folder in (here, *here.parents):
        if (folder / MARKER).is_file():
            return Workspace(folder)
    if len(only := known()) == 1:
        return Workspace(only[0])
    raise WorkspaceError(
        f"no {MARKER} in {here} or any folder above it. "
        "Run /jobsearch:setup, or `jobsearch init` in the folder for your search."
    )
