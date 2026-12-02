"""Product reliability: r_i, MDB, external influence; Baarda δ0; measured / design / hybrid."""
from __future__ import annotations

import json
from math import sqrt
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from ctrlnet.hybrid import adjust_hybrid, design_hybrid, hybrid_design_markdown, hybrid_report_markdown
from ctrlnet.measured import adjust_measured_payload, measured_report_markdown
from ctrlnet.measured_networks import design_gnss3d, design_leveling
from ctrlnet.reliability import (
    BAARDA_ALPHA0,
    BAARDA_DELTA0_PUBLISHED,
    BAARDA_LAMBDA0_PUBLISHED,
    BAARDA_POWER,
    LAMBDA0_DEFAULT,
    analyze_reliability,
    delta0,
    noncentrality,
    reliability_of_system,
    resolve_noncentrality,
    validate_reliability_levels,
    measured_reliability_levels,
    reliability_cache_fields,
)
from ctrlnet.webmap.app import create_app
from mixed_fixtures import HYB_CRS, build, build_hybrid, hybrid_synthetic
from test_textbook_ghilani import _payload

ROOT = Path(__file__).resolve().parents[1]
GH16 = json.loads((ROOT / "data" / "reference" / "ghilani_example_16_2.json").read_text())


def test_baarda_delta0_matches_published_table():
    """Baarda 1968: α0=0.001 (two-sided), power=0.80 → conventional rounded δ0=4.13, λ0=17.075."""
    d0 = delta0(BAARDA_ALPHA0, BAARDA_POWER)
    lam = noncentrality(BAARDA_ALPHA0, BAARDA_POWER)
    assert d0 == pytest.approx(BAARDA_DELTA0_PUBLISHED, abs=0.005)
    assert lam == pytest.approx(BAARDA_LAMBDA0_PUBLISHED, abs=0.001)
    assert lam == pytest.approx(d0 ** 2, rel=1e-15)
    # design default is unchanged
    a, p, d_des, l_des = resolve_noncentrality(0.05, 0.80)
    assert l_des == LAMBDA0_DEFAULT == pytest.approx(7.849)
    assert d_des == pytest.approx(sqrt(7.849))


def test_ghilani_16_2_measured_reliability_matches_baarda_formula():
    result = adjust_measured_payload(_payload(GH16))
    rel = result["reliability"]
    assert rel["convention"] == "baarda-1968"
    assert rel["alpha"] == 0.001 and rel["power"] == 0.80
    assert rel["delta0"] == pytest.approx(delta0(0.001, 0.80), rel=1e-12)
    # QTR is removed by snooping: no final-system MDB
    qtr = next(o for o in result["observations"] if o["id"] == "QTR")
    assert qtr["status"] == "removed" and qtr.get("mdb") is None and qtr.get("r_i") is None
    qr = next(o for o in result["observations"] if o["id"] == "QR")
    assert qr["r_i"] == pytest.approx(qr["redundancy"], rel=1e-12)
    assert qr["r_i"] > 0.5
    # uncorrelated: MDB = σ · δ0 / √r_i  (σ and MDB displayed in the network unit × 1000)
    # recompute from the residual covariance of the final system via reliability_of_system identity
    assert qr["mdb"] == pytest.approx(qr["sigma"] * rel["delta0"] / sqrt(qr["r_i"]), rel=1e-6)
    assert qr["external_point"] and qr["external_max_norm_mm"] > 0
    # scaling: the same geometry at α=0.05 shrinks MDB by √(7.849/17.075)
    from ctrlnet.measured import build_measured_dataset
    from ctrlnet.robust import data_snooping
    ds = build_measured_dataset(_payload(GH16))
    final = data_snooping(ds).final_estimate
    kinds = [ds.records[int(final.row_record_indices[i])].kind for i in range(final.n_rows)]
    rel05 = reliability_of_system(final.A, final.Ql, final.Cx, labels=list(final.row_labels),
                                  kinds=kinds, param_names=list(final.parameter_names), alpha=0.05, power=0.80)
    by = {o["id"]: o for o in rel["observations"]}
    ratio = sqrt(rel["lambda0"] / rel05["lambda0"])
    for o in rel05["observations"]:
        if o["mdb"] is None:
            continue
        assert by[o["id"]]["mdb"] / o["mdb"] == pytest.approx(ratio, rel=1e-9)
    md = measured_report_markdown(result)
    assert "可靠性（r_i / MDB / 外部）" in md and "Baarda 1968" in md and "QR" in md



def test_section13_mdb_scales_from_design_default_to_baarda():
    """Existing design numbers (α=0.05) are unchanged; Baarda α0 scales MDB by √(λ0 ratio)."""
    from test_section13 import section13_base
    scn = section13_base()
    rel05 = analyze_reliability(scn, alpha=0.05, power=0.80)
    rel001 = analyze_reliability(scn, alpha=0.001, power=0.80)
    assert rel05.lambda0_value == pytest.approx(7.849)
    ratio = sqrt(rel001.lambda0_value / rel05.lambda0_value)
    for a, b in zip(rel05.records, rel001.records):
        assert a.r_i == pytest.approx(b.r_i, rel=1e-12)
        if np.isfinite(a.mdb) and np.isfinite(b.mdb):
            assert b.mdb / a.mdb == pytest.approx(ratio, rel=1e-9)
            assert b.external_max / a.external_max == pytest.approx(ratio, rel=1e-9)


def test_hybrid_and_separate_design_include_external(tmp_path):
    pts, rows = hybrid_synthetic(seed=7)
    des = design_hybrid(pts, rows, crs=HYB_CRS, zeta="plane")
    assert des["lambda0"] == pytest.approx(7.849)
    assert des["delta0"] == pytest.approx(sqrt(7.849))
    assert des["reliability"]["convention"] == "design-0.05"
    assert des["summary"]["max_external_mm"] > 0
    l46 = next(o for o in des["observations"] if o["id"] == "L46")
    assert l46["mdb"] is not None and l46["external_point"] and l46["external_max_norm_mm"] > 0
    md = "\n".join(hybrid_design_markdown(des))
    assert "外部最大影响/mm" in md and "δ0=" in md
    # measured hybrid uses the Baarda pair
    meas = adjust_hybrid(pts, rows, crs=HYB_CRS, zeta="plane")
    assert meas["reliability"]["convention"] == "baarda-1968"
    assert "可靠性（r_i / MDB / 外部）" in hybrid_report_markdown(meas)
    # stand-alone levelling / GNSS design also carries external (design λ0)
    dlev = design_leveling(
        [{"id": "A", "H": 100, "fixed": True}, {"id": "B", "fixed": False}, {"id": "C", "fixed": False}],
        [{"id": "AB", "from": "A", "to": "B", "sigma_mm": 2},
         {"id": "BC", "from": "B", "to": "C", "sigma_mm": 2},
         {"id": "AC", "from": "A", "to": "C", "sigma_mm": 3}],
    )
    assert dlev["reliability"]["convention"] == "design-0.05"
    assert dlev["delta0"] == pytest.approx(sqrt(7.849))
    ab = next(o for o in dlev["observations"] if o["id"] == "AB")
    assert ab["mdb"] and ab["external_point"] and ab["external_max_norm_mm"] > 0
    g = json.loads((ROOT / "data" / "reference" / "ghilani_section_17_8_gps.json").read_text())
    X = {p["name"]: [p["X"], p["Y"], p["Z"]] for p in g["points"] if p.get("fixed") and "X" in p}
    X.update({n: list(v) for n, v in g["expected"]["XYZ"].items()})
    # some textbook points only have lat/lon/h or expected XYZ
    ecef = []
    for p in g["points"]:
        xyz = X.get(p["name"])
        row = {"id": p["name"], "fixed": bool(p.get("fixed"))}
        if xyz is not None:
            row.update(X=xyz[0], Y=xyz[1], Z=xyz[2])
        else:
            row.update({k: p[k] for k in ("X", "Y", "Z", "lat", "lon", "h") if k in p})
        ecef.append(row)
    dgnss = design_gnss3d(ecef, g["baselines"])
    assert dgnss["reliability"]["convention"] == "design-0.05"
    one = next(o for o in dgnss["observations"] if o.get("mdb") is not None)
    assert one["external_point"] and one["external_max_norm_mm"] > 0


def test_store_api_and_page_show_reliability(tmp_path):
    db = tmp_path / "h.sqlite"
    build_hybrid(db, seed=7, blunder=("L34", 0.030))
    with TestClient(create_app(db, thesis_db=tmp_path / "t.sqlite")) as client:
        meas = client.get("/api/adjust/measured", params={"scenario": "base", "model": "hybrid", "zeta": "plane"}).json()
        assert meas["reliability"]["convention"] == "baarda-1968"
        kept = next(o for o in meas["observations"] if o["id"] != "L34" and o["kind"] == "leveling")
        assert kept.get("mdb") and kept.get("external_point")
        des = client.get("/api/design/hybrid", params={"scenario": "base", "zeta": "plane"}).json()
        assert des["reliability"]["convention"] == "design-0.05"
        assert des["summary"]["max_external_mm"] > 0
        page = client.get("/").text
        assert "外部/mm" in page
        js = client.get("/static/app.js").text
        assert "external_max_norm_mm" in js and "Baarda 1968" in js
        md = client.get("/api/adjust/measured", params={"scenario": "base", "model": "hybrid",
                                                         "zeta": "plane", "format": "md"}).text
        assert "可靠性（r_i / MDB / 外部）" in md


def test_validate_reliability_levels_rejects_out_of_range():
    assert measured_reliability_levels(None, None) == (0.001, 0.80)
    assert reliability_cache_fields(None, None) == {}
    assert reliability_cache_fields(0.001, 0.80) == {}
    assert reliability_cache_fields(0.05, 0.80) == {"reliability_alpha": 0.05}
    assert reliability_cache_fields(0.001, 0.90) == {"reliability_power": 0.90}
    for bad in ((0.0, 0.80), (0.5, 0.80), (-0.001, 0.80), (0.001, 0.49), (0.001, 1.0), (0.001, 0.0)):
        with pytest.raises(ValueError, match="可靠性"):
            validate_reliability_levels(*bad)


def test_measured_custom_alpha_scales_mdb_and_defaults_stay_baarda():
    default = adjust_measured_payload(_payload(GH16))
    rel0 = default["reliability"]
    assert rel0["convention"] == "baarda-1968"
    assert rel0["alpha"] == 0.001 and rel0["power"] == 0.80
    custom = adjust_measured_payload(_payload(GH16), reliability_alpha=0.05, reliability_power=0.80)
    rel1 = custom["reliability"]
    assert rel1["convention"] == "design-0.05"
    assert rel1["lambda0"] == pytest.approx(LAMBDA0_DEFAULT)
    ratio = sqrt(rel1["lambda0"] / rel0["lambda0"])
    by0 = {o["id"]: o for o in rel0["observations"]}
    for o in rel1["observations"]:
        if o["mdb"] is None:
            continue
        assert o["mdb"] / by0[o["id"]]["mdb"] == pytest.approx(ratio, rel=1e-9)
        assert o["r_i"] == pytest.approx(by0[o["id"]]["r_i"], rel=1e-12)
    # least-squares / snooping numbers do not move
    assert custom["sigma0_hat"] == pytest.approx(default["sigma0_hat"], rel=1e-15)
    assert custom["snooping"]["removed"] == default["snooping"]["removed"]
    other = adjust_measured_payload(_payload(GH16), reliability_alpha=0.01, reliability_power=0.90)
    assert other["reliability"]["convention"] == "custom"
    assert "用户设定的 α0 / 功效" in measured_report_markdown(other)
    from ctrlnet.measured import MeasuredDataError
    with pytest.raises(MeasuredDataError, match="可靠性"):
        adjust_measured_payload(_payload(GH16), reliability_alpha=0.5)


def test_run_measured_cache_keeps_default_and_varies_custom(tmp_path):
    from ctrlnet.measured import run_measured_adjustment
    db = tmp_path / "l.sqlite"
    build("leveling", db)
    a = run_measured_adjustment(db)
    b = run_measured_adjustment(db, reliability_alpha=0.05, reliability_power=0.80)
    c = run_measured_adjustment(db)
    assert a["reliability"]["convention"] == "baarda-1968"
    assert c["reliability"]["lambda0"] == pytest.approx(a["reliability"]["lambda0"])
    assert b["reliability"]["lambda0"] == pytest.approx(LAMBDA0_DEFAULT)
    assert abs(b["reliability"]["max_mdb"] - a["reliability"]["max_mdb"]) > 1e-9


def test_api_accepts_reliability_levels_and_rejects_invalid(tmp_path):
    db = tmp_path / "h.sqlite"
    build_hybrid(db, seed=7, blunder=("L34", 0.030))
    with TestClient(create_app(db, thesis_db=tmp_path / "t.sqlite")) as client:
        default = client.get("/api/adjust/measured", params={"scenario": "base", "model": "hybrid", "zeta": "plane"}).json()
        custom = client.get("/api/adjust/measured", params={"scenario": "base", "model": "hybrid", "zeta": "plane",
                                                            "reliability_alpha": 0.05, "reliability_power": 0.80}).json()
        assert default["reliability"]["convention"] == "baarda-1968"
        assert custom["reliability"]["convention"] == "design-0.05"
        ratio = sqrt(custom["reliability"]["lambda0"] / default["reliability"]["lambda0"])
        d = next(o for o in default["observations"] if o.get("mdb") and o["kind"] == "leveling")
        c = next(o for o in custom["observations"] if o["id"] == d["id"])
        assert c["mdb"] / d["mdb"] == pytest.approx(ratio, rel=1e-9)
        page = client.get("/").text
        assert "measured-reliab-alpha" in page and "measured-reliab-power" in page
        bad = client.get("/api/adjust/measured", params={"scenario": "base", "reliability_alpha": 0.5})
        assert bad.status_code == 422
        # design API is unaffected by the measured query params (it has none)
        des = client.get("/api/design/hybrid", params={"scenario": "base", "zeta": "plane"}).json()
        assert des["reliability"]["convention"] == "design-0.05"
        assert des["lambda0"] == pytest.approx(7.849)
