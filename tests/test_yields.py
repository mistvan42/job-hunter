from job_hunter.utils import yield_utils as y


def job(i, query, keep=True, fit=None, run=5):
    return {"id": i, "found_by": {"site": "profession", "query": query, "run": run}, "screen": {"keep": keep},
            **({"grade": {"fit": fit}} if fit else {})}


RUNS = [{"n": 5, "sites": {"profession": {"searches": [{"keywords": "llm", "cards": 20, "new": 12}, {"keywords": "llm", "page": 2, "cards": 20, "new": 15},
                                                         {"keywords": "python", "cards": 20, "new": 9}]}}}]


def test_query_key_ignores_page():
    assert y.query_key("profession", {"keywords": "LLM", "page": 3}) == y.query_key("profession", {"keywords": "llm"}) == "profession | keywords=llm"
    assert y.query_key("linkedin", {"keywords": "RAG", "remote": True}) == "linkedin | keywords=rag remote=true"
    assert y.query_key("linkedin", {"picks": "saved"}) == "linkedin | picks=saved"


def test_pages_of_one_query_add_up():
    rows = y.yields([job("ph-1", {"keywords": "llm"}, fit=8), job("ph-2", {"keywords": "llm", "page": 2}, keep=False)], {}, RUNS)
    llm = rows["profession | keywords=llm"]
    assert (llm["searches"], llm["cards"], llm["new"], llm["opened"], llm["kept"], llm["avg_fit"]) == (2, 40, 27, 2, 1, 8)


def test_jobs_without_found_by_count_nowhere():
    assert y.yields([{"id": "ph-1"}], {}, []) == {}


def test_liked_query_ranks_first_and_table_shows_site_only():
    jobs = [job("ph-1", {"keywords": "llm"}, fit=9), job("ph-2", {"keywords": "python"}, fit=6),
            {"id": "li-1", "found_by": {"site": "linkedin", "query": {"keywords": "x"}, "run": 5}}]
    rows = y.yields(jobs, {"ph-2": {"status": "interesting"}, "ph-1": {"status": "not_interested"}}, RUNS)
    table = y.yield_table(rows, "profession")
    assert table.index("python") < table.index("llm") and "linkedin" not in table
    assert rows["profession | keywords=python"]["pos"] == 1 and rows["profession | keywords=llm"]["neg"] == 1


def test_table_is_capped():
    rows = {f"profession | keywords=k{i}": {"searches": 1, "cards": 1, "new": 1, "opened": 0, "kept": 0, "avg_fit": None, "pos": 0, "neg": 0, "runs": 1} for i in range(30)}
    assert y.yield_table(rows, "profession", limit=15).count("\n") == 16  # header, rule, 15 rows
