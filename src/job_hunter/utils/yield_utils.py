"""What each search query brought: cards seen, jobs opened, kept by the gate, average fit, the user's reactions.

Pure functions; the runner loads jobs, feedback and runs. Pages of one query add up (the page is not in the key).
"""
POSITIVE = {"applied", "interesting"}
EMPTY = {"searches": 0, "cards": 0, "new": 0, "opened": 0, "kept": 0, "fits": [], "pos": 0, "neg": 0, "runs": set()}


def query_key(site: str, query: dict) -> str:
    parts = [f"{k}={str(v).lower()}" for k, v in sorted(query.items()) if k != "page" and v not in (None, "", False)]
    return f"{site} | " + " ".join(parts)


def yields(jobs: list[dict], feedback: dict, runs: list[dict]) -> dict[str, dict]:
    rows = {}

    def row(site, query):
        return rows.setdefault(query_key(site, query), {k: type(v)() for k, v in EMPTY.items()})

    for run in runs:
        for site, site_log in run.get("sites", {}).items():
            for s in site_log.get("searches", []):
                r = row(site, {k: v for k, v in s.items() if k not in ("cards", "new")})
                r["searches"] += 1
                r["cards"] += s["cards"]
                r["new"] += s.get("new", 0)
                r["runs"].add(run["n"])
    for j in jobs:
        if not (found := j.get("found_by")):
            continue
        r = row(found["site"], found["query"])
        r["opened"] += 1
        if (j.get("screen") or {}).get("keep") is not False:
            r["kept"] += 1
            if j.get("grade"):
                r["fits"].append(j["grade"]["fit"])
        if f := feedback.get(j["id"]):
            r["pos" if f["status"] in POSITIVE else "neg"] += 1
    for r in rows.values():
        r["avg_fit"] = round(sum(r["fits"]) / len(r["fits"]), 1) if r["fits"] else None
        r["runs"] = len(r.pop("runs"))
        del r["fits"]
    return rows


def yield_table(rows: dict[str, dict], site: str | None = None, limit: int = 15) -> str:
    """Markdown table, best first. The user's reactions outweigh grades."""
    picked = {k: r for k, r in rows.items() if not site or k.startswith(f"{site} | ")}
    best = sorted(picked.items(), key=lambda kv: (kv[1]["pos"] > 0, kv[1]["pos"] - kv[1]["neg"], kv[1]["avg_fit"] or 0, kv[1]["kept"]), reverse=True)[:limit]
    lines = ["| query | runs | searches | cards | new | opened | kept | avg fit | liked | disliked |", "|---|---|---|---|---|---|---|---|---|---|"]
    for key, r in best:
        lines.append(f"| {key.split(' | ', 1)[1] if site else key} | {r['runs']} | {r['searches']} | {r['cards']} | {r['new']} | {r['opened']} | {r['kept']} | {r['avg_fit'] or '-'} | {r['pos']} | {r['neg']} |")
    return "\n".join(lines)
