"""The Haiku gate: opened jobs are kept or dropped with a reason; dropped jobs are saved but not graded."""
import asyncio
from types import SimpleNamespace

import pytest

from job_hunter import agents, crawler, runner
from job_hunter.utils import profile_utils as profile
from job_hunter.utils import store_utils as store
from job_hunter.utils.location_utils import Location

CONTEXT = "Must have: Python LLM work.\nAvoids: C++ networking."


class FakeCrawler:
    site, mod, run, pages, opened, max_jobs, stopped = "profession", SimpleNamespace(PREFIX="ph"), 5, 3, 3, 25, None
    location = Location(city="Budapest", country="Hungary")

    async def open_job(self, job_id, source, saved=False):
        title = "NVIDIA C++ networking" if job_id == "ph-1" else "LLM Engineer"
        old = store.load_job(job_id) or {}
        job = {"id": job_id, "site": "profession", "title": title, "company": "Acme", "description": f"{title} role", "found": store.now()[:10]} | old
        store.save_job(job)
        return job


@pytest.fixture
def gated(monkeypatch):
    calls = []

    async def ask(text, schema=None, model=agents.MODEL, **kw):
        calls.append({"text": text, "model": model})
        keep = "C++" not in text.split("## The posting")[1]
        employer = "Globex" if "behalf of Globex" in text else "Acme"
        return {"keep": keep, "reason": "fits" if keep else "C++/RDMA networking, not Python LLM work", "employer": employer}, 0.001

    monkeypatch.setattr(agents, "ask", ask)
    return calls


def open_jobs(ids):
    run_log = {}
    tools = {t.name: t for t in agents.scout_tools(FakeCrawler(), run_log, CONTEXT, lambda: None)}
    out = asyncio.run(tools["open_jobs"].handler({"ids": ids}))
    return out["content"][0]["text"], run_log


def test_dropped_job_is_saved_with_reason_and_not_graded(gated):
    text, run_log = open_jobs(["ph-1", "ph-2"])
    assert "ph-1: dropped | NVIDIA C++ networking | Acme | C++/RDMA networking, not Python LLM work" in text
    assert "ph-2: kept | LLM Engineer | Acme" in text
    screen = store.load_job("ph-1")["screen"]
    assert screen["keep"] is False and screen["reason"].startswith("C++") and screen["model"] == agents.GATE_MODEL and screen["run"] == 5
    assert store.load_job("ph-2")["screen"]["keep"] is True
    assert {g["model"] for g in gated} == {agents.GATE_MODEL} and CONTEXT in gated[0]["text"]
    assert run_log["cost_usd"] == pytest.approx(0.002) and run_log["opened"] == ["ph-1", "ph-2"]
    assert [j["id"] for j in runner.Run().to_grade()] == ["ph-2"]


def test_jobs_the_user_saved_or_already_screened_are_not_gated(gated):
    store.save_job({"id": "ph-1", "saved_on_platform": True, "title": "x", "company": "y"})
    store.save_job({"id": "ph-2", "screen": {"keep": True, "reason": "earlier"}, "title": "x", "company": "y"})
    open_jobs(["ph-1", "ph-2"])
    assert gated == [] and "screen" not in store.load_job("ph-1")


def test_a_page_that_keeps_failing_does_not_end_the_batch(gated):
    class Flaky(FakeCrawler):
        async def open_job(self, job_id, source, saved=False):
            if job_id == "ph-1":
                raise crawler.PageFailed("profession: gave up on u (HTTP 503)")
            return await super().open_job(job_id, source, saved)

    run_log = {}
    tools = {t.name: t for t in agents.scout_tools(Flaky(), run_log, CONTEXT, lambda: None)}
    text = asyncio.run(tools["open_jobs"].handler({"ids": ["ph-1", "ph-2"]}))["content"][0]["text"]
    assert "ph-1: failed | profession: gave up on u (HTTP 503)" in text and "ph-2: kept" in text
    assert "stops" not in run_log


def test_a_failing_pick_does_not_end_the_picks():
    class Picky(FakeCrawler):
        opened = []

        async def picks(self):
            return {"saved": ["ph-1", "ph-2"]}

        async def open_job(self, job_id, source, saved=False):
            if job_id == "ph-1":
                raise crawler.PageFailed("gave up")
            self.opened.append(job_id)

    c = Picky()
    asyncio.run(runner.Run().open_picks(c, {}, CONTEXT))
    assert c.opened == ["ph-2"]


def test_gate_reason_reaches_the_profiler_when_the_user_likes_a_dropped_job(gated):
    open_jobs(["ph-1"])
    store.set_feedback("ph-1", "interesting", "actually relevant", None)
    assert "The gate dropped it: C++/RDMA networking" in runner.evidence_since(None)


def test_gate_context_is_base_plus_strict_sections():
    text = profile.sections("## Search\n\n- [P1] q\n\n## Must have\n\n- [P2] Python\n\n## Wants\n\n- [P3] fun\n\n## Avoids\n\n- [P4] C++\n", ["Must have", "Avoids", "Open questions"])
    assert "Python" in text and "C++" in text and "fun" not in text and "P1" not in text


def test_scout_prompt_holds_its_sites_yields_only(monkeypatch):
    seen = {}

    async def ask(text, **kw):
        seen.update(kw, text=text)
        return "done", 0.0

    monkeypatch.setattr(agents, "ask", ask)
    store.save_job({"id": "ph-1", "found_by": {"site": "profession", "query": {"keywords": "rag pipelines"}, "run": 1}})
    store.save_job({"id": "li-1", "found_by": {"site": "linkedin", "query": {"keywords": "agent evals"}, "run": 1}})
    yields = runner.site_yields("profession")
    asyncio.run(agents.scout(FakeCrawler(), "prefs", CONTEXT, yields, {}, lambda: None))
    assert "rag pipelines" in seen["text"] and "agent evals" not in seen["text"] and seen["effort"] == "medium"


def test_profiler_evidence_holds_the_search_yields():
    store.save_job({"id": "ph-1", "found_by": {"site": "profession", "query": {"keywords": "rag pipelines"}, "run": 1}, "screen": {"keep": False, "reason": "x"}})
    evidence = runner.evidence_since(None)
    assert "How the searches did" in evidence and "profession | keywords=rag pipelines" in evidence


ON_BEHALF = {"id": "ph-2", "site": "profession", "title": "LLM Engineer", "company": "Acme", "description": "On behalf of Globex we seek"}


def test_the_check_stores_the_real_employer(gated):
    store.save_job(ON_BEHALF)
    text, _ = open_jobs(["ph-2"])
    job = store.load_job("ph-2")
    assert job["company"] == "Globex" and job["posted_by"] == "Acme" and "employer" not in job["screen"]
    assert "ph-2: kept | LLM Engineer | Globex (via Acme)" in text


def test_picks_get_an_employer_but_are_never_screened(gated, monkeypatch):
    class Picks(FakeCrawler):
        async def picks(self):
            return {"saved": ["ph-1"]}

        async def open_job(self, job_id, source, saved=False):
            job = ON_BEHALF | {"id": job_id, "title": "NVIDIA C++ networking"}  # the check would drop it
            store.save_job(job)
            return job

    run = runner.Run()
    asyncio.run(run.open_picks(Picks(), {}, CONTEXT))
    job = store.load_job("ph-1")
    assert job["company"] == "Globex" and job["posted_by"] == "Acme" and "screen" not in job
    assert run.state["cost_usd"] == pytest.approx(0.001)
