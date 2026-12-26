"""Share price refresh when Yahoo fails: what is retried and what stays stored."""
import asyncio
import io
import json
from email.message import Message
from urllib.error import HTTPError

import pytest

from job_hunter import runner
from job_hunter.utils import stock_utils as stocks
from job_hunter.utils import store_utils as store
from job_hunter.utils.location_utils import Location

OLD = {"ticker": "ACME", "points": [["2025-01-06", 1.0]], "change": 0.0, "fetched": "2025-01-06T00:00:00+00:00"}
CHART = {"chart": {"result": [{"meta": {"currency": "USD"}, "timestamp": [1764547200, 1765152000],
                               "indicators": {"quote": [{"close": [10.0, 12.0]}]}}]}}


def http_error(code):
    return HTTPError("https://example.invalid", code, "refused", Message(), None)


@pytest.fixture
def yahoo(monkeypatch):
    """Answers requests with the queued outcomes in turn; the last one repeats."""
    outcomes, requests = [], []

    def urlopen(request, timeout):
        requests.append(request.full_url)
        outcome = outcomes[min(len(requests), len(outcomes)) - 1]
        if isinstance(outcome, Exception):
            raise outcome
        return io.BytesIO(json.dumps(outcome).encode())

    monkeypatch.setattr(stocks, "urlopen", urlopen)
    monkeypatch.setattr(stocks, "RETRY_WAITS_S", (0, 0), raising=False)
    return outcomes, requests


def refresh(stock):
    """Refresh an already researched company that has this stored share price; return what is stored after."""
    store.save_company({"key": "acme", "name": "Acme", "researched": store.now(), "info": {"ticker": "ACME"}, "stock": stock})
    jobs = [{"id": "li-1", "company": "Acme", "found": "x"}]
    asyncio.run(runner.research_companies(jobs, Location(city="", country="Hungary"), log=lambda *_: None))
    return store.load_company("acme")["stock"]


@pytest.mark.parametrize("error", [http_error(502), http_error(429), TimeoutError(), ConnectionResetError()])
def test_passing_failure_is_retried(yahoo, error):
    outcomes, requests = yahoo
    outcomes.extend([error, CHART])
    assert refresh(None)["change"] == 0.2 and len(requests) == 2


@pytest.mark.parametrize("previous", [OLD, None])
def test_lasting_outage_leaves_the_stored_share_price(yahoo, previous):
    outcomes, requests = yahoo
    outcomes.append(http_error(503))
    assert refresh(previous) == previous and len(requests) == 3


def test_unknown_ticker_is_recorded_without_retry(yahoo):
    outcomes, requests = yahoo
    outcomes.append(http_error(404))
    assert "404" in refresh(None)["error"] and len(requests) == 1
