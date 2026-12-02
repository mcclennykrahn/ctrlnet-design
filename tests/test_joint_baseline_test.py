"""Whole-baseline q-dimensional test and MDB (Teunissen 2024, eq. 3.51–3.65; Baarda 1968)."""
from __future__ import annotations

import copy
import json
from pathlib import Path

import numpy as np
import pytest
from scipy.stats import chi2, ncx2

from ctrlnet.joint_test import (chi2_critical_value, equal_lambda_alpha, joint_group_test, joint_noncentrality,
                                joint_power)
from ctrlnet.joint_validation import lambda_table_comparison, validate
from ctrlnet.measured_networks import adjust_gnss3d_measured, network_report_markdown
from ctrlnet.reliability import noncentrality, reliability_markdown, reliability_of_system

REF = Path(__file__).resolve().parents[1] / "data" / "reference"


def _gps():
    return json.loads((REF / "ghilani_section_17_8_gps.json").read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------------- numerics vs published values
def test_lambda0_matches_published_tables():
    cmp = lambda_table_comparison()
    bad = [r for r in cmp["rows"] if not r["ok"]]
    assert not bad, bad
    # a few anchors, spelled out: Ferguson 1996 Table 3 (α=0.05, power 0.80) and Teunissen 2024 (17.075)
    for q, ref in {1: 7.849, 2: 9.635, 3: 10.903, 4: 11.935}.items():
        assert joint_noncentrality(q, 0.05, 0.80) == pytest.approx(ref, abs=6e-4)
    assert joint_noncentrality(1, 0.001, 0.80) == pytest.approx(17.075, abs=6e-4)


def test_q1_agrees_with_normal_formula_and_power_is_the_inverse():
    for a, p in ((0.001, 0.8), (0.01, 0.9), (0.05, 0.8)):
        lam = joint_noncentrality(1, a, p)
        # the normal-theory λ0 = (z_{1-α/2}+z_p)² ignores the far tail: agree to 1e-3 at these levels
        assert lam == pytest.approx(noncentrality(a, p), abs=2e-3)
    for q in (1, 2, 3, 6):
        lam = joint_noncentrality(q, 0.001, 0.8)
        assert joint_power(q, 0.001, lam) == pytest.approx(0.8, abs=1e-10)
        assert ncx2.sf(chi2.isf(0.001, q), q, lam) == pytest.approx(0.8, abs=1e-10)
        assert chi2_critical_value(q, 0.001) == pytest.approx(chi2.isf(0.001, q))


def test_equal_lambda_alpha_round_trip_and_q1_identity():
    lam = joint_noncentrality(1, 0.001, 0.8)
    assert equal_lambda_alpha(1, lam, 0.8) == pytest.approx(0.001, rel=1e-6)
    for q in (2, 3, 5):
        a = equal_lambda_alpha(q, lam, 0.8)
        assert joint_noncentrality(q, a, 0.8) == pytest.approx(lam, rel=1e-9)
        assert a > 0.001  # Baarda: the significance level of a q-dimensional test grows with q at fixed bound


def test_level_validation():
    with pytest.raises(ValueError):
        joint_noncentrality(3, 0.9, 0.8)  # power must exceed α
    with pytest.raises(ValueError):
        joint_noncentrality(0, 0.05, 0.8)
    with pytest.raises(ValueError):
        chi2_critical_value(3, 1.5)


# ---------------------------------------------------------------------------------- hand-computed small systems
def _two_parallel_baselines(sigma: float = 0.01):
    """Two independent measurements of the same 3-vector from a fixed point (σ equal): redundancy 1/2 each."""
    A = np.vstack([np.eye(3), np.eye(3)])
    Q = np.eye(6) * sigma ** 2
    P = np.linalg.inv(Q)
    Qx = np.linalg.inv(A.T @ P @ A)
    Qv = Q - A @ Qx @ A.T
    return A, Q, P, Qx, Qv


def test_hand_computed_two_parallel_baselines():
    sigma = 0.01
    A, Q, P, Qx, Qv = _two_parallel_baselines(sigma)
    d = np.array([0.030, -0.012, 0.045])  # second minus first measurement
    v = np.concatenate([d / 2.0, -d / 2.0])  # observed − adjusted
    out = joint_group_test(P, Qv, [0, 1, 2], alpha=0.001, power=0.8, residuals=v, scale=1000.0)
    # M = block of P Qv P = I/(2σ²) → T = |d|² / (2σ²), MDB = σ sqrt(2 λ0) in every direction
    assert out["statistic"] == pytest.approx(float(d @ d) / (2 * sigma ** 2), rel=1e-12)
    lam = joint_noncentrality(3, 0.001, 0.8)
    assert out["critical_value"] == pytest.approx(chi2.isf(0.001, 3))
    assert out["lambda0"] == pytest.approx(lam)
    mdb_mm = sigma * np.sqrt(2.0 * lam) * 1000.0
    assert out["mdb_min"] == pytest.approx(mdb_mm, rel=1e-10) and out["mdb_max"] == pytest.approx(mdb_mm, rel=1e-10)
    assert out["mdb_axes"] == pytest.approx([mdb_mm] * 3, rel=1e-10)
    assert out["q_eff"] == 3 and not out["undetectable"]
    # by hand: |d|² = 0.003069 m², /(2·1e-4) = 15.345 < χ²_{0.001}(3) = 16.266 → not flagged
    assert out["statistic"] == pytest.approx(15.345, abs=1e-9)
    assert out["critical_value"] == pytest.approx(16.2662, abs=1e-4) and not out["flagged"]
    assert out["p_value"] == pytest.approx(chi2.sf(15.345, 3))
    big = joint_group_test(P, Qv, [0, 1, 2], alpha=0.001, power=0.8, residuals=2.0 * v)  # T scales with v²
    assert big["statistic"] == pytest.approx(4.0 * 15.345, abs=1e-9) and big["flagged"]


def test_component_mdb_is_not_the_joint_mdb_for_correlated_components():
    """Correlated components: the joint ellipsoid has a weak direction the axis-wise MDBs do not show."""
    rng = np.random.default_rng(3)
    C = np.array([[1.0, 0.95, 0.0], [0.95, 1.0, 0.0], [0.0, 0.0, 1.0]]) * 1e-4
    A = np.vstack([np.eye(3), np.eye(3)])
    Q = np.zeros((6, 6))
    Q[:3, :3] = C
    Q[3:, 3:] = C
    P = np.linalg.inv(Q)
    Qv = Q - A @ np.linalg.inv(A.T @ P @ A) @ A.T
    out = joint_group_test(P, Qv, [0, 1, 2], alpha=0.001, power=0.8, scale=1000.0)
    assert out["mdb_max"] > out["mdb_min"] * 1.5
    # w-test MDB of a single component uses the single-component direction e_j: bigger than the joint minimum
    # (where the joint test is strongest) and smaller than the joint maximum (the weak direction)
    assert out["mdb_min"] < min(out["mdb_axes"]) and out["mdb_max"] > max(out["mdb_axes"])
    _ = rng


def test_unobservable_direction_gives_infinite_mdb_and_reduced_dimension():
    """Group rows 0–2 measure x (3 unknowns); a second observation only controls the first two components."""
    sigma = 0.01
    A = np.vstack([np.eye(3), np.eye(3)[:2]])
    Q = np.eye(5) * sigma ** 2
    P = np.linalg.inv(Q)
    Qx = np.linalg.inv(A.T @ P @ A)
    Qv = Q - A @ Qx @ A.T
    d = np.array([0.02, -0.01])
    v = np.array([d[0] / 2, d[1] / 2, 0.0, -d[0] / 2, -d[1] / 2])
    out = joint_group_test(P, Qv, [0, 1, 2], alpha=0.01, power=0.8, residuals=v, scale=1000.0)
    assert out["q"] == 3 and out["q_eff"] == 2 and out["undetectable"] and out["undetectable_directions"] == 1
    assert out["mdb_max"] is None and out["weakest_direction"] is None
    assert out["critical_value"] == pytest.approx(chi2.isf(0.01, 2))
    assert out["lambda0"] == pytest.approx(joint_noncentrality(2, 0.01, 0.8))
    assert out["statistic"] == pytest.approx(float(d @ d) / (2 * sigma ** 2), rel=1e-10)
    # a spur baseline (no redundancy at all) cannot be tested
    A2 = np.eye(3)
    P2 = np.eye(3) / sigma ** 2
    Qv2 = np.eye(3) * sigma ** 2 - A2 @ np.linalg.inv(A2.T @ P2 @ A2) @ A2.T
    spur = joint_group_test(P2, Qv2, [0, 1, 2], alpha=0.001, power=0.8, residuals=np.zeros(3))
    assert spur["q_eff"] == 0 and spur["undetectable"] and spur["mdb_min"] is None and not spur["flagged"]


# ---------------------------------------------------------------------------------- integration with the adjustment
def test_adjustment_reports_joint_test_and_keeps_component_indicators():
    gps = _gps()
    res = adjust_gnss3d_measured(gps["points"], gps["baselines"])
    rel = res["reliability"]
    assert rel["joint_summary"]["n_tested"] == len(gps["baselines"]) and rel["joint_summary"]["has_statistic"]
    assert "doi:10.59490/tb.100" in rel["joint_summary"]["reference"]
    for o in res["observations"]:
        if o["status"] == "removed":
            continue
        j = o["joint"]
        assert j["q"] == 3 and j["q_eff"] == 3 and j["critical_value"] == pytest.approx(chi2.isf(0.001, 3))
        assert j["lambda0"] == pytest.approx(joint_noncentrality(3, 0.001, 0.8))
        assert j["mdb_min"] <= max(j["mdb_axes"]) and j["mdb_max"] >= min(j["mdb_axes"]) and j["unit"] == "mm"
        assert o["joint_statistic"] == j["statistic"] and o["joint_flagged"] == j["flagged"]
        # component indicators are still there
        assert len(o["r_components"]) == 3 and len(o["mdb_components"]) == 3 and o["r_i"] == min(o["r_components"])
    # the component numbers are identical with the joint test switched off
    from ctrlnet import measured_networks as mn
    import ctrlnet.reliability as rl
    orig = rl.reliability_of_system
    try:
        rl.reliability_of_system = lambda *a, **k: orig(*a, **{**k, "joint": False})
        res_off = mn.adjust_gnss3d_measured(gps["points"], gps["baselines"])
    finally:
        rl.reliability_of_system = orig
    assert "joint_summary" not in res_off["reliability"]
    for a, b in zip(res["observations"], res_off["observations"]):
        assert "joint" not in b
        for key in ("r_i", "r_components", "mdb", "mdb_components", "external_max_mm", "status", "statistic"):
            assert a.get(key) == b.get(key), key


def test_whole_baseline_error_is_flagged_by_joint_test_and_report_lists_it():
    gps = _gps()
    base = adjust_gnss3d_measured(gps["points"], gps["baselines"], max_remove=0)
    assert base["reliability"]["joint_summary"]["flagged"] == []  # the book data show no whole-baseline error
    bad = copy.deepcopy(gps)
    target = next(b for b in bad["baselines"] if b["id"] == "FE")
    j = next(o for o in base["observations"] if o["id"] == "FE")["joint"]
    d = np.array(j["weakest_direction"])
    shift = 3.0 * j["mdb_max"] / 1000.0 * d  # 3 × MDB along the weakest direction (power ≈ 1 − 1e-4 in theory)
    for k, key in enumerate(("dX", "dY", "dZ")):
        target[key] += float(shift[k])
    res = adjust_gnss3d_measured(bad["points"], bad["baselines"], max_remove=0)
    assert res["reliability"]["joint_summary"]["flagged"] == ["FE"] or "FE" in res["reliability"]["joint_summary"]["flagged"]
    fe = next(o for o in res["observations"] if o["id"] == "FE")
    assert fe["joint_flagged"] and fe["joint_statistic"] > fe["joint"]["critical_value"]
    text = network_report_markdown(res)
    assert "整条基线联合检验" in text and "doi:10.59490/tb.100" in text and "超限" in text


def test_custom_levels_are_used():
    gps = _gps()
    res = adjust_gnss3d_measured(gps["points"], gps["baselines"], reliability_alpha=0.05, reliability_power=0.9)
    o = next(x for x in res["observations"] if x["status"] != "removed")
    assert o["joint"]["alpha"] == 0.05 and o["joint"]["power"] == 0.9
    assert o["joint"]["critical_value"] == pytest.approx(chi2.isf(0.05, 3))
    assert o["joint"]["lambda0"] == pytest.approx(joint_noncentrality(3, 0.05, 0.9))


def test_markdown_section():
    gps = _gps()
    res = adjust_gnss3d_measured(gps["points"], gps["baselines"])
    lines = reliability_markdown(res["reliability"], "##")
    text = "\n".join(lines)
    assert "整条基线联合检验（q 维）" in text and "| 基线 | q | χ²临界值 | λ0 |" in text
    assert text.count("| AC | 3 |") == 1


def test_non_gnss_groups_have_no_joint_block():
    A = np.eye(2)
    out = reliability_of_system(np.vstack([A, A]), np.eye(4), np.linalg.inv(2 * np.eye(2)),
                                labels=["a", "a", "b", "b"], kinds=["distance"] * 4, param_names=["E_P", "N_P"])
    assert all("joint" not in o for o in out["observations"]) and "joint_summary" not in out


# ---------------------------------------------------------------------------------- Monte Carlo on synthetic networks
def test_monte_carlo_false_alarm_and_detection_rates():
    res = validate([301, 302, 303], alpha=0.001, power=0.8, trials_h0=20000, trials_ha=3000,
                   ks=(1.0,), n_random_dirs=1, extra_alphas=(0.01, 0.05))
    for key, v in res["false_alarm"].items():
        half = 0.5 * (v["ci95"][1] - v["ci95"][0])
        assert abs(v["rate"] - v["alpha"]) <= 2.0 * half, (key, v)  # within ~4 SE
    det = res["detection"]["1.0"]
    assert det["detect_rate"] == pytest.approx(0.8, abs=0.01)
    assert det["detect_rate"] == pytest.approx(det["theory_power"], abs=0.01)
    assert det["share_within_3_sigma"] > 0.97
    # the component-wise max|w| test sees the weakest direction much worse than the joint test
    weak = det["by_direction"]["weakest"]
    assert weak["detect_rate"] == pytest.approx(0.8, abs=0.02) and weak["w_max_detect_rate"] < 0.5


# ---------------------------------------------------------------------------------- project / cache integration
def test_cached_project_result_has_joint_block_and_only_gnss_keys_move(tmp_path):
    import sys
    sys.path.insert(0, str(Path(__file__).parent))
    from mixed_fixtures import build
    from ctrlnet.measured import run_measured_adjustment
    from ctrlnet.store import scenario_has_kind

    db = tmp_path / "gnss.sqlite"
    build("gnss", db)
    assert scenario_has_kind(db, None, "gnss3d") and not scenario_has_kind(db, None, "leveling")
    res = run_measured_adjustment(db)
    comp = (res.get("components") or [res])[0]
    assert comp["reliability"]["joint_summary"]["n_tested"] == 13
    again = run_measured_adjustment(db)  # served from the cache, identical
    assert again["input_hash"] == res["input_hash"]
    lev = tmp_path / "lev.sqlite"
    build("leveling", lev)
    assert not scenario_has_kind(lev, None, "gnss3d")
    r2 = run_measured_adjustment(lev)
    assert "joint_summary" not in json.dumps(r2)
