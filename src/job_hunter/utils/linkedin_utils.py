"""LinkedIn: logged-out search and job pages, plus signed-in picks (recommended, saved). Ids: `li-<job id>`."""
import re
from urllib.parse import urlencode

from job_hunter.utils.location_utils import Location
from job_hunter.utils.parsing_utils import html_to_text, soup, text

SITE = "linkedin"
PREFIX = "li"
SIGN_IN_URL = "https://www.linkedin.com/login"
CHECK_URL = "https://www.linkedin.com/feed/"
# Signed-in pages whose job ids we collect; `saved` marks jobs the user saved on LinkedIn.
PICKS = {"recommended": "https://www.linkedin.com/jobs/collections/recommended/",
         "saved": "https://www.linkedin.com/my-items/saved-jobs/"}
PICKS_RENDER_MS = 6000  # the signed-in pages are a JS app that fills in after load
SIGNED_RENDER_MS = 6000  # same for the signed-in search and job pages
SEARCH_DAYS = 90  # how far back a search looks: a relevant older posting matters more than only fresh ones


def serves(location: Location) -> bool:
    return True


def search_params(location: Location) -> dict:
    """What `search_url` takes from the user's location, apart from the scout's own query."""
    return {"location": location.label}


def search_url(keywords: str, location: str, remote: bool = False) -> str:
    """Page 1 holds 60 cards. The rest load 10 at a time from a guest API that is no page a person opens, so we stop here."""
    params = {"keywords": keywords, "location": location, "f_TPR": f"r{SEARCH_DAYS * 86400}"}
    if remote:
        params["f_WT"] = "2"
    return "https://www.linkedin.com/jobs/search/?" + urlencode(params)


def job_url(job_number: str) -> str:
    return f"https://www.linkedin.com/jobs/view/{job_number}/"


def parse_search(html: str) -> list[dict]:
    cards = []
    for c in soup(html).select("div.base-search-card"):
        urn = c.get("data-entity-urn", "")
        if not urn.startswith("urn:li:jobPosting:"):
            continue
        number = urn.rsplit(":", 1)[1]
        posted = c.select_one("time")
        cards.append({
            "id": f"{PREFIX}-{number}", "number": number, "url": job_url(number),
            "title": text(c.select_one(".base-search-card__title")),
            "company": text(c.select_one(".base-search-card__subtitle")),
            "location": text(c.select_one(".job-search-card__location")),
            "posted": posted.get("datetime") if posted else None,
            "salary": text(c.select_one(".job-search-card__salary-info")),
        })
    return cards


def parse_job(html: str, number: str) -> dict | None:
    page = soup(html)
    description = page.select_one(".show-more-less-html__markup")
    if not description:
        return None
    criteria = {text(li.select_one("h3")): text(li.select_one("span")) for li in page.select(".description__job-criteria-item")}
    return {
        "id": f"{PREFIX}-{number}", "site": SITE, "url": job_url(number),
        "title": text(page.select_one("h1")),
        "company": text(page.select_one("a.topcard__org-name-link")) or text(page.select_one(".topcard__flavor")),
        "location": text(page.select_one(".topcard__flavor--bullet")),
        "posted_ago": text(page.select_one(".posted-time-ago__text")),
        "applicants": text(page.select_one(".num-applicants__caption")),
        "salary": text(page.select_one(".salary")) or text(page.select_one(".compensation__salary")),
        "seniority": criteria.get("Seniority level"),
        "employment": criteria.get("Employment type"),
        "industry": criteria.get("Industries"),
        "closed": bool(re.search(r"No longer accepting applications", html)),
        "description": html_to_text(description),
    }


def parse_signed_search(html: str) -> list[dict]:
    """Cards of the signed-in results page (class names there are generated: only `componentkey` and the text order are used)."""
    cards = []
    for c in soup(html).select('[componentkey^="job-card-component-ref-"]'):
        number = c["componentkey"].rsplit("-", 1)[1]
        paragraphs = c.find_all("p")
        title = paragraphs[0].find("span", attrs={"aria-hidden": "true"}) or paragraphs[0]  # the visible copy; the other is for screen readers
        posted = re.search(r"Posted (.*?ago)", c.get_text(" ", strip=True))
        cards.append({"id": f"{PREFIX}-{number}", "number": number, "url": job_url(number), "title": text(title),
                      "company": text(paragraphs[1]), "location": text(paragraphs[2]), "posted": None, "posted_ago": posted[1] if posted else None, "salary": None})
    return cards


def parse_signed_job(html: str, number: str) -> dict | None:
    """The signed-in job page: title and company from the <title>, the facts from the top card, the text under "About the job"."""
    page = soup(html)
    heading = next((h for h in page.find_all("h2") if text(h) == "About the job"), None)
    description = heading and heading.find_next(attrs={"data-testid": "expandable-text-box"})
    company_link = page.select_one('a[href*="/company/"]')
    if not description or not company_link:
        return None
    title, company, _ = text(page.title).rsplit(" | ", 2)
    top = company_link.parent.parent.parent.parent
    facts = list(top.stripped_strings)
    pick = lambda pattern: next((f for f in facts if re.fullmatch(pattern, f, re.I)), None)
    return {
        "id": f"{PREFIX}-{number}", "site": SITE, "url": job_url(number),
        "title": title, "company": company, "location": facts[2] if len(facts) > 2 else None,
        "posted_ago": pick(r".*\bago"), "applicants": pick(r".*(people clicked apply|applicants).*"),
        "salary": None, "seniority": None, "employment": pick(r"full-time|part-time|contract|internship|temporary"),
        "remote": pick(r"remote|hybrid|on-site"), "industry": None,
        "closed": bool(re.search(r"No longer accepting applications", html)),
        "description": html_to_text(description),
    }


def parse_pick_ids(html: str) -> list[str]:
    return list(dict.fromkeys(re.findall(r"(?:currentJobId=|jobPosting:|jobs/view/)(\d{9,11})", html)))


def blocked(url: str, status: int | None, html: str) -> str | None:
    """Why LinkedIn rate-limited or blocked us, or None. 999 is LinkedIn's own 'request denied' status."""
    if status in (403, 429, 999):
        return f"HTTP {status}"
    if re.search(r"/(authwall|checkpoint)", url):
        return f"redirected to {url.split('?')[0]}"
    # Only the title: the signed-in pages' script bundles contain these phrases as translation strings
    # (a whole-page match stopped run 1 on a normal page). Real challenges also redirect to /checkpoint.
    title = re.search(r"<title[^>]*>(.*?)</title>", html, re.S | re.I)
    if title and re.search(r"security verification|security check|captcha", title[1], re.I):
        return f"security check page: {title[1].strip()[:80]}"
    return None


def signed_in(url: str, html: str) -> bool:
    """Opening CHECK_URL: signed in when the feed loads instead of redirecting to the sign-in page."""
    return "/feed" in url and not re.search(r"/(login|authwall|uas/login)", url)


def is_signed_in_page(url: str, html: str) -> bool:
    """A signed-in page (picks) that did not bounce to sign-in, authwall or a checkpoint."""
    return not re.search(r"/(login|authwall|checkpoint|uas/)", url)
