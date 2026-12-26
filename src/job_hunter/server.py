"""FastAPI app: jobs and feedback, profile proposals and their review, runs, site status."""
import asyncio
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import Base64Bytes, BaseModel, Field

from job_hunter import crawler, first_run, runner
from job_hunter.utils import profile_utils as profile
from job_hunter.utils import store_utils as store
from job_hunter.utils.document_utils import UnreadableDocument, combine_documents, extract_text
from job_hunter.utils.location_utils import countries, parse_location

STATIC = Path(__file__).parent / "static"
STATUSES = {"applied", "interesting", "not_interested"}

app = FastAPI(title="job-hunter")
signins: dict[str, asyncio.Task] = {}  # sign-in windows, by site
active: dict = {"run": None, "task": None, "busy": None}  # the one run that may be going, and a busy profiler call
setup_drafts: dict[str, asyncio.Task] = {}  # "latest": the newest draft of the setup form, kept in memory only
setup_documents: dict[str, str] = {}  # file name -> text of everything uploaded for it, in memory until the setup is saved


def run_active() -> runner.Run | None:
    run = active["run"]
    return run if run and run.state["status"] not in ("done", "failed", "stopped") else None


async def run_in_background(run: runner.Run) -> None:
    try:
        await run.execute()
    except Exception:
        traceback.print_exc()


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


# First-run setup

class LocationInput(BaseModel):
    city: str = ""
    country: str


class Setup(BaseModel):
    location: LocationInput | None = None
    experience: str = ""
    preferences: dict[str, str] = {}  # section -> one insight per line


@app.get("/api/setup")
def get_setup():
    return {"missing": first_run.missing_setup(), "location": store.load_location(), "countries": sorted(countries().values())}


@app.post("/api/setup")
def save_setup(s: Setup):
    try:
        location = parse_location(s.location.city, s.location.country) if s.location else None
    except ValueError as err:
        raise HTTPException(422, str(err))
    first_run.save_setup(location, s.experience, s.preferences)
    setup_documents.clear()
    setup_drafts.clear()
    return get_setup()


class Document(BaseModel):
    name: str
    content: Base64Bytes


class SetupForm(BaseModel):
    """What the form holds; a field it doesn't show is left out."""
    city: str = ""
    country: str = ""
    experience: str = ""
    preferences: dict[str, str] = {}


class Documents(BaseModel):
    files: list[Document] = Field(min_length=1)
    form: SetupForm = SetupForm()


@app.post("/api/setup/draft")
async def start_setup_draft(d: Documents):
    """Read the documents now, so a bad file is refused at once; the agent then drafts in the background."""
    if (latest := setup_drafts.get("latest")) and not latest.done():
        raise HTTPException(409, "the last documents are still being read")
    if any(m.key == "claude" for m in first_run.missing_setup()):
        raise HTTPException(409, "sign in to Claude first")
    try:
        documents = setup_documents | {f.name: extract_text(f.name, f.content) for f in d.files}
        text = combine_documents(documents)
    except UnreadableDocument as err:
        raise HTTPException(422, str(err))
    setup_documents.update(documents)
    setup_drafts["latest"] = asyncio.create_task(first_run.draft_setup(text, d.form.model_dump()))
    return await get_setup_draft()


@app.get("/api/setup/draft")
async def get_setup_draft():
    """The newest draft and the files it is based on."""
    files = {"files": list(setup_documents)}
    task = setup_drafts.get("latest")
    if not task:
        return files | {"status": "none"}
    if not task.done():
        return files | {"status": "running"}
    if error := task.exception():
        return files | {"status": "failed", "error": str(error)}
    return files | {"status": "done", "draft": task.result()}


def require_setup() -> None:
    if missing := first_run.missing_setup():
        raise HTTPException(409, "finish the setup first: " + ", ".join(m.label.lower() for m in missing))


# Jobs and feedback

@app.get("/api/jobs")
def jobs():
    feedback, saved, other_ads = store.load_feedback(), store.load_jobs(), {}
    for j in saved:
        if main := j.get("duplicate_of"):
            other_ads.setdefault(main, []).append({k: j.get(k) for k in ("id", "url", "site", "company", "posted_by")})
    return [j | {"feedback": feedback.get(j["id"]), "company_key": store.company_key(j.get("company")),
                 "employer_label": store.employer_label(j),
                 "posted": store.posted_date(j), "other_ads": other_ads.get(j["id"], [])}
            for j in saved if not j.get("duplicate_of")]


@app.get("/api/companies")
def companies():
    return store.load_companies()


class Feedback(BaseModel):
    job_id: str
    status: str | None
    reason: str = ""
    score: int | None = None


@app.post("/api/feedback")
def feedback(f: Feedback):
    if not store.load_job(f.job_id):
        raise HTTPException(404, f"no job {f.job_id}")
    if f.status is not None and f.status not in STATUSES:
        raise HTTPException(400, f"status must be one of {sorted(STATUSES)}")
    return store.set_feedback(f.job_id, f.status, f.reason.strip(), f.score).get(f.job_id)


# Profile and proposals

@app.get("/api/profile")
def get_profile():
    return profile.load() | {"version": profile.version(), "needs_proposal": runner.needs_proposal()}


@app.get("/api/proposals")
def proposals():
    return [store.load_proposal(n) | {"review": store.load_review(n)} for n in reversed(store.proposal_numbers())]


def proposal_or_404(n: int) -> dict:
    proposal = store.load_proposal(n)
    if not proposal:
        raise HTTPException(404, f"no proposal {n}")
    return proposal


class Review(BaseModel):
    entry_id: str
    decision: str | None = None
    comment: str | None = None


@app.post("/api/proposals/{n}/review")
def review(n: int, r: Review):
    proposal = proposal_or_404(n)
    if proposal["status"] != "open":
        raise HTTPException(400, f"proposal {n} is {proposal['status']}")
    if r.entry_id not in {e["id"] for e in proposal["entries"]}:
        raise HTTPException(404, f"no entry {r.entry_id}")
    reviews = store.load_review(n)
    entry = reviews.get(r.entry_id, {"decision": "pending", "comment": ""})
    if r.decision is not None:
        entry["decision"] = r.decision
    if r.comment is not None:
        entry["comment"] = r.comment.strip()
    reviews[r.entry_id] = entry | {"at": store.now()}
    store.save_review(n, reviews)
    return reviews


async def profiler_call(label: str, coro):
    """Profiler calls take ~30-60 s; one at a time, and the UI shows that it is busy."""
    if active["busy"]:
        raise HTTPException(409, f"the profiler is busy: {active['busy']}")
    active["busy"] = label
    try:
        return await coro
    finally:
        active["busy"] = None


@app.post("/api/proposals/{n}/revise")
async def revise(n: int):
    require_setup()
    proposal_or_404(n)
    proposal, _ = await profiler_call(f"revising proposal {n}", runner.revise_proposal(n))
    return proposal | {"review": store.load_review(n)}


def resume_waiting_run() -> None:
    if (run := run_active()) and run.state["status"] == "awaiting_review":
        run.resume()


class ProfileEdit(BaseModel):
    op: Literal["add", "rephrase", "drop"]
    target: str | None = None     # insight id, for rephrase and drop
    text: str = ""
    section: str = "Wants"        # for add


@app.post("/api/profile/edit")
def edit_profile(e: ProfileEdit):
    """The user changes their preferences directly, without a proposal."""
    require_setup()
    if e.op != "drop" and not e.text.strip():
        raise HTTPException(400, "the insight needs text")
    try:
        profile.edit(e.op, e.target, e.text.strip(), e.section)
    except ValueError as err:
        raise HTTPException(404, str(err))
    return get_profile()


@app.post("/api/proposals/{n}/apply")
def apply(n: int):
    if proposal_or_404(n)["status"] != "open":
        raise HTTPException(400, f"proposal {n} is not open")
    lines = profile.apply_proposal(n)
    resume_waiting_run()
    return {"log": lines, "version": profile.version()}


@app.post("/api/proposals/{n}/dismiss")
def dismiss(n: int):
    proposal = proposal_or_404(n)
    store.save_proposal(proposal | {"status": "dismissed", "dismissed": store.now()})
    resume_waiting_run()
    return {"ok": True}


@app.post("/api/proposals")
async def new_proposal():
    """Update the profile from feedback now, without a hunt."""
    require_setup()
    if store.open_proposal():
        raise HTTPException(400, "review or dismiss the open proposal first")
    proposal, _ = await profiler_call("drafting a proposal", runner.make_proposal(None))
    return proposal


# Runs

class RunSettings(BaseModel):
    sites: list[str] = Field(min_length=1)       # sites to search
    pages: dict[str, int]                        # page budget per site and run
    scout_rise: float = Field(gt=0, le=1)        # scouts stop this far above the starting five-hour usage...
    scout_cap: float = Field(gt=0, le=1)         # ...or at this usage
    signed_in: bool = False                      # search and open jobs with the saved session (a few pages a day)


class RunRequest(BaseModel):
    mode: str = "review"   # review: profiler proposal first; current: search with the current profile
    headless: bool = False
    settings: RunSettings


@app.get("/api/run-settings")
def run_settings():
    return runner.load_settings() | {"max_pages": {s: runner.PAGES[s] for s in crawler.sites_for(store.load_location())}}


@app.post("/api/runs")
async def start_run(req: RunRequest):
    if run_active():
        raise HTTPException(409, f"run {active['run'].n} is still going")
    require_setup()
    cfg = req.settings
    cfg.pages = {site: max(1, min(cfg.pages.get(site, limit), limit)) for site, limit in runner.PAGES.items()}  # the safe per-run maximum stays in code
    store.write_json(store.RUN_SETTINGS, cfg.model_dump())
    run = runner.Run(mode=req.mode, headless=req.headless, sites=cfg.sites, pages=cfg.pages, scout_rise=cfg.scout_rise, scout_cap=cfg.scout_cap, signed_in=cfg.signed_in)
    active["run"], active["task"] = run, asyncio.create_task(run_in_background(run))
    return run.state


@app.post("/api/runs/continue")
def continue_run():
    """Let a run that waits for the review go on with the current profile; the proposal stays open."""
    run = run_active()
    if not run or run.state["status"] != "awaiting_review":
        raise HTTPException(400, "no run is waiting for a review")
    run.resume()
    return run.state


@app.post("/api/runs/stop")
def stop_run():
    """Cancel the running task: agents and browsers are closed, what was saved so far stays."""
    if not run_active():
        raise HTTPException(400, "no run is going")
    active["task"].cancel()
    return {"stopping": True}


@app.get("/api/runs")
def runs():
    return [{k: v for k, v in store.load_run(n).items() if k != "log"} for n in reversed(store.run_numbers())]


@app.get("/api/runs/current")
def current_run():
    run = run_active()
    state = run.state if run else store.last_run()
    return {"run": state, "active": bool(run), "busy": active["busy"]}


@app.get("/api/runs/{n}")
def get_run(n: int):
    return store.load_run(n) or {}


# Sites: sessions and pauses

@app.get("/api/sites")
def sites():
    out = {}
    for site in crawler.sites_for(store.load_location()):
        session = store.SESSIONS / f"{site}.json"
        state = crawler.site_state(site)
        out[site] = {"session": session.exists(), "session_saved": datetime.fromtimestamp(session.stat().st_mtime, timezone.utc).isoformat(timespec="seconds") if session.exists() else None,
                     "blocked_until": (until := crawler.blocked_until(site)), "error": {k: state.get(k) for k in ("reason", "at", "evidence")} if until else None,
                     "signed_in_off": state.get("signed_in_off"), "signed_in_at": state.get("signed_in_at"),
                     "pages_today": crawler.pages_today(site),
                     "signed_search": hasattr(crawler.SITES[site], "parse_signed_search"),
                     "signing_in": site in signins and not signins[site].done(), "signin_failed": site in signins and signins[site].done() and (signins[site].exception() is not None or not signins[site].result())}
    return out


@app.post("/api/sites/{site}/login")
async def login(site: str):
    """Open Chrome at the site's sign-in page. The user signs in and closes the window; the session is then saved for the runs."""
    site_or_404(site)
    if run_active():
        raise HTTPException(409, "wait until the run has finished")
    if any(not t.done() for t in signins.values()):
        raise HTTPException(409, "a sign-in window is already open")
    signins[site] = asyncio.create_task(crawler.sign_in(site, log=lambda m: print(m, flush=True)))
    return {"ok": True, "message": f"Chrome opens for {site}. Sign in there, then close the window to save the session."}


def site_or_404(site: str) -> None:
    if site not in crawler.SITES:
        raise HTTPException(404, f"unknown site {site}")


@app.post("/api/sites/{site}/lift-pause")
def lift_pause(site: str):
    """The user judged a pause to be a false alarm (the stop's evidence is shown in the app)."""
    site_or_404(site)
    crawler.lift_pause(site)
    return sites()[site]


@app.post("/api/sites/{site}/signed-in-on")
def signed_in_on(site: str):
    site_or_404(site)
    crawler.signed_in_on(site)
    return sites()[site]
