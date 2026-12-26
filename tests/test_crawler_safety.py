"""The rules that protect the user's accounts: rate limits and explicit blocks pause the site, other errors are retried a few times."""
import asyncio
from datetime import datetime, timezone

import pytest
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeout

from job_hunter import crawler
from job_hunter.utils import store_utils as store
from job_hunter.utils.location_utils import Location


class FakeResponse:
    def __init__(self, status, headers=None):
        self.status, self.headers = status, headers or {}


class Stall(PlaywrightTimeout):
    pass


class FakePage:
    def __init__(self, script):
        self.script, self.url, self.html, self.loads, self.times = list(script), "", "", 0, []

    async def goto(self, url, **_):
        if url == "about:blank":  # local, never reaches the site
            self.url, self.html = url, ""
            return None
        self.loads += 1
        self.times.append(asyncio.get_running_loop().time())
        step = self.script.pop(0)
        if isinstance(step, Stall):  # nothing arrived: the tab still shows what it showed before
            raise step
        if isinstance(step, Exception):
            self.url = url
            raise step
        status, self.url, self.html, *headers = step
        return FakeResponse(status, *headers)

    async def evaluate(self, _):
        return "FakeAgent/1.0"

    async def content(self):
        return self.html

    async def wait_for_timeout(self, _):
        pass


DUBLIN = Location(city="Dublin", country="Ireland")


def make(site, script, max_jobs=10, headless=True):
    c = crawler.Crawler(site, browser=None, max_jobs=max_jobs, run=1, headless=headless, location=DUBLIN, log=lambda *_: None)
    page = FakePage(script)

    async def tab(signed_in):
        return page
    c.tab = tab
    return c, page


@pytest.fixture(autouse=True)
def no_delay(monkeypatch):
    monkeypatch.setattr(crawler, "DELAY_S", {"linkedin": (0, 0), "profession": (0, 0)})
    monkeypatch.setattr(crawler, "SIGNED_IN_DELAY_S", (0, 0))
    monkeypatch.setattr(crawler, "RATE_LIMIT_WAITS_S", (0, 0))


def run(coro):
    return asyncio.run(coro)


OK = (200, "https://www.linkedin.com/jobs/search/", "<html>ok</html>")


@pytest.mark.parametrize("site, step, reason", [
    ("linkedin", (999, "https://www.linkedin.com/jobs/", ""), "HTTP 999"),
    ("linkedin", (403, "https://www.linkedin.com/jobs/", ""), "HTTP 403"),
    ("linkedin", (200, "https://www.linkedin.com/authwall?x", ""), "authwall"),
    ("linkedin", (200, "https://www.linkedin.com/jobs/", "<title>Security Verification</title>"), "security check"),
    ("profession", (403, "https://www.profession.hu/a", ""), "HTTP 403"),
    ("profession", (500, "https://www.profession.hu/a", "The URL you requested has been blocked"), "URL blocked"),
])
def test_block_pauses_site_and_never_retries(site, step, reason):
    c, page = make(site, [step, OK])
    with pytest.raises(crawler.Blocked, match=reason):
        run(c.load("u"))
    assert crawler.blocked_until(site)
    with pytest.raises(crawler.Blocked, match="paused"):
        run(c.load("u"))
    assert page.loads == 1  # the second call never touched the site


def limited(url="https://www.linkedin.com/jobs/", *headers):
    """A script of 429s: the first try and one retry after each wait."""
    return [(429, url, "", *headers)] * (len(crawler.RATE_LIMIT_WAITS_S) + 1)


def test_rate_limit_is_waited_out_and_retried():
    c, page = make("linkedin", limited()[:-1] + [OK])
    assert run(c.load("u"))[1] == OK[2]
    assert page.loads == len(crawler.RATE_LIMIT_WAITS_S) + 1 and crawler.blocked_until("linkedin") is None


def test_rate_limit_that_does_not_lift_pauses_site():
    c, page = make("linkedin", limited() + [OK])
    with pytest.raises(crawler.Blocked, match="HTTP 429"):
        run(c.load("u"))
    assert page.loads == len(crawler.RATE_LIMIT_WAITS_S) + 1 and crawler.blocked_until("linkedin")


TRANSIENT = [
    (503, "u", "<html></html>"),
    (500, "u", "<html></html>"),
    PlaywrightError("net::ERR_CONNECTION_REFUSED at https://www.linkedin.com"),
    Stall("Timeout 45000ms"),
]


@pytest.mark.parametrize("step", TRANSIENT)
def test_other_errors_are_retried(step):
    c, page = make("linkedin", [step] * crawler.RETRIES + [OK])
    assert run(c.load("u"))[1] == OK[2]
    assert page.loads == c.pages == crawler.pages_today("linkedin") == crawler.RETRIES + 1  # every attempt counts as a page
    assert crawler.blocked_until("linkedin") is None


@pytest.mark.parametrize("step", TRANSIENT)
def test_page_is_given_up_after_the_retries_without_a_pause(step):
    c, page = make("linkedin", [step] * (crawler.RETRIES + 1) + [OK])
    with pytest.raises(crawler.PageFailed):
        run(c.load("u"))
    assert page.loads == crawler.RETRIES + 1 and crawler.site_state("linkedin").get("blocked_until") is None
    assert run(c.load("other"))[1] == OK[2]


def test_a_block_during_the_retries_ends_them():
    c, page = make("linkedin", [(503, "u", "")] + limited("u") + [OK])
    with pytest.raises(crawler.Blocked, match="HTTP 429"):
        run(c.load("u"))
    assert page.loads == 1 + len(crawler.RATE_LIMIT_WAITS_S) + 1


def test_rate_limit_on_an_unreadable_page_is_still_a_rate_limit():
    class Busy(FakePage):
        async def content(self):
            raise PlaywrightError("Page.content: the page is navigating")

    c, page = make("linkedin", [])
    busy = Busy(limited("u") + [OK])

    async def tab(signed_in):
        return busy
    c.tab = tab
    with pytest.raises(crawler.Blocked, match="HTTP 429"):
        run(c.load("u"))
    assert busy.loads == len(crawler.RATE_LIMIT_WAITS_S) + 1


def test_stalled_retry_is_not_read_as_the_error_page_before_it():
    c, page = make("linkedin", [(503, "u", "<html>error</html>"), Stall("Timeout 45000ms"), OK])
    assert run(c.load("u"))[1] == OK[2] and page.loads == 3


def test_slow_pages_that_arrived_are_read_and_never_pause():
    slow = PlaywrightTimeout("Timeout 45000ms")
    c, page = make("profession", [slow] * 4)
    for url in "abcd":
        run(c.load(url))
    assert page.loads == 4 and crawler.blocked_until("profession") is None


def test_other_site_unaffected():
    c, _ = make("linkedin", [(999, "https://www.linkedin.com/", "")])
    with pytest.raises(crawler.Blocked):
        run(c.load("https://www.linkedin.com/"))
    assert crawler.blocked_until("profession") is None


def test_failing_signed_in_page_does_not_lose_the_others():
    write_session("linkedin")
    c, _ = make("linkedin", [(503, "u", "")] * (crawler.RETRIES + 1) + [(200, "https://www.linkedin.com/my-items/saved-jobs/", "currentJobId=4485639875")])
    assert run(c.picks()) == {"saved": ["li-4485639875"]}
    assert "signed_in_off" not in {k for k, v in crawler.site_state("linkedin").items() if v}


def test_run_budget_counts_opened_jobs_only():
    c, page = make("linkedin", [OK, OK, OK], max_jobs=2)
    run(c.load("u1"))
    run(c.load("u2"))
    run(c.load("u3"))  # searches and other pages are not the run budget: new jobs opened are
    c.opened = 2
    with pytest.raises(crawler.PageBudget):
        run(c.load("u4"))
    assert page.loads == 3


def write_session(site):
    store.SESSIONS.mkdir(parents=True, exist_ok=True)
    (store.SESSIONS / f"{site}.json").write_text("{}")


def test_signed_in_anomaly_switches_signed_in_off():
    write_session("linkedin")
    c, _ = make("linkedin", [(200, "https://www.linkedin.com/checkpoint/challenge/x", "")])
    with pytest.raises(crawler.Blocked):
        run(c.picks())
    assert "signed_in_off" in crawler.site_state("linkedin")
    assert crawler.signed_in_allowed("linkedin").startswith("switched off")


def test_expired_session_switches_signed_in_off():
    write_session("profession")
    c, _ = make("profession", [(200, "https://www.profession.hu/munkavallalo/belepes", "<html></html>")])
    assert run(c.picks()) == {}
    assert crawler.signed_in_allowed("profession").startswith("switched off")


def test_signed_in_at_most_once_a_day():
    write_session("linkedin")
    feed = (200, "https://www.linkedin.com/jobs/collections/recommended/", 'currentJobId=4485639875')
    c, page = make("linkedin", [feed, feed])
    assert run(c.picks()) == {"recommended": ["li-4485639875"], "saved": ["li-4485639875"]}
    c2, _ = make("linkedin", [feed])
    assert run(c2.picks()) == {}
    assert page.loads == 2


def test_no_session_no_signed_in_pages():
    c, page = make("linkedin", [OK])
    assert run(c.picks()) == {} and page.loads == 0


def test_stop_records_evidence_and_user_can_lift():
    c, _ = make("linkedin", [(999, "https://www.linkedin.com/jobs/view/1/?trk=x", "<title>Denied</title>")])
    with pytest.raises(crawler.Blocked):
        run(c.load("https://www.linkedin.com/jobs/view/1/"))
    assert crawler.site_state("linkedin")["evidence"] == {"url": "https://www.linkedin.com/jobs/view/1/", "status": 999, "title": "Denied", "signed_in": False,
                                                          "retry_after": None, "user_agent": "FakeAgent/1.0", "headless": True}
    crawler.lift_pause("linkedin")
    assert crawler.blocked_until("linkedin") is None


def test_loads_are_serialized_and_spaced(monkeypatch):
    monkeypatch.setattr(crawler, "DELAY_S", {"linkedin": (0.2, 0.2), "profession": (0, 0)})
    c, page = make("linkedin", [OK, OK, OK])

    async def three():
        await asyncio.gather(c.load("u1"), c.load("u2"), c.load("u3"))
    run(three())
    gaps = [b - a for a, b in zip(page.times, page.times[1:])]
    assert len(gaps) == 2 and all(g >= 0.19 for g in gaps)


def test_repeated_refusals_pause_longer_and_success_resets():
    def refuse_once():
        c, _ = make("linkedin", limited())
        with pytest.raises(crawler.Blocked):
            run(c.load("u"))

    def hours_paused():
        until = datetime.fromisoformat(crawler.blocked_until("linkedin"))
        return round((until - datetime.now(timezone.utc)).total_seconds() / 3600)

    refuse_once()
    assert hours_paused() == 12
    crawler.lift_pause("linkedin")
    refuse_once()
    assert hours_paused() == 24
    for _ in range(6):
        crawler.lift_pause("linkedin")
        refuse_once()
    assert hours_paused() == 24 * 7  # capped
    crawler.lift_pause("linkedin")
    c, _ = make("linkedin", [OK])
    run(c.load("u"))
    assert crawler.site_state("linkedin")["strikes"] == 0
    refuse_once()
    assert hours_paused() == 12


def test_evidence_has_retry_after_agent_and_headless():
    c, _ = make("linkedin", limited("https://www.linkedin.com/jobs/search/", {"retry-after": "3600"}), headless=False)
    with pytest.raises(crawler.Blocked):
        run(c.load("https://www.linkedin.com/jobs/search/"))
    e = crawler.site_state("linkedin")["evidence"]
    assert (e["retry_after"], e["user_agent"], e["headless"]) == ("3600", "FakeAgent/1.0", False)


class FakeContext:
    def __init__(self, kwargs):
        self.kwargs, self.saved = kwargs, None

    async def new_page(self):
        return FakePage([OK])

    async def storage_state(self, path):
        self.saved = path


class FakeBrowser:
    def __init__(self):
        self.contexts = []

    async def new_context(self, **kwargs):
        self.contexts.append(FakeContext(kwargs))
        return self.contexts[-1]


def test_guest_cookies_are_kept_between_runs():
    browser = FakeBrowser()
    c = crawler.Crawler("linkedin", browser, 5, 1, headless=True, location=DUBLIN, log=lambda *_: None)
    run(c.load("u"))
    guest = store.GUEST / "linkedin.json"
    assert browser.contexts[0].kwargs["storage_state"] is None and browser.contexts[0].saved == str(guest)
    guest.write_text("{}")
    c2 = crawler.Crawler("linkedin", browser, 5, 2, headless=True, location=DUBLIN, log=lambda *_: None)
    run(c2.load("u"))
    assert browser.contexts[1].kwargs["storage_state"] == str(guest)


def test_job_remembers_the_query_that_found_it(fixture_html):
    search, job_page = fixture_html("li_search.html"), fixture_html("li_job.html")
    c, _ = make("linkedin", [(200, "https://www.linkedin.com/jobs/search/", search), (200, "u", job_page), (200, "u", search), (200, "u", job_page), (200, "u", job_page)])
    query = {"keywords": "LLM", "remote": True}
    job_id = run(c.search(**query))[0]["id"]
    assert run(c.open_job(job_id, source="scout:linkedin"))["found_by"] == {"site": "linkedin", "query": query, "run": 1}
    run(c.search(keywords="other"))  # a later search finds the same job again
    c.run, pages = 2, c.pages
    assert run(c.open_job(job_id, source="scout:linkedin"))["found_by"] == {"site": "linkedin", "query": query, "run": 1}
    assert c.pages == pages and c.opened == 1  # a job already saved costs no page and is not counted again
    assert run(c.open_job("li-9", source="picks:linkedin", saved=True))["found_by"]["query"] == {"picks": "saved"}


def test_page_still_redirecting_is_read_after_a_moment():
    class Busy(FakePage):
        async def content(self):
            self.busy = getattr(self, "busy", 0) + 1
            if self.busy < 3:
                raise PlaywrightError("Page.content: Unable to retrieve content because the page is navigating and changing the content.")
            return "<html>done</html>"

    assert run(crawler.read(Busy([]))) == "<html>done</html>"


def test_sign_in_opens_plain_chrome_then_imports_the_session(monkeypatch):
    seen = {}

    class Proc:
        async def wait(self):
            seen["closed"] = True

    async def spawn(*args):
        seen["args"] = args
        return Proc()

    async def import_session(site, profile_dir, log=print):
        seen["import"] = (site, profile_dir, seen.get("closed"))
        return True

    monkeypatch.setattr(crawler.asyncio, "create_subprocess_exec", spawn)
    monkeypatch.setattr(crawler, "import_session", import_session)
    assert run(crawler.sign_in("linkedin", log=lambda *_: None))
    assert seen["args"][0] == "google-chrome" and seen["args"][-1] == "https://www.linkedin.com/login" and not any("remote-debugging" in a or "enable-automation" in a for a in seen["args"])
    assert seen["import"] == ("linkedin", str(store.CHROME / "linkedin"), True)  # only after the window closed


SIGNED_PAGE = '<div componentkey="job-card-component-ref-4497305710"><p><span aria-hidden="true">AI Engineer</span></p><p>Acme</p><p>Budapest</p></div>'


def test_signed_in_search_uses_the_signed_in_tab():
    c, page = make("linkedin", [(200, "https://www.linkedin.com/jobs/search-results/", SIGNED_PAGE)] * 3)
    c.signed, tabs = True, []
    original = c.tab

    async def tab(signed_in):
        tabs.append(signed_in)
        return await original(signed_in)

    c.tab = tab
    assert [x["id"] for x in run(c.search(keywords="llm"))] == ["li-4497305710"]
    run(c.search(keywords="rag"))
    assert tabs == [True, True]


def test_signed_in_search_with_an_expired_session_switches_signed_in_off():
    c, _ = make("linkedin", [(200, "https://www.linkedin.com/uas/login", "<html>sign in</html>")])
    c.signed = True
    with pytest.raises(crawler.Blocked):
        run(c.search(keywords="llm"))
    assert "session expired" in crawler.site_state("linkedin")["signed_in_off"]


def test_sign_in_check_window_explains_itself_on_every_page(monkeypatch):
    events = []

    class CheckPage(FakePage):
        async def goto(self, url, **_):
            events.append(("goto", url))
            self.url = url

    class Context:
        pages = [CheckPage([])]

        async def add_init_script(self, script):  # runs on every page load, redirects included
            events.append(("script", script))

        async def storage_state(self, path):
            pass

        async def close(self):
            pass

    class Chromium:
        async def launch_persistent_context(self, *_, **__):
            return Context()

    class Playwright:
        chromium = Chromium()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            pass

    monkeypatch.setattr(crawler, "async_playwright", Playwright)
    assert run(crawler.import_session("linkedin", "profile", log=lambda *_: None))
    assert [kind for kind, _ in events] == ["script", "goto"]
    assert "closes by itself" in events[0][1]


def test_a_middlemans_saved_ad_does_not_make_the_employers_own_ad_known():
    store.save_job({"id": "li-1", "company": "Globex", "posted_by": "JobBoard", "title": "AI Engineer", "found": "2026-11-01"})
    cards = "".join(f'<div class="base-search-card" data-entity-urn="urn:li:jobPosting:{n}"><h3 class="base-search-card__title">AI Engineer</h3>'
                    f'<h4 class="base-search-card__subtitle">{company}</h4></div>'
                    for n, company in ((2, "JobBoard"), (3, "Globex")))
    c, _ = make("linkedin", [(200, "https://www.linkedin.com/jobs/search/", cards)])
    found = run(c.search(keywords="AI"))
    assert [(card["company"], card["known"] or None) for card in found] == [("JobBoard", "li-1"), ("Globex", None)]
