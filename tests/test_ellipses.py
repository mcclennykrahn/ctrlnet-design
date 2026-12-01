"""Error ellipses vs Ghilani & Wolf (2006) ch. 19 published values; exports (CSV / GeoJSON / DXF)."""
import json
import math
from pathlib import Path

import numpy as np
import pytest

from ctrlnet.ellipses import confidence_factor, ellipse, f_critical_2, outline
from ctrlnet.fieldio import export_measured
from ctrlnet.measured import run_measured_adjustment
from ctrlnet.store import save_project, snapshot

REF = json.loads((Path(__file__).resolve().parents[1] / "data" / "reference" / "ghilani_section_14_5_ellipses.json")
                 .read_text(encoding="utf-8"))
PUB = REF["published"]


def _dm(text):
    d, m = text.split()
    return int(d) + int(m) / 60.0


@pytest.fixture()
def quad(tmp_path):
    pts = [{"name": k, "E": v[0], "N": v[1], "fixed": True} for k, v in REF["control"].items()]
    pts += [{"name": k, "E": v[0], "N": v[1]} for k, v in REF["approximate"].items()]
    obs = [{"id": f"{a}-{b}", "kind": "distance", "from": a, "to": b, "a_m": 1.0, "b_ppm": 0.0, "value_m": d}
           for a, b, d in REF["distances"]]
    path = tmp_path / "quad.sqlite"
    save_project(path, {"id": "q", "name": "Ghilani 14.5", "points": pts, "observations": obs})
    return path


def test_f_table_19_2():
    for dof, f in PUB["table_19_2_F95"].items():
        assert f_critical_2(0.05, int(dof)) == pytest.approx(f, abs=0.006)
    assert confidence_factor(0.95, 4, True)[0] == pytest.approx(3.73, abs=0.005)       # xyHt example, c = 3.73
    assert confidence_factor(0.95, 0, False)[0] == pytest.approx(2.4477, abs=1e-4)      # sqrt(chi2 2 dof)


def test_book_matrices():
    q = np.array(PUB["Qxx"])
    w = ellipse(q[:2, :2])
    assert sorted([w["eig_min"], w["eig_max"]]) == pytest.approx(PUB["ellipses"]["Wisconsin"]["eigenvalues"], abs=1e-5)
    for name, blk in (("Wisconsin", q[:2, :2]), ("Campus", q[2:, 2:])):
        e = ellipse(blk * PUB["S0"] ** 2)
        pub = PUB["ellipses"][name]
        assert e["t_deg"] == pytest.approx(_dm(pub["t"]), abs=1 / 60)
        assert round(e["a"], 2) == pub["Su"] and round(e["b"], 2) == pub["Sv"]
    r = PUB["section_19_4"]
    e = ellipse(np.array(r["Qxx"]) * r["S0"] ** 2)
    assert e["t_deg"] == pytest.approx(_dm(r["t"]), abs=1 / 60)
    assert round(e["a"], 3) == r["Su"] and round(e["b"], 3) == r["Sv"]


def test_adjustment_reproduces_published_ellipses(quad):
    res = run_measured_adjustment(quad)
    assert res["dof"] == PUB["dof"] and res["sigma0_hat"] == pytest.approx(PUB["S0"], abs=5e-6)
    pts = {p["name"]: p for p in res["points"]}
    for name, (x, y, sx, sy) in PUB["adjusted"].items():
        p = pts[name]
        assert (p["E"], p["N"]) == pytest.approx((x, y), abs=0.001)
        assert p["sigma_E_mm"] / 1000 == pytest.approx(sx, abs=5e-5) and p["sigma_N_mm"] / 1000 == pytest.approx(sy, abs=5e-5)
        pub = PUB["ellipses"][name]
        assert p["ellipse_t_deg"] == pytest.approx(_dm(pub["t"]), abs=1 / 60)
        assert round(p["ellipse_a_mm"] / 1000, 2) == pub["Su"] and round(p["ellipse_b_mm"] / 1000, 2) == pub["Sv"]
    ell = res["ellipses"]
    assert ell["method"] == "sqrt(2F(0.05;2,1))" and ell["factor"] == pytest.approx(math.sqrt(2 * 199.5), rel=1e-12)
    w = pts["Wisconsin"]
    ex = PUB["example_19_1_95pct_Wisconsin"]
    # the book multiplies the rounded Su = 0.25 by 19.97; unrounded: 0.2462 × 19.975
    assert w["ellipse95_a_mm"] / 1000 == pytest.approx(ex["Su"], abs=0.1)
    assert w["ellipse95_a_mm"] / w["ellipse_a_mm"] == pytest.approx(19.975, abs=1e-3)
    # relative ellipses: one per observed line (5), each from the full covariance
    rel = {(r["from"], r["to"]): r for r in ell["relative"]}
    assert len(rel) == 5
    q = np.array(PUB["Qxx"]) * PUB["S0"] ** 2
    d = q[:2, :2] + q[2:, 2:] - q[:2, 2:] - q[2:, :2]
    e = ellipse(d)
    r = rel[("Campus", "Wisconsin")]
    assert r["a_mm"] / 1000 == pytest.approx(e["a"], rel=1e-4) and r["t_deg"] == pytest.approx(e["t_deg"], abs=0.01)
    # a line to a fixed point: relative ellipse = the point's own ellipse
    assert rel[("Badger", "Wisconsin")]["a_mm"] == pytest.approx(w["ellipse_a_mm"], rel=1e-12)


def test_tolerance_check():
    from ctrlnet.ellipses import planar_ellipses
    cov = np.diag([1e-4, 1e-4, 4e-4, 4e-4])
    out = planar_ellipses(["A", "B"], {"A": (0, 1), "B": (2, 3)}, cov, {"A": (0, 0), "B": (100, 0)}, [("A", "B")],
                          dof=10, posterior=True, tolerance=(20.0, 50.0))
    r = out["relative"][0]
    assert r["a_mm"] == pytest.approx(math.sqrt(5e-4) * 1000) and r["allowable_mm"] == pytest.approx(25.0)
    assert r["passed"] is False and out["tolerance"]["failed"] == ["A–B"]


def test_outline_geometry():
    ring = outline(10.0, 20.0, 3.0, 1.0, 30.0)
    assert ring[0] == ring[-1] and len(ring) == 73
    # first vertex on the u axis, azimuth 30°
    assert math.degrees(math.atan2(ring[0][0] - 10.0, ring[0][1] - 20.0)) == pytest.approx(30.0)
    assert math.hypot(ring[0][0] - 10.0, ring[0][1] - 20.0) == pytest.approx(3.0)


def test_exports(quad):
    res = run_measured_adjustment(quad)
    payload = snapshot(quad)["payload"]
    gj = json.loads(export_measured(res, payload, "geojson")[0])
    polys = [f for f in gj["features"] if f["properties"]["kind"] == "error_ellipse"]
    assert len(polys) == 4 and {f["properties"]["level"] for f in polys} == {"standard", "95"}
    w95 = next(f for f in polys if f["properties"]["name"] == "Wisconsin" and f["properties"]["level"] == "95")
    E, N = next((p["E"], p["N"]) for p in res["points"] if p["name"] == "Wisconsin")
    far = max(math.hypot(x - E, y - N) for x, y in w95["geometry"]["coordinates"][0])
    assert far == pytest.approx(w95["properties"]["a_mm"] / 1000, rel=1e-3)     # true size
    assert len(gj["ctrlnet"]["relative_ellipses"]) == 5 and gj["ctrlnet"]["error_ellipses"]["confidence"] == 0.95
    dxf = export_measured(res, payload, "dxf")[0]
    assert dxf.count("ELLIPSE_STD\n") and dxf.count("\nPOLYLINE\n") == 2 + 2 + 5 and dxf.count("\nSEQEND\n") == 9
    assert "Error ellipses x" in dxf and dxf.rstrip().endswith("EOF")
    csv_text = export_measured(res, payload, "ellipse-csv")[0]
    assert csv_text.splitlines()[0].startswith("type,name,from,to") and len(csv_text.strip().splitlines()) == 1 + 2 + 5
    pts_csv = export_measured(res, payload, "csv")[0]
    assert "ellipse95_a_mm" in pts_csv.splitlines()[0]
