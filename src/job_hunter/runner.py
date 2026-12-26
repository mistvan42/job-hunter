"""One run: draft a profile proposal and wait for the review, scout both sites, dedupe, research the
employers, grade, report.

The web app starts runs (one at a time) and resumes them after the review; `job-hunter run` runs one
with the current profile.
"""
import asyncio
from datetime import datetime, timedelta, timezone
from urllib.error import HTTPError

from playwright.async_api import async_playwright

from job_hunter import agents, crawler
from job_hunter.utils import company_utils as companies
from job_hunter.utils import profile_utils as profile
from job_hunter.utils import stock_utils as stocks
from job_hunter.utils import store_utils as store
from job_hunter.utils import yield_utils as yields
from job_hunter.utils.location_utils import Location

PAGES = {"linkedin": 100, "profession": 100}  # new jobs opened per site and run (searches and known jobs are free)
PICKS_TO_OPEN = 8                           # new jobs from the user's signed-in picks opened per site
GRADE_BATCH = 6
GRADE_MAX = 60                               # jobs graded per run (new first, then stale grades)
POSITIVE = {"applied", "interesting"}
COMPANY_MAX = 20                             # companies researched per run (~$0.25 each)
COMPANY_DAYS = 180                           # company research is redone after this
STOCK_DAYS = 7                               # share prices are refreshed after this
SCOUT_RISE = 0.25                            # scouts stop this far above the run's starting five-hour usage...
SCOUT_CAP = 0.60                             # ...or at this usage, whichever comes first
CEILING = 0.85                               # no new grader batch or company research above this usage
SETTINGS = {"sites": list(crawler.SITES), "pages": PAGES, "scout_rise": SCOUT_RISE, "scout_cap": SCOUT_CAP, "signed_in": False}  # defaults of the run options
GATE_SECTIONS = ["Must have", "Avoids", "Open questions"]  # what the gate may drop a job for


def load_settings() -> dict:
    """The options of the last run started from the web app, over the defaults."""
    return SETTINGS | store.read_json(store.RUN_SETTINGS, {})


def feedback_lines(limit: int = 30) -> str:
    """The user's reactions, newest first, with what the grader had predicted: calibration for grader and profiler."""
    feedback = sorted(store.load_feedback().items(), key=lambda kv: kv[1]["at"], reverse=True)[:limit]
    lines = []
    for job_id, f in feedback:
        job = store.load_job(job_id) or {}
        grade = job.get("grade") or {}
        lines.append(f"- {job_id} | {job.get('title')} | {store.employer_label(job)} | {job.get('location')}"
                     f" | predicted {grade.get('fit', '?')} ({grade.get('why', '')})"
                     f" | user: {f['status']}" + (f", score {f['score']}" if f.get("score") else "")
                     + (f", reason: {f['reason']}" if f.get("reason") else ""))
    return "\n".join(lines)


def evidence_since(since: str | None) -> str:
    """New feedback and platform saves since the last proposal, for the profiler."""
    feedback = {k: v for k, v in store.load_feedback().items() if not since or v["at"] > since}
    lines = []
    for job_id, f in sorted(feedback.items(), key=lambda kv: kv[1]["at"]):
        job = store.load_job(job_id) or {}
        grade = job.get("grade") or {}
        lines.append(f"### {job_id}: user marked it **{f['status']}**" + (f" (score {f['score']}/10)" if f.get("score") else "")
                     + f"\nReason: {f.get('reason') or '(none given)'}\n"
                     f"Predicted fit {grade.get('fit', '?')}: {grade.get('why', '')}\n"
                     + (f"The gate dropped it: {job['screen']['reason']}\n" if (job.get("screen") or {}).get("keep") is False else "")
                     + agents.job_brief(job, max_chars=1500))
    saved = [j for j in store.load_jobs() if j.get("saved_on_platform") and j["id"] not in store.load_feedback()]
    if saved:
        lines.append("### Saved on the platforms by the user (no reason given)\n" + "\n".join(f"- {j['id']} | {j['title']} | {store.employer_label(j)}" for j in saved))
    if table := yields.yield_table(query_yields()):
        lines.append("### How the searches did (all sites; opened = jobs opened, kept = passed the gate)\n" + table)
    return "\n\n".join(lines)


def query_yields() -> dict:
    """What every search query brought so far, from job files, feedback and run logs."""
    return yields.yields(store.load_jobs(), store.load_feedback(), [store.load_run(n) for n in store.run_numbers()])


def site_yields(site: str) -> str:
    return yields.yield_table(query_yields(), site)


def review_history() -> str:
    lines = []
    for n in store.proposal_numbers():
        proposal, review = store.load_proposal(n), store.load_review(n)
        for e in proposal["entries"]:
            r = review.get(e["id"], {})
            notes = [f"user said: {h['comment']}" for h in e.get("history", []) if h.get("comment")]
            if r.get("comment"):
                notes.append(f"user said: {r['comment']}")
            if r.get("decision") == "reject" or notes:
                lines.append(f"- proposal {n} {e['id']} {e['op']} {e.get('targets', [])} \"{e.get('after', '')}\" -> "
                             f"{r.get('decision', 'pending')}" + (" | " + " | ".join(notes) if notes else ""))
    return "\n".join(lines)


def last_proposal_time() -> str | None:
    numbers = store.proposal_numbers()
    return store.load_proposal(numbers[-1])["feedback_until"] if numbers else None


def needs_proposal() -> bool:
    """A first (seed) proposal, or new feedback since the last proposal."""
    since = last_proposal_time()
    if not store.proposal_numbers():
        return True
    return any(f["at"] > since for f in store.load_feedback().values())


async def make_proposal(run_n: int | None, log=print) -> tuple[dict, float]:
    seed = not store.proposal_numbers()
    prefs_text = store.PREFERENCES.read_text()
    output, cost = await agents.propose(store.BASE.read_text(), prefs_text, evidence_since(last_proposal_time()),
                                        review_history(), seed, log=log)
    by_id = profile.insights(profile.parse(prefs_text))
    entries = []
    for i, e in enumerate(output["entries"], 1):
        targets = [t for t in e["targets"] if t in by_id] if e["op"] != "add" else []
        if e["op"] != "add" and not targets:
            log(f"profiler entry dropped: {e['op']} names no existing insight ({e['targets']})")
            continue
        entries.append(e | {"id": f"e{i}", "targets": targets, "before": [by_id[t][1]["text"] for t in targets], "history": []})
    n = (store.proposal_numbers() or [0])[-1] + 1
    proposal = {"n": n, "created": store.now(), "feedback_until": store.now(), "run": run_n, "seed": seed,
                "status": "open" if entries else "no_changes", "summary": output["summary"], "entries": entries, "cost_usd": cost}
    store.save_proposal(proposal)
    return proposal, cost


async def revise_proposal(n: int, log=print) -> tuple[dict, float]:
    """Send the entries the user commented on back to the profiler; the answers replace them (old versions kept in history)."""
    proposal, review = store.load_proposal(n), store.load_review(n)
    commented = [e | {"comment": review[e["id"]]["comment"]} for e in proposal["entries"]
                 if review.get(e["id"], {}).get("comment") and review[e["id"]].get("decision") != "reject"]
    if not commented:
        return proposal, 0.0
    prefs_text = store.PREFERENCES.read_text()
    output, cost = await agents.revise(store.BASE.read_text(), prefs_text,
                                       [{k: e[k] for k in ("id", "op", "section", "targets", "before", "after", "why", "sources", "comment")} for e in commented],
                                       review_history(), log=log)
    by_id = profile.insights(profile.parse(prefs_text))
    revised = {r["id"]: r for r in output["entries"]}
    for e in proposal["entries"]:
        r = revised.get(e["id"])
        if not r:
            continue
        e["history"].append({k: e.get(k) for k in ("op", "targets", "after", "why")} | {"comment": review[e["id"]]["comment"], "reply": r["reply"], "at": store.now()})
        targets = [t for t in r["targets"] if t in by_id] if r["op"] != "add" else []
        e.update(op=r["op"], section=r["section"], targets=targets, before=[by_id[t][1]["text"] for t in targets],
                 after=r["after"], why=r["why"], sources=r["sources"], withdrawn=r["withdraw"])
        review[e["id"]] = {"decision": "reject" if r["withdraw"] else "pending", "comment": "", "at": store.now()}
    proposal["cost_usd"] = proposal.get("cost_usd", 0) + cost
    store.save_proposal(proposal)
    store.save_review(n, review)
    return proposal, cost


def stale(iso: str | None, days: int) -> bool:
    return not iso or datetime.fromisoformat(iso) < datetime.now(timezone.utc) - timedelta(days=days)


async def research_companies(jobs: list[dict], location: Location, limit: int = COMPANY_MAX, days: int = COMPANY_DAYS, halt=lambda: False, log=print) -> float:
    """Research each employer of these jobs once (all its jobs share the record), then refresh share prices."""
    by_key = {}
    for job in sorted(jobs, key=lambda j: j.get("found", ""), reverse=True):  # newest jobs first
        by_key.setdefault(store.company_key(job.get("company")), job)
    by_key.pop("", None)
    todo = [(k, j) for k, j in by_key.items() if stale((store.load_company(k) or {}).get("researched"), days)][:limit]
    if todo:
        log(f"researching {len(todo)} companies: {', '.join(k for k, _ in todo)}")
    limit_parallel = asyncio.Semaphore(3)

    async def one(key: str, job: dict) -> float:
        async with limit_parallel:
            if halt():
                log(f"company {key}: left for the next run (token budget)")
                return 0.0
            try:
                info, cost = await agents.research_company(job["company"], job.get("location"), location, log=log)
            except Exception as e:  # one company failing must not stop the others; it is retried next run
                log(f"company {key}: research failed ({type(e).__name__}: {e})")
                return 0.0
        store.save_company({"key": key, "name": job["company"], "researched": store.now(), "country": location.country, "cost_usd": round(cost, 4),
                            "info": info, "per_employee": companies.derived(info), "stock": None})
        log(f"company {key}: {info['summary']}")
        return cost

    cost = sum(await asyncio.gather(*(one(k, j) for k, j in todo)))
    for key in by_key:
        await refresh_stock(key, log)
    return cost


async def refresh_stock(key: str, log=print) -> None:
    company = store.load_company(key)
    if not company or not (ticker := company["info"]["ticker"]) or not stale((company.get("stock") or {}).get("fetched"), STOCK_DAYS):
        return
    try:
        stock = await asyncio.to_thread(stocks.fetch, ticker)  # the web app stays responsive meanwhile
    except stocks.StockUnavailable as e:  # the record stays as it is, so the next run tries again
        log(f"company {key}: no share price for {ticker} for now ({e})")
        return
    except HTTPError as e:  # an unknown ticker: shown in the app, tried again in a week
        stock = {"ticker": ticker, "error": str(e)}
        log(f"company {key}: no share price for {ticker} ({e})")
    store.save_company(company | {"stock": stock | {"fetched": store.now()}})


def company_brief(job: dict) -> str | None:
    company = store.load_company(store.company_key(job.get("company")))
    return companies.brief(company) if company else None


class Run:
    def __init__(self, mode: str = "review", headless: bool = False, sites: list[str] | None = None, pages: dict | None = None,
                 scout_rise: float = SCOUT_RISE, scout_cap: float = SCOUT_CAP, signed_in: bool = False):
        n = (store.run_numbers() or [0])[-1] + 1
        self.location = store.load_location()  # set up before any run is offered
        available = crawler.sites_for(self.location)
        self.headless, self.sites, self.pages = headless, [s for s in sites or available if s in available], pages or PAGES
        self.scout_rise, self.scout_cap, self.signed_in = scout_rise, scout_cap, signed_in  # signed_in: search with the saved session
        self.review_done = asyncio.Event()
        self.state = {"n": n, "mode": mode, "headless": headless, "status": "starting", "started": store.now(), "finished": None,
                      "log": [], "cost_usd": 0.0, "usage": {"start": None, "end": None, "resets_at": None}, "sites": {}, "proposal": None, "new_jobs": [], "graded": 0,
                      "summary": None, "error": None}
        store.save_run(self.state)

    @property
    def n(self) -> int:
        return self.state["n"]

    def log(self, msg: str) -> None:
        print(f"[run {self.n}] {msg}", flush=True)
        self.state["log"].append({"at": store.now(), "msg": msg})
        store.save_run(self.state)

    def status(self, status: str) -> None:
        self.state["status"] = status
        self.log(f"— {status}")

    def add_cost(self, cost: float) -> None:
        self.state["cost_usd"] = round(self.state["cost_usd"] + cost, 4)

    def track_usage(self) -> float | None:
        """Five-hour usage as of the latest agent call; the first value seen is the run's start."""
        if (now := agents.usage()) is not None:
            u = self.state["usage"]
            u.update(start=now if u["start"] is None else u["start"], end=now, resets_at=agents.USAGE["resets_at"])
        return now

    def scout_stop(self) -> str | None:
        if self.track_usage() is not None and (u := self.state["usage"])["end"] >= min(u["start"] + self.scout_rise, self.scout_cap):
            return f"token budget reached ({u['end']:.0%} of the five-hour limit)"

    def over_ceiling(self) -> bool:
        return (self.track_usage() or 0) >= CEILING

    def resume(self) -> None:
        self.review_done.set()

    async def execute(self) -> dict:
        agents.USAGE.clear()  # the first value of this run is its start
        try:
            if self.state["mode"] == "review":
                await self.profile_step()
            await self.scout_step()
            pairs = store.mark_duplicates()
            if pairs:
                self.log(f"duplicates merged: {', '.join(f'{a}→{b}' for a, b in pairs)}")
            await self.company_step()
            await self.grade_step()
            self.state["summary"] = self.report()
            self.status("done")
        except asyncio.CancelledError:  # the Stop button
            self.status("stopped")
            raise
        except Exception as e:  # the run record must say why it stopped; the traceback goes to the server log
            self.state["error"] = f"{type(e).__name__}: {e}"
            self.status("failed")
            raise
        finally:
            self.track_usage()
            self.state["finished"] = store.now()
            store.save_run(self.state)
        return self.state

    async def profile_step(self) -> None:
        proposal = store.open_proposal()
        if not proposal and needs_proposal():
            self.status("profiling")
            proposal, cost = await make_proposal(self.n, log=self.log)
            self.add_cost(cost)
            self.log(f"proposal {proposal['n']}: {len(proposal['entries'])} changes — {proposal['summary']}")
        if proposal and proposal["status"] == "open":
            self.state["proposal"] = proposal["n"]
            self.status("awaiting_review")
            await self.review_done.wait()
            self.log(f"review finished; preferences version {profile.version()}")
        else:
            self.log("no new feedback: searching with the current profile")

    async def scout_step(self) -> None:
        self.status("scouting")
        before = store.known_ids()
        prefs_text = store.PREFERENCES.read_text()
        gate_context = store.BASE.read_text() + "\n\n" + profile.sections(prefs_text, GATE_SECTIONS)
        async with async_playwright() as p:
            browser = await crawler.launch(p, self.headless)
            await asyncio.gather(*(self.scout_site(site, browser, prefs_text, gate_context) for site in self.sites))
            await browser.close()
        self.state["new_jobs"] = sorted(store.known_ids() - before)
        self.log(f"{len(self.state['new_jobs'])} new jobs saved")

    async def scout_site(self, site: str, browser, prefs_text: str, gate_context: str) -> None:
        site_log = self.state["sites"].setdefault(site, {})
        if until := crawler.blocked_until(site):
            site_log["skipped"] = f"paused until {until}"
            self.log(f"{site}: skipped, paused until {until}")
            return
        reason = crawler.signed_search_allowed(site) if self.signed_in else "not asked for"
        if self.signed_in and reason:
            self.log(f"{site}: searching logged out ({reason})")
        c = crawler.Crawler(site, browser, self.pages[site], self.n, self.headless, self.location, log=self.log, signed_search=not reason)
        try:
            await self.open_picks(c, site_log, gate_context)
            if not c.stopped:
                summary, cost = await agents.scout(c, prefs_text, gate_context, site_yields(site), site_log, self.scout_stop, log=self.log)
                self.add_cost(cost + site_log.get("cost_usd", 0))  # the scout's gate calls
                site_log["summary"] = summary
                self.log(f"{site} scout: {summary}")
        except crawler.Blocked as e:
            site_log.setdefault("stops", []).append(str(e))
        except Exception as e:  # one site failing must not stop the other; the error is shown in the run
            site_log["error"] = f"{type(e).__name__}: {e}"
            self.log(f"{site}: ERROR {site_log['error']}")
        site_log["pages"], site_log["opened_jobs"] = c.pages, c.opened

    async def open_picks(self, c: crawler.Crawler, site_log: dict, gate_context: str) -> None:
        """Save new jobs from the user's picks. The check only names their employer: the user chose them."""
        picks = await c.picks()
        site_log["picks"] = {k: len(v) for k, v in picks.items()}
        saved = set(picks.get("saved", []))
        for job_id in saved & store.known_ids():
            store.update_job(job_id, {"saved_on_platform": True})
        new = [j for j in [*picks.get("saved", []), *picks.get("recommended", [])] if j not in store.known_ids()]
        for job_id in list(dict.fromkeys(new))[:PICKS_TO_OPEN]:
            try:
                job = await c.open_job(job_id, source=f"picks:{c.site}", saved=job_id in saved)
            except crawler.PageBudget:
                break
            except crawler.PageFailed:
                continue
            if job:
                verdict, cost = await agents.gate(job, gate_context, log=self.log)
                store.update_job(job_id, store.employer_fields(job, verdict["employer"]))
                self.add_cost(cost)

    async def company_step(self) -> None:
        self.status("researching")
        self.add_cost(await research_companies([j for j in store.load_jobs() if not j.get("duplicate_of")], self.location, halt=self.over_ceiling, log=self.log))

    def to_grade(self) -> list[dict]:
        version, feedback = profile.version(), store.load_feedback()
        jobs = [j for j in store.load_jobs() if not j.get("duplicate_of") and not j.get("closed") and j["id"] not in feedback
                and (j.get("screen") or {}).get("keep") is not False
                and (not j.get("grade") or j["grade"].get("version", -1) < version)]
        jobs.sort(key=lambda j: j.get("found", ""), reverse=True)
        return sorted(jobs, key=lambda j: bool(j.get("grade")))[:GRADE_MAX]  # ungraded first, newest first

    async def grade_step(self) -> None:
        jobs = [j | {"company_brief": company_brief(j)} for j in self.to_grade()]
        if not jobs:
            return
        self.status("grading")
        self.log(f"grading {len(jobs)} jobs")
        base, prefs_text, feedback, version = store.BASE.read_text(), store.PREFERENCES.read_text(), feedback_lines(), profile.version()
        limit, left = asyncio.Semaphore(3), []

        async def batch(group):
            async with limit:
                if self.over_ceiling():
                    left.append(len(group))
                    return
                output, cost = await agents.grade(base, prefs_text, feedback, group, log=self.log)
            self.add_cost(cost)
            ids = {j["id"] for j in group}
            for g in output["grades"]:
                if g["id"] in ids:
                    store.update_job(g["id"], {"grade": {k: v for k, v in g.items() if k != "id"} | {"version": version, "run": self.n, "at": store.now()}})
                    self.state["graded"] += 1
            store.save_run(self.state)

        await asyncio.gather(*(batch(jobs[i:i + GRADE_BATCH]) for i in range(0, len(jobs), GRADE_BATCH)))
        if left:
            self.log(f"grading stopped at {self.state['usage']['end']:.0%} of the five-hour limit: {sum(left)} jobs left for the next run")

    def report(self) -> str:
        new = [store.load_job(i) for i in self.state["new_jobs"]]
        top = sorted((j for j in new if j and (j.get("grade") or {}).get("fit", 0) >= 7 and not j.get("duplicate_of")),
                     key=lambda j: -j["grade"]["fit"])[:5]
        lines = [f"{len(new)} new jobs, {self.state['graded']} graded, ${self.state['cost_usd']:.2f}."]
        if top:
            lines.append("Top picks: " + "; ".join(f"{j['title']} at {store.employer_label(j)} ({j['grade']['fit']})" for j in top) + ".")
        if check := prediction_check():
            lines.append(check)
        return " ".join(lines)


def prediction_check() -> str | None:
    """How the grader's predictions compared with the user's feedback so far."""
    pairs = [(store.load_job(i) or {}, f) for i, f in store.load_feedback().items()]
    pairs = [(j["grade"]["fit"], f) for j, f in pairs if j.get("grade")]
    if not pairs:
        return None
    scored = [abs(fit - f["score"]) for fit, f in pairs if f.get("score")]
    agree = sum((fit >= 7) == (f["status"] in POSITIVE) for fit, f in pairs)
    text = f"Predictions vs. your feedback: {agree}/{len(pairs)} agree on worth-a-look (fit ≥ 7)"
    return text + (f", average miss {sum(scored) / len(scored):.1f} points on {len(scored)} scored jobs." if scored else ".")

