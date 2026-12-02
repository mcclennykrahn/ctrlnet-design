"""Local independent TM (arbitrary CM, false easting/northing, height of projection) and the project CRS selector.

Validation:
* ``tests/data/custom_tm_proj_reference.json`` — PROJ 9.8.1 / pyproj, lon/lat on the *same* ellipsoid as the TM
  (no datum shift). 6 cases × 5 points, including two with a magnified ellipsoid.
* Height of projection: ``a' = a (1 + h0 / R)``, ``R = √(M N)`` at ``lat0``, flattening unchanged.
  With f fixed this is mathematically the same as multiplying k0 by (1 + h0/R); the test checks both the
  formula for a' and that the two routes agree to numerical noise, and that both match PROJ.
"""
from __future__ import annotations

import json
import math
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ctrlnet.projection import local_curvature_radius
from ctrlnet.store import load_project, save_project, set_project_crs
from ctrlnet.tmcrs import (
    define_tm, describe_crs, magnified_ellipsoid, mean_curvature_radius, search_crs,
    tm_forward, tm_inverse, tm_params,
)

ROOT = Path(__file__).resolve().parents[1]
REF = json.loads((ROOT / "tests" / "data" / "custom_tm_proj_reference.json").read_text(encoding="utf-8"))


def test_define_and_parse_roundtrip():
    p = define_tm("CGCS2000", 113.5, fe=500000, fn=0, k0=1, name="某市独立")
    assert p["crs"] == "TM:ell=CGCS2000,cm=113.5,fe=500000,fn=0,k0=1,name=某市独立"
    q = tm_params(p["crs"])
    assert q["cm"] == 113.5 and q["ellipsoid"] == "CGCS2000" and q["name"] == "某市独立"
    assert tm_params(q)["crs"] == p["crs"]
    assert tm_params(tm_params("EPSG:32650"))["crs"] == "EPSG:32650"  # must not rewrite EPSG as TM:
    assert tm_params("LOCAL") is None and tm_params("EPSG:4326") is None
    with pytest.raises(ValueError, match="lat0"):
        define_tm("KRASS", 106, h0=400)
    with pytest.raises(ValueError, match="未知椭球"):
        define_tm("MARS", 0)


def test_every_case_matches_proj():
    worst_fwd = worst_inv = 0.0
    for c in REF["cases"]:
        p = define_tm(c["ell"], c["cm"], fe=c["fe"], fn=c["fn"], k0=c["k0"], h0=c["h0"], lat0=c.get("lat0"))
        for pt in c["points"]:
            e, n = tm_forward(pt["lat"], pt["lon"], p)
            worst_fwd = max(worst_fwd, math.hypot(e - pt["E"], n - pt["N"]))
            lat, lon = tm_inverse(pt["E"], pt["N"], p)
            worst_inv = max(worst_inv, math.hypot((lat - pt["lat_back"]) * 111_320.0,
                                                  (lon - pt["lon_back"]) * 111_320.0 * math.cos(math.radians(lat))))
    assert worst_fwd < 1e-6 and worst_inv < 1e-6, (worst_fwd, worst_inv)  # metres; measured ≈ 7e-9


def test_ellipsoid_magnification_formula_and_k0_equivalence():
    c = next(x for x in REF["cases"] if x["id"] == "krass_cm106_h0_400")
    R = mean_curvature_radius(36.0, "KRASS")
    assert R == pytest.approx(local_curvature_radius(36.0, "KRASS"), abs=1e-9)
    assert R == pytest.approx(c["R"], abs=1e-9)
    ell, extra = magnified_ellipsoid("KRASS", 400.0, 36.0)
    # a' = a (1 + h0 / R); Krassowsky a = 6378245
    assert extra["a_prime"] == pytest.approx(6378245.0 * (1.0 + 400.0 / R), abs=1e-9)
    assert extra["a_prime"] == pytest.approx(c["a_prime"], abs=1e-9)
    assert ell.f == pytest.approx(1.0 / 298.3, abs=1e-15) and ell.a == extra["a_prime"]
    p_mag = define_tm("KRASS", 106, fe=500000, k0=1, h0=400, lat0=36)
    p_scale = define_tm("KRASS", 106, fe=500000, k0=(R + 400.0) / R, h0=0)
    for pt in c["points"]:
        e1, n1 = tm_forward(pt["lat"], pt["lon"], p_mag)
        e2, n2 = tm_forward(pt["lat"], pt["lon"], p_scale)
        assert math.hypot(e1 - e2, n1 - n2) < 1e-7  # equivalent when f is unchanged (numerical noise only)
        assert math.hypot(e1 - pt["E"], n1 - pt["N"]) < 1e-6


def test_search_catalog_and_describe():
    hits = search_crs("4547")
    assert hits and hits[0]["id"] == "EPSG:4547" and "112.5" in hits[0]["area_of_use"]
    xian = search_crs("xian 117")
    assert any(h["id"] == "EPSG:2384" for h in xian)
    rec = describe_crs("EPSG:2384")
    assert rec["ellipsoid"] == "IAG75" and rec["cm"] == 117.0
    near = search_crs("", lon=114.0, lat=30.5, limit=12)
    assert any(h["id"] == "EPSG:4547" for h in near)
    assert near[0]["cm"] == 114.0 and near[0]["zone_width"] == 3
    p = define_tm("CGCS2000", 113.5, h0=80, lat0=30.5, name="某市独立")
    d = describe_crs(p["crs"])
    assert d["h0"] == 80 and d["name"] == "某市独立" and d["R"] > 6e6


def test_set_project_crs_reprojects(tmp_path):
    p_src = tm_params("EPSG:4548")  # CGCS2000 3° CM 117E, FE 500000
    pts = []
    for i, (la, lo) in enumerate(((30.4, 117.1), (30.6, 117.4), (30.5, 117.0))):
        e, n = tm_forward(la, lo, p_src)
        pts.append({"name": f"P{i}", "E": e, "N": n, "lat": la, "lon": lo, "fixed": i == 0})
    path = tmp_path / "p.sqlite"
    save_project(path, {"name": "p", "crs": "EPSG:4548", "points": pts, "observations": []})
    custom = define_tm("CGCS2000", 117.2, fe=500000, fn=0, k0=1, name="某县独立")
    rec = set_project_crs(path, custom["crs"], reproject=True)
    assert rec["reprojected"] == 3 and rec["crs"] == custom["crs"] and rec["previous_crs"] == "EPSG:4548"
    new = {p["name"]: p for p in load_project(path)["points"]}
    for old in pts:
        e, n = tm_forward(old["lat"], old["lon"], custom)
        assert math.hypot(new[old["name"]]["E"] - e, new[old["name"]]["N"] - n) < 1e-6
        assert new[old["name"]]["lat"] == pytest.approx(old["lat"])
    # label-only: coordinates stay
    rec2 = set_project_crs(path, "EPSG:4548", reproject=False)
    back = {p["name"]: p for p in load_project(path)["points"]}
    assert rec2["reprojected"] == 0 and load_project(path)["crs"] == "EPSG:4548"
    assert back["P0"]["E"] == pytest.approx(new["P0"]["E"])
    with pytest.raises(ValueError, match="不支持"):
        set_project_crs(path, "LOCAL")


def test_cli_and_api(tmp_path):
    env = {"PYTHONPATH": str(ROOT / "src"), "PATH": "/usr/bin:/bin"}

    def run(*args):
        r = subprocess.run([sys.executable, "-m", "ctrlnet.cli", "crs", *args],
                           capture_output=True, text=True, env=env, cwd=ROOT)
        return r.returncode, r.stdout, r.stderr

    rc, out, _ = run("define", "--ellipsoid", "CGCS2000", "--cm", "113.5", "--name", "某市独立")
    assert rc == 0 and out.strip().startswith("TM:ell=CGCS2000,cm=113.5")
    ident = out.strip()
    rc, out, _ = run("project", ident, "--lat", "30.5", "--lon", "113.5", "--format", "json")
    d = json.loads(out)
    assert rc == 0 and d["E"] == pytest.approx(500000.0, abs=1e-6)
    rc, out, _ = run("search", "4547", "--format", "json")
    assert rc == 0 and json.loads(out)[0]["id"] == "EPSG:4547"
    rc, err = run("define", "--cm", "106", "--h0", "400")[0], run("define", "--cm", "106", "--h0", "400")[2]
    assert rc == 2 and "lat0" in err

    from ctrlnet.webmap.app import create_app
    p = tm_params("EPSG:4548")
    e, n = tm_forward(30.5, 117.1, p)
    db = tmp_path / "web.sqlite"
    save_project(db, {"name": "p", "crs": "EPSG:4548", "points": [
        {"name": "A", "E": e, "N": n, "lat": 30.5, "lon": 117.1, "fixed": True}], "observations": []})
    with TestClient(create_app(db)) as client:
        j = client.get("/api/crs/catalog?q=4547").json()
        assert j["crs"][0]["id"] == "EPSG:4547" and j["crs"][0]["ellipsoid"] == "CGCS2000"
        assert client.get("/api/crs/describe?crs=EPSG:2384").json()["cm"] == 117.0
        defined = client.post("/api/crs/define", json={"ellipsoid": "CGCS2000", "cm": 117.2, "h0": 50, "lat0": 30.5,
                                                       "name": "某县独立", "lat": 30.5, "lon": 117.2}).json()
        assert defined["crs"].startswith("TM:") and defined["info"]["h0"] == 50
        assert defined["forward"]["E"] == pytest.approx(500000.0, abs=1e-6)
        assert client.post("/api/crs/define", json={"cm": 106, "h0": 400}).status_code == 422
        geo = client.get("/api/layers/geographic")
        assert geo.status_code == 200
        pt = next(f for lyr in geo.json()["layers"] if lyr.get("id") == "points"
                  for f in lyr["geojson"]["features"])
        lon, lat = pt["geometry"]["coordinates"]
        assert (lat, lon) == pytest.approx((30.5, 117.1), abs=1e-8)
        put = client.put("/api/project/crs", json={"crs": defined["crs"], "reproject": True})
        assert put.status_code == 200 and put.json()["reprojected"] == 1
        assert client.get("/api/project").json()["summary"]["crs"] == defined["crs"]
        moved = load_project(db)["points"][0]
        e2, n2 = tm_forward(30.5, 117.1, tm_params(defined["crs"]))
        assert math.hypot(moved["E"] - e2, moved["N"] - n2) < 1e-6
        assert client.put("/api/project/crs", json={"crs": "LOCAL"}).status_code == 422
