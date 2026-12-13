"""Operator and lender view: the operator receives fixed and pays floating."""

from __future__ import annotations

import math


def covenant(gpus: int, hours_per_gpu: float, utilisation: float, provider_price: float, index: float,
             fixed_rate: float, hedge: float, operating_costs: float, debt_service: float,
             covenant_dscr: float, planned_hours: float | None = None) -> dict:
    billed = gpus * hours_per_gpu * utilisation
    planned = billed if planned_hours is None else planned_hours
    rental = billed * provider_price
    per_hour = fixed_rate - index

    def row(h):
        swap = h * planned * per_hour
        cash = rental + swap - operating_costs
        return {"hedge": h, "gross_rental_revenue": rental, "swap_receipt": swap, "cash_after_operating_costs": cash,
                "dscr": cash / debt_service, "headroom": cash - covenant_dscr * debt_service}

    shortfall = covenant_dscr * debt_service + operating_costs - rental
    if shortfall <= 0:
        minimum = 0.0
    elif per_hour * planned <= 0:
        minimum = None
    else:
        minimum = shortfall / (per_hour * planned)
    return {
        "billed_hours": billed, "planned_hours": planned,
        "required_receipts": covenant_dscr * debt_service + operating_costs,
        "unhedged": row(0.0), "hedged": row(hedge),
        "minimum_hedge": minimum,
        "minimum_hedge_feasible": minimum is not None and minimum <= 1,
        # Rounded up to a tradable 0.01% so rounding never lands below the covenant.
        "minimum_hedge_tradable": None if minimum is None else math.ceil(minimum * 1e4 - 1e-9) / 1e4,
    }


def collateral(opening_value: float, annual_depreciation: float, years: float, liquidation_discount: float,
               loan_balance: float) -> dict:
    eligible = opening_value * (1 - annual_depreciation) ** years * (1 - liquidation_discount)
    return {"eligible_collateral": eligible, "ltv": loan_balance / eligible if eligible > 0 else None}


def counterparty_loss(expected_receipt: float, recovery: float, replacement_cost: float = 0.0) -> dict:
    """Cash missing when the swap payer defaults; replacement purchases are added separately."""
    missing = max(expected_receipt, 0.0) * (1 - recovery)
    return {"expected_receipt": expected_receipt, "recovered": max(expected_receipt, 0.0) * recovery,
            "missing_cash": missing, "replacement_cost": replacement_cost, "total_shortfall": missing + replacement_cost}
