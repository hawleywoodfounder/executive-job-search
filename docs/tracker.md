# The tracker

The tracker is a SQLite file, `jobsearch.db`, in your workspace. The `jobsearch` CLI is its only writer, so every change passes the same checks and lands in the history.

## Roles and postings

A **role** is a job at a company. A **posting** is one place the role was seen: a job board, a LinkedIn link, an import or a manual entry.

The same job often shows up in several places, and treating each one as a new job would offer you roles you've already applied to. So a new posting is matched to an existing role when it has:

1. the same source and ID as a posting seen before,
2. the same normalized URL, without tracking parameters, `www.` or a trailing slash, or
3. the same company and normalized title, such as "Sr. Software Engineer" and "Senior Software Engineer".

## Applications, statuses and notes

Each role has at most one **application**. Its status moves along a path:

```
found -> approved -> applied -> screen -> interview -> offer
```

Moving forward can skip stages. An application can also close as `skipped`, `rejected`, `withdrawn` or `no_response`. Two closed statuses can reopen: `skipped` when you change your mind, and `no_response` when they reply after all. Any other move, such as going backward, is a correction and needs a note saying why.

`limits.applications_per_company` caps your open applications at one company, so you don't flood one employer. The cap is checked only when a role is approved, since that's where you decide. Recording what already happened, such as an application sent before you started tracking or a reply after `no_response`, is never refused.

The **events** table is the history. It holds two kinds of event:

- A **status event** moves an application to a new status. A database trigger updates `applications.status` from it, so the status always matches the history.
- A **note** records something that happened along the way, such as a recruiter's call. It never changes a status.

Events are append-only. A mistake is fixed by recording a new event, not by editing an old one. `jobsearch doctor` reports any application whose status doesn't match its latest status event.

## Details and fields of your own

`jobsearch set <id> field=value` changes an application's details: its fit, title, location, workplace and pay. Two more record how the application went out, so `jobsearch status` can compare what gets replies:

- `channel`: how it was sent. One of `company_form` (the company's own form or job board), `direct_email` (an email to someone at the company), `hn_email` (an email to a poster in Hacker News' "Who is hiring?" thread), `agency_inbound` (an agency recruiter who reached out first), `referral`, `linkedin_easy_apply` and `other`. Spellings such as `Direct Email` or `direct-email` are stored as `direct_email`; anything else is refused.
- `resume`: the version of the base resume, `profile/resume.md`, that the application's resume was tailored from. `jobsearch resume-version` names it from a hash of the file's content, such as `base-1a2b3c4d`, so it changes only when the resume does. Any other label, such as `base-2026-11-30`, works too.

`jobsearch status` counts sent applications by channel and by resume version: how many were sent, how many reached a screen or later at any point in their history, how many were rejected and how many are still waiting for a reply. An application counts as sent once it reaches `applied` or a later stage, or closes as `rejected` or `no_response`.

Any other lowercase name, such as `referrer`, is a field of your own. Channel, resume and your own fields are stored in the `application_fields` table, so a channel or resume recorded as a field of your own before they were built in still counts. `jobsearch list --json` shows `channel` and `resume` with each application, and your own fields under `fields`. An empty value clears a field, and every change is written to the history as a note.

## Pasted postings

`jobsearch paste <file> --company <name> --title <title>` tracks a role from posting text, with or without `--url`. It looks for a duplicate first, by the text itself, the link, and the company and title. A certain duplicate is never added. A similar title at the same company stops it until you pass `--separate`. `--check` only looks.

## Grades

`jobsearch grade` records a letter from A- to D with a one-line reason, the pay, whether the level is right, and the resulting call. The CLI decides two things, so they're the same every time:

- **The cap.** A role whose base pay tops out under `search.pay_floor` can't grade above `grading.below_floor_cap`. On-target earnings are judged on their base part.
- **Build or skip.** Build at `grading.build_at` or better, or down to `grading.exception_at` with a referral or a location near home. A category that hit the stop-loss rule is always a skip.

`jobsearch rates` shows reply rates by category, grade and resume version. A category with `stop_loss.rejections` rejections and no screens is stopped. The older `fit` ratings (strong, good, stretch) stay as history.

## Interviews and claims made out loud

`jobsearch interview` records interviews, objections and what you claimed in each. Every claim is stored with who heard it and a verdict: `match`, `mismatch` or `unsupported`. An agent proposes the verdict, and the CLI can only make it worse: wording from "Not to claim" is always a mismatch, and a number the profile doesn't have is never a match. The ledger is append-only. `jobsearch spoken` lists it, mismatches first.

## People

`jobsearch people` tracks recruiters, referrals and warm outreach, apart from applications. A person written to counts once toward `goals.outreaches`, and each recruiter call counts toward `goals.recruiter_calls`. `jobsearch goals` shows every target.

## Loading your own tracker

`jobsearch import-tracker <file>` reads a JSON snapshot of a tracker you keep elsewhere, and shows what would change. `--apply` makes the changes. Your tracker wins any disagreement, and each correction is written to the history. A row whose company is tracked under another title is asked about: answer with `--same ROW=ID` or `--separate ROW`.

## The live tracker

When your tracker is a spreadsheet Claude can read and edit through a connector, fill in `[tracker]` in `jobsearch.toml`, and `/jobsearch:tracker` keeps it and the database the same.

The main sheet has one row per application under these headings, in any order: Company, Role, Status, Date applied, Next step, Contact, Pay, Fit, Resume file, Notes, Response, Pay low ($K), Pay high ($K), Grade points. Status is Resume ready, Applying, Applied, Recruiter screen, Interviewing, Offer, Rejected or Not applying. Response is a formula of yours. A row that starts with TOTALS ends the list. Each category can have a sheet of its own, where every row is `=ARRAYFORMULA(Applications!A5:N5)` for the row it shows.

How a change travels, since the CLI can't reach the spreadsheet:

1. A command records it in the database. `jobsearch sync` prints one update with the exact edits. New rows go below a row of the same kind, so they take on its look and your totals cover them.
2. Claude sends the update, which lands whole or not at all.
3. Claude reads the sheet again, and `jobsearch audit` compares every row. Zero mismatches is the only pass.

A hook saves each read word for word in `.cache/live-tracker/`. A read counts for five minutes, and none from before an edit counts.

Each side is also compared with what both said when they last agreed. A change only on the tracker is yours, so it's loaded. A change only in the database is written. When both changed, you're asked. While a change has been on one side for more than 15 minutes, no new status is recorded.

What doesn't match on purpose:

- Roles found and not decided on, and roles a search skipped without a grade or ruled out before you saw them (`jobsearch set-status <id> skipped --in-search`), stay in the database. The audit counts them apart.
- "Withdrawn" and "no response" show as Applied, because a tracker has no word for them and they went out.
- Counts of outreaches and recruiter calls that you typed are kept as a starting point, and only ever raised.

`jobsearch scoreboard` shows your targets, pace, follow-ups due and the audit result, all counted from the sheet.

## A new tracker

`/jobsearch:setup` makes one for a user who has none. Claude makes a blank spreadsheet through its connector, and `jobsearch new-tracker` prints the updates that lay it out: Start Here, To Review, Questions and Daily Report first, then Applications and Funnel. It refuses a spreadsheet with anything in it, and a workspace that already has a tracker. A new one has no category sheets, so a role's category is kept in the database only.

**Start Here** shows each step of setting up and whose turn it is. It's worked out from what's in the workspace each time, as `jobsearch start` shows, and is never added to a tracker you made yourself.

With no connector, `jobsearch page` writes `tracker.html` to the workspace: the same steps, roles and applications, to look at. You decide in chat.

## Follow-ups

Recording an application as sent writes "Wait for response; follow up Jan 5" as its next step, `tracker.follow_up_days` business days later. The date in that text is the only place it's kept, so change it there. "Do not follow up" turns it off. `jobsearch follow-ups` lists what's due, and `jobsearch followed-up <id>` records one and sets the next.

## Deciding on the tracker

Set `tracker.desk` to true, and `/jobsearch:desk` adds its tabs to your tracker. Companies to Watch appears once you keep a list with `jobsearch watch`. Move them where you like, but keep their names and columns.

| Tab | You | Claude |
|---|---|---|
| To Review | Pick Apply, Skip or Ask me later | Adds graded roles with a link, pay, pros, cons and a category (the other sheet each will be on besides the main one), then builds the resume and fills in the form |
| Questions | Type an answer and pick Submit changes | Asks what only you know, and says what it did with the answer |
| Daily Report | Read it | Writes the scoreboard, news and what's waiting for you |
| Companies to Watch | Add a company below the last and pick Submit changes, or pick Remove this | Looks up its funding and job board, and notes the day it last read its openings |
| Fact Bank, Applied Rules | Edit a row, or add one below the last, and pick Submit changes. Remove this takes one out | Saves it to `profile/facts.md` or `profile/rules.md`, with the old file in `backups/` |

- A pick doesn't alert Claude. It's read the next time `/jobsearch:desk` runs.
- What you type without picking Submit changes stays as you left it and changes nothing.
- Fact Bank and Applied Rules are only added while nobody else can open the tracker. `jobsearch desk --private` says that's so, and `/jobsearch:desk` checks it each time.
- Picking Apply never submits. A sheet can't show who picked, so that still takes your own message.

`jobsearch review <id>` sets what a role's row says, `jobsearch ask` adds a question, and `jobsearch answered` records what an answer was used for.

## The daily run

`/jobsearch:daily` checks your inbox, updates the tracker, drafts recruiter notes and asks what to submit. Set `daily.inbox` to your Gmail address, and stay signed in to it in the browser Claude uses. To run it every morning, ask Claude to schedule it.

`jobsearch recruiter-notes` picks who gets a note: every application sent in the last four days, then `daily.backlog_notes` older ones a day, best grades first. Each application gets one. `--drafted <id>` records that it's in your drafts. You send them all.

## The submit lock

With `apply.submit_lock` on, which is the default, an application can't be recorded as sent until your own message names it, such as "Submit the Initech one" or "I applied to Initech". The same goes for any later status, such as `rejected`, on an application that was never recorded as sent. A message counts for 12 hours and once per application. Pasted text, questions and sentences such as "don't submit" or "submit when" don't count. Neither does the text of a scheduled task, and Claude can't start or message a session with words that would count.

In the browser, the plugin's hooks block clicks, Enter, Space and page scripts on application forms until a message written after the form was opened names it. They recognize the main application systems and any page registered with `jobsearch form <id> --url <address>`. Several forms can be open at once, and each needs its own name.

What it can't do:

- It needs the plugin's hooks to be on. With hooks disabled in Claude Code, recording stays locked but nothing guards the browser.
- A company's own site is guarded only once its form is registered.
- A space inside typed text could press a button that has the focus.
- It covers this plugin. Another tool that applies to jobs, such as a job site's connector, has its own rules.
- It stops mistakes and shortcuts. It isn't a defense against a program that sets out to edit its files.

## Dates

Columns ending in `_at` are UTC timestamps the CLI records. Columns ending in `_on` are local calendar dates: the day something happened, as you would say it. `jobsearch status` counts business days between `_on` dates to find applications that have gone quiet.

## Schema changes

Migrations live in `jobsearch/migrations/` as numbered SQL files. The CLI applies any pending ones when it opens the database, each in its own transaction, and backs up the database to `backups/` first. A migration that has shipped is never edited. Add a new one instead.

Fixed lists of values, such as statuses and job boards, are checked in Python (`jobsearch/model.py`) instead of SQL, so adding a value doesn't need a table rebuild.
