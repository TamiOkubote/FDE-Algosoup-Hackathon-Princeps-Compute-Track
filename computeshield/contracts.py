"""Request schema and contract arithmetic."""

from __future__ import annotations

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, model_validator

MAX_PATHS = 200_000
MAX_SEEDS = 5


class AnalysisRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    snapshot_id: str | None = None
    start_price: float | None = Field(None, gt=0, le=1000, description="USD per GPU-hour; overrides the snapshot quote (scenario mode)")
    gpu: str = "H100"
    node_gpus: int = Field(8, ge=1, le=1024)
    gpu_count: int = Field(64, ge=1, le=1_000_000)
    hours_per_month: float = Field(730, gt=0, le=744)
    months: int = Field(12, ge=1, le=12)
    budget_usd: float = Field(2_850_000, gt=0)
    strike: float = Field(4.75, gt=0, le=1000)
    max_breach: float = Field(0.05, gt=0, lt=1)
    seeds: list[int] = Field(default_factory=lambda: [42, 43], min_length=1, max_length=MAX_SEEDS)
    paths: int = Field(50_000, ge=1000, le=MAX_PATHS)
    sigma: float = Field(0.35, ge=0, le=3)
    basis: float = Field(0.10, ge=0, le=1)
    demand: float = Field(0.10, ge=0, le=1)
    kappa: float = Field(1.5, gt=0, le=50)
    long_run_price: float = Field(4.50, gt=0, le=1000)
    cap_premium_per_hour: float = Field(0.25, ge=0, le=1000)
    discount_rate: float = Field(0.0, ge=0, le=1)
    ratio_step: int = Field(5, ge=1, le=50)

    @model_validator(mode="after")
    def _check(self):
        if len(set(self.seeds)) != len(self.seeds):
            raise ValueError("seeds must be distinct")
        if any(s < 0 for s in self.seeds):
            raise ValueError("seeds must be non-negative")
        if 100 % self.ratio_step:
            raise ValueError("ratio_step must divide 100")
        return self

    @property
    def planned_hours_per_month(self) -> float:
        return self.gpu_count * self.hours_per_month

    @property
    def planned_hours(self) -> float:
        return self.planned_hours_per_month * self.months

    @property
    def ratios(self) -> list[int]:
        return list(range(0, 101, self.ratio_step))


class LedgerRequest(AnalysisRequest):
    seed: int = 42
    path: int = Field(..., ge=0)
    hedge_ratio: float = Field(..., ge=0, le=1)


def physical_invoice(volume, provider_price):
    return volume * provider_price


def swap_settlement(hedge_ratio, planned_hours, index, strike):
    """Cash received by the buyer (pays fixed, receives floating). Negative means the buyer pays."""
    return hedge_ratio * planned_hours * (index - strike)


def cap_payout(planned_hours_total, average_index, strike):
    """Annual arithmetic-average call on the full planned volume."""
    return planned_hours_total * np.maximum(average_index - strike, 0.0)


def par_swap_rate(forwards, hours, rates=None, times=None) -> float:
    """K_par = sum(D*Q*F) / sum(D*Q) with D = exp(-r*t)."""
    forwards = np.asarray(forwards, dtype=float)
    hours = np.broadcast_to(np.asarray(hours, dtype=float), forwards.shape)
    if rates is None:
        discount = np.ones_like(forwards)
    else:
        times = np.arange(1, len(forwards) + 1) / 12 if times is None else np.asarray(times, dtype=float)
        discount = np.exp(-np.asarray(rates, dtype=float) * times)
    return float(np.sum(discount * hours * forwards) / np.sum(discount * hours))
