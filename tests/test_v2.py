"""ComputeShield 2.0: figures pinned to the specification document."""

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from computeshield import credit, forecast, options, portfolio, reverse, telemetry
from computeshield.service import app
from computeshield.simulation import simulate

client = TestClient(app)


@pytest.fixture(scope="module")
def rev():
    return client.post("/v2/reverse", json={}).json()


def test_max_affordable_price():
    assert reverse.max_affordable_price(2_850_000, 560_640, 0.80, 4.75) == pytest.approx(6.4174, abs=5e-5)
    assert reverse.max_affordable_price(2_850_000, 560_640, 1.0, 4.75) is None


def test_scenario_laboratory(rev):
    got = {s["scenario"]: (s["ratio"], round(s["budget_estimate"]), round(s["extra_budget"])) for s in rev["scenarios"]}
    assert got == {
        "Base": (100, 2_843_148, 0),
        "Demand uncertainty": (100, 2_992_834, 142_834),
        "Provider divergence": (100, 3_020_582, 170_582),
        "Both changes": (100, 3_122_741, 272_741),
        "Both + index volatility": (100, 3_141_557, 291_557),
    }


def test_strike_allowance(rev):
    r = client.post("/v2/reverse", json={"hedge_ratio": 95}).json()["strike_allowance"]
    assert r["cost_of_one_cent"] == pytest.approx(5326.08)
    assert r["upper_strike"] == pytest.approx(4.75 + r["headroom_usd"] / 532_608)
    assert r["headroom_usd"] > 0
    assert client.post("/v2/reverse", json={"hedge_ratio": 93}).status_code == 422


def test_outage():
    assert reverse.outage(8, 24, 6.50, 4.59, True)["incremental_cost"] == pytest.approx(366.72)
    assert client.post("/v2/outage", json={"credited": False}).json()["incremental_cost"] == pytest.approx(1248.0)


def test_option_surface_matches_document():
    out = client.post("/v2/options", json={}).json()
    expected = [[0.6128, 0.2271, 0.1126, 0.0483, 0.0056], [0.6278, 0.2542, 0.1380, 0.0669, 0.0116],
                [0.6426, 0.2805, 0.1637, 0.0879, 0.0203], [0.6527, 0.2966, 0.1799, 0.1015, 0.0269]]
    for row, want in zip(out["surface"]["payout"], expected):
        assert row == pytest.approx(want, abs=5e-5)
    assert out["surface"]["checks"] == {"non_negative": True, "non_increasing": True, "convex": True}
    # The 12-month $4.75 cell times planned hours is the mean cap payout of the main analysis.
    cap = client.post("/v1/analysis", json={}).json()["cap"]["42"]["mean_payout"]
    assert out["surface"]["payout"][3][2] * 560_640 == pytest.approx(cap)
    g = out["greeks"]
    assert 0 < g["delta"] < 1 and g["gamma"] > 0 and g["vega_per_vol_point"] > 0
    assert g["rho_per_rate_point"] < 0 and g["theta_one_month_shorter"] < 0


def test_greeks_flag_instability():
    kinked = lambda s, v: max(s - 4.59, 0.0)  # noqa: E731
    g = options.greeks(kinked, 4.59, 0.35, 0.0, 1.0)
    assert g["unstable"]["gamma"]
    smooth = options.greeks(lambda s, v: s * s, 4.59, 0.35, 0.0, 1.0)
    assert not smooth["unstable"]["delta"] and not smooth["unstable"]["gamma"]


def test_covenant_and_collateral():
    c = credit.covenant(1000, 720, 0.80, 1.50, 1.50, 2.70, 0.60, 650_000, 500_000, 1.25)
    assert c["unhedged"]["dscr"] == pytest.approx(0.428)
    assert c["hedged"]["swap_receipt"] == pytest.approx(414_720)
    assert c["hedged"]["dscr"] == pytest.approx(1.25744)
    assert c["hedged"]["headroom"] == pytest.approx(3_720)
    assert c["minimum_hedge"] == pytest.approx(411_000 / 691_200)
    assert c["minimum_hedge_tradable"] == 0.5947
    col = credit.collateral(25_000_000, 0.20, 2, 0.15, 11_000_000)
    assert col["eligible_collateral"] == pytest.approx(13_600_000)
    assert col["ltv"] == pytest.approx(0.8088, abs=5e-5)


def test_counterparty_and_concentration():
    assert credit.counterparty_loss(55_480, 0.40)["missing_cash"] == pytest.approx(33_288)
    out = client.post("/v2/lender", json={"exposures": [
        {"name": "A", "parent": "G1", "expected_receipt": 80, "recovery": 0.4},
        {"name": "B", "parent": "G1", "expected_receipt": 10, "recovery": 0.4},
        {"name": "C", "parent": "G2", "expected_receipt": 10, "recovery": 0.0, "replacement_cost": 5}]}).json()
    g1 = next(c for c in out["concentration"] if c["parent"] == "G1")
    assert g1["share"] == pytest.approx(0.9) and g1["over_limit"]
    assert out["total_missing_cash"] == pytest.approx(48 + 6 + 10 + 5)
    assert any("G1" in w for w in out["warnings"])


def test_lender_infeasible_hedge():
    out = client.post("/v2/lender", json={"fixed_rate": 1.5}).json()
    assert out["covenant"]["minimum_hedge"] is None
    assert any("No hedge" in w for w in out["warnings"])


def test_hedge_resizing():
    before = telemetry.resize(46_720, 44_384, 0.95)
    assert before["adjustment"] == pytest.approx(0) and not before["review"]
    after = telemetry.resize(35_040, 44_384, 0.95)
    assert after["effective_ratio"] == pytest.approx(1.2667, abs=5e-5)
    assert after["hours_above_forecast"] == pytest.approx(9_344)
    assert after["target_hours"] == pytest.approx(33_288)
    assert after["adjustment"] == pytest.approx(-11_096)
    assert after["review"]
    zero = telemetry.resize(0, 44_384, 0.95)
    assert zero["effective_ratio"] is None and zero["unmatched_hours"] == 44_384


def _event(i, at, **kw):
    return {"event_id": f"e{i}", "gpu_id": "g00", "contract_id": "t1", "at": at.isoformat(), "window_s": 60,
            "available": True, "utilisation": 0.5, "source": "test", **kw}


def test_telemetry_duplicates_overlaps_and_staleness():
    client.post("/v2/contracts", json={"contract_id": "t1", "gpus": 1, "billing": "flexible"})
    now = datetime.now(timezone.utc).replace(microsecond=0)
    events = [_event(i, now - timedelta(minutes=10 - i)) for i in range(10)]
    first = client.post("/v2/telemetry", json=events).json()
    assert first["accepted"] == 10 and first["duplicates"] == 0
    h = client.get("/v2/twin/t1").json()["hours"]
    assert h["observed_hours"] == pytest.approx(10 / 60) and h["busy_hours"] == pytest.approx(5 / 60)
    assert not h["telemetry_stale"]
    # Replaying the same events changes nothing and issues no new snapshot.
    again = client.post("/v2/telemetry", json=events).json()
    assert again["accepted"] == 0 and again["duplicates"] == 10 and again["snapshot"] == first["snapshot"]
    assert client.get("/v2/twin/t1").json()["hours"]["busy_hours"] == pytest.approx(5 / 60)
    # An overlapping interval under a new id is merged; impossible durations and unknown contracts are rejected.
    bad = client.post("/v2/telemetry", json=[
        _event("overlap", now - timedelta(minutes=5, seconds=30)),
        _event("neg", now, window_s=-5), _event("long", now, window_s=999_999),
        _event("other", now, contract_id="nope")]).json()
    assert bad["accepted"] == 1 and len(bad["rejected"]) == 3
    assert client.get("/v2/twin/t1").json()["hours"]["observed_hours"] == pytest.approx(10 / 60)
    assert client.post("/v2/telemetry", json=[_event("x", now, utilisation=1.5)]).status_code == 422


def test_stale_and_missing_windows_are_unknown():
    client.post("/v2/contracts", json={"contract_id": "t2", "gpus": 2})
    out = client.post("/v2/telemetry/replay", json={"contract_id": "t2", "minutes": 10, "gap_minutes": 30}).json()["state"]
    assert out["hours"]["telemetry_stale"] and any("stale" in w for w in out["warnings"])
    assert out["hours"]["unknown_hours"] == pytest.approx(0)
    assert client.get("/v2/twin/none").status_code == 404
    empty = client.post("/v2/contracts", json={"contract_id": "t3"}).json()
    assert empty["hours"]["telemetry_stale"] and empty["hours"]["utilisation"] is None


def test_billing_rules_and_release():
    for billing in ("take_or_pay", "flexible"):
        client.post("/v2/contracts", json={"contract_id": billing, "billing": billing})
        client.post("/v2/telemetry/replay", json={"contract_id": billing, "minutes": 4, "busy_drop": 0.9})
        # A fall in utilisation alone never changes billed hours.
        assert client.get(f"/v2/twin/{billing}").json()["hours"]["forecast_billable_hours"] == 46_720
        out = client.post(f"/v2/contracts/{billing}/release", json={"released_gpus": 16}).json()
        if billing == "take_or_pay":
            assert out["hours"]["forecast_billable_hours"] == 46_720 and out["proposal"]["adjustment"] == pytest.approx(0)
        else:
            assert out["hours"]["forecast_billable_hours"] == 35_040
            assert out["proposal"]["adjustment"] == pytest.approx(-11_096) and out["proposal"]["review"]
    assert client.post("/v2/contracts/flexible/release", json={"released_gpus": 65}).status_code == 422


def test_websocket_publishes_source_time_and_run_id():
    client.post("/v2/contracts", json={"contract_id": "ws1", "gpus": 2})
    with client.websocket_connect("/v2/stream") as ws:
        seen = None
        while seen is None or seen["hours"]["contract_id"] != "ws1":
            seen = ws.receive_json()
        client.post("/v2/telemetry/replay", json={"contract_id": "ws1", "minutes": 3})
        msg = ws.receive_json()
        assert msg["run_id"].startswith("twin-ws1-s") and msg["run_id"] != seen["run_id"]
        assert msg["source_time"] and msg["hours"]["events"] == 6


def test_portfolio_allocation():
    cfg = [{"name": "A", "cost_per_hour": 4, "units_per_hour": 1, "capacity_hours": 6000},
           {"name": "B", "cost_per_hour": 5, "units_per_hour": 1.5, "capacity_hours": 4000}]
    out = portfolio.allocate(cfg, 10_000)
    assert [round(a["hours"]) for a in out["allocation"]] == [4000, 4000]
    assert out["mean_cost"] == pytest.approx(36_000) and out["units_delivered"] == pytest.approx(10_000)
    cfg[1]["capacity_hours"] = 2000
    short = portfolio.allocate(cfg, 10_000)
    assert not short["feasible"] and short["missing_units"] == pytest.approx(1000) and "allocation" not in short


def test_portfolio_risk_penalty_moves_away_from_volatile_gpu():
    cfg = [{"name": "steady", "cost_per_hour": 4.2, "units_per_hour": 1, "capacity_hours": 10_000, "volatility": 0.0},
           {"name": "volatile", "cost_per_hour": 4.0, "units_per_hour": 1, "capacity_hours": 10_000, "volatility": 0.5}]
    neutral = portfolio.allocate(cfg, 10_000, risk_weight=0)
    averse = portfolio.allocate(cfg, 10_000, risk_weight=2)
    assert neutral["allocation"][1]["hours"] == pytest.approx(10_000)
    assert averse["allocation"][0]["hours"] > 5000 and averse["cvar95"] < neutral["cvar95"]
    resp = client.post("/v2/portfolio", json={"configs": cfg + [cfg[0]], "workload_units": 1})
    assert resp.status_code == 422


def test_analyst_is_read_only_and_cites_metrics():
    base = client.post("/v1/analysis", json={}).json()
    a = client.post("/v2/analyst", json={"run_id": base["run_id"], "question": "Which hedge should we choose?"}).json()
    assert a["answered"] and "95%" in a["answer"] and "$2,587,831" in a["answer"]
    assert {"run.selected_ratio", "seed42.swap95.cvar95"} <= {e["metric_id"] for e in a["evidence"]}
    stressed = client.post("/v1/analysis", json={"basis": 0.25, "demand": 0.25}).json()
    why = client.post("/v2/analyst", json={"run_id": stressed["run_id"], "question": "Why did the budget fail?"}).json()
    assert "$3,122,741" in why["answer"] and "$272,741" in why["answer"]
    refuse = client.post("/v2/analyst", json={"run_id": base["run_id"], "question": "Resize the hedge to 50%"}).json()
    assert not refuse["answered"] and "read-only" in refuse["answer"] and refuse["evidence"] == []
    unknown = client.post("/v2/analyst", json={"run_id": base["run_id"], "question": "What is the weather?"}).json()
    assert not unknown["answered"]
    assert client.post("/v2/analyst", json={"run_id": "run-stale", "question": "Why?"}).status_code == 404
    cmp = client.post("/v2/analyst", json={"run_id": base["run_id"], "question": "Compare", "compare_run_id": stressed["run_id"]}).json()
    assert cmp["tools_used"] == ["compare_runs"] and "no ratio" in cmp["answer"]


def test_analyst_numbers_all_come_from_metrics():
    import re
    base = client.post("/v1/analysis", json={}).json()
    for q in ["Why did the budget fail?", "Which hedge should we choose?", "How does the cap compare?",
              "Where does the price come from?", "What is the minimum budget?"]:
        a = client.post("/v2/analyst", json={"run_id": base["run_id"], "question": q}).json()
        assert a["answered"], q
        from computeshield.analyst import FORMATS
        rendered = {FORMATS[e["unit"]](e["value"]) for e in a["evidence"]}
        for money in re.findall(r"\$[\d,]+(?:\.\d+)?", a["answer"]):
            assert money in rendered, (q, money)


def test_walk_forward_uses_only_past_data():
    wf = forecast.walk_forward()
    assert wf["days_observed"] == 90 and wf["days_missing"] == 11
    for s in wf["_steps"]:
        assert s["train_rows"] <= sum(1 for t in wf["_steps"] if t["date"] + timedelta(days=7) <= s["date"])
    assert {m["model"] for m in wf["models"]} == {"last_price", "ridge", "boosted_stumps"}
    assert any("short-horizon" in x for x in wf["limits"])


def test_forecast_ignores_future_rows(monkeypatch):
    full = forecast.walk_forward()
    rows, meta = forecast.load_panel()
    with_pred = [s for s in full["_steps"] if s["pred"]]
    cut = with_pred[len(with_pred) // 2]["date"]
    monkeypatch.setattr(forecast, "load_panel", lambda: ([r for r in rows if r["date"] <= cut], meta))
    part = forecast.walk_forward()
    a = next(s for s in full["_steps"] if s["date"] == cut)
    b = next(s for s in part["_steps"] if s["date"] == cut)
    assert a["pred"] == b["pred"] and a["regime"] == b["regime"] and a["pred"]


def test_replay_endpoint():
    out = client.get("/v2/replay").json()
    assert out["windows"] >= 5 and len(out["ledger"]) == out["windows"]
    by = {s["strategy"]: s for s in out["summary"]}
    assert by["floating"]["hedge_effectiveness"] is None
    assert by["floating"]["cumulative_cost"] == pytest.approx(sum(r["floating"] for r in out["ledger"]))
    dates = [r["decision_date"] for r in out["ledger"]]
    assert all((datetime.fromisoformat(b) - datetime.fromisoformat(a)).days >= 7 for a, b in zip(dates, dates[1:]))
    assert client.get("/v2/replay?hours_per_week=-1").status_code == 422
    assert "_steps" not in client.get("/v2/forecast").json()


def test_document_arithmetic():
    from computeshield.contracts import cap_payout, swap_settlement
    from computeshield.market import normalise_price
    assert normalise_price(36.72, "node-hour", 8) == pytest.approx(4.59)
    assert normalise_price(4.59, "gpu-hour", 8) == 4.59
    assert swap_settlement(0.95, 46_720, 3.0, 4.75) == pytest.approx(-77_672)
    assert cap_payout(560_640, 4.75, 4.75) == 0 and cap_payout(560_640, 5.75, 4.75) == pytest.approx(560_640)
    p = simulate(42, 2000, 12, 46_720.0, 4.59, 4.50, 1.5, 0.35, 0.0, 0.0, 4.75)
    assert (p.invoice - p.swap) == pytest.approx(2_663_040)


def test_review_fixes():
    import math
    # Greeks are discounted consistently with the value.
    a = client.post("/v2/options", json={"paths": 5000}).json()["greeks"]
    b = client.post("/v2/options", json={"paths": 5000, "rate": 0.05}).json()["greeks"]
    for key in ("value", "delta", "gamma", "vega_per_vol_point"):
        assert b[key] == pytest.approx(a[key] * math.exp(-0.05), rel=1e-9)
    # A short option is scaled by its own period's hours.
    assert client.post("/v2/options", json={"paths": 5000, "tenor": 3}).json()["tenor_hours"] == 3 * 46_720
    # The budget estimate follows the entered breach limit.
    loose = client.post("/v2/reverse", json={"paths": 5000, "max_breach": 0.20}).json()
    tight = client.post("/v2/reverse", json={"paths": 5000}).json()
    assert loose["confidence"] == pytest.approx(0.80)
    assert loose["minimum_budget"]["budget_estimate"] < tight["minimum_budget"]["budget_estimate"]
    # The estimate itself passes the whole-path breach count, also for a limit that is not a whole number of paths.
    odd = client.post("/v1/analysis", json={"paths": 5000, "max_breach": 0.0333,
                                           "budget_usd": client.post("/v2/reverse", json={"paths": 5000, "max_breach": 0.0333}).json()["minimum_budget"]["budget_estimate"]}).json()
    assert odd["selected_ratio"] is not None
    # A user-entered price is never attributed to the public feed.
    run = client.post("/v1/analysis", json={"paths": 5000, "start_price": 5.0}).json()
    ans = client.post("/v2/analyst", json={"run_id": run["run_id"], "question": "Where does the price come from?"}).json()
    assert "entered by the user" in ans["answer"] and not any(e["metric_id"].startswith("source.") for e in ans["evidence"])
    # The synthetic replay obeys the event limit of POST /v2/telemetry.
    client.post("/v2/contracts", json={"contract_id": "big", "gpus": 100_000})
    assert client.post("/v2/telemetry/replay", json={"contract_id": "big", "minutes": 30}).status_code == 413


def test_analyst_refuses_unrelated_questions():
    run = client.post("/v1/analysis", json={"paths": 5000}).json()
    for q in ("What is the capital of France?", "Why is the sky blue?", "Which film won?", "What is the contract duration?",
              "Why does electricity cost so much?", "Which GPU should I choose?"):
        ans = client.post("/v2/analyst", json={"run_id": run["run_id"], "question": q}).json()
        assert ans["answered"] is False and ans["evidence"] == []
    over = client.post("/v2/analyst", json={"run_id": run["run_id"], "question": "Why is my spending over the limit?"}).json()
    assert over["answered"] and "inputs.max_breach" in {e["metric_id"] for e in over["evidence"]}
    cost = client.post("/v2/analyst", json={"run_id": run["run_id"], "question": "Why does the recommended hedge cost more?"}).json()
    assert "seed42.swap0.mean_cost" in {e["metric_id"] for e in cost["evidence"]}


def test_displayed_minimum_budget_passes_when_re_entered():
    body = {"max_breach": 0.05001}
    shown = round(client.post("/v2/reverse", json=body).json()["minimum_budget"]["budget_estimate"])
    assert client.post("/v1/analysis", json={**body, "budget_usd": shown}).json()["selected_ratio"] is not None
