"""Pre-adjustment closure checks (ctrlnet.closures): levelling loops / routes / forward-back and GNSS loops /
routes / repeated baselines.

Real data: Ghilani & Wolf Example 12.1 (levelling) and Section 17.8 (GPS). Independent checks:
* misclosures recomputed here directly from the published values,
* the identity W = Σ sign·v with the residuals v = observed − adjusted of the existing least-squares
  adjustment (Σ sign·adjusted = 0 around a loop, = known_end − known_start along a route).
"""

from __future__ import annotations

import json
import subprocess
import sys
from math import sqrt
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from ctrlnet.closures import (ClosureError, closures_from_payload, closures_markdown, gnss_closures,
                              leveling_closures, leveling_k, minimum_cycle_basis)
from ctrlnet.measured_networks import adjust_gnss3d_measured, adjust_leveling_measured

ROOT = Path(__file__).resolve().parents[1]
REF = ROOT / "data" / "reference"
sys.path.insert(0, str(ROOT / "tests"))
from mixed_fixtures import build, build_hybrid, hybrid_synthetic  # noqa: E402


def _ref(name):
    return json.loads((REF / name).read_text(encoding="utf-8"))


def _signed(ids):
    return [(i[1:], -1) if i.startswith("−") else (i, 1) for i in ids]


# ---- levelling: Ghilani Example 12.1 --------------------------------------------------------------
def test_ghilani_12_1_loops_match_hand_sums_and_adjustment_residuals():
    d = _ref("ghilani_example_12_1.json")
    res = leveling_closures(d["points"], d["observations"])
    dh = {o["id"]: o["dh"] for o in d["observations"]}
    assert res["n_loops"] == 6 - 4 + 1 and res["n_routes"] == 0 and res["n_repeats"] == 0  # one known point
    hand = {"A → B → C → A": dh["AB"] + dh["BC"] - dh["AC"],
            "A → B → D → A": dh["AB"] + dh["BD"] + dh["DA"],
            "A → C → D → A": dh["AC"] + dh["CD"] + dh["DA"]}
    got = {lp["route"]: lp["w_mm"] for lp in res["loops"]}
    assert got.keys() == hand.keys()
    for k, v in hand.items():
        assert got[k] == pytest.approx(v * 1000.0, abs=1e-9)
    assert sorted(round(v) for v in got.values()) == [-12, -6, 10]  # mm, from the book's 3-decimal dh
    # no length_km in the book → misclosures listed, tolerance not judged
    assert all(lp["limit_mm"] is None and lp["ok"] is None for lp in res["loops"]) and res["n_unchecked"] == 3
    adj = adjust_leveling_measured(d["points"], d["observations"])
    v = {o["id"]: o["residual_mm"] for o in adj["observations"]}
    for lp in res["loops"]:
        assert lp["w_mm"] == pytest.approx(sum(s * v[i] for i, s in _signed(lp["observations"])), abs=1e-6)


def test_leveling_tolerance_routes_and_forward_back():
    pts = [{"name": "BM1", "H": 100.000, "fixed": True}, {"name": "BM2", "H": 101.250, "fixed": True},
           {"name": "P"}, {"name": "Q"}]
    obs = [{"id": "1", "from": "BM1", "to": "P", "dh": 0.500, "length_km": 1.0},
           {"id": "2", "from": "P", "to": "Q", "dh": 0.400, "length_km": 1.5},
           {"id": "3", "from": "Q", "to": "BM2", "dh": 0.362, "length_km": 1.5},   # route W = +12 mm, L = 4 km
           {"id": "4", "from": "Q", "to": "BM1", "dh": -0.905, "length_km": 3.0},   # loop BM1-P-Q: W = −5 mm
           {"id": "2b", "from": "Q", "to": "P", "dh": -0.395, "length_km": 1.5}]    # back run: +5 mm
    r3 = leveling_closures(pts, obs, grade="3")
    route = next(lp for lp in r3["loops"] if lp["kind"] == "route")
    assert route["route"] == "BM1 → P → Q → BM2" and route["known"] == ["BM1", "BM2"]
    assert route["w_mm"] == pytest.approx(12.0, abs=1e-9) and route["length_km"] == pytest.approx(4.0)
    assert route["limit_mm"] == pytest.approx(12 * sqrt(4.0)) and route["ok"] is True
    loop = next(lp for lp in r3["loops"] if lp["kind"] == "loop")
    assert abs(loop["w_mm"]) == pytest.approx(5.0, abs=1e-9) and loop["length_km"] == pytest.approx(5.5)
    rep = r3["repeats"][0]
    assert rep["opposite"] and rep["w_mm"] == pytest.approx(5.0, abs=1e-9) and rep["limit_mm"] == pytest.approx(12 * sqrt(1.5))
    r2 = leveling_closures(pts, obs, grade="2")  # 4√4 = 8 mm < 12 mm → route fails at 二等
    assert next(lp for lp in r2["loops"] if lp["kind"] == "route")["ok"] is False and r2["n_failed"] >= 1
    assert r2["rule"] == "二等 ±4√L mm"
    md = closures_markdown(r2)
    assert "附合 | BM1 → P → Q → BM2" in md and "**超限**" in md and "往返" in md


def test_leveling_k_parsing_and_errors():
    assert leveling_k("二等")[0] == 4 and leveling_k(3)[0] == 12 and leveling_k("4")[0] == 20
    assert leveling_k("8.5")[0] == 8.5 and leveling_k("8.5")[2] is None
    for bad in ("abc", "0", "-3", "5000"):
        with pytest.raises(ClosureError):
            leveling_k(bad)
    with pytest.raises(ClosureError):
        leveling_closures([{"name": "A", "fixed": True}], [{"from": "A", "to": "B", "dh": 1}])


def test_mw_per_km_total_standard_deviation():
    # 21 independent loops (a ladder) so M_W is applicable; every loop misclosure is +6 mm on L = 4 km
    pts = [{"name": "A0", "H": 0.0, "fixed": True}] + [{"name": f"{s}{i}"} for i in range(22) for s in "AB" if (s, i) != ("A", 0)]
    obs = []
    for i in range(22):
        obs.append({"id": f"r{i}", "from": f"A{i}", "to": f"B{i}", "dh": 0.0, "length_km": 1.0})
    for i in range(21):
        obs.append({"id": f"a{i}", "from": f"A{i}", "to": f"A{i + 1}", "dh": 0.0, "length_km": 1.0})
        obs.append({"id": f"b{i}", "from": f"B{i}", "to": f"B{i + 1}", "dh": 0.0, "length_km": 1.0})
    obs[0]["dh"] = 0.0
    for i in range(21):  # r_{i+1} carries +6 mm per rung step relative to r_i
        obs[i + 1]["dh"] = 0.006 * (i + 1)
    res = leveling_closures(pts, obs, grade="3")
    assert res["n_loops"] == 21 and res["mw_applicable"] and res["mw_loops"] == 21
    assert all(abs(abs(lp["w_mm"]) - 6.0) < 1e-9 and lp["length_km"] == pytest.approx(4.0) for lp in res["loops"])
    assert res["mw_mm"] == pytest.approx(sqrt(36.0 / 4.0)) and res["mw_limit_mm"] == 6.0


# ---- GNSS: Ghilani Section 17.8 -------------------------------------------------------------------
def test_ghilani_17_8_gnss_loops_route_repeats():
    g = _ref("ghilani_section_17_8_gps.json")
    res = gnss_closures(g["points"], g["baselines"], a_mm=5.0, b_ppm=1.0)
    pairs = {frozenset((b["from"], b["to"])) for b in g["baselines"]}
    assert res["n_loops"] == len(pairs) - 6 + 1 == 6 and res["n_routes"] == 1 and res["n_repeats"] == 2
    vec = {b["id"]: np.array([b["dX"], b["dY"], b["dZ"]]) for b in g["baselines"]}
    known = {p["name"]: np.array([p["X"], p["Y"], p["Z"]]) for p in g["points"] if p.get("fixed")}
    lengths = [np.linalg.norm(v) for v in vec.values()]
    sigma = sqrt(5.0 ** 2 + (1.0 * np.mean(lengths) / 1000.0) ** 2)
    assert res["sigma_mm"] == pytest.approx(sigma) and res["mean_baseline_km"] == pytest.approx(np.mean(lengths) / 1000)
    adj = adjust_gnss3d_measured(g["points"], g["baselines"])
    v = {o["id"]: np.array(o["residual_mm"]) for o in adj["observations"]}
    for lp in res["loops"]:
        w = sum(s * vec[i] for i, s in _signed(lp["observations"])) * 1000.0
        if lp["kind"] == "route":
            w = w - (known[lp["known"][1]] - known[lp["known"][0]]) * 1000.0
        assert [lp["wx_mm"], lp["wy_mm"], lp["wz_mm"]] == pytest.approx(list(w), abs=1e-6)
        assert lp["ws_mm"] == pytest.approx(np.linalg.norm(w))
        # identity with the least-squares residuals of the adjustment
        assert list(w) == pytest.approx(list(sum(s * v[i] for i, s in _signed(lp["observations"]))), abs=1e-4)
        n = lp["n"]
        assert lp["limit_component_mm"] == pytest.approx(3 * sqrt(n) * sigma)
        assert lp["limit_mm"] == pytest.approx(3 * sqrt(3 * n) * sigma)
    route = next(lp for lp in res["loops"] if lp["kind"] == "route")
    assert route["known"] == ["A", "B"] and route["route"].startswith("A → ") and route["route"].endswith(" → B")
    for rp in res["repeats"]:
        a, b = rp["ids"]
        assert rp["ds_mm"] == pytest.approx(abs(np.linalg.norm(vec[a]) - np.linalg.norm(vec[b])) * 1000.0)
        assert rp["limit_mm"] == pytest.approx(2 * sqrt(2) * sigma)
    # a 0.2 m blunder in DE breaks every loop through D–E
    bad = [dict(b, dZ=b["dZ"] + 0.2) if b["id"] == "DE" else b for b in g["baselines"]]
    rb = gnss_closures(g["points"], bad, a_mm=5.0, b_ppm=1.0)
    failed = [lp for lp in rb["loops"] if not lp["ok"]]
    assert failed and all(any(i.lstrip("−") == "DE" for i in lp["observations"]) for lp in failed)


def test_minimum_cycle_basis_prefers_short_loops():
    # square with a diagonal: the two triangles (not the outer square) form the basis
    nodes = ["A", "B", "C", "D"]
    edges = [("A", "B", 1.0), ("B", "C", 1.0), ("C", "D", 1.0), ("D", "A", 1.0), ("A", "C", 1.4)]
    basis = minimum_cycle_basis(nodes, edges)
    assert sorted(map(sorted, basis)) == [[0, 1, 4], [2, 3, 4]]


def test_gnss_errors():
    g = _ref("ghilani_section_17_8_gps.json")
    with pytest.raises(ClosureError):
        gnss_closures(g["points"], g["baselines"], a_mm=0, b_ppm=0)
    with pytest.raises(ClosureError):
        gnss_closures(g["points"], [{"id": "x", "from": "A", "to": "Z", "dX": 1, "dY": 1, "dZ": 1}])


# ---- project / API / CLI --------------------------------------------------------------------------
def test_hybrid_project_payload_and_blunder(tmp_path):
    from ctrlnet.store import snapshot
    db = tmp_path / "hyb.sqlite"
    build_hybrid(db, seed=7)
    res = closures_from_payload(snapshot(db, None)["payload"], grade="3", a_mm=5.0, b_ppm=1.0)
    kinds = [n["network"] for n in res["networks"]]
    assert kinds == ["leveling", "gnss3d"]
    lev = res["networks"][0]
    assert lev["n_loops"] == 2 and lev["n_routes"] == 1  # loop P2-P3-P4-P6-P5 + P3-P5 chord; P2/P3 benchmarks
    assert lev["n_failed"] == 0 and all(lp["length_km"] for lp in lev["loops"])
    db2 = tmp_path / "hyb_bad.sqlite"
    build_hybrid(db2, seed=7, blunder=("L46", 0.10))
    bad = closures_from_payload(snapshot(db2, None)["payload"], grade="3")["networks"][0]
    failed = [lp for lp in bad["loops"] if lp["ok"] is False]
    assert failed and all("L46" in [i.lstrip("−") for i in lp["observations"]] for lp in failed)


def test_api_and_cli(tmp_path):
    from ctrlnet.webmap.app import create_app
    db = tmp_path / "gnss.sqlite"
    build("gnss", db)
    with TestClient(create_app(db)) as client:
        r = client.get("/api/closures?gnss_a=5&gnss_b=1")
        assert r.status_code == 200
        net = r.json()["networks"][0]
        assert net["network"] == "gnss3d" and net["n_loops"] == 6 and net["n_routes"] == 1 and net["n_repeats"] == 2
        md = client.get("/api/closures?gnss_a=5&gnss_b=1&format=md")
        assert md.status_code == 200 and "GNSS 三维网" in md.text and "attachment" in md.headers["content-disposition"]
        assert client.get("/api/closures?grade=abc").status_code == 200  # no levelling → grade unused
        assert client.get("/api/closures?gnss_a=-1").status_code == 422
        assert client.get("/api/closures?gnss_a=0&gnss_b=0").status_code == 422
    db2 = tmp_path / "lev.sqlite"
    build("leveling", db2)
    with TestClient(create_app(db2)) as client:
        assert client.get("/api/closures?grade=abc").status_code == 422
        lev = client.get("/api/closures").json()["networks"][0]
        assert sorted(round(lp["w_mm"]) for lp in lev["loops"]) == [-12, -6, 10]
    ref = str(REF / "ghilani_example_12_1.json")
    run = subprocess.run([sys.executable, "-m", "ctrlnet", "closures", ref, "--format", "json"],
                         capture_output=True, text=True, cwd=ROOT, env={"PYTHONPATH": str(ROOT / "src"), "PATH": ""})
    assert run.returncode == 0, run.stderr
    assert json.loads(run.stdout)["networks"][0]["n_loops"] == 3
    run = subprocess.run([sys.executable, "-m", "ctrlnet", "closures", "--project", str(db), "--gnss-a", "0.1",
                          "--gnss-b", "0", "--strict"], capture_output=True, text=True, cwd=ROOT,
                         env={"PYTHONPATH": str(ROOT / "src"), "PATH": ""})
    assert run.returncode == 1 and "**超限**" in run.stdout, run.stderr  # 0.1 mm receiver: everything fails
