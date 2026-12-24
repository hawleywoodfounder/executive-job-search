"""The user's resumes folder: one file per application, in a folder per month.

A resume is built as a draft in its application folder, looked at, and then
filed: copied to `<resumes.folder>/<month>/`, under the month it was built. When
the application is sent in a later month, a copy goes there too. A file that's
already there is never replaced.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import re
import unicodedata
from dataclasses import asdict, dataclass, replace
from datetime import date
from pathlib import Path

from jobsearch.errors import JobsearchError
from jobsearch.files import write_atomic
from jobsearch.prefs import Resumes

RECORD = "resume-build.json"
SUFFIXES = (".docx", ".pdf")


class LibraryError(JobsearchError):
    pass


def _words(text: str) -> str:
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    plain = plain.replace("&", " and ").replace("'", "")
    return "_".join(re.findall(r"[A-Za-z0-9]+", plain))


def file_name(settings: Resumes, company: str, role: str) -> str:
    """The name without its extension: `<prefix>_<Company>_<Role>`."""
    parts = [_words(settings.file_prefix), _words(company), _words(role)]
    if not parts[1] or not parts[2]:
        raise LibraryError("a resume's file name needs a company and a role")
    name = "_".join(part for part in parts if part)
    length = len(name) + max(map(len, SUFFIXES))
    if length > settings.name_max:
        raise LibraryError(
            f"{name}{SUFFIXES[0]} is {length} characters; the most is {settings.name_max}. "
            "Set a shorter file_role (or file_company) in the plan."
        )
    return name


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@dataclass(frozen=True)
class Build:
    """What was last built for an application, kept beside its drafts."""

    name: str
    built_on: str
    pages: int
    hashes: dict[str, str]  # by suffix
    filed: bool = False

    def save(self, folder: Path) -> None:
        write_atomic(folder / RECORD, json.dumps(asdict(self), indent=2) + "\n")


def last_build(folder: Path) -> Build | None:
    path = folder / RECORD
    try:
        return Build(**json.loads(path.read_text(encoding="utf-8")))
    except FileNotFoundError:
        return None
    except (ValueError, TypeError):
        raise LibraryError(f"{path} can't be read. Build the resume again.") from None


def month_folder(settings: Resumes, day: str) -> Path:
    """The folder for a day's month. The folder above it has to exist already."""
    if not settings.folder:
        raise LibraryError(
            "no resumes folder is set. Show the user the full path of the folder they want, "
            "and when they confirm it, run: jobsearch prefs-set resumes.folder '<path>'"
        )
    root = Path(settings.folder).expanduser()
    if not root.is_absolute():
        raise LibraryError(f"resumes.folder {settings.folder!r} must be a full path")
    if not root.is_dir():
        raise LibraryError(f"your resumes folder {root} doesn't exist. Was it moved or renamed?")
    return root / date.fromisoformat(day).strftime(settings.month_format)


def _drafts(folder: Path, build: Build) -> dict[str, bytes]:
    found = {}
    for suffix in SUFFIXES:
        path = folder / f"{build.name}{suffix}"
        try:
            found[suffix] = path.read_bytes()
        except FileNotFoundError:
            raise LibraryError(f"{path} is missing. Build the resume again.") from None
        if digest(found[suffix]) != build.hashes.get(suffix):
            raise LibraryError(f"{path} changed after it was built and checked. Build it again.")
    return found


def place(folder: Path, build: Build, settings: Resumes, days: list[str]) -> list[Path]:
    """Put the built files in the month folder of each day. Returns what was written.

    A file already there with the same contents is left. One with other contents
    stops everything, before anything is written.
    """
    drafts = _drafts(folder, build)
    todo: list[tuple[Path, bytes]] = []
    for month in dict.fromkeys(month_folder(settings, day) for day in days):
        for suffix, data in drafts.items():
            target = month / f"{build.name}{suffix}"
            if not target.exists():
                todo.append((target, data))
            elif target.read_bytes() != data:
                raise LibraryError(
                    f"{target} already exists and is a different file. Nothing was changed. "
                    "Ask the user: give this one another file_role in the plan, or move theirs."
                )
    written: list[Path] = []
    try:
        for target, data in todo:
            target.parent.mkdir(exist_ok=True)
            # "x" refuses to open a file that appeared since the check above.
            with target.open("xb") as handle:
                written.append(target)
                handle.write(data)
    except OSError as error:
        for path in written:
            with contextlib.suppress(OSError):
                path.unlink()
        raise LibraryError(f"couldn't save to your resumes folder: {error}") from None
    return written


def file(folder: Path, settings: Resumes) -> tuple[Build, list[Path]]:
    """File the last build under the month it was built."""
    build = last_build(folder)
    if build is None:
        raise LibraryError("no resume has been built for this application yet")
    written = place(folder, build, settings, [build.built_on])
    build = replace(build, filed=True)
    build.save(folder)
    return build, written


def sent(folder: Path, settings: Resumes, day: str) -> list[Path]:
    """Make sure a sent application's resume is filed, in the month it was sent too."""
    build = last_build(folder)
    if build is None:
        return []
    if not build.filed:
        raise LibraryError(
            f"{build.name} was built but isn't in the resumes folder yet. File it first with "
            "file-resume, or pass --other-resume if a different resume was sent."
        )
    return place(folder, build, settings, [build.built_on, day])
