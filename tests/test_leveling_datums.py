"""Measured levelling datums: weighted, free (minimal), quasi-stable — Ghilani 12.1 and a hand-computed weight."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from ctrlnet.measured_networks import MeasuredNetworkError, adjust_leveling_measured, design_leveling
from ctrlnet.robust import estimate_network

ROOT = Path(__file__).resolve().parents[1]
GHILANI = json.loads((ROOT / "data/reference/ghilani_example_12_1.json").read_text())


def _g():
    return list(GHILANI["points"]), list(GHILANI["observations"])


def test_ghilani_12_1_fixed_still_matches_book():
    pts, obs = _g()
    r = adjust_leveling_measured(pts, obs)
    exp = GHILANI["expected"]["H"]
    got = {p["name"]: p["H"] for p in r["points"]}
    for n, v in exp.items():
        assert got[n] == pytest.approx(v, abs=5e-5)
    assert r["datum"] == "fixed" and r["dof"] == 3


def test_free_net_relative_heights_match_fixed_and_inner_constraint():
    pts, obs = _g()
    fixed = adjust_leveling_measured(pts, obs)
    Hf = {p["name"]: p["H"] for p in fixed["points"]}
    free_pts = [{"name": p["name"], "H": p.get("H"), "fixed": False} for p in pts]
    free = adjust_leveling_measured(free_pts, obs, datum="free")
    Hu = {p["name"]: p["H"] for p in free["points"]}
    assert free["datum"] == "free" and free["dof"] == 3
    # relative heights identical
    for n in "BCD":
        assert (Hu[n] - Hu["A"]) == pytest.approx(Hf[n] - Hf["A"], abs=1e-10)
    # rebuild Cx from the engine and check 1ᵀ Cx = 0, Σ(H − H0) = 0 on the approximations used
    from ctrlnet.leveling import HeightDifference, LevelingNetwork, LevelingPoint
    from ctrlnet.robust import ObservationDataset, SimulatedObservation
    approx = {p["name"]: p.get("H") for p in pts}
    # same propagation as the function: seed from known H
    # After adjustment, mean correction relative to the seed used in the solver is 0.
    # Recover the system via estimate_network:
    # We only assert Cx @ ones ≈ 0 through a direct free-net solve:
    from ctrlnet.measured_networks import _propagate
    seeds = {p["name"]: p["H"] for p in pts if p.get("H") is not None}
    names = [p["name"] for p in pts]
    approx = _propagate(names, set(), seeds, [(o["from"], o["to"], o["dh"]) for o in obs])
    lpoints = [LevelingPoint(n, approx[n], False, None) for n in names]
    hds = [HeightDifference(o["from"], o["to"], o["dh"], sigma_mm=o["sigma_mm"], label=o["id"]) for o in obs]
    net = LevelingNetwork(lpoints, hds)
    recs = [SimulatedObservation(index=i, observation=o, label=o.label, kind="leveling",
                                 values=np.array([o.delta_h]), truth=np.array([approx[o.to]-approx[o.frm]]),
                                 sigma=np.array([float(o.sigma)]), blunder=np.zeros(1), rows=(i,))
            for i, o in enumerate(hds)]
    ds = ObservationDataset(network=net, records=recs, kind="leveling",
                            true_coordinates={n: (approx[n],) for n in names}, metadata={})
    est = estimate_network(ds, datum="free", approximate=approx)
    ones = np.ones(est.Cx.shape[0])
    assert est.Cx.shape[0] == 4
    np.testing.assert_allclose(est.Cx @ ones, 0.0, atol=1e-10)
    # inner constraint is on the corrections: Σ(H − H0) = 0
    dH = np.array([Hu[n] - approx[n] for n in est.parameter_names])
    assert float(np.sum(dH)) == pytest.approx(0.0, abs=1e-10)


def test_quasi_stable_on_A_reproduces_ghilani_12_1():
    pts, obs = _g()
    free_pts = [{"name": p["name"], "H": p.get("H"), "fixed": False} for p in pts]
    r = adjust_leveling_measured(free_pts, obs, datum="quasi:A")
    exp = GHILANI["expected"]["H"]
    got = {p["name"]: p["H"] for p in r["points"]}
    assert got["A"] == pytest.approx(437.596, abs=1e-12)
    for n, v in exp.items():
        assert got[n] == pytest.approx(v, abs=5e-5)
    r2 = adjust_leveling_measured(free_pts, obs, datum="quasi", quasi_stable=["A"])
    got2 = {p["name"]: p["H"] for p in r2["points"]}
    for n in "ABCD":
        assert got2[n] == pytest.approx(got[n], abs=1e-12)


def test_weighted_matches_independent_normal_equations():
    """A is a weighted height (σ = 5 mm, H0 = 100 m); B, C are free; three height differences.

    Hand-built normal equations (unknowns B, C, and A with a pseudo-observation A = 100):
    dh AB = 1.000, σ=2 mm; BC = 1.000, σ=2 mm; AC = 2.006, σ=3 mm.
    """
    pts = [{"name": "A", "H": 100.0, "fixed": False, "sigma_H": 0.005},
           {"name": "B", "H": 101.0, "fixed": False},
           {"name": "C", "H": 102.0, "fixed": False}]
    obs = [{"id": "AB", "from": "A", "to": "B", "dh": 1.000, "sigma_mm": 2},
           {"id": "BC", "from": "B", "to": "C", "dh": 1.000, "sigma_mm": 2},
           {"id": "AC", "from": "A", "to": "C", "dh": 2.006, "sigma_mm": 3}]
    r = adjust_leveling_measured(pts, obs, datum="weighted")
    got = {p["name"]: p["H"] for p in r["points"]}
    # Independent solve: parameters [A, B, C]
    # rows: B-A=1.000, C-B=1.000, C-A=2.006, A=100; weights 1/σ² (σ in m)
    A = np.array([[-1, 1, 0],
                  [0, -1, 1],
                  [-1, 0, 1],
                  [1, 0, 0]], dtype=float)
    L = np.array([1.000, 1.000, 2.006, 100.0])
    sig = np.array([0.002, 0.002, 0.003, 0.005])
    P = np.diag(1.0 / sig ** 2)
    N = A.T @ P @ A
    x = np.linalg.solve(N, A.T @ P @ L)
    for i, n in enumerate("ABC"):
        assert got[n] == pytest.approx(float(x[i]), abs=1e-10)
    assert r["dof"] == 1  # 3 diffs + 1 weight − 3 unknowns
    # auto datum with sigma_H present
    r_auto = adjust_leveling_measured(pts, obs)
    assert r_auto["datum"] == "weighted"
    for n in "ABC":
        assert {p["name"]: p["H"] for p in r_auto["points"]}[n] == pytest.approx(got[n], abs=1e-12)
    d = design_leveling(
        [{"id": "A", "H": 100, "fixed": False, "sigma_H": 0.005},
         {"id": "B", "fixed": False}, {"id": "C", "fixed": False}],
        [{"id": "AB", "from": "A", "to": "B", "sigma_mm": 2},
         {"id": "BC", "from": "B", "to": "C", "sigma_mm": 2},
         {"id": "AC", "from": "A", "to": "C", "sigma_mm": 3}],
    )
    assert d["datum"] == "weighted" and d["dof"] == 1
    sigA = next(p["sigma_H_mm"] for p in d["points"] if p["name"] == "A")
    # a-priori σ_A from the same N
    Q = np.linalg.inv(N)
    assert sigA == pytest.approx(float(np.sqrt(Q[0, 0]) * 1000.0), abs=1e-8)


def test_auto_without_datum_raises():
    pts = [{"name": "A", "H": 100.0, "fixed": False}, {"name": "B", "fixed": False}]
    obs = [{"id": "AB", "from": "A", "to": "B", "dh": 1.0, "sigma_mm": 2}]
    with pytest.raises(MeasuredNetworkError, match="未指定基准"):
        adjust_leveling_measured(pts, obs)


def test_free_rejects_hard_fixed_points():
    pts, obs = _g()
    with pytest.raises(MeasuredNetworkError, match="自由网|固定"):
        adjust_leveling_measured(pts, obs, datum="free")
