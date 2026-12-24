"""Letter grades, and whether a role is worth an application.

An agent reads the posting and proposes the grade, the level and the pay. What
must be the same every time is decided here: the cap on roles that pay under
the floor, and build or skip.
"""

from __future__ import annotations

from dataclasses import dataclass

from jobsearch import model
from jobsearch.errors import JobsearchError
from jobsearch.prefs import Prefs

EXCEPTIONS = ("referral", "local")


class GradeError(JobsearchError):
    pass


@dataclass(frozen=True)
class Pay:
    low: int
    high: int
    basis: str = "base"  # or "ote"
    estimated: bool = False
    base_low: int | None = None  # the base part of on-target earnings
    base_high: int | None = None

    @property
    def top_base(self) -> int | None:
        return self.high if self.basis == "base" else self.base_high


@dataclass(frozen=True)
class Decision:
    grade: str
    reason: str
    level: str
    call: str
    why: str  # why build or skip
    capped_from: str | None = None

    @property
    def line(self) -> str:
        return f"{self.grade} | {self.reason}"


def rank(grade: str) -> int:
    """0 for the best grade."""
    return model.GRADES.index(grade)


def money(amount: int, currency: str = "USD") -> str:
    sign = "$" if currency.upper() == "USD" else f"{currency.upper()} "
    return f"{sign}{round(amount / 1000, 1):g}K"


def pay_text(pay: Pay, currency: str = "USD") -> str:
    def span(low: int, high: int) -> str:
        first = money(low, currency)
        return first if low == high else f"{first}-{money(high, currency)}"

    text = f"{span(pay.low, pay.high)} " + ("base" if pay.basis == "base" else "on-target earnings")
    if pay.basis == "ote" and pay.base_low is not None and pay.base_high is not None:
        text += f", {span(pay.base_low, pay.base_high)} base"
    return text + (" (estimate)" if pay.estimated else " (posted)")


def decide(
    grade: str,
    reason: str,
    level: str,
    pay: Pay,
    prefs: Prefs,
    *,
    exception: str | None = None,
    stopped: bool = False,
) -> Decision:
    """Apply the user's rules to a proposed grade.

    `stopped` is True when the role's category has hit the stop-loss rule.
    """
    if grade not in model.GRADES:
        raise GradeError(f"grade must be one of {', '.join(model.GRADES)}, not {grade!r}")
    if level not in model.LEVELS:
        raise GradeError(f"level must be one of {', '.join(model.LEVELS)}, not {level!r}")
    if not reason.strip() or "\n" in reason.strip():
        raise GradeError("give the reason on one line")
    if pay.basis == "ote" and pay.top_base is None:
        raise GradeError("on-target earnings need the base part too: estimate it if unstated")

    rules = prefs.grading
    floor = prefs.search.pay_floor
    capped_from = None
    reason = reason.strip()
    if floor and pay.top_base < floor and rank(grade) < rank(rules.below_floor_cap):
        capped_from, grade = grade, rules.below_floor_cap
        reason += f" (capped from {capped_from}: base is under {money(floor)})"

    if stopped:
        call, why = "skip", "this category has only brought rejections"
    elif rank(grade) <= rank(rules.build_at):
        call, why = "build", f"{grade} is {rules.build_at} or better"
    elif rank(grade) <= rank(rules.exception_at) and exception:
        named = "a referral" if exception == "referral" else "a location near home"
        call, why = "build", f"{grade} with {named}"
    else:
        call, why = "skip", f"{grade} is below {rules.build_at}"
    return Decision(grade, reason, level, call, why, capped_from)
