"""Studentized F test (σ0 unknown; Kok 1984), q-dimensional MDB in design and hybrid GNSS reliability."""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
from scipy.stats import f as f_dist

from ctrlnet.hybrid import adjust_hybrid, design_hybrid, hybrid_design_markdown
from ctrlnet.joint_test import joint_noncentrality, studentized_f_test
from ctrlnet.joint_validation import validate_unknown_sigma
from ctrlnet.measured_networks import adjust_gnss3d_measured

from mixed_fixtures import HYB_CRS, hybrid_synthetic

REF = Path(__file__).resolve().parents[1] / "data" / "reference"


def _gps():
    return json.loads((REF / "ghilani_section_17_8_gps.json").read_text(encoding="utf-8"))


# ------------------------------------------------------------------------------------------------ F test, by hand
def test_f_statistic_by_hand_and_pope_relation():
    t_q, q, vtpv, dof = 6.0, 3, 14.0, 10
    r = studentized_f_test(t_q, q, vtpv, dof, 0.05)
    assert r["statistic"] == pytest.approx((6.0 / 3) / ((14.0 - 6.0) / 7))  # 1.75
    assert (r["df1"], r["df2"]) == (3, 7)
    assert r["critical_value"] == pytest.approx(f_dist.isf(0.05, 3, 7))
    assert r["p_value"] == pytest.approx(f_dist.sf(1.75, 3, 7))
    assert r["flagged"] is False
    # Pope's T2 = (T_q/vᵀPv)(r/q) is the same test, a monotone map of F (Kok 1984, eq. 25/35):
    # T2 = rF/((r-q)+qF)  <=>  F = (r-q)T2/(r-qT2)
    t2 = r["tau_statistic"]
    assert t2 == pytest.approx(t_q / vtpv * dof / q)
    F = r["statistic"]
    assert t2 == pytest.approx(dof * F / ((dof - q) + q * F))
    assert F == pytest.approx((dof - q) * t2 / (dof - q * t2))
    assert r["sigma0_hat_sq"] == pytest.approx(vtpv / dof)
    assert r["sigma0_hat_sq_alt"] == pytest.approx((vtpv - t_q) / (dof - q))
    big = studentized_f_test(13.0, 3, 14.0, 10, 0.05)
    assert big["flagged"] is True and big["statistic"] == pytest.approx((13 / 3) / (1 / 7))


def test_f_test_degenerate_cases():
    assert studentized_f_test(1.0, 3, 5.0, 3, 0.05) is None  # r - q < 1: no F test
    assert studentized_f_test(1.0, 0, 5.0, 10, 0.05) is None
    inf = studentized_f_test(5.0, 3, 5.0, 10, 0.05)  # the whole residual is in the q directions
    assert inf["statistic"] == float("inf") and inf["flagged"] is True


def test_group_test_adds_f_only_with_vtpv_and_dof():
    gps = _gps()
    res = adjust_gnss3d_measured(gps["points"], gps["baselines"])
    n_ok = 0
    for o in res["observations"]:
        if o["status"] == "removed":
            continue
        ft = o["joint"]["f_test"]
        t_q = o["joint"]["statistic"]
        vtpv, dof = res["vtpv"], res["dof"]
        assert ft["statistic"] == pytest.approx((t_q / 3) / ((vtpv - t_q) / (dof - 3)), rel=1e-9)
        assert o["joint_f_statistic"] == ft["statistic"] and o["joint_f_flagged"] == ft["flagged"]
        n_ok += 1
    assert n_ok and res["reliability"]["joint_summary"]["has_f_test"] is True
    assert "f_flagged" in res["reliability"]["joint_summary"]


def test_f_columns_in_markdown_only_with_residuals():
    from ctrlnet.reliability import joint_markdown
    gps = _gps()
    res = adjust_gnss3d_measured(gps["points"], gps["baselines"])
    md = "\n".join(joint_markdown(res["reliability"], "##"))
    assert "F 临界值" in md and "Kok 1984" in md and "没有可用的 MDB" in md
    d = design_hybrid(*hybrid_synthetic(), crs=HYB_CRS, zeta="plane")
    md2 = "\n".join(hybrid_design_markdown(d))
    assert "整条基线联合检验" in md2 and "F 临界值" not in md2 and "设计阶段没有观测值" in md2


# ---------------------------------------------------------------------- σ0 unknown: Monte Carlo (new seeds)
def test_monte_carlo_f_keeps_alpha_when_sigma0_is_wrong_and_chi2_does_not():
    r = validate_unknown_sigma(range(4001, 4004), alpha=0.01, scales=(0.5, 1.0, 2.0), trials=6000)
    for scale, rec in r["by_scale"].items():
        assert rec["f"]["covers_alpha"], (scale, rec["f"])
    assert r["by_scale"]["1.0"]["chi2"]["covers_alpha"]
    assert r["by_scale"]["2.0"]["chi2"]["ratio"] > 20 and r["by_scale"]["0.5"]["chi2"]["rate"] < 1e-3
    # the price of not knowing σ0: at k·MDB (σ0-known theory) the F test detects less than the χ² test
    det = r["by_scale"]["1.0"]["detection"]["1.0"]
    assert det["f"] < det["chi2"]


# ------------------------------------------------------------------ design stage and hybrid GNSS (q-dimensional MDB)
def test_design_stage_has_q_dimensional_mdb_at_design_levels():
    pts, rows = hybrid_synthetic()
    d = design_hybrid(pts, rows, crs=HYB_CRS, zeta="plane")
    g = [o for o in d["observations"] if o["kind"] == "gnss3d"]
    assert g
    lam = joint_noncentrality(3, 0.05, 0.80)
    assert lam == pytest.approx(10.903, abs=6e-4)  # Ferguson 1996 Table 3
    for o in g:
        j = o["joint"]
        assert j["alpha"] == 0.05 and j["lambda0"] == pytest.approx(lam) and j["q_eff"] == 3
        assert j.get("statistic") is None and "f_test" not in j  # no observations at the design stage
        assert j["mdb_min"] <= j["mdb_max"] and min(j["mdb_axes"]) >= j["mdb_min"] * (1 - 1e-9)
        assert max(j["mdb_axes"]) <= j["mdb_max"] * (1 + 1e-9)
        # λ0(q=3) > λ0(q=1): the q-dimensional MDB of a direction is √(10.903/7.849) times the one-dimensional one
        assert j["lambda0"] / joint_noncentrality(1, 0.05, 0.80) == pytest.approx(10.903 / 7.849, abs=1e-3)
    assert d["reliability"]["joint_summary"]["n_tested"] == len(g)
    assert d["reliability"]["joint_summary"]["has_statistic"] is False


def test_design_mdb_equals_hybrid_adjustment_mdb_at_same_levels_and_adds_statistics():
    pts, rows = hybrid_synthetic()
    d = design_hybrid(pts, rows, crs=HYB_CRS, zeta="plane")
    m = adjust_hybrid(pts, rows, crs=HYB_CRS, zeta="plane", reliability_alpha=0.05, reliability_power=0.80)
    dm = {o["id"]: o for o in d["observations"] if o["kind"] == "gnss3d"}
    n = 0
    for o in m["observations"]:
        if o["kind"] != "gnss3d" or o.get("status") == "removed":
            continue
        j = o["joint"]
        assert j["statistic"] is not None and j["f_test"]["df1"] == 3 and j["f_test"]["df2"] == m["dof"] - 3
        a, b = j, dm[o["id"]]["joint"]
        # the design is the prior of the same system: same MDB at the same levels (exact data, σ0 = 1 scale)
        assert a["mdb_min"] == pytest.approx(b["mdb_min"], rel=1e-6)
        assert a["mdb_max"] == pytest.approx(b["mdb_max"], rel=1e-6)
        n += 1
    assert n == len(dm) and m["reliability"]["joint_summary"]["has_f_test"]


def test_hybrid_adjustment_flags_whole_baseline_blunder():
    pts, rows = hybrid_synthetic()
    bad = copy.deepcopy(rows)
    for r in bad:
        if r["id"] == "G13":
            r["dX"] += 0.25
            r["dY"] -= 0.15
            r["dZ"] += 0.20
    m = adjust_hybrid(pts, bad, crs=HYB_CRS, zeta="plane", max_remove=0)
    by = {o["id"]: o for o in m["observations"] if o["kind"] == "gnss3d"}
    assert by["G13"]["joint"]["flagged"] is True and by["G13"]["joint"]["f_test"]["flagged"] is True
    assert by["G13"]["joint_f_flagged"] is True
    assert "G13" in m["reliability"]["joint_summary"]["flagged"]
