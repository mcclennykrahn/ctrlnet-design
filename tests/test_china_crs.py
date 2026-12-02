"""Chinese coordinate systems (CGCS2000 / Xian 1980 / Beijing 1954) from the EPSG Dataset, validated against PROJ.

* ``tests/data/china_crs_proj_reference.json`` (scripts/china_crs_build.py, PROJ 9.8.1 / pyproj 3.8.0, EPSG v12.029):
  192 projected CRS × 3 points, base geographic CRS → projected CRS and back, pure projection (no datum shift);
* ``src/ctrlnet/china_crs.json`` is read from the same proj.db — also the list of every coordinate operation EPSG
  has for these datums, which proves what is *not* published (Xian 1980 ↔ CGCS2000 …);
* the Xian 1980 → CGCS2000 flow uses SYNTHETIC "truth" parameters that exist only inside this test to check the
  common-point pipeline; they are not real transformation parameters.
"""
from __future__ import annotations

import json
import math
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from ctrlnet import china_crs
from ctrlnet.datum_transform import transform_project
from ctrlnet.helmert import Helmert, estimate_transformation, geocentric_to_geodetic, geodetic_to_geocentric
from ctrlnet.helmert_library import get_transformation, transformations
from ctrlnet.store import load_project, save_project
from ctrlnet.tmcrs import tm_forward, tm_inverse, tm_params

ROOT = Path(__file__).resolve().parents[1]
REF = json.loads((ROOT / "tests" / "data" / "china_crs_proj_reference.json").read_text(encoding="utf-8"))


def test_table_counts_and_zone_conventions():
    prov = china_crs.provenance()
    assert prov["source"] == "EPSG Dataset v12.029 (2025-10-02)" and "PROJ 9.8.1" in prov["via"]
    allp = china_crs.list_projected()
    assert len(allp) == 192 and REF["epsg"] == "v12.029" and len(REF["crs"]) == 192
    assert len(china_crs.list_projected("cgcs2000")) == 64 and len(china_crs.list_projected("xian1980")) == 64
    assert len(china_crs.list_projected("beijing1954")) == 64 and len(china_crs.list_projected("xian80", 3)) == 42
    for p in allp:
        assert p["k0"] == 1.0 and p["lat_0"] == 0.0 and not p["deprecated"]
        if p["zone_in_false_easting"]:  # zone number in the false easting, CM = 3z or 6z − 3
            z = p["zone_number"]
            assert p["fe"] == z * 1_000_000 + 500_000
            assert p["cm"] == (3.0 * z if p["zone_width"] == 3 else 6.0 * z - 3.0), p["code"]
        else:
            assert p["fe"] == 500_000 and p["cm"] % 3 == 0
    ell = {p["datum"]: p["ellipsoid"] for p in allp}
    assert ell == {"China 2000": "CGCS2000", "Xian 1980": "IAG 1975", "Beijing 1954": "Krassowsky 1940"}
    assert china_crs.projected_crs("EPSG:4546")["cm"] == 111.0 and china_crs.projected_crs("EPSG:4546")["zone_width"] == 3
    assert china_crs.projected_crs(4547) ["name"] == "CGCS2000 / 3-degree Gauss-Kruger CM 114E"
    assert china_crs.projected_crs("EPSG:32650") is None and china_crs.projected_crs("x") is None


def test_every_crs_matches_proj_forward_and_inverse():
    worst_fwd = worst_inv = 0.0
    for c in REF["crs"]:
        p = tm_params(f"EPSG:{c['code']}")
        assert p is not None, c["code"]
        rec = china_crs.projected_crs(c["code"])
        assert (p["cm"], p["fe"], p["fn"], p["k0"], p["zone_width"]) == (rec["cm"], rec["fe"], rec["fn"], rec["k0"], float(rec["zone_width"]))
        for pt in c["points"]:
            e, n = tm_forward(pt["lat"], pt["lon"], p)
            worst_fwd = max(worst_fwd, math.hypot(e - pt["E"], n - pt["N"]))
            lat, lon = tm_inverse(pt["E"], pt["N"], p)
            worst_inv = max(worst_inv, math.hypot((lat - pt["lat_back"]) * 111_320.0,
                                                  (lon - pt["lon_back"]) * 111_320.0 * math.cos(math.radians(lat))))
    assert worst_fwd < 1e-6 and worst_inv < 1e-6, (worst_fwd, worst_inv)  # metres; measured ≈ 3e-9


def test_hand_written_branches_agree_with_the_epsg_table():
    for code in list(range(4513, 4555)) + list(range(2401, 2443)):
        a, b = tm_params(f"EPSG:{code}"), china_crs.tm_params_for(code)
        assert a == b, (code, a, b)


def test_projection_roundtrip_and_independent_value():
    # Xian 1980 / 3-degree GK CM 75E: independent closed-form check on the CM (E = FE, N = meridian arc length on IAG 1975)
    p = tm_params("EPSG:2370")
    e, n = tm_forward(36.2, 75.0, p)
    a, f = 6378140.0, 1 / 298.257
    e2 = f * (2 - f)
    m = a * ((1 - e2 / 4 - 3 * e2 ** 2 / 64 - 5 * e2 ** 3 / 256) * math.radians(36.2)
             - (3 * e2 / 8 + 3 * e2 ** 2 / 32 + 45 * e2 ** 3 / 1024) * math.sin(2 * math.radians(36.2))
             + (15 * e2 ** 2 / 256 + 45 * e2 ** 3 / 1024) * math.sin(4 * math.radians(36.2))
             - (35 * e2 ** 3 / 3072) * math.sin(6 * math.radians(36.2)))
    assert e == pytest.approx(500000.0, abs=1e-6) and n == pytest.approx(m, abs=0.001)  # 4-term series, measured 0.08 mm
    for code in (4491, 2327, 21413, 4513, 2401):
        pp = tm_params(f"EPSG:{code}")
        lat, lon = tm_inverse(*tm_forward(31.2, pp["cm"] + 1.2, pp), pp)
        assert (lat, lon) == pytest.approx((31.2, pp["cm"] + 1.2), abs=1e-11)


def test_epsg_operations_prove_what_is_not_published():
    ops = china_crs._load()["operations"]
    assert {o["source"] for o in ops} == {4214} and {o["target"] for o in ops} == {4326} and len(ops) == 6
    assert {o["code"] for o in ops} == {15918, 15919, 15920, 15921, 15935, 15936}
    for pair in (("xian1980", "cgcs2000"), ("cgcs2000", "xian1980"), ("beijing1954", "cgcs2000"),
                 ("cgcs2000", "wgs84"), ("xian1980", "wgs84"), ("wgs84", "xian80")):
        st = china_crs.transformation_status(*pair)
        assert st["status"] == "none" and st["operations"] == [] and "ctrlnet helmert estimate" in st["advice"]
        assert "不提供也不编造" in st["advice"]
    st = china_crs.transformation_status("beijing54", "wgs84")
    assert st["status"] == "regional" and len(st["operations"]) == 6
    assert {o["area_of_use"] for o in st["operations"]} == {
        "China - Ordos basin", "China - offshore - Yellow Sea", "China - offshore - Pearl River basin",
        "China - Tarim - 77.5°E to 88°E and 37°N to 42°N", "China - offshore - Bei Bu"}
    assert china_crs.transformation_status("cgcs2000", "CGCS2000")["status"] == "identity"
    with pytest.raises(ValueError):
        china_crs.transformation_status("nad83", "wgs84")


def test_beijing_1954_operations_are_in_the_helmert_library():
    codes = {e.code for e in transformations()}
    assert {15918, 15919, 15920, 15921, 15935, 15936} <= codes and len(codes) == 22
    e = get_transformation(15919)  # Position Vector, EPSG: tx 15.53 ty −113.82 tz −41.38 rz 0.814″ ds −0.38 ppm
    assert e.data["parameters"] == {"tx": 15.53, "ty": -113.82, "tz": -41.38, "rx": 0.0, "ry": 0.0, "rz": 0.814, "ds": -0.38}
    assert e.data["convention"] == "position_vector" and e.data["source_crs"]["ellipsoid"]["name"] == "Krassowsky 1940"
    assert get_transformation(15921).data["parameters"]["tx"] == 15.8 and get_transformation(15935).data["area_of_use"]["name"] == "China - offshore - Bei Bu"


def test_beijing_1954_regional_areas_use_the_epsg_polygons():
    from ctrlnet.helmert_library import search_transformations
    assert [e.code for e in search_transformations(lat=37.2, lon=108.5)] == [15918, 7790, 15936]   # Ordos basin
    assert [e.code for e in search_transformations(lat=36.0, lon=122.5)] == [7790, 15919]          # Yellow Sea
    assert [e.code for e in search_transformations(lat=40.0, lon=82.0)] == [7790, 15921]           # Tarim
    assert [e.code for e in search_transformations(lat=31.0, lon=104.0)] == [7790]                 # Sichuan: nothing for Beijing 1954


# ---- common-point route for a pair EPSG does not publish (SYNTHETIC truth, pipeline check only) -----------------
TRUTH = Helmert(-21.7, 38.4, 14.2, 0.35, -0.27, 0.62, 1.9, convention="position_vector")


def _xian_points(n, seed):
    rng = np.random.default_rng(seed)
    return [(30.2 + 1.0 * rng.random(), 116.6 + 0.8 * rng.random(), 20.0 + 100.0 * rng.random()) for _ in range(n)]


def test_xian_to_cgcs_common_point_flow(tmp_path):
    rng = np.random.default_rng(5)
    fit = _xian_points(16, 1)
    src = np.array([geodetic_to_geocentric(la, lo, h, "IAG75") for la, lo, h in fit])
    dst = np.array([TRUTH.apply(x) for x in src]) + rng.normal(0.0, 0.003, src.shape)  # 3 mm noise
    est = estimate_transformation(src, dst, model="7p", convention="position_vector", pivot="centroid")
    chk = np.array([geodetic_to_geocentric(la, lo, h, "IAG75") for la, lo, h in _xian_points(6, 2)])
    err = np.linalg.norm(est.helmert.apply(chk) - np.array([TRUTH.apply(x) for x in chk]), axis=1)
    assert err.max() < 0.008, err  # independent check points inside the common-point area (3 mm noise)
    # project in Xian 1980 / 3-degree GK CM 117E (EPSG:2384; ellipsoid IAG 1975 comes from the EPSG table) →
    # CGCS2000 / 3-degree GK CM 117E (EPSG:4548), no ellipsoid warning
    px, pc = tm_params("EPSG:2384"), tm_params("EPSG:4548")
    assert px["ellipsoid"] == "IAG75" and pc["ellipsoid"] == "CGCS2000"
    pts = []
    for i, (la, lo, h) in enumerate(_xian_points(5, 3)):
        e, n = tm_forward(la, lo, px)
        pts.append({"name": f"X{i}", "E": e, "N": n, "fixed": i == 0, "elevation_m": h, "metadata": {"zeta_m": 0.0}})
    path = tmp_path / "xian.sqlite"
    save_project(path, {"name": "xian", "crs": "EPSG:2384", "points": pts,
                        "observations": [{"kind": "distance", "id": "d1", "from": "X0", "to": "X1", "value_m": 1000.0}]})
    out = tmp_path / "cgcs.sqlite"
    res = transform_project(path, est.helmert, out_path=out, target_crs="EPSG:4548")
    assert not res.get("crs_warnings"), res.get("crs_warnings")
    new = {p["name"]: p for p in load_project(out)["points"]}
    for p in pts:
        la, lo = tm_inverse(p["E"], p["N"], px)
        truth_xyz = TRUTH.apply(geodetic_to_geocentric(la, lo, p["elevation_m"], "IAG75"))
        tla, tlo, _h = geocentric_to_geodetic(truth_xyz, "CGCS2000")
        te, tn = tm_forward(tla, tlo, pc)
        assert math.hypot(new[p["name"]]["E"] - te, new[p["name"]]["N"] - tn) < 0.015
    assert load_project(out)["crs"] == "EPSG:4548"


def test_cli_and_api(tmp_path):
    env = {"PYTHONPATH": str(ROOT / "src"), "PATH": "/usr/bin:/bin"}

    def run(*args):
        r = subprocess.run([sys.executable, "-m", "ctrlnet.cli", "crs", *args], capture_output=True, text=True, env=env, cwd=ROOT)
        return r.returncode, r.stdout, r.stderr
    rc, out, _ = run("status", "xian1980", "cgcs2000", "--format", "json")
    assert rc == 0 and json.loads(out)["status"] == "none"
    rc, out, _ = run("project", "4548", "--lat", "30.5", "--lon", "117.4", "--format", "json")
    d = json.loads(out)
    p = tm_params("EPSG:4548")
    assert rc == 0 and (d["E"], d["N"]) == pytest.approx(tm_forward(30.5, 117.4, p), abs=1e-9)
    rc, out, _ = run("list", "--datum", "xian1980", "--width", "6")
    assert rc == 0 and "22 个" in out and "EPSG:2338" in out
    assert run("info", "32650")[0] == 2 and run("project", "4548")[0] == 2
    # API
    from ctrlnet.webmap.app import create_app
    db = tmp_path / "p.sqlite"
    save_project(db, {"name": "p", "crs": "EPSG:2384", "points": [{"name": "A", "E": 500000.0, "N": 3400000.0}], "observations": []})
    with TestClient(create_app(db)) as client:
        j = client.get("/api/crs/china?datum=beijing1954&width=6").json()
        assert len(j["crs"]) == 22 and j["provenance"]["source"].startswith("EPSG Dataset v12.029")
        j = client.get("/api/crs/china/2384?lat=30.5&lon=117.4").json()
        assert j["crs"]["ellipsoid"] == "IAG 1975" and j["forward"]["lat"] == 30.5
        back = client.get(f"/api/crs/china/2384?east={j['forward']['E']}&north={j['forward']['N']}").json()["inverse"]
        assert (back["lat"], back["lon"]) == pytest.approx((30.5, 117.4), abs=1e-11)
        assert client.get("/api/crs/china/4610").json()["datum"] == "Xian 1980"
        assert client.get("/api/crs/china/32650").status_code == 404
        assert client.get("/api/crs/china?datum=nad83").status_code == 422
        assert client.get("/api/crs/transformation?source=xian1980&target=cgcs2000").json()["status"] == "none"
        assert len(client.get("/api/crs/transformation?source=beijing1954&target=wgs84").json()["operations"]) == 6
        assert client.get("/api/crs/transformation?source=a&target=b").status_code == 422
