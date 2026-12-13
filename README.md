# ComputeShield

Hedging the cost of GPU capacity. Built for PRINCEPS x Algosoup, Compute Track, Challenge 2.

**Who uses it:** Maya, the finance lead of an AI company, uses ComputeShield to decide how much of next year's GPU bill to fix with a cash-settled swap so that annual spend stays under budget in at least 95% of modelled years.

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

## API

| Route | Purpose |
| --- | --- |
| `GET /v1/snapshots/latest?gpu=H100&node_gpus=8` | Selected quote, comparables, composite, snapshot hash and age. `refresh=true` fetches and archives the live feed; on failure it serves the last valid snapshot with a warning. |
| `POST /v1/analysis` | Ratio scan per seed, cap comparison, selected ratio or `null` with a reason, stress table, histogram, path sample, warnings. All fields are optional and default to the worked example. |
| `POST /v1/ledger`, `POST /v1/ledger.csv` | Monthly ledger for one path. |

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
- `frontend/`: React, TypeScript and Plotly decision screen. UI components in `frontend/src/reactbits/` are copied from [React Bits](https://reactbits.dev) (MIT + Commons Clause); animations use [GSAP](https://github.com/greensock/GSAP).
- `tests/test_acceptance.py`: the proposal's acceptance tests and worked tables.
- `docs/`: screenshot.

## Limits

This is a scenario study. The workload, budget, fixed rate, cap premium and all stochastic parameters are assumptions, not fitted values. The $4.75 rate and $0.25 premium are not dealer quotes. Tax, financing, collateral, margin, transaction costs, counterparty default and delivery interruptions are excluded. The Lambda cluster reservation rows in `data/lambda_cluster_pricing.json` were transcribed from https://lambda.com/pricing on 13 December 2026. Not built: live execution, onchain settlement, multi-GPU portfolios.
