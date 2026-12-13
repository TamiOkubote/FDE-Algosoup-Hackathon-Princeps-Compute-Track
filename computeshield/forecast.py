"""Short-horizon forecast, regime label and walk-forward replay on the archived public H100 panel.

Every step uses only rows dated on or before the decision date, and a label only once its full
horizon has passed. Missing dates stay missing; no price is carried forward.
"""

from __future__ import annotations

import csv
import json
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path

import numpy as np

HISTORY_DIR = Path(__file__).resolve().parent.parent / "data" / "history"
HORIZON = 7
MIN_TRAIN = 20
MIN_WINDOW_OBS = 4
FEATURES = ["7-day log return", "provider dispersion (IQR / median)", "log price minus 14-day mean"]


@lru_cache(maxsize=1)
def load_panel() -> tuple[list[dict], dict]:
    rows = []
    with (HISTORY_DIR / "h100_panel.csv").open() as f:
        for r in csv.DictReader(f):
            rows.append({"date": date.fromisoformat(r["date"]), "price": float(r["composite"]),
                         "contributors": int(r["contributors"]),
                         "dispersion": (float(r["q3"]) - float(r["q1"])) / float(r["composite"])})
    return rows, json.loads((HISTORY_DIR / "h100_panel.meta.json").read_text())


def _examples(rows: list[dict]) -> list[dict]:
    by_date = {r["date"]: r for r in rows}
    out = []
    for r in rows:
        d = r["date"]
        back = by_date.get(d - timedelta(days=HORIZON))
        recent = [by_date[d - timedelta(days=i)]["price"] for i in range(14) if d - timedelta(days=i) in by_date]
        if back is None or len(recent) < 7:
            continue
        ahead = by_date.get(d + timedelta(days=HORIZON))
        window = [by_date[d + timedelta(days=i)]["price"] for i in range(1, HORIZON + 1) if d + timedelta(days=i) in by_date]
        out.append({
            "date": d, "price": r["price"], "contributors": r["contributors"], "dispersion": r["dispersion"],
            "x": [np.log(r["price"] / back["price"]), r["dispersion"], np.log(r["price"]) - np.mean(np.log(recent))],
            "y": None if ahead is None else float(np.log(ahead["price"] / r["price"])),
            "label_date": d + timedelta(days=HORIZON),
            "window_mean": float(np.mean(window)) if len(window) >= MIN_WINDOW_OBS else None,
        })
    return out


def _ridge(x: np.ndarray, y: np.ndarray, lam: float = 1.0):
    mu, sd = x.mean(axis=0), x.std(axis=0) + 1e-12
    z = (x - mu) / sd
    w = np.linalg.solve(z.T @ z + lam * np.eye(z.shape[1]), z.T @ (y - y.mean()))
    return lambda q: float(((np.asarray(q) - mu) / sd) @ w + y.mean())


def _stumps(x: np.ndarray, y: np.ndarray, rounds: int = 20, rate: float = 0.1):
    """Shallow boosted trees: depth-one regression stumps fitted to residuals."""
    base, resid, trees = y.mean(), y - y.mean(), []
    for _ in range(rounds):
        best = None
        for j in range(x.shape[1]):
            for t in np.quantile(x[:, j], [0.25, 0.5, 0.75]):
                left = x[:, j] <= t
                if left.all() or not left.any():
                    continue
                a, b = resid[left].mean(), resid[~left].mean()
                err = ((resid - np.where(left, a, b)) ** 2).sum()
                if best is None or err < best[0]:
                    best = (err, j, t, a, b)
        if best is None:
            break
        _, j, t, a, b = best
        trees.append((j, t, rate * a, rate * b))
        resid = resid - np.where(x[:, j] <= t, rate * a, rate * b)
    return lambda q: float(base + sum(a if q[j] <= t else b for j, t, a, b in trees))


MODELS = {"last_price": None, "ridge": _ridge, "boosted_stumps": _stumps}


def _regime(ex: dict, train: list[dict]) -> str:
    """Thresholds come from training rows only. The panel has prices but no capacity counts."""
    if ex["contributors"] < 3 or len(train) < MIN_TRAIN:
        return "Uncertain"
    if ex["x"][0] > np.quantile([t["x"][0] for t in train], 0.9) and ex["x"][0] > 0:
        return "Shortage"
    if ex["dispersion"] > np.quantile([t["dispersion"] for t in train], 0.75):
        return "Fragmented"
    return "Stable"


def walk_forward() -> dict:
    rows, meta = load_panel()
    ex = _examples(rows)
    steps = []
    resid: dict[str, list[float]] = {m: [] for m in MODELS}
    for e in ex:
        # Refit only on examples whose full horizon had been observed by the decision date.
        train = [t for t in ex if t["y"] is not None and t["label_date"] <= e["date"]]
        step = {"date": e["date"], "price": e["price"], "regime": _regime(e, train), "train_rows": len(train),
                "y": e["y"], "window_mean": e["window_mean"], "pred": {}, "band": {}}
        if len(train) >= MIN_TRAIN:
            x, y = np.array([t["x"] for t in train]), np.array([t["y"] for t in train])
            for name, fit in MODELS.items():
                p = 0.0 if fit is None else fit(x, y)(e["x"])
                step["pred"][name] = p
                if len(resid[name]) >= 10:
                    lo, hi = np.quantile(resid[name], [0.1, 0.9])
                    step["band"][name] = (p + float(lo), p + float(hi))
        steps.append(step)
        # A residual becomes usable only by later decisions made after its label date.
        for s in steps:
            if s["y"] is not None and s["pred"] and not s.get("scored") and s["date"] + timedelta(days=HORIZON) <= e["date"]:
                s["scored"] = True
                for name, p in s["pred"].items():
                    resid[name].append(s["y"] - p)

    scored = [s for s in steps if s["pred"] and s["y"] is not None]
    models = []
    for name in MODELS:
        errs = [abs(np.exp(s["pred"][name]) - np.exp(s["y"])) * s["price"] for s in scored]
        banded = [s for s in scored if name in s["band"]]
        hit = [s["band"][name][0] <= s["y"] <= s["band"][name][1] for s in banded]
        models.append({"model": name, "mae_usd": float(np.mean(errs)) if errs else None, "forecasts": len(errs),
                       "band_80_coverage": float(np.mean(hit)) if hit else None, "band_forecasts": len(hit)})
    span = (rows[-1]["date"] - rows[0]["date"]).days + 1
    latest = steps[-1] if steps else None
    latest_out = None
    if latest and latest["pred"]:
        latest_out = {"date": latest["date"], "price": latest["price"], "regime": latest["regime"],
                      "forecasts": {m: {"price": latest["price"] * float(np.exp(p)),
                                        "band_80": [latest["price"] * float(np.exp(b)) for b in latest["band"][m]] if m in latest["band"] else None}
                                    for m, p in latest["pred"].items()}}
    base = next(m for m in models if m["model"] == "last_price")["mae_usd"]
    best = min((m for m in models if m["mae_usd"] is not None), key=lambda m: m["mae_usd"], default=None)
    return {
        "source": meta, "horizon_days": HORIZON, "features": FEATURES,
        "panel": [{"date": r["date"], "price": r["price"]} for r in rows],
        "days_observed": len(rows), "days_missing": span - len(rows),
        "independent_windows": len(scored) // HORIZON,
        "models": models, "latest": latest_out,
        "regimes": [{"date": s["date"], "regime": s["regime"]} for s in steps],
        "verdict": ("No model beat the last-price baseline; keep the baseline." if best is None or best["model"] == "last_price"
                    else f"{best['model'].replace('_', ' ').capitalize()} had a lower error than the last price (${best['mae_usd']:.4f} against ${base:.4f}), "
                         "but the sample is too small to rely on."),
        "limits": [
            f"The panel covers {len(rows)} days ({rows[0]['date']} to {rows[-1]['date']}), about "
            f"{len(scored) // HORIZON} non-overlapping {HORIZON}-day windows. This is a short-horizon experiment, not a validated model.",
            "The regime label uses prices and provider dispersion only; the public feed has no history of available capacity.",
            "The 12-month simulation parameters are not fitted from this panel.",
        ],
        "_steps": steps,
    }


def replay(hours_per_week: float = 64 * 168, cap_premium_per_hour: float = 0.02, fee_per_trade: float = 0.0) -> dict:
    """Weekly decisions on non-overlapping windows. Strike = the composite on the decision date (counterfactual)."""
    wf = walk_forward()
    steps = [s for s in wf["_steps"] if s["pred"] and s["window_mean"] is not None]
    chosen, last = [], None
    for s in steps:
        if last is None or (s["date"] - last).days >= HORIZON:
            chosen.append(s)
            last = s["date"]
    names = ["floating", "static_50", "static_95", "adaptive", "cap"]
    costs = {n: [] for n in names}
    ledger = []
    prev_adaptive = None
    turnover = 0.0
    for s in chosen:
        k, avg = s["price"], s["window_mean"]
        invoice = hours_per_week * avg
        # Adaptive: 95% when the ridge forecast or the regime points up, otherwise 50%. Known at the decision date.
        h = 0.95 if s["pred"]["ridge"] > 0 or s["regime"] == "Shortage" else 0.50
        turnover += abs(h - (prev_adaptive if prev_adaptive is not None else 0.0)) * hours_per_week
        prev_adaptive = h
        row = {"decision_date": s["date"], "strike": k, "realised_average": avg, "regime": s["regime"],
               "adaptive_ratio": h, "floating": invoice}
        for n, ratio in (("static_50", 0.5), ("static_95", 0.95), ("adaptive", h)):
            row[n] = invoice - ratio * hours_per_week * (avg - k) + fee_per_trade
        row["cap"] = invoice - hours_per_week * max(avg - k, 0.0) + hours_per_week * cap_premium_per_hour + fee_per_trade
        for n in names:
            costs[n].append(row[n])
        ledger.append(row)
    var_float = float(np.var(costs["floating"])) if chosen else 0.0
    summary = []
    for n in names:
        c = np.array(costs[n])
        summary.append({"strategy": n, "cumulative_cost": float(c.sum()) if len(c) else None,
                        "worst_week": float(c.max()) if len(c) else None,
                        # Suppressed when the floating variance is zero.
                        "hedge_effectiveness": None if n == "floating" or var_float == 0 else 1 - float(np.var(c)) / var_float})
    return {
        "source": wf["source"], "windows": len(chosen), "hours_per_week": hours_per_week, "ledger": ledger,
        "summary": summary, "adaptive_turnover_hours": turnover,
        "counterfactual": [
            "No historical hedge quotes exist. The strike is assumed equal to the public composite on each decision date.",
            f"Cap premium ${cap_premium_per_hour:.2f} per hour and trade fee ${fee_per_trade:,.0f} are assumptions, not quotes.",
            "Invoice and settlement both use the composite, so provider spread is absent from this replay.",
            f"{len(chosen)} weekly windows is a short-horizon experiment. It is separate from the two-seed simulation, "
            "which tests numerical sensitivity and is not an out-of-sample backtest.",
        ],
    }
