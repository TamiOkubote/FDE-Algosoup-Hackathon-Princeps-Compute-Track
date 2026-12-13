"""Allocate a workload across GPU configurations by work delivered, with a tail-cost penalty."""

from __future__ import annotations

import numpy as np
from scipy.optimize import linprog

TAIL = 0.05


def price_scenarios(configs: list[dict], correlation: float, n: int, seed: int) -> np.ndarray:
    """(n, configs) hourly costs. Correlated lognormal shocks with mean one; each volatility applied once."""
    k = len(configs)
    vol = np.array([c.get("volatility", 0.0) for c in configs])
    cost = np.array([c["cost_per_hour"] for c in configs])
    if not vol.any():
        return np.tile(cost, (1, 1))
    r = np.full((k, k), correlation) + (1 - correlation) * np.eye(k)
    z = np.random.default_rng(seed).standard_normal((n, k)) @ np.linalg.cholesky(r).T
    return cost * np.exp(vol * z - vol**2 / 2)


def allocate(configs: list[dict], workload: float, risk_weight: float = 0.0, correlation: float = 0.0,
             scenarios: int = 400, seed: int = 42) -> dict:
    """Minimise mean cost + risk_weight * CVaR95(cost) subject to delivering the workload.

    CVaR is linearised with a threshold z and excess u[s] >= cost[s] - z (Rockafellar and Uryasev).
    """
    k = len(configs)
    throughput = np.array([c["units_per_hour"] for c in configs])
    capacity = np.array([c["capacity_hours"] for c in configs])
    max_units = float(throughput @ capacity)
    if max_units < workload - 1e-9:
        return {"feasible": False, "max_units": max_units, "missing_units": workload - max_units,
                "reason": "Capacity is insufficient for the workload; no allocation is reported."}
    prices = price_scenarios(configs, correlation, scenarios, seed)
    s = prices.shape[0]
    # Variables: x (k), z (1), u (s).
    c = np.concatenate([prices.mean(axis=0), [risk_weight], np.full(s, risk_weight / (TAIL * s))])
    a_ub = np.vstack([
        np.concatenate([-throughput, [0], np.zeros(s)]),
        np.hstack([prices, -np.ones((s, 1)), -np.eye(s)]),
    ])
    b_ub = np.concatenate([[-workload], np.zeros(s)])
    bounds = [(0, cap) for cap in capacity] + [(None, None)] + [(0, None)] * s
    res = linprog(c, A_ub=a_ub, b_ub=b_ub, bounds=bounds, method="highs")
    if not res.success:
        return {"feasible": False, "max_units": max_units, "missing_units": 0.0, "reason": res.message}
    x = res.x[:k]
    costs = prices @ x
    tail = np.sort(costs)[-max(1, int(round(TAIL * s))):].mean()
    return {
        "feasible": True, "max_units": max_units, "missing_units": 0.0,
        "allocation": [{"name": cfg["name"], "hours": float(h), "units": float(h * t),
                        "cost": float(h * cfg["cost_per_hour"]), "cost_per_unit": float(cfg["cost_per_hour"] / t)}
                       for cfg, h, t in zip(configs, x, throughput)],
        "units_delivered": float(throughput @ x), "mean_cost": float(costs.mean()), "cvar95": float(tail),
        "scenarios": s,
    }
