"""Token budget: scouts stop at +25 points or 60% of the five-hour limit; grading and company research stop at 85%."""
import asyncio
from types import SimpleNamespace

import pytest
from claude_agent_sdk import RateLimitEvent, RateLimitInfo

from job_hunter import agents, runner
from job_hunter.utils import store_utils as store
from job_hunter.utils.location_utils import Location
from tests.test_gate import FakeCrawler


@pytest.fixture(autouse=True)
def clear_usage():
    agents.USAGE.clear()


def set_usage(x):
    agents.USAGE.update(utilization=x, resets_at=1796242800)


def scout_search(run):
    tools = {t.name: t for t in agents.scout_tools(FakeCrawler(), {}, "ctx", run.scout_stop)}
    return asyncio.run(tools["search"].handler({"keywords": "llm"}))["content"][0]["text"]


def test_ask_reads_usage_from_the_rate_limit_event():
    raw = {"unifiedWindows": {"five_hour": {"utilization": 0.21, "resetsAt": 1796242800, "status": "allowed"}}}
    agents.note_usage(RateLimitEvent(rate_limit_info=RateLimitInfo(status="allowed", raw=raw), uuid="u", session_id="s"))
    assert agents.usage() == 0.21 and agents.USAGE["resets_at"] == 1796242800


def test_scout_stops_at_the_absolute_cap():
    run = runner.Run()
    set_usage(0.61)
    assert scout_search(run).startswith("STOP: token budget reached (61% of the five-hour limit)")
    assert run.state["usage"]["start"] == 0.61


def test_scout_stops_after_a_rise_of_25_points_and_not_before():
    run = runner.Run()
    set_usage(0.30)
    assert run.scout_stop() is None
    set_usage(0.54)
    assert run.scout_stop() is None
    set_usage(0.56)
    assert "56%" in run.scout_stop()
    assert run.state["usage"] | {"resets_at": None} == {"start": 0.30, "end": 0.56, "resets_at": None}


def test_no_usage_known_means_no_stop():
    assert runner.Run().scout_stop() is None


def test_grading_starts_no_batch_above_the_ceiling(monkeypatch):
    calls = []

    async def grade(*a, **kw):
        calls.append(1)
        return {"grades": []}, 0.0

    monkeypatch.setattr(agents, "grade", grade)
    store.save_job({"id": "li-1", "title": "a", "found": "2026-11-01"})
    run = runner.Run(mode="current")
    set_usage(0.86)
    asyncio.run(run.grade_step())
    assert calls == [] and "1 jobs left for the next run" in run.state["log"][-1]["msg"]
    set_usage(0.40)
    asyncio.run(run.grade_step())
    assert calls == [1]


def test_company_research_starts_none_above_the_ceiling(monkeypatch):
    calls = []

    async def research(*a, **kw):
        calls.append(1)
        raise AssertionError

    monkeypatch.setattr(agents, "research_company", research)
    asyncio.run(runner.research_companies([{"id": "li-1", "company": "Acme", "found": "x"}], Location(city="", country="Hungary"), halt=lambda: True, log=lambda *_: None))
    assert calls == []
