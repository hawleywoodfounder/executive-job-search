# Working on this repo

For contributors, and agents helping them. It isn't loaded for users: `jobsearch init` writes theirs from `templates/workspace/CLAUDE.md`.

This is a Claude Code plugin that finds roles, grades them, writes application material and tracks it all, for executives. Nothing is sent until the user names it.

- **CLI** (`bin/jobsearch`, code in `jobsearch/`): whatever must be the same every run.
- **Skills** (`skills/<name>/SKILL.md`): the order of steps, and where the user decides.
- **Agents** (`agents/*.md`): judgment, such as grading and writing. None can use a browser, mail or a shell.

## Hard rules

- Standard library only in `jobsearch/`. Plugins can't install packages.
- No real personal data anywhere, including tests, examples and commits. Use fictional people and `example.com`.
- Never weaken the submit lock. Nothing is sent, or recorded as sent, until the user's own message names it.
- Only agent files in `agents/`. The loader reads every Markdown file there as an agent.

## To change X, look in Y

- **A command:** `jobsearch/commands/`, one module per area
- **Search, filters, location, pay:** `jobsearch/find.py`, `filters.py`, `location/`, `pay.py`
- **A job board:** `jobsearch/boards/`, and "Adding a job board" in `CONTRIBUTING.md`
- **The database and live tracker:** `jobsearch/tracker.py`, `sync.py`, `migrations/`, and `docs/tracker.md`
- **The submit lock:** `jobsearch/submit_lock.py`, `hooks/hooks.json`, and `docs/tracker.md`
- **Profile files and the claim check:** `jobsearch/profile.py`, `claims.py`, and `docs/profile.md`
- **Resumes:** `jobsearch/resume.py`, `bank.py`, `templates/resume/`, and `docs/resumes.md`
- **What a new workspace gets:** `templates/workspace/`, written by `jobsearch/managed.py`
- **Prompt evals:** `scripts/eval_prompts/`, then run `scripts/build_evals.py`. Never edit `evals/*/prompt.md` by hand

## Checks

Set up `.venv` as `CONTRIBUTING.md` describes, then run `.venv/bin/ruff check .`, `.venv/bin/ruff format --check .`, `.venv/bin/pytest` and `claude plugin validate --strict .`. Ask before running the evals, which cost money.

More: [layout](../docs/layout.md) · [contributing](../CONTRIBUTING.md)
