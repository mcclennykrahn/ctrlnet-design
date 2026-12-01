"""User-selected error-ellipse confidence level (90 / 95 / 99 %, default 95) for measured and design ellipses.

Factors are checked against the published NIST/SEMATECH e-Handbook F and χ² critical-value tables
(``data/reference/nist_f_chi2_critical_values.json``, 3 decimals; NIST's last digit is not always
rounded to nearest, e.g. F(0.01; 2, 3) = 30.81652 is printed 30.816, so F is compared within 1e-3): measured (a posteriori) c_k = √(k·F(α; k, dof)),
design (a priori, σ0 = 1) c_k = √χ²(α; k)."""
import csv
import io
import json
import math
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ctrlnet.ellipse_report import design_ellipses
from ctrlnet.ellipses import (apply_result_ellipse_options, conf_pct, confidence_factor, confidence_factor_k,
                              parse_confidence)
from ctrlnet.fieldio import export_design_ellipses, export_measured
from ctrlnet.measured import run_measured_adjustment
from ctrlnet.measured_networks import adjust_network_measured
from ctrlnet.store import get_or_compute_result, snapshot
from mixed_fixtures import _load, build, build_hybrid

NIST = json.loads((Path(__file__).resolve().parents[1] / "data" / "reference" / "nist_f_chi2_critical_values.json")
                  .read_text(encoding="utf-8"))


def test_parse_confidence():
    assert parse_confidence(None) == parse_confidence("") == 0.95
    assert parse_confidence("99") == parse_confidence("99%") == parse_confidence(0.99) == 0.99
    assert parse_confidence("90") == 0.9 and conf_pct(0.9) == "90" and conf_pct(0.999) == "99.9"
    for bad in ("abc", "120", "0.3", "-5"):
        with pytest.raises(ValueError):
            parse_confidence(bad)


@pytest.mark.parametrize("alpha", ["0.10", "0.05", "0.01"])
def test_posterior_factors_match_nist_f_table(alpha):
    conf = 1.0 - float(alpha)
    for nu2, vals in NIST["F_upper"]["values"][alpha].items():
        for k, f_tab in zip((1, 2, 3), vals):
            c, _m = confidence_factor_k(conf, int(nu2), True, k)
            assert c * c / k == pytest.approx(f_tab, abs=1.0e-3), (alpha, nu2, k)  # table: 3 decimals, last digit ±1
        c2, _m = confidence_factor(conf, int(nu2), True)  # closed form used for planar ellipses
        assert c2 * c2 / 2 == pytest.approx(vals[1], abs=1.0e-3)


@pytest.mark.parametrize("conf", ["0.90", "0.95", "0.99"])
def test_a_priori_factors_match_nist_chi2_table(conf):
    for k in ("1", "2", "3"):
        c, _m = confidence_factor_k(float(conf), 0, False, int(k))
        assert c * c == pytest.approx(NIST["chi2"]["values"][k][conf], abs=5.01e-4)
    c2, _m = confidence_factor(float(conf), 0, False)
    assert c2 * c2 == pytest.approx(NIST["chi2"]["values"]["2"][conf], abs=5.01e-4)


@pytest.fixture(scope="module")
def gps():
    return adjust_network_measured(_load("ghilani_section_17_8_gps.json"))


def test_ghilani_17_8_levels(gps):
    """Ghilani & Wolf §17.8 (dof 27): 95 % factor 2.5900 (book); 90 / 99 % from the same F rule vs NIST F(α; 2, 27)."""
    base = gps["ellipses"]
    assert base["dof"] == 27 and base["confidence"] == 0.95 and base["factor"] == pytest.approx(2.5900, abs=1e-4)
    for conf, alpha in ((0.90, "0.10"), (0.99, "0.01")):
        out = apply_result_ellipse_options(gps, conf)
        e = out["ellipses"]
        f2 = NIST["F_upper"]["values"][alpha]["27"][1]
        assert e["confidence"] == conf and e["factor"] == pytest.approx(math.sqrt(2 * f2), abs=2e-4)
        assert e["method"] == f"sqrt(2F({1 - conf:g};2,27))"
        for r, r0 in zip(e["points"] + e["relative"], base["points"] + base["relative"]):
            assert r["a_mm"] == r0["a_mm"] and r["a_conf_mm"] == pytest.approx(r0["a_mm"] * e["factor"], rel=1e-12)
            assert r["U_conf_mm"] == pytest.approx(r0["sigma_U_mm"] * e["factor_1d"], rel=1e-12)
            assert r["axes3d_conf_mm"][0] == pytest.approx(r0["axes3d_mm"][0] * e["factor_3d"], rel=1e-12)
        pct = conf_pct(conf)
        p = next(p for p in out["points"] if f"ellipse{pct}_a_mm" in p)
        assert "ellipse95_a_mm" not in p and f"U{pct}_mm" in p
        assert p[f"ellipse{pct}_a_mm"] == pytest.approx(next(x for x in e["points"] if x["name"] == p["name"])["a_conf_mm"])
    assert gps["ellipses"]["confidence"] == 0.95  # original untouched
    back = apply_result_ellipse_options(apply_result_ellipse_options(gps, 0.99), 0.95)
    for r, r0 in zip(back["ellipses"]["points"], base["points"]):
        assert r["a_conf_mm"] == pytest.approx(r0["a_conf_mm"], rel=1e-12)
    assert apply_result_ellipse_options(gps, None, None) is gps


def test_tolerance_is_checked_at_the_selected_level(gps):
    spec = "%.4fmm+0ppm" % sorted(r["a_conf_mm"] for r in gps["ellipses"]["relative"])[5]
    n = {c: len(apply_result_ellipse_options(gps, c, spec)["ellipses"]["tolerance"]["failed"]) for c in (0.90, 0.95, 0.99)}
    assert n[0.90] < n[0.95] < n[0.99], n


def test_exports_follow_the_level(tmp_path):
    db = tmp_path / "h.sqlite"
    build_hybrid(db, seed=7)
    res = apply_result_ellipse_options(run_measured_adjustment(db, "base", model="hybrid", zeta="plane"), 99)
    payload = snapshot(db, "base")["payload"]
    head = export_measured(res, payload, "ellipse-csv")[0].splitlines()[0].split(",")
    assert head[8:11] == ["a99_mm", "b99_mm", "ppm99"] and "U99_mm" in head and "axes3d99_mm" in head
    rows = list(csv.DictReader(io.StringIO(export_measured(res, payload, "csv")[0])))
    assert "h99_mm" in rows[0] and any(r["ellipse99_a_mm"] for r in rows) and "ellipse95_a_mm" not in rows[0]
    gj = json.loads(export_measured(res, payload, "geojson")[0])
    assert {f["properties"]["level"] for f in gj["features"] if f["properties"].get("kind") == "error_ellipse"} == {"standard", "99"}
    dxf = export_measured(res, payload, "dxf")[0]
    assert "ELLIPSE_99" in dxf and "ELLIPSE_REL99" in dxf and "ELLIPSE_95" not in dxf and "standard and 99%" in dxf


def test_design_levels(tmp_path):
    db = tmp_path / "g.sqlite"
    build("gnss", db)
    d = design_ellipses(db, confidence=0.99)
    e = d["components"][0]["ellipses"]
    assert e["confidence"] == 0.99 and e["factor"] == pytest.approx(math.sqrt(NIST["chi2"]["values"]["2"]["0.99"]), abs=1e-4)
    assert e["factor_1d"] == pytest.approx(math.sqrt(NIST["chi2"]["values"]["1"]["0.99"]), abs=1e-4)
    assert e["factor_3d"] == pytest.approx(math.sqrt(NIST["chi2"]["values"]["3"]["0.99"]), abs=1e-4)
    d90 = design_ellipses(db, confidence="90")["components"][0]["ellipses"]
    for p, q in zip(e["points"], d90["points"]):
        assert p["a_mm"] == q["a_mm"] and p["a_conf_mm"] / q["a_conf_mm"] == pytest.approx(e["factor"] / d90["factor"])
    head = export_design_ellipses(d, snapshot(db)["payload"], "ellipse-csv")[0].splitlines()[0]
    assert ",a99_mm,b99_mm,ppm99," in head


@pytest.fixture
def quad_db(tmp_path):
    from test_design_ellipses import REF  # noqa: F401
    ref = json.loads((REF / "ghilani_section_14_5_ellipses.json").read_text())
    from ctrlnet.store import save_project
    truth = {**ref["control"], **ref["approximate"]}
    pts = [{"name": k, "E": v[0], "N": v[1], "fixed": k in ref["control"]} for k, v in truth.items()]
    obs = [{"id": f"{a}-{b}", "kind": "distance", "from": a, "to": b, "a_m": 0.01, "b_ppm": 0.0}
           for a, b, _d in ref["distances"]]
    db = tmp_path / "q.sqlite"
    save_project(db, {"id": "q", "name": "q", "points": pts, "observations": obs})
    return db


def test_planar_design_level_consistency(quad_db):
    res = get_or_compute_result(quad_db, options={"confidence": 0.99})
    e = res["ellipses"]
    assert e["confidence"] == 0.99 and e["factor"] == pytest.approx(math.sqrt(-2 * math.log(0.01)), rel=1e-12)
    for p in res["points"]:
        if not p["fixed"]:
            x = next(x for x in e["points"] if x["name"] == p["name"])
            assert x["a_conf_mm"] == pytest.approx(p["ellipse"]["a_m"] * 1000, rel=1e-9)  # precision.py at 99 %


def test_api_cli_report(tmp_path, capsys):
    from ctrlnet.cli import adjust_main
    from ctrlnet.reportgen import main as report_main
    from ctrlnet.webmap.app import create_app
    db = tmp_path / "g.sqlite"
    build("gnss", db)
    with TestClient(create_app(db, thesis_db=tmp_path / "t.sqlite")) as client:
        body = client.get("/api/adjust/measured", params={"confidence": "99"}).json()
        e = body["components"][0]["ellipses"] if body.get("components") else body["ellipses"]
        assert e["confidence"] == 0.99
        assert client.get("/api/adjust/measured", params={"confidence": "abc"}).status_code == 422
        assert client.get("/api/design/ellipses", params={"confidence": "150"}).status_code == 422
        d = client.get("/api/design/ellipses", params={"confidence": "90"}).json()
        assert d["components"][0]["ellipses"]["factor"] == pytest.approx(math.sqrt(-2 * math.log(0.1)), rel=1e-12)
        r = client.get("/api/report", params={"format": "md", "confidence": "99", "tolerance": "20mm+50ppm"})
        assert r.status_code == 200 and "99% 置信椭圆" in r.text and "（99% 长半轴 ≤ c + ppm·D）" in r.text
        assert "--confidence 99" in r.text and "99% 二维椭圆系数" in r.text
        assert client.get("/api/report", params={"format": "md", "confidence": "x"}).status_code == 400
    out = tmp_path / "e.csv"
    assert adjust_main(["--project", str(db), "--measured", "--format", "ellipse-csv", "--ellipse-confidence", "90",
                        "--out", str(out)]) in (0, None)
    assert out.read_text(encoding="utf-8").splitlines()[0].split(",")[8] == "a90_mm"
    with pytest.raises(SystemExit):
        adjust_main(["--project", str(db), "--ellipse-confidence", "120"])
    with pytest.raises(SystemExit):
        report_main(["--project", str(db), "--confidence", "bad", "--out", str(tmp_path / "r")])
