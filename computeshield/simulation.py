"""Monte Carlo engine: mean-reverting log price, provider basis and usage."""

from __future__ import annotations

import math
from dataclasses import dataclass
from collections import OrderedDict
from threading import Lock

import numpy as np

from .contracts import cap_payout, physical_invoice, swap_settlement

TAIL = 0.05


@dataclass(frozen=True)
class Paths:
    index: np.ndarray      # (months, n) reference fixing, USD per GPU-hour
    price: np.ndarray      # (months, n) provider rate
    volume: np.ndarray     # (months, n) billed GPU-hours
    invoice: np.ndarray    # (n,) annual physical invoice
    swap: np.ndarray       # (n,) settlement of a 100% swap, received by the buyer
    call: np.ndarray       # (n,) payout of the full average-price cap
    average: np.ndarray    # (n,) average fixing


CACHE_BYTES = 256 * 1024**2
_cache: OrderedDict[tuple, Paths] = OrderedDict()
_cache_lock = Lock()


def _size(paths: Paths) -> int:
    return sum(a.nbytes for a in vars(paths).values())


def simulate(*args) -> Paths:
    """Paths for one parameter set, reused across requests within a fixed memory budget."""
    with _cache_lock:
        if args in _cache:
            _cache.move_to_end(args)
            return _cache[args]
    paths = _simulate(*args)
    with _cache_lock:
        _cache[args] = paths
        _cache.move_to_end(args)
        while len(_cache) > 1 and sum(map(_size, _cache.values())) > CACHE_BYTES:
            _cache.popitem(last=False)
    return paths


def _simulate(seed: int, n: int, months: int, planned_hours_per_month: float, start_price: float,
              long_run_price: float, kappa: float, sigma: float, basis: float, demand: float,
              strike: float) -> Paths:
    rng = np.random.default_rng(seed)
    a = math.exp(-kappa / 12)
    mu = math.log(long_run_price)
    scale = sigma * math.sqrt((1 - a * a) / (2 * kappa))
    x = np.full(n, math.log(start_price))
    index = np.empty((months, n))
    price = np.empty((months, n))
    volume = np.empty((months, n))
    for m in range(months):
        x = mu + a * (x - mu) + scale * rng.standard_normal(n)
        index[m] = np.exp(x)
        spread = basis * rng.standard_normal(n) - basis**2 / 2
        usage = 1 + demand * rng.standard_normal(n)
        price[m] = index[m] * np.exp(spread)
        volume[m] = planned_hours_per_month * np.clip(usage, 0.5, 1.5)
    average = index.mean(axis=0)
    total = months * planned_hours_per_month
    paths = Paths(index, price, volume, physical_invoice(volume, price).sum(axis=0),
                  swap_settlement(1.0, total, average, strike), cap_payout(total, average, strike), average)
    for arr in (paths.index, paths.price, paths.volume, paths.invoice, paths.swap, paths.call, paths.average):
        arr.setflags(write=False)
    return paths


def tail_mean(cost: np.ndarray, tail: float = TAIL) -> float:
    """Mean of the largest tail share of costs, weighting the boundary path fractionally."""
    n = cost.size
    k = tail * n
    full = int(math.floor(k + 1e-9))
    frac = k - full
    if frac < 1e-9:
        return float(np.partition(cost, n - full)[n - full:].mean())
    top = np.partition(cost, n - full - 1)[n - full - 1:]
    top.sort()
    return float((top[1:].sum() + frac * top[0]) / k)


def summarise(cost: np.ndarray, budget: float) -> dict:
    n = cost.size
    breaches = int(np.count_nonzero(cost > budget))
    p = breaches / n
    se = math.sqrt(p * (1 - p) / n)
    return {
        "mean_cost": float(cost.mean()),
        "mean_cost_se": float(cost.std(ddof=1) / math.sqrt(n)),
        "var95": float(np.quantile(cost, 1 - TAIL)),
        "cvar95": tail_mean(cost),
        "breaches": breaches,
        "breach_rate": p,
        "breach_se": se,
        "breach_ci95": [max(p - 1.96 * se, 0.0), min(p + 1.96 * se, 1.0)],
    }


def scan_ratios(paths: Paths, ratios: list[int], budget: float) -> list[dict]:
    """Annual invoice and full swap settlement are precomputed; each ratio is one vector op."""
    return [{"ratio": r, **summarise(paths.invoice - (r / 100) * paths.swap, budget)} for r in ratios]


def select_ratio(per_seed: dict[int, list[dict]], max_breach: float) -> tuple[int | None, dict]:
    """Smallest ratio whose breach rate meets the limit in every seed. Every ratio is checked."""
    seeds = list(per_seed)
    ratios = [row["ratio"] for row in per_seed[seeds[0]]]
    worst = {r: max(per_seed[s][i]["breach_rate"] for s in seeds) for i, r in enumerate(ratios)}
    passing = [r for r in ratios if worst[r] <= max_breach]
    if passing:
        return passing[0], {"worst_breach_rate": worst[passing[0]]}
    best = min(ratios, key=lambda r: worst[r])
    return None, {
        "reason": f"Target infeasible: every tested ratio breaches the {max_breach:.1%} limit in at least one seed.",
        "closest_ratio": best,
        "closest_breach_rate": worst[best],
        "gap": worst[best] - max_breach,
    }


def first_passing(rows: list[dict], max_breach: float) -> int | None:
    return next((row["ratio"] for row in rows if row["breach_rate"] <= max_breach), None)


def histograms(paths: Paths, ratios: list[int], cap_cost: np.ndarray, bins: int = 70) -> dict:
    """Common bins across all strategies, from the same paths.

    The range covers every strategy up to its 99.95th percentile. Paths above it are counted
    in `beyond` rather than drawn in a bin that understates their cost.
    """
    series = (paths.invoice, paths.invoice - paths.swap, cap_cost)
    lo = float(min(s.min() for s in series))
    hi = float(max(np.quantile(s, 0.9995) for s in series))
    edges = np.linspace(lo, hi, bins + 1)
    swap = {str(r): paths.invoice - (r / 100) * paths.swap for r in ratios}
    def count(cost):
        return np.histogram(cost, bins=edges)[0].tolist()
    def beyond(cost):
        return int(np.count_nonzero(cost > hi))
    return {
        "edges": edges.tolist(),
        "swap": {r: count(c) for r, c in swap.items()},
        "cap": count(cap_cost),
        "beyond": {"swap": {r: beyond(c) for r, c in swap.items()}, "cap": beyond(cap_cost)},
    }


def path_sample(paths: Paths, budget: float, size: int = 400) -> list[dict]:
    """Evenly spaced paths by unhedged cost, plus the extremes, for the browser."""
    order = np.argsort(paths.invoice)
    picks = np.unique(np.concatenate([order[np.linspace(0, order.size - 1, size).astype(int)], order[-5:]]))
    return [{"path": int(i), "average_index": float(paths.average[i]), "invoice": float(paths.invoice[i]),
             "swap": float(paths.swap[i]), "call": float(paths.call[i])} for i in picks]


def ledger(paths: Paths, path: int, hedge_ratio: float, planned_hours_per_month: float, strike: float) -> dict:
    """Monthly cash flows for one path, reconciled to the annual figure."""
    rows = []
    for m in range(paths.index.shape[0]):
        i, p, v = float(paths.index[m, path]), float(paths.price[m, path]), float(paths.volume[m, path])
        gross = float(physical_invoice(v, p))
        settle = float(swap_settlement(hedge_ratio, planned_hours_per_month, i, strike))
        rows.append({"month": m + 1, "planned_hours": planned_hours_per_month, "billed_hours": v,
                     "reference_rate": i, "provider_price": p, "gross_invoice": gross,
                     "settlement": settle, "net_cost": gross - settle})
    total = sum(r["net_cost"] for r in rows)
    annual = float(paths.invoice[path] - hedge_ratio * paths.swap[path])
    hedged = hedge_ratio * planned_hours_per_month
    return {
        "rows": rows,
        "totals": {
            "billed_hours": sum(r["billed_hours"] for r in rows),
            "gross_invoice": sum(r["gross_invoice"] for r in rows),
            "settlement": sum(r["settlement"] for r in rows),
            "net_cost": total,
        },
        "annual_cost": annual,
        "reconciliation_difference": total - annual,
        "decomposition": {
            "fixed_cost": sum(hedged * strike for _ in rows),
            "unmatched_volume": sum((r["billed_hours"] - hedged) * r["reference_rate"] for r in rows),
            "provider_spread": sum(r["billed_hours"] * (r["provider_price"] - r["reference_rate"]) for r in rows),
        },
        "cap_payout": float(paths.call[path]),
        "average_index": float(paths.average[path]),
    }
