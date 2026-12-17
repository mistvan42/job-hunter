# Sites

What each job site does and how the app reads it. The safety rules are in
[CLAUDE.md](../CLAUDE.md).

## Sources

- **LinkedIn Jobs**: the main channel for international, English-speaking
  roles in Budapest and remote. Searched logged out by default (past 3 months,
  by relevance, 60 cards per search); the Run dialog's "Search signed in" uses the saved session
  instead (about 25 cards per search).
- **Profession.hu**: the largest Hungarian job board. AI roles are often
  listed as "Data Scientist" or "Python developer", so search wider (and the
  "AI és Automatizáció" category) and let the grader sort them out.
- More sites can be added later (company career pages, remote job boards):
  a new `utils/<site>_utils.py` with the same functions, and an entry in
  `crawler.SITES`.

**Signed-in pages.** With a saved session, a run also opens the user's
own picks once a day: LinkedIn "Top job picks" and saved jobs, Profession.hu
saved jobs (it has no recommendation feed). Jobs the user saved on a platform
are imported with `saved_on_platform: true`, shown as a badge, and passed to
the profiler as a signal. The LinkedIn picks page was empty on 2026-11-26
("not enough information to recommend you any jobs").

## Sign-in options (2026-11-26)

| Platform | Sign-in page | Methods | `.env` possible? (no longer used) |
|---|---|---|---|
| LinkedIn | `https://www.linkedin.com/login` | Google, Apple, email + password | Only for password accounts |
| Profession.hu | `https://www.profession.hu/munkavallalo/belepes` | Google, Apple, email + password (`login_e_mail`, `login_passwd`, `remember_me`), no CAPTCHA seen | Yes |

Both logins, done by hand in the plugin's browser, survived a full browser restart (2026-11-26). Signed-in check without reading account data: LinkedIn `/feed/` loads instead of redirecting to `/login`; Profession.hu header has no "Belépés" link and has a logout link (`a[href*="kilep"]`).

## Site notes

First explored 2026-11-26, logged out, Playwright plugin (Chrome).

### LinkedIn (`li-`)

- **Search page works logged out:**
  `https://www.linkedin.com/jobs/search/?keywords=LLM%20Engineer&location=Budapest%2C%20Hungary`
  "LLM Engineer" in Budapest gave 418 roles, 60 cards on the first page. A
  sign-in modal is drawn on top, but the cards are in the DOM: no need to
  close it.
  - `&f_TPR=r604800` = past week (117 roles), `r86400` = past day. Runs search
    the past 3 months every time (user's choice, 2026-12-17: relevance matters
    more than freshness; a one-week window missed good roles). Jobs
    already saved are not opened again.
  - Remote filter (`f_WT=2`) not tried yet.
  - Cards: `div.base-search-card`, id in `data-entity-urn`
    (`urn:li:jobPosting:<id>`), `.base-search-card__title`,
    `.base-search-card__subtitle` (company), `.job-search-card__location`,
    `time[datetime]` (posted date).
- **More results:** `start=` on the search page is reset to 0. The page
  loads more on scroll from
  `/jobs-guest/jobs/api/seeMoreJobPostings/search?<same params>&start=N`
  (10 cards per call, same card markup); `fetch` it from inside the
  page. Relevance drops fast after ~60 (Databricks architects, trainees),
  so the first 60 per query are usually enough.
- **Job page works logged out:** `https://www.linkedin.com/jobs/view/<id>/`.
  Full description `.show-more-less-html__markup` (~5k chars), criteria
  `.description__job-criteria-item` (seniority, type, industry),
  `.num-applicants__caption`, and sometimes the salary (`.salary`), e.g.
  SEON 4485639875: HUF 22.9–30.9 M/yr.
- Rate: 4 page loads + 1 API call at ~15 s spacing, no block. Limits not
  known yet: start with 12–20 s.

- **Signed-in pages (run 1, 2026-11-26):** the first signed-in page
  ("Top job picks") stopped the run with "security check": the detector
  matched that phrase anywhere in the HTML, and the signed-in page's script
  bundles contain it as a translation string. There was no redirect to
  `/checkpoint`, which a real challenge always does. The text check now looks
  only at the `<title>`. The public pause was lifted; **signed-in use was
  left switched off** for the user to turn back on after checking their
  account. The signed-in pages render with JS (wait ~6 s) and their job ids
  are collected by regex (`currentJobId=`, `jobs/view/`, `jobPosting:`).
- Sign-in form ids are generated (`_R_e3pp…`) and the form appears twice:
  select by `autocomplete` and `:visible` (`linkedin_utils.LOGIN_FIELDS`).
- Live runs so far: run 2, 10 pages (3 searches, 7 jobs), no stops. Runs 3
  and 4 (2026-12-01/02): the **first** request of each (a logged-out search)
  got HTTP 429, so it was not our pace inside a run; cause unknown. Changes
  after them: one page at a time, slower
  pacing, smaller budgets, escalating pauses, kept guest cookies, no guest-API
  pages, more evidence on a stop. The first run after the pause that ended
  2026-12-03 03:25 is the test.

### Profession.hu (`ph-`)

- Keyword search: `https://www.profession.hu/allasok/<page>,0,0,<keyword>`
  ("llm" gave 66 jobs, 20 per page). The keyword match is loose (DevOps,
  marketing analyst), so the grader has to filter.
- AI category: `https://www.profession.hu/allasok/ai-es-automatizacio/1,10,0,0,453`
  ("AI és Automatizáció"), not opened yet.
- `page.goto` timed out after 60 s (slow third-party scripts), but the page
  had loaded: read the DOM anyway. A cookie banner covers the page; don't
  click it, the DOM is readable underneath.
- Cards: `li.advertisement-result-list-item` with data attributes:
  `data-prof-id`, `data-item-name` (title), `data-item-brand` (company),
  `data-category2`, `data-location-id`, `data-variant` ("salary
  confidential" / "salary publicised"), `data-link`.
- Job page: `https://www.profession.hu/allas/<slug>-<id>` holds a
  schema.org **JobPosting** in the JSON-LD `@graph`: title, company,
  `datePosted`, `validThrough`, location, `experienceRequirements`,
  `responsibilities`, `skills`, `description` (HTML). Parse that, not the
  page.
- **Plain HTTP (curl) is blocked:** the first job page came back 200, the
  second request (the category page, 15 s later) got HTTP 500 "The URL you
  requested has been blocked". Use the browser only, and treat this
  message as a block (stop for 30+ minutes).
- The JSON-LD `description` loses its line breaks, and
  `hiringOrganization.name` is cut at 40 characters. The parser takes the
  description from `.adv-page__main-content` and the crawler takes the
  company from the search card. `jobLocation.address` may have only
  `addressRegion`.
- Signed in, there is no recommendation feed: only saved jobs
  (`/munkavallalo/allasaim`), saved searches and job alerts.
- Run 1 (2026-11-26): 15 pages in the browser (4 searches, 10 jobs), no stops.
