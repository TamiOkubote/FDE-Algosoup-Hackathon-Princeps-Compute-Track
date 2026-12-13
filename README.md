# ComputeShield

Hedging the cost of GPU capacity. Built for PRINCEPS x Algosoup, Compute Track, Challenge 2.

**Who uses it:** Maya, the finance lead of an AI company, uses ComputeShield to decide how much of next year's GPU bill to fix with a cash-settled swap so that annual spend stays under budget in at least 95% of modelled years.

## Demo

A 2.5-minute captioned walkthrough of all eight views. Click the preview for the full 1080p video ([docs/demo.mp4](docs/demo.mp4)).

[![ComputeShield demo walkthrough](docs/demo.gif)](docs/demo.mp4)

![ComputeShield decision screen](docs/screenshot.png)

## What it shows

| Brief requirement | Where |
| --- | --- |
| Real data with source and timestamp | Lambda 8x HGX H100 on-demand list price, $4.59 per GPU-hour, from the [GPU Rental Prices](https://gpurentalprices.com/data) daily feed (CC BY 4.0). The archived raw response, retrieval time and SHA-256 are in `data/snapshots/`. |
| One number and how it got there | The smallest hedge ratio that keeps budget breaches at or under 5% in both simulation seeds: **95%** in the base case. Every path opens as a monthly ledger that reconciles to its annual cost. |
| Every figure traces to a source or assumption | Public data, assumptions and simulated outputs are tagged separately on screen. |

Base case, seed 42, 50,000 paths, 64 H100s for 12 months, $2.85m budget, $4.75 fixed rate:

| | Floating | 95% swap | Full annual cap |
| --- | --- | --- | --- |
| Mean annual cost | $2,587,831 | $2,659,211 | $2,627,110 |
| Worst 5% mean | $3,404,529 | $2,897,874 | $3,007,251 |
| Over budget | 21.672% | 4.500% | 16.054% |

## Run it

```bash
python -m venv .venv && .venv/bin/pip install -r requirements.txt
cd frontend && npm install && npm run build && cd ..
.venv/bin/uvicorn computeshield.service:app --port 8000
```

Open http://localhost:8000. For frontend development run `npm run dev` in `frontend/` (port 5173, proxies `/v1` to port 8000).

Tests: `.venv/bin/python -m pytest`

Live site lookups need a West Kite key from https://app.westkite.com/developers. Put `WESTKITE_API_KEY=wk_live_...` in a `.env` file at the repository root (git-ignored) or in the environment. Without it the site view serves the archived lookup and the tests run offline.

## API

| Route | Purpose |
| --- | --- |
| `GET /v1/snapshots/latest?gpu=H100&node_gpus=8` | Selected quote, comparables, composite, snapshot hash and age. `refresh=true` fetches and archives the live feed; on failure it serves the last valid snapshot with a warning. |
| `POST /v1/analysis` | Ratio scan per seed, cap comparison, selected ratio or `null` with a reason, stress table, histogram, path sample, warnings. All fields are optional and default to the worked example. |
| `POST /v1/ledger`, `POST /v1/ledger.csv` | Monthly ledger for one path. |

ComputeShield 2.0 adds the routes below. Each has its own tab in the UI; Maya's budget decision stays the first screen.

| Route | Purpose |
| --- | --- |
| `POST /v2/reverse`, `POST /v2/outage` | Maximum affordable price per hedge ratio, lowest budget estimate, room to negotiate the fixed rate, five combined-shock scenarios, outage cost. |
| `POST /v2/contracts`, `POST /v2/telemetry`, `POST /v2/telemetry/replay`, `POST /v2/contracts/{id}/release`, `GET /v2/twin/{id}`, `WS /v2/stream` | Telemetry twin: duplicate-safe event store, stale-feed flag, reserved/available/busy/unknown hours, take-or-pay or flexible billing, and a hedge resize proposal pushed over the WebSocket with run ID and source time. State is in memory and the demo events are a declared synthetic replay. |
| `POST /v2/site` | Physical site risk from a [West Kite](https://westkite.com) lookup: flood, FEMA risk index, wildfire, seismic, hail, sea level, nearest substation and transmission line, grid redundancy and capacity, data centre moratoriums, and the county's grid outage record (ORNL EAGLE-I) priced as expected and worst-year outage cost. Serves the archived lookup; `refresh=true` fetches a live one (about $0.007) and falls back to the archive on failure. |
| `POST /v2/options` | Modelled call payout by strike and averaging period, plus finite-difference delta, gamma, vega, rho and theta with an instability flag. |
| `POST /v2/portfolio` | Cheapest GPU mix for a workload (linear programme, mean cost plus a CVaR penalty); reports missing units when capacity is short. |
| `POST /v2/lender` | Operator DSCR, covenant headroom, minimum hedge, loan-to-value, counterparty loss at an assumed recovery, concentration by parent. |
| `POST /v2/analyst` | Read-only answers about a stored run from fixed templates (no language model); every figure carries a metric ID. |
| `GET /v2/forecast`, `GET /v2/replay` | Seven-day walk-forward forecast (last price, ridge, boosted stumps), regime label, and a weekly counterfactual replay of floating, swap, adaptive and cap strategies on the archived H100 panel. |

```json
{ "gpu_count": 64, "hours_per_month": 730, "months": 12, "budget_usd": 2850000,
  "strike": 4.75, "max_breach": 0.05, "seeds": [42, 43], "paths": 50000,
  "sigma": 0.35, "basis": 0.10, "demand": 0.10 }
```

## Model

- Reference price: mean-reverting log price with exact monthly transitions (reversion 1.5 per year, long-run median $4.50, volatility 0.35).
- Provider price: index times a lognormal spread with mean one. Billed hours: plan times `clip(1 + d*Z, 0.5, 1.5)`.
- Net cost = `V*P - h*Q*(I - K) + premium`. The buyer pays fixed and receives floating.
- Decision rule: the smallest ratio from 0% to 100% in 5-point steps that meets the breach limit in every seed. If none passes the result is "target infeasible"; the budget is never relaxed.

## Layout

- `computeshield/market.py`: snapshot validation, unit normalisation, archiving, composite.
- `computeshield/contracts.py`: request schema, swap, cap and par-rate arithmetic.
- `computeshield/simulation.py`: path generation, ratio scan, tail metrics, ledger.
- `computeshield/service.py`: FastAPI routes; serves `frontend/dist` when built.
- `computeshield/v2.py`: the 2.0 routes, backed by `reverse.py`, `telemetry.py`, `options.py`, `portfolio.py`, `credit.py`, `analyst.py`, `forecast.py` and `site.py`.
- `data/sites/`: archived West Kite lookups with retrieval time and SHA-256. The included one is a point in Ashburn, Virginia (39.0168, -77.4597).
- `data/history/h100_panel.csv`: 90 daily H100 composites (3 September to 12 December 2026) rebuilt by `scripts/build_history.py` from the [GPU Rental Prices snapshot mirror](https://github.com/adriannutiu/gpu-rental-prices) (CC BY 4.0). Missing days are left missing.
- `frontend/`: React, TypeScript and Plotly decision screen. UI components in `frontend/src/reactbits/` are copied from [React Bits](https://reactbits.dev) (MIT + Commons Clause); animations use [GSAP](https://github.com/greensock/GSAP).
- `tests/test_acceptance.py`: the proposal's acceptance tests and worked tables. `tests/test_v2.py` pins the 2.0 document's figures.
- `docs/`: screenshot.

## Limits

This is a scenario study. The workload, budget, fixed rate, cap premium and all stochastic parameters are assumptions, not fitted values. The $4.75 rate and $0.25 premium are not dealer quotes. Tax, financing, collateral, margin, transaction costs, counterparty default and delivery interruptions are excluded. The Lambda cluster reservation rows in `data/lambda_cluster_pricing.json` were transcribed from https://lambda.com/pricing on 13 December 2026. Not built: live execution, onchain settlement.

The 2.0 views have their own limits. The public price history covers 90 days, so the forecast and replay are a short-horizon experiment with about five independent weekly windows, and replay strikes and fees are counterfactual because no historical hedge quotes exist. Telemetry is a synthetic replay; no DCGM adapter is included. Option values are scenario estimates under the stated model, not market prices. Portfolio throughput and volatility, and every lender input, are user-entered examples. The regime label uses prices and provider dispersion only, and no hidden Markov model is fitted. Site outage hours are a county average per utility customer, not a facility record; the share that becomes lost GPU-hours (default 100%, no backup power) is an assumption.
