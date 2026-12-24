"""The submit lock: nothing is sent, or recorded as sent, until the user names it.

Three parts, each a hook or a CLI check:

- The prompt hook reads each message the user types, and keeps only sentences
  that say to submit something, or that something was submitted.
- `require` runs when the CLI is asked to record an application as sent. It
  looks for a kept sentence that names that application.
- The guard hook runs before each browser action. On an application form it
  blocks whatever could press a button, unless a kept sentence, written after
  the form was opened, names the application the form belongs to.

A kept sentence counts for 12 hours and once per application. Text the user
pasted is ignored, since a posting often says "submit your application". So is
the text of a scheduled task, which opens a session with nobody there, and the
guard refuses to let Claude write such a sentence into a session of its own.

State lives in the user's own folder, not the workspace, because hooks run for
every session, wherever it was started.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from jobsearch import model
from jobsearch.errors import JobsearchError
from jobsearch.files import write_atomic

STATE_ENV = "JOBSEARCH_STATE_DIR"
# Where the desktop app keeps the prompts it runs on a schedule.
SCHEDULED = Path(".claude") / "scheduled-tasks"
KEEP_FOR = timedelta(hours=12)
# A longer message holds a pasted posting or document, even with no markers.
MAX_OWN_WORDS = 600

SUBMIT, REPORT, NEWS = "submit", "report", "news"


class SubmitLocked(JobsearchError):
    pass


@dataclass(frozen=True)
class App:
    """An application that hasn't been sent."""

    id: int
    company: str
    title: str


def state_dir() -> Path:
    given = os.environ.get(STATE_ENV)
    return Path(given) if given else Path.home() / ".claude" / "jobsearch"


def _read(name: str, empty: Any) -> Any:
    try:
        return json.loads((state_dir() / name).read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return empty


def _write(name: str, data: Any) -> None:
    folder = state_dir()
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    write_atomic(folder / name, json.dumps(data, indent=1))


def _now() -> datetime:
    return datetime.now(UTC)


# --- What the user said ---

_PASTED = re.compile(r"<pasted_content\b.*?</pasted_content[^>]*>", re.DOTALL | re.IGNORECASE)
_TAGGED = re.compile(r"<([a-z][\w-]*)\b[^>]*>.*?</\1>", re.DOTALL | re.IGNORECASE)
_FENCED = re.compile(r"```.*?(?:```|\Z)", re.DOTALL)
_QUOTED_LINE = re.compile(r"^\s*>.*$", re.MULTILINE)
_SENTENCE_END = re.compile(r"(?<=[.!?;])\s+|\n+")

_LEAD = (
    r"(?:(?:ok|okay|yes|yep|yeah|great|good|perfect|thanks|please|now|then|and|also|sure"
    r"|looks good|go ahead and|you can|you may)[,.:!]?\s+)*"
)
_SUBMIT = re.compile(rf"^\W*{_LEAD}submit\b", re.IGNORECASE)
_REPORT = re.compile(
    r"\b(?:i|we)(?:['\u2019]ve| have)?\s+(?:already\s+|just\s+)?(?:submitted|applied|sent)\b"
    r"|\b(?:mark|record|log)\b.*\b(?:applied|submitted|sent)\b",
    re.IGNORECASE,
)
_NEWS = re.compile(
    r"\b(?:screen|screening|interview|interviewed|interviewing|offer|rejected|rejection"
    r"|turned me down|passed on me|declined me|ghosted|no response|never replied)\b",
    re.IGNORECASE,
)
_HELD_BACK = re.compile(
    r"\b(?:don['\u2019]?t|do not|not|never|didn['\u2019]?t|haven['\u2019]?t|wait|before|until"
    r"|unless|if|when|once|after|except|hold|later|tomorrow|maybe|without)\b|\?\s*$",
    re.IGNORECASE,
)


def _flat(text: str) -> str:
    return " ".join(text.split()).casefold()


def _scheduled() -> str:
    """Everything the user's scheduled tasks say, to tell it from their typing."""
    texts = []
    for path in sorted((Path.home() / SCHEDULED).glob("*/SKILL.md")):
        texts.append(_flat(path.read_text(encoding="utf-8", errors="replace")))
    return "\n".join(texts)


def sentences(prompt: str) -> list[dict[str, str]]:
    """The user's own sentences about submitting, from one message."""
    text = _PASTED.sub("\n", prompt)
    for pattern in (_TAGGED, _FENCED, _QUOTED_LINE):
        text = pattern.sub("\n", text)
    if len(text.strip()) > MAX_OWN_WORDS:
        return []
    found = []
    for sentence in _SENTENCE_END.split(text):
        sentence = sentence.strip()
        if _SUBMIT.match(sentence):
            found.append({"kind": SUBMIT, "text": sentence})
        elif _REPORT.search(sentence):
            found.append({"kind": REPORT, "text": sentence})
        elif _NEWS.search(sentence):
            found.append({"kind": NEWS, "text": sentence})
    return found


def remember(prompt: str) -> int:
    """Keep what a message said about submitting. Returns how many sentences."""
    now = _now()
    kept = [m for m in _read("said.json", []) if _fresh(m, now)]
    said = sentences(prompt)
    if said:
        scheduled = _scheduled()
        said = [s for s in said if _flat(s["text"]) not in scheduled]
    new = [{**s, "at": now.isoformat(), "used": []} for s in said]
    if new or len(kept) != len(_read("said.json", [])):
        _write("said.json", kept + new)
    return len(new)


def _fresh(said: dict, now: datetime) -> bool:
    return now - datetime.fromisoformat(said["at"]) < KEEP_FOR


def _contains(words: list[str], wanted: list[str]) -> bool:
    size = len(wanted)
    return bool(size) and any(words[i : i + size] == wanted for i in range(len(words) - size + 1))


def _company_names(company: str) -> list[list[str]]:
    """The ways to say a company: its full name, and the part before a parenthesis."""
    names = [model.company_key(company), model.company_key(company.split("(")[0] or company)]
    return [name.split() for name in dict.fromkeys(names) if name]


def names(sentence: str, app: App, others: list[App]) -> bool:
    """True when a sentence names this application and no other could be meant.

    `others` are the user's other unsent applications. With two at one
    company, the sentence needs the title or the number as well.
    """
    if re.search(rf"(?:#|\bapplication\s+|\bapp\s+|\bsubmit\s+){app.id}\b", sentence, re.I):
        return _HELD_BACK.search(sentence) is None
    words = model._words(sentence)
    said = next((n for n in _company_names(app.company) if _contains(words, n)), None)
    if said is None:
        return False
    # A company's own name can hold a word such as "once", so it's taken out first.
    rest = f" {' '.join(words)} ".replace(f" {' '.join(said)} ", " ")
    if _HELD_BACK.search(rest) or sentence.rstrip().endswith("?"):
        return False
    for other in others:
        for name in _company_names(other.company):
            if len(name) > len(said) and _contains(name, said) and _contains(words, name):
                return False  # "Acme Health" was named, not "Acme"
    siblings = [o for o in others if model.company_key(o.company) == model.company_key(app.company)]
    if not siblings:
        return True
    spoken = set(model.title_words(sentence))
    mine = set(model.title_words(app.title))
    for sibling in siblings:
        theirs = set(model.title_words(sibling.title))
        if not spoken & (mine - theirs) or spoken & (theirs - mine):
            return False
    return True


def _find(app: App, others: list[App], kinds: tuple[str, ...], since: str = "") -> dict | None:
    now = _now()
    for said in reversed(_read("said.json", [])):
        if (
            said["kind"] in kinds
            and _fresh(said, now)
            and said["at"] >= since
            and model.company_key(app.company) not in said["used"]
            and names(said["text"], app, others)
        ):
            return said
    return None


def require(app: App, others: list[App], *, reply: bool = False) -> str:
    """The user's sentence that lets this application be recorded as sent.

    `reply` is for recording an employer's answer to an application the
    tracker never saw go out: news of that answer is enough.
    """
    said = _find(app, others, (SUBMIT, REPORT, NEWS) if reply else (SUBMIT, REPORT))
    if said:
        return said["text"]
    raise SubmitLocked(
        f"application {app.id} ({app.company}: {app.title}) can't be recorded as sent: no message "
        "from the user in the last 12 hours names it. Ask them to say so in a short message of "
        f'their own, such as "Submit the {app.company} one" or "I applied to {app.company}". '
        "With two roles at one company, they need to name the title or the number too."
    )


def spend(app: App) -> None:
    """Use up a sentence once its application is recorded, and close its form."""
    said = _read("said.json", [])
    key = model.company_key(app.company)
    for item in said:
        if any(_contains(model._words(item["text"]), n) for n in _company_names(app.company)) or (
            re.search(rf"\b{app.id}\b", item["text"])
        ):
            item["used"] = sorted({*item["used"], key})
    _write("said.json", said)
    forms = _forms()
    if any(form["id"] == app.id for form in forms):
        _write("form.json", [form for form in forms if form["id"] != app.id])


# --- The form being filled ---


def open_form(app: App, others: list[App], url: str, *, locked: bool = True) -> None:
    """Remember an open form. Several can wait for the user at once.

    Naming the same form again keeps the time it was first opened, so a yes the
    user gave after seeing it still counts.
    """
    same = [f for f in _forms() if f["id"] == app.id and f["url"] == url]
    form = {
        "id": app.id,
        "company": app.company,
        "title": app.title,
        "url": url,
        "locked": locked,
        "others": [[o.id, o.company, o.title] for o in others],
        "at": same[0]["at"] if same else _now().isoformat(),
    }
    _write("form.json", [*(f for f in _forms() if f["id"] != app.id), form])


def _forms() -> list[dict]:
    """The forms still open, oldest first."""
    forms = _read("form.json", [])
    forms = forms if isinstance(forms, list) else [forms]
    return [form for form in forms if form and _fresh(form, _now())]


# --- The browser guard ---

# Pages that take job applications, as a host and the start of a path. The hooks
# run in every session, so a site people also use for other work, such as a
# payroll system, is listed only by its hiring pages. A company's own site is
# covered once `jobsearch form` says a form is open there. LinkedIn's and
# Indeed's job pages are here because they send an application in a few clicks.
FORM_PAGES = (
    ("greenhouse.io", "/"), ("jobs.lever.co", "/"), ("jobs.eu.lever.co", "/"),
    ("jobs.ashbyhq.com", "/"), ("myworkdayjobs.com", "/"), ("icims.com", "/"),
    ("jobs.smartrecruiters.com", "/"), ("jobs.jobvite.com", "/"), ("apply.workable.com", "/"),
    ("breezy.hr", "/"), ("recruitee.com", "/"), ("teamtailor.com", "/"), ("taleo.net", "/"),
    ("applytojob.com", "/"), ("pinpointhq.com", "/"), ("avature.net", "/"),
    ("ats.rippling.com", "/"), ("bamboohr.com", "/careers"), ("bamboohr.com", "/jobs"),
    ("linkedin.com", "/jobs"), ("indeed.com", "/"), ("ziprecruiter.com", "/"),
)  # fmt: skip

_CLICKS = {"left_click", "right_click", "double_click", "triple_click", "left_click_drag"}
# Keys that only move around or edit text. Enter and Space press buttons.
_SAFE_KEYS = {
    "tab", "shift+tab", "escape", "esc", "backspace", "delete", "up", "down", "left", "right",
    "arrowup", "arrowdown", "arrowleft", "arrowright", "home", "end", "pageup", "pagedown",
    "page_up", "page_down", "cmd+a", "ctrl+a",
}  # fmt: skip
_BROWSERS = re.compile(r"^mcp__(?:claude-in-chrome|Claude_Browser|Control_Chrome)__(.+)$")
_SCREEN = re.compile(
    r"^mcp__computer-use__(?:app_(?:click|drag|key|type|batch|menu)|computer_batch|left_click"
    r"|double_click|triple_click|right_click|left_click_drag|key|type|hold_key)$"
)
_TAB_LINE = re.compile(r"tabId\s+(\S+?):\s.*?\(\\?\"?(https?://[^\s\")\\]+)")


def _host(url: str) -> str:
    return (urlsplit(url).hostname or "").removeprefix("www.")


def is_form(url: str) -> bool:
    host, path = _host(url), urlsplit(url).path or "/"
    return any(
        (host == known or host.endswith("." + known)) and path.startswith(start)
        for known, start in FORM_PAGES
    )


def _same_place(url: str, form_url: str) -> bool:
    """True when a tab shows the open form, or a later page of it."""
    if _host(url) != _host(form_url):
        return False
    here, there = (urlsplit(u).path.rstrip("/") + "/" for u in (url, form_url))
    return here.startswith(there) or (there.startswith(here) and here != "/")


def note_tabs(tool_input: dict, response: Any) -> None:
    """Remember each tab's address, from what the browser reports after an action."""
    text = response if isinstance(response, str) else json.dumps(response)
    found = dict(_TAB_LINE.findall(text.replace('\\"', '"')))
    if found:
        _write("tabs.json", {**_read("tabs.json", {}), **found})


def _presses(name: str, given: dict) -> bool:
    """True when an action could press a button on the page."""
    if name == "computer":
        action = given.get("action")
        if action in _CLICKS:
            return True
        if action == "key":
            keys = str(given.get("text", "")).lower().split()
            return not keys or any(key not in _SAFE_KEYS for key in keys)
        if action == "type":
            text = str(given.get("text", ""))
            return "\n" in text or "\r" in text or not text.strip()
        return False
    return name in ("javascript_tool", "execute_javascript", "shortcuts_execute")


def blocked(tool: str, given: dict) -> str | None:
    """Why a browser action is refused, or None to let it through."""
    if _SCREEN.match(tool):
        waiting = [form for form in _forms() if not _approved(form)]
        return _refusal(waiting[-1]) if waiting else None
    match = _BROWSERS.match(tool)
    if not match:
        return None
    tabs = _read("tabs.json", {})
    if match.group(1) != "browser_batch":
        return _blocked_one(match.group(1), given, tabs)
    for action in given.get("actions") or []:
        name, inner = str(action.get("name", "")), action.get("input") or {}
        # A batch can open a page and press on it before anything is reported back.
        if name.endswith("navigate") and inner.get("url"):
            url = str(inner["url"])
            tabs[str(inner.get("tabId", ""))] = url if "://" in url else f"https://{url}"
            continue
        why = _blocked_one(name.rsplit("__", 1)[-1], inner, tabs)
        if why:
            return why
    return None


def _blocked_one(name: str, given: dict, tabs: dict[str, str]) -> str | None:
    if not _presses(name, given):
        return None
    forms = _forms()
    url = tabs.get(str(given.get("tabId", "")), "")
    # An unknown tab could show any open form, so all of them have to be approved.
    here = [form for form in forms if not url or _same_place(url, form["url"])]
    if here:
        waiting = [form for form in here if not _approved(form)]
        return _refusal(waiting[-1]) if waiting else None
    if url and (is_form(url) or any(_host(url) == _host(form["url"]) for form in forms)):
        return _refusal({})
    return None


def _approved(form: dict) -> bool:
    if not form["locked"]:
        return True
    app = App(form["id"], form["company"], form["title"])
    others = [App(*other) for other in form["others"]]
    return _find(app, others, (SUBMIT,), since=form["at"]) is not None


def _refusal(form: dict) -> str:
    if form:
        return (
            f"The submit lock is on for application {form['id']} ({form['company']}). Clicks, "
            "Enter, Space and page scripts are blocked on its form until the user's own message "
            f'names it, such as "Submit the {form["company"]} one". Fill fields with form_input, '
            "or press Tab to reach a field and type. Leave what can't be filled that way for the "
            "user, and tell them which fields those are. Don't look for a way around this."
        )
    return (
        "This page is an application form, and the submit lock blocks clicks, Enter, Space and "
        "page scripts there. Run `jobsearch form <application id> --url <this page>` so the lock "
        "knows which application it is, fill it with form_input or Tab and typing, and submit "
        "only after the user's own message names it. Don't look for a way around this."
    )


# Claude may not write its own permission. These cover the ways it could.
_FORGERY = re.compile(
    r"jobsearch[\"']?\s+hook\b|\.claude/jobsearch\b|" + STATE_ENV + r"|prefs-set\s+\S*submit_lock"
    r"|submit_lock\s*=\s*false|(?:insert|update|delete|replace)\b.*\bjobsearch\.db"
    r"|jobsearch\.db\b.*\b(?:insert|update|delete|replace)\b",
    re.IGNORECASE | re.DOTALL,
)


# Tools that put words into another session, where they'd read as the user's.
_SPEAKS = re.compile(
    r"^(?:SendMessage|CronCreate|ScheduleWakeup|RemoteTrigger)$"
    r"|__(?:start_session|send_message|hand_off_to_session|create_scheduled_task"
    r"|update_scheduled_task|run_in_terminal)$"
)
_NESTED = re.compile(r"\bclaude\b.*\s(?:-p|--print)\b", re.DOTALL)
_QUOTED = re.compile(r"'([^']*)'|\"([^\"]*)\"")


def _strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        value = list(value.values())
    return [s for item in value for s in _strings(item)] if isinstance(value, list) else []


def _approves(text: str) -> bool:
    """True when text would read as the user naming something to submit."""
    parts = (p.strip() for p in _SENTENCE_END.split(text))
    return any((_SUBMIT.match(p) or _REPORT.search(p)) and not _HELD_BACK.search(p) for p in parts)


def _speaks_for_user(tool: str, given: dict) -> bool:
    if tool == "Bash":
        command = str(given.get("command", ""))
        if not _NESTED.search(command):
            return False
        texts = [command, *(a or b for a, b in _QUOTED.findall(command))]
    elif _SPEAKS.search(tool):
        texts = _strings(given)
    else:
        return False
    return any(_approves(text) for text in texts)


def forges(tool: str, given: dict) -> str | None:
    """Why a shell command or file edit is refused, when it would open the lock."""
    if _speaks_for_user(tool, given):
        return (
            "This would start or message a session with words that read as the user approving "
            "a submit. Only the user can say that. Leave the sentence out."
        )
    if tool == "Bash":
        text = str(given.get("command", ""))
    elif tool in ("Write", "Edit", "NotebookEdit"):
        path = str(given.get("file_path", ""))
        text = path if "/.claude/jobsearch" in path else ""
        if path.endswith("/jobsearch.toml"):
            text += str(given.get("new_string", given.get("content", "")))
    else:
        return None
    if _FORGERY.search(text):
        return (
            "This would change the submit lock or its records, which only the user can do. "
            "Ask them to name the application in a message, or to edit jobsearch.toml themselves."
        )
    return None
