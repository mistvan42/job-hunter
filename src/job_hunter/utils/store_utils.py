"""JSON files under the project root: jobs, companies, feedback, proposals, reviews, runs."""
import json
import os
import re
import unicodedata
from dataclasses import asdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Literal

from job_hunter.utils.location_utils import Location

ROOT = Path(os.environ.get("JOB_HUNTER_ROOT", Path(__file__).resolve().parents[3]))
DATA = ROOT / "data"
JOBS = DATA / "jobs"
COMPANIES = DATA / "companies"
PROPOSALS = DATA / "proposals"
RUNS = DATA / "runs"
SESSIONS = DATA / "sessions"
CHROME = DATA / "chrome"  # one Chrome profile per site, where the user signs in
GUEST = DATA / "guest"  # logged-out cookies kept between runs: one returning visitor, no account
FEEDBACK = DATA / "feedback.json"
SITE_STATE = DATA / "site_state.json"
RUN_SETTINGS = DATA / "run_settings.json"  # the options last used to start a run
PROFILE_LOG = DATA / "profile-log.md"
PROFILE_EDITS = DATA / "profile-edits.json"  # the user's direct edits of the preferences, oldest first
PREFERENCES = ROOT / "private" / "preferences.md"
BASE = ROOT / "private" / "base.md"
LOCATION = ROOT / "private" / "location.json"
RENAMED_COMPANY_FIELDS = {"employees_hungary": "employees_local", "revenue_hungary_usd": "revenue_local_usd", "budapest_office_role": "local_office_role"}

POSTED_AGO = re.compile(r"(\d+) (minute|hour|day|week|month|year)s? ago")
DAYS_PER_UNIT = {"minute": 0, "hour": 0, "day": 1, "week": 7, "month": 30, "year": 365}


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def read_json(path: Path, default=None):
    return json.loads(path.read_text()) if path.exists() else default


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def load_location() -> Location | None:
    data = read_json(LOCATION)
    return Location(**data) if data else None


def save_location(location: Location) -> None:
    write_json(LOCATION, asdict(location))


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2))
    tmp.replace(path)


# Jobs

def job_path(job_id: str) -> Path:
    return JOBS / f"{job_id}.json"


def load_job(job_id: str) -> dict | None:
    return read_json(job_path(job_id))


def save_job(job: dict) -> None:
    write_json(job_path(job["id"]), job)


def load_jobs() -> list[dict]:
    return [json.loads(p.read_text()) for p in sorted(JOBS.glob("*.json"))]


def known_ids() -> set[str]:
    return {p.stem for p in JOBS.glob("*.json")}


def update_job(job_id: str, fields: dict) -> dict:
    job = load_job(job_id) | fields
    save_job(job)
    return job


SUFFIXES = re.compile(r"\b(kft|zrt|nyrt|ltd|llc|inc|gmbh|plc|hungary|hungaria|magyarorszag|magyarorszagi|fioktelepe|f/m/d|m/f/d|all genders)\b")


def words(text: str) -> list[str]:
    """Lowercase ASCII words without legal suffixes and country words."""
    text = unicodedata.normalize("NFKD", text.lower()).encode("ascii", "ignore").decode()
    return re.findall(r"[a-z0-9]+", SUFFIXES.sub(" ", text))


def company_key(name: str) -> str:
    """File name for a company: "Diligent Governance Hungary Korlátolt Fe" (cut at 40 chars) -> diligent-governance."""
    return "-".join(words(re.sub(r"korl[aá]tolt.*", "", name or "", flags=re.I)))


def match_key(company: str | None, title: str | None) -> str:
    """Company + title: the same posting on two sites, reposted, or posted by a middleman."""
    return " ".join(words(f"{company or ''} {title or ''}"))


def posted_date(job: dict) -> str | None:
    """The day the ad was posted. A relative age ("2 weeks ago") was true on the day the job was found, so it is counted back from there."""
    if job.get("posted"):
        return job["posted"]
    age = POSTED_AGO.search(job.get("posted_ago") or "")
    if not age:
        return None
    return (date.fromisoformat(job["found"]) - timedelta(days=int(age[1]) * DAYS_PER_UNIT[age[2]])).isoformat()


def employer_fields(job: dict, employer: str | None) -> dict:
    """The job fields to update, given who the check says the person would work for.

    A name the ad doesn't contain is a guess, so it counts as not named.
    """
    poster = job.get("posted_by") or job.get("company")
    if employer and (employer == poster or company_key(employer) and company_key(employer) == company_key(poster)):
        return {}
    ad = " ".join(words(f"{job.get('title') or ''} {job.get('description') or ''}"))
    name = " ".join(words(employer or ""))
    named = name and f" {name} " in f" {ad} "
    return {"company": employer if named else None, "posted_by": poster}


def employer_label(job: dict) -> str:
    """Who the person would work for, and who posted the ad if that is someone else."""
    if not job.get("posted_by"):
        return job.get("company") or "employer not named"
    return f"{job.get('company') or 'employer not named'} (via {job['posted_by']})"


def mark_duplicates() -> list[tuple[str, str]]:
    """Point the copies of one job at its main card; returns the (copy, main) pairs that changed in this call.

    The main card is the best copy known so far, so it can move when a better one is found.
    """
    feedback, groups, pairs = load_feedback(), {}, []
    for job in load_jobs():
        groups.setdefault(match_key(job.get("company") or job.get("posted_by"), job.get("title")), []).append(job)
    for copies in groups.values():
        main = min(copies, key=lambda j: (j["id"] not in feedback, (j.get("screen") or {}).get("keep") is False,
                                          bool(j.get("posted_by")), j.get("found", ""), j["id"]))
        for job in copies:
            target = None if job is main else main["id"]
            if job.get("duplicate_of") != target:
                update_job(job["id"], {"duplicate_of": target})
                if target:
                    pairs.append((job["id"], target))
    return pairs


# Companies (researched once, shared by all their jobs)

def load_company(key: str) -> dict | None:
    return read_json(COMPANIES / f"{key}.json")


def save_company(company: dict) -> None:
    write_json(COMPANIES / f"{company['key']}.json", company)


def load_companies() -> dict:
    return {p.stem: json.loads(p.read_text()) for p in sorted(COMPANIES.glob("*.json"))}


def rename_old_company_fields() -> None:
    """Records researched when the app knew only Hungary name their local figures after it."""
    for company in load_companies().values():
        if "employees_hungary" not in company["info"]:
            continue
        info = {RENAMED_COMPANY_FIELDS.get(k, k): v for k, v in company["info"].items()}
        per = company["per_employee"]
        save_company(company | {"info": info, "per_employee": {"group": per["group"], "local": per["hungary"]}, "country": "Hungary"})


# Feedback (written by the web app; a Claude session that marks jobs for the user says so in `marked_by`)

def load_feedback() -> dict:
    """Every marked job, whoever marked it: these have left the review queue."""
    return read_json(FEEDBACK, {})


def load_user_reactions() -> dict:
    """Only what the user said themselves: the evidence of what they want. Marks from before `marked_by` are the user's."""
    return {job_id: f for job_id, f in load_feedback().items() if f.get("marked_by") != "claude"}


def set_feedback(job_id: str, status: str | None, reason: str = "", score: int | None = None,
                 marked_by: Literal["user", "claude"] = "user") -> dict:
    feedback = load_feedback()
    if status is None:
        feedback.pop(job_id, None)
    else:
        feedback[job_id] = {"status": status, "reason": reason, "score": score, "marked_by": marked_by, "at": now()}
    write_json(FEEDBACK, feedback)
    return feedback


# Proposals (profiler) and reviews (web app only)

def proposal_numbers() -> list[int]:
    return sorted(int(p.stem) for p in PROPOSALS.glob("*.json") if p.stem.isdigit())


def load_proposal(n: int) -> dict | None:
    return read_json(PROPOSALS / f"{n}.json")


def save_proposal(proposal: dict) -> None:
    write_json(PROPOSALS / f"{proposal['n']}.json", proposal)


def load_review(n: int) -> dict:
    return read_json(PROPOSALS / f"{n}.review.json", {})


def save_review(n: int, review: dict) -> None:
    write_json(PROPOSALS / f"{n}.review.json", review)


def open_proposal() -> dict | None:
    for n in reversed(proposal_numbers()):
        proposal = load_proposal(n)
        if proposal["status"] == "open":
            return proposal
    return None


# Runs

def run_numbers() -> list[int]:
    return sorted(int(p.stem) for p in RUNS.glob("*.json"))


def load_run(n: int) -> dict | None:
    return read_json(RUNS / f"{n}.json")


def save_run(run: dict) -> None:
    write_json(RUNS / f"{run['n']}.json", run)


def last_run() -> dict | None:
    numbers = run_numbers()
    return load_run(numbers[-1]) if numbers else None
