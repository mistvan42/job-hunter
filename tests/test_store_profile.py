import pytest

from job_hunter.utils import profile_utils as profile
from job_hunter.utils import store_utils as store
from tests.conftest import PREFERENCES


def test_parse_render_roundtrip():
    prefs = profile.parse(PREFERENCES)
    assert list(prefs["sections"]) == ["Search", "Wants", "Avoids"]
    assert prefs["sections"]["Avoids"][0] == {"id": "P4", "text": "Pure data engineering", "sources": ["ph-2", "li-3"]}
    assert profile.parse(profile.render(prefs)) == prefs


def test_apply_ops():
    prefs = profile.parse(PREFERENCES)
    assert profile.apply_entry(prefs, {"id": "e1", "op": "add", "section": "Avoids", "after": "Consulting", "sources": ["li-9"]}) == "P5"
    profile.apply_entry(prefs, {"id": "e2", "op": "merge", "targets": ["P2", "P3"], "after": "Research on evaluation", "sources": ["li-8"]})
    profile.apply_entry(prefs, {"id": "e3", "op": "rephrase", "targets": ["P1"], "after": "LinkedIn: LLM roles"})
    profile.apply_entry(prefs, {"id": "e4", "op": "drop", "targets": ["P4"]})
    by_id = profile.insights(prefs)
    assert set(by_id) == {"P1", "P2", "P5"}
    assert by_id["P2"][1] == {"id": "P2", "text": "Research on evaluation", "sources": ["user", "li-1", "li-8"]}
    assert by_id["P1"][1]["text"] == "LinkedIn: LLM roles"
    assert by_id["P5"][0] == "Avoids"


def test_apply_entry_with_missing_target():
    with pytest.raises(ValueError):
        profile.apply_entry(profile.parse(PREFERENCES), {"id": "e1", "op": "drop", "targets": ["P99"]})


def test_apply_proposal_only_accepted():
    store.save_proposal({"n": 1, "status": "open", "summary": "First.", "entries": [
        {"id": "e1", "op": "add", "section": "Wants", "after": "Remote friendly", "why": "said so", "sources": ["li-5"]},
        {"id": "e2", "op": "drop", "targets": ["P4"], "before": ["Pure data engineering"], "why": "wrong"},
        {"id": "e3", "op": "rephrase", "targets": ["P1"], "before": ["x"], "after": "y", "why": "z"},
    ]})
    store.save_review(1, {"e1": {"decision": "accept"}, "e2": {"decision": "reject", "comment": "keep it"}})
    profile.apply_proposal(1)
    ids = profile.insights(profile.load())
    assert "P5" in ids and "P4" in ids and ids["P1"][1]["text"].startswith("LinkedIn")
    assert store.load_proposal(1)["status"] == "applied" and profile.version() == 1
    log = store.PROFILE_LOG.read_text()
    assert "e2 drop — **rejected**" in log and "skipped (not reviewed)" in log and "Remote friendly" in log


def test_duplicates_across_sites():
    store.save_job({"id": "li-1", "company": "Globex Kft.", "title": "AI/ML Engineer", "found": "2026-11-01"})
    store.save_job({"id": "ph-2", "company": "Globex", "title": "AI / ML Engineer", "found": "2026-11-02"})
    store.save_job({"id": "li-3", "company": "Other", "title": "AI/ML Engineer", "found": "2026-11-02"})
    assert store.mark_duplicates() == [("ph-2", "li-1")]
    assert store.load_job("ph-2")["duplicate_of"] == "li-1" and "duplicate_of" not in store.load_job("li-3")


def test_feedback_set_and_clear():
    store.set_feedback("li-1", "applied", "great team", 9)
    assert store.load_feedback()["li-1"]["score"] == 9
    store.set_feedback("li-1", None)
    assert store.load_feedback() == {}


def test_company_key():
    assert store.company_key("Diligent Governance Hungary Korlátolt Fe") == "diligent-governance"  # cut at 40 chars
    assert store.company_key("McKinsey Magyarországi Fióktelepe") == store.company_key("McKinsey") == "mckinsey"
    assert store.company_key("Lufthansa Systems Hungária Kft.") == "lufthansa-systems"
    assert store.company_key(None) == ""


@pytest.mark.parametrize("employer, fields", [
    ("JobBoard", {}),
    ("JobBoard Kft.", {}),
    ("Globex Hungary", {"company": "Globex Hungary", "posted_by": "JobBoard"}),
    (None, {"company": None, "posted_by": "JobBoard"}),
    ("Initech", {"company": None, "posted_by": "JobBoard"}),  # not in the ad: a guess
])
def test_employer_is_named_only_from_the_ad(employer, fields):
    job = {"company": "JobBoard", "title": "AI Engineer", "description": "On behalf of Globex.Hungary we seek"}
    assert store.employer_fields(job, employer) == fields
    assert store.employer_fields(job | fields, employer) == fields  # applying it twice changes nothing


def test_employer_label():
    assert store.employer_label({"company": "Globex"}) == "Globex"
    assert store.employer_label({"company": "Globex", "posted_by": "JobBoard"}) == "Globex (via JobBoard)"
    assert store.employer_label({"company": None, "posted_by": "JobBoard"}) == "employer not named (via JobBoard)"


COPY = {"id": "li-1", "company": "Globex", "posted_by": "JobBoard", "title": "AI Engineer", "found": "2026-11-01"}
OWN = {"id": "li-2", "company": "Globex Kft.", "title": "AI Engineer", "found": "2026-11-02"}


def main_after(*jobs):
    for job in jobs:
        store.save_job(job)
    store.mark_duplicates()
    return [j["id"] for j in store.load_jobs() if not j.get("duplicate_of")]


def test_the_employers_own_ad_takes_over_from_an_earlier_copy():
    third = COPY | {"id": "li-3", "found": "2026-11-03"}
    assert main_after(COPY, third) == ["li-1"]
    assert main_after(OWN) == ["li-2"]
    assert store.load_job("li-1")["duplicate_of"] == store.load_job("li-3")["duplicate_of"] == "li-2"
    assert store.mark_duplicates() == []


def test_a_copy_the_user_reacted_to_stays_the_main_card():
    store.set_feedback("li-1", "interesting")
    assert main_after(COPY, OWN) == ["li-1"]


def test_a_screened_out_ad_does_not_hide_a_kept_copy():
    assert main_after(COPY, OWN | {"screen": {"keep": False, "reason": "x"}}) == ["li-1"]


def test_unnamed_clients_of_different_recruiters_are_different_jobs():
    unnamed = {"company": None, "title": "AI Engineer", "found": "2026-11-01"}
    assert main_after(unnamed | {"id": "li-1", "posted_by": "A"}, unnamed | {"id": "li-2", "posted_by": "B"}) == ["li-1", "li-2"]


@pytest.mark.parametrize(("posted_ago", "expected"), [
    ("2 hours ago", "2026-12-05"), ("1 day ago", "2026-12-04"), ("3 weeks ago", "2026-11-14"),
    ("Reposted 2 months ago", "2026-10-06"), ("some other wording", None), (None, None),
])
def test_posting_date_is_counted_back_from_the_day_the_job_was_found(posted_ago, expected):
    assert store.posted_date({"posted_ago": posted_ago, "found": "2026-12-05"}) == expected


def test_posting_date_given_by_the_site_wins():
    assert store.posted_date({"posted": "2026-12-01", "found": "2026-12-05"}) == "2026-12-01"
