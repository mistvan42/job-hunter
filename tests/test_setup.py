"""A fresh clone, and a user outside Hungary."""
import asyncio

import pytest
from fastapi.testclient import TestClient

from job_hunter import agents, cli, crawler, first_run, runner, server
from job_hunter.utils import store_utils as store
from job_hunter.utils.location_utils import Location
from tests.test_runner import company_info, fakes, figure  # noqa: F401  (fixture)

DUBLIN = Location(city="Dublin", country="Ireland")
ANSWERS = {"location": {"city": " Dublin ", "country": "Ireland"}, "experience": "Ten years of nursing.",
           "preferences": {"Search": "ward manager\n\n", "Wants": "Day shifts\nA small team"}}


@pytest.fixture
def fresh_clone():
    for path in (store.BASE, store.PREFERENCES, store.LOCATION):
        path.unlink(missing_ok=True)


@pytest.fixture
def client():
    server.active.update(run=None, task=None, busy=None)
    with TestClient(server.app) as c:
        yield c


def missing(client):
    return {item["key"] for item in client.get("/api/setup").json()["missing"]}


def test_fresh_clone_loads_and_refuses_to_run(fresh_clone, client):
    for url in ("/api/jobs", "/api/companies", "/api/profile", "/api/proposals", "/api/runs", "/api/runs/current", "/api/sites", "/api/run-settings", "/api/setup"):
        assert client.get(url).status_code == 200, url
    assert missing(client) == {"location", "experience", "preferences"}
    settings = {"sites": ["linkedin"], "pages": {"linkedin": 1}, "scout_rise": 0.1, "scout_cap": 0.5}
    assert client.post("/api/runs", json={"mode": "current", "settings": settings}).status_code == 409
    assert client.post("/api/proposals").status_code == 409


def test_missing_tools_are_reported_with_a_fix(client, monkeypatch):
    monkeypatch.setattr(first_run, "claude_signed_in", lambda: False)
    monkeypatch.setattr(first_run, "chrome_installed", lambda: False)
    items = client.get("/api/setup").json()["missing"]
    assert {i["key"] for i in items} == {"claude", "chrome"} and all(i["fix"] for i in items)


def test_completing_setup(fresh_clone, client):
    assert client.post("/api/setup", json=ANSWERS).status_code == 200
    assert missing(client) == set()
    assert store.load_location() == DUBLIN
    assert store.BASE.read_text() == "Ten years of nursing.\n"
    sections = client.get("/api/profile").json()["sections"]
    assert [i["text"] for i in sections["Wants"]] == ["Day shifts", "A small team"]
    assert [i["id"] for i in sections["Search"]] == ["P1"] and sections["Avoids"] == []


def test_setup_never_overwrites_the_profile(client):
    before = store.BASE.read_text(), store.PREFERENCES.read_text()
    client.post("/api/setup", json=ANSWERS)
    assert (store.BASE.read_text(), store.PREFERENCES.read_text()) == before
    assert store.load_location() == DUBLIN  # the location can be changed any time


def test_setup_needs_a_country(client):
    assert client.post("/api/setup", json={"location": {"city": "Dublin", "country": " "}}).status_code == 422


def test_cli_run_refuses_until_set_up(fresh_clone, capsys):
    with pytest.raises(SystemExit):
        cli.run(type("Args", (), {"site": None, "pages": None, "headless": True})())
    assert "location" in capsys.readouterr().out.lower()


def test_another_country(client, fakes):  # noqa: F811
    store.save_location(DUBLIN)
    assert set(client.get("/api/sites").json()) == {"linkedin"}
    assert set(client.get("/api/run-settings").json()["max_pages"]) == {"linkedin"}
    asyncio.run(runner.Run(mode="current", sites=list(crawler.SITES)).execute())
    assert fakes["scout"] == ["linkedin"]
    url = crawler.SITES["linkedin"].search_url("nurse", **crawler.SITES["linkedin"].search_params(DUBLIN))
    assert "Dublin%2C+Ireland" in url


def test_prompts_follow_the_location(monkeypatch):
    seen = []

    async def ask(text, schema=None, **kw):
        seen.append(text)
        return company_info("s"), 0.0

    monkeypatch.setattr(agents, "ask", ask)
    asyncio.run(agents.research_company("Globex", None, DUBLIN))
    seen.append(agents.site_help("linkedin", DUBLIN))
    for text in seen:
        assert "Ireland" in text and "Budapest" not in text and "Hungar" not in text and "{{" not in text
    seen.clear()
    asyncio.run(agents.research_company("Globex", None, Location(city="", country="Hungary")))
    assert "opten.hu" in seen[0]


def test_old_company_records_are_renamed():
    old = {k: v for k, v in company_info("s").items() if not k.endswith(("_local", "_local_usd")) and k != "local_office_role"}
    old |= {"employees_hungary": figure(5), "revenue_hungary_usd": figure(9), "budapest_office_role": "R&D"}
    store.save_company({"key": "a", "name": "A", "info": old, "per_employee": {"group": None, "hungary": None}})
    store.rename_old_company_fields()
    record = store.load_company("a")
    assert record["country"] == "Hungary" and record["per_employee"] == {"group": None, "local": None}
    assert record["info"]["employees_local"]["value"] == 5 and record["info"]["local_office_role"] == "R&D"
    assert not any("hungary" in k or "budapest" in k for k in record["info"])


@pytest.mark.parametrize("city, country", [("Dublin", "Ireland"), ("münchen", "germany"), ("Wien", "Austria"), ("", "Hungary")])
def test_a_real_place_is_accepted(client, city, country):
    saved = client.post("/api/setup", json={"location": {"city": city, "country": country}})
    assert saved.status_code == 200
    assert store.load_location() == Location(city=city, country=country.title())  # the country as the list spells it


@pytest.mark.parametrize("city, country, said", [
    ("Dublin", "Hungary", "No Dublin in Hungary. Found in: Ireland"),
    ("Xyzzyville", "Hungary", "leave the city empty"),
    ("", "Narnia", "Unknown country: Narnia"),
    ("Dublin", " ", "country"),
])
def test_an_impossible_place_is_refused(client, city, country, said):
    refused = client.post("/api/setup", json={"location": {"city": city, "country": country}, "experience": "x"})
    assert refused.status_code == 422 and said in refused.json()["detail"]
    assert store.load_location() == Location(city="Budapest", country="Hungary")


def test_setup_offers_the_country_names(client):
    assert {"Hungary", "Ireland", "United States"} <= set(client.get("/api/setup").json()["countries"])
