"""Monte-Carlo comparison on synthetic 3-D GNSS networks: ignoring vs modelling cross-baseline correlation.

Network: random points (two fixed); every *session* has a hub receiver and two rovers observing together, so the two
baselines of a session (hub→r1, hub→r2) share the hub's error: with independent receiver errors ε_r ~ N(0, Σ) the
baseline errors are ε_r − ε_hub, ``Cov(Δ1, Δ2) = Σ`` and each baseline's own covariance is ``2Σ`` (correlation 0.5 per
component).  A second, uncorrelated variant of the same network (receiver errors per baseline) serves as the
"nothing to model" control.  The truth is exactly known, so for each noise draw we compare

* ``ignore``: the usual export, only each baseline's own 3×3 block (block-diagonal observation covariance);
* ``model``: the full covariance of every session (:mod:`ctrlnet.gnss_corr`).

Reported (means over networks, 95 % intervals clustered over networks): v̂ᵀP v̂ / dof (should be 1 for a correct model),
rate of the χ² global test at α = 0.05, coverage of the 95 % confidence ellipsoid of all unknown coordinates computed
from the formal covariance (σ0 = 1), the actual RMS coordinate error, and — per baseline and per session — the false
alarm rate of the q-dimensional test at ``alpha`` and its detection rate for an error of k·MDB (weakest direction).
"""
from __future__ import annotations

from math import sqrt
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np

from .gnss_corr import assemble_covariance, cross_blocks_from_rows
from .joint_test import chi2_critical_value, joint_group_test
from .measured_networks import _solve_gnss_lsq

__all__ = ["build_session_network", "simulate", "validate_correlation"]


def build_session_network(seed: int, n_points: int = 8, n_sessions: int = 9) -> Dict[str, Any]:
    from .gnss import ecef_to_enu_matrix, geodetic_to_ecef

    rng = np.random.default_rng(seed)
    for _ in range(200):
        lat, lon = 30.0 + 0.5 * rng.random(), 114.0 + 0.5 * rng.random()
        R = np.asarray(ecef_to_enu_matrix(lat, lon), dtype=float)
        origin = np.asarray(geodetic_to_ecef(lat, lon, 30.0), dtype=float)
        enu = rng.uniform(-3000.0, 3000.0, size=(n_points, 3)) * np.array([1.0, 1.0, 0.02])
        xyz = origin + enu @ R
        names = [f"P{i + 1}" for i in range(n_points)]
        fixed = [names[0], names[n_points // 2]]
        sessions = []
        for s in range(n_sessions):
            trio = [int(i) for i in rng.choice(n_points, size=3, replace=False)]
            sessions.append(trio)
        # connectivity of every point to the fixed ones through session baselines
        adj = {i: set() for i in range(n_points)}
        for hub, a, b in sessions:
            for r in (a, b):
                adj[hub].add(r)
                adj[r].add(hub)
        seen, todo = set(), [0]
        while todo:
            k = todo.pop()
            if k not in seen:
                seen.add(k)
                todo.extend(adj[k])
        if len(seen) == n_points:
            break
    else:
        raise RuntimeError("no connected session network found")
    sigma = 3.0e-3  # per receiver, ENU: (σ, σ, 2σ)
    Sig_enu = np.diag([sigma ** 2, sigma ** 2, (2 * sigma) ** 2])
    Sig = R.T @ Sig_enu @ R  # ECEF
    base: List[Dict[str, Any]] = []
    sess_of: List[int] = []
    for s, (hub, a, b) in enumerate(sessions):
        for r in (a, b):
            base.append({"id": f"S{s + 1}_{names[hub]}{names[r]}", "from": names[hub], "to": names[r],
                         "delta": xyz[r] - xyz[hub], "cov": 2.0 * Sig, "session": f"S{s + 1}"})
            sess_of.append(s)
    cross = {}
    for s in range(n_sessions):
        i, j = 2 * s, 2 * s + 1
        cross[(i, j)] = Sig.copy()
    return {"names": names, "xyz": xyz, "fixed": fixed, "baselines": base, "cross": cross, "Sig": Sig,
            "sessions": sessions, "sigma": sigma}


def simulate(net: Mapping[str, Any], rng: np.random.Generator, correlated: bool = True) -> np.ndarray:
    """One draw of the baseline observations (truth + receiver errors; ``correlated=False``: independent per baseline)."""
    base = net["baselines"]
    Sig = net["Sig"]
    L = np.linalg.cholesky(Sig)
    y = np.concatenate([b["delta"] for b in base])
    if correlated:
        for s in range(len(net["sessions"])):
            e = {r: L @ rng.standard_normal(3) for r in net["sessions"][s]}
            hub, a, b = net["sessions"][s]
            y[6 * s:6 * s + 3] += e[a] - e[hub]
            y[6 * s + 3:6 * s + 6] += e[b] - e[hub]
    else:
        L2 = np.linalg.cholesky(2.0 * Sig)
        for k in range(len(base)):
            y[3 * k:3 * k + 3] += L2 @ rng.standard_normal(3)
    return y


def _ci(vals: Sequence[float]) -> Dict[str, Any]:
    a = np.asarray(vals, dtype=float)
    m = float(a.mean())
    se = float(a.std(ddof=1) / sqrt(a.size)) if a.size > 1 else float("nan")
    return {"mean": m, "ci95": [m - 1.96 * se, m + 1.96 * se], "n_networks": int(a.size)}


def _rhs(base: Sequence[Mapping[str, Any]], ctrl: Mapping[str, np.ndarray], Y: np.ndarray) -> np.ndarray:
    """Observed-minus-fixed-contribution right-hand sides (trials × 3m) for the stacked baseline vectors ``Y``."""
    L = np.array(Y, dtype=float, copy=True)
    for k, b in enumerate(base):
        for nm, sign in ((b["to"], 1.0), (b["from"], -1.0)):
            if nm in ctrl:
                L[:, 3 * k:3 * k + 3] -= sign * np.asarray(ctrl[nm], dtype=float)
    return L


def validate_correlation(seeds: Sequence[int], *, trials: int = 400, alpha: float = 0.01,
                         ks: Sequence[float] = (1.0, 2.0)) -> Dict[str, Any]:
    from scipy.stats import chi2

    out: Dict[str, Any] = {"alpha": alpha, "seeds": [int(s) for s in seeds], "trials_per_network": trials,
                           "ks": list(ks), "by_truth": {}}
    for truth_corr in (True, False):
        keys = ("s02", "global_reject_5pct", "cover95_all_coords", "rmse_mm", "fa_baseline", "fa_session")
        acc = {m: {k: [] for k in keys} for m in ("ignore", "model")}
        det = {str(k): {m: {"baseline": [], "session": []} for m in ("ignore", "model")} for k in ks}
        for seed in seeds:
            net = build_session_network(int(seed))
            names, base = net["names"], net["baselines"]
            fixed = set(net["fixed"])
            unknown = [n for n in names if n not in fixed]
            ctrl = {n: net["xyz"][names.index(n)] for n in fixed}
            truth = np.concatenate([net["xyz"][names.index(n)] for n in unknown])
            nb, ns = len(base), len(net["sessions"])
            active = list(range(nb))
            sol = {"ignore": _solve_gnss_lsq(unknown, ctrl, base, active, None),
                   "model": _solve_gnss_lsq(unknown, ctrl, base, active, net["cross"])}
            dof = sol["model"]["dof"]
            crit_chi = float(chi2.isf(0.05, dof))
            crit_cov = float(chi2.isf(0.05, truth.size))
            groups = {"baseline": [[3 * b, 3 * b + 1, 3 * b + 2] for b in range(nb)],
                      "session": [list(range(6 * s, 6 * s + 6)) for s in range(ns)]}
            # test machinery of each procedure (its own P, Qv); the blunder direction/size come from the modelled system
            mach: Dict[str, Dict[str, List[Dict[str, Any]]]] = {}
            for m, sl in sol.items():
                P, Qv = sl["P"], sl["Qv"]
                PQP = P @ Qv @ P
                mach[m] = {}
                for kind, gl in groups.items():
                    lst = []
                    for g in gl:
                        M = PQP[np.ix_(g, g)]
                        M = 0.5 * (M + M.T)
                        jt = joint_group_test(P, Qv, g, alpha=alpha, power=0.8, scale=1.0, unit="m")
                        full = (jt.get("critical_value") is not None and jt.get("mdb_max") is not None
                                and int(jt.get("q_eff", 0)) == len(g))
                        lst.append({"rows": g, "ok": full, "jt": jt, "M": M,
                                    "Minv": np.linalg.inv(M) if full else None,
                                    "crit": float(jt["critical_value"]) if full else None})
                    mach[m][kind] = lst
            rng = np.random.default_rng(31_000 + int(seed))
            Y = np.stack([simulate(net, rng, truth_corr) for _ in range(trials)])
            L = _rhs(base, ctrl, Y)
            for m, sl in sol.items():
                A, P, Q = sl["A"], sl["P"], sl["Q"]
                X = L @ (Q @ A.T @ P).T
                V = L - X @ A.T
                vtpv = np.einsum("ti,ij,tj->t", V, P, V)
                E = X - truth
                acc[m]["s02"].append(float(np.mean(vtpv / dof)))
                acc[m]["global_reject_5pct"].append(float(np.mean(vtpv > crit_chi)))
                acc[m]["cover95_all_coords"].append(float(np.mean(np.einsum("ti,ij,tj->t", E, np.linalg.inv(Q), E) < crit_cov)))
                acc[m]["rmse_mm"].append(float(np.sqrt(np.mean(E * E)) * 1000.0))
                U = V @ P.T
                for kind, key in (("baseline", "fa_baseline"), ("session", "fa_session")):
                    rates = []
                    for t in mach[m][kind]:
                        if not (t["ok"] and mach["model"][kind][mach[m][kind].index(t)]["ok"]):
                            continue
                        u = U[:, t["rows"]]
                        rates.append(np.mean(np.einsum("ti,ij,tj->t", u, t["Minv"], u) > t["crit"]))
                    if rates:
                        acc[m][key].append(float(np.mean(rates)))
            # detection of a blunder of k × MDB along the weakest direction of the *modelled* group (same blunder for both)
            for kind in ("baseline", "session"):
                for k in ks:
                    hit = {"ignore": [], "model": []}
                    for gi, tm in enumerate(mach["model"][kind]):
                        if not (tm["ok"] and mach["ignore"][kind][gi]["ok"]):
                            continue
                        jt = tm["jt"]
                        d = np.asarray(jt["weakest_direction"], dtype=float)
                        mdb = float(jt["mdb_max"])
                        Yb = Y.copy()
                        Yb[:, tm["rows"]] += k * mdb * d
                        Lb = _rhs(base, ctrl, Yb)
                        for m, sl in sol.items():
                            A, P, Q = sl["A"], sl["P"], sl["Q"]
                            V = Lb - (Lb @ (Q @ A.T @ P).T) @ A.T
                            t = mach[m][kind][gi]
                            u = (V @ P.T)[:, t["rows"]]
                            hit[m].append(float(np.mean(np.einsum("ti,ij,tj->t", u, t["Minv"], u) > t["crit"])))
                    for m in hit:
                        if hit[m]:
                            det[str(k)][m][kind].append(float(np.mean(hit[m])))
        out["by_truth"]["correlated" if truth_corr else "uncorrelated"] = {
            "procedures": {m: {key: _ci(v) for key, v in d.items()} for m, d in acc.items()},
            "detection_rate": {k: {m: {kind: _ci(v) for kind, v in dd.items()} for m, dd in d.items()}
                               for k, d in det.items()}}
    return out
