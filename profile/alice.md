<!--
A made-up base profile showing the format. Copy it to private/base.md
(gitignored) and replace it with your own experience: facts only, what you
did, built and know. Agents read it and never change it; what you *want*
goes in private/preferences.md.
-->

**Customer-support assistant (Python, FastAPI, pgvector, Kubernetes)**
- Built the retrieval-augmented assistant that answers support tickets from the product docs; it now drafts the first reply for about 40% of tickets.
- Added hybrid search (BM25 plus dense vectors) and an LLM re-ranker; answer accuracy on the team's test set rose from 0.61 to 0.78.
- Wrote the ingestion job that keeps the index in sync with the docs site, with versioned collections and rollback.

**LLM evaluation**
- Built a benchmark of 300 real questions with reference answers and an LLM-as-judge grader, used to approve every prompt and model change.
- Measured run-to-run noise and moved the team to repeated runs and paired tests before shipping.

**Previously: data scientist**
- Churn and demand-forecasting models (scikit-learn, LightGBM) for a retail client.
- Dashboards and A/B test analysis for the marketing team.

**Technical skills**
- LLMs and agents: Claude, GPT, tool use, structured output, prompt design
- Retrieval: hybrid search, re-ranking, pgvector, Qdrant, embedding evaluation
- Evaluation: benchmark design, LLM-as-judge, A/B tests, MRR and Hit@k
- Engineering: Python (async, FastAPI, Pydantic), Postgres, pytest, Docker, Kubernetes
