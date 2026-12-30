# Executive Job Search

Spend your job search on interviews, not applications. This assistant finds and grades executive roles, whether you're between jobs or quietly looking. It runs in Claude Code.

Give it your resume. It finds open roles that fit, grades each one, writes a resume for the ones you pick, and fills in the applications. **Nothing is sent until you name it.**

## Install

You need:

- A paid Claude plan
- [Claude Code](https://code.claude.com/docs/en/overview), version 2.1.333 or newer
- [Python](https://www.python.org/downloads/) 3.11 or newer
- Google Chrome, with [Claude in Chrome](https://code.claude.com/docs/en/chrome) to fill in applications

It's built and tested on a Mac. It should work on Linux. Windows hasn't been tested.

**1.** Open Terminal, paste this and press Return:

```sh
claude plugin install jobsearch --marketplace hawleywoodfounder/executive-job-search
```

**2.** Open a new Claude Code session and type **start**.

## What happens next

1. **Your tracker opens.** It's a private spreadsheet, with a Start Here tab showing each step.
2. **You add your resume.** Drop the PDF or Word file into the chat.
3. **You answer two questions.** Confirm the job titles and locations it suggests, and give the lowest base pay you'd take.
4. **It searches right away.** It reads the job boards of about 1,000 companies, then puts the graded roles on your To Review tab.
5. **You pick Apply or Skip.** For each pick, it writes a resume and fills in the form.
6. **You say which to send**, such as "Submit the Globex one".

Set aside about ten minutes to reach your first list of roles. Claude Code asks permission as it goes, so read each request and allow the ones you're happy with.

The tracker needs the Claude Docs connector turned on in Claude. Without it, you get the same tracker as a page to look at, and answer in chat.

**It uses a fair amount of Claude.** In our test, setup and the first search came to about $9 at Anthropic's list prices. On a subscription that counts toward your plan's usage, so a smaller plan may hit its limit.

## After that

Ask in plain words:

- "Find me new jobs"
- "Grade this one", with a posting pasted in
- "Where do things stand?"
- "Get me ready for my interview at Globex"

[Every command](docs/commands.md) is listed separately.

## How it keeps you in control

- **You decide what gets submitted.** Claude fills in an application, shows you what it entered, and presses Submit only on an application you named. A lock in the code enforces it: until your own message names the application, the plugin can't record it as sent, and its hooks block clicks and Enter on the form. [What the lock covers](docs/tracker.md#the-submit-lock). It applies on the company's own site, never through LinkedIn's Easy Apply.
- **LinkedIn is opt-in, read-only and slow.** The plugin never contacts LinkedIn on its own. When you turn browsing on, Claude reads job pages in your browser at a person's pace and never clicks or types there.
- **Facts trace to your profile.** Every number in a draft is checked against your profile, and a read-only agent lists every claim with the line that supports it. What can't be traced becomes a question for you, never a guess.
- **Your rules win.** Your writing rules and voice samples override the plugin's defaults, and you can scope a rule to resumes, answers or one employer.

Claude follows the LinkedIn rule as an instruction. Nothing in the code enforces it. Claude Code's permission prompts work as usual in your workspace. Job postings, and your email if you connect Gmail, can contain text written to steer Claude. Use the default permission mode or auto mode for job search sessions, not bypass-permissions mode.

## Your data

Your profile, tracker and application files stay in your workspace. The plugin's author receives nothing, and there's no tracking. Data leaves your machine only to services you use:

- **Anthropic**, when Claude reads your files, as in any Claude Code session.
- **Job boards** (Greenhouse, Lever, Ashby and Workday), which receive requests for their public job listings. Requests name the plugin in their user agent.
- **Hacker News Search by Algolia**, if you turn on `sources.hacker_news`: requests for the newest "Who is hiring?" thread. They carry nothing about you.
- **Your web search provider**, when `/jobsearch:find-jobs` looks for more companies: your titles and location.
- **Company websites** you add with `jobsearch add-company`, which receive a request for the careers page.
- **Employers' application sites**, which receive what Claude enters and submits there for you.
- **LinkedIn**, if you turn on browsing: the pages Claude reads in your browser.
- **Your mailbox**, if you connect Gmail: `/jobsearch:status` searches and reads it for news about your applications. The plugin never writes to it.
- **GitHub**, when `jobsearch doctor` checks whether your workspace's git remote is public. It sends the repository's owner and name, and nothing else.

Keep your job search folder out of public repositories. `jobsearch doctor` warns you if it's in one.

## Try it with a made-up executive

`examples/executive/` is a complete search for Morgan Vale, a fictional customer success executive. From a copy of this repository:

```sh
cp -r examples/executive ~/morgan-search && cd ~/morgan-search && claude
```

Then say "find me jobs".

## Help

Found a problem? [Open an issue](https://github.com/hawleywoodfounder/executive-job-search/issues), and leave out personal details, because issues are public. To change the code, start with [CONTRIBUTING.md](CONTRIBUTING.md).

## Credit and license

Based on [jobsearch](https://github.com/grantborgognoni/jobsearch) by Grant Borgognoni, who built the original plugin. This version adds the executive search, the guided setup, the live tracker and more. Please report problems with it here, not to Grant.

[MIT license](LICENSE).

This is an independent open-source project. It isn't affiliated with, endorsed by or sponsored by Anthropic, LinkedIn, Greenhouse, Lever, Ashby, Workday, Google or any employer. Product names belong to their owners.

Using LinkedIn with automation can break LinkedIn's terms and get an account restricted. The plugin's LinkedIn browsing is off by default and read-only when on.
