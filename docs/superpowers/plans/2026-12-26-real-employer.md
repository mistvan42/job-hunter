# Real Employer Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Name the real employer of each ad and use it for duplicates, research, grading and the job card.

**Architecture:** The Haiku gate returns `employer`. A pure function in `store_utils` turns it into `company` / `posted_by`; existing readers of `company` then work unchanged. `mark_duplicates` picks the best copy as the main card.

**Tech Stack:** Python, Claude Agent SDK, FastAPI, vanilla JS, pytest (`uv run pytest`).

**Spec:** `docs/superpowers/specs/2026-12-26-real-employer-design.md`

## Global Constraints

- Read `CLAUDE.md` and `STRUCTURE.md` first. No new page loads; pacing and block handling stay untouched.
- Tracked files never name the user's jobs, companies or reactions: use Globex, Acme, JobBoard.
- `data/feedback.json` is written only by the web app.
- Work on a branch, not `main`.

## Review Focus

Each has a test in the task named.

- The employer's own ad appears in search after a middleman's copy was saved: it must not be "known" (Task 1).
- The user already reacted to the middleman's copy: the card and reaction must not vanish (Task 1).
- The employer's ad was screened out but the copy was kept: the job stays visible (Task 1).
- Two recruiters with unnamed clients post the same title: not merged (Task 1).
- Haiku names a company that is not in the ad: treated as not named (Task 1).

---

### Task 1: Employer, duplicates and known cards

**Files:** Modify `src/job_hunter/utils/store_utils.py`, `src/job_hunter/crawler.py` (`search`). Test `tests/test_store_profile.py`, `tests/test_crawler_safety.py`.

**Produces** (in `store_utils`):
- `employer_fields(job: dict, employer: str | None) -> dict`: pure; the fields to update.
- `employer_label(job: dict) -> str`
- `match_key(company: str | None, title: str | None) -> str`: replaces `match_key(job)`.
- `mark_duplicates() -> list[tuple[str, str]]`: (copy, main) pairs that changed in this call.

- [ ] **Step 1: Write the failing tests**

```python
@pytest.mark.parametrize("employer, fields", [
    ("JobBoard", {}),
    ("JobBoard Kft.", {}),
    ("Globex Hungary", {"company": "Globex Hungary", "posted_by": "JobBoard"}),
    (None, {"company": None, "posted_by": "JobBoard"}),
    ("Initech", {"company": None, "posted_by": "JobBoard"}),  # not in the ad: a guess
])
def test_employer_is_named_only_from_the_ad(employer, fields):
    job = {"company": "JobBoard", "title": "AI Engineer", "description": "On behalf of Globex.Hungary we seek"}
    assert store.employer_fields(job, employer) == fields


def test_employer_label():
    assert store.employer_label({"company": "Globex"}) == "Globex"
    assert store.employer_label({"company": "Globex", "posted_by": "JobBoard"}) == "Globex (via JobBoard)"
    assert store.employer_label({"company": None, "posted_by": "JobBoard"}) == "employer not named (via JobBoard)"


COPY = {"id": "li-1", "company": "Globex", "posted_by": "JobBoard", "title": "AI Engineer", "found": "2026-11-01"}
OWN = {"id": "li-2", "company": "Globex Kft.", "title": "AI Engineer", "found": "2026-11-02"}


def main_after(*jobs):
    for job in jobs:
        store.save_job(job)
    store.mark_duplicates()
    return [j["id"] for j in store.load_jobs() if not j.get("duplicate_of")]


def test_the_employers_own_ad_takes_over_from_an_earlier_copy():
    third = COPY | {"id": "li-3", "found": "2026-11-03"}
    assert main_after(COPY, third) == ["li-1"]
    assert main_after(OWN) == ["li-2"]
    assert store.load_job("li-1")["duplicate_of"] == store.load_job("li-3")["duplicate_of"] == "li-2"
    assert store.mark_duplicates() == []


def test_a_copy_the_user_reacted_to_stays_the_main_card():
    store.set_feedback("li-1", "interesting")
    assert main_after(COPY, OWN) == ["li-1"]


def test_a_screened_out_ad_does_not_hide_a_kept_copy():
    assert main_after(COPY, OWN | {"screen": {"keep": False, "reason": "x"}}) == ["li-1"]


def test_unnamed_clients_of_different_recruiters_are_different_jobs():
    unnamed = {"company": None, "title": "AI Engineer", "found": "2026-11-01"}
    assert main_after(unnamed | {"id": "li-1", "posted_by": "A"}, unnamed | {"id": "li-2", "posted_by": "B"}) == ["li-1", "li-2"]
```

In `tests/test_crawler_safety.py`, following `test_job_remembers_the_query_that_found_it`: save `COPY`, then
search a page with two cards titled "AI Engineer" under new ids. Assert the card from "JobBoard" has `known == "li-1"`
and the card from "Globex" has a falsy `known`.

- [ ] **Step 2:** `uv run pytest tests/test_store_profile.py tests/test_crawler_safety.py`. Expected: the new tests fail.
- [ ] **Step 3: Implement**
  - `employer_fields`: the poster is `posted_by`, else `company`, so applying it twice is safe. Same employer = equal strings or equal, non-empty `company_key`. "In the ad" = the employer's `words()` appear as whole, consecutive words in the `words()` of title + description.
  - `mark_duplicates`: regroup all jobs by `match_key(company or posted_by, title)`. The main has the lowest `(id not in feedback, screened out, bool(posted_by), found, id)`. Point every other copy at it and clear `duplicate_of` on the main. Write only jobs that change; don't add `duplicate_of` to jobs that never had it.
  - `Crawler.search`: key saved jobs by `posted_by or company`, and cards by their `company`. Comment why.
- [ ] **Step 4:** `uv run pytest`. Expected: all pass, `test_duplicates_across_sites` unchanged.
- [ ] **Step 5:** Commit: `Link a middleman's ad to the employer's own`

### Task 2: The check names the employer

**Files:** Modify `src/job_hunter/agents.py`, `src/job_hunter/runner.py`, `src/job_hunter/prompts/grader.md`. Test `tests/test_gate.py`, `tests/test_runner.py`.

**Consumes:** `employer_fields`, `employer_label` from Task 1.
**Produces:** `agents.gate` verdicts have `keep`, `reason`, `employer`; `Run.open_picks(c, site_log, gate_context)`.

- [ ] **Step 1: Write the failing tests.** Make the `gated` fake also return `"employer": "Globex" if "behalf of Globex" in text else "Acme"`. Then:
  - `test_the_check_stores_the_real_employer`: a scouted job from Acme with "On behalf of Globex" in its description ends with `company == "Globex"`, `posted_by == "Acme"`, a `screen` without an `employer` key, and "Globex (via Acme)" in the tool's reply.
  - `test_picks_get_an_employer_but_are_never_screened`: the same ad opened by `open_picks`, with the fake returning `keep: False`, gets the employer fields and has no `screen`; the run's `cost_usd` includes the call.
  - `test_an_unnamed_employer_is_not_researched` (`test_runner.py`): `research_companies` on `{"company": None, "posted_by": "JobBoard", ...}` leaves `calls["research"] == []`.
  - `test_the_grader_sees_who_posted_the_ad`: `job_brief` contains `posted_by` when set.
  - Update `test_a_failing_pick_does_not_end_the_picks` for the new signature; its fake `open_job` returns `None`, which must not reach the gate.
- [ ] **Step 2:** `uv run pytest tests/test_gate.py tests/test_runner.py`. Expected: the new tests fail.
- [ ] **Step 3: Implement**
  - Add a required `employer` (`["string", "null"]`) to `GATE`, with exactly this tested description. Leave `gate.md` as it is; it was tested that way.

    > The company the person would work for. If the posting names a different company than the poster as the employer (posted on its behalf), that company's name as written. If the poster is the employer, the poster's name exactly as given. Null if the poster is a recruiter or intermediary and the client is not named. Clients, partners, parent groups and products merely mentioned are not the employer. Never guess.

  - `screen` saves `keep` and `reason` under `screen`, and `employer_fields` on the job.
  - `open_picks` calls `agents.gate` for each job it opens and uses only `employer`. A failing call surfaces, as in the scout.
  - Add `posted_by` to the facts in `job_brief`.
  - Use `employer_label` in the `open_jobs` replies and in `feedback_lines`, `evidence_since` and `report`, so no text says "None".
  - `grader.md`, under "How to grade": "`posted_by` is a recruiter or job board, not the employer. If no `company` is given, the employer is not named: say so in `unknown` and don't judge the poster as the employer."
- [ ] **Step 4:** `uv run pytest`. Expected: all pass.
- [ ] **Step 5:** Commit: `Name the real employer when screening a job`

### Task 3: Job card

**Files:** Modify `src/job_hunter/server.py` (`jobs`), `src/job_hunter/static/index.html` (`renderJobs`, `jobCard`, `companyPanel`). Test `tests/test_server.py`.

**Produces:** each `/api/jobs` item also has `employer_label: str` and `other_ads: [{id, url, site, company, posted_by}]`, the jobs whose `duplicate_of` is its id.

- [ ] **Step 1: Write the failing test** `test_a_job_lists_its_other_ads`: save a main Globex ad and a JobBoard copy pointing at it. One item is returned, its `employer_label` is "Globex", and `other_ads` has the copy's `url` and `posted_by`.
- [ ] **Step 2:** `uv run pytest tests/test_server.py`. Expected: it fails.
- [ ] **Step 3: Implement** the API, then the page (escape all values):
  - The facts line and the search box use `employer_label` instead of `company`.
  - One linked tag per other ad: "also on LinkedIn" / "also on Profession.hu", plus " via JobBoard" if it has `posted_by`, or "employer's own ad" if it has none and the main card does.
  - Tag "original not found yet" when the job has both `posted_by` and `company`, and every other ad has `posted_by`.
  - Company panel without a `company`: "The ad doesn't name the employer, so there is nothing to research."
- [ ] **Step 4:** `uv run pytest`. Expected: all pass. Then look at the page with made-up jobs, using a temporary `JOB_HUNTER_ROOT` and another port: one of each row in the spec's table, plus a pair of copies.
- [ ] **Step 5:** Commit: `Show the real employer and the other ads on the job card`

### Task 4: Docs and existing jobs

- [ ] **Step 1:** Update `STRUCTURE.md`: "Duplicates by company + title", the gate section, the agents table (gate output), and `company` / `posted_by` in the job file row, with the reasons and negatives from the spec. Commit: `Document the real employer`
- [ ] **Step 2: Ask the user** to confirm `data/employer_corrections.json` (gitignored; `[{id, poster, employer}]`, null = not named). Do not go on without a yes.
- [ ] **Step 3:** Check no run is active (`GET /api/runs/current`), then copy `data/jobs` to `data/jobs.backup-employer`.
- [ ] **Step 4:** Apply once with a throwaway script outside the repo. For each correction, update the job with `employer_fields(job, employer)`. If it has a grade and no feedback, also set `grade.version` to -1: the old grade stays visible and the next run redoes it. Then call `mark_duplicates()` and print the pairs.
  Expected: each corrected job has `posted_by`, and the named-employer copy whose original is saved now points at it. Show the user the pairs, especially any not from the corrections.
- [ ] **Step 5:** Restart the server as `CLAUDE.md` describes, and check the cards in the app.
