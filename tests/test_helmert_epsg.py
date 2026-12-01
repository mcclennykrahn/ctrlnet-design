"""EPSG/IOGP-style Helmert transformations (ctrlnet.helmert.Helmert, estimate_transformation, datum_transform).

Validation sources:
* IOGP Publication 373-7-2 (Geomatics Guidance Note 7-2, September 2019) worked examples: Position Vector
  (EPSG 1238 WGS 72 → WGS 84), the same in Coordinate Frame form, Geocentric translations (WGS 84 → ED50,
  North Sea), Time-dependent Coordinate Frame (EPSG 6276 ITRF2008 → GDA94 at 2013.90, forward and reverse) and
  Molodensky–Badekas CF (EPSG 1771 La Canoa → REGVEN, incl. geographic ↔ geocentric steps);
* PROJ 9.8.1: tests/data/helmert/proj_reference.json (scripts/helmert_proj_reference.py).
"""
from __future__ import annotations

import math
import json
from pathlib import Path

import numpy as np
import pytest

from ctrlnet.cli import main as cli_main
from ctrlnet.datum_transform import (
    DatumTransformError, estimate_from_text, parse_common_points, transform_project,
)
from ctrlnet.helmert import (
    ARCSEC, Helmert, HelmertError, estimate_transformation, forward as legacy_forward, geocentric_to_geodetic,
    geodetic_to_geocentric, rotation_matrix,
)
from ctrlnet.store import load_project, save_project

REF = json.loads((Path(__file__).parent / "data" / "helmert" / "proj_reference.json").read_text(encoding="utf-8"))
GN = {e["id"]: e for e in REF["gn7_2"]}


def dms(d, m, s):
    return (abs(d) + m / 60 + s / 3600) * (-1 if d < 0 else 1)


# ---------------------------------------------------------------------------
# GN7-2 worked examples
# ---------------------------------------------------------------------------
PV_1238 = Helmert(0, 0, 4.5, 0, 0, 0.554, 0.219, convention="position_vector")
XS_1238 = np.array([3657660.66, 255768.55, 5201382.11])


def test_gn7_2_position_vector_1238():
    y = PV_1238.apply(XS_1238)
    # GN7-2 publishes XT = 3 657 660.78, YT = 255 778.43, ZT = 5 201 387.75 (cm)
    assert y[1] == pytest.approx(255778.43, abs=0.005) and y[2] == pytest.approx(5201387.75, abs=0.005)
    # X: the published formula gives M·(XS − rZ·YS) = 3 657 660.774 (PROJ identical); the printed .78 is 6 mm off
    m, rz = 1.000000219, 0.554 * ARCSEC
    assert y[0] == pytest.approx(m * (XS_1238[0] - rz * XS_1238[1]), abs=1e-6)
    assert y[0] == pytest.approx(3657660.78, abs=0.007)
    assert rz == pytest.approx(0.000002685868, abs=5e-13)  # GN7-2: rZ = 0.000002685868 rad
    np.testing.assert_allclose(y, GN["gn7_2-1238-position_vector"]["forward"], atol=1e-8)


def test_gn7_2_coordinate_frame_same_example_and_conversion():
    cf = Helmert(0, 0, 4.5, 0, 0, -0.554, 0.219, convention="coordinate_frame")
    np.testing.assert_allclose(cf.apply(XS_1238), PV_1238.apply(XS_1238), atol=1e-9)
    np.testing.assert_allclose(PV_1238.to_convention("cf").apply(XS_1238), cf.apply(XS_1238), atol=1e-9)
    np.testing.assert_allclose(cf.apply(XS_1238), GN["gn7_2-1238-coordinate_frame"]["forward"], atol=1e-8)
    assert cf.method_name == "Coordinate Frame (EPSG 1032)" and PV_1238.method_name == "Position Vector (EPSG 1033)"


def test_gn7_2_reversibility():
    y = PV_1238.apply(XS_1238)
    np.testing.assert_allclose(PV_1238.reverse(y), XS_1238, atol=1e-8)
    approx = PV_1238.reverse(y, method="approximate")
    err = np.abs(approx - XS_1238).max()
    assert err < 0.02 and err > 1e-6          # GN7-2: approximation errors "do not exceed 2cm"
    # PROJ's Rᵀ inverse of the small-angle R: O(r²)·|x| = (2.69e-6)²·3.66e6 m ≈ 2.6e-5 m
    t_err = np.abs(PV_1238.reverse(y, method="transpose") - XS_1238).max()
    assert 1e-5 < t_err < 4e-5


def test_gn7_2_geocentric_translations_1031():
    t = Helmert(84.87, 96.49, 116.95)
    np.testing.assert_allclose(t.apply([3771793.97, 140253.34, 5124304.35]), [3771878.84, 140349.83, 5124421.30], atol=1e-6)
    assert t.method_name == "Geocentric translations (EPSG 1031)" and t.is_translation_only
    np.testing.assert_allclose(t.reverse([3771878.84, 140349.83, 5124421.30], method="approximate"),
                               [3771793.97, 140253.34, 5124304.35], atol=1e-6)  # exactly reversible


TD_6276 = Helmert(-0.08468, -0.01942, 0.03201, -0.0004254, 0.0022578, 0.0024015, 0.00971, convention="cf",
                  rates=(0.00142, 0.00134, 0.00090, 0.0015461, 0.0011820, 0.0011551, 0.000109), epoch=1994.0)


def test_gn7_2_time_dependent_6276():
    adj = TD_6276.at_epoch(2013.9)
    # GN7-2 time-adjusted values (rotations in msec → arcsec; δrZ = 1.1551 msec/yr as tabulated — the
    # worked line prints 1.5551 but its result 25.3880 msec follows from 1.1551)
    assert adj.tx == pytest.approx(-0.05642, abs=5e-6) and adj.ty == pytest.approx(0.00725, abs=5e-6)
    assert adj.tz == pytest.approx(0.04992, abs=5e-6)
    assert adj.rx * 1000 == pytest.approx(30.3420, abs=5e-4) and adj.ry * 1000 == pytest.approx(25.7796, abs=5e-4)
    assert adj.rz * 1000 == pytest.approx(25.3880, abs=5e-4) and adj.ds == pytest.approx(0.01188, abs=5e-6)
    assert adj.rx * ARCSEC == pytest.approx(1.471021e-07, rel=1e-6)
    y = TD_6276.apply([-3789470.710, 4841770.404, -1690893.952], epoch=2013.9)
    np.testing.assert_allclose(y, [-3789470.004, 4841770.686, -1690895.108], atol=0.0005)
    np.testing.assert_allclose(y, GN["gn7_2-6276-timedep-cf"]["forward"], atol=1e-8)
    # GN7-2 reverse: all signs reversed except t0, applied to the published target coordinates
    back = TD_6276.negated().apply([-3789470.004, 4841770.686, -1690895.108], epoch=2013.9)
    np.testing.assert_allclose(back, [-3789470.710, 4841770.404, -1690893.952], atol=0.0005)
    assert TD_6276.method_name == "Time-dependent Coordinate Frame (EPSG 1056)"
    with pytest.raises(HelmertError):
        TD_6276.apply([1.0, 2.0, 3.0])  # needs the coordinate epoch


def test_gn7_2_molodensky_badekas_1771_chain():
    mb = Helmert(-270.933, 115.599, -360.226, -5.266, -1.238, 2.381, -5.109, convention="cf",
                 pivot=(2464351.59, -5783466.61, 974809.81))
    assert mb.method_name == "Molodensky-Badekas (CF, EPSG 1034)"
    assert -5.266 * ARCSEC == pytest.approx(-0.000025530288, abs=5e-13)
    xs = geodetic_to_geocentric(dms(9, 35, 0.386), -dms(66, 4, 48.091), 201.46, "INTL1924")
    np.testing.assert_allclose(xs, [2550408.96, -5749912.26, 1054891.11], atol=0.005)          # step 2
    xt = mb.apply(xs)
    np.testing.assert_allclose(xt, [2550138.46, -5749799.87, 1054530.82], atol=0.005)          # step 3
    lat, lon, h = geocentric_to_geodetic(xt, "WGS84")                                          # step 4
    assert (lat - dms(9, 34, 49.001)) * 3600 == pytest.approx(0.0, abs=0.0005)
    assert (lon + dms(66, 4, 54.705)) * 3600 == pytest.approx(0.0, abs=0.0005)
    assert h == pytest.approx(180.51, abs=0.005)
    chain = GN["gn7_2-1771-chain"]
    np.testing.assert_allclose(xs, chain["step2_xyz"], atol=1e-8)
    np.testing.assert_allclose(xt, chain["step3_xyz"], atol=1e-8)
    assert [lon, lat, h] == pytest.approx(chain["step4_lon_lat_h"], abs=1e-9)
    np.testing.assert_allclose(mb.apply([2550408.96, -5749912.26, 1054891.11]), GN["gn7_2-1771-molobadekas-cf"]["forward"], atol=1e-8)


# ---------------------------------------------------------------------------
# PROJ reference
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("case", REF["cases"], ids=[c["id"] for c in REF["cases"]])
def test_against_proj(case):
    h = Helmert.from_mapping(case["params"])
    pts, fwd, inv = np.array(case["points"]), np.array(case["forward"]), np.array(case["inverse"])
    ep = case.get("coordinate_epoch")
    np.testing.assert_allclose(h.apply(pts, exact=case["exact"], epoch=ep), fwd, atol=1e-8, rtol=0)
    # PROJ's inverse is Rᵀ(V − T)/M: equal to our exact solve for the exact rotation, our "transpose" otherwise
    np.testing.assert_allclose(h.reverse(fwd, method="transpose", exact=case["exact"], epoch=ep), inv, atol=1e-8, rtol=0)
    if case["exact"]:
        np.testing.assert_allclose(h.reverse(fwd, exact=True, epoch=ep), inv, atol=1e-8, rtol=0)
    np.testing.assert_allclose(h.reverse(fwd, exact=case["exact"], epoch=ep), pts, atol=1e-7, rtol=0)
    if case["kind"] == "helmert":
        assert h.proj_string(exact=case["exact"]).startswith("+proj=helmert")


def test_proj_reference_metadata():
    assert REF["proj"] == "9.8.1" and len(REF["cases"]) == 28
    assert sum(c["exact"] for c in REF["cases"]) == 12


def test_exact_vs_small_angle_differ_for_large_rotations():
    case = next(c for c in REF["cases"] if c["id"] == "large-coordinate_frame-0-exact")
    h = Helmert.from_mapping(case["params"])
    pts = np.array(case["points"])
    diff = np.abs(h.apply(pts, exact=True) - h.apply(pts)).max()
    assert diff > 0.05  # GN7-2: small-angle valid to 3 mm only below 10″
    r = rotation_matrix(*(np.array([case["params"][k] for k in ("rx", "ry", "rz")]) * ARCSEC), "cf", exact=True)
    np.testing.assert_allclose(r @ r.T, np.eye(3), atol=1e-15)


def test_legacy_first_order_model_relation():
    params_rad = [1.0, 2.0, 3.0, 2e-6, -1e-6, 3e-6, 2.0]
    h = Helmert(1.0, 2.0, 3.0, 2e-6 / ARCSEC, -1e-6 / ARCSEC, 3e-6 / ARCSEC, 2.0)
    x = np.array([[4e6, 1e6, 4.8e6]])
    # identical except the second-order dS·r term of M·R, ≤ dS·|r|·|x|
    assert np.abs(h.apply(x) - legacy_forward(x, params_rad)).max() < 2e-6 * 4e-6 * 7e6


# ---------------------------------------------------------------------------
# estimation
# ---------------------------------------------------------------------------
def _common(n=7, seed=3):
    rng = np.random.default_rng(seed)
    lat = rng.uniform(20, 45, n)
    lon = rng.uniform(100, 125, n)
    h = rng.uniform(0, 3000, n)
    return np.array([geodetic_to_geocentric(a, b, c, "WGS84") for a, b, c in zip(lat, lon, h)])


@pytest.mark.parametrize("convention,exact,pivot", [("position_vector", False, None), ("coordinate_frame", False, None),
                                                    ("coordinate_frame", True, None), ("position_vector", False, "centroid")])
def test_estimate_recovers_parameters_without_noise(convention, exact, pivot):
    src = _common()
    true = Helmert(-15.4, 120.2, 33.7, 1.8, -2.4, 3.1, -4.5, convention=convention,
                   pivot=None if pivot is None else tuple(src.mean(axis=0)))
    dst = true.apply(src, exact=exact)
    est = estimate_transformation(src, dst, convention=convention, exact=exact, pivot=pivot)
    np.testing.assert_allclose(est.helmert.values, true.values, atol=1e-6)
    assert est.sigma0 < 1e-6 and est.dof == 3 * len(src) - 7 and est.iterations <= 5


def test_estimate_with_noise_sigma_and_pivot_decorrelation():
    src = _common(n=12, seed=11)
    true = Helmert(84.0, -30.0, 52.0, 0.9, -1.1, 0.4, 2.5, convention="cf")
    rng = np.random.default_rng(5)
    dst = true.apply(src) + rng.normal(0, 0.005, src.shape)
    est = estimate_transformation(src, dst, convention="cf")
    assert 0.003 < est.sigma0 < 0.007
    z = np.abs(est.helmert.values - true.values) / est.sigma
    assert z.max() < 4.0
    piv = estimate_transformation(src, dst, convention="cf", pivot="centroid")
    corr_plain = np.abs(est.correlation[:3, 3:]).max()
    corr_piv = np.abs(piv.correlation[:3, 3:]).max()
    assert corr_plain > 0.9 and corr_piv < 1e-6  # centroid pivot decorrelates translations from rotations
    assert piv.sigma[:3].max() < est.sigma[:3].min()
    # same rotations/scale and identical residuals: the pivot only re-parameterises the translations
    np.testing.assert_allclose(piv.helmert.values[3:], est.helmert.values[3:], atol=1e-6)
    np.testing.assert_allclose(piv.residuals, est.residuals, atol=1e-6)
    assert est.residuals_enu is not None and est.residuals_enu.shape == (12, 3)


def test_estimate_three_parameters_equals_mean_shift():
    src = _common(n=5)
    rng = np.random.default_rng(1)
    dst = src + np.array([84.87, 96.49, 116.95]) + rng.normal(0, 0.01, src.shape)
    est = estimate_transformation(src, dst, model="3p")
    np.testing.assert_allclose(est.helmert.values[:3], (dst - src).mean(axis=0), atol=1e-9)
    assert est.dof == 12 and list(est.estimated) == ["tx", "ty", "tz"]
    assert est.sigma[0] == pytest.approx(est.sigma0 / np.sqrt(5), rel=1e-6)


def test_estimate_on_proj_generated_points():
    case = next(c for c in REF["cases"] if c["id"] == "typical-coordinate_frame-1-approx")
    est = estimate_transformation(case["points"], case["forward"], convention="coordinate_frame")
    true = Helmert.from_mapping(case["params"])
    np.testing.assert_allclose(est.helmert.values, true.values, atol=1e-6)


def test_estimate_errors():
    src = np.array([[0.0, 0.0, 6.4e6], [1.0, 0.0, 6.4e6], [2.0, 0.0, 6.4e6]])
    with pytest.raises(HelmertError, match="退化"):
        estimate_transformation(src, src + 1.0)
    with pytest.raises(HelmertError):
        estimate_transformation(src[:2], src[:2])
    with pytest.raises(HelmertError):
        estimate_transformation(src, src, model="3p", pivot="centroid")
    with pytest.raises(HelmertError):
        Helmert(convention="left-handed")
    with pytest.raises(HelmertError):
        Helmert(rates=(0,) * 7)  # rates without epoch


# ---------------------------------------------------------------------------
# common points CSV / project application / CLI / API / report
# ---------------------------------------------------------------------------
def _csv_xyz(src, dst, names=None):
    names = names or [f"C{i + 1}" for i in range(len(src))]
    return "name,xs,ys,zs,xt,yt,zt\n" + "".join(
        f"{n},{a[0]:.4f},{a[1]:.4f},{a[2]:.4f},{b[0]:.4f},{b[1]:.4f},{b[2]:.4f}\n" for n, a, b in zip(names, src, dst))


def test_common_points_csv_and_markdown():
    src = _common(n=6)
    true = Helmert(10.0, -20.0, 30.0, 1.0, 2.0, -1.5, 3.0)
    text = _csv_xyz(src, true.apply(src))
    names, s, d, w = parse_common_points(text)
    assert names[0] == "C1" and s.shape == (6, 3) and w is None
    res = estimate_from_text(text)
    assert res["n_points"] == 6 and res["dof"] == 11 and res["sigma0_mm"] < 0.1   # 0.1 mm CSV rounding
    assert abs(res["parameters"]["rz"] + 1.5) < 1e-4
    assert "| rz |" in res["markdown"] and "参数相关系数" in res["markdown"]
    geo = "name,lat_s,lon_s,h_s,lat_t,lon_t,h_t,sigma_mm\nA,30,110,100,30.0001,110.0001,101,5\nB,31,111,50,31.0001,111.0001,51,10\n"
    names, s, d, w = parse_common_points(geo, src_ellipsoid="KRASS")
    np.testing.assert_allclose(w, [1 / 0.005 ** 2, 1 / 0.01 ** 2])
    with pytest.raises(DatumTransformError, match="缺少源坐标"):
        parse_common_points("name,xt,yt,zt\nA,1,2,3\n")


def _project(tmp_path):
    from ctrlnet.tmcrs import tm_forward, tm_params
    p = tm_params("EPSG:4547")
    pts, ecef = [], {}
    for name, lat, lon, H, zeta in (("A", 23.10, 113.30, 20.0, -5.0), ("B", 23.16, 113.36, 55.0, -5.1), ("C", 23.05, 113.40, 80.0, -5.2)):
        e, n = tm_forward(lat, lon, p)
        pts.append({"name": name, "E": e, "N": n, "fixed": name == "A", "elevation_m": H, "metadata": {"zeta_m": zeta}})
        ecef[name] = geodetic_to_geocentric(lat, lon, H + zeta, "CGCS2000")
    d = ecef["B"] - ecef["A"]
    obs = [{"kind": "gnss3d", "id": "AB", "from": "A", "to": "B", "dX": d[0], "dY": d[1], "dZ": d[2],
            "cov": (np.eye(3) * 1e-6).tolist()},
           {"kind": "distance", "id": "BC", "from": "B", "to": "C", "value_m": 1000.0}]
    path = tmp_path / "src.sqlite"
    save_project(path, {"name": "src", "crs": "EPSG:4547", "points": pts, "observations": obs})
    return path, ecef


def test_transform_project_round_trip_and_gnss(tmp_path):
    path, ecef = _project(tmp_path)
    h = Helmert(-15.4, 120.2, 33.7, 1.8, -2.4, 3.1, -4.5, convention="cf")
    out = tmp_path / "dst.sqlite"
    s = transform_project(path, h, out_path=out)
    new = {p["name"]: p for p in load_project(out)["points"]}
    for name, x in ecef.items():
        lat, lon, hh = geocentric_to_geodetic(h.apply(x), "CGCS2000")
        assert new[name]["lat"] == pytest.approx(lat, abs=1e-11) and new[name]["metadata"]["h_ell"] == pytest.approx(hh, abs=1e-6)
        assert new[name]["metadata"]["zeta_m"] == pytest.approx(hh - new[name]["elevation_m"], abs=1e-9)
    gnss = next(o for o in load_project(out)["scenarios"][0]["observations"] if o["kind"] == "gnss3d")
    np.testing.assert_allclose([gnss["dX"], gnss["dY"], gnss["dZ"]], h.apply(ecef["B"]) - h.apply(ecef["A"]), atol=1e-6)
    rec = load_project(out)["metadata"]["datum_transformations"][0]
    assert rec["helmert"]["method"] == "Coordinate Frame (EPSG 1032)" and rec["gnss3d_baselines"] == 1 and rec["points"] == 3
    assert s["max_horizontal_shift_m"] > 10
    back = tmp_path / "back.sqlite"
    transform_project(out, h, out_path=back, reverse=True)
    orig = {p["name"]: p for p in load_project(path)["points"]}
    for p in load_project(back)["points"]:
        assert p["E"] == pytest.approx(orig[p["name"]]["E"], abs=1e-6) and p["N"] == pytest.approx(orig[p["name"]]["N"], abs=1e-6)
    gb = next(o for o in load_project(back)["scenarios"][0]["observations"] if o["kind"] == "gnss3d")
    np.testing.assert_allclose([gb["dX"], gb["dY"], gb["dZ"]], ecef["B"] - ecef["A"], atol=1e-6)
    np.testing.assert_allclose(gb["cov"], np.eye(3) * 1e-6, atol=1e-15)
    with pytest.raises(DatumTransformError, match="不能与源工程相同"):
        transform_project(path, h, out_path=path)
    with pytest.raises(DatumTransformError, match="已存在"):
        transform_project(path, h, out_path=out)
    preview = transform_project(path, h, dry_run=True)
    assert preview["dry_run"] and len(preview["rows"]) == 3 and "out_path" not in preview


def test_cli_estimate_forward_project_and_report(tmp_path, capsys):
    from ctrlnet.reportgen import build_report

    src = _common(n=6)
    true = Helmert(10.0, -20.0, 30.0, 1.0, 2.0, -1.5, 3.0, convention="cf")
    csv_path = tmp_path / "common.csv"
    csv_path.write_text(_csv_xyz(src, true.apply(src)), encoding="utf-8")
    report = tmp_path / "h.md"
    assert cli_main(["helmert", "estimate", str(csv_path), "--convention", "cf", "--report", str(report)]) == 0
    out = json.loads(capsys.readouterr().out)
    assert abs(out["epsg"]["parameters"]["rx"] - 1.0) < 1e-4 and "坐标基准转换参数估计" in report.read_text(encoding="utf-8")
    pj = tmp_path / "pts.json"
    pj.write_text(json.dumps({"points": XS_1238.tolist(), "helmert": {"tz": 4.5, "rz": 0.554, "ds": 0.219}}), encoding="utf-8")
    assert cli_main(["helmert", "forward", str(pj)]) == 0
    fw = json.loads(capsys.readouterr().out)
    np.testing.assert_allclose(fw["points"], PV_1238.apply(XS_1238), atol=1e-8)
    path, _ = _project(tmp_path)
    params = tmp_path / "params.json"
    params.write_text(json.dumps({"parameters": true.as_dict()}), encoding="utf-8")
    assert cli_main(["helmert", "project", str(path), "--params", str(params), "--dry-run"]) == 0
    dry = json.loads(capsys.readouterr().out)
    assert dry["dry_run"] and "rows" not in dry
    newp = tmp_path / "new.sqlite"
    assert cli_main(["helmert", "project", str(path), "--params", str(params), "--out", str(newp)]) == 0
    capsys.readouterr()
    assert cli_main(["helmert", "project", str(path), "--params", str(params), "--out", str(path)]) == 2
    data = build_report(newp, out_dir=tmp_path / "rep", measured="off")
    assert "### 1.1 坐标基准转换记录" in data["markdown"] and "Coordinate Frame (EPSG 1032)" in data["markdown"]


def test_api_estimate_and_preview(tmp_path):
    from fastapi.testclient import TestClient
    from ctrlnet.webmap.app import create_app

    path, _ = _project(tmp_path)
    src = _common(n=5)
    true = Helmert(5.0, 6.0, 7.0, 0.5, 0.6, 0.7, 1.0)
    with TestClient(create_app(path)) as client:
        r = client.post("/api/helmert/estimate", json={"text": _csv_xyz(src, true.apply(src)), "model": "7p"})
        assert r.status_code == 200, r.text
        assert r.json()["dof"] == 8 and abs(r.json()["parameters"]["rz"] - 0.7) < 1e-4
        assert client.post("/api/helmert/estimate", json={"text": ""}).status_code == 422
        assert client.post("/api/helmert/estimate", json={"text": "name,xs\nA,1\n"}).status_code == 422
        p = client.post("/api/helmert/preview", json={"helmert": r.json()["parameters"]})
        assert p.status_code == 200, p.text
        assert len(p.json()["rows"]) == 3 and p.json()["dry_run"]
        assert client.post("/api/helmert/preview", json={"helmert": {"convention": "x"}}).status_code == 422
        assert client.post("/api/helmert/preview", json={}).status_code == 422


def test_horizontal_shift_matches_geodesic():
    from ctrlnet.geodesy import geodesic_inverse, horizontal_shift_m
    rng = np.random.default_rng(20261201)
    worst = 0.0
    for _ in range(500):
        lat, lon = rng.uniform(-80, 80), rng.uniform(-180, 180)
        dlat, dlon = rng.uniform(-0.005, 0.005, 2)          # up to ~550 m: datum / grid shift size
        lon2 = (lon + dlon + 180.0) % 360.0 - 180.0
        ref = geodesic_inverse(lat, lon, lat + dlat, lon2, ellipsoid="GRS80").distance
        worst = max(worst, abs(horizontal_shift_m(lat, lon, lat + dlat, lon2, "GRS80") - ref))
    assert worst < 1e-6, worst
    assert horizontal_shift_m(0.0, 179.9999, 0.0, -179.9999, "WGS84") == pytest.approx(22.26, abs=0.01)


def test_preview_shift_independent_of_target_zone(tmp_path):
    # EPSG:4547 (CM 114°) → EPSG:4546 (CM 111°): E differs by hundreds of km; the reported shift must not
    path, _ = _project(tmp_path)
    h = Helmert(-15.4, 120.2, 33.7, 1.8, -2.4, 3.1, -4.5, convention="cf")
    same = transform_project(path, h, dry_run=True)
    other = transform_project(path, h, dry_run=True, target_crs="EPSG:4546")
    assert max(abs(r["dE_m"]) for r in other["rows"]) > 1e5
    assert other["max_horizontal_shift_m"] == pytest.approx(same["max_horizontal_shift_m"], abs=1e-9)
    for r in same["rows"]:
        # same CRS: E/N shift = ground shift × point scale factor (k < 1.0002 here)
        assert math.hypot(r["dE_m"], r["dN_m"]) == pytest.approx(r["shift_m"], abs=0.02)
    assert 10 < same["max_horizontal_shift_m"] < 1000
