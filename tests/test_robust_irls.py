"""Equivalent-weight robust estimation (IGG-III / Huber) for the combined, levelling and 3-D GNSS adjustments:
weight functions, standardized residuals with the redundancy components, per-iteration factors, comparison with
Baarda data snooping, recovery of the blunder-free solution (synthetic L34 project, Ghilani 12.1 / 17.8 data)."""
from __future__ import annotations

import json
from math import pi

import numpy as np
import pytest
from fastapi.testclient import TestClient

from ctrlnet.hybrid import adjust_hybrid, hybrid_report_markdown
from ctrlnet.measured import MeasuredDataError, measured_report_markdown, robust_kwargs, run_measured_adjustment
from ctrlnet.measured_networks import adjust_gnss3d_measured, adjust_leveling_measured, network_report_markdown
from ctrlnet.robust_irls import (HUBER_C, IGG3_K0, IGG3_K1, RobustError, equivalent_cov, irls, ls_redundancy,
                                 standardized, weight_factor)

from mixed_fixtures import HYB_CRS, _load, build, build_hybrid, hybrid_synthetic


# --- weight functions (formulas of 周江文 1989 / 杨元喜 1994; Huber 1981) --------------------------------------

def test_igg3_weight_function_pieces():
    assert (IGG3_K0, IGG3_K1, HUBER_C) == (1.5, 3.0, 1.345)
    u = np.array([0.0, 1.5, 2.25, 2.9, 3.0, 3.01, 10.0, -2.25])
    w = weight_factor(u, "igg3")
    assert w[0] == 1.0 and w[1] == 1.0
    assert w[2] == pytest.approx((1.5 / 2.25) * ((3.0 - 2.25) / 1.5) ** 2) == pytest.approx(1 / 6)
    assert w[3] == pytest.approx((1.5 / 2.9) * ((3.0 - 2.9) / 1.5) ** 2)
    assert w[4] == 0.0 and w[5] == 0.0 and w[6] == 0.0
    assert w[7] == w[2]  # symmetric
    cust = weight_factor(np.array([2.0, 3.0, 4.5, 5.0]), "igg3", k0=2.0, k1=4.5)  # user-set pair
    assert list(cust[:1]) == [1.0] and cust[1] == pytest.approx((2.0 / 3.0) * ((4.5 - 3.0) / 2.5) ** 2) and cust[3] == 0.0


def test_huber_weight_function():
    w = weight_factor(np.array([0.5, 1.345, 2.69, -5.38]), "huber")
    assert list(w[:2]) == [1.0, 1.0] and w[2] == pytest.approx(0.5) and w[3] == pytest.approx(0.25)


# --- standardized residuals -----------------------------------------------------------------------------------

def _random_system(seed=3, m=9, u=3):
    rng = np.random.default_rng(seed)
    A = rng.normal(size=(m, u))
    B = rng.normal(size=(m, m))
    Q0 = B @ B.T / m + np.eye(m) * 0.5
    return A, Q0, rng


def test_standardized_equals_baarda_w_for_ls_and_stays_finite_when_downweighted():
    A, Q0c, rng = _random_system()
    Q0 = np.diag(np.diag(Q0c))  # uncorrelated observations: Baarda's w_i = v_i / σ(v_i)
    P = np.linalg.inv(Q0)
    L = rng.normal(size=9)
    Qx = np.linalg.inv(A.T @ P @ A)
    v = L - A @ (Qx @ A.T @ P @ L)
    Qv = Q0 - A @ Qx @ A.T
    w = (P @ v) / np.sqrt(np.diag(P @ Qv @ P))
    z = standardized(A, v, Q0, np.ones(9))
    assert np.allclose(z, w)  # P̄ = P: Baarda's w, i.e. the redundancy numbers are inside
    Pc = np.linalg.inv(Q0c)  # correlated: z_i = v_i / σ(v_i) of the same residual vector
    vc = L - A @ (np.linalg.inv(A.T @ Pc @ A) @ A.T @ Pc @ L)
    Qvc = Q0c - A @ np.linalg.inv(A.T @ Pc @ A) @ A.T
    assert np.allclose(standardized(A, vc, Q0c, np.ones(9)), vc / np.sqrt(np.diag(Qvc)))
    r = ls_redundancy(A, Q0)
    assert r.sum() == pytest.approx(9 - 3) and np.all((r >= 0) & (r <= 1))
    # strongly down-weighted rows: textbook Q0 − A Qx(P̄) Aᵀ would be indefinite; the exact formula never is
    g = np.ones(9)
    g[[1, 4]] = 1e-10
    Pb = np.linalg.inv(equivalent_cov(Q0, g))
    Qxb = np.linalg.inv(A.T @ Pb @ A)
    M = np.eye(9) - A @ Qxb @ A.T @ Pb
    Qv_exact = M @ Q0 @ M.T
    assert np.diag(Qv_exact).min() > 0
    zb = standardized(A, M @ L, Q0, g)
    assert np.all(np.isfinite(zb))


def test_equivalent_cov_scales_blocks():
    Q0 = np.diag([1.0, 4.0, 9.0])
    Qb = equivalent_cov(Q0, np.array([1.0, 0.25, 0.25]))
    assert Qb[0, 0] == 1.0 and Qb[1, 1] == pytest.approx(16.0) and Qb[2, 2] == pytest.approx(36.0)


def test_irls_rejects_bad_parameters():
    with pytest.raises(RobustError):
        irls(lambda g: {}, 1, ["a"], method="igg3", k0=3.0, k1=1.0)
    with pytest.raises(RobustError):
        irls(lambda g: {}, 1, ["a"], method="nonsense")
    with pytest.raises(MeasuredDataError):
        robust_kwargs({"k0": 2.0, "k1": 2.0})
    with pytest.raises(MeasuredDataError):
        robust_kwargs({"c": -1})
    with pytest.raises(MeasuredDataError):
        robust_kwargs({"scale": "x"})
    assert robust_kwargs(None) == {"k0": 1.5, "k1": 3.0, "c": 1.345, "scale": "prior", "engine": "irls"}


# --- combined adjustment: the L34 levelling blunder and others -----------------------------------------------

def _hybrid(seed=7, blunder=None, **kw):
    pts, rows = hybrid_synthetic(seed=seed, blunder=blunder)
    return adjust_hybrid(pts, rows, crs=HYB_CRS, zeta="plane", **kw)


def _max_diff_mm(points_a, points_b):
    pb = {p["name"]: p for p in points_b}
    return max(abs(p[k] - pb[p["name"]][k]) * 1000 for p in points_a for k in ("E", "N", "h")
               if p.get(k) is not None and pb[p["name"]].get(k) is not None)


@pytest.mark.parametrize("blunder", [("L34", 0.030), ("G45", 0.060), ("A643", 15 * pi / 648000)])
def test_igg3_locates_blunder_and_recovers_the_blunder_free_solution(blunder):
    clean = _hybrid()
    r = _hybrid(blunder=blunder, robust="igg3")
    rb = r["robust"]
    assert rb["method"] == "igg3" and rb["converged"] and rb["k0"] == 1.5 and rb["k1"] == 3.0
    assert rb["rejected"] == [blunder[0]] == r["snooping"]["removed"]  # agrees with Baarda
    assert rb["comparison"]["agree"] and rb["comparison"]["only_baarda"] == [] and rb["comparison"]["only_robust"] == []
    stats = {o["id"]: o for o in rb["observations"]}
    assert stats[blunder[0]]["status"] == "rejected" and stats[blunder[0]]["weight"] == 0.0
    assert stats[blunder[0]]["z_initial"] > 3.0 and 0.0 < stats[blunder[0]]["redundancy"] <= 1.0
    robust_pts = [dict(name=p["name"], **{k: p[k] for k in ("E", "N", "h") if k in p}) for p in rb["points"]]
    ls_blunder = _hybrid(blunder=blunder, max_remove=0)["points"]
    d_rob, d_ls = _max_diff_mm(robust_pts, clean["points"]), _max_diff_mm(ls_blunder, clean["points"])
    assert d_ls > 2.0 and d_rob < 0.5 * d_ls  # LS is pulled by the blunder; the robust solution is near the clean one
    assert d_rob < 3.0
    assert rb["comparison"]["robust_vs_baarda"]["max_mm"] < 0.5  # == the Baarda (blunder removed) solution


def test_l34_iterations_report_weight_factors_and_converge():
    rb = _hybrid(blunder=("L34", 0.030), robust="igg3")["robust"]
    it = rb["iterations"]
    assert [h["iteration"] for h in it] == list(range(1, len(it) + 1)) and rb["n_iterations"] == len(it)
    assert it[0]["phase"] == "huber" and it[-1]["phase"] == "igg3" and rb["warm_start"]
    assert any("L34" in h["factors"] for h in it) and it[-1]["factors"]["L34"] == 0.0
    assert it[-1]["max_weight_change"] <= 1e-6 and it[-1]["n_rejected"] == 1
    assert "L34" in rb["weights"] and rb["weights"]["L34"] == 0.0


def test_huber_downweights_but_does_not_reject():
    clean = _hybrid()
    r = _hybrid(blunder=("L34", 0.030), robust="huber")
    rb = r["robust"]
    assert rb["method"] == "huber" and rb["c"] == 1.345 and rb["k0"] is None and rb["converged"]
    assert rb["rejected"] == [] and "L34" in rb["downweighted"]
    w = {o["id"]: o for o in rb["observations"]}["L34"]["weight"]
    assert 0.0 < w < 0.6
    ls = _hybrid(blunder=("L34", 0.030), max_remove=0)["points"]
    robust_pts = [dict(name=p["name"], **{k: p[k] for k in ("E", "N", "h") if k in p}) for p in rb["points"]]
    assert _max_diff_mm(robust_pts, clean["points"]) < _max_diff_mm(ls, clean["points"])
    assert rb["comparison"]["agree"] is False and rb["comparison"]["baarda_removed"] == ["L34"]
    assert "L34" not in rb["comparison"]["robust_downweighted_not_baarda"]  # Baarda removed it
    assert set(rb["comparison"]["robust_downweighted_not_baarda"]) <= set(rb["downweighted"])


def test_clean_data_changes_little():
    r = _hybrid(robust="igg3")
    assert r["robust"]["rejected"] == [] and r["robust"]["comparison"]["robust_vs_ls"]["max_mm"] < 0.5


def test_custom_thresholds_are_recorded_and_used():
    r = _hybrid(blunder=("L34", 0.030), robust="igg3", robust_k0=2.0, robust_k1=4.5)
    rb = r["robust"]
    assert (rb["k0"], rb["k1"]) == (2.0, 4.5) and rb["converged"]
    with pytest.raises(Exception, match="k0"):
        _hybrid(robust="igg3", robust_k0=3.0, robust_k1=2.0)


def test_mad_scale_option():
    rb = _hybrid(blunder=("L34", 0.030), robust="igg3", robust_scale="mad")["robust"]
    assert rb["scale_mode"] == "mad" and rb["iterations"][0]["scale"] != 1.0 and "L34" in (rb["rejected"] + rb["downweighted"])


def test_unseparable_blunder_falls_back_to_huber_without_failing():
    # D46: P6's position is fixed by three distances only; the blunder is spread over them and IGG-III flips
    # between rejecting all three and none -> Huber solution, flagged
    r = _hybrid(blunder=("D46", 0.05), robust="igg3")
    rb = r["robust"]
    assert rb["converged"] and rb["fallback"] == "huber" and rb["rejected"] == []
    assert {"D46", "D65", "D36"} <= set(rb["downweighted"])
    md = hybrid_report_markdown(r)
    assert "回退为 Huber" in md


def test_robust_does_not_change_ls_and_baarda_results():
    plain = _hybrid(blunder=("L34", 0.030))
    withr = _hybrid(blunder=("L34", 0.030), robust="igg3")
    assert plain["points"] == withr["points"] and plain["snooping"] == withr["snooping"]
    assert "robust" not in plain


# --- stand-alone levelling (Ghilani Example 12.1) and 3-D GNSS (Section 17.8) --------------------------------

def _lev_inputs(blunder=None):
    lev = _load("ghilani_example_12_1.json")
    pts = [{"name": "A", "H": 437.596, "fixed": True}] + [{"name": n, "H": None} for n in "BCD"]
    obs = [dict(o, value_m=o["dh"]) for o in lev["observations"]]
    if blunder:
        for o in obs:
            if o["id"] == blunder[0]:
                o["dh"] += blunder[1]
    return pts, obs


@pytest.mark.parametrize("blunder", [("DA", 0.030), ("AC", 0.060)])
def test_levelling_robust_matches_baarda_and_recovers(blunder):
    pts, clean_obs = _lev_inputs()
    clean = {p["name"]: p["H"] for p in adjust_leveling_measured(pts, clean_obs)["points"]}
    pts, obs = _lev_inputs(blunder)
    r = adjust_leveling_measured(pts, obs, robust="igg3")
    rb = r["robust"]
    assert rb["rejected"] == [blunder[0]] == r["snooping"]["removed"] and rb["comparison"]["agree"] and rb["converged"]
    d_rob = max(abs(p["H"] - clean[p["name"]]) * 1000 for p in rb["points"])
    ls = adjust_leveling_measured(pts, obs, max_remove=0)["points"]
    d_ls = max(abs(p["H"] - clean[p["name"]]) * 1000 for p in ls)
    assert d_ls > 6.0 and d_rob < 0.3 * d_ls
    h = adjust_leveling_measured(pts, obs, robust="huber")["robust"]
    assert h["rejected"] == [] and blunder[0] in h["downweighted"]


def test_levelling_blunder_in_a_tiny_loop_is_reported_honestly():
    # AB +40 mm: AB and DA cannot be separated with 3 redundant observations; IGG-III falls back to Huber (flagged)
    # and the result is still closer to the clean solution than least squares
    pts, clean_obs = _lev_inputs()
    clean = {p["name"]: p["H"] for p in adjust_leveling_measured(pts, clean_obs)["points"]}
    pts, obs = _lev_inputs(("AB", 0.040))
    r = adjust_leveling_measured(pts, obs, robust="igg3")
    rb = r["robust"]
    assert r["snooping"]["removed"] == ["AB"] and rb["converged"]
    d_rob = max(abs(p["H"] - clean[p["name"]]) * 1000 for p in rb["points"])
    d_ls = max(abs(p["H"] - clean[p["name"]]) * 1000 for p in adjust_leveling_measured(pts, obs, max_remove=0)["points"])
    assert d_rob < d_ls
    assert rb["fallback"] == "huber" or rb["rejected"] == ["AB"]


def test_levelling_weighted_and_free_support_robust():
    """Weighted / free datums keep the inner constraint and σ_H rows at unit weight during IRLS."""
    pts, obs = _lev_inputs()
    pts[0].update(fixed=False, sigma_H=0.002)
    r = adjust_leveling_measured(pts, obs, datum="weighted", robust="igg3")
    assert r["datum"] == "weighted" and r["robust"]["converged"]
    assert all(o["id"][0] != "H" for o in r["robust"]["observations"])  # constraint rows are not reweighted
    free_pts = [{"name": p["name"], "H": p.get("H"), "fixed": False} for p in _lev_inputs()[0]]
    r2 = adjust_leveling_measured(free_pts, obs, datum="free", robust="igg3")
    assert r2["datum"] == "free" and r2["robust"]["converged"] and r2["dof"] == 3


def _gnss_inputs(blunder=None):
    g = _load("ghilani_section_17_8_gps.json")
    ex = g["expected"]["XYZ"]
    pts = [{"name": p["name"], "X": p["X"], "Y": p["Y"], "Z": p["Z"], "fixed": True} if p.get("fixed")
           else {"name": p["name"], "X": round(ex[p["name"]][0]), "Y": round(ex[p["name"]][1]), "Z": round(ex[p["name"]][2])}
           for p in g["points"]]
    obs = []
    for b in g["baselines"]:
        d = {"id": b["id"], "from": b["from"], "to": b["to"], "dX": b["dX"], "dY": b["dY"], "dZ": b["dZ"], "cov": b["cov"]}
        if blunder and b["id"] == blunder[0]:
            d["dZ"] += blunder[1]
        obs.append(d)
    return pts, obs


def _xyz(points):
    return {p["name"]: np.array([p["X"], p["Y"], p["Z"]]) for p in points}


@pytest.mark.parametrize("blunder", [("FC", 0.08), ("AE", 0.10), ("BD", 0.06)])
def test_gnss_robust_matches_baarda_and_beats_least_squares(blunder):
    pts, obs = _gnss_inputs()
    clean = _xyz(adjust_gnss3d_measured(pts, obs)["points"])
    pts, obs = _gnss_inputs(blunder)
    r = adjust_gnss3d_measured(pts, obs, robust="igg3")
    rb = r["robust"]
    assert rb["rejected"] == [blunder[0]] == r["snooping"]["removed"] and rb["comparison"]["agree"] and rb["converged"]
    d_rob = max(np.abs(v - clean[n]).max() for n, v in _xyz(rb["points"]).items()) * 1000
    ls = _xyz(adjust_gnss3d_measured(pts, obs, max_remove=0)["points"])
    d_ls = max(np.abs(v - clean[n]).max() for n, v in ls.items()) * 1000
    assert d_rob < d_ls and d_rob < 10.0  # one factor per baseline (3 rows share it)
    owners = {o["id"]: o for o in rb["observations"]}
    assert owners[blunder[0]]["weight"] == 0.0 and owners[blunder[0]]["z_initial"] > 3.0


def test_gnss_huber_downweights_the_blunder():
    pts, obs = _gnss_inputs(("FC", 0.08))
    rb = adjust_gnss3d_measured(pts, obs, robust="huber")["robust"]
    assert rb["rejected"] == [] and "FC" in rb["downweighted"]
    assert {o["id"]: o for o in rb["observations"]}["FC"]["weight"] < 0.5


# --- store / API / CLI / reports / web ---------------------------------------------------------------------------

def test_store_api_cli_and_reports(tmp_path, capsys):
    from ctrlnet.cli import adjust_main
    from ctrlnet.webmap.app import create_app
    db = tmp_path / "h.sqlite"
    build_hybrid(db, seed=7, blunder=("L34", 0.030))
    r = run_measured_adjustment(db, "base", model="hybrid", zeta="plane", robust="igg3")
    assert r["robust"]["rejected"] == ["L34"] and r["snooping"]["removed"] == ["L34"]
    r2 = run_measured_adjustment(db, "base", model="hybrid", zeta="plane", robust="igg3", robust_params={"k0": 2.0, "k1": 4.5})
    assert (r2["robust"]["k0"], r2["robust"]["k1"]) == (2.0, 4.5)  # other parameters are not served from the cache
    md = measured_report_markdown(r) if r.get("network_type") != "hybrid" else hybrid_report_markdown(r)
    for needle in ("稳健估计（IGG-III", "每次迭代的权因子", "L34", "与 Baarda 数据探测对照", "k0 = 1.50, k1 = 3.00"):
        assert needle in md, needle
    with TestClient(create_app(db, thesis_db=tmp_path / "t.sqlite")) as client:
        base = {"scenario": "base", "model": "hybrid", "zeta": "plane", "robust": "igg3"}
        body = client.get("/api/adjust/measured", params=base).json()
        assert body["robust"]["rejected"] == ["L34"]
        body = client.get("/api/adjust/measured", params=dict(base, robust_k0=2.0, robust_k1=4.5)).json()
        assert body["robust"]["k1"] == 4.5
        assert client.get("/api/adjust/measured", params=dict(base, robust_k0=4.0, robust_k1=3.0)).status_code == 422
        assert client.get("/api/adjust/measured", params=dict(base, robust_scale="zzz")).status_code == 422
        mdres = client.get("/api/adjust/measured", params=dict(base, format="md"))
        assert mdres.status_code == 200 and "稳健估计" in mdres.text
        page = client.get("/").text
        for el in ("measured-robust-k0", "measured-robust-k1", "measured-robust-c", "measured-robust-scale", "measured-robust-detail"):
            assert f'id="{el}"' in page
        js = client.get("/static/app.js").text
        assert "renderRobust" in js and "robust_" in js
    out = tmp_path / "r.json"
    assert adjust_main(["--project", str(db), "--measured", "--model", "hybrid", "--zeta", "plane", "--robust", "huber",
                        "--robust-c", "1.0", "--out", str(out)]) in (0, None)
    cli = json.loads(out.read_text(encoding="utf-8"))
    assert cli["robust"]["method"] == "huber" and cli["robust"]["c"] == 1.0


def test_separate_levelling_in_a_project_and_planar_enrichment(tmp_path):
    db = tmp_path / "m.sqlite"
    build("mixed", db)
    r = run_measured_adjustment(db, "base", robust="huber", robust_params={"c": 1.0})
    assert r["robust"]["c"] == 1.0 and r["robust"]["iterations"][0]["factors"]
    assert r["components"][0]["robust"]["c"] == 1.0
    assert "稳健估计（Huber" in measured_report_markdown(r)
    db2 = tmp_path / "l.sqlite"
    build("leveling", db2)
    lev = run_measured_adjustment(db2, "base", robust="igg3")
    assert lev["network_type"] == "leveling" and lev["robust"]["method"] == "igg3"
    assert "稳健估计（IGG-III" in network_report_markdown(lev)
    db3 = tmp_path / "g.sqlite"
    build("gnss", db3)
    gnss = run_measured_adjustment(db3, "base", robust="igg3")
    assert gnss["robust"]["comparison"]["robust_vs_ls"]["max_mm"] >= 0.0


def test_network_cli_robust(tmp_path, capsys):
    from ctrlnet.cli import network_main
    out = tmp_path / "n.json"
    assert network_main(["data/reference/ghilani_section_17_8_gps.json", "--robust", "igg3", "--robust-k0", "1.2",
                         "--robust-k1", "3.5", "--format", "json", "--out", str(out)]) == 0
    rb = json.loads(out.read_text(encoding="utf-8"))["robust"]
    assert (rb["method"], rb["k0"], rb["k1"]) == ("igg3", 1.2, 3.5) and rb["iterations"]
    md = tmp_path / "n.md"
    assert network_main(["data/reference/ghilani_example_12_1.json", "--robust", "huber", "--format", "md", "--out", str(md)]) == 0
    assert "稳健估计（Huber" in md.read_text(encoding="utf-8")
    assert network_main(["data/reference/ghilani_example_12_1.json", "--robust", "igg3", "--robust-k0", "5", "--robust-k1", "2"]) == 2
