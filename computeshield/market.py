"""Public price snapshots: validation, unit normalisation, archiving and selection."""

from __future__ import annotations

import hashlib
import json
import math
import os
import statistics
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SNAPSHOT_DIR = Path(os.environ.get("COMPUTESHIELD_SNAPSHOT_DIR", Path(__file__).resolve().parent.parent / "data" / "snapshots"))
RESERVATION_FILE = Path(__file__).resolve().parent.parent / "data" / "lambda_cluster_pricing.json"
SOURCE_URL = "https://gpurentalprices.com/api/latest.json"
SOURCE_NAME = "GPU Rental Prices"
LICENCE = "CC BY 4.0, credit GPU Rental Prices (https://gpurentalprices.com/data)"
STALE_AFTER_HOURS = 36.0
MIN_COMPOSITE_PROVIDERS = 3


class SnapshotError(ValueError):
    """Raised when a snapshot or a quote cannot be used for pricing."""


def normalise_price(price: Any, unit: str, node_gpus: int = 1) -> float:
    """Return USD per GPU-hour. Only a price quoted per node-hour is divided."""
    if isinstance(price, bool) or not isinstance(price, (int, float)) or not math.isfinite(price) or price <= 0:
        raise SnapshotError(f"missing or non-positive price: {price!r}")
    if unit == "gpu-hour":
        return float(price)
    if unit == "node-hour":
        if not isinstance(node_gpus, int) or node_gpus < 1:
            raise SnapshotError(f"node-hour quote needs a positive GPU count, got {node_gpus!r}")
        return float(price) / node_gpus
    raise SnapshotError(f"unsupported billing unit: {unit!r}")


def _parse_time(value: str) -> datetime:
    # Some feeds carry nanoseconds, which fromisoformat rejects.
    text = value.replace("Z", "+00:00")
    if "." in text:
        head, rest = text.split(".", 1)
        frac, tz = rest[:-6], rest[-6:]
        text = f"{head}.{frac[:6]}{tz}"
    return datetime.fromisoformat(text).astimezone(timezone.utc)


def parse_offers(raw: dict) -> tuple[list[dict], list[dict]]:
    """Validate offers. Returns (accepted, rejected); missing optional fields stay None."""
    if not isinstance(raw, dict) or not isinstance(raw.get("offers"), list) or not raw.get("generated_at"):
        raise SnapshotError("snapshot is missing 'offers' or 'generated_at'")
    providers = raw.get("providers") or {}
    accepted, rejected = [], []
    seen = set()
    for row in raw["offers"]:
        try:
            if not row.get("provider") or not row.get("gpu"):
                raise SnapshotError("missing provider or gpu")
            usd = normalise_price(row.get("usd_hr"), row.get("unit", "gpu-hour"), row.get("min_gpus") or 1)
            offer = {
                "provider": row["provider"],
                "gpu": str(row["gpu"]).lower(),
                "vram_gb": row.get("vram_gb"),
                "usd_per_gpu_hour": usd,
                "quoted_price": row["usd_hr"],
                "quoted_unit": row.get("unit", "gpu-hour"),
                "kind": row.get("kind"),
                "node_gpus": row.get("min_gpus"),
                "instance": row.get("instance"),
                "region": row.get("region"),
                "commitment": row.get("commitment"),
                "availability": row.get("availability"),
                "source_url": row.get("source_url"),
                "source_quote": row.get("source_quote"),
                "fetched_at": row.get("fetched_at"),
                "provider_stale": bool((providers.get(row["provider"]) or {}).get("stale", False)),
            }
            key = (offer["provider"], offer["gpu"], offer["kind"], offer["instance"], offer["region"], usd)
            if key in seen:
                continue
            seen.add(key)
            accepted.append(offer)
        except SnapshotError as exc:
            rejected.append({"row": row, "reason": str(exc)})
    return accepted, rejected


def _load(path: Path) -> dict:
    body = path.read_bytes()
    meta_path = path.with_suffix(".meta.json")
    meta = json.loads(meta_path.read_text()) if meta_path.exists() else {}
    digest = hashlib.sha256(body).hexdigest()
    if meta.get("sha256") and meta["sha256"] != digest:
        raise SnapshotError(f"{path.name}: digest does not match its archive record")
    raw = json.loads(body)
    offers, rejected = parse_offers(raw)
    return {
        "snapshot_id": path.stem,
        "source_name": meta.get("source_name", SOURCE_NAME),
        "source_url": meta.get("source_url", SOURCE_URL),
        "licence": meta.get("licence", LICENCE),
        "retrieved_at": meta.get("retrieved_at"),
        "observed_at": _parse_time(raw["generated_at"]).isoformat().replace("+00:00", "Z"),
        "observation_date": raw.get("date"),
        "sha256": digest,
        "offers": offers,
        "rejected_count": len(rejected),
    }


def list_snapshot_ids() -> list[str]:
    return sorted(p.stem for p in SNAPSHOT_DIR.glob("*.json") if not p.name.endswith(".meta.json"))


def load_snapshot(snapshot_id: str | None = None) -> dict:
    """Load an archived snapshot; the newest valid one when no id is given."""
    ids = list_snapshot_ids()
    if snapshot_id is not None:
        if snapshot_id not in ids:
            raise SnapshotError(f"unknown snapshot: {snapshot_id}")
        return _load(SNAPSHOT_DIR / f"{snapshot_id}.json")
    errors, valid = [], []
    for sid in ids:
        try:
            valid.append(_load(SNAPSHOT_DIR / f"{sid}.json"))
        except (SnapshotError, json.JSONDecodeError, KeyError, ValueError) as exc:
            errors.append(f"{sid}: {exc}")
    if valid:
        return max(valid, key=lambda s: (_parse_time(s["observed_at"]), s["retrieved_at"] or ""))
    raise SnapshotError("no valid archived snapshot" + (": " + "; ".join(errors) if errors else ""))


def archive_snapshot(body: bytes, retrieved_at: datetime | None = None) -> str:
    """Validate and store an immutable raw response. Returns the snapshot id."""
    raw = json.loads(body)
    offers, _ = parse_offers(raw)
    if not offers:
        raise SnapshotError("snapshot has no valid offers")
    retrieved_at = retrieved_at or datetime.now(timezone.utc)
    observed = _parse_time(raw["generated_at"])
    snapshot_id = f"gpurentalprices-{observed:%Y%m%d}"
    path = SNAPSHOT_DIR / f"{snapshot_id}.json"
    digest = hashlib.sha256(body).hexdigest()
    if path.exists():
        if hashlib.sha256(path.read_bytes()).hexdigest() == digest:
            return snapshot_id
        snapshot_id = f"{snapshot_id}-{digest[:8]}"
        path = SNAPSHOT_DIR / f"{snapshot_id}.json"
    SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)
    path.write_bytes(body)
    path.with_suffix(".meta.json").write_text(json.dumps({
        "snapshot_id": snapshot_id,
        "source_name": SOURCE_NAME,
        "source_url": SOURCE_URL,
        "licence": LICENCE,
        "retrieved_at": retrieved_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "sha256": digest,
    }, indent=2) + "\n")
    return snapshot_id


def refresh_snapshot(timeout: float = 15.0) -> tuple[str | None, str | None]:
    """Fetch and archive the live feed. Returns (snapshot_id, error)."""
    import httpx

    try:
        response = httpx.get(SOURCE_URL, timeout=timeout, follow_redirects=True, headers={"User-Agent": "ComputeShield/1.0"})
        response.raise_for_status()
        return archive_snapshot(response.content), None
    except (httpx.HTTPError, SnapshotError, json.JSONDecodeError, KeyError, ValueError) as exc:
        return None, f"{type(exc).__name__}: {exc}"


def _family(gpu: str) -> str:
    return gpu.lower().split("-")[0]


def composite(offers: list[dict], gpu: str, vram_gb: int = 80) -> dict:
    """Median per provider, then median across providers, for comparable on-demand offers."""
    by_provider: dict[str, list[float]] = {}
    for o in offers:
        if (_family(o["gpu"]) == gpu.lower() and o["kind"] == "on-demand" and o["vram_gb"] == vram_gb
                and not o["provider_stale"] and o["availability"] != "out-of-stock"):
            by_provider.setdefault(o["provider"], []).append(o["usd_per_gpu_hour"])
    medians = {p: statistics.median(v) for p, v in by_provider.items()}
    enough = len(medians) >= MIN_COMPOSITE_PROVIDERS
    return {
        "usd_per_gpu_hour": statistics.median(medians.values()) if enough else None,
        "contributors": len(medians),
        "min": min(medians.values()) if medians else None,
        "max": max(medians.values()) if medians else None,
        "provider_medians": dict(sorted(medians.items(), key=lambda kv: kv[1])),
        "missing_fixing": not enough,
        "rule": f"On-demand {gpu.upper()} {vram_gb} GB offers from providers with a fresh check, out-of-stock excluded; "
                f"median per provider, then median across providers; at least {MIN_COMPOSITE_PROVIDERS} providers. "
                "Node size is not matched because most providers do not report it.",
    }


def snapshot_view(snapshot: dict, gpu: str = "H100", node_gpus: int = 8, provider: str = "lambda",
                  now: datetime | None = None) -> dict:
    """The quote that seeds a scenario, its comparables and the data's age."""
    now = now or datetime.now(timezone.utc)
    age_hours = (now - _parse_time(snapshot["observed_at"])).total_seconds() / 3600
    family = [o for o in snapshot["offers"] if _family(o["gpu"]) == gpu.lower()]
    eligible = [o for o in family if o["kind"] == "on-demand" and o["node_gpus"] == node_gpus
                and not o["provider_stale"] and o["availability"] != "out-of-stock"]
    preferred = [o for o in eligible if o["provider"] == provider]
    selected = min(preferred or eligible, key=lambda o: o["usd_per_gpu_hour"], default=None)
    warnings = []
    if age_hours > STALE_AFTER_HOURS:
        warnings.append(f"Snapshot is stale: observed {snapshot['observed_at']}, {age_hours:.0f} hours ago.")
    if selected is None:
        warnings.append(f"No eligible on-demand {gpu.upper()} quote for {node_gpus}-GPU nodes. "
                        "Automatic pricing is suppressed; enter a price to run a labelled scenario.")
    elif not preferred:
        warnings.append(f"No {provider} quote matched; using {selected['provider']}.")
    if selected and selected["availability"] in (None, "not-reported"):
        warnings.append("Availability of the selected quote is not reported by the provider.")
    reservations = json.loads(RESERVATION_FILE.read_text()) if RESERVATION_FILE.exists() else None
    return {
        **{k: snapshot[k] for k in ("snapshot_id", "source_name", "source_url", "licence", "retrieved_at",
                                    "observed_at", "observation_date", "sha256", "rejected_count")},
        "offer_count": len(snapshot["offers"]),
        "age_hours": age_hours,
        "stale": age_hours > STALE_AFTER_HOURS,
        "gpu": gpu.upper(),
        "node_gpus": node_gpus,
        "selected": selected,
        "node_hour_price": selected["usd_per_gpu_hour"] * node_gpus if selected else None,
        "comparables": sorted(family, key=lambda o: o["usd_per_gpu_hour"]),
        "composite": composite(snapshot["offers"], gpu),
        "reservations": reservations,
        "warnings": warnings,
    }
