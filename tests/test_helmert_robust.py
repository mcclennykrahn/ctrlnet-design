"""Helmert estimation with source-coordinate errors (Gauss–Helmert / WTLS) and data snooping.

Published reference: Zeng H, Chang G, He H, Li K (2020) "WTLS iterative algorithm of 3D similarity coordinate
transformation based on Gibbs vectors", Earth Planets Space 72:53, doi:10.1186/s40623-020-01179-1 (open
access), Tables 8–10 and 12 (data of Grafarend & Awange 2003); copied to tests/data/helmert/zeng2020_tables.md.
"""
import json
from math import radians

import numpy as np
import pytest

from ctrlnet.datum_transform import DatumTransformError, estimate_from_text
from ctrlnet.helmert import (
    ARCSEC, Helmert, HelmertError, estimate_transformation, geodetic_to_geocentric, snoop_transformation,
)

NAMES = ["Solitude", "Buoch Zeil", "Hohenneuffen", "Kuehlenberg", "Ex Mergelaec", "Ex Hof Asperg", "Ex Kaisersbach"]
SRC = np.array([[4157222.543, 664789.307, 4774952.099], [4149043.336, 688836.443, 4778632.188],
                [4172803.511, 690340.078, 4758129.701], [4177148.376, 642997.635, 4760764.800],
                [4137012.190, 671808.029, 4791128.215], [4146292.729, 666952.887, 4783859.856],
                [4138759.902, 702670.738, 4785552.196]])
DST = np.array([[4157870.237, 664818.678, 4775416.524], [4149691.049, 688865.785, 4779096.588],
                [4173451.354, 690369.375, 4758594.075], [4177796.064, 643026.700, 4761228.899],
                [4137659.549, 671837.337, 4791592.531], [4146940.228, 666982.151, 4784324.099],
                [4139407.506, 702700.227, 4786016.645]])
W = np.array([2.170137, 2.097755, 2.208968, 2.201671, 2.182928, 2.268808, 2.643404])
CTRL = [2, 3, 4, 6]   # points 3, 4, 5, 7 (bold in Table 8)


def _zeng(**kw):
    return estimate_transformation(SRC[CTRL], DST[CTRL], convention="coordinate_frame", exact=True,
                                   weights=W[CTRL], src_weights=W[CTRL], **kw)


def test_zeng2020_wtls_parameters_and_precision():
    e = _zeng()
    assert e.symmetric and e.dof == 5 and e.iterations <= 5
    tx, ty, tz, rx, ry, rz, ds = e.helmert.values
    # Table 10: θx −1.109526838″, θy 0.920338884″, θz 1.079870444″; λ 1.0000062604; t 639.3602 / 72.4921 / 412.2363 m
    np.testing.assert_allclose([rx, ry, rz], [-1.109526838, 0.920338884, 1.079870444], atol=5e-7)
    assert abs(ds - 6.2604) < 5e-5
    np.testing.assert_allclose([tx, ty, tz], [639.3602, 72.4921, 412.2363], atol=5e-5)
    assert abs(e.sigma0 - 0.0579705587) < 1e-8          # published σ (Felus–Burtch: …589)
    # σ: scale 0.8265e-6; Gibbs-vector σ (0.5939, 0.6482, 0.5187)e-6 ≈ half the rotation angle σ (small angles)
    assert abs(e.sigma[6] - 0.8265) < 5e-5
    np.testing.assert_allclose(e.sigma[3:6], 2 * np.array([0.5939, 0.6482, 0.5187]) * 1e-6 / ARCSEC, atol=5e-4)
    # Table 12 predicted errors e (observed − true) = −(adjusted − observed)
    e12_src = np.array([[0.0119, 0.0379, -0.0089], [-0.0268, -0.0127, 0.0192], [0.0198, -0.0206, -0.0063], [-0.0040, -0.0041, -0.0034]])
    np.testing.assert_allclose(-e.corrections_src, e12_src, atol=5e-5)
    np.testing.assert_allclose(-e.corrections_dst, -e12_src, atol=5e-5)


def test_zeng2020_translation_sigma_at_centroid():
    # the published translation σ (±0.0270 m) refers to the centroid; with the MB pivot we reproduce it,
    # rotation, scale and σ0 are unchanged
    e, p = _zeng(), _zeng(pivot="centroid")
    np.testing.assert_allclose(p.sigma[:3], 0.0270, atol=5e-5)
    np.testing.assert_allclose(p.helmert.values[3:], e.helmert.values[3:], atol=1e-7)
    assert abs(p.sigma0 - e.sigma0) < 1e-9


def test_without_source_weights_is_gauss_markov_and_large_source_weights_converge_to_it():
    a = estimate_transformation(SRC, DST, convention="cf", weights=W)
    b = estimate_transformation(SRC, DST, convention="cf", weights=W, src_weights=W * 1e10)
    assert not a.symmetric and a.corrections_src is None
    np.testing.assert_allclose(b.helmert.values, a.helmert.values, atol=1e-6)
    assert abs(a.sigma0 - b.sigma0) < 1e-8
    np.testing.assert_allclose(a.corrections_dst, -a.residuals, atol=1e-8)


def test_symmetric_adjustment_is_reversible():
    f = estimate_transformation(SRC, DST, convention="cf", exact=True, weights=W, src_weights=W)
    b = estimate_transformation(DST, SRC, convention="cf", exact=True, weights=W, src_weights=W)
    back = b.helmert.apply(f.helmert.apply(SRC, exact=True), exact=True)
    assert np.abs(back - SRC).max() < 1e-7
    assert abs(f.sigma0 - b.sigma0) < 1e-9


def _net(n, rng):
    return np.array([geodetic_to_geocentric(30 + rng.uniform(-0.5, 0.5), 114 + rng.uniform(-0.5, 0.5), rng.uniform(0, 500), "WGS84")
                     for _ in range(n)])


TRUE = Helmert(-35.2, 110.7, 62.4, 1.5, -2.2, 0.8, 4.1, convention="coordinate_frame")


def test_monte_carlo_variance_factor_with_noisy_source():
    rng = np.random.default_rng(7)
    s = _net(8, rng)
    t = TRUE.apply(s, exact=True)
    w = np.full(8, 1 / 0.01 ** 2)
    gh, ols = [], []
    for _ in range(200):
        so, to = s + rng.normal(0, 0.01, s.shape), t + rng.normal(0, 0.01, s.shape)
        gh.append(estimate_transformation(so, to, convention="cf", exact=True, weights=w, src_weights=w, sigma_known=True).sigma0 ** 2)
        ols.append(estimate_transformation(so, to, convention="cf", exact=True, weights=w, sigma_known=True).sigma0 ** 2)
    # E[σ̂0²] = 1 when the source noise is modelled; ignoring σ_s = σ_t doubles it
    assert 0.9 < np.mean(gh) < 1.1
    assert 1.8 < np.mean(ols) < 2.2


def test_snooping_removes_exactly_the_blunder_point():
    rng = np.random.default_rng(11)
    s = _net(12, rng)
    t = TRUE.apply(s) + rng.normal(0, 0.005, s.shape)
    w = np.full(12, 1 / 0.005 ** 2)
    clean = snoop_transformation(s, t, convention="cf", weights=w, sigma_known=True)
    assert clean.removed == [] and clean.global_test["passed"]
    assert clean.test == "w" and abs(clean.test_critical - 3.2905) < 1e-3
    tb = t.copy()
    tb[5, 2] += 0.05                                     # 10σ on Z of point 6
    plain = estimate_transformation(s, tb, convention="cf", weights=w, sigma_known=True)
    assert np.unravel_index(np.argmax(np.abs(plain.test_statistics)), (12, 3)) == (5, 2)
    assert not plain.global_test["passed"]
    e = snoop_transformation(s, tb, convention="cf", weights=w, sigma_known=True, names=[f"K{i + 1}" for i in range(12)])
    assert [r["name"] for r in e.removed] == ["K6"] and e.removed[0]["component"] == "Z"
    assert e.removed[0]["statistic"] > 3.29 and 40 < e.removed[0]["misfit_final_mm"][2] < 60
    assert len(e.residuals) == 11 and e.global_test["passed"]
    z = np.abs(e.helmert.values - TRUE.values) / e.sigma
    assert z.max() < 3.5


def test_tau_test_on_real_data_finds_no_outlier():
    # Grafarend–Awange 7 points, relative weights (Table 9) → Pope τ with σ̂0; max |τ| 2.01 < τ_c(15, 0.001)
    e = snoop_transformation(SRC, DST, convention="cf", exact=True, weights=W, src_weights=W, names=NAMES)
    assert e.removed == [] and e.test == "tau" and e.dof == 14
    assert 2.8 < e.test_critical < 2.9
    assert np.abs(e.test_statistics).max() < e.test_critical
    assert 0.0 < e.redundancy.min() and e.redundancy.max() < 1.0


def test_snooping_keeps_minimum_redundancy():
    rng = np.random.default_rng(3)
    s = _net(4, rng)
    t = TRUE.apply(s)
    t[0] += [3.0, -2.0, 1.0]
    t[1] += [-2.0, 3.0, -1.0]
    e = snoop_transformation(s, t, convention="cf")
    assert len(e.residuals) >= 3 and e.dof >= 1


def test_csv_symmetric_snooping_and_markdown():
    rng = np.random.default_rng(5)
    s = _net(9, rng)
    t = TRUE.apply(s) + rng.normal(0, 0.004, s.shape)
    s = s + rng.normal(0, 0.004, s.shape)
    t[2, 0] += 0.08
    rows = ["name,xs,ys,zs,xt,yt,zt,sigma_mm,sigma_s_mm"] + [
        f"G{i + 1},{a[0]:.4f},{a[1]:.4f},{a[2]:.4f},{b[0]:.4f},{b[1]:.4f},{b[2]:.4f},4,4" for i, (a, b) in enumerate(zip(s, t))]
    out = estimate_from_text("\n".join(rows), convention="coordinate_frame", symmetric=True, snoop=True)
    assert out["symmetric"] and out["sigma_known"] and out["test"] == "w"
    assert [r["name"] for r in out["removed"]] == ["G3"]
    assert "剔除的公共点" in out["markdown"] and "对称平差" in out["markdown"] and "vsX/mm" in out["markdown"]
    assert out["n_input_points"] == 9 and out["n_points"] == 8
    # absolute weights (σ in mm): σ̂0 is a dimensionless variance factor, never reported as millimetres
    assert out["sigma0_mm"] is None and 0.3 < out["variance_factor"] < 2.0 and out["weights_absolute"]
    assert "无量纲" in out["markdown"]
    # without source weights: same precision as the target, noted
    rows2 = [r.rsplit(",", 1)[0] for r in rows]
    rows2[0] = "name,xs,ys,zs,xt,yt,zt,sigma_mm"
    out2 = estimate_from_text("\n".join(rows2), convention="coordinate_frame", symmetric=True)
    assert out2["notes"] and out2["sigma_known"]
    with pytest.raises(DatumTransformError):
        estimate_from_text("\n".join(rows[:2] + [rows[2].rsplit(",", 2)[0] + ",,"]), symmetric=True)
    with pytest.raises(DatumTransformError):
        estimate_from_text("\n".join(rows), dst_sigma_mm=-1)


def test_cli_and_api_options(tmp_path, capsys):
    from ctrlnet.helmert_cli import main
    rng = np.random.default_rng(9)
    s = _net(8, rng)
    t = TRUE.apply(s) + rng.normal(0, 0.003, s.shape)
    t[4, 1] -= 0.06
    csv_text = "name,xs,ys,zs,xt,yt,zt\n" + "".join(
        f"C{i + 1},{a[0]:.4f},{a[1]:.4f},{a[2]:.4f},{b[0]:.4f},{b[1]:.4f},{b[2]:.4f}\n" for i, (a, b) in enumerate(zip(s, t)))
    p = tmp_path / "c.csv"
    p.write_text(csv_text, encoding="utf-8")
    assert main(["estimate", str(p), "--convention", "cf", "--dst-sigma-mm", "3", "--snoop", "--report", str(tmp_path / "r.md")]) == 0
    out = json.loads(capsys.readouterr().out)["epsg"]
    assert out["test"] == "w" and [r["name"] for r in out["removed"]] == ["C5"]
    assert "Baarda w" in (tmp_path / "r.md").read_text(encoding="utf-8")
    assert main(["estimate", str(p), "--convention", "cf", "--symmetric", "--src-sigma-mm", "3", "--dst-sigma-mm", "3",
                 "--sigma-unknown"]) == 0
    out = json.loads(capsys.readouterr().out)["epsg"]
    assert out["symmetric"] and out["test"] == "tau" and out["removed"] == []

    from fastapi.testclient import TestClient
    from ctrlnet.webmap.app import create_app
    from mixed_fixtures import build
    db = tmp_path / "g.sqlite"
    build("gnss", db)
    c = TestClient(create_app(db))
    r = c.post("/api/helmert/estimate", json={"text": csv_text, "convention": "coordinate_frame", "snoop": True,
                                              "dst_sigma_mm": 3, "symmetric": True, "src_sigma_mm": 1})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["symmetric"] and [x["name"] for x in d["removed"]] == ["C5"] and d["global_test"] is not None
    assert c.post("/api/helmert/estimate", json={"text": csv_text, "alpha": 0.9}).status_code == 422
    assert c.post("/api/helmert/estimate", json={"text": csv_text, "dst_sigma_mm": "x"}).status_code == 422


def test_errors():
    with pytest.raises(HelmertError):
        estimate_transformation(SRC, DST, src_weights=np.zeros(7))
    with pytest.raises(HelmertError):
        estimate_transformation(SRC, DST, alpha=0.7)
    assert radians(1.0 / 3600.0) == pytest.approx(ARCSEC)
