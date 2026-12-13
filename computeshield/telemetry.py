"""Operational twin: device events reconciled into the hours that drive the invoice and the hedge.

State is held in memory for the prototype. Events are a declared synthetic replay unless a real
adapter (for example DCGM) posts them in the same format.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

MAX_WINDOW_S = 3600
STALE_INTERVALS = 2
REVIEW_THRESHOLD = 0.05


@dataclass
class Contract:
    contract_id: str
    gpus: int
    hours_per_month: float
    billing: str                      # "take_or_pay" or "flexible"
    released_gpus: int = 0            # confirmed releases only
    open_swap_hours: float = 0.0      # per delivery month; changed only by a confirmed amendment
    selected_ratio: float = 0.95


@dataclass
class Twin:
    contracts: dict[str, Contract] = field(default_factory=dict)
    events: dict[str, dict] = field(default_factory=dict)
    snapshot: int = 0
    proposals: dict[str, dict] = field(default_factory=dict)

    def reset(self):
        self.contracts.clear()
        self.events.clear()
        self.proposals.clear()
        self.snapshot = 0

    def ingest(self, events: list[dict]) -> dict:
        """Store by unique id. A replayed event leaves totals unchanged; late arrivals issue a new snapshot."""
        accepted = duplicates = 0
        rejected = []
        for e in events:
            if e["event_id"] in self.events:
                duplicates += 1
            elif not 0 < e["window_s"] <= MAX_WINDOW_S:
                rejected.append({"event_id": e["event_id"], "reason": f"impossible duration: {e['window_s']} s"})
            elif e["contract_id"] not in self.contracts:
                rejected.append({"event_id": e["event_id"], "reason": f"unknown contract: {e['contract_id']}"})
            else:
                self.events[e["event_id"]] = e
                accepted += 1
        if accepted:
            self.snapshot += 1
        return {"accepted": accepted, "duplicates": duplicates, "rejected": rejected, "snapshot": self.snapshot}

    def hours(self, contract_id: str, now: datetime | None = None) -> dict:
        c = self.contracts[contract_id]
        now = now or datetime.now(timezone.utc)
        per_gpu: dict[str, list[dict]] = {}
        for e in self.events.values():
            if e["contract_id"] == contract_id:
                per_gpu.setdefault(e["gpu_id"], []).append(e)
        covered = available = busy = 0.0
        first = last = None
        window = None
        for evs in per_gpu.values():
            cursor = None
            for e in sorted(evs, key=lambda x: x["at"]):
                start, end = e["at"], e["at"] + timedelta(seconds=e["window_s"])
                # Overlapping intervals on one device are merged, never counted twice.
                if cursor is not None and start < cursor:
                    start = cursor
                if end <= start:
                    continue
                h = (end - start).total_seconds() / 3600
                covered += h
                if e["available"]:
                    available += h
                    busy += h * e["utilisation"]
                cursor = end
                first = start if first is None or start < first else first
                if last is None or end > last:
                    last, window = end, e["window_s"]
        elapsed = (last - first).total_seconds() / 3600 if first else 0.0
        reserved = c.gpus * elapsed
        stale = last is None or (now - last).total_seconds() > STALE_INTERVALS * window
        billable_gpus = c.gpus - (c.released_gpus if c.billing == "flexible" else 0)
        return {
            "contract_id": contract_id, "billing": c.billing, "gpus": c.gpus, "released_gpus": c.released_gpus,
            "snapshot": self.snapshot, "events": sum(len(v) for v in per_gpu.values()),
            "window_start": first, "window_end": last, "telemetry_stale": stale,
            "reserved_hours": reserved, "observed_hours": covered, "available_hours": available, "busy_hours": busy,
            # A missing sample is unknown: it establishes neither zero demand nor an outage.
            "unknown_hours": max(reserved - covered, 0.0),
            "utilisation": busy / available if available else None,
            "planned_monthly_hours": c.gpus * c.hours_per_month,
            "forecast_billable_hours": billable_gpus * c.hours_per_month,
            "billing_rule": ("Take-or-pay: the full reservation is billed whatever the workload does."
                             if c.billing == "take_or_pay" else
                             "Flexible: billed hours fall only after a confirmed release of GPUs."),
        }


def resize(forecast_hours: float, open_hours: float, selected_ratio: float) -> dict:
    """Proposed change to the open swap for the next delivery month. A proposal, never applied here."""
    if forecast_hours <= 0:
        return {"forecast_hours": forecast_hours, "open_hours": open_hours, "selected_ratio": selected_ratio,
                "effective_ratio": None, "hours_above_forecast": open_hours, "unmatched_hours": open_hours,
                "target_hours": 0.0, "adjustment": -open_hours, "review": open_hours > 0,
                "note": "No forecast demand: the whole open position is unmatched and the ratio is undefined."}
    effective = open_hours / forecast_hours
    target = selected_ratio * forecast_hours
    return {"forecast_hours": forecast_hours, "open_hours": open_hours, "selected_ratio": selected_ratio,
            "effective_ratio": effective, "hours_above_forecast": max(open_hours - forecast_hours, 0.0),
            "unmatched_hours": max(open_hours - forecast_hours, 0.0), "target_hours": target,
            "adjustment": target - open_hours,
            "review": abs(effective - selected_ratio) > REVIEW_THRESHOLD + 1e-12,
            "note": f"Review is triggered by a deviation above {REVIEW_THRESHOLD:.0%} points or a confirmed contract change."}


def synthetic_replay(contract_id: str, gpus: int, minutes: int, busy_drop: float, end: datetime,
                     gap_minutes: int = 0) -> list[dict]:
    """Declared synthetic events: one 60-second sample per GPU per minute, ending at `end` minus any gap."""
    end = end.replace(second=0, microsecond=0) - timedelta(minutes=gap_minutes)
    events = []
    for m in range(minutes):
        at = end - timedelta(minutes=minutes - m)
        dropped = m >= minutes // 2
        for g in range(gpus):
            base = 0.60 + 0.05 * ((g * 7 + m * 3) % 5)
            events.append({"event_id": f"{contract_id}-{at:%Y%m%dT%H%M}-g{g:02d}", "gpu_id": f"g{g:02d}",
                           "contract_id": contract_id, "at": at, "window_s": 60, "available": True,
                           "utilisation": round(base * (1 - busy_drop if dropped else 1), 4), "source": "replay"})
    return events


TWIN = Twin()
