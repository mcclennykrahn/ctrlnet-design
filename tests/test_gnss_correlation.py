"""Cross-baseline covariance (same-session GNSS baselines): adjustment, reliability, session tests, closures, import."""
from __future__ import annotations

import copy
import json
from pathlib import Path

import numpy as np
import pytest
from scipy.stats import chi2

from ctrlnet.closures import gnss_closures
from ctrlnet.gnss_corr import (CorrelationError, assemble_covariance, attach_session_covariance, cross_blocks_from_rows,
                               parse_session_covariance)
from ctrlnet.measured_networks import MeasuredNetworkError, adjust_gnss3d_measured

REF = Path(__file__).resolve().parents[1] / "data" / "reference"
FRAC = 0.3  # cross block = FRAC × the second baseline's own covariance (positive definite for the pairs below)


def _flat(c):
    a = np.asarray(c, dtype=float).reshape(-1)
    return np.array([[a[0], a[1], a[2]], [a[1], a[3], a[4]], [a[2], a[4], a[5]]]) if a.size == 6 else a.reshape(3, 3)


def _gps():
    g = json.loads((REF / "ghilani_section_17_8_gps.json").read_text(encoding="utf-8"))
    return g["points"], copy.deepcopy(g["baselines"])


def _correlated(pairs=(("AC", "AE"), ("BD", "BF"))):
    """Ghilani §17.8 with a cross block between the listed baseline pairs (given once, on the first row of each pair)."""
    pts, base = _gps()
    by = {b["id"]: b for b in base}
    for a, b in pairs:
        by[a]["cross_cov"] = {b: [FRAC * v for v in _flat(by[b]["cov"]).reshape(-1)]}
    return pts, base


def _gls(pts, base, active=None):
    """Independent numpy GLS on the stacked baselines with the full covariance."""
    fixed = {p["name"]: np.array([p["X"], p["Y"], p["Z"]]) for p in pts if p.get("fixed")}
    unknown = [p["name"] for p in pts if not p.get("fixed")]
    idx = {n: k for k, n in enumerate(unknown)}
    rows = [b for k, b in enumerate(base) if active is None or k in active]
    A = np.zeros((3 * len(rows), 3 * len(unknown)))
    L = np.zeros(3 * len(rows))
    for r, b in enumerate(rows):
        L[3 * r:3 * r + 3] = [b["dX"], b["dY"], b["dZ"]]
        for nm, s in ((b["to"], 1.0), (b["from"], -1.0)):
            if nm in fixed:
                L[3 * r:3 * r + 3] -= s * fixed[nm]
            else:
                A[3 * r:3 * r + 3, 3 * idx[nm]:3 * idx[nm] + 3] = s * np.eye(3)
    ids = [b["id"] for b in rows]
    covs = [_flat(b["cov"]) for b in rows]
    Qy = np.zeros((3 * len(rows), 3 * len(rows)))
    for r, c in enumerate(covs):
        Qy[3 * r:3 * r + 3, 3 * r:3 * r + 3] = c
    for r, b in enumerate(rows):
        for o, v in (b.get("cross_cov") or {}).items():
            if o in ids:
                q = ids.index(o)
                m = np.asarray(v).reshape(3, 3)
                Qy[3 * r:3 * r + 3, 3 * q:3 * q + 3] = m
                Qy[3 * q:3 * q + 3, 3 * r:3 * r + 3] = m.T
    P = np.linalg.inv(Qy)
    Qx = np.linalg.inv(A.T @ P @ A)
    x = Qx @ A.T @ P @ L
    v = L - A @ x
    Qv = Qy - A @ Qx @ A.T
    return {"x": x.reshape(-1, 3), "names": unknown, "vtpv": float(v @ P @ v), "dof": A.shape[0] - A.shape[1],
            "P": P, "Qv": Qv, "Qy": Qy, "v": v, "ids": ids, "Qx": Qx}


def _pt(res, name):
    return next(p for p in res["points"] if p["name"] == name)


# ------------------------------------------------------------------------------------------------ adjustment
def test_adjustment_equals_independent_gls_with_full_covariance():
    pts, base = _correlated()
    g = _gls(pts, base)
    res = adjust_gnss3d_measured(pts, base, max_remove=0)
    for n, xyz in zip(g["names"], g["x"]):
        p = _pt(res, n)
        assert max(abs(p["X"] - xyz[0]), abs(p["Y"] - xyz[1]), abs(p["Z"] - xyz[2])) < 1e-7
    assert abs(res["vtpv"] - g["vtpv"]) < 1e-8 * max(1.0, g["vtpv"]) and res["dof"] == g["dof"]
    assert abs(res["sigma0_hat"] - np.sqrt(g["vtpv"] / g["dof"])) < 1e-10
    plain = adjust_gnss3d_measured(*_gps(), max_remove=0)
    assert abs(plain["vtpv"] - res["vtpv"]) > 1e-3  # the correlation really changes the solution
    assert res["correlation"]["n_groups"] == 2 and res["correlation"]["n_cross_blocks"] == 2
    assert [sorted(x["baselines"]) for x in res["correlation"]["groups"]] == [["AC", "AE"], ["BD", "BF"]]


def test_reliability_matches_hand_formulas_for_the_full_covariance():
    pts, base = _correlated()
    g = _gls(pts, base)
    res = adjust_gnss3d_measured(pts, base, max_remove=0)
    PQ = g["P"] @ g["Qv"]
    r_hand = np.diag(PQ)
    obs = {o["id"]: o for o in res["observations"]}
    for k, i in enumerate(g["ids"]):
        assert np.allclose(obs[i]["r_components"], r_hand[3 * k:3 * k + 3], atol=1e-9)
    assert abs(np.trace(PQ) - g["dof"]) < 1e-9  # Σ r_i = dof also for a full covariance
    delta0 = res["reliability"]["delta0"]
    mdb_hand = delta0 / np.sqrt(np.diag(g["P"] @ g["Qv"] @ g["P"]))
    for k, i in enumerate(g["ids"]):
        assert np.allclose(np.array(obs[i]["mdb_components"]) / 1000.0, mdb_hand[3 * k:3 * k + 3], rtol=1e-9)


def test_session_joint_test_is_the_q_dimensional_test_on_the_session_block():
    pts, base = _correlated()
    g = _gls(pts, base)
    res = adjust_gnss3d_measured(pts, base, max_remove=0, reliability_alpha=0.001)
    gj = {x["id"]: x for x in res["reliability"]["group_joint"]}
    assert len(gj) == 2
    sess = next(x for x in gj.values() if x["baselines"] == ["AC", "AE"])
    rows = [3 * g["ids"].index("AC") + c for c in range(3)] + [3 * g["ids"].index("AE") + c for c in range(3)]
    u = (g["P"] @ g["v"])[rows]
    M = (g["P"] @ g["Qv"] @ g["P"])[np.ix_(rows, rows)]
    M = 0.5 * (M + M.T)
    t_hand = float(u @ np.linalg.solve(M, u))
    assert sess["q"] == 6 and sess["q_eff"] == 6
    assert abs(sess["statistic"] - t_hand) < 1e-8 * max(1.0, t_hand)
    assert abs(sess["critical_value"] - chi2.isf(0.001, 6)) < 1e-6
    assert abs(sess["p_value"] - chi2.sf(t_hand, 6)) < 1e-9
    # MDB of the weakest direction: sqrt(λ0 / smallest eigenvalue of M)
    lam = float(np.linalg.eigvalsh(M)[0])
    assert abs(sess["mdb_max"] / 1000.0 - np.sqrt(sess["lambda0"] / lam)) < 1e-9


def test_default_is_unchanged_and_zero_cross_blocks_equal_the_old_result():
    pts, base = _gps()
    old = adjust_gnss3d_measured(pts, base)
    assert "correlation" not in old and "group_joint" not in old["reliability"]
    base0 = copy.deepcopy(base)
    base0[0]["cross_cov"] = {}
    assert json.dumps(adjust_gnss3d_measured(pts, base0), sort_keys=True) == json.dumps(old, sort_keys=True)
    base1 = copy.deepcopy(base)
    base1[0]["cross_cov"] = {"AE": [0.0] * 9}  # an explicit zero block = independent baselines
    new = adjust_gnss3d_measured(pts, base1)
    assert abs(new["vtpv"] - old["vtpv"]) < 1e-9 * old["vtpv"]
    assert np.allclose([p.get("X", 0) for p in new["points"]], [p.get("X", 0) for p in old["points"]], atol=1e-9)
    for a, b in zip(new["observations"], old["observations"]):
        assert abs(a["r_i"] - b["r_i"]) < 1e-9


def test_removing_a_baseline_re_solves_with_the_marginal_covariance_of_the_rest():
    pts, base = _correlated()
    blund = copy.deepcopy(base)
    k = [b["id"] for b in blund].index("AE")
    blund[k]["dX"] += 0.35
    blund[k]["dZ"] -= 0.3
    res = adjust_gnss3d_measured(pts, blund, joint_snooping="chi2")
    assert res["snooping"]["removed"] and res["snooping"]["removed"][0] in {"AE", "AC"}
    gone = set(res["snooping"]["removed"])
    keep = [i for i, b in enumerate(blund) if b["id"] not in gone]
    g = _gls(pts, blund, active=keep)
    for n, xyz in zip(g["names"], g["x"]):
        p = _pt(res, n)
        assert abs(p["X"] - xyz[0]) < 1e-6 and abs(p["Z"] - xyz[2]) < 1e-6


def test_robust_estimators_work_with_correlation():
    pts, base = _correlated()
    for method in ("igg3", "huber"):
        res = adjust_gnss3d_measured(pts, base, robust=method)
        assert res["robust"]["converged"] and res["correlation"]["n_groups"] == 2


# ------------------------------------------------------------------------------------------------ validation of input
def test_bad_cross_covariance_is_rejected():
    pts, base = _gps()
    bad = copy.deepcopy(base)
    bad[0]["cross_cov"] = {"AE": [0.9 * v for v in _flat(bad[0]["cov"]).reshape(-1)]}  # not PSD jointly
    with pytest.raises(MeasuredNetworkError, match="正定"):
        adjust_gnss3d_measured(pts, bad)
    unk = copy.deepcopy(base)
    unk[0]["cross_cov"] = {"NOPE": [0.0] * 8 + [1e-6]}
    with pytest.raises(MeasuredNetworkError, match="NOPE"):
        adjust_gnss3d_measured(pts, unk)
    two = copy.deepcopy(base)  # the same pair on both rows must agree
    two[0]["cross_cov"] = {"AE": [1e-6, 0, 0, 0, 1e-6, 0, 0, 0, 1e-6]}
    two[1]["cross_cov"] = {"AC": [2e-6, 0, 0, 0, 2e-6, 0, 0, 0, 2e-6]}
    with pytest.raises(MeasuredNetworkError, match="不一致"):
        adjust_gnss3d_measured(pts, two)
    ok = copy.deepcopy(two)  # ... and an asymmetric-looking but consistent pair is accepted (E[ab'] vs its transpose)
    ok[1]["cross_cov"] = {"AC": [1e-6, 0, 0, 0, 1e-6, 0, 0, 0, 1e-6]}
    assert adjust_gnss3d_measured(pts, ok)["correlation"]["n_cross_blocks"] == 1


# ------------------------------------------------------------------------------------------------ import formats
def _session_json(pts, base, pairs=(("AC", "AE"),)):
    by = {b["id"]: b for b in base}
    sessions = []
    for a, b in pairs:
        ca, cb = _flat(by[a]["cov"]), _flat(by[b]["cov"])
        X = FRAC * cb
        M = np.block([[ca, X], [X.T, cb]])
        sessions.append({"id": f"S_{a}{b}", "baselines": [a, b], "covariance": M.tolist()})
    return json.dumps({"sessions": sessions}), sessions


def _strip(base):
    out = copy.deepcopy(base)
    for r in out:
        r["kind"] = "gnss3d"
        r.pop("cross_cov", None)
    return out


def test_json_and_csv_import_give_the_same_cross_blocks_as_row_cross_cov():
    pts, base = _gps()
    text, sessions = _session_json(pts, base)
    rows, info = attach_session_covariance(_strip(base), parse_session_covariance(text))
    assert info["n_sessions"] == 1 and info["n_cross_blocks"] == 1
    by = {r["id"]: r for r in rows}
    assert by["AC"]["session"] == by["AE"]["session"] == "S_ACAE"
    ref = _correlated(pairs=(("AC", "AE"),))[1]
    blocks = cross_blocks_from_rows([r for r in rows], [r["id"] for r in rows])
    blocks_ref = cross_blocks_from_rows(ref, [r["id"] for r in ref])
    assert blocks.keys() == blocks_ref.keys()
    # AE row stores Cov(AE, AC) = Xᵀ; same block as the reference up to the stored orientation
    for key in blocks:
        assert np.allclose(blocks[key], blocks_ref[key], rtol=1e-9, atol=1e-18)
    a1 = adjust_gnss3d_measured(pts, rows, max_remove=0)
    a2 = adjust_gnss3d_measured(pts, ref, max_remove=0)
    assert abs(a1["vtpv"] - a2["vtpv"]) < 1e-9 * a2["vtpv"]
    # CSV with only the lower triangle
    M = np.asarray(sessions[0]["covariance"])
    lines = ["session,baseline_a,comp_a,baseline_b,comp_b,value"]
    names = sessions[0]["baselines"]
    for i in range(6):
        for j in range(i + 1):
            lines.append(f"S_ACAE,{names[i // 3]},{'XYZ'[i % 3]},{names[j // 3]},{'XYZ'[j % 3]},{float(M[i, j])!r}")
    rows_csv, info_csv = attach_session_covariance(_strip(base), parse_session_covariance("\n".join(lines)))
    assert info_csv["n_cross_blocks"] == 1
    a3 = adjust_gnss3d_measured(pts, rows_csv, max_remove=0)
    assert abs(a3["vtpv"] - a2["vtpv"]) < 1e-9 * a2["vtpv"]


def test_import_errors():
    pts, base = _gps()
    text, sessions = _session_json(pts, base)
    with pytest.raises(CorrelationError, match="没有基线"):
        attach_session_covariance(_strip(base)[:1], parse_session_covariance(text))  # AE missing
    with pytest.raises(CorrelationError, match="不对称"):
        s = json.loads(text)
        s["sessions"][0]["covariance"][0][5] += 1e-4
        parse_session_covariance(json.dumps(s))
    with pytest.raises(CorrelationError, match="6×6"):
        s = json.loads(text)
        s["sessions"][0]["covariance"] = [[1.0, 0.0], [0.0, 1.0]]
        parse_session_covariance(json.dumps(s))
    wrong = _strip(base)
    wrong[0]["cov"] = [v * 4 for v in wrong[0]["cov"]]  # file's own block disagrees with the project
    with pytest.raises(CorrelationError, match="不一致"):
        attach_session_covariance(wrong, parse_session_covariance(text))
    with pytest.raises(CorrelationError, match="正定"):  # redundant (dependent) baselines in one session
        a, b = _flat(base[0]["cov"]), _flat(base[0]["cov"])
        M = np.block([[a, a], [a, b]])
        rows = _strip(base)
        rows[1]["cov"] = base[0]["cov"]
        txt = json.dumps({"sessions": [{"id": "S", "baselines": ["AC", "AE"], "covariance": M.tolist()}]})
        attach_session_covariance(rows, parse_session_covariance(txt))
    with pytest.raises(CorrelationError, match="CSV 需要列"):
        parse_session_covariance("a,b\n1,2\n", "csv")


# ------------------------------------------------------------------------------------------------ closures
def test_loop_covariance_check_uses_the_cross_blocks():
    pts = [{"name": "A", "X": 0.0, "Y": 0.0, "Z": 0.0, "fixed": True}, {"name": "B"}, {"name": "C"}]
    c = np.diag([4e-6, 4e-6, 9e-6])
    x = 0.5 * c
    # loop A→B (b1), B→C (b2), C→A (b3); misclosure (0.01, -0.008, 0.012) m; b1 and b2 correlated
    w = np.array([0.01, -0.008, 0.012])
    base = [
        {"id": "b1", "from": "A", "to": "B", "dX": 100.0, "dY": 0.0, "dZ": 0.0, "cov": c.reshape(-1).tolist(),
         "session": "S", "cross_cov": {"b2": x.reshape(-1).tolist()}},
        {"id": "b2", "from": "B", "to": "C", "dX": 0.0, "dY": 100.0, "dZ": 0.0, "cov": c.reshape(-1).tolist(), "session": "S"},
        {"id": "b3", "from": "C", "to": "A", "dX": -100.0 + w[0], "dY": -100.0 + w[1], "dZ": w[2], "cov": c.reshape(-1).tolist()},
    ]
    res = gnss_closures(pts, base)
    lp = res["loops"][0]
    chk = lp["cov_check"]
    sgn_same = 1.0  # all three baselines run around the loop in the same direction
    Cw_hand = 3 * c + sgn_same * (x + x.T)
    ev, V = np.linalg.eigh(Cw_hand)
    z = V.T @ np.asarray([lp["wx_mm"], lp["wy_mm"], lp["wz_mm"]]) / 1000.0
    assert abs(chk["statistic"] - float(np.sum(z * z / ev))) < 1e-9 and chk["df"] == 3 and chk["correlated"]
    Ci = 3 * c
    assert abs(chk["stat_ignoring_correlation"] - float(np.asarray(w) @ np.linalg.solve(Ci, w))) < 1e-6
    assert chk["stat_ignoring_correlation"] != pytest.approx(chk["statistic"])
    # no cross blocks anywhere → no cov_check key, output unchanged
    base2 = copy.deepcopy(base)
    base2[0].pop("cross_cov")
    assert all("cov_check" not in x for x in gnss_closures(pts, base2)["loops"])
