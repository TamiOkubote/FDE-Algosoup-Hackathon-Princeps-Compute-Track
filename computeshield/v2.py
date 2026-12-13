"""ComputeShield 2.0 routes: reverse stress, options, portfolio, lender, telemetry twin, analyst, replay."""

from __future__ import annotations

import asyncio
import math
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from . import analyst, credit, forecast, options, portfolio, reverse, service, site, telemetry
from .contracts import AnalysisRequest
from .simulation import simulate

router = APIRouter(prefix="/v2")


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


# ---------- reverse stress and scenario laboratory ----------

class ReverseRequest(AnalysisRequest):
    hedge_ratio: int | None = Field(None, ge=0, le=100)


def _reverse(req: AnalysisRequest, hedge_ratio: int | None = None) -> dict:
    r, _, warnings = service._resolve(req)
    ratios, q = req.ratios, req.planned_hours
    scenarios = []
    for name, change in reverse.SCENARIOS:
        batches = [service._paths(r, s, **change) for s in req.seeds]
        m = reverse.minimum_budget(batches, ratios, req.budget_usd, req.max_breach)
        scenarios.append({"scenario": name, "change": change, **m})
    base = scenarios[0]
    ratio = hedge_ratio if hedge_ratio is not None else base["ratio"]
    need = next((x["required_budget"] for x in base["by_ratio"] if x["ratio"] == ratio), None)
    if need is None:
        raise HTTPException(422, f"hedge_ratio must be one of the scanned ratios: {ratios}")
    return {
        "resolved_inputs": r, "warnings": warnings, "planned_hours": q, "hedge_ratio": ratio,
        "budget_per_hour": req.budget_usd / q, "confidence": 1 - req.max_breach,
        "max_price": [{"ratio": x, "max_price": reverse.max_affordable_price(req.budget_usd, q, x / 100, req.strike)}
                      for x in ratios],
        "minimum_budget": {k: base[k] for k in ("ratio", "budget_estimate", "extra_budget")},
        "required_budget_by_ratio": base["by_ratio"],
        "strike_allowance": reverse.strike_allowance(need, req.budget_usd, ratio / 100 * q, req.strike),
        "scenarios": [{k: s[k] for k in ("scenario", "change", "ratio", "budget_estimate", "extra_budget")} for s in scenarios],
        "notes": [
            "Maximum price assumes fixed volume and a perfect index match; it is a deterministic check, not a risk estimate.",
            f"Budget estimate: for each ratio take the {1 - req.max_breach:.1%} quantile of cost in each batch (the entered breach limit), keep the larger, then choose the ratio with the lowest.",
            "The strike allowance is local: paths are held fixed and no dealer response is modelled.",
        ],
    }


@router.post("/reverse")
def reverse_stress(req: ReverseRequest):
    return _reverse(req, req.hedge_ratio)


class OutageRequest(Strict):
    gpus: int = Field(8, ge=1, le=1_000_000)
    hours: float = Field(24, gt=0, le=8760)
    replacement_rate: float = Field(6.50, gt=0, le=1000)
    contract_rate: float = Field(4.59, gt=0, le=1000)
    credited: bool = True


@router.post("/outage")
def outage(req: OutageRequest):
    return reverse.outage(**req.model_dump())


# ---------- physical site risk ----------

class SiteRequest(Strict):
    lat: float = Field(39.0168, ge=18, le=72)
    lng: float = Field(-77.4597, ge=-180, le=-65)
    refresh: bool = False
    gpus: int = Field(64, ge=1, le=1_000_000)
    downtime_share: float = Field(1.0, ge=0, le=1)
    replacement_rate: float = Field(6.50, gt=0, le=1000)
    contract_rate: float = Field(4.59, gt=0, le=1000)
    credited: bool = True


@router.post("/site")
def site_risk(req: SiteRequest):
    refresh_error = None
    if req.refresh:
        _, refresh_error = site.refresh(req.lat, req.lng)
    try:
        s = site.load_site(req.lat, req.lng)
    except site.SiteError as exc:
        detail = f"No site data for this point: {exc}."
        raise HTTPException(503 if refresh_error else 404,
                            f"{detail} Live lookup failed: {refresh_error}." if refresh_error else f"{detail} Refresh to fetch it from West Kite.") from exc
    out = site.assess(s, req.gpus, req.downtime_share, req.replacement_rate, req.contract_rate, req.credited)
    if refresh_error:
        out["warnings"].insert(0, f"Live lookup failed ({refresh_error}); showing the archived lookup from {s['retrieved_at']}.")
    out["refresh_failed"] = bool(refresh_error)
    return out


# ---------- options ----------

class OptionsRequest(AnalysisRequest):
    strikes: list[float] = Field(default_factory=lambda: [4.00, 4.50, 4.75, 5.00, 5.50], min_length=2, max_length=12)
    tenor: int = Field(12, ge=1, le=12)
    option_strike: float | None = Field(None, gt=0, le=1000)
    rate: float = Field(0.0, ge=0, le=1)


@router.post("/options")
def option_analytics(req: OptionsRequest):
    if req.tenor > req.months:
        raise HTTPException(422, "tenor cannot exceed the simulated months")
    strikes = sorted(set(req.strikes))
    if len(strikes) < 2 or any(k <= 0 or not math.isfinite(k) for k in strikes):
        raise HTTPException(422, "strikes must be at least two distinct positive numbers")
    r, _, warnings = service._resolve(req)
    seed = req.seeds[0]
    k = req.option_strike if req.option_strike is not None else req.strike

    def value(spot, sigma):
        # Same seed, so every bump reuses identical random draws.
        p = simulate(seed, r["paths"], r["months"], req.planned_hours_per_month, spot, r["long_run_price"],
                     r["kappa"], sigma, r["basis"], r["demand"], r["strike"])
        return options.payout_per_hour(p.index, req.tenor, k)

    g = options.greeks(value, r["start_price"], r["sigma"], req.rate, req.tenor / 12)
    shorter = (options.payout_per_hour(service._paths(r, seed).index, req.tenor - 1, k) if req.tenor > 1 else 0.0)
    g["theta_one_month_shorter"] = math.exp(-req.rate * (req.tenor - 1) / 12) * shorter - g["value"]
    return {
        "seed": seed, "spot": r["start_price"], "sigma": r["sigma"], "option_strike": k, "tenor": req.tenor,
        "rate": req.rate, "planned_hours": req.planned_hours, "tenor_hours": req.planned_hours_per_month * req.tenor,
        "surface": options.surface(service._paths(r, seed).index, strikes), "greeks": g, "warnings": warnings,
        "notes": [
            "Each cell is the mean payout per hedged hour of a call on the average of the first 1, 3, 6 or 12 simulated fixings, undiscounted.",
            "A scenario estimate under the stated price model. It excludes risk premia and dealer fees and is not a market price.",
            "Greeks are central finite differences on common random numbers; a value is flagged unstable when halving the bump moves it by more than 5%.",
        ],
    }


# ---------- portfolio ----------

class GpuConfig(Strict):
    name: str = Field(min_length=1, max_length=60)
    cost_per_hour: float = Field(gt=0, le=10_000)
    units_per_hour: float = Field(gt=0, le=1e9)
    capacity_hours: float = Field(ge=0, le=1e9)
    volatility: float = Field(0.0, ge=0, le=3)


class PortfolioRequest(Strict):
    configs: list[GpuConfig] = Field(min_length=1, max_length=12)
    workload_units: float = Field(gt=0, le=1e12)
    risk_weight: float = Field(0.0, ge=0, le=100)
    correlation: float = Field(0.0, ge=0, lt=1)
    scenarios: int = Field(400, ge=50, le=2000)
    seed: int = 42


@router.post("/portfolio")
def portfolio_allocation(req: PortfolioRequest):
    if len({c.name for c in req.configs}) != len(req.configs):
        raise HTTPException(422, "configuration names must be unique")
    out = portfolio.allocate([c.model_dump() for c in req.configs], req.workload_units, req.risk_weight,
                             req.correlation, req.scenarios, req.seed)
    out["notes"] = ["Throughput, capacity and volatility are user inputs; measure tokens or jobs per hour on the real workload.",
                    "Objective: mean cost + risk weight x mean of the worst 5% of scenario costs, subject to delivering the workload."]
    return out


# ---------- lender ----------

class Exposure(Strict):
    name: str = Field(min_length=1, max_length=60)
    parent: str = Field(min_length=1, max_length=60)
    expected_receipt: float = Field(ge=0, le=1e12)
    recovery: float = Field(0.4, ge=0, le=1)
    replacement_cost: float = Field(0.0, ge=0, le=1e12)


class LenderRequest(Strict):
    gpus: int = Field(1000, ge=1, le=10_000_000)
    hours_per_gpu: float = Field(720, gt=0, le=744)
    utilisation: float = Field(0.80, ge=0, le=1)
    provider_price: float = Field(1.50, ge=0, le=1000)
    index: float = Field(1.50, ge=0, le=1000)
    fixed_rate: float = Field(2.70, ge=0, le=1000)
    hedge: float = Field(0.60, ge=0, le=1)
    operating_costs: float = Field(650_000, ge=0, le=1e12)
    debt_service: float = Field(500_000, gt=0, le=1e12)
    covenant_dscr: float = Field(1.25, gt=0, le=100)
    opening_value: float = Field(25_000_000, gt=0, le=1e13)
    annual_depreciation: float = Field(0.20, ge=0, lt=1)
    years: float = Field(2, ge=0, le=50)
    liquidation_discount: float = Field(0.15, ge=0, lt=1)
    loan_balance: float = Field(11_000_000, ge=0, le=1e13)
    max_ltv: float = Field(0.85, gt=0, le=10)
    concentration_limit: float = Field(0.5, gt=0, le=1)
    exposures: list[Exposure] = Field(default_factory=lambda: [
        Exposure(name="Swap payer A", parent="Dealer group 1", expected_receipt=55_480, recovery=0.4)], max_length=50)


@router.post("/lender")
def lender_view(req: LenderRequest):
    cov = credit.covenant(req.gpus, req.hours_per_gpu, req.utilisation, req.provider_price, req.index, req.fixed_rate,
                          req.hedge, req.operating_costs, req.debt_service, req.covenant_dscr)
    col = credit.collateral(req.opening_value, req.annual_depreciation, req.years, req.liquidation_discount, req.loan_balance)
    rows = [{"name": e.name, "parent": e.parent, **credit.counterparty_loss(e.expected_receipt, e.recovery, e.replacement_cost)}
            for e in req.exposures]
    total = sum(x["expected_receipt"] for x in rows)
    groups: dict[str, float] = {}
    for x in rows:
        # Grouped by common parent; nothing is netted across unrelated entities.
        groups[x["parent"]] = groups.get(x["parent"], 0.0) + x["expected_receipt"]
    conc = [{"parent": p, "expected_receipt": v, "share": v / total if total else 0.0,
             "over_limit": bool(total and v / total > req.concentration_limit)} for p, v in groups.items()]
    warnings = []
    if cov["hedged"]["headroom"] < 0:
        warnings.append(f"Covenant breached at the entered hedge: DSCR {cov['hedged']['dscr']:.3f}x against {req.covenant_dscr}x.")
    if cov["minimum_hedge"] is None or not cov["minimum_hedge_feasible"]:
        warnings.append("No hedge up to 100% meets the covenant under these inputs.")
    if col["ltv"] is None or col["ltv"] > req.max_ltv:
        warnings.append(f"Loan-to-value is above the {req.max_ltv:.0%} limit.")
    warnings += [f"{c['parent']} carries {c['share']:.0%} of expected receipts, above the {req.concentration_limit:.0%} limit."
                 for c in conc if c["over_limit"] and len(conc) > 1]
    return {"covenant": cov, "collateral": {**col, "max_ltv": req.max_ltv}, "counterparties": rows, "concentration": conc,
            "total_missing_cash": sum(x["total_shortfall"] for x in rows), "warnings": warnings,
            "notes": ["The swap notional is the stress month's billed hours (GPUs x hours x utilisation), so it moves with the utilisation input.",
                      "Cash flows and the debt payment are assumed to fall in the same period and currency.",
                      "The collateral value is a scenario input, not an appraisal."]}


# ---------- telemetry twin ----------

class Event(Strict):
    event_id: str = Field(min_length=1, max_length=120)
    gpu_id: str = Field(min_length=1, max_length=60)
    contract_id: str = Field(min_length=1, max_length=60)
    at: AwareDatetime
    window_s: int
    available: bool
    utilisation: float = Field(ge=0, le=1)
    source: str = Field("replay", max_length=40)


class ContractIn(Strict):
    contract_id: str = Field("c8", min_length=1, max_length=60)
    gpus: int = Field(64, ge=1, le=100_000)
    hours_per_month: float = Field(730, gt=0, le=744)
    billing: Literal["take_or_pay", "flexible"] = "flexible"
    selected_ratio: float = Field(0.95, ge=0, le=1)
    open_swap_hours: float | None = Field(None, ge=0)


class ReplayRequest(Strict):
    contract_id: str = "c8"
    minutes: int = Field(30, ge=2, le=240)
    busy_drop: float = Field(0.5, ge=0, le=1)
    gap_minutes: int = Field(0, ge=0, le=1440)


class ReleaseRequest(Strict):
    released_gpus: int = Field(ge=0)


_sockets: set[WebSocket] = set()


def _state(contract_id: str) -> dict:
    twin = telemetry.TWIN
    if contract_id not in twin.contracts:
        raise HTTPException(404, "unknown contract")
    c = twin.contracts[contract_id]
    h = twin.hours(contract_id)
    proposal = telemetry.resize(h["forecast_billable_hours"], c.open_swap_hours, c.selected_ratio)
    warnings = []
    if h["telemetry_stale"]:
        warnings.append("Telemetry is stale or absent: the last sample is older than two expected intervals. "
                        "Missing samples are unknown, not zero demand.")
    if c.billing == "take_or_pay" and h["utilisation"] is not None and h["utilisation"] < 0.5:
        warnings.append("Utilisation is low but the contract is take-or-pay: the forecast invoice is unchanged.")
    if c.billing == "flexible" and c.released_gpus == 0 and h["utilisation"] is not None and h["utilisation"] < 0.5:
        warnings.append("Utilisation is low. Billed hours fall only after a confirmed release, so the hedge is not resized yet.")
    return {"type": "twin", "run_id": f"twin-{contract_id}-s{twin.snapshot}", "source_time": h["window_end"],
            "published_at": datetime.now(timezone.utc), "hours": h, "proposal": proposal, "warnings": warnings,
            "source": "Declared synthetic replay" if any(e["source"] == "replay" for e in twin.events.values()) else "Posted events",
            "note": "The adjustment is a proposal for review. This service never amends a position."}


async def _publish(contract_id: str) -> dict:
    state = _state(contract_id)
    payload = service.jsonable(state)
    for ws in list(_sockets):
        try:
            await ws.send_json(payload)
        except Exception:
            _sockets.discard(ws)
    return state


@router.post("/contracts")
async def register_contract(req: ContractIn):
    planned = req.gpus * req.hours_per_month
    telemetry.TWIN.contracts[req.contract_id] = telemetry.Contract(
        req.contract_id, req.gpus, req.hours_per_month, req.billing, 0,
        req.selected_ratio * planned if req.open_swap_hours is None else req.open_swap_hours, req.selected_ratio)
    for k in [k for k, e in telemetry.TWIN.events.items() if e["contract_id"] == req.contract_id]:
        del telemetry.TWIN.events[k]
    return await _publish(req.contract_id)


@router.post("/telemetry")
async def post_telemetry(events: list[Event]):
    if len(events) > 50_000:
        raise HTTPException(413, "at most 50,000 events per request")
    result = telemetry.TWIN.ingest([e.model_dump() for e in events])
    for cid in {e.contract_id for e in events if e.contract_id in telemetry.TWIN.contracts}:
        await _publish(cid)
    return result


@router.post("/telemetry/replay")
async def replay_telemetry(req: ReplayRequest):
    twin = telemetry.TWIN
    if req.contract_id not in twin.contracts:
        raise HTTPException(404, "unknown contract")
    c = twin.contracts[req.contract_id]
    if c.gpus * req.minutes > 50_000:
        raise HTTPException(413, "at most 50,000 events per request")
    events = telemetry.synthetic_replay(req.contract_id, c.gpus, req.minutes, req.busy_drop, datetime.now(timezone.utc),
                                        req.gap_minutes)
    result = twin.ingest(events)
    return {"ingest": result, "state": await _publish(req.contract_id)}


@router.post("/contracts/{contract_id}/release")
async def confirm_release(contract_id: str, req: ReleaseRequest):
    twin = telemetry.TWIN
    if contract_id not in twin.contracts:
        raise HTTPException(404, "unknown contract")
    c = twin.contracts[contract_id]
    if req.released_gpus > c.gpus:
        raise HTTPException(422, "cannot release more GPUs than the contract holds")
    c.released_gpus = req.released_gpus
    twin.snapshot += 1
    return await _publish(contract_id)


@router.get("/twin/{contract_id}")
def twin_state(contract_id: str):
    return _state(contract_id)


@router.websocket("/stream")
async def stream(ws: WebSocket):
    await ws.accept()
    _sockets.add(ws)
    try:
        for cid in telemetry.TWIN.contracts:
            await ws.send_json(service.jsonable(_state(cid)))
        while True:
            await asyncio.wait_for(ws.receive_text(), timeout=None)
    except WebSocketDisconnect:
        pass
    finally:
        _sockets.discard(ws)


# ---------- analyst ----------

class AnalystRequest(Strict):
    run_id: str = Field(min_length=1, max_length=64)
    question: str = Field(min_length=1, max_length=300)
    compare_run_id: str | None = Field(None, max_length=64)


@router.post("/analyst")
def ask_analyst(req: AnalystRequest):
    run = service._results.get(req.run_id)
    if run is None:
        raise HTTPException(404, "Unknown or expired run reference; run the analysis again.")
    other = None
    if req.compare_run_id:
        other = service._results.get(req.compare_run_id)
        if other is None:
            raise HTTPException(404, "Unknown or expired comparison run.")
    inputs = {k: v for k, v in run["resolved_inputs"].items() if k in AnalysisRequest.model_fields}
    if not run["scenario_mode"]:
        inputs["start_price"] = None
    return analyst.answer(req.question, run, _reverse(AnalysisRequest(**inputs)), other)


@router.get("/analyst/questions")
def analyst_questions():
    return {"questions": analyst.QUESTIONS, "allowed_tools": analyst.ALLOWED_TOOLS}


# ---------- forecast and historical replay ----------

@router.get("/forecast")
def forecast_view():
    out = dict(forecast.walk_forward())
    out.pop("_steps")
    return out


@router.get("/replay")
def historical_replay(hours_per_week: float = 64 * 168, cap_premium_per_hour: float = 0.02, fee_per_trade: float = 0.0):
    if not (0 < hours_per_week <= 1e9 and 0 <= cap_premium_per_hour <= 1000 and 0 <= fee_per_trade <= 1e9):
        raise HTTPException(422, "replay inputs are out of range")
    return forecast.replay(hours_per_week, cap_premium_per_hour, fee_per_trade)
