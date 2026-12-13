"""Acceptance tests from the ComputeShield proposal (page 12) and its worked tables."""

import json

import numpy as np
import pytest
from fastapi.testclient import TestClient

from computeshield import market
from computeshield.contracts import cap_payout, par_swap_rate, swap_settlement
from computeshield.service import app
from computeshield.simulation import ledger, scan_ratios, simulate, summarise, tail_mean

Q = 46_720
BUDGET = 2_850_000
client = TestClient(app)


def paths(seed=42, sigma=0.35, basis=0.10, demand=0.10, n=50_000):
    return simulate(seed, n, 12, Q, 4.59, 4.50, 1.5, sigma, basis, demand, 4.75)


def test_known_node_price():
    assert market.normalise_price(36.72, "node-hour", 8) == pytest.approx(4.59)
    assert market.normalise_price(4.59, "gpu-hour", 8) == 4.59


@pytest.mark.parametrize("price,unit", [(None, "gpu-hour"), (0, "gpu-hour"), (-1, "gpu-hour"), (float("nan"), "gpu-hour"),
                                        ("4.59", "gpu-hour"), (4.59, "per-minute"), (4.59, None)])
def test_broken_quote_rejected(price, unit):
    with pytest.raises(market.SnapshotError):
        market.normalise_price(price, unit, 8)


def test_zero_hedge_equals_invoice():
    p = paths()
    assert np.array_equal(p.invoice - 0.0 * p.swap, p.invoice)


def test_exact_match_is_fixed_cost():
    p = paths(basis=0.0, demand=0.0, n=5000)
    cost = p.invoice - p.swap
    assert np.allclose(cost, 560_640 * 4.75, atol=1e-3)
    assert 560_640 * 4.75 == 2_663_040


def test_swap_direction():
    assert swap_settlement(0.95, Q, 3.0, 4.75) == pytest.approx(-77_672)
    assert swap_settlement(0.95, Q, 6.0, 4.75) == pytest.approx(55_480)


def test_cap_strike():
    assert cap_payout(560_640, 4.75, 4.75) == 0
    assert cap_payout(560_640, 4.0, 4.75) == 0
    assert cap_payout(560_640, 5.75, 4.75) == pytest.approx(560_640)


def test_reproducibility():
    for seed, expected in ((42, 2496), (43, 2509)):
        rows = scan_ratios(paths(seed), list(range(0, 101, 5)), BUDGET)
        assert next(r for r in rows if r["ratio"] == 90)["breaches"] == expected


def test_results_table_seed_42():
    rows = {r["ratio"]: r for r in scan_ratios(paths(), list(range(0, 101, 5)), BUDGET)}
    expected = {0: (2_587_831, 3_207_114, 3_404_529, 0.21672), 50: (2_625_400, 2_976_499, 3_088_441, 0.13088),
                85: (2_651_698, 2_858_350, 2_921_171, 0.05712), 90: (2_655_454, 2_849_868, 2_907_540, 0.04992),
                95: (2_659_211, 2_843_441, 2_897_874, 0.04500), 100: (2_662_968, 2_841_108, 2_892_646, 0.04298)}
    for ratio, (mean, var, tail, breach) in expected.items():
        r = rows[ratio]
        assert round(r["mean_cost"]) == mean
        assert round(r["var95"]) == var
        assert round(r["cvar95"]) == tail
        assert r["breach_rate"] == pytest.approx(breach, abs=1e-9)


def test_cap_seed_42():
    p = paths()
    s = summarise(p.invoice - p.call + 140_160, BUDGET)
    assert round(p.call.mean()) == 100_881
    assert round(s["mean_cost"]) == 2_627_110
    assert s["breach_rate"] == pytest.approx(0.16054)
    assert round(s["cvar95"]) == 3_007_251
    assert par_swap_rate(p.index.mean(axis=1), Q) == pytest.approx(4.6160, abs=5e-5)


def test_tail_mean_fractional_weighting():
    cost = np.arange(1.0, 31.0)  # 5% of 30 = 1.5 paths
    assert tail_mean(cost) == pytest.approx((30 + 0.5 * 29) / 1.5)
    assert tail_mean(np.arange(1.0, 101.0)) == pytest.approx(98.0)


def test_ledger_reconciles_and_decomposes():
    p = paths(n=2000)
    out = ledger(p, 17, 0.95, Q, 4.75)
    assert out["reconciliation_difference"] == pytest.approx(0, abs=1e-6)
    assert sum(out["decomposition"].values()) == pytest.approx(out["annual_cost"])
    assert len(out["rows"]) == 12


def test_api_base_case_selects_95():
    res = client.post("/v1/analysis", json={})
    assert res.status_code == 200
    body = res.json()
    assert body["selected_ratio"] == 95
    assert body["resolved_inputs"]["start_price"] == 4.59
    assert body["baseline_cost"] == pytest.approx(2_573_337.60)
    assert body["snapshot"]["sha256"] and body["run_id"].startswith("run-")
    assert [s["first_passing_ratio"] for s in body["stress_tests"]] == [90, 100, None, None]
    assert [round(s["breach_at_90"], 5) for s in body["stress_tests"]] == [0.04992, 0.07556, 0.16236, 0.17042]
    assert client.post("/v1/analysis", json={}).json()["run_id"] == body["run_id"]
    assert sum(body["histogram"]["swap"]["0"]) + body["histogram"]["beyond"]["swap"]["0"] == 50_000


def test_api_infeasible_returns_null_with_reason():
    body = client.post("/v1/analysis", json={"basis": 0.25, "seeds": [42]}).json()
    assert body["selected_ratio"] is None
    assert "infeasible" in body["selection"]["reason"].lower()
    assert body["selection"]["gap"] > 0


@pytest.mark.parametrize("payload", [{"strike": -1}, {"gpu_count": 0}, {"paths": 10**9}, {"sigma": "inf"},
                                     {"hours_per_month": 0}, {"unknown": 1}, {"snapshot_id": "nope"}])
def test_api_rejects_bad_input(payload):
    assert client.post("/v1/analysis", json=payload).status_code == 422


def test_api_ledger_and_csv():
    req = {"seed": 42, "path": 123, "hedge_ratio": 0.95}
    body = client.post("/v1/ledger", json=req).json()
    assert abs(body["reconciliation_difference"]) < 1e-6
    text = client.post("/v1/ledger.csv", json=req).text
    assert "seed=42" in text and "path=123" in text and text.count("\n") >= 16
    assert client.post("/v1/ledger", json={**req, "hedge_ratio": 1.5}).status_code == 422


def test_snapshot_selects_lambda_quote():
    body = client.get("/v1/snapshots/latest", params={"gpu": "H100", "node_gpus": 8}).json()
    sel = body["selected"]
    assert (sel["provider"], sel["usd_per_gpu_hour"], sel["quoted_unit"]) == ("lambda", 4.59, "gpu-hour")
    assert body["node_hour_price"] == pytest.approx(36.72)
    assert len(body["sha256"]) == 64 and body["observed_at"].startswith("2026-12-13")
    assert body["composite"]["contributors"] >= 3


def test_malformed_snapshot_rejected_and_cache_kept(tmp_path, monkeypatch):
    monkeypatch.setattr(market, "SNAPSHOT_DIR", tmp_path)
    good = json.dumps({"date": "2026-12-01", "generated_at": "2026-12-01T08:00:00Z", "offers": [
        {"provider": "lambda", "gpu": "h100", "vram_gb": 80, "usd_hr": 4.59, "kind": "on-demand", "min_gpus": 8},
        {"provider": "x", "gpu": "h100", "vram_gb": 80, "usd_hr": None, "kind": "on-demand"},
        {"provider": "y", "gpu": "h100", "vram_gb": 80, "usd_hr": 3.0, "unit": "per-week", "kind": "on-demand"}]}).encode()
    sid = market.archive_snapshot(good)
    with pytest.raises((market.SnapshotError, ValueError)):
        market.archive_snapshot(b'{"offers": "broken"}')
    with pytest.raises(market.SnapshotError):
        market.archive_snapshot(json.dumps({"generated_at": "2026-12-02T08:00:00Z", "offers": [{"provider": "x", "gpu": "h100"}]}).encode())
    snap = market.load_snapshot()
    assert snap["snapshot_id"] == sid and len(snap["offers"]) == 1 and snap["rejected_count"] == 2
    view = market.snapshot_view(snap)
    assert view["stale"] and any("stale" in w.lower() for w in view["warnings"])
    assert view["composite"]["missing_fixing"]
    monkeypatch.setattr(market, "refresh_snapshot", lambda: (None, "ConnectTimeout: timed out"))
    body = client.get("/v1/snapshots/latest", params={"refresh": True}).json()
    assert body["refresh_failed"] and body["selected"]["usd_per_gpu_hour"] == 4.59


def test_latest_snapshot_is_newest_observation_not_highest_name(tmp_path, monkeypatch):
    import json as _json
    from computeshield import market as m
    raw = _json.loads((m.SNAPSHOT_DIR / "gpurentalprices-20261213.json").read_text())
    monkeypatch.setattr(m, "SNAPSHOT_DIR", tmp_path)
    for name, stamp in (("gpurentalprices-20261213", "2026-12-13T06:00:00Z"),
                        ("gpurentalprices-20261213-0aaaaaaa", "2026-12-13T18:00:00Z"),
                        ("gpurentalprices-20261213-ffffffff", "2026-12-13T12:00:00Z")):
        (tmp_path / f"{name}.json").write_text(_json.dumps({**raw, "generated_at": stamp}))
    assert m.load_snapshot()["snapshot_id"] == "gpurentalprices-20261213-0aaaaaaa"


def test_horizon_beyond_one_year_is_rejected():
    from fastapi.testclient import TestClient
    from computeshield.service import app
    assert TestClient(app).post("/v1/analysis", json={"months": 24, "paths": 1000}).status_code == 422


def test_histogram_range_covers_swap_costs_above_floating():
    from computeshield.simulation import simulate, histograms
    p = simulate(42, 5000, 12, 46720.0, 4.59, 4.59, 1.5, 0.35, 0.10, 0.10, 10.0)
    h = histograms(p, [0, 100], p.invoice)
    counts = h["swap"]["100"]
    assert counts[-1] < 0.01 * sum(counts)
    assert sum(counts) + h["beyond"]["swap"]["100"] == 5000
    assert h["beyond"]["swap"]["100"] <= 5
