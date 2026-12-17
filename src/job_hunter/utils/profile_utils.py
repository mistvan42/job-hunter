"""private/preferences.md: sections of insights, each `- [P12] text _(from: li-1, ph-2)_`.

The file changes in two ways, both by code: accepted proposal entries (`apply_proposal`) and the user's own edits (`edit`).
"""
import re

from job_hunter.utils import store_utils as store

SECTIONS = ("Search", "Must have", "Wants", "Avoids", "Open questions")
LINE = re.compile(r"^- \[(P\d+)\] (.*?)(?: _\(from: (.*)\)_)?$")


def parse(text: str) -> dict:
    """{"intro": str, "sections": {name: [{"id", "text", "sources"}]}} (sections keep file order)."""
    intro, sections, current = [], {}, None
    for line in text.splitlines():
        if line.startswith("## "):
            current = sections.setdefault(line[3:].strip(), [])
        elif current is None:
            intro.append(line)
        elif m := LINE.match(line.strip()):
            current.append({"id": m[1], "text": m[2], "sources": [s.strip() for s in (m[3] or "").split(",") if s.strip()]})
    return {"intro": "\n".join(intro).strip(), "sections": sections}


def render(prefs: dict) -> str:
    out = [prefs["intro"], ""]
    for name, insights in prefs["sections"].items():
        out += [f"## {name}", ""]
        for i in insights:
            sources = f" _(from: {', '.join(i['sources'])})_" if i["sources"] else ""
            out.append(f"- [{i['id']}] {i['text']}{sources}")
        out.append("")
    return "\n".join(out).rstrip() + "\n"


def from_lines(sections: dict[str, str]) -> str:
    """A first preferences file from what the user typed: one insight per line in each section."""
    prefs = {"intro": "# Preferences", "sections": {name: [] for name in SECTIONS}}
    for name in SECTIONS:
        for line in filter(None, map(str.strip, sections.get(name, "").splitlines())):
            apply_entry(prefs, {"op": "add", "section": name, "after": line, "sources": ["user"]})
    return render(prefs)


def load() -> dict:
    return parse(store.PREFERENCES.read_text() if store.PREFERENCES.exists() else "")


def version() -> int:
    """Number of applied proposals and direct edits: graded jobs remember it, so stale grades can be redone."""
    return sum(1 for n in store.proposal_numbers() if store.load_proposal(n)["status"] == "applied") + len(store.read_json(store.PROFILE_EDITS, []))


def insights(prefs: dict) -> dict:
    return {i["id"]: (name, i) for name, items in prefs["sections"].items() for i in items}


def next_id(prefs: dict) -> str:
    return f"P{max((int(i[1:]) for i in insights(prefs)), default=0) + 1}"


def apply_entry(prefs: dict, entry: dict) -> str:
    """Apply one add / rephrase / merge / drop entry in place; returns the id it wrote or removed."""
    by_id = insights(prefs)
    targets = [t for t in entry.get("targets", []) if t in by_id]
    if entry["op"] != "add" and not targets:
        raise ValueError(f"entry {entry['id']}: none of its targets {entry.get('targets')} exist any more")
    if entry["op"] == "add":
        new = {"id": next_id(prefs), "text": entry["after"], "sources": entry.get("sources", [])}
        prefs["sections"].setdefault(entry.get("section") or "Wants", []).append(new)
        return new["id"]
    if entry["op"] == "drop":
        for t in targets:
            section, item = by_id[t]
            prefs["sections"][section].remove(item)
        return ", ".join(targets)
    # rephrase / merge: the first target keeps its place and id, the others are removed
    section, keep = by_id[targets[0]]
    sources = list(dict.fromkeys(s for t in targets for s in by_id[t][1]["sources"]))
    keep.update(text=entry["after"], sources=list(dict.fromkeys(sources + entry.get("sources", []))))
    for t in targets[1:]:
        prefs["sections"][by_id[t][0]].remove(by_id[t][1])
    return keep["id"]


def apply_proposal(n: int) -> list[str]:
    """Write the accepted entries of proposal n into preferences.md and the profile log; returns log lines."""
    proposal, review = store.load_proposal(n), store.load_review(n)
    prefs, lines = load(), []
    for entry in proposal["entries"]:
        decision = review.get(entry["id"], {}).get("decision", "pending")
        if decision != "accept":
            lines.append(f"- {entry['id']} {entry['op']} — **{'rejected' if decision == 'reject' else 'skipped (not reviewed)'}**: {entry.get('after') or entry.get('before')}")
            continue
        written = apply_entry(prefs, entry)
        before = " / ".join(entry.get("before", [])) or "—"
        lines.append(f"- {entry['id']} **{entry['op']}** {written}: {before} → {entry.get('after') or '(dropped)'}\n"
                     f"  - why: {entry['why']}" + (f" (from: {', '.join(entry['sources'])})" if entry.get("sources") else ""))
    store.PREFERENCES.write_text(render(prefs))
    proposal.update(status="applied", applied=store.now())
    store.save_proposal(proposal)
    log = store.PROFILE_LOG.read_text() if store.PROFILE_LOG.exists() else "# Profile log\n\nEvery applied change to `private/preferences.md`, newest last.\n"
    store.PROFILE_LOG.write_text(log + f"\n## Proposal {n} — applied {proposal['applied'][:10]}\n\n{proposal.get('summary', '')}\n\n" + "\n".join(lines) + "\n")
    return lines


def edit(op: str, target: str | None = None, text: str = "", section: str = "Wants") -> str:
    """The user's own change, no review: op add (text, section), rephrase (target, text) or drop (target). Returns the id written or removed."""
    prefs = load()
    written = apply_entry(prefs, {"id": "user", "op": op, "targets": [target] if target else [], "after": text, "section": section, "sources": ["user"]})
    store.PREFERENCES.write_text(render(prefs))
    at = store.now()
    store.write_json(store.PROFILE_EDITS, store.read_json(store.PROFILE_EDITS, []) + [{"at": at, "op": op, "id": written}])
    log = store.PROFILE_LOG.read_text() if store.PROFILE_LOG.exists() else "# Profile log\n\nEvery applied change to `private/preferences.md`, newest last.\n"
    store.PROFILE_LOG.write_text(log + f"\n## Edited by the user {at[:10]}\n\n- **{op}** {written}: {text or '(dropped)'}\n")
    return written


def sections(prefs_text: str, names: list[str]) -> str:
    """Only the named sections of a preferences text, rendered."""
    prefs = parse(prefs_text)
    return render({"intro": "", "sections": {n: prefs["sections"][n] for n in names if n in prefs["sections"]}})
