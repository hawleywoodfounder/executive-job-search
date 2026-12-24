# Commands

You never have to type these. Asking in plain words works too, such as "find me jobs" or "where do things stand?"

| Command | What happens |
|---|---|
| `/jobsearch:setup` | Starts from nothing: makes your private tracker, takes your resume, suggests titles and locations from it, asks your pay floor, and searches right away. Saying "start" does the same |
| `/jobsearch:find-jobs` | Searches the Greenhouse, Lever and Ashby boards of about 1,000 companies, mostly in technology, health and finance, plus any company you add on those boards or Workday, and finds more on the web when results run thin. Can also read Hacker News' monthly "Who is hiring?" thread, if you turn it on. Filters by title, location and pay, and grades each new role from A- to D with a one-line reason |
| `/jobsearch:grade` | Turns a posting you paste, with or without a link, into a tracked role: a duplicate check, a letter grade, pay (posted or a labeled estimate), a level check, and build or skip |
| `/jobsearch:apply` | Tailors a resume to the role, one page or [two columns from your own approved bullets](resumes.md), and answers the posting's questions, with every fact checked against your profile. Then fills in the company's application form in your browser, shows you what it entered, and submits it when you say so |
| `/jobsearch:status` | Shows where every application stands, what needs you next, what's gone quiet, and which ways of applying and resume versions led to screens. Reads employers' replies in Gmail, if you connect it, and records news you tell it ("I got a screen at Initech") |
| `/jobsearch:interview` | Writes prep sheets, grades a transcript, drafts thank-you notes, keeps each company's objections, and logs every claim you made out loud against your profile |
| `/jobsearch:people` | Tracks recruiters, referrals and warm outreach, with who's due a follow-up |
| `/jobsearch:tracker` | Shows your scoreboard, and keeps your own tracker spreadsheet and the database the same, checked row by row |
| `/jobsearch:daily` | The morning run: checks Gmail for replies, updates the tracker, drafts recruiter notes, shows the scoreboard and asks which applications to submit |
| `/jobsearch:desk` | Works from tabs on your tracker, where you pick roles, answer questions, and edit your facts and rules |
| `/jobsearch:linkedin` | Moves a pasted LinkedIn job link onto the company's own board. With browsing turned on, reads LinkedIn job searches and your applied list in your own browser, read-only |

## A session

```
> /jobsearch:setup
  Makes your tracker, takes your resume, suggests titles and locations from it,
  asks your pay floor, then runs a first search.
> /jobsearch:find-jobs
  Build
  | Initech | Senior Software Engineer, Payments | B+ | $170K-$195K (posted)   | Remote US | 2 days ago |
  | Globex  | Backend Engineer, Billing          | B  | $160K-$180K (estimate) | Columbus  | 5 days ago |
  ...
> Approve the Initech and Globex roles.
  Approved. Next: /jobsearch:apply 2 (Initech) or /jobsearch:apply 3 (Globex).
> /jobsearch:apply 2
  Resume: applications/2-initech-.../resume.pdf (one page). Changes: led with the
  payments work, cut the internal tools bullet. 6 questions answered, 1 left for you.
> Looks good. Fill it in.
  Filled 14 fields and uploaded the resume. Ticked the privacy notice. Left the
  veteran status question for you.
> Submit the Initech one.
  Submitted. Recorded application 2 as applied.
```
