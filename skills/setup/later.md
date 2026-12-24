# What setup leaves for later

Setup asks for a resume, targets and a pay floor. Everything else has a default. Bring each of these up when it matters, one at a time, and save the answer with `jobsearch prefs-set <key> '<JSON value>'`. If the user asks to go through them all, do.

## At the first application

- **Filling in forms** (`apply.form_filling`, on). Claude enters the approved resume and answers in the user's own browser, shows what it entered, and presses Submit only when they name that application. It needs Claude in Chrome. Without it, or if they say no, they get the resume and answers to enter themselves.
- **Agreement boxes** (`apply.tick_agreements`, off). Arbitration, background checks and marketing opt-ins are left for the user. Plain "I have read this" boxes are ticked.
- **Where finished resumes go** (`resumes.folder` and `resumes.file_prefix`).
- **Standard answers**, such as work authorization, start date and pay expectations, go in `profile/answers.md`.

## After the first applications go out

- **Replies.** `/jobsearch:status` reads employers' emails with the Gmail connector. For a morning run, save their Gmail address as `daily.inbox` and offer a scheduled task whose prompt only says to run `/jobsearch:daily` from their workspace.
- **Goals**, if they have any: `goals.applications`, `goals.first_conversations`, `goals.interviews`, `goals.offers`, `goals.outreaches`, `goals.recruiter_calls` and the date in `goals.by`.

## When they ask for more roles

- **More companies.** The search covers about 1,000 companies, mostly in technology, health and finance. For another industry, offer to add the employers they name. `jobsearch add-company <url>` adds one, and `jobsearch watch '<company>'` keeps a list that's searched first.
- **LinkedIn** (`linkedin.browsing`, off). Only when the user brings it up. Claude reads job searches there in their browser, slowly, and never clicks or types. LinkedIn's terms prohibit automated access and it can restrict accounts it believes are automated: say so before turning it on.
- **Hacker News** (`sources.hacker_news`, off), for startups.

## If they already keep a tracker

- **To load it once:** write its rows to a JSON file, show what `jobsearch import-tracker <file>` would change, and add `--apply` once they agree.
- **To keep using it instead of the new one:** do this in place of making one. It has to be a spreadsheet the connector can edit, with the column headings the tracker docs list. Save `tracker.link`, `tracker.document`, `tracker.applications`, `tracker.tabs`, `tracker.funnel` and the count cells, and `tracker.node` last. Then `/jobsearch:tracker` compares the two, and theirs wins. Nothing about its layout changes.

## Keeping it safe

The workspace holds personal data. If the user wants a backup, suggest a private git repository, never a public one. `jobsearch doctor` warns when its remote is public.
