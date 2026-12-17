"""Company figures: revenue per employee from whatever the research found, labelled with how solid it is."""

BASES = ["official", "registry", "press", "estimate"]  # strongest first: annual report, filed accounts, news, third-party estimate


def per_employee(revenue: dict, employees: dict) -> dict | None:
    """Revenue / headcount, or None if either is missing. Takes the weaker basis of the two and notes a year mismatch."""
    if not revenue.get("value") or not employees.get("value"):
        return None
    basis = max(revenue["basis"], employees["basis"], key=BASES.index)
    years = (revenue.get("year"), employees.get("year"))
    note = f"revenue {years[0]}, staff {years[1]}" if years[0] != years[1] else ""
    return {"value": round(revenue["value"] / employees["value"]), "year": years[0], "basis": basis, "note": note}


def derived(info: dict) -> dict:
    """Revenue per employee for the group and for the Hungarian entity."""
    return {"group": per_employee(info["revenue_global_usd"], info["employees_global"]),
            "hungary": per_employee(info["revenue_hungary_usd"], info["employees_hungary"])}


def money(usd: float) -> str:
    return f"${usd / 1e9:.1f}B" if usd >= 1e9 else f"${usd / 1e6:.1f}M" if usd >= 1e6 else f"${usd / 1e3:.0f}k"


def brief(company: dict) -> str:
    """One line for the grader: what kind of company it is and what the Budapest office does."""
    info, per = company["info"], company["per_employee"]
    parts = [info["summary"]]
    for label, p in (("group", per["group"]), ("Hungary", per["hungary"])):
        if p:
            parts.append(f"revenue/employee ({label}, {p['basis']}, {p['year']}): {money(p['value'])}")
    if stock := company.get("stock"):
        if "change" in stock:
            parts.append(f"share price 1y {stock['change']:+.0%} ({stock['ticker']})")
    return "; ".join(parts)
