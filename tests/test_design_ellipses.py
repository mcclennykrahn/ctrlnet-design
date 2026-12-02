"""A-priori (design / pre-analysis) error ellipses: σ0 = 1 with χ² factors, for planar, GNSS and hybrid designs.

On exact observations (+ an alternating ±0.1 mm so that σ̂0 > 0) the measured ellipses divided by σ̂0 must equal the
design ellipses (same geometry, same weights); the planar a-priori 95 % ellipse must equal the design result's
existing ``ellipse`` (precision.py, χ²(0.05;2))."""
import csv
import io
import json
import math
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from ctrlnet.ellipse_report import design_ellipses, design_sets
from ctrlnet.fieldio import export_design_ellipses
from ctrlnet.hybrid import adjust_hybrid, design_hybrid
from ctrlnet.measured import run_measured_adjustment
from ctrlnet.measured_networks import adjust_network_measured, design_gnss3d
from ctrlnet.reportgen import build_report
from ctrlnet.store import get_or_compute_result, save_project, snapshot
from mixed_fixtures import HYB_CRS, build, build_hybrid, hybrid_synthetic

REF = Path(__file__).resolve().parents[1] / "data" / "reference"
C2, C1, C3 = 2.447746830680816, 1.959963984540054, 2.795483482915108  # √χ²(0.05; 2 / 1 / 3)


def _compare(design, measured, s0, rtol, t_tol=1e-3):
    assert design["a_priori"] and not design["posterior"] and design["factor"] == pytest.approx(C2, abs=1e-12)
    D = {e["name"]: e for e in design["points"]}
    M = {e["name"]: e for e in measured["points"]}
    assert D.keys() == M.keys() and D
    for n, d in D.items():
        assert M[n]["a_mm"] / s0 == pytest.approx(d["a_mm"], rel=rtol)
        assert M[n]["b_mm"] / s0 == pytest.approx(d["b_mm"], rel=rtol)
        assert abs(((M[n]["t_deg"] - d["t_deg"]) + 90) % 180 - 90) < t_tol
        assert d["a_conf_mm"] == pytest.approx(C2 * d["a_mm"], rel=1e-12)
    DR = {(r["from"], r["to"]): r for r in design["relative"]}
    MR = {(r["from"], r["to"]): r for r in measured["relative"]}
    assert DR.keys() == MR.keys() and DR
    for k, d in DR.items():
        assert MR[k]["a_mm"] / s0 == pytest.approx(d["a_mm"], rel=rtol)
        assert d["a_conf_mm"] == pytest.approx(C2 * d["a_mm"], rel=1e-12)
    return D, M


def test_planar_design_equals_measured_over_sigma0(tmp_path):
    ref = json.loads((REF / "ghilani_section_14_5_ellipses.json").read_text())
    truth = {**ref["control"], **ref["approximate"]}
    pts = [{"name": k, "E": v[0], "N": v[1], "fixed": k in ref["control"]} for k, v in truth.items()]
    obs = []
    for i, (a, b, _d) in enumerate(ref["distances"]):
        d = math.hypot(truth[b][0] - truth[a][0], truth[b][1] - truth[a][1])
        obs.append({"id": f"{a}-{b}", "kind": "distance", "from": a, "to": b, "a_m": 0.01, "b_ppm": 0.0,
                    "value_m": d + (1e-4 if i % 2 else -1e-4)})
    db = tmp_path / "q.sqlite"
    save_project(db, {"id": "q", "name": "q", "points": pts, "observations": obs})
    des = get_or_compute_result(db, options={"confidence": 0.95})
    mea = run_measured_adjustment(db)
    assert mea["sigma0_hat"] > 0.001
    _compare(des["ellipses"], mea["ellipses"], mea["sigma0_hat"], 1e-7)
    for p in des["points"]:  # the existing design ellipse (precision.py) is the same 95 % χ² ellipse
        if p["fixed"]:
            continue
        e = next(e for e in des["ellipses"]["points"] if e["name"] == p["name"])
        assert e["a_conf_mm"] == pytest.approx(p["ellipse"]["a_m"] * 1000, rel=1e-9)
        assert e["b_conf_mm"] == pytest.approx(p["ellipse"]["b_m"] * 1000, rel=1e-9)


def test_gnss_design_equals_measured_over_sigma0():
    g = json.loads((REF / "ghilani_section_17_8_gps.json").read_text())
    X = {p["name"]: np.array([p["X"], p["Y"], p["Z"]]) for p in g["points"] if p.get("fixed")}
    X.update({n: np.array(v) for n, v in g["expected"]["XYZ"].items()})
    bl = []
    for i, b in enumerate(g["baselines"]):
        dv = X[b["to"]] - X[b["from"]] + (1e-4 if i % 2 else -1e-4)
        bl.append(dict(b, dX=float(dv[0]), dY=float(dv[1]), dZ=float(dv[2])))
    pts = [dict(p, X=float(X[p["name"]][0]), Y=float(X[p["name"]][1]), Z=float(X[p["name"]][2])) for p in g["points"]]
    m = adjust_network_measured(dict(g, points=pts, baselines=bl))
    ecef = [{"id": p["name"], "fixed": bool(p.get("fixed")), "X": p["X"], "Y": p["Y"], "Z": p["Z"]} for p in pts]
    d = design_gnss3d(ecef, bl)
    s0 = m["sigma0_hat"]
    D, M = _compare(d["ellipses"], m["ellipses"], s0, 1e-9)
    e = d["ellipses"]
    assert e["factor_1d"] == pytest.approx(C1, abs=1e-12) and e["factor_3d"] == pytest.approx(C3, abs=1e-12)
    for n in D:
        assert M[n]["sigma_U_mm"] / s0 == pytest.approx(D[n]["sigma_U_mm"], rel=1e-9)
        assert np.allclose(np.array(M[n]["axes3d_mm"]) / s0, D[n]["axes3d_mm"], rtol=1e-9)
    p = next(p for p in d["points"] if p["name"] == "C")
    assert p["ellipse95_a_mm"] == pytest.approx(D["C"]["a_conf_mm"])


def test_hybrid_design_equals_measured_over_sigma0():
    pts, rows = hybrid_synthetic(seed=7)  # noisy: σ̂0 > 0; the design is linearised at the approximate coordinates
    d = design_hybrid(pts, rows, crs=HYB_CRS, zeta="plane")
    m = adjust_hybrid(pts, rows, crs=HYB_CRS, zeta="plane")
    _compare(d["ellipses"], m["ellipses"], m["sigma0_hat"], 1e-3, t_tol=0.01)
    assert "ellipse_a_mm" not in d["points"][0]  # the design point rows keep their own 'ellipse' fields


def test_design_surfaces_gnss(tmp_path, capsys):
    from ctrlnet.cli import adjust_main
    from ctrlnet.webmap.app import create_app
    db = tmp_path / "g.sqlite"
    build("gnss", db)
    out = design_ellipses(db, tolerance="1mm+0ppm")
    sets = design_sets(get_or_compute_result(db, options={"confidence": 0.95}))
    assert out["mode"] == "design" and out["components"][0]["network_type"] == "gnss3d" and len(sets) == 1
    ell = out["components"][0]["ellipses"]
    assert ell["tolerance"]["failed"] and all(r["passed"] is False for r in ell["relative"])
    payload = snapshot(db)["payload"]
    rows = list(csv.DictReader(io.StringIO(export_design_ellipses(out, payload, "ellipse-csv")[0])))
    assert len(rows) == len(ell["points"]) + len(ell["relative"]) and rows[0]["network"] == "gnss3d"
    gj = json.loads(export_design_ellipses(out, payload, "geojson")[0])
    assert gj["ctrlnet"]["a_priori"] and sum(f["properties"]["kind"] == "error_ellipse" for f in gj["features"]) == 2 * len(ell["points"])
    dxf = export_design_ellipses(out, payload, "dxf")[0]
    assert "ELLIPSE_REL95" in dxf and dxf.count("\nPOLYLINE\n") == dxf.count("\nSEQEND\n") > 0
    f = tmp_path / "d.csv"
    assert adjust_main(["--project", str(db), "--format", "ellipse-csv", "--tolerance", "20mm+50ppm", "--out", str(f)]) in (0, None)
    got = list(csv.DictReader(io.StringIO(f.read_text(encoding="utf-8"))))
    assert {r["passed"] for r in got if r["type"] == "relative"} == {"1"}
    with TestClient(create_app(db, thesis_db=tmp_path / "t.sqlite")) as client:
        body = client.get("/api/design/ellipses", params={"tolerance": "1mm+0ppm"}).json()
        assert body["components"][0]["ellipses"]["factor"] == pytest.approx(C2)
        assert body["components"][0]["ellipses"]["tolerance"]["failed"]
        assert client.get("/api/design/ellipses", params={"tolerance": "x"}).status_code == 422
        r = client.get("/api/design/ellipses", params={"format": "geojson"})
        assert r.status_code == 200 and "design_ellipses_" in r.headers["content-disposition"]


def test_design_report_section(tmp_path):
    db = tmp_path / "h.sqlite"
    build_hybrid(db, seed=7)
    data = build_report(db, scenario="base", out_dir=tmp_path / "r", measured_model="hybrid", measured_zeta="plane",
                        measured_tolerance="20mm+50ppm")
    md = data["markdown"]
    i = md.index("先验误差椭圆与相对精度（设计，σ0 = 1）")
    sec = md[md.rindex("\n", 0, i) + 1:md.index("## 6.", i)]
    assert sec.startswith("### 5.") and "χ² 系数" in sec and "相对精度限差 20 mm + 50 ppm" in sec
    nets = [n for n, _e in data["design_ellipse_sets"]]
    assert "hybrid" in nets
    hyb = dict(data["design_ellipse_sets"])["hybrid"]
    for e in hyb["points"]:
        assert f"| {e['name']} | {e['a_mm']:.2f} / {e['b_mm']:.2f} | {e['t_deg']:.1f} |" in sec
    assert data["design_ellipse_figure"].name == "design_ellipses.svg" and "先验误差椭圆网图" in data["html"]


def test_cached_design_without_revision_is_recomputed(tmp_path):
    from ctrlnet.store import DESIGN_REVISION_GNSS as DESIGN_REVISION, connect
    db = tmp_path / "g.sqlite"
    build("gnss", db)
    res = get_or_compute_result(db, options={"confidence": 0.95})
    assert res["design_revision"] == DESIGN_REVISION
    old = dict(res)
    old.pop("design_revision")
    old["components"] = {k: {kk: vv for kk, vv in c.items() if kk != "ellipses"} for k, c in res["components"].items()}
    with connect(db) as conn:  # simulate a result cached by an older version
        conn.execute("UPDATE results SET result_json=?", (json.dumps(old),))
    again = get_or_compute_result(db, options={"confidence": 0.95})
    assert again["design_revision"] == DESIGN_REVISION and again["components"]["gnss3d"]["ellipses"]["points"]
    assert get_or_compute_result(db, compute=lambda _p: {"value": 1}, force=True)["value"] == 1
    assert get_or_compute_result(db)["value"] == 1  # custom (non-design) results are not treated as stale


def test_design_revision_is_per_scenario_kind(tmp_path):
    """GNSS scenarios (q-dimensional MDB in the design) are revision 4; others keep 3, so a committed demo sample stays fresh."""
    from ctrlnet.store import DESIGN_REVISION, DESIGN_REVISION_GNSS, connect, design_revision
    assert DESIGN_REVISION_GNSS == DESIGN_REVISION + 1
    g, p = tmp_path / "g.sqlite", tmp_path / "p.sqlite"
    build("gnss", g)
    build("leveling", p)
    rg = get_or_compute_result(g, options={"confidence": 0.95})
    rp = get_or_compute_result(p, options={"confidence": 0.95})
    assert rg["design_revision"] == DESIGN_REVISION_GNSS and rp["design_revision"] == DESIGN_REVISION
    assert rg["components"]["gnss3d"]["reliability"].get("joint_summary")
    # a GNSS result cached at revision 3 (before the joint design block) is recomputed; a planar one at 3 is kept
    old = json.loads(json.dumps(rg))
    old["design_revision"] = DESIGN_REVISION
    old["components"]["gnss3d"]["reliability"].pop("joint_summary", None)
    old["marker"] = "stale"
    with connect(g) as conn:
        conn.execute("UPDATE results SET result_json=?", (json.dumps(old),))
    again = get_or_compute_result(g, options={"confidence": 0.95})
    assert again["design_revision"] == DESIGN_REVISION_GNSS and "marker" not in again
    assert again["components"]["gnss3d"]["reliability"].get("joint_summary")
    kept = json.loads(json.dumps(rp))
    kept["marker"] = "kept"
    with connect(p) as conn:
        conn.execute("UPDATE results SET result_json=?", (json.dumps(kept),))
    assert get_or_compute_result(p, options={"confidence": 0.95}).get("marker") == "kept"
    assert design_revision({"scenario": {}, "observations": []}) == DESIGN_REVISION
