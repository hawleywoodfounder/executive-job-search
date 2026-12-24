"""Companies whose career pages the user wants checked, in `watchlist.csv`.

`jobsearch find` searches their boards first and notes the day it read each one.
The tracker's Companies to Watch tab shows the list, and the user adds to it or
takes companies off there.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Iterable
from dataclasses import asdict, dataclass, fields, replace
from importlib import resources
from pathlib import Path

from jobsearch import model
from jobsearch.files import write_atomic

NAME = "watchlist.csv"


@dataclass(frozen=True)
class Company:
    company: str
    what: str = ""
    # The latest funding round, such as "Series C, Mar 2026, $50M".
    round: str = ""
    careers: str = ""
    # Where the round comes from.
    source: str = ""
    # The last day its board was read, as YYYY-MM-DD.
    checked: str = ""
    result: str = ""

    @property
    def key(self) -> str:
        return model.company_key(self.company)


COLUMNS = tuple(f.name for f in fields(Company))


def load(root: Path) -> list[Company] | None:
    """The list, or None when the user doesn't keep one."""
    path = root / NAME
    if not path.is_file():
        return None
    return _parse(path.read_text(encoding="utf-8"))


def starter() -> list[Company]:
    """The growing software companies the plugin suggests watching.

    It's `jobsearch/data/starter_companies.csv`: public facts about each, with
    the page its funding comes from.
    """
    file = resources.files("jobsearch.data").joinpath("starter_companies.csv")
    return _parse(file.read_text(encoding="utf-8"))


def _parse(text: str) -> list[Company]:
    rows = csv.DictReader(io.StringIO(text))
    found: dict[str, Company] = {}
    for row in rows:
        item = Company(**{name: (row.get(name) or "").strip() for name in COLUMNS})
        if item.company:
            found.setdefault(item.key, item)
    return list(found.values())


def save(root: Path, items: Iterable[Company]) -> None:
    out = io.StringIO()
    writer = csv.DictWriter(out, COLUMNS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(asdict(i) for i in sorted(items, key=lambda i: i.company.casefold()))
    write_atomic(root / NAME, out.getvalue())


def mark_checked(root: Path, companies: Iterable[str], today: str) -> None:
    """Note the companies whose boards were just read."""
    items = load(root)
    if not items:
        return
    read = {model.company_key(name) for name in companies}
    save(root, [replace(i, checked=today) if i.key in read else i for i in items])
