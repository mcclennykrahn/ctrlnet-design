"""Design (pre-analysis) of the combined system: ctrlnet.hybrid.design_hybrid and its store/API/CLI/report wiring."""
from math import sqrt
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ctrlnet.hybrid import HybridError, adjust_hybrid, design_hybrid, hybrid_inputs_from_payload
from ctrlnet.measured import MeasuredDataError, run_hybrid_design
from ctrlnet.measured_networks import design_gnss3d
from ctrlnet.reliability import LAMBDA0_DEFAULT
from ctrlnet.store import get_or_compute_result, snapshot

from mixed_fixtures import HYB_CRS, build, build_hybrid, hybrid_synthetic
from test_hybrid import _gps_17_8_utm

VALUE_KEYS = ("value_m", "value_deg", "value_rad", "dX", "dY", "dZ")


def _bare(rows):
    return [{k: v for k, v in r.items() if k not in VALUE_KEYS} for r in rows]


def test_design_needs_no_values_and_equals_measured_prior_on_exact_data():
    pts, rows = hybrid_synthetic()
    d = design_hybrid(pts, _bare(rows), crs=HYB_CRS, zeta="plane")
    m = adjust_hybrid(pts, rows, crs=HYB_CRS, zeta="plane")
    s = d["summary"]
    assert s["dof"] == m["dof"] == 19 and s["trace_r"] == pytest.approx(19, abs=1e-5)
    dp = {p["name"]: p for p in d["points"]}
    for p in m["points"]:
        for a, b in (("sigma_E_mm", "sigma_E_mm_prior"), ("sigma_N_mm", "sigma_N_mm_prior"),
                     ("sigma_H_mm", "sigma_H_mm_prior")):
            if b in p:
                assert dp[p["name"]][a] == pytest.approx(p[b], abs=1e-5)
    for o, q in zip(d["observations"], m["observations"]):
        rr = q["redundancy"] if isinstance(q["redundancy"], list) else [q["redundancy"]]
        assert (o.get("r_xyz") or [o["r_i"]]) == pytest.approx(rr, abs=1e-6)
    for z, zm in zip(d["zeta"], m["zeta"]):
        assert z["sigma"] == pytest.approx(zm["sigma"] / m["sigma0_hat"], rel=1e-6)
    # numbers quoted in docs/hybrid_adjustment.md
    assert round(s["max_mp_mm"], 2) == 7.43 and round(s["max_sigma_H_mm"], 2) == 2.65 and round(s["min_r_i"], 3) == 0.202


def test_mdb_formula_for_uncorrelated_rows():
    pts, rows = hybrid_synthetic()
    d = design_hybrid(pts, rows, crs=HYB_CRS, zeta="plane")
    for o in d["observations"]:
        if o["kind"] != "gnss3d" and o["r_i"] < 0.999:  # L23 between two fixed benchmarks: r = 1
            assert o["mdb"] == pytest.approx(o["sigma"] * sqrt(LAMBDA0_DEFAULT / o["r_i"]), rel=1e-6)
    by = {o["id"]: o for o in d["observations"]}
    assert by["L46"]["mdb"] == pytest.approx(by["L65"]["mdb"], rel=1e-9)  # series runs: same MDB


@pytest.mark.parametrize("kind", ["leveling", "mixed"])
def test_uncoupled_projects_equal_per_type_designs(tmp_path, kind):
    db = tmp_path / f"{kind}.sqlite"
    build(kind, db)
    pts, rows, crs = hybrid_inputs_from_payload(snapshot(db, "base")["payload"])
    d = design_hybrid(pts, rows, crs=crs)
    des = get_or_compute_result(db, "base", options={"confidence": 0.95})
    lev = des["components"]["leveling"]
    dp, do = {p["name"]: p for p in d["points"]}, {o["id"]: o for o in d["observations"]}
    for p in lev["points"]:
        if "sigma_H_mm" in p:
            assert dp[p["name"]]["sigma_H_mm"] == pytest.approx(p["sigma_H_mm"], abs=1e-6)
    for o in lev["observations"]:
        assert do[o["id"]]["r_i"] == pytest.approx(o["r_i"], abs=1e-12)
        if o["mdb"] is not None:
            assert do[o["id"]]["mdb"] == pytest.approx(o["mdb"], rel=1e-9)
    if kind == "mixed":
        for p in des["points"]:
            if not p.get("fixed"):
                assert dp[p["name"]]["sigma_E_mm"] == pytest.approx(p["sigma_E_mm"], abs=1e-9)
                assert dp[p["name"]]["sigma_N_mm"] == pytest.approx(p["sigma_N_mm"], abs=1e-9)
        for o in des["observations"]:
            if o["kind"] not in ("leveling", "gnss3d"):
                assert do[o["id"]]["r_i"] == pytest.approx(o["r_i"], abs=1e-12)
                if o["mdb"] is None:  # no redundancy: undetectable in both engines
                    assert do[o["id"]]["mdb"] is None or do[o["id"]]["r_i"] < 1e-6
                else:
                    assert do[o["id"]]["mdb"] == pytest.approx(o["mdb"], rel=1e-9)


def test_gnss_17_8_design_equals_ecef_design():
    _g, pts, obs = _gps_17_8_utm()
    d = design_hybrid(pts, _bare(obs), crs="EPSG:32616")
    ecef = [{"id": p["name"], "X": p["ecef"][0], "Y": p["ecef"][1], "Z": p["ecef"][2], "fixed": p["fixed_3d"]} for p in pts]
    ref = design_gnss3d(ecef, [dict(o) for o in obs])
    go = {o["id"]: o for o in ref["observations"]}
    assert d["summary"]["dof"] == ref["dof"] == 27 and round(d["summary"]["min_r_i"], 3) == 0.446
    for o in d["observations"]:
        assert o["r_xyz"] == pytest.approx(go[o["id"]]["r_xyz"], abs=1e-12)
        assert o["mdb_xyz"] == pytest.approx(go[o["id"]]["mdb_xyz"], rel=1e-9)
    gp = {p["name"]: p for p in ref["points"]}
    for p in d["points"]:
        if "sigma_h_mm" in p:  # grid h vs local U: same up to the tiny TM tilt
            assert p["sigma_h_mm"] == pytest.approx(gp[p["name"]]["sigma_ENU_mm"][2], abs=0.001)


def test_design_errors_and_store_api_cli_report(tmp_path, capsys):
    from ctrlnet.cli import adjust_main
    from ctrlnet.reportgen import build_report
    from ctrlnet.webmap.app import create_app
    pts, rows = hybrid_synthetic()
    with pytest.raises(HybridError, match="秩亏"):
        design_hybrid(pts, [r for r in rows if r["kind"] in ("distance", "angle")], crs=HYB_CRS)
    db = tmp_path / "hyb.sqlite"
    build_hybrid(db, seed=7)
    r = run_hybrid_design(db, "base", zeta="plane")
    assert r["summary"]["dof"] == 19 and run_hybrid_design(db, "base", zeta="plane") == r  # cached, identical
    with pytest.raises(MeasuredDataError, match="zeta_m"):
        run_hybrid_design(db, "base", zeta="given")
    with TestClient(create_app(db, thesis_db=tmp_path / "t.sqlite")) as client:
        body = client.get("/api/design/hybrid", params={"zeta": "plane"}).json()
        assert body["summary"]["min_r_i"] == pytest.approx(r["summary"]["min_r_i"])
        assert "联合设计：观测可靠性" in client.get("/api/design/hybrid", params={"zeta": "plane", "format": "md"}).text
        assert client.get("/api/design/hybrid", params={"zeta": "given"}).status_code == 422
    out = tmp_path / "d.md"
    assert adjust_main(["--project", str(db), "--model", "hybrid", "--zeta", "plane", "--format", "md",
                        "--out", str(out)]) in (0, None)
    assert "最小 r_i：0.202" in out.read_text(encoding="utf-8")
    md = build_report(db, out_dir=tmp_path / "r", measured_model="hybrid", measured_zeta="plane")["markdown"]
    sec5 = md[md.index("## 5."):md.index("## 6.")]
    assert "联合设计精度" in sec5 and "| L46 P4-P6 | leveling |" in sec5
