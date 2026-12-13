"""Reverse stress tests: solve for the price, budget or strike that exhausts the constraint."""

from __future__ import annotations

import math

import numpy as np

from .simulation import TAIL, Paths

SCENARIOS = [
    ("Base", {}),
    ("Demand uncertainty", {"demand": 0.25}),
    ("Provider divergence", {"basis": 0.25}),
    ("Both changes", {"basis": 0.25, "demand": 0.25}),
    ("Both + index volatility", {"basis": 0.25, "demand": 0.25, "sigma": 0.55}),
]


def max_affordable_price(budget: float, hours: float, hedge: float, strike: float) -> float | None:
    """Average market price that exhausts the budget at fixed volume and a perfect index match.

    Cost = Q * [(1 - h) * S + h * K]. At h = 1 there is no finite threshold.
    """
    if hedge >= 1:
        return None
    return (budget / hours - hedge * strike) / (1 - hedge)


def required_budgets(batches: list[Paths], ratios: list[int], tail: float = TAIL) -> list[dict]:
    """For each ratio, the larger budget that keeps breaches within `tail` across the batches."""
    out = []
    for r in ratios:
        limits = []
        for p in batches:
            cost = np.sort(p.invoice - (r / 100) * p.swap)
            # The interpolated quantile can sit below the first budget that passes the whole-path
            # breach count, so it is floored at that order statistic.
            allowed = min(int(tail * cost.size + 1e-9), cost.size - 1)
            floor = float(cost[cost.size - 1 - allowed])
            need = max(float(np.quantile(cost, 1 - tail)), floor)
            # The UI shows whole dollars; the shown figure must still pass when typed back in.
            limits.append(need if round(need) >= floor else float(math.ceil(floor)))
        out.append({"ratio": r, "required_budget": max(limits)})
    return out


def minimum_budget(batches: list[Paths], ratios: list[int], budget: float, tail: float = TAIL) -> dict:
    rows = required_budgets(batches, ratios, tail)
    best = min(rows, key=lambda x: x["required_budget"])
    return {"ratio": best["ratio"], "budget_estimate": best["required_budget"],
            "extra_budget": max(0.0, best["required_budget"] - budget), "by_ratio": rows}


def strike_allowance(required_budget: float, budget: float, hedged_hours: float, strike: float) -> dict | None:
    """How far the strike can rise before the 95th percentile reaches the budget, paths held fixed."""
    if hedged_hours <= 0:
        return None
    per_hour = (budget - required_budget) / hedged_hours
    return {"headroom_usd": budget - required_budget, "allowance_per_hedged_hour": per_hour,
            "upper_strike": strike + per_hour, "cost_of_one_cent": 0.01 * hedged_hours}


def outage(gpus: int, hours: float, replacement_rate: float, contract_rate: float, credited: bool) -> dict:
    """Incremental cost of replacing lost capacity. The original bill is recorded once, elsewhere."""
    lost = gpus * hours
    replacement = lost * replacement_rate
    credit = lost * contract_rate if credited else 0.0
    return {"lost_hours": lost, "replacement_invoice": replacement, "credit": credit,
            "incremental_cost": replacement - credit}
