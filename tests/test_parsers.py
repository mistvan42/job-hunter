from pathlib import Path
import inspect

from job_hunter import agents
from job_hunter.utils import linkedin_utils as li
from job_hunter.utils import profession_utils as ph
from job_hunter.utils.parsing_utils import html_to_text
from job_hunter.utils import stock_utils


def test_linkedin_search(fixture_html):
    cards = li.parse_search(fixture_html("li_search.html"))
    assert len(cards) == 60
    c = cards[0]
    assert c["id"] == f"li-{c['number']}" and c["title"] and c["company"] and c["location"]
    assert c["url"] == f"https://www.linkedin.com/jobs/view/{c['number']}/"


def test_linkedin_job(fixture_html):
    job = li.parse_job(fixture_html("li_job.html"), "4459200087")
    assert job["title"] == "GenAI Engineer | Hungary" and job["company"] == "Deloitte"
    assert job["seniority"] and job["employment"] == "Full-time"
    assert len(job["description"]) > 1000 and "\n- " in job["description"]
    assert "We’re building agentic systems" in job["description"]  # no line break inside bold text


def test_linkedin_job_missing_description():
    assert li.parse_job("<html><h1>Sign in</h1></html>", "1") is None


def test_linkedin_urls():
    assert "f_WT=2" in li.search_url("GenAI", "Ireland", remote=True)
    assert f"f_TPR=r{90 * 86400}" in li.search_url("GenAI", "Ireland")  # past 3 months, every time
    assert "seeMoreJobPostings" not in li.search_url("GenAI", "Ireland") and "page" not in inspect.signature(li.search_url).parameters
    assert "page" not in agents.SEARCH_SCHEMA["linkedin"]["properties"]


def test_profession_search(fixture_html):
    cards = ph.parse_search(fixture_html("ph_search.html"))
    assert len(cards) == 20
    assert all(c["id"].startswith("ph-") and c["url"].startswith("https://www.profession.hu/allas/") for c in cards)
    assert "?" not in cards[0]["url"]


def test_profession_job(fixture_html):
    job = ph.parse_job(fixture_html("ph_job.html"), "3059802", "https://www.profession.hu/allas/x-3059802")
    assert job["title"].startswith("AI-prototípus") and job["company"] == "Matusz-Vad Zrt."
    assert job["location"] == "Győr-Moson-Sopron megye" and job["posted"] == "2026-11-26"
    assert job["url"] == "https://www.profession.hu/allas/x-3059802"
    assert "\n- Felméred" in job["description"]


def test_profession_urls():
    assert ph.search_url("machine learning", page=2) == "https://www.profession.hu/allasok/2,0,0,machine%20learning"
    assert "ai-es-automatizacio/1," in ph.search_url(category=True)


def test_block_detection():
    assert li.blocked("https://www.linkedin.com/authwall?x=1", 200, "")
    assert li.blocked("https://www.linkedin.com/jobs/", 999, "")
    assert li.blocked("https://www.linkedin.com/jobs/", 200, "<html>ok</html>") is None
    assert ph.blocked("https://www.profession.hu/", 500, "The URL you requested has been blocked")
    assert ph.blocked("https://www.profession.hu/", 200, "<html>ok</html>") is None


def test_signed_in_checks():
    assert li.signed_in("https://www.linkedin.com/feed/", "")
    assert not li.signed_in("https://www.linkedin.com/uas/login?session_redirect=/feed/", "")
    assert not li.is_signed_in_page("https://www.linkedin.com/checkpoint/challenge", "")
    assert ph.signed_in("u", '<a href="https://www.profession.hu/kilepes">Kilépés</a>')
    assert not ph.is_signed_in_page("https://www.profession.hu/munkavallalo/belepes", '<a href="/kilepes">')


def test_pick_ids():
    html = '<a href="/jobs/view/4485639875/">x</a> currentJobId=4485639875 urn:li:jobPosting:4231624137'
    assert li.parse_pick_ids(html) == ["4485639875", "4231624137"]
    html = '<a href="https://www.profession.hu/allas/ai-ml-engineer-globex-1234567?keyword=x">'
    assert ph.parse_pick_ids(html) == {"1234567": "https://www.profession.hu/allas/ai-ml-engineer-globex-1234567"}


def test_html_to_text_lists():
    assert html_to_text("<p>Tasks:</p><ul><li><p>one</p></li><li>two</li></ul>") == "Tasks:\n\n- one\n- two"


def test_linkedin_security_phrase_in_scripts_is_not_a_block():
    """Run 1 stopped on a normal signed-in page whose scripts contained the phrase; only the title counts now."""
    page = '<html><head><title>Top job picks for you | LinkedIn</title></head><script>{"t":"Security verification"}</script></html>'
    assert li.blocked("https://www.linkedin.com/jobs/collections/recommended/", 200, page) is None
    assert li.blocked("https://www.linkedin.com/x", 200, "<title>Security Verification | LinkedIn</title>")


def test_stock_parse():
    chart = {"chart": {"result": [{"meta": {"currency": "USD", "longName": "BlackRock, Inc.", "fiftyTwoWeekHigh": 1242.1, "fiftyTwoWeekLow": 917.4},
                                   "timestamp": [1764547200, 1765152000, 1795795200],
                                   "indicators": {"quote": [{"close": [1047.0, None, 1166.96]}]}}]}}
    stock = stock_utils.parse(chart, "BLK")
    assert stock["points"] == [["2025-12-01", 1047.0], ["2026-11-27", 1166.96]] and stock["change"] == 0.1146 and stock["currency"] == "USD"


SIGNED_CARD = ('<div componentkey="job-card-component-ref-{n}"><p><span>Selected, {t} (Verified job) {t}</span><span aria-hidden="true">{t}</span></p>'
               '<p>{c}</p><p>Budapest (Hybrid)</p><p>Posted 3 days ago 3 days ago</p></div>')


def test_signed_in_search_cards_and_job():
    html = "<body>" + SIGNED_CARD.format(n=4497305710, t="AI Engineer", c="Acme") + SIGNED_CARD.format(n=4470515120, t="LLM Engineer | Hungary", c="Beta") + "</body>"
    cards = li.parse_signed_search(html)
    assert [(c["id"], c["title"], c["company"], c["location"], c["posted_ago"]) for c in cards] == [
        ("li-4497305710", "AI Engineer", "Acme", "Budapest (Hybrid)", "3 days ago"),
        ("li-4470515120", "LLM Engineer | Hungary", "Beta", "Budapest (Hybrid)", "3 days ago")]
    job_page = ('<title>AI Engineer | Acme | LinkedIn</title><div><div><div><div><a href="/company/acme/">Acme</a></div></div></div>'
                '<span>AI Engineer</span><span>Budapest, Hungary</span><span>3 days ago</span><span>10 people clicked apply</span>'
                '<span>Hybrid</span><span>Full-time</span></div>'
                '<h2>About the job</h2><span data-testid="expandable-text-box"><p>Build agents.</p></span>')
    job = li.parse_signed_job(job_page, "4497305710")
    assert (job["title"], job["company"], job["location"], job["remote"], job["employment"], job["applicants"]) == (
        "AI Engineer", "Acme", "Budapest, Hungary", "Hybrid", "Full-time", "10 people clicked apply")
    assert "Build agents." in job["description"] and li.parse_signed_job("<h2>About the job</h2>", "1") is None


def test_saved_pages_name_no_people():
    """The fixtures are published with the code: they keep what the parsers read, not who works at a site."""
    for path in (Path(__file__).parent / "fixtures").glob("*.html"):
        page = path.read_text()
        assert '"Person"' not in page and "linkedin.com/in/" not in page, path.name
