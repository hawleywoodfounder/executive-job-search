# Repository layout

| Path | Holds |
|---|---|
| `.claude-plugin/plugin.json` | The plugin manifest |
| `.claude-plugin/marketplace.json` | A one-plugin marketplace, so the repo can be installed directly |
| `.claude/CLAUDE.md` | A map of this repo for contributors and their agents. Users get `templates/workspace/CLAUDE.md` instead. It isn't at the root because plugin validation rejects one there |
| `skills/<name>/SKILL.md` | Skills, run as `/jobsearch:<name>`. They own the order of steps and the approval points |
| `agents/*.md` | Agents for judgment: grading fit, writing, humanizing, claim tracing and auditing transcripts. Each has a tool allowlist with no browser, mail or shell access |
| `hooks/hooks.json` | The submit lock's hooks. They run `jobsearch hook` on each message and before browser, shell and file actions. One more runs when a session starts, and begins setup for a user with no job search yet |
| `bin/jobsearch` | The CLI. Claude Code puts `bin/` on the Bash tool's PATH while the plugin is enabled |
| `jobsearch/` | The CLI's Python package. Standard library only, because plugins can't install packages. See [tracker.md](tracker.md) for the data model |
| `jobsearch/migrations/` | Numbered SQL migrations for the tracker database |
| `templates/workspace/` | Files `jobsearch init` writes into a workspace: `jobsearch.toml`, the managed `CLAUDE.md` section and `.gitignore` block, and starter `profile/` files ([profile.md](profile.md)) |
| `templates/resume/` | The print stylesheet `jobsearch render-resume` uses |
| `examples/resume-bank.toml` | A fictional candidate's bank of approved bullets ([resumes.md](resumes.md)) |
| `guides/` | Reference the agents read, such as the showing-value guide |
| `scripts/` | Repository tooling: the commit message check, the eval builder, the filter evaluation and the seed list check |
| `tests/` | pytest suite. Recorded fixtures, no network |
| `evals/` | `claude plugin eval` cases |
| `examples/candidate/` | A fictional candidate's workspace, used by the evals |
| `examples/executive/` | A fictional executive's workspace, to try the plugin with |

`agents/` holds only agent files, because the plugin loader reads every Markdown file there as an agent.
