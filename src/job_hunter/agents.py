"""The Claude Agent SDK agents: profiler, reviser, scout, grader, company researcher, setup drafter.

Agents get no files and no shell: everything they need is in the prompt, the scout's only tools are the
paced crawler functions below, and the company researcher has only web search and fetch (its prompt holds
nothing but the company's name, city and country). So no agent can read .env files or touch a job site directly.
"""
import asyncio
import json
import shutil
from pathlib import Path

import claude_agent_sdk
from claude_agent_sdk import ClaudeAgentOptions, RateLimitEvent, ResultMessage, create_sdk_mcp_server, query, tool

from job_hunter.crawler import Blocked, Crawler, PageBudget, PageFailed
from job_hunter.utils import company_utils as company
from job_hunter.utils import linkedin_utils as linkedin
from job_hunter.utils import store_utils as store
from job_hunter.utils.location_utils import Location

MODEL = "claude-opus-5-5"
GATE_MODEL = "claude-haiku-5-5"
PROMPTS = Path(__file__).parent / "prompts"
OPS = ["add", "rephrase", "merge", "drop"]

ENTRY = {
    "type": "object", "additionalProperties": False,
    "required": ["op", "section", "targets", "after", "why", "sources"],
    "properties": {
        "op": {"type": "string", "enum": OPS},
        "section": {"type": "string", "description": "for add: the section name"},
        "targets": {"type": "array", "items": {"type": "string"}, "description": "insight ids (P3) changed by rephrase / merge / drop"},
        "after": {"type": "string", "description": "the new insight text; empty for drop"},
        "why": {"type": "string"},
        "sources": {"type": "array", "items": {"type": "string"}},
    },
}
PROPOSAL = {"type": "object", "additionalProperties": False, "required": ["summary", "entries"],
            "properties": {"summary": {"type": "string"}, "entries": {"type": "array", "items": ENTRY}}}
REVISION = {"type": "object", "additionalProperties": False, "required": ["entries"], "properties": {"entries": {"type": "array", "items": {
    **ENTRY, "required": ENTRY["required"] + ["id", "reply", "withdraw"],
    "properties": ENTRY["properties"] | {"id": {"type": "string"}, "reply": {"type": "string", "description": "one or two sentences answering the comment"},
                                         "withdraw": {"type": "boolean", "description": "true if the comment shows the change should not be made at all"}}}}}}
GRADES = {"type": "object", "additionalProperties": False, "required": ["grades"], "properties": {"grades": {"type": "array", "items": {
    "type": "object", "additionalProperties": False,
    "required": ["id", "fit", "why", "risks", "unknown", "research", "remote", "wildcard"],
    "properties": {"id": {"type": "string"}, "fit": {"type": "integer", "minimum": 1, "maximum": 10}, "why": {"type": "string"},
                   "risks": {"type": "string"}, "unknown": {"type": "string"},
                   "research": {"type": "string", "enum": ["none", "little", "some", "lots", "unknown"]},
                   "remote": {"type": "string"}, "wildcard": {"type": "boolean"}}}}}}

EMPLOYER = ("The company the person would work for. If the posting names a different company than the poster as the employer "
            "(posted on its behalf), that company's name as written. If the poster is the employer, the poster's name exactly as given. "
            "Null if the poster is a recruiter or intermediary and the client is not named. Clients, partners, parent groups and "
            "products merely mentioned are not the employer. Never guess.")
GATE = {"type": "object", "additionalProperties": False, "required": ["keep", "reason", "employer"],
        "properties": {"keep": {"type": "boolean"}, "reason": {"type": "string", "description": "one short line"},
                       "employer": {"type": ["string", "null"], "description": EMPLOYER}}}

DRAFT_FIELDS = ("city", "country", "experience", "search", "must_have", "wants", "avoids")
DRAFT = {"type": "object", "additionalProperties": False, "required": list(DRAFT_FIELDS),
         "properties": {name: {"type": "string"} for name in DRAFT_FIELDS}}

NUM, TEXT = {"type": ["number", "null"]}, {"type": ["string", "null"]}
FIGURE = {"type": "object", "additionalProperties": False, "required": ["value", "year", "basis", "source"],
          "properties": {"value": NUM, "year": {"type": ["integer", "null"]}, "source": TEXT,
                         "basis": {"type": "string", "enum": company.BASES, "description": "official: annual report or company filing; registry: filed accounts from a company register or a summary of them; press: news; estimate: third-party estimate"}}}
COMPANY_FIELDS = {
    "summary": {"type": "string", "description": "one line: what kind of company, how big, and what the local office does"},
    "introduction": {"type": "string", "description": "3-5 sentences: what the company does, for whom, how it makes money, and how it sees the world (its stated mission, values, culture)"},
    "quotes": {"type": "array", "items": {"type": "object", "additionalProperties": False, "required": ["text", "source"], "properties": {"text": {"type": "string"}, "source": TEXT}},
               "description": "up to 3 slogans, mission statements or telling quotes from leaders, copied word for word from a page you read"},
    "resolved_name": {"type": "string"}, "website": TEXT, "parent_group": TEXT, "hq_country": TEXT,
    "ownership": {"type": "string", "enum": ["public", "private", "vc-backed", "pe-owned", "subsidiary", "state", "unknown"]},
    "ticker": {"type": ["string", "null"], "description": "Yahoo Finance symbol (BLK, ENR.DE) of the company or of the listed group that owns most of it; null if none"},
    "founded": {"type": ["integer", "null"]}, "industry": TEXT,
    "employees_global": FIGURE, "revenue_global_usd": FIGURE, "local_entity": TEXT, "employees_local": FIGURE, "revenue_local_usd": FIGURE,
    "countries_with_offices": {"type": "array", "items": {"type": "string"}},
    "headcount_trend": TEXT, "funding_total_usd": FIGURE, "last_round": TEXT, "valuation_usd": FIGURE,
    "profitable": TEXT, "recent_layoffs": TEXT, "glassdoor_rating": FIGURE,
    "local_office_role": {"type": ["string", "null"], "description": "R&D hub, shared services, sales, delivery or headquarters, and what it builds"},
    "ai_research_signal": {"type": ["string", "null"], "description": "papers, open source, AI/ML teams or labs; 'none found' if none"},
    "notes": TEXT,
}
COMPANY = {"type": "object", "additionalProperties": False, "required": list(COMPANY_FIELDS), "properties": COMPANY_FIELDS}


USAGE = {}  # five-hour usage of the logged-in account: {"utilization": 0-1, "resets_at": unix time}; one process, one user


def claude_cli() -> str | None:
    """The CLI the Agent SDK runs: the one it ships with, else the installed one."""
    bundled = Path(claude_agent_sdk.__file__).parent / "_bundled" / "claude"
    return str(bundled) if bundled.exists() else shutil.which("claude")


def note_usage(event: RateLimitEvent) -> None:
    """The CLI sends the account's usage windows with the first event of each call (checked 2026-12-02: not again mid-session)."""
    if window := event.rate_limit_info.raw.get("unifiedWindows", {}).get("five_hour"):
        USAGE.update(utilization=window["utilization"], resets_at=window["resetsAt"])


def usage() -> float | None:
    return USAGE.get("utilization")


def prompt(name: str, **values) -> str:
    text = (PROMPTS / f"{name}.md").read_text()
    for key, value in values.items():
        text = text.replace("{{" + key + "}}", value)
    return text


async def ask(text: str, schema: dict | None = None, effort: str = "medium", budget_usd: float = 1.0,
              mcp: dict | None = None, allowed: list[str] | None = None, tools: list[str] | None = None,
              max_turns: int = 6, model: str = MODEL, log=print) -> tuple:
    """One agent call. Returns (structured output or final text, cost in USD). `tools`: built-in tools (only web ones are used)."""
    options = ClaudeAgentOptions(
        tools=tools or [], allowed_tools=(allowed or []) + (tools or []), mcp_servers=mcp or {}, strict_mcp_config=True, setting_sources=[],
        model=model, effort=effort, max_turns=max_turns, max_budget_usd=budget_usd,
        output_format={"type": "json_schema", "schema": schema} if schema else None,
    )
    result = None
    async for message in query(prompt=text, options=options):
        if isinstance(message, ResultMessage):
            result = message
        elif isinstance(message, RateLimitEvent):
            note_usage(message)
    if result.is_error or result.subtype != "success":
        raise RuntimeError(f"agent failed: {result.subtype} {result.errors or result.result}")
    return (result.structured_output if schema else result.result), result.total_cost_usd or 0.0


# Profiler and reviser

async def propose(base: str, preferences: str, evidence: str, history: str, seed: bool, log=print) -> tuple[dict, float]:
    task = ("There is no feedback yet. Propose a first set of preferences that follows from the person's experience: "
            "the kinds of roles, work and environments it points to, and search terms worth adding. Keep it to the "
            "few insights you are most confident about, and phrase uncertain ones as open questions."
            if seed else
            "Propose the changes that the feedback above calls for.")
    text = prompt("profiler", base=base, preferences=preferences, evidence=evidence or "(none)", history=history or "(none)", task=task)
    return await ask(text, PROPOSAL, effort="high", budget_usd=1.5, log=log)


async def revise(base: str, preferences: str, entries: list[dict], history: str, log=print) -> tuple[dict, float]:
    task = ("The user commented on these proposed entries. For each one, return a revised entry with the same `id` "
            "that takes the comment into account, a short `reply` to the comment, and `withdraw: true` if the "
            "comment shows the change should not be made.\n\n" + json.dumps(entries, ensure_ascii=False, indent=1))
    text = prompt("profiler", base=base, preferences=preferences, evidence="(see the comments below)", history=history or "(none)", task=task)
    return await ask(text, REVISION, effort="high", budget_usd=1.0, log=log)


# Setup drafter

async def draft_setup(documents: str, form: str, log=print) -> tuple[dict, float]:
    """The setup form's fields, drafted from the text of the user's own documents and what the form holds."""
    return await ask(prompt("setup_draft", documents=documents, form=form), DRAFT, effort="medium", budget_usd=1.0, log=log)


# Scout

def site_help(site: str, location: Location) -> str:
    """How `search` works on this site: the tool's description, also part of the scout prompt."""
    if site == "linkedin":
        return (f"`search(keywords, remote)`: LinkedIn jobs posted in the last {linkedin.SEARCH_DAYS} days in {location.label}, by relevance. "
                f"`remote=true` searches remote jobs open to {location.country} instead. A search returns up to 60 cards and relevance "
                "drops fast within them, so go deeper with narrower keywords, not more cards. Each search is one page.")
    return ("`search(keywords, category, page)`: Profession.hu, the largest Hungarian job board, 20 cards per page. "
            "`category=true` lists the 'AI és Automatizáció' (AI and automation) category and ignores keywords. "
            "Keyword search is loose (\"llm\" also returns DevOps and marketing jobs). AI roles are often titled "
            "Data Scientist or Python developer. Cards don't show the posting date.")


SEARCH_SCHEMA = {
    "linkedin": {"type": "object", "properties": {"keywords": {"type": "string"}, "remote": {"type": "boolean"}}, "required": ["keywords"]},
    "profession": {"type": "object", "properties": {"keywords": {"type": "string"}, "category": {"type": "boolean"}, "page": {"type": "integer"}}},
}


DEPTH = {
    "linkedin": ("A search returns up to 60 cards and relevance drops within them, so depth means narrower keywords and "
                 "`remote=true`, not more cards."),
    "profession": ("A query whose page had kept jobs earns its next page (`page=2`, `3`). Page the AI category until two "
                   "pages bring no kept jobs."),
}


def scout_tools(crawler: Crawler, run_log: dict, gate_context: str, scout_stop) -> list:
    """The scout's only tools: paced search and open_jobs on one site. Any stop ends the site for this run."""

    async def screen(job: dict) -> dict:
        """Gate one saved job; runs while the crawler waits before the next page."""
        verdict, cost = await gate(job, gate_context)
        screened = {"keep": verdict["keep"], "reason": verdict["reason"], "model": GATE_MODEL, "run": crawler.run, "at": store.now()}
        store.update_job(job["id"], store.employer_fields(job, verdict["employer"]) | {"screen": screened})
        run_log["cost_usd"] = run_log.get("cost_usd", 0) + cost
        return verdict

    def stop(e: Exception | str) -> dict:
        crawler.stopped = str(e)
        run_log.setdefault("stops", []).append(str(e))
        return {"content": [{"type": "text", "text": f"STOP: {e}. Finish now without calling any tool."}]}

    @tool("search", site_help(crawler.site, crawler.location), SEARCH_SCHEMA[crawler.site])
    async def search(args):
        if reason := crawler.stopped or scout_stop():
            return stop(reason)
        query_args = {k: v for k, v in args.items() if v not in (None, "")}
        try:
            cards = await crawler.search(**query_args)
        except (Blocked, PageBudget) as e:
            return stop(e)
        run_log.setdefault("searches", []).append(query_args | {"cards": len(cards), "new": sum(not c["known"] for c in cards)})
        lines = [f"{c['id']} | {c['title']} | {c['company']} | {c['location']}" + (f" | known{'' if c['known'] is True else ' as ' + c['known']}" if c["known"] else "") for c in cards]
        return {"content": [{"type": "text", "text": f"{len(cards)} cards ({crawler.opened}/{crawler.max_jobs} new jobs opened)\n" + "\n".join(lines)}]}

    @tool("open_jobs", "Open job pages by id (from search cards) and save them. Up to 10 ids per call.",
          {"type": "object", "properties": {"ids": {"type": "array", "items": {"type": "string"}}}, "required": ["ids"]})
    async def open_jobs(args):
        lines, gates = [], {}
        for job_id in args["ids"][:10]:
            if reason := crawler.stopped or scout_stop():
                return stop(reason)
            if not job_id.startswith(crawler.mod.PREFIX + "-"):
                lines.append(f"{job_id}: not a {crawler.site} id, skipped")
                continue
            try:
                job = await crawler.open_job(job_id, source=f"scout:{crawler.site}")
            except (Blocked, PageBudget) as e:
                lines.append(stop(e)["content"][0]["text"])
                break
            except PageFailed as e:
                lines.append(f"{job_id}: failed | {e}")
                continue
            if job:
                run_log.setdefault("opened", []).append(job_id)
                if not job.get("screen") and not job.get("saved_on_platform"):  # the user's own picks and reopened jobs are not screened
                    gates[job_id] = asyncio.create_task(screen(job))
            lines.append(f"{job_id}: " + (f"saved | {job['title']} | {store.employer_label(job)}" if job else "no posting found"))
        for job_id, verdict in zip(gates, await asyncio.gather(*gates.values())):
            i = next(i for i, line in enumerate(lines) if line.startswith(job_id + ":"))
            job = store.load_job(job_id)
            lines[i] = f"{job_id}: {'kept' if verdict['keep'] else 'dropped'} | {job['title']} | {store.employer_label(job)}" + ("" if verdict["keep"] else f" | {verdict['reason']}")
        return {"content": [{"type": "text", "text": "\n".join(lines) + f"\n({crawler.opened}/{crawler.max_jobs} new jobs opened)"}]}

    return [search, open_jobs]


async def scout(crawler: Crawler, preferences: str, gate_context: str, yields: str, run_log: dict, scout_stop, log=print) -> tuple[str, float]:
    names = {"linkedin": "LinkedIn", "profession": "Profession.hu"}
    extra = " (and the AI category, `category=true`)" if crawler.site == "profession" else ""
    text = prompt("scout", site_name=names[crawler.site], preferences=preferences, site_help=site_help(crawler.site, crawler.location), yields=yields or "(no searches yet)",
                  max_jobs=str(crawler.max_jobs - crawler.opened), extra_queries=extra, depth=DEPTH[crawler.site])
    allowed = [f"mcp__{crawler.site}__search", f"mcp__{crawler.site}__open_jobs"]
    mcp = {crawler.site: create_sdk_mcp_server(name=crawler.site, tools=scout_tools(crawler, run_log, gate_context, scout_stop))}
    return await ask(text, effort="medium", budget_usd=4.0, mcp=mcp, allowed=allowed, max_turns=80, log=log)


async def gate(job: dict, context: str, log=print) -> tuple[dict, float]:
    """Keep or drop one opened job on a clear contradiction with the base, Must have and Avoids, and name its employer."""
    text = prompt("gate", context=context, job=job_brief(job, max_chars=4000))
    return await ask(text, GATE, effort="low", budget_usd=0.1, max_turns=1, model=GATE_MODEL, log=log)


# Grader

def job_brief(job: dict, max_chars: int = 6000) -> str:
    facts = {k: job.get(k) for k in ("title", "company", "posted_by", "location", "salary", "seniority", "employment", "applicants", "remote")} | {"posted": store.posted_date(job)}
    facts = {k: v for k, v in facts.items() if v}
    if job.get("saved_on_platform"):
        facts["note"] = f"the user saved this job on {job['site']}"
    about = f"\nAbout the company (web research): {job['company_brief']}" if job.get("company_brief") else ""
    return f"### {job['id']}\n{json.dumps(facts, ensure_ascii=False)}{about}\n\n{(job.get('description') or '')[:max_chars]}"


async def grade(base: str, preferences: str, feedback: str, jobs: list[dict], log=print) -> tuple[dict, float]:
    text = prompt("grader", base=base, preferences=preferences, feedback=feedback or "(no feedback yet)",
                  jobs="\n\n".join(job_brief(j) for j in jobs))
    return await ask(text, GRADES, effort="medium", budget_usd=1.5, log=log)


# Company researcher

async def research_company(name: str, job_location: str | None, location: Location, log=print) -> tuple[dict, float]:
    """Web research on one employer. The prompt holds only the name, the city from the posting and the user's country."""
    registries = prompt("company_registries_hungary").strip() if location.is_hungary else ""
    text = prompt("company", company=name, location=job_location or location.label, country=location.country, registries=registries)
    return await ask(text, COMPANY, effort="medium", budget_usd=1.0, tools=["WebSearch", "WebFetch"], max_turns=25, log=log)
