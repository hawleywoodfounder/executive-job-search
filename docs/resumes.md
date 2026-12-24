# Resumes built from a bank

By default a resume is one page, written from `profile/resume.md`. If you keep a set of bullets you've already approved, you can build two-column resumes from those instead, as a Word file and a matching PDF.

Three things make that work:

1. `profile/resume-bank.toml` holds what stays the same: your name, jobs, dates, and every approved bullet under a short key. Start from [the example](../examples/resume-bank.toml).
2. `resume-plan.toml`, in each application's folder, picks from the bank and adds a headline, a summary and skills.
3. The `[resumes]` settings in `jobsearch.toml` say where finished resumes go and how they're named.

## The bank

| Field | Meaning |
|---|---|
| `name`, `contact` | The top of page one |
| `education` | Lines, the degree first |
| `pages` | The exact number of pages the PDF must have (2) |
| `page_one_jobs` | How many jobs go on page one (2) |
| `headline_max` | The longest headline, in characters (95) |
| `required` | Bullets every resume carries, as `"<job>.<key>"` |
| `font`, `accent`, `muted` | The font (Calibri) and two colors, such as `1F3A5F` |
| `[[jobs]]` | `id`, `title`, `company`, `dates`, an `about` line, the `default` bullets, and all of them under `[jobs.bullets]` |
| `[[panels]]` | Boxes beside page two: a `title` and `items` as `["Name", "detail"]` pairs |

`**Bold**` works in bullets and in the summary. `jobsearch resume-bank` lists the bullets by key.

## The plan

```toml
headline = "Director of Customer Success | Retention and Billing"
summary = "Customer success leader in billing software."
professional_skills = ["Retention", "Team Leadership"]
technical_skills = ["Salesforce"]
# Optional: shorter names for the file, and how many jobs fit page one.
file_role = "Director_CS"
page_one_jobs = 1

# Only for jobs that shouldn't use their default bullets.
[bullets]
globex = ["churn", "dashboard", "invoices"]

# New wording, under keys the bank doesn't have.
[wording.globex]
invoices = "Rebuilt invoicing for utilities."
```

## Building and filing

`jobsearch build-resume <id>` makes a draft in the application's folder. It stops when:

- a number doesn't trace to your profile, or your "Not to claim" list rules a phrase out
- a required bullet is missing, or the headline is too long
- the Word file doesn't hold every line, or the PDF isn't exactly `pages` pages
- the file name is over `resumes.name_max` characters

It prints the wording that isn't from your bank, so the claim tracer can check it, and writes the whole text to `resume-text.md`.

`jobsearch file-resume <id> --traced` then saves both files to `<resumes.folder>/<month>/`, such as `12.2026`, for the month the resume was built. The month's folder is created when needed. The folder above it never is: if it's missing, the command says so.

When the application is recorded as `applied` in a later month, a copy goes in that month's folder too. A resume that was built but never filed blocks that step, unless `--other-resume` says a different one was sent.

A file that's already in your resumes folder is never replaced. If the name is taken by a different file, nothing is written and Claude asks you.

The PDF is printed by Chrome, Chromium, Edge or Brave, from a page with the Word file's measurements. On a Mac with Microsoft Word it uses Word's copy of Calibri. Without Calibri it uses Carlito, which has the same widths, or Arial, which doesn't.
