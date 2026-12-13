"""FastAPI calculation service."""

from __future__ import annotations

import csv
import hashlib
import io
import json
from pathlib import Path

import numpy as np
from fastapi import FastAPI, HTTPException, Query
from fastapi.encoders import jsonable_encoder as jsonable
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse
from fastapi.staticfiles import StaticFiles

from . import MODEL_VERSION, market
from .contracts import AnalysisRequest, LedgerRequest, par_swap_rate
from .simulation import (first_passing, histograms, ledger, path_sample, scan_ratios, select_ratio, simulate,
                         summarise)

app = FastAPI(title="ComputeShield", version=MODEL_VERSION)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

_results: dict[str, dict] = {}
STRESS_CASES = [
    ("Index volatility 0.55", {"sigma": 0.55}, "More price cover helps"),
    ("Usage dispersion 0.25", {"demand": 0.25}, "Fixed hours do not match actual use"),
    ("Provider spread 0.25", {"basis": 0.25}, "Provider tracks index poorly"),
]


def _resolve(req: AnalysisRequest) -> tuple[dict, dict | None, list[str]]:
    """Fill in the start price from the archived snapshot unless the user supplied one."""
    warnings: list[str] = []
    view = None
    try:
        view = market.snapshot_view(market.load_snapshot(req.snapshot_id), req.gpu, req.node_gpus)
    except market.SnapshotError as exc:
        if req.snapshot_id is not None or req.start_price is None:
            raise HTTPException(422, f"Snapshot unavailable: {exc}") from exc
        warnings.append(f"No market snapshot: {exc}")
    resolved = req.model_dump()
    if req.start_price is not None:
        warnings.append("Scenario mode: the start price was entered by the user, not taken from a public quote.")
    else:
        if view["selected"] is None:
            raise HTTPException(422, "No eligible quote in the snapshot; supply start_price to run a labelled scenario.")
        resolved["start_price"] = view["selected"]["usd_per_gpu_hour"]
    if view:
        resolved["snapshot_id"] = view["snapshot_id"]
        warnings.extend(view["warnings"])
    return resolved, view, warnings


def _paths(r: dict, seed: int, **override):
    p = {**r, **override}
    return simulate(seed, p["paths"], p["months"], p["gpu_count"] * p["hours_per_month"], p["start_price"],
                    p["long_run_price"], p["kappa"], p["sigma"], p["basis"], p["demand"], p["strike"])


@app.get("/v1/health")
def health():
    return {"status": "ok", "model_version": MODEL_VERSION}


@app.get("/v1/snapshots/latest")
def latest_snapshot(gpu: str = "H100", node_gpus: int = Query(8, ge=1, le=1024), refresh: bool = False):
    refresh_error = None
    if refresh:
        _, refresh_error = market.refresh_snapshot()
    try:
        view = market.snapshot_view(market.load_snapshot(), gpu, node_gpus)
    except market.SnapshotError as exc:
        raise HTTPException(503, f"No usable snapshot: {exc}") from exc
    if refresh_error:
        view["warnings"].insert(0, f"Live refresh failed ({refresh_error}); showing the last valid snapshot, "
                                   f"observed {view['observed_at']}.")
    view["refresh_failed"] = bool(refresh_error)
    return view


@app.post("/v1/analysis")
def analysis(req: AnalysisRequest):
    r, view, warnings = _resolve(req)
    q_month = req.planned_hours_per_month
    q_total = req.planned_hours
    premium = req.cap_premium_per_hour * q_total
    ratios = req.ratios

    per_seed, cap, swap_rate = {}, {}, {}
    for seed in req.seeds:
        paths = _paths(r, seed)
        per_seed[seed] = scan_ratios(paths, ratios, req.budget_usd)
        payout_se = float(paths.call.std(ddof=1) / np.sqrt(paths.call.size))
        cap[seed] = {**summarise(paths.invoice - paths.call + premium, req.budget_usd),
                     "premium": premium, "mean_payout": float(paths.call.mean()), "mean_payout_se": payout_se}
        forwards = paths.index.mean(axis=1)
        swap_rate[seed] = {"forward_curve": forwards.tolist(),
                           "par_rate": par_swap_rate(forwards, q_month, np.full(req.months, req.discount_rate))}

    selected, detail = select_ratio(per_seed, req.max_breach)
    if selected is None:
        warnings.append(detail["reason"])
    for seed in req.seeds:
        rows = per_seed[seed]
        margin = [row for row in rows if abs(row["breach_rate"] - req.max_breach) <= 1.96 * row["breach_se"]]
        for row in margin:
            warnings.append(f"Seed {seed}: the {row['ratio']}% hedge is within sampling noise of the limit "
                            f"({row['breaches']:,} breaches against {int(req.max_breach * req.paths + 1e-9):,} allowed).")

    first_seed = req.seeds[0]
    base = _paths(r, first_seed)
    stress = [{"scenario": "Base assumptions", "change": {}, "interpretation": "",
               "breach_at_90": next((x["breach_rate"] for x in per_seed[first_seed] if x["ratio"] == 90), None),
               "first_passing_ratio": first_passing(per_seed[first_seed], req.max_breach)}]
    for name, change, note in STRESS_CASES:
        rows = scan_ratios(_paths(r, first_seed, **change), ratios, req.budget_usd)
        stress.append({"scenario": name, "change": change, "interpretation": note,
                       "breach_at_90": next((x["breach_rate"] for x in rows if x["ratio"] == 90), None),
                       "first_passing_ratio": first_passing(rows, req.max_breach)})

    start = r["start_price"]
    show = selected if selected is not None else detail["closest_ratio"]
    unhedged = per_seed[first_seed][0]
    chosen = next(x for x in per_seed[first_seed] if x["ratio"] == show)
    examples = [
        {"label": "Planned GPU-hours", "formula": f"{req.gpu_count} GPUs x {req.hours_per_month:g} h x {req.months} months",
         "value": q_total},
        {"label": "Constant-price bill", "formula": f"{q_total:,.0f} h x ${start:.2f}", "value": q_total * start},
        {"label": f"Hedged hours at the {show}% ratio", "formula": f"{show}% x {q_total:,.0f} h", "value": show / 100 * q_total},
        {"label": "Fully matched fixed cost", "formula": f"{q_total:,.0f} h x ${req.strike:.2f}", "value": q_total * req.strike},
        {"label": "Change in mean cost", "formula": f"mean at {show}% - mean unhedged (seed {first_seed})",
         "value": chosen["mean_cost"] - unhedged["mean_cost"]},
        {"label": "Change in worst-5% mean", "formula": f"tail mean at {show}% - tail mean unhedged (seed {first_seed})",
         "value": chosen["cvar95"] - unhedged["cvar95"]},
        {"label": "Cap premium", "formula": f"{q_total:,.0f} h x ${req.cap_premium_per_hour:.2f}", "value": premium},
    ]
    digest = hashlib.sha256(json.dumps({"inputs": r, "model": MODEL_VERSION, "snapshot": view["sha256"] if view else None},
                                       sort_keys=True).encode()).hexdigest()
    result = {
        "run_id": f"run-{digest[:16]}",
        "model_version": MODEL_VERSION,
        "resolved_inputs": r,
        "snapshot": None if view is None else {k: view[k] for k in ("snapshot_id", "sha256", "source_name", "source_url",
                                                                     "observed_at", "retrieved_at", "stale")},
        "scenario_mode": req.start_price is not None,
        "planned_hours": q_total,
        "baseline_cost": q_total * start,
        "candidate_ratios": ratios,
        "per_seed": {str(s): rows for s, rows in per_seed.items()},
        "cap": {str(s): v for s, v in cap.items()},
        "scenario_swap_rate": {str(s): v for s, v in swap_rate.items()},
        "selected_ratio": selected,
        "selection": detail,
        "display_ratio": show,
        "stress_tests": stress,
        "histogram": {"seed": first_seed, **histograms(base, ratios, base.invoice - base.call + premium)},
        "path_sample": {"seed": first_seed, "paths": path_sample(base, req.budget_usd)},
        "calculation_examples": examples,
        "warnings": warnings,
        "assumptions": [
            "The start price is a published list price before tax; availability is unverified.",
            "Workload, budget, fixed rate, cap premium and all stochastic parameters are assumptions, not fitted values.",
            "Excludes tax, financing, collateral, margin, transaction costs, counterparty default and delivery interruptions.",
            "Monthly fixings, no upfront swap charge. The fixed rate and cap premium are not dealer quotes.",
        ],
    }
    _results.setdefault(result["run_id"], result)
    if len(_results) > 64:
        _results.pop(next(iter(_results)))
    return result


@app.get("/v1/analysis/{run_id}")
def get_analysis(run_id: str):
    if run_id not in _results:
        raise HTTPException(404, "unknown run")
    return _results[run_id]


def _ledger(req: LedgerRequest) -> tuple[dict, dict]:
    if req.seed not in req.seeds:
        raise HTTPException(422, "seed must be one of the analysis seeds")
    if req.path >= req.paths:
        raise HTTPException(422, "path is out of range")
    r, _, _ = _resolve(req)
    out = ledger(_paths(r, req.seed), req.path, req.hedge_ratio, req.planned_hours_per_month, req.strike)
    return {"seed": req.seed, "path": req.path, "hedge_ratio": req.hedge_ratio, "model_version": MODEL_VERSION,
            "resolved_inputs": r, **out}, r


@app.post("/v1/ledger")
def path_ledger(req: LedgerRequest):
    return _ledger(req)[0]


@app.post("/v1/ledger.csv", response_class=PlainTextResponse)
def path_ledger_csv(req: LedgerRequest):
    out, r = _ledger(req)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["# ComputeShield monthly ledger", f"model={MODEL_VERSION}", f"seed={req.seed}", f"path={req.path}",
                f"hedge_ratio={req.hedge_ratio}"])
    w.writerow(["# inputs", json.dumps(r, sort_keys=True)])
    cols = ["month", "planned_hours", "billed_hours", "reference_rate", "provider_price", "gross_invoice",
            "settlement", "net_cost"]
    w.writerow(cols)
    for row in out["rows"]:
        w.writerow([repr(row[c]) if isinstance(row[c], float) else row[c] for c in cols])
    t = out["totals"]
    w.writerow(["total", "", repr(t["billed_hours"]), "", "", repr(t["gross_invoice"]), repr(t["settlement"]),
                repr(t["net_cost"])])
    return PlainTextResponse(buf.getvalue(), media_type="text/csv", headers={
        "Content-Disposition": f'attachment; filename="ledger-seed{req.seed}-path{req.path}.csv"'})


from . import v2  # noqa: E402  (v2 uses the helpers above)

app.include_router(v2.router)

_dist = Path(__file__).resolve().parent.parent / "frontend" / "dist"
if _dist.exists():
    app.mount("/", StaticFiles(directory=_dist, html=True), name="ui")
