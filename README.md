# job-hunter

A self-hosted job search run by Claude agents: they collect postings, drop the
ones that clearly don't fit, grade the rest against your experience and
preferences, and learn from your reactions.

## Why

When I started searching for a better job to fulfill my capabilities, the
thought of going through hundreds of job postings, scanning whether they are at
least minimally interesting and going through their requirements demotivated me
a lot. Then I remembered that in the age of AI, that shouldn't be the job of
humans anymore. So I built this mini app for myself, and I'm happy to share it
with anyone.

It is optimized for LinkedIn and also works with Profession.hu (a Hungarian job
board). Adding another source should be pretty straightforward with Playwright.
I know this is web scraping, but until LinkedIn and other providers make their
websites accessible to agents, this will be the way.

> [!NOTE]
> **A note to LinkedIn.** This is a personal job search tool. It reads a few
> postings an hour, one page at a time, waits 35–45 seconds between pages,
> and stops as soon as the site refuses it. It never applies, messages or
> connects. Job searching is work an agent can do well, and people are
> already handing it to agents. We'd like LinkedIn to offer an official,
> agent-friendly way to do it (an API, or a documented way for a person's
> agent to read postings). We would switch to it right away.
>
> **A gentle warning to users.** Until then, this may go against LinkedIn's
> terms of use, and LinkedIn may restrict your account. The slow pacing and
> the stop on refusal lower that risk but do not remove it. Searches are
> logged out unless you choose otherwise. If you sign in, a run also opens
> your saved and recommended jobs with your account. Please decide for
> yourself, and go easy on the site.

## How it works

```mermaid
flowchart LR
    F[Your reactions] --> P[Profiler proposes<br/>preference changes]
    P --> R{You review}
    R --> S[Scouts search<br/>the sites]
    S --> G[Gate drops<br/>clear misfits]
    G --> C[Company research]
    C --> Gr[Grader scores 1-10]
    Gr --> W[Ranked list] --> F
```

- **Ranked jobs** with a fit score, the reason, the risks and what is unknown
  (salary, remote policy).
- **Feedback:** mark a job *applied*, *interesting* or *not interested*, with a
  short reason.
- **Reviewed learning:** your preferences change only through a changelog you
  accept, reject or comment on, or by your own edits.
- **Company facts:** size, revenue, funding, layoffs, ratings and share price,
  each figure with its source.
- **Duplicates** across sites and reposts are merged. A job board's or recruiter's
  copy is linked to the employer's own ad, and the card shows who you would work for.

## Setup

You need Linux. On Windows, use WSL2 with Ubuntu
([Microsoft's installation guide](https://learn.microsoft.com/windows/wsl/install)).
Also install:

- [uv](https://docs.astral.sh/uv/getting-started/installation/)
- [Claude Code](https://code.claude.com/docs/en/setup), signed in (run `claude`
  once). The agents are built on the Claude Agent SDK and use that login, so no
  API key is needed. Runs count against your plan's usage limits.
- Google Chrome (the last command below installs it)

```bash
git clone https://github.com/mistvan42/job-hunter.git
cd job-hunter
uv sync
uv run playwright install --with-deps chrome
```

Then start the app and open <http://localhost:8766>:

```bash
uv run job-hunter serve
```

The app shows what is still missing: a Claude sign-in or Chrome, where you are
looking (city and country), your experience and what you want next. **Run** is
enabled once that is done. You can drop your resume, cover letter or other PDF or
text files on the setup page: Claude fills the fields from them for you to edit
(scanned PDFs have no text to read). What you save is stored under `private/`, which git
ignores; [profile/](profile/) holds made-up examples.

> [!NOTE]
> Only Hungary has been tried against the real sites. Elsewhere LinkedIn is the
> only source, its pages may not be fully read if they come in another language,
> and company figures are likely thinner.

The app has no password, so it listens on your own machine only.
`--host 0.0.0.0` opens it to your network; do that only on a network you trust.

## Signing in (optional)

Click **Sign in** in the Sites pane. A normal Chrome window opens: sign in
(Google, Apple or password) and close it. A second window then checks the
sign-in and closes by itself. The session is saved under `data/`, which git
ignores. Agents never see your password or session, and have no tool to apply,
message or connect.

## Run settings

**Run** first proposes preference changes from your new feedback, then
searches. **Run with current profile** skips the proposal. Both ask for:

| Setting | What it controls |
|---|---|
| Sources | Which sites are searched |
| New jobs | How many new postings may be opened per site (at most 100) |
| Search signed in | Search LinkedIn with your account instead of logged out |
| Stop after a rise of | How much of Claude's five-hour usage limit the searching may add |
| Never above | The usage level at which searching stops |

Pages load 35-45 seconds apart, so a large run takes hours. A site that blocks
the app is paused for 12 hours, longer if it happens again.

## Commands

```bash
uv run job-hunter status           # jobs, paused sites, last run
uv run job-hunter run --pages 10   # one run without review
uv run job-hunter login linkedin   # sign in from the terminal
uv run pytest                      # offline tests
```

## Adding a source

Write `src/job_hunter/utils/<site>_utils.py` with the same functions as the
existing ones (URLs, parsers, block and sign-in checks) including which
locations it serves, and register it in `crawler.SITES`. Some places still name the two sites (pacing and page limits,
the scout's site help, the web app's labels), so add yours there too.

## More

[STRUCTURE.md](STRUCTURE.md) explains the code layout and design choices.
[CLAUDE.md](CLAUDE.md) says where to change what and holds the account safety
rules; Claude Code reads it when you work on the project. Notes on each site
are in [docs/sites.md](docs/sites.md).

## License

[MIT](LICENSE)
