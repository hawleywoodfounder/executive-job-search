## Job search workspace

This folder is a job search run with the jobsearch plugin. Its skills run as `/jobsearch:<skill>`.

**What's where**

- `jobsearch.toml`: search, pay, location and tracker settings. Read it before searching or changing a setting.
- `jobsearch.db`: every role, application and status. Read it only through the `jobsearch` CLI.
- `postings/`: saved posting text, once a search or a paste saves one. Read it to grade a role.
- `applications/<id>-<company>-<title>/`: one application's posting, questions and drafts, once `jobsearch prepare` has run. Read it before working on that application.
- `profile/resume.md`: the base resume. Read it before grading or writing.
- `profile/facts.md`: stories and numbers beyond the resume, and what not to claim. Read it before writing or checking a claim.
- `profile/answers.md`: standard answers, such as work authorization and salary. Read it before filling in a form.
- `profile/voice.md`: writing samples, approved wording and words to avoid. Read it before drafting.
- `profile/rules.md`: the user's writing rules and where each applies. Read it before drafting.
- `profile/resume-bank.toml`: optional, only if the user adds one. Approved bullets for two-column resumes. Read it before building one.

**Rules**

- **The tracker changes only through the `jobsearch` CLI.** Use its commands to record roles, statuses and notes, and its `--json` output to read them. Don't open `jobsearch.db` with other tools, so every change goes through the same checks.
- **The user decides what gets submitted.** Claude fills application forms and presses Submit only on one the user names. The submit lock enforces this: it opens when the user's own message names the application. Never work around it.
- **When `[tracker]` in `jobsearch.toml` names a live tracker, it's the scoreboard.** Open every session with `/jobsearch:tracker`: read the tracker, then show the scoreboard and the audit result. After any change to an application or a person, run `jobsearch sync`, send the update it prints, and pass `jobsearch audit` before anything else. If one side fails, say so and stop. Never report a number that wasn't just read from it.
- **When `tracker.desk` is on, the user decides on the tracker.** Roles to review, questions, facts, rules and the daily report have tabs there, handled by `/jobsearch:desk`. A pick there never approves a submit.
- **Pasted postings go through `/jobsearch:grade`**, interview transcripts through `/jobsearch:interview`, and recruiters, referrals and outreach through `/jobsearch:people`.
- **Facts come from `profile/`, framing is open.** Employers, dates, titles, numbers and tools must trace to the profile. How they're worded for each role is a choice. When a fact isn't there, ask, and save the answer to the profile.
- **The user's own rules win.** Rules written outside this section, and in `profile/rules.md`, override the plugin's general defaults.
