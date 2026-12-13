"""Physical site risk from West Kite: lookup, archiving and the outage view."""

from __future__ import annotations

import hashlib
import json
import os
import statistics
from datetime import datetime, timezone
from pathlib import Path

from . import reverse

ROOT = Path(__file__).resolve().parent.parent
SITE_DIR = Path(os.environ.get("COMPUTESHIELD_SITE_DIR", ROOT / "data" / "sites"))
ENV_FILE = ROOT / ".env"
SOURCE_URL = "https://api.westkite.com/v1/lookup"
SOURCE_NAME = "West Kite"
LICENCE = "Each result names its publisher; West Kite terms at https://westkite.com/terms"
TYPES = ("flood_zones", "natural_hazard_risk", "wildfire", "seismic", "hail", "sea_level_rise", "power_outages",
         "substations", "transmission_lines", "transmission_redundancy", "power_capacity", "data_center_moratoriums")
MAX_COST_USD = 0.05
STALE_AFTER_DAYS = 30


class SiteError(ValueError):
    """Raised when site data cannot be fetched or used."""


def api_key() -> str | None:
    """WESTKITE_API_KEY from the environment, else from the repository's git-ignored .env file."""
    if os.environ.get("WESTKITE_API_KEY"):
        return os.environ["WESTKITE_API_KEY"].strip()
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text(encoding="utf-8-sig").splitlines():
            name, sep, value = line.partition("=")
            if sep and name.strip() == "WESTKITE_API_KEY" and value.strip():
                return value.strip().strip("\"'")
    return None


def _place(lat: float, lng: float) -> str:
    return f"{lat:.4f}_{lng:.4f}"


def archive(body: bytes, lat: float, lng: float, retrieved_at: datetime | None = None) -> str:
    """Validate and store an immutable raw lookup response. Returns the site id."""
    raw = json.loads(body)
    if not isinstance((raw.get("data") or {}).get("results"), dict):
        raise SiteError("lookup response has no 'data.results'")
    retrieved_at = retrieved_at or datetime.now(timezone.utc)
    site_id = f"westkite-{_place(lat, lng)}-{retrieved_at:%Y%m%d}"
    path = SITE_DIR / f"{site_id}.json"
    digest = hashlib.sha256(body).hexdigest()
    if path.exists():
        if hashlib.sha256(path.read_bytes()).hexdigest() == digest:
            return site_id
        site_id = f"{site_id}-{digest[:8]}"
        path = SITE_DIR / f"{site_id}.json"
    SITE_DIR.mkdir(parents=True, exist_ok=True)
    path.write_bytes(body)
    path.with_suffix(".meta.json").write_text(json.dumps({
        "site_id": site_id,
        "source_name": SOURCE_NAME,
        "source_url": SOURCE_URL,
        "licence": LICENCE,
        "query": {"lat": lat, "lng": lng, "types": list(TYPES)},
        "retrieved_at": retrieved_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "sha256": digest,
    }, indent=2) + "\n")
    return site_id


def _load(path: Path) -> dict:
    body = path.read_bytes()
    meta_path = path.with_suffix(".meta.json")
    meta = json.loads(meta_path.read_text()) if meta_path.exists() else {}
    digest = hashlib.sha256(body).hexdigest()
    if meta.get("sha256") != digest:
        raise SiteError(f"{path.name}: digest does not match its archive record")
    return {"site_id": path.stem, "query": meta["query"], "retrieved_at": meta["retrieved_at"], "sha256": digest,
            "source_name": meta.get("source_name", SOURCE_NAME), "licence": meta.get("licence", LICENCE),
            "raw": json.loads(body)}


def list_site_ids(lat: float | None = None, lng: float | None = None) -> list[str]:
    prefix = "westkite-" + ("" if lat is None or lng is None else _place(lat, lng) + "-")
    return sorted(p.stem for p in SITE_DIR.glob(f"{prefix}*.json") if not p.name.endswith(".meta.json"))


def load_site(lat: float | None = None, lng: float | None = None) -> dict:
    """The newest valid archived lookup for a point, or for any point when none is given."""
    errors, valid = [], []
    for sid in list_site_ids(lat, lng):
        try:
            valid.append(_load(SITE_DIR / f"{sid}.json"))
        except (SiteError, json.JSONDecodeError, KeyError, ValueError) as exc:
            errors.append(f"{sid}: {exc}")
    if valid:
        return max(valid, key=lambda s: s["retrieved_at"])
    raise SiteError("no valid archived site lookup" + (": " + "; ".join(errors) if errors else ""))


def refresh(lat: float, lng: float, timeout: float = 30.0) -> tuple[str | None, str | None]:
    """Fetch and archive a live lookup. Returns (site_id, error); the key never appears in either."""
    import httpx

    key = api_key()
    if not key:
        return None, "no WESTKITE_API_KEY in the environment or .env"
    try:
        response = httpx.get(SOURCE_URL, timeout=timeout, headers={"Authorization": f"Bearer {key}", "User-Agent": "ComputeShield/1.0"},
                             params={"lat": lat, "lng": lng, "types": ",".join(TYPES), "max_cost_usd": MAX_COST_USD})
        if response.status_code != 200:
            try:
                code = response.json()["error"]["code"]
            except (ValueError, KeyError, TypeError):
                code = response.reason_phrase
            return None, f"West Kite answered {response.status_code} ({code})"
        return archive(response.content, lat, lng), None
    except (httpx.HTTPError, SiteError, json.JSONDecodeError, ValueError) as exc:
        return None, f"{type(exc).__name__}: {exc}"


def _source(result: dict) -> dict | None:
    src = result.get("source") or (result.get("nearest") or {}).get("source")
    return src and {k: src.get(k) for k in ("id", "publisher", "vintage")}


def _checks(results: dict) -> list[dict]:
    """One row per reading, each with a tone (good, neutral or bad) and where it came from."""
    rows = []
    for t in ("flood_zones", "natural_hazard_risk", "wildfire", "sea_level_rise"):
        for f in (results.get(t) or {}).get("findings", []):
            rows.append({"type": t, "label": f"{f.get('group')}: {f.get('name')}", "value": f.get("value"),
                         "detail": f.get("detail"), "tone": f.get("tone", "neutral"), "source_id": f.get("source_id")})
    seismic = ((results.get("seismic") or {}).get("features") or [None])[0]
    if seismic:
        cat = seismic.get("seismic_design_category")
        rows.append({"type": "seismic", "label": "Seismic design category", "value": cat,
                     "detail": f"{seismic.get('standard')}, peak ground acceleration {seismic.get('pga_g')} g",
                     "tone": "good" if cat in ("A", "B") else "neutral" if cat == "C" else "bad", "source_id": "usgs-seismic"})
    hail = results.get("hail")
    if hail:
        rows.append({"type": "hail", "label": "Hail reports nearby", "value": hail.get("count"),
                     "detail": f"within {hail.get('radius_m', 0) / 1609.344:.0f} miles", "tone": "neutral",
                     "source_id": (hail.get("source") or {}).get("id")})
    for t, label in (("substations", "Nearest substation"), ("transmission_lines", "Nearest transmission line"),
                     ("power_capacity", "Grid capacity at the point")):
        n = (results.get(t) or {}).get("nearest")
        if n:
            rows.append({"type": t, "label": label, "value": n.get("name"),
                         "detail": ", ".join(str(x) for x in (n.get("detail"), f"{n.get('distance_miles')} mi {n.get('direction') or ''}".strip()) if x),
                         "tone": "neutral", "source_id": (n.get("source") or {}).get("id")})
    red = ((results.get("transmission_redundancy") or {}).get("features") or [None])[0]
    if red:
        rows.append({"type": "transmission_redundancy", "label": "Transmission redundancy",
                     "value": "Redundant" if red.get("redundant") else "Not redundant",
                     "detail": f"{red.get('lines_within_2km')} lines within 2 km, {red.get('substations_within_10km')} substations within 10 km",
                     "tone": "good" if red.get("redundant") else "bad", "source_id": "derived-transmission-redundancy"})
    return rows


def _moratoriums(results: dict) -> list[dict]:
    feature = ((results.get("data_center_moratoriums") or {}).get("features") or [None])[0] or {}
    return [{k: a.get(k) for k in ("jurisdiction", "level", "status", "in_force", "scope", "adopted_on", "checked_on", "source_url")}
            for a in feature.get("actions", [])]


def _outage_history(results: dict) -> dict | None:
    feature = ((results.get("power_outages") or {}).get("features") or [None])[0]
    years = (feature or {}).get("hours_out_per_customer") or {}
    if not years:
        return None
    worst = max(years, key=years.get)
    return {"county": feature.get("county"), "customers": feature.get("customers"),
            "hours_by_year": dict(sorted(years.items())), "mean_hours": statistics.fmean(years.values()),
            "worst_year": worst, "worst_hours": years[worst]}


def assess(site: dict, gpus: int, downtime_share: float, replacement_rate: float, contract_rate: float,
           credited: bool, now: datetime | None = None) -> dict:
    """Site readings, sources and the annual outage cost implied by the county's grid record."""
    now = now or datetime.now(timezone.utc)
    raw = site["raw"]
    results = raw["data"]["results"]
    warnings, history = [], _outage_history(results)
    age_days = (now - datetime.fromisoformat(site["retrieved_at"].replace("Z", "+00:00"))).total_seconds() / 86400
    if age_days > STALE_AFTER_DAYS:
        warnings.append(f"Site data was retrieved {age_days:.0f} days ago; refresh it before relying on it.")
    outage = None
    if history is None:
        warnings.append("No grid outage record for this point; no outage cost is assumed.")
    else:
        def cost(hours):
            return reverse.outage(gpus, hours * downtime_share, replacement_rate, contract_rate, credited)
        outage = {**history, "expected": cost(history["mean_hours"]), "worst": cost(history["worst_hours"])}
    moratoriums = _moratoriums(results)
    warnings += [f"Data centre moratorium in force: {m['jurisdiction']}. {m['scope']}" for m in moratoriums if m["in_force"]]
    sources = {}
    for result in results.values():
        src = _source(result)
        if src and src.get("id"):
            sources[src["id"]] = src
    return {
        "site_id": site["site_id"], "sha256": site["sha256"], "retrieved_at": site["retrieved_at"], "age_days": age_days,
        "stale": age_days > STALE_AFTER_DAYS, "source_name": site["source_name"], "licence": site["licence"],
        "point": raw["data"].get("resolved", {}).get("point") or {"lat": site["query"]["lat"], "lng": site["query"]["lng"]},
        "checks": _checks(results), "moratoriums": moratoriums, "outage": outage,
        "inputs": {"gpus": gpus, "downtime_share": downtime_share, "replacement_rate": replacement_rate,
                   "contract_rate": contract_rate, "credited": credited},
        "missing": raw.get("missing", []), "sources": list(sources.values()), "warnings": warnings,
        "notes": [
            "Outage hours are the county's average hours without power per utility customer (ORNL EAGLE-I), not a record of this facility.",
            "Data centres usually ride through grid outages on batteries and generators; the share of grid outage hours that become lost GPU-hours is an assumption.",
            "Outage cost uses the outage example's formula for each year's hours: replacement purchases less any supplier credit. A price swap does not cover it.",
            "A moratorium limits new capacity in the area; it does not stop capacity already running.",
            "Values West Kite could not find are listed as missing, never as zero.",
        ],
    }
