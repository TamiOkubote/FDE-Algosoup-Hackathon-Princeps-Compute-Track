"""Average-price call analytics on the simulated fixings. Scenario estimates, not market prices."""

from __future__ import annotations

import numpy as np

TENORS = [1, 3, 6, 12]


def payout_per_hour(index: np.ndarray, tenor: int, strike: float) -> float:
    """Mean payout per hedged hour of a call on the average of the first `tenor` monthly fixings."""
    return float(np.maximum(index[:tenor].mean(axis=0) - strike, 0.0).mean())


def surface(index: np.ndarray, strikes: list[float], tenors: list[int] = TENORS) -> dict:
    tenors = [t for t in tenors if t <= index.shape[0]]
    grid = [[payout_per_hour(index, t, k) for k in strikes] for t in tenors]
    return {"tenors": tenors, "strikes": strikes, "payout": grid, "checks": shape_checks(grid, strikes)}


def shape_checks(grid: list[list[float]], strikes: list[float]) -> dict:
    """On fixed paths a call payout is non-negative, non-increasing and convex in strike."""
    g, k = np.asarray(grid), np.asarray(strikes)
    slopes = np.diff(g, axis=1) / np.diff(k)
    return {"non_negative": bool((g >= 0).all()), "non_increasing": bool((slopes <= 1e-12).all()),
            "convex": bool((np.diff(slopes, axis=1) >= -1e-9).all()) if slopes.shape[1] > 1 else True}


def greeks(value, spot: float, sigma: float, rate: float, tenor_years: float, bump: float = 0.01) -> dict:
    """Finite differences with identical shocks on both sides.

    `value(spot, sigma)` reprices on the same random draws. Delta and gamma use a relative spot bump
    and are recomputed at half the bump; a large disagreement is flagged as unstable.
    """
    def spot_greeks(rel):
        e = rel * spot
        up, mid, dn = value(spot + e, sigma), value(spot, sigma), value(spot - e, sigma)
        return (up - dn) / (2 * e), (up - 2 * mid + dn) / e**2, mid

    delta, gamma, v0 = spot_greeks(bump)
    delta_h, gamma_h, _ = spot_greeks(bump / 2)

    def differs(a, b):
        return abs(a - b) > 0.05 * max(abs(a), abs(b), 1e-9)

    discounted = lambda r: np.exp(-r * tenor_years) * v0  # noqa: E731
    df = float(np.exp(-rate * tenor_years))
    delta, gamma, delta_h, gamma_h = (df * x for x in (delta, gamma, delta_h, gamma_h))
    return {
        "value": float(discounted(rate)),
        "delta": delta, "gamma": gamma, "delta_half_bump": delta_h, "gamma_half_bump": gamma_h,
        "unstable": {"delta": bool(differs(delta, delta_h)), "gamma": bool(differs(gamma, gamma_h))},
        "vega_per_vol_point": df * (value(spot, sigma + 0.01) - v0),
        "rho_per_rate_point": float(discounted(rate + 0.01) - discounted(rate)),
        "spot_bump": bump,
    }
