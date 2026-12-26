import time

import pytest
from fastapi.testclient import TestClient

from job_hunter import crawler, runner, server
from job_hunter.utils import store_utils as store
from tests.test_runner import fakes  # noqa: F401  (fixture)


@pytest.fixture
def client():
    server.active.update(run=None, task=None, busy=None)
    with TestClient(server.app) as c:
        yield c


def test_index_and_jobs(client):
    store.save_job({"id": "li-1", "title": "LLM Engineer", "company": "A"})
    store.save_job({"id": "ph-2", "title": "LLM Engineer", "company": "A", "duplicate_of": "li-1"})
    assert "Job hunt" in client.get("/").text
    assert [(j["id"], j["company_key"]) for j in client.get("/api/jobs").json()] == [("li-1", "a")]
    store.save_company({"key": "a", "name": "A", "info": {"summary": "s"}})
    assert client.get("/api/companies").json()["a"]["info"]["summary"] == "s"


def test_feedback(client):
    store.save_job({"id": "li-1", "title": "t"})
    r = client.post("/api/feedback", json={"job_id": "li-1", "status": "applied", "reason": " team ", "score": 8})
    assert r.json()["reason"] == "team" and client.get("/api/jobs").json()[0]["feedback"]["status"] == "applied"
    assert client.post("/api/feedback", json={"job_id": "li-1", "status": "maybe"}).status_code == 400
    assert client.post("/api/feedback", json={"job_id": "li-404", "status": "applied"}).status_code == 404
    client.post("/api/feedback", json={"job_id": "li-1", "status": None})
    assert store.load_feedback() == {}


def test_review_and_apply(client):
    store.save_proposal({"n": 1, "status": "open", "feedback_until": store.now(), "summary": "s", "entries": [
        {"id": "e1", "op": "add", "section": "Avoids", "targets": [], "before": [], "after": "Consulting", "why": "w", "sources": []}]})
    client.post("/api/proposals/1/review", json={"entry_id": "e1", "decision": "accept"})
    client.post("/api/proposals/1/review", json={"entry_id": "e1", "comment": "fine"})
    assert store.load_review(1)["e1"]["decision"] == "accept" and store.load_review(1)["e1"]["comment"] == "fine"
    assert client.post("/api/proposals/1/review", json={"entry_id": "e9", "decision": "accept"}).status_code == 404
    assert client.post("/api/proposals/1/apply").json()["version"] == 1
    assert "Consulting" in store.PREFERENCES.read_text()
    assert client.post("/api/proposals/1/apply").status_code == 400
    profile = client.get("/api/profile").json()
    assert profile["version"] == 1 and any(i["text"] == "Consulting" for i in profile["sections"]["Avoids"])


OPTIONS = {"sites": ["linkedin"], "pages": {"linkedin": 999, "profession": 5}, "scout_rise": 0.1, "scout_cap": 0.5}


def wait_for(client, status, timeout=5):
    end = time.time() + timeout
    while time.time() < end:
        run = client.get("/api/runs/current").json()["run"]
        if run and run["status"] == status:
            return run
        time.sleep(0.05)
    raise AssertionError(f"run never reached {status}: {run}")


def test_run_waits_for_review_then_continues(client, fakes):  # noqa: F811
    run = client.post("/api/runs", json={"mode": "review", "settings": OPTIONS}).json()
    assert run["n"] == 1
    wait_for(client, "awaiting_review")
    assert client.post("/api/runs", json={"mode": "current", "settings": OPTIONS}).status_code == 409  # one run at a time
    client.post("/api/runs/continue")
    done = wait_for(client, "done")
    assert done["new_jobs"] == ["li-7"] and store.open_proposal()  # the proposal stays open for later
    assert client.get("/api/runs").json()[0]["status"] == "done"


def test_run_options_are_capped_saved_and_offered_next_time(client, fakes):  # noqa: F811
    assert client.get("/api/run-settings").json()["sites"] == list(runner.SETTINGS["sites"])
    client.post("/api/runs", json={"mode": "review", "settings": OPTIONS})
    run = server.active["run"]
    assert run.sites == ["linkedin"] and run.pages == {"linkedin": runner.PAGES["linkedin"], "profession": 5}
    assert (run.scout_rise, run.scout_cap) == (0.1, 0.5)
    saved = client.get("/api/run-settings").json()
    assert saved["sites"] == ["linkedin"] and saved["scout_cap"] == 0.5
    assert client.post("/api/runs", json={"mode": "review", "settings": OPTIONS | {"sites": []}}).status_code == 422


def test_apply_resumes_waiting_run(client, fakes):  # noqa: F811
    client.post("/api/runs", json={"mode": "review", "settings": OPTIONS})
    run = wait_for(client, "awaiting_review")
    client.post(f"/api/proposals/{run['proposal']}/dismiss")
    wait_for(client, "done")
    assert store.load_proposal(run["proposal"])["status"] == "dismissed"


def test_sites(client):
    sites = client.get("/api/sites").json()
    assert set(sites) == {"linkedin", "profession"} and sites["linkedin"]["session"] is False


def test_sites_report_an_error_only_while_blocked(client):
    crawler.stop_site("linkedin", "HTTP 429", signed_in=False, evidence={"status": 429})
    site = client.get("/api/sites").json()["linkedin"]
    assert site["blocked_until"] and site["error"]["reason"] == "HTTP 429" and site["error"]["evidence"] == {"status": 429} and site["error"]["at"]
    site = client.post("/api/sites/linkedin/lift-pause").json()
    assert site["blocked_until"] is None and site["error"] is None


def test_stop_cancels_the_run(client, fakes):  # noqa: F811
    client.post("/api/runs", json={"mode": "review", "settings": OPTIONS})
    wait_for(client, "awaiting_review")
    assert client.post("/api/runs/stop").status_code == 200
    stopped = wait_for(client, "stopped")
    assert stopped["finished"] and client.get("/api/runs/current").json()["active"] is False
    assert client.post("/api/runs/stop").status_code == 400  # nothing left to stop


def test_user_edits_profile_directly(client):
    v = client.get("/api/profile").json()["version"]
    added = client.post("/api/profile/edit", json={"op": "add", "section": "Wants", "text": "Budapest first"}).json()
    new = next(i for i in added["sections"]["Wants"] if i["text"] == "Budapest first")
    assert new["sources"] == ["user"] and added["version"] == v + 1  # stale grades get redone
    client.post("/api/profile/edit", json={"op": "rephrase", "target": new["id"], "text": "Budapest or remote"})
    assert "Budapest or remote" in store.PREFERENCES.read_text()
    assert client.post("/api/profile/edit", json={"op": "drop", "target": new["id"]}).json()["version"] == v + 3
    assert "Budapest or remote" not in store.PREFERENCES.read_text()
    assert client.post("/api/profile/edit", json={"op": "drop", "target": "P99"}).status_code == 404
    assert "Edited by the user" in store.PROFILE_LOG.read_text()


def test_sign_in(client, monkeypatch):
    async def sign_in(site, log=print):
        return site == "linkedin"

    monkeypatch.setattr(server.crawler, "sign_in", sign_in)
    server.signins.clear()
    with TestClient(server.app) as c:
        assert c.post("/api/sites/linkedin/login").status_code == 200
        time.sleep(0.2)
        assert c.get("/api/sites").json()["linkedin"]["signin_failed"] is False
        server.signins.clear()
        c.post("/api/sites/profession/login")
        time.sleep(0.2)
        assert c.get("/api/sites").json()["profession"]["signin_failed"] is True
    server.signins.clear()


def test_signed_in_option_reaches_the_run(client, fakes):  # noqa: F811
    client.post("/api/runs", json={"mode": "review", "settings": OPTIONS | {"signed_in": True}})
    assert server.active["run"].signed_in is True and client.get("/api/run-settings").json()["signed_in"] is True


def test_a_job_lists_its_other_ads(client):
    store.save_job({"id": "li-1", "title": "LLM Engineer", "company": "Globex", "url": "https://x/1", "site": "linkedin"})
    store.save_job({"id": "ph-2", "title": "LLM Engineer", "company": "Globex", "posted_by": "JobBoard", "url": "https://x/2", "site": "profession", "duplicate_of": "li-1"})
    [job] = client.get("/api/jobs").json()
    assert job["employer_label"] == "Globex"
    assert job["other_ads"] == [{"id": "ph-2", "url": "https://x/2", "site": "profession", "company": "Globex", "posted_by": "JobBoard"}]
