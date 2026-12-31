# Structure

Claude agents find and grade jobs; the user reacts in a web app; a profiler
turns the reactions into reviewed changes to the preferences. State lives in
markdown and JSON files (table under Files).

```
job-hunter/
├── CLAUDE.md                  # guide for working on the code: where to change what, safety rules
├── README.md                  # introduction, setup, use
├── docs/sites.md              # what each job site does and how the app reads it
├── .github/workflows/         # tests on a clean machine at every push
├── private/location.json      # city and country to search in (gitignored)
├── private/base.md            # the base: the user's experience (fixed, gitignored)
├── profile/alice.md           # a made-up base to copy into private/base.md
├── profile/alice_preferences.md # made-up preferences to copy into private/preferences.md
├── private/preferences.md     # insights [P1]…, changed only by applied proposals or the user (gitignored)
├── data/                      # jobs/, companies/, proposals/, runs/, guest/, sessions/ (secret), feedback.json, site_state.json, profile-log.md
├── src/job_hunter/
│   ├── cli.py                 # job-hunter serve | run | companies | login | status
│   ├── first_run.py           # what a new user still has to provide (Claude sign-in, Chrome, location, profile), drafting it from their documents, saving it
│   ├── server.py              # FastAPI: jobs, companies, feedback, proposals + review, runs, sites
│   ├── runner.py              # one run: proposal → wait for review → scouts → dedupe → companies → grade → report
│   ├── agents.py              # Agent SDK calls: profiler, reviser, scout (with paced tools), gate (Haiku), grader, company researcher, setup drafter; five-hour usage
│   ├── crawler.py             # paced Chrome access, retries and block handling, page budgets, sign-in flow (`sign_in`: plain Chrome + `import_session`, whose check window shows a notice that it closes by itself)
│   ├── prompts/               # profiler.md, scout.md, gate.md, grader.md, company.md, setup_draft.md
│   ├── static/index.html      # the web app (vanilla JS, one file): Jobs, Profile, Runs views + a Sites pane on the left (status and sign-in only; the sources are chosen in the Run dialog)
│   └── utils/
│       ├── document_utils.py  # the text of the user's PDF or text files
│       ├── location_utils.py  # Location (city, country): the search area, checked against an offline place list
│       ├── store_utils.py     # JSON files, duplicates (match_key), company_key, feedback, proposals, runs
│       ├── company_utils.py   # revenue per employee (group / Hungarian entity) with its basis; one-line brief for the grader
│       ├── stock_utils.py     # one year of weekly closes from Yahoo Finance's chart endpoint
│       ├── profile_utils.py   # parse / render preferences.md, apply proposal entries, `edit` (the user's direct changes), sections for the gate
│       ├── yield_utils.py     # what each search query brought: opened, kept, avg fit, reactions
│       ├── parsing_utils.py   # HTML → readable text
│       ├── linkedin_utils.py  # LinkedIn URLs, parsers, block and signed-in checks
│       └── profession_utils.py# Profession.hu URLs, parsers (JSON-LD), block and signed-in checks
└── tests/                     # offline: parsers on saved pages, safety rules, run flow, API
    ├── fixtures/              # public pages saved on 2026-11-26, cut to the nodes the parsers read
    └── trim_fixtures.py       # private/fixtures/ (full pages, gitignored) → fixtures/
```

## How a run flows

```mermaid
flowchart LR
    F[(feedback.json)] --> P[profiler<br/>agents.propose]
    P --> PR[(proposals/n.json)]
    PR --> W[web app review<br/>accept / reject / comment]
    W -->|comments| RV[reviser<br/>agents.revise] --> PR
    W -->|Apply| PF[(preferences.md)]
    PF --> S1[scout: LinkedIn]
    PF --> S2[scout: Profession.hu]
    YT[(query yields<br/>yield_utils)] --> S1 & S2
    S1 & S2 -->|search / open_jobs tools| C[crawler.Crawler<br/>one page at a time, pacing, stops, budgets]
    C --> J[(jobs/*.json<br/>found_by, screen)]
    C -->|opened job| GT[gate<br/>Haiku keep / drop]
    GT --> J
    YT --> P
    U[five-hour usage] -.->|scouts 60%, grader / companies 85%| S1 & S2
    J --> D[mark_duplicates] --> CO[company researcher<br/>web search, once per employer]
    CO --> CJ[(companies/*.json)] --> G[grader<br/>batches of 6] --> J
    Y[Yahoo chart API<br/>weekly] --> CJ
    J --> W2[web app: ranked jobs] --> F
```

`runner.Run.execute` runs the steps; it waits on an `asyncio.Event` while
the proposal is open. The server resumes it on Apply, Dismiss or "continue
without changes". One run at a time; the server keeps it in `active`. **Stop run** (`POST /api/runs/stop`) cancels the task; `execute` catches the `CancelledError`, sets status `stopped` and re-raises. Jobs saved so far stay.

**Run options** (`runner.SETTINGS` defaults, `data/run_settings.json`): clicking Run or
Run with current profile opens a dialog with the sources to search, new jobs per site
(capped at `runner.PAGES`, the safe maximum stays in code) and the token limit
(`scout_rise` / `scout_cap`, percent of the five-hour usage). `POST /api/runs` saves them and the
dialog shows them next time. The CLI keeps the defaults.

## Setup and location

The server starts on an empty clone. `first_run.missing_setup` lists what is
missing; the web app shows it in a Setup view, and runs and profiler calls are
refused until the list is empty (the CLI prints the same list). The view writes
the experience and preferences files only when they don't exist: what the user
has written is never overwritten.

**Filling the form from documents.** The user can drop PDF or text files on
the setup view. The server turns them into text at once (so a bad file is
refused with its name), then a background task asks an agent to write the
form's fields from all files uploaded so far and what the form holds; the view
lists the files, polls, and replaces the fields. Redrafting from everything lets
overlapping documents merge, where appending one draft after another repeated
them. The fields are locked while the agent works, so no typing is overwritten. The draft only fills
the form: nothing is written until the user saves, so the experience file stays
theirs. Positive: PDFs and text files reach the agent the same way, the reading
is testable offline, and the agent copes with jumbled layouts. Negative: scanned
PDFs have no text and are refused, and an upload can't be taken back short of a
restart. A point the user deleted can return with the next upload. The files are
not stored: their text and the draft live in the server's memory until the setup
is saved.

The location is one stored value, passed into the crawler, the scout and the
company researcher. Each site says which locations it serves
(`crawler.sites_for`), so Profession.hu appears only for Hungary. Positive: no
country is built into the run. Negative: only Hungary has been tried against the
real sites.

A typed location is checked once, when it is saved: the country must be a known
one, and the city, if given, must exist in it. The list is offline
(`geonamescache`), so the city is sent to no lookup service. Negative: a large
dependency, and very small places or regions are refused (leave the city empty
to search the whole country).

The server listens on localhost unless `--host` says otherwise: it has no
password and holds the user's experience.

## Why it's built this way

**Agents have no built-in tools** (`agents.ask`: `tools=[]`,
`setting_sources=[]`, `strict_mcp_config=True`). Everything an agent needs
goes into its prompt, and the scout's only tools are two in-process MCP
tools that call the crawler. So no agent can read `.env` files or sessions,
and no agent can browse faster than the crawler allows. Downside: prompts
are larger (the base and preferences go into each call), about $0.06 per
profiler or grader call.

**Pacing, retries and block handling are code, not instructions**
(`crawler.Crawler.load`, one try in `Crawler.attempt`). The user's accounts
are at risk if a site blocks us, so an explicit block stops the site for
12 hours and is never retried. A 429 is waited out first (1, 2, 4, 8, 16 min,
`RATE_LIMIT_WAITS_S`) and pauses the site only if it never lifts; any other error is retried
`RETRIES` (5) times and then costs only that page (`PageFailed`). Signed-in
pages are opened at most once a day and are switched off after a block.
`tests/test_crawler_safety.py` covers each rule with a fake browser.

| Error | Retried | Pause |
|---|---|---|
| 403, 999, block page | no | 12 h, doubling |
| 429 | after 1, 2, 4, 8, 16 min | 12 h, doubling, only if all retries are limited |
| connection error, other 4xx/5xx, load that never arrived, unreadable page | 5 times | none |
| slow page that arrived | not needed, it is read | none |

Positive: one network hiccup no longer costs half a day. Negative: a site that
is really down, or blocks in a way we don't recognise (say a 503), gets up to
6 requests per page until the page budget is gone; the pacing and the budgets
are what limit it. A block that looks like a false alarm can still be judged
from its recorded evidence and lifted.

**The Sites pane shows errors only for a blocked site** (red box: the error,
when, its evidence, until when; the API sends `error` only then). A healthy
site shows no old errors. Negative: after a pause ends, its reason is only in
the run log.

**Unpause** keeps `strikes`, so the next refusal pauses longer.

**Searches are logged out by default; signed-in search is a run option.**
Public search pages carry no account risk, and LinkedIn's guest pages give 60
cards per search and full job descriptions. The Run dialog's "Search signed
in" (`Crawler(signed_search=True)`) loads the search and job pages with the
saved session instead (`linkedin_utils.parse_signed_search` / `parse_signed_job`;
the signed-in page has generated class names, so the parsers rely on
`componentkey="job-card-component-ref-<id>"`, the "About the job" heading and
the text order). It has no daily page cap, is paced 35-45 s, and a refusal or an expired session switches
signed-in use off. After every good signed-in page the renewed cookies are
written back to `data/sessions/<site>.json`, so runs reuse the login without
credentials.

**Parsing happens in Python on saved HTML** (`linkedin_utils`,
`profession_utils`), so parsers are tested offline against
`tests/fixtures/` and fixed without loading a site again.

**Proposals are entries against insight ids** (`profile_utils.apply_entry`).
Each insight has a stable id (`P3`), so an entry can say exactly what it
rephrases, merges or drops, and code applies only the accepted ones. Free
rewriting of the file by an agent would make the review meaningless.
Downside: the profiler must name existing ids; entries that don't are
dropped with a log line.

**The review is split from the proposal** (`<n>.json` vs `<n>.review.json`):
the profiler and reviser write proposals, only the web app writes the user's
decisions, so an agent can never overwrite a decision.

**Grades carry the preferences version** they were made with
(`profile_utils.version()` = number of applied proposals + direct edits).
`Run.to_grade` re-grades jobs without feedback when the profile changed, so
the ranking follows the profile.

**The grader sees the preferences, not past reactions.** Reactions reach it
only as preferences the user reviewed (reactions → profiler → proposal), so
there is one statement of what they want. Example reactions in the prompt were
tested against leaving them out (2026-12-27: 30 jobs the user reacted to and 31
open ones, graded repeatedly): no measurable gain in accuracy, slightly less
consistent grades, mostly lower scores. Positive: a smaller prompt, and nothing
shapes grades unreviewed. Negative: a new reaction counts only after the next
proposal, scores run higher than the user's own, and the test was too small to
rule out a modest benefit.

**A mark made by Claude is not a reaction.** A Claude session can clear jobs off
the review queue for the user; such a mark hides the job but is kept from the
profiler, the liked / disliked counts of the queries and the prediction check
(`store_utils.load_user_reactions`). Otherwise the grader's own guesses would
come back as the user's taste. Reacting to the job in the web app replaces the
mark with the user's own.

**The employer is who you would work for, not who posted the ad.** Job
boards and recruiters post for others. The gate's Haiku call also names the
employer; `company` then holds it and `posted_by` the poster, so research,
grading and duplicates need no change. With a recruiter and no named client,
`company` is empty and nothing is researched. A name the ad doesn't contain
is a guess and counts as not named (`store_utils.employer_fields`). The
user's picks get the same question but are never screened. Positive: one
extra field, no extra call for scouted jobs (one per pick). Negative:
whatever reads the ad's own name (search cards) must read `posted_by`, and a
middleman the check misses still counts as the employer. A firm that places
its own people for an unnamed client counts as a middleman.

**Posting dates are worked out, not stored.** LinkedIn job pages give only an
age ("2 weeks ago"), which is wrong a day later. It is counted back from the
day the job was found (`store_utils.posted_date`), so the web app always shows
the current age with no page reloads. The date is only as exact as the site's
wording (a "month" counts as 30 days).

**Duplicates by company + title** (`store_utils.match_key`, accents and legal
suffixes removed): the same job on both sites, reposted, or posted by a
middleman keeps one card. Without a named employer the poster stands in, so
two recruiters' unnamed clients are not merged. The main card is chosen in
this order: the user reacted to it, not screened out, the employer's own ad,
found first; a better copy found later takes over, and the card links the
others. A screened-out copy never hides a kept one, since borderline verdicts
vary between runs. The crawler marks search cards that match a saved job as
known, comparing by poster, so a middleman's saved copy never stops the
employer's own ad from being opened. Downside: two different roles with the
same title at one company would merge.

**Company research is a separate agent with web tools only**
(`agents.research_company`, `runner.research_companies`). It is the only
agent that reaches the internet on its own, so its prompt holds nothing
but the employer's name, the city and the user's country: no profile, no posting text. It writes
one record per employer, `data/companies/<company_key>.json`, shared by
all that employer's jobs and redone after 180 days (`COMPANY_DAYS`), at
most 20 per run (`COMPANY_MAX`, ~$0.25 each). `store_utils.company_key`
drops legal suffixes and country words, so "Globex Kft." and
"Globex" share a record, and Profession.hu's 40-character cut
("…Korlátolt Fe") doesn't matter. Downside: two different companies with
the same core name would share a record.

**Every figure carries a basis** (`official` annual report, `registry`
filed accounts, `press`, `estimate`; `company_utils.BASES`), a year and
a source. Revenue per employee is computed in Python
(`company_utils.per_employee`), never by the agent, for the group and
for the local entity separately, takes the weaker basis of its two
figures and notes a year mismatch. The two levels mean different things:
for a foreign-owned local office the local figure mostly reflects what
the group pays it, so the web app shows both side by side with that
caveat, and the grader gets a one-line `company_utils.brief`.

**A first impression beside the figures.** The researcher also writes an
`introduction` (what the company does, for whom, and how it sees the
world) and up to three `quotes` copied word for word with their page. The
web app shows them above the facts in the company panel. Positive: a
human-readable picture before the numbers. Negative: the quotes are only
as good as the agent's copying, so each links to its source.
`job-hunter companies --days 0` redoes every record after such a schema
change (~$0.25 each).

**Share prices come from Python, not the agent** (`stock_utils.fetch`):
the agent only names the Yahoo ticker of the company or its listed
parent; the runner fetches a year of weekly closes (one request, only the
ticker is sent) and refreshes it weekly (`STOCK_DAYS`). The web app draws
the chart as an inline SVG polyline, no chart library. A passing failure
(timeout, dropped connection, 429, 5xx) is retried after short waits; if
it lasts, the company record is left as it was and the next run tries
again. An unknown ticker is stored as `stock.error` and shown, not retried
until the next week. Positive: a Yahoo hiccup neither erases a chart nor
hides it for a week. Negative: during a long outage every run spends the
waits again for each due ticker.

The free Hungarian filings portal (e-beszamolo.im.gov.hu) guards its
search with an ALTCHA proof-of-work challenge, so for Hungary the researcher reads
the free registry summaries (Opten, CompanyWall, Nemzeti Cégtár,
creditonline) instead.

## Scout quality: gate, query results, budget

```mermaid
flowchart LR
    S[scout] -->|open_jobs ids| C[crawler] -->|job saved with found_by| G[gate Haiku]
    C -.->|waits 15-70 s before the next page| G
    G -->|screen: keep / drop + reason| J[(job file)]
    J --> Y[yield_utils.yields] --> S
    Y --> P[profiler: Search proposals]
```

**A Haiku gate reads each opened job** and names its employer (see above) (`agents.gate`, started as a task by
`open_jobs` so it runs while the crawler waits before the next page). It sees
the base plus the Must have, Avoids and Open questions sections and drops a job
only on a clear contradiction (the wrong main language, a people-managing role,
an unrelated field). Positive: the scout's context stays small and Opus tokens
go to searching; the grader sees fewer, better jobs. Negative: Haiku will
sometimes drop a borderline job, so dropped jobs are kept with their reason
behind a "Screened out" filter, and a dropped job the user likes reaches the
profiler with the gate's reason. The user's own platform saves are never screened.
A failing gate call is not caught: it surfaces as a tool error to the scout.

**Queries are learned from results, not guessed** (`yield_utils`). Each job
remembers the query that found it (`found_by`, first save only); pure functions
turn jobs, feedback and run logs into one row per query (pages of a query add
up). The scout sees its site's table and may try its own queries and go deeper
on good ones during a run; the lasting Search list changes only through a
reviewed proposal, because the profiler sees the same table.
Negative: a query with few jobs gives noisy numbers.

**Token budget from the SDK, not from guesses** (`agents.USAGE`,
`runner.Run.scout_stop`, `over_ceiling`): the CLI reports five-hour usage with
the first event of each call. Scouts stop at +25 points or 60%; no grader batch
or company research starts above 85%, and unfinished jobs are graded next run
(`to_grade` puts ungraded jobs first). Negative: usage is only as fresh as the
last call, so a long single scout call can overshoot a little.

**LinkedIn searches look back 3 months** (`linkedin_utils.SEARCH_DAYS`), by
relevance. Positive: a good posting is still found weeks after it went up.
Negative: known jobs take up some of the 60 cards, so new ones come from narrower
queries, and more of the postings found are already closed.

**LinkedIn is the stricter site**: `Crawler.load` holds a lock so pages never go
out in a burst, LinkedIn waits 35-45 s with up to 100 new jobs per run and no daily cap,
repeated refusals double the pause (`strikes`, up to 7 days), logged-out cookies
are kept in `data/guest/`, and a stop records `retry-after`, user agent and
headless. These reduce the odds of a 429; nothing disguises the browser.

## Private data stays out of git

**`private/` holds who the user is and what they want, `data/` holds everything the app
collects; both are gitignored.** The base is what the user did (agents grade against it);
the preferences are what they want next. Either can name employers or reveal a job search,
so neither is published: `profile/` only holds made-up examples in the same formats. `data/`
holds candid reactions to named employers and sessions.

| | Tracked | Gitignored |
|---|---|---|
| Profile | `profile/alice.md`, `profile/alice_preferences.md` | `private/base.md`, `private/preferences.md` |
| Test pages | `tests/fixtures/` (trimmed to what the parsers read) | `private/fixtures/` (full) |
| State | — | `data/` (jobs, feedback, proposals, runs, sessions), `.env.<site>` |

A test keeps names of people out of the published test pages. Negative: the preferences are
no longer versioned by git; the app's profile log records every change instead.

## Files

| File | What it holds | Who writes it |
|---|---|---|
| `private/base.md` | **The base:** the user's experience and skills, fixed facts | **The user only** (by hand, or the setup view once) |
| `private/location.json` | City (may be empty) and country | The setup and Profile views |
| `profile/alice.md`, `profile/alice_preferences.md` | A made-up base and preferences showing the formats, for anyone cloning the repo | Maintainers |
| `private/preferences.md` | Insights `- [P3] text _(from: li-1)_` in sections Search / Must have / Wants / Avoids / Open questions | Applying accepted proposal entries (`profile_utils.apply_proposal`), or the user's own edits in the Profile view (`profile_utils.edit`, logged in `data/profile-log.md` and `data/profile-edits.json`) |
| `data/proposals/<n>.json` | A proposed changelog: add / rephrase / merge / drop, each with before, after, why, sources, and the comment / reply history | Profiler agent (via the runner) |
| `data/proposals/<n>.review.json` | The user's accept / reject / comment per entry | **Only the web app** |
| `data/profile-log.md` | Every applied change, in order, with its why and sources; rejected and skipped entries too | Apply |
| `data/jobs/<id>.json` | One file per posting ever seen: facts (`company`: the employer, empty if not named; `posted_by`: the board or recruiter, when it is someone else), full description text, `grade` (with the preferences `version` it used), `duplicate_of` | Crawler, grader |
| `data/companies/<key>.json` | One per employer (`store_utils.company_key`): research `info` with a basis, year and source per figure, `per_employee`, `stock` (weekly closes) | Company researcher, runner |
| `data/feedback.json` | applied / interesting / not interested, reason, optional score, who marked it (`marked_by`) | The web app; a Claude session the user asked to mark jobs, as `claude` |
| `data/runs/<n>.json` | What each run did: log, per-site searches / opened jobs / stops, cost, summary | The run |
| `data/run_settings.json` | Options of the last run (sources, new jobs per site, token limit), offered again in the Run dialog | The web app, when a run starts |
| `data/site_state.json` | Per site: pause (`blocked_until`, reason, evidence), signed-in switch, pages today | Crawler; the user's buttons |
| `data/guest/<site>.json` | Logged-out cookies kept between runs (no account data) | Crawler |
| `data/sessions/<site>.json` | Browser login state (cookies) | Sites pane / `job-hunter login`. **Never read in a Claude session** |
| `data/chrome/<site>/` | The Chrome profile the user signs in with | Chrome. **Never read in a Claude session** |

Job ids are `<site>-<site's job number>`: `li` LinkedIn, `ph` Profession.hu.

## Agents use the Claude Agent SDK

Every agent call goes through `agents.ask`:

```python
ClaudeAgentOptions(
    tools=[], allowed_tools=[...], mcp_servers={...},  # no built-in tools: no files, no shell
    strict_mcp_config=True, setting_sources=[],        # only our tools; no CLAUDE.md, no claude.ai connectors
    model="claude-opus-5-5", effort=..., max_turns=..., max_budget_usd=...,
    output_format={"type": "json_schema", "schema": ...},  # profiler, reviser, grader
)
```

| Agent | Input (all in the prompt) | Tools | Output |
|---|---|---|---|
| profiler | base, preferences, the user's own new reactions + platform saves, rejected / commented entries | none | proposal entries (JSON schema) |
| reviser (profiler prompt) | the commented entries | none | revised entry + reply, or withdraw |
| scout (one per site, medium effort) | preferences, site help, the site's query results, job budget | in-process MCP `search`, `open_jobs` (`create_sdk_mcp_server`) | a short summary |
| gate (Haiku, per opened job and pick) | base, Must have / Avoids / Open questions, the job text | none | keep or drop + one-line reason, the employer (or none named) |
| grader (batches of 6, 3 at a time) | base, preferences, job texts, a one-line company brief | none | fit 1–10, why, risks, unknown, research, remote, wildcard |
| setup drafter (setup view) | the text of all uploaded documents, what the form holds | none | the setup form's fields (JSON schema) |
| company (3 at a time) | **only** the employer's name, city and country | built-in `WebSearch`, `WebFetch` | company facts (JSON schema), Yahoo ticker |

- **Why the SDK:** the app owns the run in Python: progress in the web page,
  cost and turn caps, per-agent tools, structured output. `claude -p` would
  mean parsing CLI output.
- **Why no built-in tools:** an agent that cannot read files cannot read
  `.env` files or sessions, and one that has no browser cannot overload a
  site. The deny rules in `.claude/settings.json` stay as a second layer for
  Claude Code sessions.
- **Auth:** no API key. The SDK runs the `claude` CLI it ships with (else the
  installed one) and uses the machine's Claude login.
- **Cost seen:** company research ~$0.25 per employer (once), profiler ~$0.06, reviser ~$0.05, grader ~$0.07 per batch,
  a whole run $0.30–0.35 (2026-11-26); gate ~$0.0004 per job (Haiku).
- **Usage:** the CLI reports the account's five-hour usage with the first
  event of each agent call (checked 2026-12-02: not again mid-session), so
  `agents.USAGE` holds the value of the latest call; gate calls refresh it
  during scouting. The Runs view shows "5 h usage 21% → 47%" per run.
- **Playwright MCP** also works from the SDK (tested: 60 LinkedIn cards in 3
  turns, $0.16), but the crawler does the browsing so pacing is code.
- **Why a session file, not a shared browser profile:** a Chrome profile on
  disk keeps logins too, but only one browser can use it at a time. Downside:
  cookies the platform renews during a run aren't saved back, so sessions
  may expire sooner.
