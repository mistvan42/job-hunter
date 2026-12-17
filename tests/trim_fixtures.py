"""Cut the full saved pages in private/fixtures/ down to the nodes the parsers read: uv run python tests/trim_fixtures.py"""
import json
from pathlib import Path

from bs4 import BeautifulSoup, Tag

KEEP = {
    "li_search.html": "div.base-search-card",
    "li_job.html": "section.top-card-layout, .show-more-less-html__markup, ul.description__job-criteria-list",
    "ph_search.html": "li.advertisement-result-list-item[data-prof-id]",
    "ph_job.html": 'script[type="application/ld+json"], .adv-page__main-content',
}
ROOT = Path(__file__).resolve().parents[1]


def keep_job_posting_only(script: Tag) -> None:
    """A page's JSON-LD also describes the site itself and the people working there; only the posting is parsed."""
    data = json.loads(script.string)
    data["@graph"] = [node for node in data["@graph"] if node.get("@type") == "JobPosting"]
    script.string = json.dumps(data, ensure_ascii=False)


src, dst = ROOT / "private" / "fixtures", ROOT / "tests" / "fixtures"
for name, selector in KEEP.items():
    soup = BeautifulSoup((src / name).read_text(), "html.parser")
    nodes = soup.select(selector)
    for n in nodes:
        for t in n.select("svg, img, style, noscript, script:not([type='application/ld+json'])"):
            t.decompose()
    for n in nodes:
        if n.get("type") == "application/ld+json":
            keep_job_posting_only(n)
    body = "\n".join(str(n) for n in nodes)
    (dst / name).write_text(f"<!DOCTYPE html>\n<html><head><title>{soup.title.string.strip()}</title></head>\n<body>\n{body}\n</body></html>\n")
