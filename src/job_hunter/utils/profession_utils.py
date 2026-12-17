"""Profession.hu: search, AI category and job pages (browser only: plain HTTP gets blocked). Ids: `ph-<ad id>`."""
import json
import re
from urllib.parse import quote

from job_hunter.utils.location_utils import Location
from job_hunter.utils.parsing_utils import html_to_text, soup

SITE = "profession"
PREFIX = "ph"
SIGN_IN_URL = "https://www.profession.hu/munkavallalo/belepes"
CHECK_URL = "https://www.profession.hu/"
PICKS = {"saved": "https://www.profession.hu/munkavallalo/allasaim"}
PICKS_RENDER_MS = 0
CATEGORY_URL = "https://www.profession.hu/allasok/ai-es-automatizacio/{page},10,0,0,453"  # "AI és Automatizáció"


def serves(location: Location) -> bool:
    return location.is_hungary


def search_params(location: Location) -> dict:
    return {}


def search_url(keywords: str = "", page: int = 1, category: bool = False) -> str:
    """20 cards per page. With category=True the AI category is listed and keywords are ignored."""
    if category:
        return CATEGORY_URL.format(page=page)
    return f"https://www.profession.hu/allasok/{page},0,0,{quote(keywords)}"


def parse_search(html: str) -> list[dict]:
    cards = []
    for c in soup(html).select("li.advertisement-result-list-item[data-prof-id]"):
        number = c["data-prof-id"]
        cards.append({
            "id": f"{PREFIX}-{number}", "number": number,
            "url": c.get("data-link", "").split("?")[0],
            "title": c.get("data-item-name"), "company": c.get("data-item-brand"),
            "location": (c.get("data-location-id") or "").replace("_", " "),
            "category": c.get("data-category2"),
            "salary": "published" if c.get("data-variant") == "salary publicised" else None,
        })
    return cards


def job_posting(html: str) -> dict | None:
    """The schema.org JobPosting in the page's JSON-LD @graph."""
    for block in re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, re.S):
        data = json.loads(block)
        for item in data.get("@graph", [data]) if isinstance(data, dict) else data:
            if isinstance(item, dict) and item.get("@type") == "JobPosting":
                return item
    return None


def salary(posting: dict) -> str | None:
    value = (posting.get("baseSalary") or {}).get("value") or {}
    if not value:
        return None
    low, high = value.get("minValue"), value.get("maxValue")
    amount = f"{low}–{high}" if low and high else str(value.get("value") or low or high)
    return f"{posting['baseSalary'].get('currency', '')} {amount}/{value.get('unitText', '').lower()}".strip()


def parse_job(html: str, number: str, url: str) -> dict | None:
    posting = job_posting(html)
    if not posting:
        return None
    place = posting.get("jobLocation") or {}
    address = (place[0] if isinstance(place, list) and place else place).get("address") or {}
    body = soup(html).select_one(".adv-page__main-content")  # keeps the paragraphs and lists the JSON-LD text loses
    if body:
        for tag in body.select("script, style"):
            tag.decompose()
    return {
        "id": f"{PREFIX}-{number}", "site": SITE, "url": url or posting.get("url"),
        "title": posting.get("title"),
        "company": (posting.get("hiringOrganization") or {}).get("name"),
        "location": address.get("addressLocality") or address.get("addressRegion"),
        "posted": posting.get("datePosted"),
        "valid_through": (posting.get("validThrough") or "")[:10] or None,
        "salary": salary(posting),
        "seniority": posting.get("experienceRequirements"),
        "employment": posting.get("employmentType"),
        "industry": posting.get("occupationalCategory"),
        "remote": posting.get("jobLocationType") or None,
        "closed": False,
        "description": html_to_text(body) if body else html_to_text(posting.get("description") or ""),
    }


def parse_pick_ids(html: str) -> dict[str, str]:
    """{ad id: job url} for job links on a signed-in page."""
    found = re.findall(r'href="(https://www\.profession\.hu/allas/[^"?#]*?-(\d{6,8}))[^"]*"', html)
    return {number: url for url, number in found}


def blocked(url: str, status: int | None, html: str) -> str | None:
    if status in (403, 429):
        return f"HTTP {status}"
    if "The URL you requested has been blocked" in html[:5000]:
        return "URL blocked"
    return None


def signed_in(url: str, html: str) -> bool:
    return bool(re.search(r'href="[^"]*(kilep|logout)', html))


def is_signed_in_page(url: str, html: str) -> bool:
    return "belepes" not in url and signed_in(url, html)
