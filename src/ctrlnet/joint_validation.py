"""Monte-Carlo validation of the whole-baseline q-dimensional test on synthetic 3-D GNSS networks.

Everything is linear (σ0 = 1), so for a baseline ``b`` with row selector ``C`` and an injected gross error ``C∇``
the statistic ``T_q`` of :mod:`ctrlnet.joint_test` is exactly ``χ²(q, λ)`` with ``λ = ∇ᵀ M ∇``.  This module checks
that on random networks:

* **false alarm** — no error injected: the rate of ``T_q > χ²_α(q)`` per baseline must equal α;
* **detection** — a whole-baseline error of size ``k · MDB(d)`` along a direction ``d`` (weakest, strongest, random):
  the rate must equal the theoretical power ``γ(α, q, k² λ0)``; for ``k = 1`` this is the chosen power (0.80);
* the same errors seen by the component-wise w-tests (max |w_j| over the three components) for comparison;
* numeric λ0(α, q, γ) against published tables (Ferguson 1996 Table 3; Baarda 1968 nomogram extracts as printed in
  Ogundare 2019, App. A).
"""

from __future__ import annotations

from math import sqrt
from statistics import NormalDist
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np

from .joint_test import (chi2_critical_value, equal_lambda_alpha, joint_group_test, joint_noncentrality,
                         joint_power)

# ---- published reference values -------------------------------------------------------------------------------
# Ferguson (1996), A Course in Large Sample Theory, Table 3 (Fix tables of the non-central χ²): λ for α = 0.05,
# β (power) = 0.80, f degrees of freedom.  The 1-df value is also λ0 = 7.849 of the design-stage convention.
FERGUSON_ALPHA005_POWER080 = {1: 7.849, 2: 9.635, 3: 10.903, 4: 11.935}
# Same quantity, more df, as tabulated by the R package pwrss / Cohen-type power tables (λ at α = 0.05, power 0.80).
POWER_TABLE_ALPHA005_POWER080 = {5: 12.828, 6: 13.624, 7: 14.351, 8: 15.022, 9: 15.650, 10: 16.241}
# Teunissen (2024), Network quality control 2nd ed., sect. 3.5: λ(α1 = 0.001, 1, γ = 0.80) = 17.075.
TEUNISSEN_BAARDA_Q1 = (0.001, 1, 0.80, 17.075)
# Baarda 1968 nomogram extracts (Ogundare 2019, App. A, Table A.2): for λ0 = 17.0, power 0.80 the significance level
# α of the df-dimensional test that has the same bound as the one-dimensional α0 = 0.001 test.
BAARDA_TABLE_A2_LAMBDA = 17.0
BAARDA_TABLE_A2 = {3: 0.006, 4: 0.009, 5: 0.013, 6: 0.018, 7: 0.025, 8: 0.030, 9: 0.038, 10: 0.043,
                   12: 0.056, 18: 0.094, 20: 0.107, 22: 0.119, 24: 0.132, 28: 0.158, 30: 0.167}


def lambda_table_comparison() -> Dict[str, Any]:
    """Numeric λ0 / α_q against the published values above (absolute and relative differences)."""
    rows: List[Dict[str, Any]] = []
    for table, src in ((FERGUSON_ALPHA005_POWER080, "Ferguson 1996, Table 3"),
                       (POWER_TABLE_ALPHA005_POWER080, "power table (α=0.05, 1−β=0.80)")):
        for q, ref in table.items():
            num = joint_noncentrality(q, 0.05, 0.80)
            rows.append({"what": "lambda0(q, alpha=0.05, power=0.80)", "q": q, "source": src, "reference": ref,
                         "numeric": num, "abs_diff": abs(num - ref), "tolerance": 0.0006})
    a0, q, pw, ref = TEUNISSEN_BAARDA_Q1
    num = joint_noncentrality(q, a0, pw)
    rows.append({"what": "lambda0(q=1, alpha=0.001, power=0.80)", "q": 1, "source": "Teunissen 2024, sect. 3.5 (17.075)",
                 "reference": ref, "numeric": num, "abs_diff": abs(num - ref), "tolerance": 0.0006})
    for q, ref in BAARDA_TABLE_A2.items():
        num = equal_lambda_alpha(q, BAARDA_TABLE_A2_LAMBDA, 0.80)
        rows.append({"what": "alpha_q with lambda0 = 17.0, power 0.80", "q": q,
                     "source": "Baarda 1968 nomogram (Ogundare 2019, App. A, Table A.2)", "reference": ref,
                     "numeric": num, "abs_diff": abs(num - ref), "rel_diff": abs(num - ref) / ref,
                     "tolerance": 0.10, "tolerance_kind": "relative (nomogram readings, 2 digits)"})
    for r in rows:
        if r.get("tolerance_kind"):
            r["ok"] = bool(r["rel_diff"] <= r["tolerance"])
        else:
            r["ok"] = bool(r["abs_diff"] <= r["tolerance"])
    return {"rows": rows, "all_ok": all(r["ok"] for r in rows)}


# ---- synthetic networks ---------------------------------------------------------------------------------------

def build_network(seed: int, n_points: int = 6, n_chords: int = 3) -> Dict[str, Any]:
    """Random 3-D GNSS network: a ring of baselines plus chords; two fixed points; realistic ENU covariances.

    Each baseline covariance is rotated from local ENU to ECEF (σ_E = σ_N = 3 mm + 0.5 ppm·L, σ_U = 2σ_E, with
    mild random correlations), so the three components in ECEF are correlated.
    """
    from .gnss import ecef_to_enu_matrix, geodetic_to_ecef

    rng = np.random.default_rng(seed)
    lat, lon = 30.0 + 0.5 * rng.random(), 114.0 + 0.5 * rng.random()
    R = np.asarray(ecef_to_enu_matrix(lat, lon), dtype=float)
    origin = np.asarray(geodetic_to_ecef(lat, lon, 30.0), dtype=float)
    enu = rng.uniform(-3000.0, 3000.0, size=(n_points, 3)) * np.array([1.0, 1.0, 0.02])
    xyz = origin + enu @ R  # ENU rows → ECEF
    names = [f"P{i + 1}" for i in range(n_points)]
    edges = [(i, (i + 1) % n_points) for i in range(n_points)]
    pool = [(i, j) for i in range(n_points) for j in range(i + 1, n_points) if (i, j) not in edges and (j, i) not in edges]
    for k in rng.permutation(len(pool))[:n_chords]:
        edges.append(pool[k])
    fixed = [0, n_points // 2]
    base: List[Dict[str, Any]] = []
    for k, (i, j) in enumerate(edges):
        length = float(np.linalg.norm(xyz[j] - xyz[i]))
        se = (3.0 + 0.0005 * length) * 1e-3
        corr = np.eye(3)
        for a, b in ((0, 1), (0, 2), (1, 2)):
            corr[a, b] = corr[b, a] = rng.uniform(-0.3, 0.3)
        sd = np.array([se, se, 2.0 * se])
        cov_enu = corr * np.outer(sd, sd)
        if np.linalg.eigvalsh(cov_enu).min() <= 0.0:
            cov_enu = np.diag(sd ** 2)
        cov = R.T @ cov_enu @ R
        base.append({"id": f"B{k + 1}", "from": names[i], "to": names[j], "delta": xyz[j] - xyz[i],
                     "cov": 0.5 * (cov + cov.T)})
    return {"names": names, "xyz": xyz, "fixed": [names[i] for i in fixed], "baselines": base}


def system_matrices(net: Mapping[str, Any]) -> Dict[str, Any]:
    """A, Qy, P, Qx, Qv and the hat-residual operator Rv for the network (all baselines active)."""
    names, fixed = net["names"], set(net["fixed"])
    unknown = [n for n in names if n not in fixed]
    idx = {n: i for i, n in enumerate(unknown)}
    base = net["baselines"]
    m, u = 3 * len(base), 3 * len(unknown)
    A, Q = np.zeros((m, u)), np.zeros((m, m))
    for r, b in enumerate(base):
        rows = slice(3 * r, 3 * r + 3)
        Q[rows, rows] = b["cov"]
        for name, sign in ((b["to"], 1.0), (b["from"], -1.0)):
            if name in idx:
                A[rows, 3 * idx[name]:3 * idx[name] + 3] += sign * np.eye(3)
    P = np.linalg.inv(Q)
    Qx = np.linalg.inv(A.T @ P @ A)
    Qv = Q - A @ Qx @ A.T
    Qv = 0.5 * (Qv + Qv.T)
    Rv = np.eye(m) - A @ Qx @ A.T @ P  # v = Rv @ y
    return {"A": A, "Q": Q, "P": P, "Qx": Qx, "Qv": Qv, "Rv": Rv, "m": m, "u": u, "dof": m - u,
            "labels": [b["id"] for b in base for _ in range(3)], "unknown": unknown}


def _block_stats(sysm: Mapping[str, Any], b: int, alpha: float, power: float) -> Dict[str, Any]:
    rows = [3 * b, 3 * b + 1, 3 * b + 2]
    info = joint_group_test(sysm["P"], sysm["Qv"], rows, alpha=alpha, power=power, scale=1.0, unit="m")
    PQvP = sysm["P"] @ sysm["Qv"] @ sysm["P"]
    M = PQvP[np.ix_(rows, rows)]
    M = 0.5 * (M + M.T)
    return {"rows": rows, "info": info, "M": M}


def _statistic(sysm: Mapping[str, Any], M: np.ndarray, rows: Sequence[int], V: np.ndarray) -> np.ndarray:
    """T_q for each row of ``V`` (trials × m residual vectors)."""
    U = (V @ sysm["P"].T)[:, rows]
    Minv = np.linalg.inv(M)
    return np.einsum("ti,ij,tj->t", U, Minv, U)


def _w_max(sysm: Mapping[str, Any], rows: Sequence[int], V: np.ndarray) -> np.ndarray:
    P, Qv = sysm["P"], sysm["Qv"]
    K = P @ Qv @ P
    denom = np.sqrt(np.clip(np.diag(K)[rows], 1e-300, None))
    W = (V @ P.T)[:, rows] / denom
    return np.max(np.abs(W), axis=1)


def wilson(k: int, n: int, z: float = 1.96) -> Tuple[float, float]:
    p = k / n
    den = 1.0 + z * z / n
    c = (p + z * z / (2 * n)) / den
    h = z * sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return c - h, c + h


def validate(seeds: Sequence[int], *, alpha: float = 0.001, power: float = 0.80, trials_h0: int = 20000,
             trials_ha: int = 4000, ks: Sequence[float] = (0.5, 1.0, 1.5), n_random_dirs: int = 2,
             extra_alphas: Sequence[float] = (0.01, 0.05)) -> Dict[str, Any]:
    """Run the false-alarm and detection experiments; returns pooled and per-seed numbers (JSON-serialisable)."""
    nd = NormalDist()
    per_seed: List[Dict[str, Any]] = []
    fa: Dict[float, Dict[str, Any]] = {a: {"events": 0, "tests": 0, "w_events": 0, "w_tests": 0, "per_trial": [],
                                           "w_per_trial": []} for a in (alpha, *extra_alphas)}
    ha_cases: List[Dict[str, Any]] = []
    for seed in seeds:
        net = build_network(int(seed))
        sysm = system_matrices(net)
        rng = np.random.default_rng(10_000 + int(seed))
        L = np.linalg.cholesky(sysm["Q"])
        nb = len(net["baselines"])
        seed_rec: Dict[str, Any] = {"seed": int(seed), "baselines": nb, "dof": int(sysm["dof"]), "fa": {}}
        # ---- H0
        E = rng.standard_normal((trials_h0, sysm["m"])) @ L.T
        V0 = E @ sysm["Rv"].T
        for a in fa:
            crit = chi2_critical_value(3, a)
            wcrit = nd.inv_cdf(1.0 - a / 2.0)
            ev = wev = 0
            cnt = np.zeros(trials_h0)
            wcnt = np.zeros(trials_h0)
            for b in range(nb):
                st = _block_stats(sysm, b, a, power)
                hit = _statistic(sysm, st["M"], st["rows"], V0) > crit
                whit = _w_max(sysm, st["rows"], V0) > wcrit
                ev += int(np.sum(hit))
                wev += int(np.sum(whit))
                cnt += hit
                wcnt += whit
            fa[a]["per_trial"].append(cnt / nb)  # baselines share the noise draw of a trial: trials are the clusters
            fa[a]["w_per_trial"].append(wcnt / nb)
            fa[a]["events"] += ev
            fa[a]["tests"] += trials_h0 * nb
            fa[a]["w_events"] += wev
            fa[a]["w_tests"] += trials_h0 * nb
            seed_rec["fa"][str(a)] = {"rate": ev / (trials_h0 * nb), "w_rate": wev / (trials_h0 * nb)}
        # ---- HA at the main alpha
        crit = chi2_critical_value(3, alpha)
        wcrit = nd.inv_cdf(1.0 - alpha / 2.0)
        for b in range(nb):
            st = _block_stats(sysm, b, alpha, power)
            M, rows, info = st["M"], st["rows"], st["info"]
            lam0 = info["lambda0"]
            ew, EV = np.linalg.eigh(M)
            dirs = {"weakest": EV[:, 0], "strongest": EV[:, -1]}
            for r in range(n_random_dirs):
                d = rng.standard_normal(3)
                dirs[f"random{r + 1}"] = d / np.linalg.norm(d)
            Eh = rng.standard_normal((trials_ha, sysm["m"])) @ L.T
            Vh0 = Eh @ sysm["Rv"].T
            for dname, d in dirs.items():
                dMd = float(d @ M @ d)
                mdb = sqrt(lam0 / dMd)
                for k in ks:
                    bias = np.zeros(sysm["m"])
                    bias[rows] = k * mdb * d
                    Vh = Vh0 + bias @ sysm["Rv"].T
                    T = _statistic(sysm, M, rows, Vh)
                    det = int(np.sum(T > crit))
                    wdet = int(np.sum(_w_max(sysm, rows, Vh) > wcrit))
                    theo = joint_power(3, alpha, k * k * lam0)
                    se = sqrt(theo * (1 - theo) / trials_ha)
                    ha_cases.append({"seed": int(seed), "baseline": net["baselines"][b]["id"], "direction": dname,
                                     "k": float(k), "mdb_mm": mdb * 1000.0, "lambda": k * k * lam0,
                                     "detect_rate": det / trials_ha, "theory_power": theo,
                                     "z": (det / trials_ha - theo) / se if se > 0 else 0.0,
                                     "w_detect_rate": wdet / trials_ha, "n": trials_ha})
        per_seed.append(seed_rec)
    fa_out = {}
    for a, d in fa.items():
        rate = d["events"] / d["tests"]
        pt = np.concatenate(d["per_trial"])  # one cluster per noise draw (the baselines of one draw are correlated)
        se = float(np.std(pt, ddof=1) / sqrt(pt.size))
        lo, hi = rate - 1.96 * se, rate + 1.96 * se
        wrate = d["w_events"] / d["w_tests"]
        fa_out[str(a)] = {"alpha": a, "events": d["events"], "tests": d["tests"], "n_draws": int(pt.size),
                          "rate": rate, "ci95": [lo, hi], "ci_method": "cluster-robust over noise draws",
                          "covers_alpha": bool(lo <= a <= hi), "ratio": rate / a,
                          "w_max_family_rate": wrate, "w_max_family_ratio": wrate / a}
    pooled: Dict[str, Any] = {}
    for k in ks:
        sel = [c for c in ha_cases if c["k"] == float(k)]
        if not sel:
            continue
        n_tot = sum(c["n"] for c in sel)
        hits = sum(c["detect_rate"] * c["n"] for c in sel)
        theo = float(np.mean([c["theory_power"] for c in sel]))
        zs = np.array([c["z"] for c in sel])
        pooled[str(k)] = {"k": float(k), "cases": len(sel), "detect_rate": hits / n_tot, "theory_power": theo,
                          "max_abs_z": float(np.max(np.abs(zs))), "share_within_3_sigma": float(np.mean(np.abs(zs) <= 3.0)),
                          "mean_z": float(np.mean(zs)), "std_z": float(np.std(zs)),
                          "w_max_detect_rate": float(np.mean([c["w_detect_rate"] for c in sel]))}
        for dname in sorted({c["direction"].rstrip("0123456789") for c in sel}):
            sd = [c for c in sel if c["direction"].startswith(dname)]
            pooled[str(k)].setdefault("by_direction", {})[dname] = {
                "detect_rate": float(np.mean([c["detect_rate"] for c in sd])),
                "w_max_detect_rate": float(np.mean([c["w_detect_rate"] for c in sd])),
                "theory_power": float(np.mean([c["theory_power"] for c in sd]))}
    return {"alpha": alpha, "power": power, "seeds": [int(s) for s in seeds], "trials_h0": trials_h0,
            "trials_ha": trials_ha, "ks": [float(k) for k in ks], "false_alarm": fa_out, "detection": pooled,
            "cases": ha_cases, "per_seed": per_seed}


def validate_unknown_sigma(seeds: Sequence[int], *, alpha: float = 0.001, scales: Sequence[float] = (0.5, 1.0, 2.0),
                           trials: int = 20000, ks: Sequence[float] = (1.0, 2.0)) -> Dict[str, Any]:
    """Studentized F test (σ0 unknown) vs the χ² test (σ0 = 1 assumed) when the true noise level is ``scale``·σ.

    H0: false-alarm rate of T_q > χ²_α(3) and of F > F_α(3, r−3).  The χ² test is only right at scale = 1;
    the F test must keep α at every scale (it does not use σ0).  HA: whole-baseline error of ``k·MDB(d)`` (MDB of the
    σ0 = 1 theory, weakest direction), noise ``scale``·σ: empirical detection rates of both tests.
    """
    from scipy.stats import f as f_dist

    out: Dict[str, Any] = {"alpha": alpha, "seeds": [int(s) for s in seeds], "trials": trials, "by_scale": {}}
    for scale in scales:
        acc = {"chi2": [], "f": []}
        det: Dict[str, Dict[str, List[float]]] = {str(k): {"chi2": [], "f": []} for k in ks}
        for seed in seeds:
            net = build_network(int(seed))
            sysm = system_matrices(net)
            rng = np.random.default_rng(50_000 + int(seed))
            L = np.linalg.cholesky(sysm["Q"])
            nb, r = len(net["baselines"]), int(sysm["dof"])
            E = (rng.standard_normal((trials, sysm["m"])) @ L.T) * scale
            V0 = E @ sysm["Rv"].T
            vtpv0 = np.einsum("ti,ij,tj->t", V0, sysm["P"], V0)
            crit_c = chi2_critical_value(3, alpha)
            crit_f = float(f_dist.isf(alpha, 3, r - 3))
            cnt_c = np.zeros(trials)
            cnt_f = np.zeros(trials)
            for b in range(nb):
                st = _block_stats(sysm, b, alpha, 0.8)
                T = _statistic(sysm, st["M"], st["rows"], V0)
                Fs = (T / 3.0) / np.clip((vtpv0 - T) / (r - 3), 1e-300, None)
                cnt_c += T > crit_c
                cnt_f += Fs > crit_f
                lam0 = st["info"]["lambda0"]
                ew, EV = np.linalg.eigh(st["M"])
                d = EV[:, 0]
                mdb = sqrt(lam0 / float(d @ st["M"] @ d))
                for k in ks:
                    bias = np.zeros(sysm["m"])
                    bias[st["rows"]] = k * mdb * d
                    Vh = V0 + bias @ sysm["Rv"].T
                    Th = _statistic(sysm, st["M"], st["rows"], Vh)
                    vh = np.einsum("ti,ij,tj->t", Vh, sysm["P"], Vh)
                    Fh = (Th / 3.0) / np.clip((vh - Th) / (r - 3), 1e-300, None)
                    det[str(k)]["chi2"].append(float(np.mean(Th > crit_c)))
                    det[str(k)]["f"].append(float(np.mean(Fh > crit_f)))
            acc["chi2"].append(cnt_c / nb)
            acc["f"].append(cnt_f / nb)
        rec: Dict[str, Any] = {}
        for name in ("chi2", "f"):
            pt = np.concatenate(acc[name])
            rate = float(np.mean(pt))
            se = float(np.std(pt, ddof=1) / sqrt(pt.size))
            rec[name] = {"rate": rate, "ratio": rate / alpha, "ci95": [rate - 1.96 * se, rate + 1.96 * se],
                         "covers_alpha": bool(rate - 1.96 * se <= alpha <= rate + 1.96 * se)}
        rec["detection"] = {k: {"chi2": float(np.mean(v["chi2"])), "f": float(np.mean(v["f"]))} for k, v in det.items()}
        out["by_scale"][str(scale)] = rec
    return out


def validate_snooping(seeds: Sequence[int], *, alpha: float = 0.001, trials: int = 40, ks: Sequence[float] = (2.0, 4.0),
                      scales: Sequence[float] = (1.0, 2.0)) -> Dict[str, Any]:
    """Iterative snooping on simulated networks: component-wise Baarda w (default) vs whole-baseline ``chi2`` / ``f``.

    For each seed (random network) and ``trials`` noise draws, the baselines are simulated as truth + noise
    (``scale``·σ), the adjustment runs with each method (``adjust_gnss3d_measured``, α = ``alpha``, default removal limit).
    H0: no blunder → share of runs in which any baseline is removed (family false-removal rate).  HA: one random baseline
    gets a whole-baseline error of ``k·MDB(d)`` (d random direction, MDB of the q-dimensional test at α, power 0.80)
    → share of runs in which exactly that baseline is removed ("identified"), in which another baseline is removed
    ("wrong", alone or beside it) and in which nothing is removed ("missed").  Rates are means over seeds with
    cluster-robust 95 % intervals over the seeds.
    """
    from .measured_networks import adjust_gnss3d_measured

    methods = {"w": None, "chi2": "chi2", "f": "f"}
    out: Dict[str, Any] = {"alpha": alpha, "seeds": [int(x) for x in seeds], "trials_per_seed": trials,
                           "ks": [float(k) for k in ks], "by_scale": {}}

    def interval(vals: Sequence[float]) -> Dict[str, Any]:
        a = np.asarray(vals, dtype=float)
        m = float(a.mean())
        se = float(a.std(ddof=1) / sqrt(a.size)) if a.size > 1 else float("nan")
        return {"rate": m, "ci95": [m - 1.96 * se, m + 1.96 * se]}

    for scale in scales:
        h0 = {m: [] for m in methods}
        ha = {str(k): {m: {"identified": [], "wrong": [], "missed": []} for m in methods} for k in ks}
        for seed in seeds:
            net = build_network(int(seed))
            sysm = system_matrices(net)
            rng = np.random.default_rng(90_000 + int(seed))
            L = np.linalg.cholesky(sysm["Q"])
            nb = len(net["baselines"])
            points = [{"name": n, "fixed": n in net["fixed"], "X": float(c[0]), "Y": float(c[1]), "Z": float(c[2])}
                      for n, c in zip(net["names"], net["xyz"])]
            truth = np.concatenate([b["delta"] for b in net["baselines"]])
            stats = [_block_stats(sysm, b, alpha, 0.8) for b in range(nb)]

            def run(y: np.ndarray, method: Optional[str]) -> List[str]:
                rows = [{"id": b["id"], "from": b["from"], "to": b["to"], "dX": float(y[3 * i]), "dY": float(y[3 * i + 1]),
                         "dZ": float(y[3 * i + 2]), "covariance": (b["cov"]).tolist()}
                        for i, b in enumerate(net["baselines"])]
                res = adjust_gnss3d_measured(points, rows, alpha=alpha, joint_snooping=method)
                return list(res["snooping"]["removed"])

            cnt0 = {m: 0 for m in methods}
            cnta = {str(k): {m: {"identified": 0, "wrong": 0, "missed": 0} for m in methods} for k in ks}
            for _ in range(trials):
                noise = (L @ rng.standard_normal(sysm["m"])) * scale
                for m, meth in methods.items():
                    cnt0[m] += bool(run(truth + noise, meth))
                b = int(rng.integers(nb))
                d = rng.standard_normal(3)
                d /= np.linalg.norm(d)
                st = stats[b]
                mdb = sqrt(st["info"]["lambda0"] / float(d @ st["M"] @ d))
                for k in ks:
                    y = truth + noise
                    y[3 * b:3 * b + 3] += k * mdb * d
                    for m, meth in methods.items():
                        rem = run(y, meth)
                        tgt = net["baselines"][b]["id"]
                        c = cnta[str(k)][m]
                        c["identified"] += rem == [tgt]
                        c["wrong"] += any(r != tgt for r in rem)
                        c["missed"] += not rem
            for m in methods:
                h0[m].append(cnt0[m] / trials)
                for k in ks:
                    for key in ("identified", "wrong", "missed"):
                        ha[str(k)][m][key].append(cnta[str(k)][m][key] / trials)
        out["by_scale"][str(scale)] = {
            "h0_any_removal": {m: interval(v) for m, v in h0.items()},
            "ha": {k: {m: {key: interval(v) for key, v in d.items()} for m, d in dd.items()} for k, dd in ha.items()}}
    return out


__all__ = ["lambda_table_comparison", "build_network", "system_matrices", "validate", "validate_unknown_sigma", "validate_snooping", "wilson"]
