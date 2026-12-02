"""Variance component estimation (Helmert rigorous / Förstner iterative) for the combined adjustment.

Checks, in order: the statistics against the literal block-diagonal textbook equations (Şahin et al. 1992, Yavuz 2011:
h_kk = n_k - 2 tr(N^-1 N_k) + tr((N^-1 N_k)^2), h_kj = tr(N^-1 N_j N^-1 N_k), c_k = v_k' P_k v_k); a two-group direct
observation case solved with plain arithmetic; unbiasedness of the rigorous estimator by simulation; the Förstner
fixed point against a numerical REML maximisation; negative variances, low-redundancy groups and the reference
group; recovery of known true factors from a deliberately mis-specified prior in the hybrid adjustment over many
seeds; the order with Baarda and robust estimation."""
from __future__ import annotations


import numpy as np
import pytest

from ctrlnet.hybrid import HybridError, adjust_hybrid, hybrid_report_markdown
from ctrlnet.varcomp import (GROUP_LABEL, KIND_GROUP, VarCompError, estimate_variance_components, quadratic_statistics,
                         vce_kwargs, vce_markdown)

from mixed_fixtures import HYB_CRS
from vce_fixtures import TRUE_FACTORS, vce_network


# --- helpers ------------------------------------------------------------------------------------------------

def _system(seed, sizes=(8, 10, 6), u=3):
    """Random linear model l = A x + e with block-diagonal nominal covariance (one block per group)."""
    rng = np.random.default_rng(seed)
    m = sum(sizes)
    A = rng.normal(size=(m, u))
    diag = np.concatenate([rng.uniform(0.5, 2.0, size=n) for n in sizes])
    Q0 = np.diag(diag)
    masks, i = {}, 0
    for k, n in enumerate(sizes):
        mk = np.zeros(m, dtype=bool)
        mk[i:i + n] = True
        masks[f"g{k}"] = mk
        i += n
    return rng, A, Q0, masks


def _residuals(A, Q, l):
    P = np.linalg.inv(Q)
    N = A.T @ P @ A
    return l - A @ np.linalg.solve(N, A.T @ P @ l)


def _make_solve(A, Q0, masks, l):
    def solve(f):
        scale = np.ones(len(l))
        for g, mk in masks.items():
            scale[mk] = f[g]
        Q = Q0 * scale[:, None]
        return {"A": A, "v": _residuals(A, Q, l), "Q0": Q0, "masks": masks}
    return solve


# --- statistics vs. the literal textbook formulas ------------------------------------------------------------

def test_helmert_statistics_equal_literal_textbook_block_diagonal_formulas():
    rng, A, Q0, masks = _system(1)
    l = rng.normal(size=A.shape[0]) * 0.7
    f = {g: 1.0 for g in masks}
    v = _residuals(A, Q0, l)
    st = quadratic_statistics(A, v, Q0, masks, f, list(masks))
    # textbook form: N = sum N_k, N_k = A_k' P_k A_k, P_k = Q_k^-1
    P = np.linalg.inv(Q0)
    N = A.T @ P @ A
    Ninv = np.linalg.inv(N)
    Nk = {g: A[mk].T @ P[np.ix_(mk, mk)] @ A[mk] for g, mk in masks.items()}
    names = list(masks)
    for a, g in enumerate(names):
        nk = int(masks[g].sum())
        for b, h in enumerate(names):
            lit = np.trace(Ninv @ Nk[h] @ Ninv @ Nk[g]) + (nk - 2.0 * np.trace(Ninv @ Nk[g]) if g == h else 0.0)
            assert st["H"][a, b] == pytest.approx(lit, rel=1e-10, abs=1e-12)
        c = float(v[masks[g]] @ P[np.ix_(masks[g], masks[g])] @ v[masks[g]])
        assert st["q"][a] == pytest.approx(c, rel=1e-10)
        assert st["T"][g] == pytest.approx(c, rel=1e-10)
        assert st["r"][g] == pytest.approx(nk - np.trace(Ninv @ Nk[g]), rel=1e-10)  # group redundancy
    assert sum(st["r"].values()) == pytest.approx(A.shape[0] - A.shape[1])  # redundancies sum to the dof
    assert sum(st["H"].sum(axis=0)) == pytest.approx(A.shape[0] - A.shape[1])  # sum_k h_kj = r_j-related identity
    # rows of H sum to r_g:  sum_j h_gj = r_g  (since sum_j V_j = C)
    assert np.allclose(st["H"].sum(axis=1), [st["r"][g] for g in names])


def test_two_group_direct_observations_by_hand():
    # one unknown x observed 5 times (group a) and 3 times (group b); a priori variance 1 everywhere
    ya = np.array([10.0, 10.4, 9.8, 10.6, 10.2])
    yb = np.array([11.0, 11.9, 10.4])
    y = np.concatenate([ya, yb])
    A = np.ones((8, 1))
    Q0 = np.eye(8)
    masks = {"a": np.arange(8) < 5, "b": np.arange(8) >= 5}
    v = _residuals(A, Q0, y)
    # plain-arithmetic Helmert system: a_k = n_k / n
    n_a, n_b, n = 5, 3, 8
    xhat = y.mean()
    ca = float(np.sum((ya - xhat) ** 2))
    cb = float(np.sum((yb - xhat) ** 2))
    a_a, a_b = n_a / n, n_b / n
    h_aa, h_bb, h_ab = n_a - 2 * a_a + a_a ** 2, n_b - 2 * a_b + a_b ** 2, a_a * a_b
    det = h_aa * h_bb - h_ab ** 2
    s_a = (ca * h_bb - cb * h_ab) / det
    s_b = (cb * h_aa - ca * h_ab) / det
    st = quadratic_statistics(A, v, Q0, masks, {"a": 1.0, "b": 1.0}, ["a", "b"])
    s = np.linalg.solve(st["H"], st["q"])
    assert s == pytest.approx([s_a, s_b], rel=1e-10)
    # Förstner ratio: sigma_k^2 = c_k / (n_k - a_k)
    assert st["T"]["a"] / st["r"]["a"] == pytest.approx(ca / (n_a - a_a))
    assert st["T"]["b"] / st["r"]["b"] == pytest.approx(cb / (n_b - a_b))
    out = estimate_variance_components(lambda f: _make_solve(A, Q0, masks, y)(f), ["a", "b"], method="helmert",
                                       min_redundancy=0.5)
    assert out["converged"]
    fa, fb = out["factors"]["a"], out["factors"]["b"]
    # at the fixed point the Helmert equation holds with the converged weights: s = 1
    assert all(abs(v_ - 1.0) < 1e-4 for v_ in out["final_s"].values())
    assert fa > 0 and fb > 0


def test_rigorous_helmert_step_is_unbiased_at_the_true_factors():
    rng, A, Q0, masks = _system(5)
    truth = {"g0": 0.5, "g1": 3.0, "g2": 1.5}
    scale = np.ones(A.shape[0])
    for g, mk in masks.items():
        scale[mk] = truth[g]
    Q = Q0 * scale[:, None]
    L = np.linalg.cholesky(Q)
    acc, reps = [], 1500
    for _ in range(reps):
        l = L @ rng.normal(size=A.shape[0])
        v = _residuals(A, Q0, l)  # adjusted with the (wrong) a priori weights, as the estimator does
        # current model = a priori (f=1): the estimator estimates multipliers of the a priori blocks
        st = quadratic_statistics(A, v, Q0, masks, {g: 1.0 for g in masks}, list(masks))
        acc.append(np.linalg.solve(st["H"], st["q"]))
    acc = np.array(acc)
    se = acc.std(axis=0, ddof=1) / np.sqrt(reps)
    for i, g in enumerate(masks):
        assert abs(acc[:, i].mean() - truth[g]) < 4.0 * se[i], (g, acc[:, i].mean(), truth[g], se[i])


def _reml_neg_loglik(logf, A, Q0, masks, l):
    f = np.exp(logf)
    scale = np.ones(len(l))
    for k, mk in enumerate(masks.values()):
        scale[mk] = f[k]
    C = Q0 * scale[:, None]
    P = np.linalg.inv(C)
    N = A.T @ P @ A
    v = l - A @ np.linalg.solve(N, A.T @ P @ l)
    return 0.5 * (np.linalg.slogdet(C)[1] + np.linalg.slogdet(N)[1] + float(v @ P @ v))


def test_forstner_fixed_point_is_the_reml_solution():
    from scipy.optimize import minimize
    rng, A, Q0, masks = _system(11, sizes=(14, 16, 12))
    truth = np.array([0.6, 2.0, 1.2])
    scale = np.ones(A.shape[0])
    for k, mk in enumerate(masks.values()):
        scale[mk] = truth[k]
    l = np.sqrt(np.diag(Q0 * scale[:, None])) * rng.normal(size=A.shape[0])
    out = estimate_variance_components(_make_solve(A, Q0, masks, l), list(masks), method="forstner", tol=1e-10,
                                       max_iter=200)
    assert out["converged"]
    f_f = np.array([out["factors"][g] for g in masks])
    opt = minimize(_reml_neg_loglik, np.zeros(3), args=(A, Q0, masks, l), method="BFGS", options={"gtol": 1e-10})
    assert np.exp(opt.x) == pytest.approx(f_f, rel=1e-4)
    # rigorous Helmert gives a (slightly) different, also unbiased, estimate of the same order
    out_h = estimate_variance_components(_make_solve(A, Q0, masks, l), list(masks), method="helmert", tol=1e-10,
                                         max_iter=200)
    assert out_h["converged"]
    f_h = np.array([out_h["factors"][g] for g in masks])
    assert np.all(np.abs(np.log(f_h / f_f)) < 0.5)


# --- negative variance, low redundancy, reference group ------------------------------------------------------

def test_negative_helmert_estimate_is_clamped_frozen_and_reported():
    # group "tiny" has true variance ~0 (data fit perfectly) -> the unbiased estimator can go negative
    found = None
    for seed in range(60):
        rng, A, Q0, masks = _system(seed, sizes=(10, 4))
        scale = np.ones(A.shape[0])
        scale[masks["g1"]] = 1e-4
        l = np.sqrt(np.diag(Q0) * scale) * rng.normal(size=A.shape[0])
        out = estimate_variance_components(_make_solve(A, Q0, masks, l), list(masks), method="helmert",
                                           min_redundancy=0.5, floor=1e-2)
        if any(g["status"] in ("negative", "floor") for g in out["groups"]):
            found = out
            break
    assert found is not None, "no clamped group in 60 trials"
    bad = next(g for g in found["groups"] if g["status"] in ("negative", "floor"))
    assert bad["factor"] == pytest.approx(1e-2)
    assert any(h["frozen"] for h in found["history"])
    assert found["converged"]
    assert all(np.isfinite(g["factor"]) for g in found["groups"])
    md = "\n".join(vce_markdown(dict(found, prior=None, notes=[]), "##"))
    assert "取下限" in md


def test_group_with_too_little_redundancy_is_not_estimated():
    rng, A, Q0, masks = _system(3, sizes=(12, 12, 1), u=3)
    # the single observation of the third group has redundancy < 1 (it is mostly absorbed by x)
    l = rng.normal(size=A.shape[0])
    out = estimate_variance_components(_make_solve(A, Q0, masks, l), list(masks), method="helmert",
                                       min_redundancy=2.0)
    g2 = next(g for g in out["groups"] if g["group"] == "g2")
    assert g2["status"] == "low_redundancy" and g2["factor"] == 1.0 and g2["redundancy"] < 2.0
    assert out["factors"]["g0"] != 1.0
    assert out["converged"]
    # a lower limit lets the same group be estimated
    out2 = estimate_variance_components(_make_solve(A, Q0, masks, l), list(masks), method="forstner",
                                        min_redundancy=0.01)
    assert next(g for g in out2["groups"] if g["group"] == "g2")["status"] == "estimated"


def test_reference_group_stays_one_and_ratios_are_reported():
    rng, A, Q0, masks = _system(8, sizes=(20, 20, 20))
    truth = {"g0": 1.0, "g1": 4.0, "g2": 0.25}
    scale = np.ones(A.shape[0])
    for g, mk in masks.items():
        scale[mk] = truth[g]
    l = np.sqrt(np.diag(Q0) * scale) * rng.normal(size=A.shape[0])
    out = estimate_variance_components(_make_solve(A, Q0, masks, l), list(masks), method="helmert", reference="g0")
    by = {g["group"]: g for g in out["groups"]}
    assert by["g0"]["factor"] == 1.0 and by["g0"]["status"] == "reference"
    assert by["g1"]["ratio_to_reference"] == pytest.approx(by["g1"]["factor"])
    assert 2.0 < by["g1"]["factor"] < 8.0 and 0.1 < by["g2"]["factor"] < 0.6
    with pytest.raises(VarCompError):
        estimate_variance_components(_make_solve(A, Q0, masks, l), list(masks), reference="nope")
    with pytest.raises(VarCompError):
        estimate_variance_components(_make_solve(A, Q0, {"g0": masks["g0"] | masks["g1"] | masks["g2"]}, l), ["g0"],
                                     reference="g0")


def test_settings_validation():
    assert vce_kwargs(None)["method"] is None and vce_kwargs("none")["method"] is None
    k = vce_kwargs("Helmert", {"reference": "gnss3d", "min_redundancy": "3", "tol": 1e-3})
    assert k["method"] == "helmert" and k["reference"] == "gnss3d" and k["min_redundancy"] == 3.0
    for bad in (("mince", None), ("helmert", {"reference": "angles"}), ("helmert", {"min_redundancy": -1}),
                ("helmert", {"tol": "x"}), ("helmert", {"floor": 5})):
        with pytest.raises(VarCompError):
            vce_kwargs(*bad)
    pts, rows = vce_network(1)
    with pytest.raises(HybridError):
        adjust_hybrid(pts, rows, crs=HYB_CRS, vce="helmert", vce_params={"reference": "bogus"})
    with pytest.raises(HybridError):  # reference group not in the observations
        adjust_hybrid(pts, [r for r in rows if r["kind"] != "gnss3d"], crs=HYB_CRS, vce="helmert",
                      vce_params={"reference": "gnss3d"})


# --- hybrid adjustment ----------------------------------------------------------------------------------------

def test_kind_groups_cover_every_hybrid_observation_kind():
    assert set(KIND_GROUP.values()) == set(GROUP_LABEL)
    assert KIND_GROUP["direction"] == KIND_GROUP["angle"] == KIND_GROUP["azimuth"] == "angle"


def test_no_vce_requested_leaves_the_result_unchanged():
    pts, rows = vce_network(2)
    r = adjust_hybrid(pts, rows, crs=HYB_CRS)
    assert "vce" not in r
    r2 = adjust_hybrid(pts, rows, crs=HYB_CRS, vce="none")
    assert "vce" not in r2 and r2["sigma0_hat"] == r["sigma0_hat"]


def test_hybrid_vce_single_run_structure_and_scaled_covariance():
    pts, rows = vce_network(4)
    r = adjust_hybrid(pts, rows, crs=HYB_CRS, vce="helmert")
    v = r["vce"]
    assert v["converged"] and v["method"] == "helmert" and v["iterations"] >= 3
    assert [g["group"] for g in v["groups"]] == ["distance", "angle", "leveling", "gnss3d"]
    assert all(g["status"] == "estimated" for g in v["groups"])
    # all factors free: final v'Pv equals the dof, sigma0_hat = 1 by construction
    assert r["sigma0_hat"] == pytest.approx(1.0, abs=1e-6)
    assert all(abs(x - 1.0) < 1e-3 for x in v["final_s"].values())
    # iteration history is monotone-ish and ends at convergence
    assert v["history"][0]["factors"] == {g: 1.0 for g in TRUE_FACTORS}
    assert v["history"][-1]["max_change"] < v["tolerance"]
    # group redundancies of the final model add up to the dof
    assert sum(g["redundancy"] for g in v["groups"]) == pytest.approx(r["dof"], abs=1e-6)
    # prior model comparison and chi-square group test with a prior that is wrong for distances and angles
    by = {g["group"]: g for g in v["groups"]}
    assert by["distance"]["group_test_initial"]["passed"] is False
    assert by["angle"]["group_test_initial"]["passed"] is False
    assert by["distance"]["factor_interval"]["lower"] < by["distance"]["factor"] < by["distance"]["factor_interval"]["upper"]
    assert by["distance"]["prior_consistent"] is False
    # the coordinate standard errors use the scaled covariance (distance noise is x2: larger than the prior-only run)
    md = hybrid_report_markdown(r)
    assert "方差分量估计（Helmert 严密公式）" in md and "迭代历史" in md and "先验模型组内 χ²" in md
    assert "Baarda" in v["order"] and "稳健" in v["order"]


def _mc(method, seeds, **kw):
    out = {g: [] for g in TRUE_FACTORS}
    cover = {g: 0 for g in TRUE_FACTORS}
    for s in seeds:
        pts, rows = vce_network(1000 + s)
        r = adjust_hybrid(pts, rows, crs=HYB_CRS, vce=method, **kw)
        assert r["vce"]["converged"]
        for g in r["vce"]["groups"]:
            out[g["group"]].append(g["factor"])
            iv = g.get("factor_interval")
            cover[g["group"]] += int(iv is not None and iv["lower"] <= TRUE_FACTORS[g["group"]] <= iv["upper"])
    return {g: np.array(v) for g, v in out.items()}, {g: c / len(seeds) for g, c in cover.items()}


@pytest.mark.parametrize("method", ["helmert", "forstner"])
def test_hybrid_wrong_prior_precisions_are_recovered_over_many_seeds(method):
    est, cover = _mc(method, range(24))
    mean = {g: float(v.mean()) for g, v in est.items()}
    # true factors: distance 4, angle 0.25, levelling 2.25, GNSS 1 (nominal sigmas are wrong for three groups)
    for g in ("distance", "angle", "gnss3d"):
        assert abs(mean[g] / TRUE_FACTORS[g] - 1.0) < 0.2, (g, mean[g])
    assert 1.2 < mean["leveling"] < 3.4  # 23 rows only: large scatter, mild downward bias after Baarda removals
    # the ordering of the group precisions is recovered in (almost) every single run
    ok = (est["distance"] > est["gnss3d"]) & (est["gnss3d"] > est["angle"])
    assert ok.mean() >= 0.9
    assert (est["angle"] < 0.5).mean() >= 0.9 and (est["distance"] > 2.0).mean() >= 0.9
    # approximate 95 % intervals cover the truth most of the time
    assert min(cover["distance"], cover["angle"], cover["gnss3d"]) >= 0.75, cover


def test_hybrid_reference_group_gives_the_true_ratios():
    ratios = {g: [] for g in ("distance", "angle", "leveling")}
    for s in range(12):
        pts, rows = vce_network(2000 + s)
        r = adjust_hybrid(pts, rows, crs=HYB_CRS, vce="helmert", vce_params={"reference": "gnss3d"})
        by = {g["group"]: g for g in r["vce"]["groups"]}
        assert by["gnss3d"]["factor"] == 1.0 and by["gnss3d"]["status"] == "reference"
        for g in ratios:
            ratios[g].append(by[g]["ratio_to_reference"])
    assert abs(np.mean(ratios["distance"]) / 4.0 - 1.0) < 0.3
    assert abs(np.mean(ratios["angle"]) / 0.25 - 1.0) < 0.3


def test_hybrid_correct_prior_gives_factors_near_one_and_passing_group_tests():
    ok = 0
    allf = []
    for s in range(10):
        pts, rows = vce_network(3000 + s, true_factors={g: 1.0 for g in TRUE_FACTORS})
        r = adjust_hybrid(pts, rows, crs=HYB_CRS, vce="helmert")
        allf += [g["factor"] for g in r["vce"]["groups"]]
        ok += sum(1 for g in r["vce"]["groups"] if g["group_test_initial"]["passed"])
    assert 0.75 < np.mean(allf) < 1.35
    assert ok >= 0.85 * 40


def test_group_without_observations_is_simply_absent_and_single_group_works():
    pts, rows = vce_network(5, only=("distance",), with_gnss=False, with_leveling=False)
    pts = [p for p in pts]
    # distances only (plus the fixed point): planar network needs a second fixed point for the datum -> fix P03
    for p in pts:
        if p["name"] in ("P00", "P03"):
            p["fixed"] = True
    rows2 = [r for r in rows if r["kind"] == "distance"]
    r = adjust_hybrid(pts, rows2, crs=HYB_CRS, vce="forstner")
    assert [g["group"] for g in r["vce"]["groups"]] == ["distance"]
    assert r["vce"]["groups"][0]["factor"] > 1.5  # truth 4; a single group is a global sigma0 scale


# --- order with outlier handling ------------------------------------------------------------------------------

def test_baarda_runs_before_and_after_vce_and_robust_comes_last():
    pts, rows = vce_network(7)
    blunder = next(r for r in rows if r["id"] == "L12_22")
    blunder["value_m"] += 0.08  # 80 mm in a ~0.75 km levelling edge (sigma ~ 1.3 mm * sqrt(2.25))
    naive = adjust_hybrid(pts, rows, crs=HYB_CRS, vce="helmert", max_remove=0)  # VCE contaminated by the blunder
    full = adjust_hybrid(pts, rows, crs=HYB_CRS, vce="helmert")
    assert "L12_22" in full["snooping"]["removed"]
    assert full["vce"]["rounds"][0]["removed_before"] == full["vce"]["prior"]["removed"]
    lev_naive = next(g for g in naive["vce"]["groups"] if g["group"] == "leveling")["factor"]
    lev_full = next(g for g in full["vce"]["groups"] if g["group"] == "leveling")["factor"]
    assert lev_naive > 3.0 * lev_full  # the blunder inflates the levelling factor unless it is removed first
    # robust last: IGG-III on the scaled covariance, results coexist with the VCE block
    rob = adjust_hybrid(pts, rows, crs=HYB_CRS, vce="helmert", robust="igg3", max_remove=0)
    assert rob["robust"] and "L12_22" in (rob["robust"]["outliers"] + rob["robust"].get("downweighted", []))
    assert rob["vce"]["factors"] == pytest.approx(naive["vce"]["factors"], rel=1e-9)  # robust never feeds back into VCE
    md = hybrid_report_markdown(rob)
    assert md.index("## 方差分量估计") < md.index("## 稳健估计")


def test_vce_rounds_report_removed_sets():
    pts, rows = vce_network(7)
    next(r for r in rows if r["id"] == "L12_22")["value_m"] += 0.08
    r = adjust_hybrid(pts, rows, crs=HYB_CRS, vce="helmert")
    rd = r["vce"]["rounds"]
    assert rd and rd[-1]["removed_after"] == r["snooping"]["removed"]
    assert r["vce"]["prior"]["removed"] and "L12_22" in r["vce"]["prior"]["removed"]
    assert r["vce"]["stable"] is True


# --- store / API / CLI / report / web ---------------------------------------------------------------------------

def test_store_cache_api_cli_report_and_web(tmp_path, capsys):
    import json

    from fastapi.testclient import TestClient

    from ctrlnet.cli import adjust_main
    from ctrlnet.measured import MeasuredDataError, measured_report_markdown, run_measured_adjustment
    from ctrlnet.reportgen import render_html_report, write_report
    from ctrlnet.webmap.app import create_app
    from mixed_fixtures import build_hybrid

    db = tmp_path / "h.sqlite"
    build_hybrid(db, seed=7, blunder=("L34", 0.030))
    plain = run_measured_adjustment(db, "base", model="hybrid", zeta="plane")
    r = run_measured_adjustment(db, "base", model="hybrid", zeta="plane", vce="helmert")
    assert "vce" not in plain and r["vce"]["converged"] and r["snooping"]["removed"] == ["L34"]
    r2 = run_measured_adjustment(db, "base", model="hybrid", zeta="plane", vce="helmert",
                                 vce_params={"reference": "gnss3d"})
    assert r2["vce"]["reference"] == "gnss3d" and r["vce"]["reference"] is None  # options are part of the cache key
    # a group whose estimate drifts to a redundancy below the limit goes back to its start value (not left at the drift)
    r2b = run_measured_adjustment(db, "base", model="hybrid", zeta="plane", vce="forstner",
                                  vce_params={"reference": "gnss3d", "min_redundancy": 1})
    dist = next(g for g in r2b["vce"]["groups"] if g["group"] == "distance")
    assert dist["status"] == "low_redundancy" and dist["factor"] == 1.0
    assert any(h["frozen"].get("distance") for h in r2b["vce"]["history"])
    r3 = run_measured_adjustment(db, "base", model="hybrid", zeta="plane", vce="forstner", robust="igg3")
    assert r3["vce"]["method"] == "forstner" and r3["robust"]["rejected"] == ["L34"]
    with pytest.raises(MeasuredDataError):
        run_measured_adjustment(db, "base", model="separate", vce="helmert")
    with pytest.raises(MeasuredDataError):
        run_measured_adjustment(db, "base", model="hybrid", vce="helmert", vce_params={"reference": "x"})
    md = measured_report_markdown(r)
    for needle in ("方差分量估计（Helmert 严密公式）", "迭代历史", "多余度过小，未估计", "与粗差处理的顺序"):
        assert needle in md, needle
    with TestClient(create_app(db, thesis_db=tmp_path / "t.sqlite")) as client:
        base = {"scenario": "base", "model": "hybrid", "zeta": "plane", "vce": "helmert"}
        body = client.get("/api/adjust/measured", params=base).json()
        assert body["vce"]["method"] == "helmert" and body["vce"]["iterations"] == r["vce"]["iterations"]
        body = client.get("/api/adjust/measured", params=dict(base, vce_reference="gnss3d", vce_min_redundancy=1.0)).json()
        assert body["vce"]["reference"] == "gnss3d" and body["vce"]["min_redundancy"] == 1.0
        assert client.get("/api/adjust/measured", params=dict(base, vce="mince")).status_code == 422
        assert client.get("/api/adjust/measured", params=dict(base, vce_reference="angles")).status_code == 422
        assert client.get("/api/adjust/measured", params=dict(base, model="separate")).status_code == 422
        mdres = client.get("/api/adjust/measured", params=dict(base, format="md"))
        assert mdres.status_code == 200 and "方差分量估计" in mdres.text
        rep = client.get("/api/report", params={"scenario": "base", "format": "md", "measured_model": "hybrid",
                                                "measured_zeta": "plane", "vce": "forstner", "vce_reference": "gnss3d"})
        assert rep.status_code == 200 and "方差分量估计（Förstner 迭代式）" in rep.text and "基准组：GNSS 基线" in rep.text
        rep0 = client.get("/api/report", params={"scenario": "base", "format": "md", "measured_model": "hybrid",
                                                 "measured_zeta": "plane"})
        assert rep0.status_code == 200 and "方差分量估计" not in rep0.text
        assert client.get("/api/report", params={"scenario": "base", "format": "md", "vce": "helmert"}).status_code == 400
        assert client.get("/api/report", params={"scenario": "base", "format": "md", "measured_model": "hybrid",
                                                 "vce": "bogus"}).status_code == 422
        page = client.get("/").text
        for el in ("measured-vce", "measured-vce-reference", "measured-vce-minred", "measured-vce-detail"):
            assert f'id="{el}"' in page
        assert page.index('id="measured-result"') < page.index('id="measured-robust-detail"')  # inside the result block
        js = client.get("/static/app.js").text
        assert "renderVce" in js and "vce_reference" in js and "vce_min_redundancy" in js
    html = render_html_report(db, scenario="base", measured_model="hybrid", measured_zeta="plane", vce="helmert")
    assert "方差分量估计" in html
    out = write_report(db, tmp_path / "rep", scenario="base", measured_model="hybrid", measured_zeta="plane",
                       vce="helmert", vce_params={"reference": "gnss3d"})
    md_text = (tmp_path / "rep" / "design_report.md").read_text(encoding="utf-8")
    assert "方差分量估计" in md_text and "--vce helmert --vce-reference gnss3d" in md_text  # reproduction command
    from ctrlnet.reportgen import main as report_main
    assert report_main(["--project", str(db), "--scenario", "base", "--out", str(tmp_path / "rep2"), "--measured-model", "hybrid",
                        "--measured-zeta", "plane", "--vce", "forstner", "--no-docx"]) == 0
    assert "方差分量估计（Förstner" in (tmp_path / "rep2" / "design_report.md").read_text(encoding="utf-8")
    assert out["docx_path"]
    res = tmp_path / "v.json"
    assert adjust_main(["--project", str(db), "--measured", "--model", "hybrid", "--zeta", "plane", "--vce", "forstner",
                        "--vce-reference", "leveling", "--vce-min-redundancy", "1", "--out", str(res)]) in (0, None)
    cli = json.loads(res.read_text(encoding="utf-8"))
    assert cli["vce"]["method"] == "forstner" and cli["vce"]["reference"] == "leveling"
    with pytest.raises(SystemExit):
        adjust_main(["--project", str(db), "--measured", "--vce", "helmert"])  # separate model: argparse error
