"""Paced browser access to the job sites, and the sign-in flow that saves sessions.

All pacing, retry and block handling lives here, in code, so no agent can speed a site up.
"""
import asyncio
import random
import re
from datetime import datetime, timedelta, timezone

from playwright.async_api import Browser, Page, async_playwright
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeout

from job_hunter.utils import linkedin_utils, profession_utils
from job_hunter.utils import store_utils as store
from job_hunter.utils.location_utils import Location

SITES = {"linkedin": linkedin_utils, "profession": profession_utils}
CHROME = "google-chrome"

# The user's accounts are at stake: a refused page can get a profile restricted. So every limit errs on the slow side.
DELAY_S = {"linkedin": (35, 45), "profession": (35, 45)}  # between public pages on one site (house_hunter: 5-10 s got blocked, 12-20 s held)
SIGNED_IN_DELAY_S = (35, 45)    # before each signed-in page
SIGNED_IN_EVERY_H = 24          # the user's picks: signed-in pages at most once a day per site
PAUSE_HOURS = 12                # a site that rate-limited or blocked us is left alone this long; doubles with each time in a row
MAX_PAUSE_HOURS = 24 * 7
RATE_LIMIT_WAITS_S = (60, 120, 240, 480, 960)  # HTTP 429 is waited out this long before each retry; if the last retry is limited too, the site is paused
RETRIES = 5                     # further tries of a page after any other error, each paced and counted like a new page
LOAD_TIMEOUT_MS = 45000         # profession.hu's third-party scripts can stall `domcontentloaded`; the page is there anyway

# The window that checks a fresh sign-in opens right after the user closed one, so it says what it is.
SIGN_IN_CHECK_NOTICE_JS = """
if (window === window.top) {
    // this script runs before the page has any elements, so the notice waits for them
    document.addEventListener("DOMContentLoaded", () => {
        const notice = document.createElement("div");
        notice.textContent = "job-hunter is checking your sign-in. Please don't close this window: it closes by itself in a few seconds.";
        notice.style.cssText = "position:fixed;top:0;left:0;right:0;z-index:2147483647;padding:20px;background:#ffd54f;color:#000;font:600 18px sans-serif;text-align:center";
        document.documentElement.appendChild(notice);
    });
}
"""


class Blocked(Exception):
    pass


class RateLimited(Exception):
    """HTTP 429 on one try: `args` are the arguments of `Crawler.refuse`, used if the waits run out."""


class PageBudget(Exception):
    pass


class PageFailed(Exception):
    pass


def sites_for(location: Location | None) -> list[str]:
    """The sites that have jobs for this location; all of them while it is not set yet."""
    return [site for site, mod in SITES.items() if location is None or mod.serves(location)]


def site_state(site: str) -> dict:
    return store.read_json(store.SITE_STATE, {}).get(site, {})


def set_site_state(site: str, **fields) -> None:
    state = store.read_json(store.SITE_STATE, {})
    state[site] = state.get(site, {}) | fields
    store.write_json(store.SITE_STATE, state)


def hours_from_now(hours: float) -> str:
    return (datetime.now(timezone.utc) + timedelta(hours=hours)).isoformat(timespec="seconds")


def blocked_until(site: str) -> str | None:
    until = site_state(site).get("blocked_until")
    return until if until and until > store.now() else None


def stop_site(site: str, reason: str, signed_in: bool, evidence: dict | None = None) -> None:
    """Pause the site; an anomaly on a signed-in page also switches signed-in use off until the user turns it back on."""
    strikes = site_state(site).get("strikes", 0) + 1  # refusals since the last good page
    hours = min(PAUSE_HOURS * 2 ** (strikes - 1), MAX_PAUSE_HOURS)
    fields = {"blocked_until": hours_from_now(hours), "reason": reason, "at": store.now(), "evidence": evidence, "strikes": strikes}
    if signed_in:
        fields["signed_in_off"] = f"{reason} ({store.now()[:16]})"
    set_site_state(site, **fields)


def lift_pause(site: str) -> None:
    """The user unpaused the site; `strikes` stays, so a new refusal pauses longer."""
    set_site_state(site, blocked_until=None, lifted=store.now())


def signed_in_on(site: str) -> None:
    """The user turned signed-in use back on after checking the account is fine."""
    set_site_state(site, signed_in_off=None)


def pages_today(site: str) -> int:
    day = site_state(site).get("day", {})
    return day.get("count", 0) if day.get("date") == store.now()[:10] else 0


def signed_search_allowed(site: str) -> str | None:
    """None if this run may search the site signed in, else why not."""
    if not hasattr(SITES[site], "parse_signed_search"):
        return "no signed-in search for this site"
    if not has_session(site):
        return "no saved session"
    if off := site_state(site).get("signed_in_off"):
        return f"switched off after: {off}"
    return None


def has_session(site: str) -> bool:
    return (store.SESSIONS / f"{site}.json").exists()


def signed_in_allowed(site: str) -> str | None:
    """None if signed-in pages may be opened now, else the reason they may not."""
    state = site_state(site)
    if not has_session(site):
        return "no saved session"
    if state.get("signed_in_off"):
        return f"switched off after: {state['signed_in_off']}"
    if (last := state.get("signed_in_at")) and last > (datetime.now(timezone.utc) - timedelta(hours=SIGNED_IN_EVERY_H)).isoformat():
        return f"already opened in the last {SIGNED_IN_EVERY_H} h"
    return None


async def launch(playwright, headless: bool) -> Browser:
    return await playwright.chromium.launch(channel="chrome", headless=headless)


async def read(page: Page) -> str:
    """The page's HTML; a page that is still redirecting itself after domcontentloaded needs a moment (the block checks run on the result)."""
    for _ in range(3):
        try:
            return await page.content()
        except PlaywrightError as e:
            if "navigating" not in str(e):
                raise
            await page.wait_for_timeout(2000)
    return await page.content()


class Crawler:
    """One site: a logged-out tab for searches and job pages, a signed-in tab only for the user's picks.

    An explicit block stops the site for PAUSE_HOURS and raises Blocked, with no retry. A rate limit (429) is first
    waited out (RATE_LIMIT_WAITS_S) and the page tried again; only when every wait fails does the site stop.
    Any other error is retried RETRIES times, then raises PageFailed for that page only.
    """

    def __init__(self, site: str, browser: Browser, max_jobs: int, run: int, headless: bool, location: Location, log=print, signed_search: bool = False):
        self.site, self.mod, self.browser, self.location = site, SITES[site], browser, location
        self.max_jobs, self.run, self.headless, self.log, self.signed = max_jobs, run, headless, log, signed_search  # signed: search and open jobs with the saved session
        self.lock, self.agent, self.contexts = asyncio.Lock(), None, {}  # one page at a time, whatever the agent asks for
        self.pages, self.opened, self.last_load, self.urls, self.cards, self.tabs = 0, 0, 0.0, {}, {}, {}  # pages loaded; new jobs opened (the run budget)
        self.stopped = None  # set by the scout tools after the first Blocked / PageBudget

    async def tab(self, signed_in: bool) -> Page:
        if signed_in not in self.tabs:
            state = store.SESSIONS / f"{self.site}.json" if signed_in else self.guest_file
            context = await self.browser.new_context(storage_state=str(state) if state.exists() else None, locale="en-US")
            self.contexts[signed_in], self.tabs[signed_in] = context, await context.new_page()
        return self.tabs[signed_in]

    @property
    def guest_file(self):
        return store.GUEST / f"{self.site}.json"

    def refuse(self, reason: str, signed_in: bool, url: str, status: int | None = None, html: str = "", retry_after: str | None = None):
        title = re.search(r"<title[^>]*>(.*?)</title>", html, re.S | re.I)
        evidence = {"url": url.split("?")[0], "status": status, "title": title[1].strip()[:120] if title else None, "signed_in": signed_in,
                    "retry_after": retry_after, "user_agent": self.agent, "headless": self.headless}
        stop_site(self.site, reason, signed_in, evidence)
        self.log(f"{self.site}: STOPPED ({reason}) at {evidence}; paused until {site_state(self.site)['blocked_until']}" + (", signed-in use switched off" if signed_in else ""))
        return Blocked(f"{self.site} stopped: {reason}")

    async def load(self, url: str, signed_in: bool = False, render_ms: int = 0) -> tuple[str, str]:
        async with self.lock:  # held across the waits and the loads, so pages never go out in a burst
            attempt = limited = 0
            while True:
                try:
                    return await self.attempt(url, signed_in, render_ms)
                except RateLimited as e:
                    if limited == len(RATE_LIMIT_WAITS_S):
                        raise self.refuse(*e.args)
                    self.log(f"{self.site}: rate limited (HTTP 429), waiting {RATE_LIMIT_WAITS_S[limited]} s before trying again: {url}")
                    await asyncio.sleep(RATE_LIMIT_WAITS_S[limited])
                    limited += 1
                except (PlaywrightError, PageFailed) as e:  # timeouts, connection errors, HTTP errors that are no block
                    error = str(e).splitlines()[0][:120]
                    attempt += 1
                    self.log(f"{self.site}: attempt {attempt}/{RETRIES + 1} failed ({error}): {url}")
                    if attempt > RETRIES:
                        raise PageFailed(f"{self.site}: gave up on {url} after {RETRIES + 1} attempts ({error})")

    async def attempt(self, url: str, signed_in: bool, render_ms: int) -> tuple[str, str]:
        if until := blocked_until(self.site):
            raise Blocked(f"{self.site} paused until {until}")
        if self.opened >= self.max_jobs:
            raise PageBudget(f"{self.site}: job budget used up ({self.opened} new jobs opened this run)")
        delay = SIGNED_IN_DELAY_S if signed_in else DELAY_S[self.site]
        wait = self.last_load + random.uniform(*delay) - asyncio.get_running_loop().time()
        if wait > 0:
            await asyncio.sleep(wait)
        page = await self.tab(signed_in)
        self.agent = self.agent or await page.evaluate("navigator.userAgent")
        if page.url == url:
            await page.goto("about:blank")  # so a load that never arrives can't pass off the previous try's page
        before, status, retry_after = page.url, None, None
        set_site_state(self.site, day={"date": store.now()[:10], "count": pages_today(self.site) + 1})
        self.pages += 1
        try:
            response = await page.goto(url, wait_until="domcontentloaded", timeout=LOAD_TIMEOUT_MS)
            status, retry_after = (response.status, response.headers.get("retry-after")) if response else (None, None)
        except PlaywrightTimeout:
            if page.url == before:
                raise
            self.log(f"{self.site}: slow page, reading it anyway: {url}")
        finally:
            self.last_load = asyncio.get_running_loop().time()
        html, unreadable = "", None
        try:
            if render_ms:
                await page.wait_for_timeout(render_ms)
            html = await read(page)
        except PlaywrightError as e:
            unreadable = e  # raised below: a rate limit must not be retried just because its page can't be read
        if reason := self.mod.blocked(page.url, status, html):
            if status == 429:
                raise RateLimited(reason, signed_in, page.url, status, html, retry_after)
            raise self.refuse(reason, signed_in, page.url, status, html, retry_after)
        if unreadable:
            raise unreadable
        if status and status >= 400 and status != 404:
            raise PageFailed(f"HTTP {status}")
        if site_state(self.site).get("strikes"):
            set_site_state(self.site, strikes=0)
        if not signed_in and (context := self.contexts.get(False)):
            self.guest_file.parent.mkdir(parents=True, exist_ok=True)
            await context.storage_state(path=str(self.guest_file))
        if signed_in and (context := self.contexts.get(True)) and self.mod.is_signed_in_page(page.url, html):  # cookies the site renewed keep the session alive for the next run
            await context.storage_state(path=str(store.SESSIONS / f"{self.site}.json"))
        return page.url, html

    async def load_signed(self, url: str) -> str:
        """A page of the signed-in search; a bounce to the sign-in page means the session expired."""
        final_url, html = await self.load(url, signed_in=True, render_ms=self.mod.SIGNED_RENDER_MS)
        if not self.mod.is_signed_in_page(final_url, html):
            set_site_state(self.site, signed_in_off=f"session expired ({store.now()[:16]})")
            raise Blocked(f"{self.site}: session expired; signed-in use off until you sign in again")
        return html

    async def search(self, **query) -> list[dict]:
        """Cards from one results page, each marked `known` if it is already in data/jobs."""
        url = self.mod.search_url(**query, **self.mod.search_params(self.location))
        html = await self.load_signed(url) if self.signed else (await self.load(url))[1]
        cards, known = (self.mod.parse_signed_search if self.signed else self.mod.parse_search)(html), store.known_ids()
        # The same posting saved from the other site. A search card shows who posted it, so saved jobs are compared
        # by their poster too: a middleman's copy must not hide the employer's own ad from being opened.
        same = {store.match_key(j.get("posted_by") or j.get("company"), j.get("title")): j["id"] for j in store.load_jobs()}
        for c in cards:
            self.urls[c["id"]], self.cards[c["id"]] = c["url"], c | {"query": query}
            c["known"] = c["id"] in known or same.get(store.match_key(c["company"], c["title"]))
        self.log(f"{self.site}: search {query} -> {len(cards)} cards, {sum(not c['known'] for c in cards)} new")
        return cards

    async def picks(self) -> dict[str, list[str]]:
        """Job ids from the signed-in pages (LinkedIn recommendations, saved jobs), at most once a day.

        An expired session counts as an anomaly: signed-in use is switched off until the user signs in again.
        """
        if reason := signed_in_allowed(self.site):
            self.log(f"{self.site}: signed-in pages skipped ({reason})")
            return {}
        set_site_state(self.site, signed_in_at=store.now())
        found = {}
        for kind, url in self.mod.PICKS.items():
            try:
                final_url, html = await self.load(url, signed_in=True, render_ms=self.mod.PICKS_RENDER_MS)
            except PageFailed:
                continue
            if not self.mod.is_signed_in_page(final_url, html):
                set_site_state(self.site, signed_in_off=f"session expired ({store.now()[:16]})")
                self.log(f"{self.site}: session expired; signed-in use off until you sign in again (job-hunter login {self.site})")
                return found
            ids = self.mod.parse_pick_ids(html)
            if isinstance(ids, dict):  # profession: {number: url}
                self.urls |= {f"{self.mod.PREFIX}-{n}": u for n, u in ids.items()}
            found[kind] = [f"{self.mod.PREFIX}-{n}" for n in ids]
            self.log(f"{self.site}: {kind} -> {len(found[kind])} jobs")
        return found

    async def open_job(self, job_id: str, source: str, saved: bool = False) -> dict | None:
        """Open one job page and save it to data/jobs; None if the posting is gone. A job already saved is returned without a page load."""
        if old := store.load_job(job_id):
            if saved and not old.get("saved_on_platform"):
                old = store.update_job(job_id, {"saved_on_platform": True})
            return old
        number = job_id.split("-", 1)[1]
        url = self.urls.get(job_id) or (self.mod.job_url(number) if self.site == "linkedin" else None)
        if not url:
            return None
        html = await self.load_signed(url) if self.signed else (await self.load(url))[1]
        parse = self.mod.parse_signed_job if self.signed else self.mod.parse_job
        job = parse(html, number) if self.site == "linkedin" else parse(html, number, url)
        if not job:
            self.log(f"{self.site}: {job_id} has no posting (gone or changed page)")
            return None
        if (card := self.cards.get(job_id)) and card.get("company"):
            job["company"] = card["company"]  # profession.hu's JSON-LD cuts company names at 40 characters
        query = (self.cards.get(job_id) or {}).get("query") or {"picks": "saved" if saved else "recommended"}
        job |= {"found": store.now()[:10], "run": self.run, "found_by": {"site": self.site, "query": query, "run": self.run},
                "source": source, "saved_on_platform": saved}
        store.save_job(job)
        self.opened += 1  # the run budget counts new jobs, whether or not the gate keeps them; searches and known jobs are free
        return job


async def import_session(site: str, profile_dir: str, log=print) -> bool:
    """Copy the signed-in session from a Chrome profile (its browser must be closed) to data/sessions/<site>.json, which the runs load."""
    mod = SITES[site]
    async with async_playwright() as p:
        context = await p.chromium.launch_persistent_context(profile_dir, channel="chrome", headless=False)
        await context.add_init_script(SIGN_IN_CHECK_NOTICE_JS)
        page = context.pages[0] if context.pages else await context.new_page()
        await page.goto(mod.CHECK_URL, wait_until="domcontentloaded")
        await page.wait_for_timeout(3000)
        ok = mod.signed_in(page.url, await page.content())
        if ok:
            store.SESSIONS.mkdir(parents=True, exist_ok=True)
            await context.storage_state(path=str(store.SESSIONS / f"{site}.json"))
            set_site_state(site, signed_in_off=None, signed_in_at=None)
        log(f"{site}: " + ("signed in, session saved" if ok else "not signed in, nothing saved"))
        await context.close()
        return ok


async def sign_in(site: str, log=print) -> bool:
    """The user signs in in a plain Chrome window with its own profile: no automation flags, so Google accepts it.

    The window closing ends the wait; then the session is copied for the runs. The profile stays in data/chrome/<site>.
    """
    profile = store.CHROME / site
    log(f"{site}: Chrome opens; sign in and close the window")
    proc = await asyncio.create_subprocess_exec(CHROME, f"--user-data-dir={profile}", "--no-first-run", "--no-default-browser-check", SITES[site].SIGN_IN_URL)
    await proc.wait()
    return await import_session(site, str(profile), log)
