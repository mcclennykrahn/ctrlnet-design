"""Dashboard design overlay follows the requested confidence level (?confidence= on scenario/layers/project)."""

from __future__ import annotations

import math
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from scipy.stats import chi2

from ctrlnet.webmap.app import create_app

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "data" / "sample" / "demo_project.sqlite"


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    db = tmp_path_factory.mktemp("dashconf") / "demo.sqlite"
    shutil.copy(DB, db)  # new levels persist result rows: never touch the committed sample
    with TestClient(create_app(db)) as test_client:
        yield test_client


def _ellipse_features(payload):
    layer = {item["id"]: item for item in payload["layers"]}["ellipses"]
    return layer, {f["properties"]["name"]: f["properties"] for f in layer["geojson"]["features"]}


def test_layers_scale_with_confidence(client: TestClient):
    base = client.get("/api/layers?terrain=false&scenario=dem-all").json()
    high = client.get("/api/layers?terrain=false&scenario=dem-all&confidence=99").json()
    low = client.get("/api/layers?terrain=false&scenario=dem-all&confidence=0.90").json()
    lb, fb = _ellipse_features(base)
    lh, fh = _ellipse_features(high)
    ll, fl = _ellipse_features(low)
    assert base["analysis"]["confidence"] == pytest.approx(0.95)
    assert high["analysis"]["confidence"] == pytest.approx(0.99)
    assert lb["title"].startswith("95% ") and lh["title"].startswith("99% ") and ll["title"].startswith("90% ")
    assert fb and set(fb) == set(fh) == set(fl)
    # a-priori design ellipse: k = sqrt(chi2(p; 2)) -> ratio is independent of the network
    r99 = math.sqrt(chi2.ppf(0.99, 2)) / math.sqrt(chi2.ppf(0.95, 2))
    r90 = math.sqrt(chi2.ppf(0.90, 2)) / math.sqrt(chi2.ppf(0.95, 2))
    for name, props in fb.items():
        assert fh[name]["confidence"] == pytest.approx(0.99)
        assert fh[name]["a_mm"] == pytest.approx(props["a_mm"] * r99, abs=2e-3)  # layer rounds to 0.001 mm
        assert fh[name]["b_mm"] == pytest.approx(props["b_mm"] * r99, abs=2e-3)
        assert fh[name]["azimuth_deg"] == pytest.approx(props["azimuth_deg"], abs=1e-9)
        assert fl[name]["a_mm"] == pytest.approx(props["a_mm"] * r90, abs=2e-3)
    pts = {f["properties"]["name"]: f["properties"]
           for f in {i["id"]: i for i in high["layers"]}["points"]["geojson"]["features"]}
    free = [p for p in pts.values() if p["ellipse_a_mm"] > 0]
    assert free and all(p["ellipse_confidence"] == pytest.approx(0.99) for p in free)


def test_scenario_and_project_payload_follow_confidence(client: TestClient):
    s95 = client.get("/api/scenario/dem-all").json()
    s99 = client.get("/api/scenario/dem-all?confidence=99%25").json()
    assert s99["analysis"]["confidence"] == pytest.approx(0.99)
    a95 = {p["name"]: p["ellipse_95"]["a_m"] for p in s95["points"] if p["ellipse_95"]["a_m"] > 0}
    a99 = {p["name"]: p["ellipse_95"]["a_m"] for p in s99["points"] if p["ellipse_95"]["a_m"] > 0}
    assert a95 and set(a95) == set(a99)
    assert all(a99[n] > a95[n] * 1.2 for n in a95)
    # sigma / mp are level-free
    m95 = {p["name"]: p["mp_mm"] for p in s95["points"]}
    m99 = {p["name"]: p["mp_mm"] for p in s99["points"]}
    assert m95 == pytest.approx(m99)
    proj = client.get("/api/project?scenario=dem-all&confidence=99").json()
    assert proj["analysis"]["confidence"] == pytest.approx(0.99)
    # default still 95 and cached separately
    again = client.get("/api/layers?terrain=false&scenario=dem-all").json()
    assert again["analysis"]["confidence"] == pytest.approx(0.95)


@pytest.mark.parametrize("bad", ["abc", "100", "0.3", "120%"])
def test_bad_confidence_422(client: TestClient, bad: str):
    assert client.get(f"/api/layers?scenario=dem-all&confidence={bad}").status_code == 422
    assert client.get(f"/api/scenario/dem-all?confidence={bad}").status_code == 422
