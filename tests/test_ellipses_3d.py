"""GNSS / hybrid error ellipses (local ENU or grid E/N + vertical σ + 3-D ellipsoid) and the relative tolerance check.

The book's §17.8 GNSS example publishes Sx/Sy/Sz only (no ENU ellipses), so the ellipses are checked by invariants of
the published covariance solution: the ECEF→ENU rotation preserves the trace, the squared ellipsoid axes sum to it,
a baseline from a fixed station has the free station's ellipse, and the combined (hybrid) adjustment of the same
network on the UTM grid gives the same sizes (up to the grid / height scale) and the same vertical σ.  Factors are
checked against Ghilani & Wolf (2006) Table 19.4 (1.96 / 2.45 / 2.80 for 1 / 2 / 3 dimensions at 95 %)."""
import csv
import io
import json

import numpy as np
import pytest
from fastapi.testclient import TestClient

from ctrlnet.ellipses import (apply_result_tolerance, confidence_factor, confidence_factor_k, parse_tolerance)
from ctrlnet.fieldio import export_measured
from ctrlnet.hybrid import adjust_hybrid
from ctrlnet.measured import measured_report_markdown, run_measured_adjustment
from ctrlnet.measured_networks import adjust_network_measured
from ctrlnet.store import snapshot
from mixed_fixtures import _load, build, build_hybrid
from test_hybrid import _gps_17_8_utm


@pytest.fixture(scope="module")
def gps_result():
    return adjust_network_measured(_load("ghilani_section_17_8_gps.json"))


def test_factors_match_table_19_4():
    assert [round(confidence_factor_k(0.95, 0, False, k)[0], 2) for k in (1, 2, 3)] == [1.96, 2.45, 2.80]
    for dof in (3, 10, 27):  # k = 2 via scipy equals the closed form used for planar ellipses
        assert confidence_factor_k(0.95, dof, True, 2)[0] == pytest.approx(confidence_factor(0.95, dof, True)[0], rel=1e-9)


def test_gnss_17_8_enu_ellipses_invariants(gps_result):
    r = gps_result
    E = r["ellipses"]
    assert E["dof"] == 27 and E["posterior"] and E["factor"] == pytest.approx(2.5900, abs=1e-4)
    by = {e["name"]: e for e in E["points"]}
    free = [p for p in r["points"] if not p["fixed"]]
    assert sorted(by) == sorted(p["name"] for p in free)
    for p in free:
        e = by[p["name"]]
        tr_xyz = float(np.sum(np.square(p["sigma_XYZ_mm"])))
        assert e["cov_EE_mm2"] + e["cov_NN_mm2"] + e["sigma_U_mm"] ** 2 == pytest.approx(tr_xyz, rel=1e-12)
        assert float(np.sum(np.square(e["axes3d_mm"]))) == pytest.approx(tr_xyz, rel=1e-12)
        assert e["a_mm"] ** 2 + e["b_mm"] ** 2 == pytest.approx(e["cov_EE_mm2"] + e["cov_NN_mm2"], rel=1e-12)
        assert e["sigma_U_mm"] == pytest.approx(p["sigma_ENU_mm"][2], rel=1e-12)
        assert e["U_conf_mm"] / e["sigma_U_mm"] == pytest.approx(E["factor_1d"])
        assert p["ellipse95_a_mm"] == pytest.approx(e["a_mm"] * E["factor"])
    rel = {(x["from"], x["to"]): x for x in E["relative"]}
    assert len(rel) == 11
    ac = rel[("A", "C")]  # A is fixed: relative ellipse = C's point ellipse (rotated at A, ~0.1° away)
    assert ac["a_mm"] == pytest.approx(by["C"]["a_mm"], rel=1e-3) and ac["distance_m"] > 1000


def test_hybrid_utm_matches_gnss(gps_result):
    g, pts, obs = _gps_17_8_utm()
    h = adjust_hybrid(pts, obs, crs="EPSG:32616")
    H = {e["name"]: e for e in h["ellipses"]["points"]}
    G = {e["name"]: e for e in gps_result["ellipses"]["points"]}
    assert set(H) == set(G) and len(h["ellipses"]["relative"]) == 11
    dts = []
    for n in G:
        assert H[n]["sigma_U_mm"] == pytest.approx(G[n]["sigma_U_mm"], rel=1e-6)
        assert H[n]["a_mm"] / G[n]["a_mm"] == pytest.approx(1.0, abs=4e-4)  # grid × height scale
        assert H[n]["axes3d_mm"][0] == pytest.approx(G[n]["axes3d_mm"][0], abs=2e-3)
        dts.append(G[n]["t_deg"] - H[n]["t_deg"])
    assert all(-2.2 < d < -1.9 for d in dts)  # meridian convergence at ~89.9 W in UTM 16 (PROJ: -1.96 … -2.10°)


def test_parse_tolerance():
    assert parse_tolerance("20mm+50ppm") == (20.0, 50.0)
    assert parse_tolerance("0.02m + 50ppm") == (20.0, 50.0)
    assert parse_tolerance("20+50") == (20.0, 50.0)
    assert parse_tolerance("") is None
    for bad in ("abc", "1+2+3", "0+0"):
        with pytest.raises(ValueError):
            parse_tolerance(bad)


def test_gnss_project_exports_and_tolerance(tmp_path, capsys):
    from ctrlnet.cli import adjust_main
    from ctrlnet.webmap.app import create_app
    db = tmp_path / "g.sqlite"
    build("gnss", db)
    res = run_measured_adjustment(db)
    comp_ell = (res.get("ellipses") or {})
    assert comp_ell.get("points"), "GNSS result carries ellipses"
    payload = snapshot(db)["payload"]
    rows = list(csv.DictReader(io.StringIO(export_measured(res, payload, "ellipse-csv")[0])))
    assert rows and all(r["network"] == "gnss3d" for r in rows) and all(r["sigma_U_mm"] for r in rows)
    assert len(rows[0]["axes3d_mm"].split(";")) == 3
    gj = json.loads(export_measured(res, payload, "geojson")[0])
    assert sum(f["properties"]["kind"] == "error_ellipse" for f in gj["features"]) == 2 * len(comp_ell["points"])
    dxf = export_measured(res, payload, "dxf")[0]
    assert dxf.count("\nPOLYLINE\n") == dxf.count("\nSEQEND\n") == 2 * len(comp_ell["points"]) + len(comp_ell["relative"])
    tight = apply_result_tolerance(res, "1mm+0.1ppm")
    assert "tolerance" not in (res.get("ellipses") or {})  # original untouched
    t = [c["ellipses"] for c in tight.get("components") or [] if c.get("ellipses")] or [tight["ellipses"]]
    assert t[0]["tolerance"]["failed"] and "超限" in measured_report_markdown(tight)
    loose = apply_result_tolerance(res, "20mm+50ppm")
    assert "全部通过" in measured_report_markdown(loose)
    out = tmp_path / "e.csv"
    assert adjust_main(["--project", str(db), "--measured", "--format", "ellipse-csv", "--tolerance", "20mm+50ppm",
                        "--out", str(out)]) in (0, None)
    got = list(csv.DictReader(io.StringIO(out.read_text(encoding="utf-8"))))
    assert {r["passed"] for r in got if r["type"] == "relative"} == {"1"}
    with pytest.raises(SystemExit):
        adjust_main(["--project", str(db), "--measured", "--tolerance", "lots"])
    with TestClient(create_app(db, thesis_db=tmp_path / "t.sqlite")) as client:
        body = client.get("/api/adjust/measured", params={"tolerance": "1mm+0.1ppm"}).json()
        sets = [c["ellipses"] for c in body.get("components") or [] if c.get("ellipses")] or [body["ellipses"]]
        assert sets[0]["tolerance"]["c_mm"] == 1.0 and sets[0]["tolerance"]["failed"]
        assert client.get("/api/adjust/measured", params={"tolerance": "x"}).status_code == 422


def test_hybrid_project_exports(tmp_path):
    db = tmp_path / "h.sqlite"
    build_hybrid(db, seed=7)
    res = run_measured_adjustment(db, "base", model="hybrid", zeta="plane")
    ell = res["ellipses"]
    assert ell["points"] and ell["relative"] and ell["axes"].startswith("grid")
    payload = snapshot(db, "base")["payload"]
    rows = list(csv.DictReader(io.StringIO(export_measured(res, payload, "ellipse-csv")[0])))
    assert len(rows) == len(ell["points"]) + len(ell["relative"]) and rows[0]["network"] == "hybrid"
    pts_csv = export_measured(res, payload, "csv")[0].splitlines()[0]
    assert "ellipse95_a_mm" in pts_csv and "h95_mm" in pts_csv
    gj = json.loads(export_measured(res, payload, "geojson")[0])
    assert sum(f["properties"]["kind"] == "error_ellipse" for f in gj["features"]) == 2 * len(ell["points"])
    assert gj["ctrlnet"]["error_ellipses"]["factor_3d"] > gj["ctrlnet"]["error_ellipses"]["factor"]
    dxf = export_measured(res, payload, "dxf")[0]
    assert "ELLIPSE_REL95" in dxf and dxf.count("\nPOLYLINE\n") == dxf.count("\nSEQEND\n")
