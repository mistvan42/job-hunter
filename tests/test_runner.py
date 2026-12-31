"""Run flow with fake agents and no browser."""
import asyncio

import pytest

from job_hunter import agents, crawler, runner
from job_hunter.utils import company_utils as companies
from job_hunter.utils import profile_utils as profile
from job_hunter.utils import store_utils as store
from job_hunter.utils.location_utils import Location

ENTRY = {"op": "add", "section": "Wants", "targets": [], "after": "Remote-friendly teams", "why": "said so", "sources": ["li-1"]}


@pytest.fixture
def fakes(monkeypatch):
    calls = {"propose": [], "scout": [], "grade": [], "research": [], "stock": [], "briefs": []}

    async def propose(base, prefs, evidence, history, seed, log=print):
        calls["propose"].append({"seed": seed, "evidence": evidence})
        return {"summary": "One change.", "entries": [ENTRY, {**ENTRY, "op": "drop", "targets": ["P99"]}]}, 0.1

    async def scout(c, prefs, gate_context, yields, site_log, scout_stop, log=print):
        calls["scout"].append(c.site)
        if c.site == "profession":
            raise RuntimeError("agent crashed")
        store.save_job({"id": "li-7", "site": "linkedin", "title": "LLM Engineer", "company": "Acme", "found": store.now()[:10], "description": "x"})
        return "ran 1 search", 0.2

    async def grade(base, prefs, jobs, log=print):
        calls["grade"].append([j["id"] for j in jobs])
        calls["briefs"].extend(j.get("company_brief") for j in jobs)
        return {"grades": [{"id": j["id"], "fit": 8, "why": "agents", "risks": "", "unknown": "", "research": "some", "remote": "hybrid", "wildcard": False} for j in jobs]}, 0.05

    class FakeBrowser:
        async def close(self):
            pass

    class FakePlaywright:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            pass

    async def launch(p, headless):
        return FakeBrowser()

    async def no_picks(self):
        return {}

    async def research_company(name, job_location, location, log=print):
        calls["research"].append(name)
        if name == "Broken":
            raise RuntimeError("agent failed: error_max_budget_usd")
        return company_info(f"{name}: listed software group", ticker="ACME"), 0.25

    def fetch(ticker):
        calls["stock"].append(ticker)
        return {"ticker": ticker, "currency": "USD", "points": [["2025-12-01", 10.0], ["2026-11-24", 12.0]], "change": 0.2}

    monkeypatch.setattr(agents, "research_company", research_company)
    monkeypatch.setattr(runner.stocks, "fetch", fetch)
    monkeypatch.setattr(agents, "propose", propose)
    monkeypatch.setattr(agents, "scout", scout)
    monkeypatch.setattr(agents, "grade", grade)
    monkeypatch.setattr(runner, "async_playwright", FakePlaywright)
    monkeypatch.setattr(crawler, "launch", launch)
    monkeypatch.setattr(crawler.Crawler, "picks", no_picks)
    return calls


def figure(value=None, year=None, basis="official"):
    return {"value": value, "year": year, "basis": basis, "source": None}


def company_info(summary, ticker=None, **figures):
    info = {k: None for k in agents.COMPANY_FIELDS} | {"summary": summary, "ticker": ticker, "countries_with_offices": []}
    return info | {k: figure() for k, v in agents.COMPANY_FIELDS.items() if v is agents.FIGURE} | figures


def test_review_run_waits_then_scouts_and_grades(fakes):
    async def scenario():
        run = runner.Run(mode="review")
        task = asyncio.create_task(run.execute())
        for _ in range(50):
            await asyncio.sleep(0.01)
            if run.state["status"] == "awaiting_review":
                break
        assert run.state["status"] == "awaiting_review" and fakes["scout"] == []
        proposal = store.load_proposal(run.state["proposal"])
        assert proposal["seed"] and [e["id"] for e in proposal["entries"]] == ["e1"]  # the entry naming P99 was dropped
        store.save_review(1, {"e1": {"decision": "accept"}})
        profile.apply_proposal(1)
        run.resume()
        return await task

    state = asyncio.run(scenario())
    assert state["status"] == "done"
    assert state["sites"]["profession"]["error"] == "RuntimeError: agent crashed"  # one site failing doesn't stop the other
    assert state["new_jobs"] == ["li-7"] and state["graded"] == 1
    assert store.load_job("li-7")["grade"]["version"] == 1
    assert "Remote-friendly teams" in store.PREFERENCES.read_text()


def test_current_mode_skips_profiler(fakes):
    state = asyncio.run(runner.Run(mode="current").execute())
    assert fakes["propose"] == [] and state["status"] == "done"


def test_no_new_feedback_no_proposal(fakes):
    store.save_proposal({"n": 1, "status": "applied", "feedback_until": store.now(), "entries": []})
    asyncio.run(runner.Run(mode="review").execute())
    assert fakes["propose"] == []


def test_new_feedback_triggers_proposal_with_evidence(fakes):
    store.save_proposal({"n": 1, "status": "applied", "feedback_until": "2026-01-01T00:00:00+00:00", "entries": []})
    store.save_job({"id": "li-3", "title": "Data Engineer", "company": "X", "site": "linkedin", "grade": {"fit": 7, "why": "python"}})
    store.set_feedback("li-3", "not_interested", "only pipelines, no LLMs", 2)

    async def scenario():
        run = runner.Run(mode="review")
        task = asyncio.create_task(run.execute())
        while run.state["status"] != "awaiting_review":
            await asyncio.sleep(0.01)
        run.resume()
        await task

    asyncio.run(scenario())
    assert not fakes["propose"][0]["seed"] and "only pipelines, no LLMs" in fakes["propose"][0]["evidence"]


def test_marks_made_by_claude_are_not_the_users_reactions():
    store.save_proposal({"n": 1, "status": "applied", "feedback_until": "2026-01-01T00:00:00+00:00", "entries": []})
    store.save_job({"id": "li-1", "title": "a", "company": "X", "site": "linkedin", "grade": {"fit": 2, "why": "no LLMs"}})
    store.save_job({"id": "li-2", "title": "b", "company": "Y", "site": "linkedin", "grade": {"fit": 8, "why": "agents"}})
    store.set_feedback("li-1", "not_interested", "low grade", marked_by="claude")
    assert not runner.needs_proposal() and "li-1" not in runner.evidence_since(None) and runner.prediction_check() is None
    assert [j["id"] for j in runner.Run(mode="current").to_grade()] == ["li-2"]  # a marked job still leaves the queue
    store.set_feedback("li-2", "applied", "great team")
    assert runner.needs_proposal()
    assert "great team" in runner.evidence_since(None) and "low grade" not in runner.evidence_since(None)
    store.set_feedback("li-1", "interesting", "I like it after all")  # the user's own reaction replaces the mark
    assert "I like it after all" in runner.evidence_since(None)


def test_the_grader_sees_the_profile_and_jobs_but_no_past_reactions(monkeypatch):
    seen = {}

    async def ask(text, schema=None, **kw):
        seen["text"] = text
        return {"grades": []}, 0.0

    monkeypatch.setattr(agents, "ask", ask)
    store.save_job({"id": "li-1", "title": "Past job"})
    store.set_feedback("li-1", "not_interested", "boring domain")
    asyncio.run(agents.grade("BASE FACTS", "PREFERENCE LINES", [{"id": "li-2", "title": "New job"}]))
    assert all(part in seen["text"] for part in ("BASE FACTS", "PREFERENCE LINES", "New job")) and "{{" not in seen["text"]
    assert "Past job" not in seen["text"] and "boring domain" not in seen["text"] and "reacted" not in seen["text"]


def test_stale_grades_are_redone_and_feedback_jobs_skipped(fakes):
    store.save_job({"id": "li-1", "title": "a", "found": "2026-11-01", "grade": {"fit": 5, "version": 0}})
    store.save_job({"id": "li-2", "title": "b", "found": "2026-11-02"})
    store.save_job({"id": "li-3", "title": "c", "found": "2026-11-03"})
    store.set_feedback("li-3", "applied")
    store.save_proposal({"n": 1, "status": "applied", "feedback_until": store.now(), "entries": []})  # version 1
    assert [j["id"] for j in runner.Run(mode="current").to_grade()] == ["li-2", "li-1"]


def test_revise_proposal(monkeypatch):
    store.save_proposal({"n": 1, "status": "open", "feedback_until": store.now(), "summary": "",
                         "entries": [{"id": "e1", "op": "add", "section": "Wants", "targets": [], "before": [], "after": "Startups", "why": "w", "sources": [], "history": []}]})
    store.save_review(1, {"e1": {"decision": "pending", "comment": "only AI startups"}})

    async def revise(base, prefs, entries, history, log=print):
        assert entries[0]["comment"] == "only AI startups"
        return {"entries": [{"id": "e1", "op": "add", "section": "Wants", "targets": [], "after": "AI startups", "why": "w2", "sources": ["user"], "reply": "Narrowed it.", "withdraw": False}]}, 0.1

    monkeypatch.setattr(agents, "revise", revise)
    proposal, _ = asyncio.run(runner.revise_proposal(1))
    e = proposal["entries"][0]
    assert e["after"] == "AI startups" and e["history"][0]["comment"] == "only AI startups" and e["history"][0]["reply"] == "Narrowed it."
    assert store.load_review(1)["e1"] == {"decision": "pending", "comment": "", "at": store.load_review(1)["e1"]["at"]}


def test_prediction_check():
    store.save_job({"id": "li-1", "grade": {"fit": 8}})
    store.save_job({"id": "li-2", "grade": {"fit": 8}})
    store.set_feedback("li-1", "applied", score=9)
    store.set_feedback("li-2", "not_interested", score=3)
    assert runner.prediction_check() == "Predictions vs. your feedback: 1/2 agree on worth-a-look (fit ≥ 7), average miss 3.0 points on 2 scored jobs."


def test_companies_researched_once_and_shared(fakes):
    store.save_job({"id": "li-1", "company": "Globex Kft.", "title": "a", "found": "2026-11-01"})
    store.save_job({"id": "ph-2", "company": "Globex", "title": "b", "found": "2026-11-02"})
    store.save_job({"id": "li-3", "company": "Broken", "title": "c", "found": "2026-11-03"})
    store.save_company({"key": "fresh", "name": "Fresh", "researched": store.now(), "info": company_info("x"), "per_employee": companies.derived(company_info("x")), "stock": None})
    store.save_job({"id": "li-4", "company": "Fresh", "title": "d", "found": "2026-11-04"})
    state = asyncio.run(runner.Run(mode="current").execute())
    assert sorted(fakes["research"]) == ["Acme", "Broken", "Globex"]  # one call per company; the fresh one is skipped
    assert "company broken: research failed" in " ".join(l["msg"] for l in state["log"]) and state["status"] == "done"
    globex = store.load_company("globex")
    assert globex["stock"]["change"] == 0.2 and globex["stock"]["fetched"] and fakes["stock"].count("ACME") == 2  # globex, acme
    assert "Globex: listed software group" in " ".join(b for b in fakes["briefs"] if b)  # the grader sees the company


def test_per_employee():
    info = company_info("s", revenue_global_usd=figure(24.2e9, 2025), employees_global=figure(24900, 2025),
                        revenue_local_usd=figure(46e6, 2025, "registry"), employees_local=figure(493, 2026, "press"))
    per = companies.derived(info)
    assert per["group"] == {"value": 971888, "year": 2025, "basis": "official", "note": ""}
    assert per["local"] == {"value": 93306, "year": 2025, "basis": "press", "note": "revenue 2025, staff 2026"}  # the weaker basis
    assert companies.derived(company_info("s"))["group"] is None
    assert "revenue/employee (group, official, 2025): $972k" in companies.brief({"info": info, "per_employee": per, "stock": None})


def test_research_prompt_holds_only_name_and_city(monkeypatch):
    seen = {}

    async def ask(text, schema=None, tools=None, **kw):
        seen.update(text=text, tools=tools, schema=schema)
        return company_info("s"), 0.2

    monkeypatch.setattr(agents, "ask", ask)
    asyncio.run(agents.research_company("Globex Kft.", "Budapest", Location(city="Budapest", country="Hungary")))
    assert '"Globex Kft."' in seen["text"] and "Budapest" in seen["text"] and "{{" not in seen["text"]
    assert seen["tools"] == ["WebSearch", "WebFetch"] and seen["schema"] is agents.COMPANY
    assert "agent evaluation" not in seen["text"]  # nothing from the profile


def test_an_unnamed_employer_is_not_researched(fakes):
    job = {"id": "li-1", "company": None, "posted_by": "JobBoard", "title": "a", "found": "2026-11-01"}
    assert asyncio.run(runner.research_companies([job], Location(city="Budapest", country="Hungary"))) == 0
    assert fakes["research"] == []


def test_the_grader_sees_who_posted_the_ad():
    assert '"posted_by": "JobBoard"' in agents.job_brief({"id": "li-1", "title": "a", "posted_by": "JobBoard"})
