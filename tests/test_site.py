"""Physical site risk: archived West Kite lookup, no network and no key."""

import json
import shutil

import pytest
from fastapi.testclient import TestClient

from computeshield import site
from computeshield.service import app

client = TestClient(app)
ASHBURN = {"lat": 39.0168, "lng": -77.4597}


@pytest.fixture
def site_dir(tmp_path, monkeypatch):
    """A copy of the archive the test may change."""
    d = tmp_path / "sites"
    shutil.copytree(site.SITE_DIR, d)
    monkeypatch.setattr(site, "SITE_DIR", d)
    return d


def test_archived_lookup_verifies():
    s = site.load_site(**ASHBURN)
    assert s["site_id"] == "westkite-39.0168_-77.4597-20261213"
    assert s["query"]["types"] == list(site.TYPES)


def test_outage_cost_from_county_record():
    out = client.post("/v2/site", json={**ASHBURN, "gpus": 64}).json()["outage"]
    # Loudoun County, hours without power per customer, 2018-2025.
    assert out["mean_hours"] == pytest.approx(21.1 / 8)
    assert (out["worst_year"], out["worst_hours"]) == ("2018", 5.6)
    assert out["expected"]["lost_hours"] == pytest.approx(64 * 21.1 / 8)
    assert out["expected"]["incremental_cost"] == pytest.approx(64 * 21.1 / 8 * (6.50 - 4.59))
    assert out["worst"]["incremental_cost"] == pytest.approx(64 * 5.6 * (6.50 - 4.59))


def test_downtime_share_scales_lost_hours():
    half = client.post("/v2/site", json={**ASHBURN, "downtime_share": 0.5}).json()["outage"]["expected"]["lost_hours"]
    full = client.post("/v2/site", json=ASHBURN).json()["outage"]["expected"]["lost_hours"]
    assert half == pytest.approx(full / 2)


def test_checks_sources_and_moratorium():
    body = client.post("/v2/site", json=ASHBURN).json()
    checks = {c["label"]: c for c in body["checks"]}
    assert checks["Flood: Minimal flood risk"]["value"] == "Zone X"
    assert checks["Transmission redundancy"]["tone"] == "good"
    assert checks["Seismic design category"]["value"] == "A"
    assert all(c["source_id"] for c in body["checks"])
    assert {s["id"] for s in body["sources"]} >= {"ornl-eagle-i", "osm-substations", "wk-moratoriums"}
    in_force = [m for m in body["moratoriums"] if m["in_force"]]
    assert [m["jurisdiction"] for m in in_force] == ["Loudoun County"]
    assert any("moratorium in force: Loudoun County" in w for w in body["warnings"])


def test_tampered_archive_is_rejected(site_dir):
    path = site_dir / "westkite-39.0168_-77.4597-20261213.json"
    path.write_bytes(path.read_bytes().replace(b"Zone X", b"Zone Y"))
    with pytest.raises(site.SiteError, match="digest does not match"):
        site.load_site(**ASHBURN)
    assert client.post("/v2/site", json=ASHBURN).status_code == 404


def test_missing_outage_record_is_not_zero(site_dir):
    path = site_dir / "westkite-39.0168_-77.4597-20261213.json"
    raw = json.loads(path.read_bytes())
    del raw["data"]["results"]["power_outages"]
    site.archive(json.dumps(raw).encode(), 30.0, -97.0)
    body = client.post("/v2/site", json={"lat": 30.0, "lng": -97.0}).json()
    assert body["outage"] is None
    assert "no outage cost is assumed" in body["warnings"][0]


def test_unknown_point_asks_for_refresh(site_dir):
    resp = client.post("/v2/site", json={"lat": 40.0, "lng": -100.0})
    assert resp.status_code == 404 and "Refresh" in resp.json()["detail"]


def test_refresh_without_key_falls_back(monkeypatch):
    monkeypatch.setattr(site, "api_key", lambda: None)
    body = client.post("/v2/site", json={**ASHBURN, "refresh": True}).json()
    assert body["refresh_failed"] and body["warnings"][0].startswith("Live lookup failed (no WESTKITE_API_KEY")
    assert body["outage"] is not None


def test_key_read_from_env_file(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("# comment\nOTHER=1\nWESTKITE_API_KEY=wk_live_test\n")
    monkeypatch.delenv("WESTKITE_API_KEY", raising=False)
    monkeypatch.setattr(site, "ENV_FILE", env)
    assert site.api_key() == "wk_live_test"
    env.write_text("WESTKITE_API_KEY=\n")
    assert site.api_key() is None


def test_out_of_range_point_rejected():
    assert client.post("/v2/site", json={"lat": 51.5, "lng": -0.1}).status_code == 422
