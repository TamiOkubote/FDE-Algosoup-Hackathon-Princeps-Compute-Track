"""Read-only analyst: fixed templates over validated run metrics. No language model, no write access.

Every number in an answer is rendered from a metric ID; an answer whose template names a missing
metric is refused rather than filled in.
"""

from __future__ import annotations

import re

ALLOWED_TOOLS = ["get_run", "compare_runs", "get_ledger", "get_source"]
WRITE_WORDS = re.compile(r"\b(amend|execute|trade|buy|sell|place|cancel|resize|set|change|update|delete|apply)\b", re.I)
QUESTIONS = ["Why did the budget fail?", "Which hedge should we choose?", "How does the cap compare?",
             "Where does the price come from?", "What is the minimum budget?", "Compare with run <run_id>"]

FORMATS = {"usd": lambda v: f"${v:,.0f}", "usd_per_hour": lambda v: f"${v:,.4f}", "pct": lambda v: f"{v:.3%}",
           "ratio": lambda v: f"{v:.0f}%", "count": lambda v: f"{v:,.0f}", "text": str}


def metrics(run: dict, reverse: dict | None = None) -> dict[str, dict]:
    """Flatten a run into metric ID -> {value, unit}."""
    m: dict[str, dict] = {}

    def put(key, value, unit):
        if value is not None:
            m[key] = {"value": value, "unit": unit}

    r = run["resolved_inputs"]
    put("inputs.budget_usd", r["budget_usd"], "usd")
    put("inputs.strike", r["strike"], "usd_per_hour")
    put("inputs.start_price", r["start_price"], "usd_per_hour")
    put("inputs.max_breach", r["max_breach"], "pct")
    put("run.planned_hours", run["planned_hours"], "count")
    put("run.selected_ratio", run["selected_ratio"], "ratio")
    put("run.display_ratio", run["display_ratio"], "ratio")
    if run.get("snapshot"):
        put("source.name", run["snapshot"]["source_name"], "text")
        put("source.observed_at", run["snapshot"]["observed_at"], "text")
        put("source.sha256", run["snapshot"]["sha256"][:12], "text")
    for seed, rows in run["per_seed"].items():
        for row in rows:
            if row["ratio"] in (0, run["display_ratio"], 100):
                base = f"seed{seed}.swap{row['ratio']}"
                put(f"{base}.breach_rate", row["breach_rate"], "pct")
                put(f"{base}.mean_cost", row["mean_cost"], "usd")
                put(f"{base}.cvar95", row["cvar95"], "usd")
    for seed, cap in run["cap"].items():
        put(f"seed{seed}.cap.breach_rate", cap["breach_rate"], "pct")
        put(f"seed{seed}.cap.mean_cost", cap["mean_cost"], "usd")
        put(f"seed{seed}.cap.premium", cap["premium"], "usd")
    if reverse:
        put("reverse.min_budget", reverse["minimum_budget"]["budget_estimate"], "usd")
        put("reverse.min_budget_ratio", reverse["minimum_budget"]["ratio"], "ratio")
        put("reverse.extra_budget", reverse["minimum_budget"]["extra_budget"], "usd")
    return m


def _render(template: str, m: dict[str, dict]) -> dict:
    ids = re.findall(r"\{([a-z0-9_.]+)\}", template)
    missing = [i for i in ids if i not in m]
    if missing:
        return {"answered": False, "answer": "This run does not hold the figures needed to answer that.",
                "missing_metrics": missing, "evidence": []}
    text = template
    for i in ids:
        text = text.replace("{" + i + "}", FORMATS[m[i]["unit"]](m[i]["value"]))
    seen = list(dict.fromkeys(ids))
    return {"answered": True, "answer": text,
            "evidence": [{"metric_id": i, "value": m[i]["value"], "unit": m[i]["unit"]} for i in seen]}


def answer(question: str, run: dict, reverse: dict, other: dict | None = None) -> dict:
    q = question.lower()

    def has(*words):  # whole words only, so "duration" is not "ratio" and "capital" is not "cap"
        return bool(re.search(r"\b(" + "|".join(words) + r")\b", q))
    m = metrics(run, reverse)
    seed = next(iter(run["per_seed"]))
    show = run["display_ratio"]
    out = {"run_id": run["run_id"], "question": question, "tools_used": ["get_run"], "allowed_tools": ALLOWED_TOOLS}

    if WRITE_WORDS.search(q):
        return {**out, "answered": False, "evidence": [], "tools_used": [],
                "answer": "The analyst is read-only. It cannot amend, place or resize a position; it can only explain a stored run."}
    if has("compare", "comparison") and other is not None:
        m2 = {f"other.{k}": v for k, v in metrics(other).items()}
        t = ("Run A uses a {inputs.budget_usd} budget and selects " + ("{run.selected_ratio}" if run["selected_ratio"] is not None else "no ratio") +
             "; run B uses {other.inputs.budget_usd} and selects " + ("{other.run.selected_ratio}" if other["selected_ratio"] is not None else "no ratio") + ".")
        return {**out, **_render(t, {**m, **m2}), "tools_used": ["compare_runs"], "compared_with": other["run_id"]}
    if has("source", "quote", "provenance") or "price come" in q:
        if run.get("snapshot") is None or run.get("scenario_mode"):
            t = "The start price of {inputs.start_price} per GPU-hour was entered by the user; no public quote backs this run."
        else:
            t = ("The start price is {inputs.start_price} per GPU-hour from {source.name}, observed {source.observed_at} "
                 "(snapshot SHA-256 {source.sha256}…).")
        return {**out, **_render(t, m), "tools_used": ["get_run", "get_source"]}
    if "minimum budget" in q or "how much budget" in q:
        t = ("The lowest budget estimate is {reverse.min_budget} at a {reverse.min_budget_ratio} hedge, "
             "against the entered budget of {inputs.budget_usd}.")
        return {**out, **_render(t, m)}
    if has("cap"):
        t = (f"On seed {seed} the full annual cap costs {{seed{seed}.cap.mean_cost}} on average including a "
             f"{{seed{seed}.cap.premium}} premium and exceeds the budget in {{seed{seed}.cap.breach_rate}} of years; "
             f"the {show}% swap exceeds it in {{seed{seed}.swap{show}.breach_rate}}.")
        return {**out, **_render(t, m)}
    if has("fail", "fails", "failed", "breach", "breaches", "exceed", "exceeds", "shortfall") or (has("why") and has("budget", "limit", "spend", "spending", "cost")):
        if run["selected_ratio"] is None:
            t = ("No hedge ratio meets the {inputs.max_breach} limit. The estimated budget rises to {reverse.min_budget}. "
                 "The gap is {reverse.extra_budget} even at {reverse.min_budget_ratio} coverage of planned hours. "
                 "Billed hours and supplier prices still differ from the contract.")
        else:
            t = (f"The budget does not fail at the selected ratio. Unhedged, {{seed{seed}.swap0.breach_rate}} of simulated years "
                 f"exceed {{inputs.budget_usd}}; at {{run.selected_ratio}} the rate is {{seed{seed}.swap{show}.breach_rate}}, "
                 "inside the {inputs.max_breach} limit.")
        return {**out, **_render(t, m)}
    if has("hedge", "ratio", "recommend", "recommended", "choose"):
        if run["selected_ratio"] is None:
            t = "No ratio passes in every seed, so none is recommended. The closest estimate needs a budget of {reverse.min_budget}."
        else:
            t = (f"{{run.selected_ratio}} is the smallest ratio that keeps breaches within {{inputs.max_breach}} in every seed. "
                 f"On seed {seed} it raises the mean cost from {{seed{seed}.swap0.mean_cost}} to {{seed{seed}.swap{show}.mean_cost}} "
                 f"and cuts the worst-5% mean from {{seed{seed}.swap0.cvar95}} to {{seed{seed}.swap{show}.cvar95}}.")
        return {**out, **_render(t, m)}
    return {**out, "answered": False, "evidence": [], "tools_used": [],
            "answer": "No template matches that question. Supported questions: " + " ".join(QUESTIONS)}
