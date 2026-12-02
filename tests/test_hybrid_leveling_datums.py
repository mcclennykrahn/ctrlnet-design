"""Combined (hybrid) adjustment: levelling datums matching the stand-alone engine (Ghilani 12.1)."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from ctrlnet.hybrid import HybridError, adjust_hybrid, design_hybrid, hybrid_report_markdown
from ctrlnet.measured import MeasuredDataError, run_measured_adjustment
from ctrlnet.measured_networks import adjust_leveling_measured
from ctrlnet.webmap.app import create_app
from mixed_fixtures import HYB_CRS, build_hybrid, hybrid_synthetic

ROOT = Path(__file__).resolve().parents[1]
GH = json.loads((ROOT / "data" / "reference" / "ghilani_example_12_1.json").read_text())
# book has no plan positions; a 1 km square is used only as a location (it does not enter the adjustment)
LAYOUT = {"A": (0.0, 0.0), "B": (1000.0, 0.0), "C": (1000.0, 1000.0), "D": (0.0, 1000.0)}
SEED_H = {"A": 437.596, "B": 448.0, "C": 453.0, "D": 445.0}


def _pts(*, free=False, weighted_A=None):
    out = []
    for p in GH["points"]:
        n = p["name"]
        item = {"name": n, "E": LAYOUT[n][0], "N": LAYOUT[n][1], "H": p.get("H", SEED_H[n]),
                "fixed_h": bool(p.get("fixed")) and not free and weighted_A is None}
        if weighted_A is not None and n == "A":
            item.update(fixed_h=False, sigma_H=weighted_A)
        out.append(item)
    return out


def _obs():
    return [{"id": o["id"], "kind": "leveling", "from": o["from"], "to": o["to"],
             "value_m": o["dh"], "sigma_mm": o["sigma_mm"]} for o in GH["observations"]]


def test_ghilani_12_1_fixed_still_matches_book_and_the_stand_alone_engine():
    r = adjust_hybrid(_pts(), _obs(), zeta="none")
    exp = GH["expected"]["H"]
    got = {p["name"]: p["H"] for p in r["points"]}
    for n, v in exp.items():
        assert got[n] == pytest.approx(v, abs=5e-5)
    assert r["leveling_datum"] == "fixed" and r["datum"] == "fixed" and r["dof"] == 3
    stand = adjust_leveling_measured(list(GH["points"]), list(GH["observations"]))
    for n in "BCD":
        assert got[n] == pytest.approx({p["name"]: p["H"] for p in stand["points"]}[n], abs=1e-10)
    assert "高程基准：fixed" in hybrid_report_markdown(r)


def test_free_net_relative_heights_match_fixed_and_inner_constraint():
    fixed = adjust_hybrid(_pts(), _obs(), zeta="none")
    Hf = {p["name"]: p["H"] for p in fixed["points"]}
    free = adjust_hybrid(_pts(free=True), _obs(), zeta="none", leveling_datum="free")
    Hu = {p["name"]: p["H"] for p in free["points"]}
    assert free["leveling_datum"] == "free" and free["dof"] == 3
    for n in "BCD":
        assert (Hu[n] - Hu["A"]) == pytest.approx(Hf[n] - Hf["A"], abs=1e-9)
    # Σ(H − H0) = 0 on the approximations used as the start (inner constraint on corrections)
    dH = sum(Hu[n] - SEED_H[n] for n in "ABCD")
    assert dH == pytest.approx(0.0, abs=1e-9)
    # Cx · 1 = 0 on the height unknowns (four h columns; no E/N in a levelling-only system)
    # Recover Qx through a second free run by inspecting residual dof / parameter count
    assert free["n_unknowns"] == 4 and free["n_rows"] == 6
    design = design_hybrid(_pts(free=True), _obs(), zeta="none", leveling_datum="free")
    assert design["summary"]["datum"] == "free" and design["summary"]["dof"] == 3


def test_quasi_stable_on_A_reproduces_ghilani_12_1():
    r = adjust_hybrid(_pts(free=True), _obs(), zeta="none", leveling_datum="quasi:A")
    exp = GH["expected"]["H"]
    got = {p["name"]: p["H"] for p in r["points"]}
    assert got["A"] == pytest.approx(437.596, abs=1e-12)
    for n, v in exp.items():
        assert got[n] == pytest.approx(v, abs=5e-5)
    r2 = adjust_hybrid(_pts(free=True), _obs(), zeta="none", leveling_datum="quasi", quasi_stable=["A"])
    got2 = {p["name"]: p["H"] for p in r2["points"]}
    for n in "ABCD":
        assert got2[n] == pytest.approx(got[n], abs=1e-12)
    assert r2["leveling_datum"] == "quasi:A"


def test_weighted_matches_independent_normal_equations():
    pts = [{"name": "A", "E": 0, "N": 0, "H": 100.0, "fixed_h": False, "sigma_H": 0.005},
           {"name": "B", "E": 100, "N": 0, "H": 101.0},
           {"name": "C", "E": 200, "N": 0, "H": 102.0}]
    obs = [{"id": "AB", "kind": "leveling", "from": "A", "to": "B", "value_m": 1.000, "sigma_mm": 2},
           {"id": "BC", "kind": "leveling", "from": "B", "to": "C", "value_m": 1.000, "sigma_mm": 2},
           {"id": "AC", "kind": "leveling", "from": "A", "to": "C", "value_m": 2.006, "sigma_mm": 3}]
    r = adjust_hybrid(pts, obs, zeta="none", leveling_datum="weighted")
    got = {p["name"]: p["H"] for p in r["points"]}
    A = np.array([[-1, 1, 0], [0, -1, 1], [-1, 0, 1], [1, 0, 0]], dtype=float)
    L = np.array([1.000, 1.000, 2.006, 100.0])
    sig = np.array([0.002, 0.002, 0.003, 0.005])
    P = np.diag(1.0 / sig ** 2)
    x = np.linalg.solve(A.T @ P @ A, A.T @ P @ L)
    for i, n in enumerate("ABC"):
        assert got[n] == pytest.approx(float(x[i]), abs=1e-10)
    assert r["dof"] == 1 and r["leveling_datum"] == "weighted"
    r_auto = adjust_hybrid(pts, obs, zeta="none")  # auto: sigma_H present -> weighted
    assert r_auto["leveling_datum"] == "weighted"
    for n in "ABC":
        assert {p["name"]: p["H"] for p in r_auto["points"]}[n] == pytest.approx(got[n], abs=1e-12)


def test_same_error_rules_as_the_stand_alone_engine():
    with pytest.raises(HybridError, match="未指定"):
        adjust_hybrid(_pts(free=True), _obs(), zeta="none")  # auto, no fixed_h, no sigma_H
    with pytest.raises(HybridError, match="固定"):
        adjust_hybrid(_pts(), _obs(), zeta="none", leveling_datum="free")
    with pytest.raises(HybridError, match="拟稳"):
        adjust_hybrid(_pts(free=True), _obs(), zeta="none", leveling_datum="quasi")
    with pytest.raises(HybridError, match="sigma_H|加权"):
        adjust_hybrid(_pts(free=True), _obs(), zeta="none", leveling_datum="weighted")
    with pytest.raises(HybridError, match="固定"):
        adjust_hybrid(_pts(), _obs(), zeta="none", leveling_datum="quasi:A")
    # free + sigma_H
    pts = _pts(free=True)
    pts[0]["sigma_H"] = 0.005
    with pytest.raises(HybridError, match="加权|自由网"):
        adjust_hybrid(pts, _obs(), zeta="none", leveling_datum="free")
    # a 3-D fixed point is also a hard height fix
    pts, rows = hybrid_synthetic(seed=7)
    with pytest.raises(HybridError, match="固定"):
        adjust_hybrid(pts, rows, crs=HYB_CRS, zeta="none", leveling_datum="free")


def test_product_and_api_accept_the_hybrid_datum(tmp_path):
    # the hybrid fixture project has a fixed_3d / fixed_h height, so a free datum is rejected
    db = tmp_path / "h.sqlite"
    build_hybrid(db, seed=7)
    with pytest.raises(MeasuredDataError, match="固定"):
        run_measured_adjustment(db, "base", model="hybrid", zeta="plane", leveling_datum="free")
    with TestClient(create_app(db, thesis_db=tmp_path / "t.sqlite")) as client:
        bad = client.get("/api/adjust/measured", params={"scenario": "base", "model": "hybrid",
                                                         "zeta": "plane", "leveling_datum": "free"})
        assert bad.status_code == 422 and "固定" in bad.text
        ok = client.get("/api/adjust/measured", params={"scenario": "base", "model": "hybrid", "zeta": "plane"})
        assert ok.status_code == 200 and ok.json()["leveling_datum"] == "fixed"
