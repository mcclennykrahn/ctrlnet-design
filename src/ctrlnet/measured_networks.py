"""Measured-mode adjustment of levelling networks and 3-D GNSS baseline networks.

Complements :mod:`ctrlnet.measured` (planar SQLite projects) for the two linear network types
that projects do not store yet.  Inputs are plain dicts (JSON) or CSV files; results are
JSON-safe dicts in the same shape as the planar measured result (``global_test_initial``,
``global_test``, ``snooping``, ``points``, ``observations``) so the Markdown report and the
web panel conventions carry over.

Levelling
    Height differences ``dh = H(to) - H(from)`` with per-line sigma (``sigma_mm``, or
    ``length_km`` + ``sigma_per_km_mm``, or ``n_stations`` + ``sigma_per_station_mm``).
    Estimation, global test and data snooping reuse :mod:`ctrlnet.robust`
    (``kind='leveling'``), i.e. exactly the engine used for simulated levelling networks.

GNSS 3-D baselines
    ECEF baseline vectors ``(dX, dY, dZ) = X(to) - X(from)`` with their full 3x3 covariance
    (m^2).  Linear Gauss-Markov model with block weights ``P = Sigma^-1``; fixed points are
    held exactly.  Per-component test statistics for correlated observations
    ``w_i = (P v)_i / sqrt((P Qv P)_ii)`` (sigma0 = 1 known; Baarda) or ``tau_i = w_i / s0``
    (Pope); the baseline holding the largest |statistic| above the critical value is removed
    as a whole and the network re-adjusted, up to ``max_remove`` baselines.

Conventions shared with :mod:`ctrlnet.measured`: a priori sigma0 = 1; residual = observed -
adjusted (Ghilani prints adjusted - observed, i.e. the opposite sign); chi-square global test at
``global_alpha``; w critical value 3.29 at the default alpha 0.001 (else the two-sided normal
quantile); tau critical from :func:`ctrlnet.robust.tau_critical`; a posteriori standard deviations
are scaled by the estimated sigma0.
"""
from __future__ import annotations

import csv
import io
from collections import deque
from math import erfc, isfinite, sqrt
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

import numpy as np

from .exceptions import CtrlnetError
from .robust import (
    DEFAULT_ALPHA,
    DEFAULT_W_CRITICAL,
    ObservationDataset,
    SimulatedObservation,
    chi2_critical,
    chi2_sf,
    data_snooping,
    global_model_test,
    tau_critical,
)

__all__ = [
    "MeasuredNetworkError",
    "adjust_leveling_measured",
    "adjust_gnss3d_measured",
    "adjust_network_measured",
    "load_network_input",
    "network_report_markdown",
    "component_markdown",
    "scalar_statistic",
    "design_leveling",
    "design_gnss3d",
]


REDUNDANCY_EPS = 1e-6


class MeasuredNetworkError(CtrlnetError, ValueError):
    """Levelling / GNSS input cannot be adjusted (missing values, bad geometry, singular model)."""


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _f(row: Mapping[str, Any], *names: str) -> Optional[float]:
    for name in names:
        if name in row and row[name] not in (None, ""):
            value = float(row[name])
            if not isfinite(value):
                raise MeasuredNetworkError(f"{name} 不是有限值：{row[name]!r}")
            return value
    return None


def _truthy(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "y", "fixed", "是")
    return bool(value)


def _w_critical(alpha: float) -> float:
    if abs(alpha - DEFAULT_ALPHA) < 1e-15:
        return DEFAULT_W_CRITICAL
    lo, hi = 0.0, 40.0  # two-sided standard normal quantile by bisection on erfc
    for _ in range(200):
        mid = 0.5 * (lo + hi)
        if erfc(mid / sqrt(2.0)) > alpha:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def _global(stat: float, dof: int, alpha: float) -> Dict[str, Any]:
    if dof <= 0:
        return {"statistic": None, "dof": 0, "critical_value": None, "p_value": None,
                "alpha": alpha, "passed": True, "sigma0_hat": None}
    crit = chi2_critical(dof, alpha)
    return {"statistic": float(stat), "dof": int(dof), "critical_value": float(crit),
            "p_value": float(chi2_sf(stat, dof)), "alpha": float(alpha), "passed": bool(stat <= crit),
            "sigma0_hat": float(sqrt(stat / dof))}


def _finite_or_none(value: Any) -> Any:
    if isinstance(value, float):
        return value if isfinite(value) else None
    if isinstance(value, dict):
        return {k: _finite_or_none(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_finite_or_none(v) for v in value]
    return value


def _propagate(names: Sequence[str], fixed: Mapping[str, Any], known: Dict[str, Any],
               edges: Iterable[Tuple[str, str, Any]]) -> Dict[str, Any]:
    """Approximate values for points without one: walk observations outward from known points."""
    adj: Dict[str, List[Tuple[str, Any]]] = {n: [] for n in names}
    for frm, to, delta in edges:
        adj[frm].append((to, delta))
        adj[to].append((frm, -delta))
    values = dict(known)
    queue = deque(values)
    while queue:
        cur = queue.popleft()
        for nxt, delta in adj[cur]:
            if nxt not in values:
                values[nxt] = values[cur] + delta
                queue.append(nxt)
    missing = [n for n in names if n not in values]
    if missing:
        raise MeasuredNetworkError("以下点既无近似值也未与已知点连通：" + ", ".join(missing))
    return values


# ---------------------------------------------------------------------------
# robust (equivalent-weight) estimation of the linear stand-alone adjustments
# ---------------------------------------------------------------------------

def _robust_linear_block(A: np.ndarray, L: np.ndarray, Q0: np.ndarray, owner: np.ndarray, labels: Sequence[str],
                         kinds: Sequence[str], point_names: Sequence[str], keys: Sequence[str],
                         x_baarda: np.ndarray, removed: Sequence[str], robust: str, k0: float, k1: float,
                         c: float, scale: str, inner: Optional[np.ndarray] = None) -> Dict[str, Any]:
    """Huber / IGG-III IRLS of ``L = A x`` (rows = observations x components, ``owner`` = observation index) with the
    nominal covariance ``Q0``; ``x`` holds ``len(keys)`` values per point. Compared with LS and the Baarda solution."""
    from .robust_irls import REJECT_BELOW, RobustError, equivalent_cov, irls

    def solve(gamma: np.ndarray) -> Dict[str, Any]:
        g_rows = gamma[owner]
        Pb = np.linalg.inv(equivalent_cov(Q0, g_rows))
        N = A.T @ Pb @ A
        rhs = A.T @ Pb @ L
        if inner is not None:
            from .robust import _solve_normal
            _Cx, x, _rank = _solve_normal(N, rhs, inner)
        else:
            d = np.diag(N)
            if np.any(d <= 0.0) or np.linalg.matrix_rank(N / np.sqrt(np.outer(d, d)), tol=1e-11) < N.shape[0]:
                raise MeasuredNetworkError("法方程秩亏：有未知点未通过有效观测与固定点连通")
            x = np.linalg.solve(N, rhs)
        return {"x": x, "A": A, "v": L - A @ x, "Q0": Q0, "owner": owner}

    try:
        res = irls(solve, len(labels), list(labels), method=robust, k0=k0, k1=k1, c=c, scale=scale)
    except RobustError as exc:
        raise MeasuredNetworkError(str(exc)) from exc
    x = res["solution"]["x"]
    x_ls = solve(np.ones(len(labels)))["x"]
    dim = len(keys)

    def table(xv: np.ndarray) -> Dict[str, Dict[str, float]]:
        return {n: {keys[j]: float(xv[dim * i + j]) for j in range(dim)} for i, n in enumerate(point_names)}

    def diff(a: np.ndarray, b: np.ndarray) -> Dict[str, Any]:
        d = (a - b).reshape(-1, dim) * 1000.0 if dim else a
        norms = np.abs(d).max(axis=1) if len(d) else np.zeros(0)
        j = int(np.argmax(norms)) if len(norms) else -1
        return {"max_mm": float(norms[j]) if j >= 0 else 0.0, "at": point_names[j] if j >= 0 else None,
                "per_point_mm": {n: {keys[m]: float(d[i, m]) for m in range(dim)} for i, n in enumerate(point_names)}}

    gamma = res["gamma"]
    obs = [{"id": labels[k], "kind": kinds[k], "weight": float(0.0 if gamma[k] <= REJECT_BELOW else gamma[k]),
            "status": res["status"][k], "z_initial": float(res["z_initial"][k]), "z_final": float(res["z_final"][k]),
            "redundancy": float(res["redundancy"][k])} for k in range(len(labels))]
    rej = list(res["rejected"])
    removed = [str(r) for r in removed]
    return {
        "method": res["method"], "k0": res["k0"], "k1": res["k1"], "c": res["c"], "scale_mode": scale,
        "converged": bool(res["converged"]), "n_iterations": res["n_iterations"], "iterations": res["iterations"],
        "warm_start": res["warm_start"], "fallback": res["fallback"], "rank_protected": res["rank_protected"],
        "observations": obs, "rejected": rej, "downweighted": list(res["downweighted"]), "outliers": rej,
        "weights": {o["id"]: o["weight"] for o in obs if o["weight"] < 1.0},
        "points": [dict(name=n, **v) for n, v in table(x).items()],
        "comparison": {
            "baarda_removed": removed, "robust_rejected": rej,
            "only_baarda": sorted(set(removed) - set(rej)), "only_robust": sorted(set(rej) - set(removed)),
            "robust_downweighted_not_baarda": sorted(set(res["downweighted"]) - set(removed)),
            "agree": set(removed) == set(rej),
            "robust_vs_ls": diff(x, x_ls), "robust_vs_baarda": diff(x, x_baarda), "baarda_vs_ls": diff(x_baarda, x_ls),
        },
    }


def _compose_leveling_datum(datum: Any, quasi_stable: Optional[Sequence[str]],
                            points: Sequence[Mapping[str, Any]]) -> str:
    """Resolve auto / free / quasi:... ; auto becomes weighted if any sigma_H, else fixed if any fixed point."""
    names = [str(n).strip() for n in (quasi_stable or []) if str(n).strip()]
    key = "" if datum is None else str(datum).strip()
    low = key.lower()
    if names:
        if low not in ("", "auto", "quasi", "quasi-stable", "quasistable", "拟稳") and not low.startswith("quasi") and not key.startswith("拟稳"):
            raise MeasuredNetworkError("拟稳点只能与 datum=quasi 一起使用")
        return "quasi:" + ",".join(names)
    if low in ("", "auto"):
        if any(_f(p, "sigma_H") is not None and not _truthy(p.get("fixed")) for p in points):
            return "weighted"
        if any(_truthy(p.get("fixed")) for p in points):
            return "fixed"
        raise MeasuredNetworkError(
            "水准网未指定基准：需要固定点（fixed / fixed_h）、加权高程（sigma_H / sigma_h_mm），"
            "或显式选择自由网（datum=free）/ 拟稳（datum=quasi:A,B）"
        )
    return key


# ---------------------------------------------------------------------------
# levelling
# ---------------------------------------------------------------------------

def adjust_leveling_measured(
    points: Sequence[Mapping[str, Any]],
    observations: Sequence[Mapping[str, Any]],
    *,
    test: str = "w",
    alpha: float = DEFAULT_ALPHA,
    global_alpha: float = 0.05,
    max_remove: Optional[int] = None,
    datum: Any = None,
    quasi_stable: Optional[Sequence[str]] = None,
    robust: Optional[str] = None,
    robust_k0: float = 1.5,
    robust_k1: float = 3.0,
    robust_c: float = 1.345,
    robust_scale: str = "prior",
    reliability_alpha: Optional[float] = None,
    reliability_power: Optional[float] = None,
) -> Dict[str, Any]:
    """Least-squares levelling adjustment of measured height differences + global test + snooping.

    ``robust`` = ``igg3`` | ``huber`` adds the equivalent-weight IRLS of :mod:`ctrlnet.robust_irls` as ``result["robust"]``."""
    from .leveling import HeightDifference, LevelingNetwork, LevelingPoint

    test = _check_test(test)
    problems: List[str] = []
    names = [str(p.get("name") or p.get("id") or "") for p in points]
    if not names or any(not n for n in names):
        raise MeasuredNetworkError("每个点都需要 name")
    fixed = {n for n, p in zip(names, points) if _truthy(p.get("fixed"))}
    known = {n: _f(p, "H", "h", "height") for n, p in zip(names, points)}
    rows = []
    for k, row in enumerate(observations):
        ident = str(row.get("id") or row.get("label") or f"L{k + 1}")
        frm, to = str(row.get("from") or row.get("frm") or ""), str(row.get("to") or "")
        dh = _f(row, "dh", "delta_h", "value_m", "value")
        if frm not in names or to not in names:
            problems.append(f"{ident}: 端点 {frm!r}/{to!r} 不在点表中")
        if dh is None:
            problems.append(f"{ident}: 缺少高差 dh")
        sigma_mm = _f(row, "sigma_mm")
        length_km = _f(row, "length_km")
        n_stations = _f(row, "n_stations")
        if sigma_mm is None and length_km is None and n_stations is None:
            problems.append(f"{ident}: 需要 sigma_mm、length_km 或 n_stations 之一")
        rows.append((ident, frm, to, dh, sigma_mm, length_km, n_stations, row))
    if not rows:
        problems.append("没有观测")
    ids = [r[0] for r in rows]
    dups = sorted({i for i in ids if ids.count(i) > 1})
    if dups:
        problems.append("观测编号重复：" + ", ".join(dups))
    try:
        datum_used = _compose_leveling_datum(datum, quasi_stable, points)
    except MeasuredNetworkError as exc:
        problems.append(str(exc))
        datum_used = "fixed"
    from .robust import _leveling_datum_mode, _leveling_stable_names
    try:
        mode = _leveling_datum_mode(datum_used)
    except (ValueError, NotImplementedError) as exc:
        problems.append(str(exc))
        mode = "fixed"
    if mode in ("minimal", "quasi"):
        if any(_truthy(p.get("fixed")) for p in points):
            problems.append("自由网/拟稳基准不能同时使用固定点；请移除 fixed / fixed_h，或改用 datum='fixed'/'weighted'")
        if mode == "quasi" and not _leveling_stable_names(datum_used):
            problems.append("拟稳基准须指定稳定点，如 datum='quasi:A,B' 或 --quasi-stable A,B")
        fixed = set()
    elif mode == "weighted":
        if not fixed and not any(_f(p, "sigma_H") is not None for p in points):
            problems.append("加权基准至少需要一个 sigma_H 或固定点")
    elif mode == "fixed" and not fixed:
        problems.append("固定基准至少需要一个 fixed 点")
    for n in fixed:
        if known[n] is None:
            problems.append(f"固定点 {n} 缺少高程 H")
    if problems:
        raise MeasuredNetworkError("水准实测平差输入不完整：\n" + "\n".join(problems))

    seeds = {n: v for n, v in known.items() if v is not None}
    if not seeds:
        raise MeasuredNetworkError("自由网/拟稳/加权平差至少需要一个点的近似高程 H")
    approx = _propagate(names, fixed, seeds, [(r[1], r[2], r[3]) for r in rows])
    lpoints = [LevelingPoint(n, approx[n], n in fixed, _f(p, "sigma_H")) for n, p in zip(names, points)]
    hds = []
    for ident, frm, to, dh, sigma_mm, length_km, n_st, row in rows:
        kwargs: Dict[str, Any] = {"label": ident}
        if sigma_mm is not None:
            kwargs["sigma_mm"] = sigma_mm
        if length_km is not None:
            kwargs["length_km"] = length_km
            kwargs["sigma_per_km_mm"] = _f(row, "sigma_per_km_mm") or 1.0
        if n_st is not None:
            kwargs["n_stations"] = int(n_st)
            kwargs["sigma_per_station_mm"] = _f(row, "sigma_per_station_mm") or 1.0
        hds.append(HeightDifference(frm, to, dh, **kwargs))
    network = LevelingNetwork(lpoints, hds)
    records = [SimulatedObservation(
        index=i, observation=o, label=o.label, kind="leveling", values=np.array([o.delta_h]),
        truth=np.array([approx[o.to] - approx[o.frm]]), sigma=np.array([float(o.sigma)]),
        blunder=np.zeros(1), rows=(i,)) for i, o in enumerate(hds)]
    dataset = ObservationDataset(network=network, records=records, kind="leveling",
                                 true_coordinates={n: (approx[n],) for n in names},
                                 metadata={"source": "measured", "noise": False})
    snoop = data_snooping(dataset, test=test, alpha=alpha, datum=datum_used,
                          approximate=dict(approx), max_remove=max_remove)
    initial, final = snoop.initial_estimate, snoop.final_estimate
    g0, g1 = global_model_test(initial, alpha=global_alpha), global_model_test(final, alpha=global_alpha)

    first = snoop.rounds[0].by_label if snoop.rounds else {}
    removed_round = {r.removed_label: r for r in snoop.rounds if r.removed_label}
    critical = float(snoop.rounds[-1].critical_value) if snoop.rounds else float("nan")
    red = np.clip(np.diag(final.Qv @ final.P), 0.0, 1.0) if final.n_rows else np.zeros(0)
    by_row = {label: j for j, label in enumerate(final.row_labels)}
    stats = final.w_by_label if test == "w" else {
        k: (v / final.sigma0_hat if final.sigma0_hat > 0 else float("inf")) for k, v in final.w_by_label.items()}
    obs_out = []
    for rec in records:
        o = rec.observation
        item: Dict[str, Any] = {"id": rec.label, "kind": "leveling", "from": o.frm, "to": o.to,
                                "dh_m": float(o.delta_h), "sigma_mm": float(o.sigma) * 1000.0,
                                "status": "ok", "initial_statistic": float(first.get(rec.label, float("nan")))}
        if rec.label in removed_round:
            rnd = removed_round[rec.label]
            item.update(status="removed", removed_in_round=int(rnd.iteration),
                        statistic_at_removal=float(rnd.max_abs_statistic))
        else:
            j = by_row[rec.label]
            item["residual_mm"] = float(final.residuals[j]) * 1000.0
            item["adjusted_dh_m"] = float(o.delta_h - final.residuals[j])
            item["statistic"] = float(stats.get(rec.label, float("nan")))
            item["redundancy"] = float(red[j])
            if isfinite(item["statistic"]) and isfinite(critical) and abs(item["statistic"]) > critical:
                item["status"] = "flagged"
        obs_out.append(item)

    s0 = final.sigma0_hat if final.dof > 0 else 1.0
    pnames = list(final.parameter_names)
    pts_out = []
    for p in lpoints:
        H = float(final.coordinates[p.name][0])
        row = {"name": p.name, "fixed": p.fixed, "H": H}
        if known[p.name] is not None:
            row["dH_mm"] = (H - float(known[p.name])) * 1000.0
        if p.name in pnames:
            i = pnames.index(p.name)
            row["sigma_H_mm_prior"] = float(sqrt(max(final.Cx[i, i], 0.0))) * 1000.0
            row["sigma_H_mm"] = row["sigma_H_mm_prior"] * s0
        pts_out.append(row)

    def gt(g: Any) -> Dict[str, Any]:
        return {"statistic": float(g.statistic), "dof": int(g.dof), "critical_value": float(g.critical_value),
                "p_value": float(g.p_value), "alpha": float(g.alpha), "passed": bool(g.passed),
                "sigma0_hat": float(g.sigma0_hat)}

    robust_block = None
    if robust not in (None, "none"):
        unknown = [p.name for p in lpoints if not p.fixed]
        uidx = {n: i for i, n in enumerate(unknown)}
        n_obs = len(hds)
        n_w = 0
        w_pts = []
        if mode == "weighted":
            w_pts = [p for p in lpoints if p.sigma_H is not None and not p.fixed]
            n_w = len(w_pts)
        Am = np.zeros((n_obs + n_w, len(unknown)))
        Lm = np.zeros(n_obs + n_w)
        Q0 = np.zeros((n_obs + n_w, n_obs + n_w))
        for i, o in enumerate(hds):
            Lm[i] = o.delta_h
            for nm, sign in ((o.to, 1.0), (o.frm, -1.0)):
                if nm in uidx:
                    Am[i, uidx[nm]] += sign
                else:
                    Lm[i] -= sign * float(known[nm])
            Q0[i, i] = float(o.sigma) ** 2
        for k, p in enumerate(w_pts):
            i = n_obs + k
            Am[i, uidx[p.name]] = 1.0
            Lm[i] = float(approx[p.name])
            Q0[i, i] = float(p.sigma_H) ** 2
        # constraint rows are not in `labels`; they keep unit weight (not reweighted)
        owner = np.arange(n_obs)
        x_b = np.array([float(final.coordinates[n][0]) for n in unknown])
        inner = None
        if mode in ("minimal", "quasi"):
            from .robust import _solve_normal  # noqa: F401
            if mode == "minimal":
                inner = np.ones((len(unknown), 1))
            else:
                inner = np.zeros((len(unknown), 1))
                for n in _leveling_stable_names(datum_used):
                    inner[uidx[n], 0] = 1.0
        # IRLS only iterates observation rows; extra constraint rows stay at γ=1 via solve() using full A,Q0
        # We pass only observation labels, but solve() uses the full matrices. Owner is obs-only, so
        # equivalent_cov would miss extra rows — append dummy gamma=1 by packing extras as zero-owner? 
        # Instead, fold extras after expanding gamma in a closure.
        from .robust_irls import REJECT_BELOW, RobustError, equivalent_cov, irls

        def _solve_weighted_or_free(gamma: np.ndarray) -> Dict[str, Any]:
            g_full = np.ones(n_obs + n_w)
            g_full[:n_obs] = gamma
            Pb = np.linalg.inv(equivalent_cov(Q0, g_full))
            N = Am.T @ Pb @ Am
            rhs = Am.T @ Pb @ Lm
            if inner is not None:
                from .robust import _solve_normal as _sn
                _Cx, x, _rank = _sn(N, rhs, inner)
            else:
                d = np.diag(N)
                if np.any(d <= 0.0) or np.linalg.matrix_rank(N / np.sqrt(np.outer(d, d)), tol=1e-11) < N.shape[0]:
                    raise MeasuredNetworkError("法方程秩亏：有未知点未通过有效观测与基准连通")
                x = np.linalg.solve(N, rhs)
            return {"x": x, "A": Am[:n_obs], "v": (Lm - Am @ x)[:n_obs], "Q0": Q0[:n_obs, :n_obs], "owner": owner}

        if n_w or inner is not None:
            try:
                res = irls(_solve_weighted_or_free, n_obs, [o.label for o in hds], method=robust,
                           k0=robust_k0, k1=robust_k1, c=robust_c, scale=robust_scale)
            except RobustError as exc:
                raise MeasuredNetworkError(str(exc)) from exc
            x = res["solution"]["x"]
            x_ls = _solve_weighted_or_free(np.ones(n_obs))["x"]
            labels = [o.label for o in hds]
            gamma = res["gamma"]
            obs = [{"id": labels[k], "kind": "leveling", "weight": float(0.0 if gamma[k] <= REJECT_BELOW else gamma[k]),
                    "status": res["status"][k], "z_initial": float(res["z_initial"][k]), "z_final": float(res["z_final"][k]),
                    "redundancy": float(res["redundancy"][k])} for k in range(n_obs)]
            rej = list(res["rejected"])
            removed = [str(r) for r in snoop.removed_labels]
            def _table(xv):
                return {n: {"H": float(xv[i])} for i, n in enumerate(unknown)}
            def _diff(a, b):
                d = (a - b) * 1000.0
                j = int(np.argmax(np.abs(d))) if len(d) else -1
                return {"max_mm": float(abs(d[j])) if j >= 0 else 0.0, "at": unknown[j] if j >= 0 else None,
                        "per_point_mm": {n: {"H": float(d[i])} for i, n in enumerate(unknown)}}
            robust_block = {
                "method": res["method"], "k0": res["k0"], "k1": res["k1"], "c": res["c"], "scale_mode": robust_scale,
                "converged": bool(res["converged"]), "n_iterations": res["n_iterations"], "iterations": res["iterations"],
                "warm_start": res["warm_start"], "fallback": res["fallback"], "rank_protected": res["rank_protected"],
                "observations": obs, "rejected": rej, "downweighted": list(res["downweighted"]), "outliers": rej,
                "weights": {o["id"]: o["weight"] for o in obs if o["weight"] < 1.0},
                "points": [dict(name=n, **v) for n, v in _table(x).items()],
                "comparison": {
                    "baarda_removed": removed, "robust_rejected": rej,
                    "only_baarda": sorted(set(removed) - set(rej)), "only_robust": sorted(set(rej) - set(removed)),
                    "robust_downweighted_not_baarda": sorted(set(res["downweighted"]) - set(removed)),
                    "agree": set(removed) == set(rej),
                    "robust_vs_ls": _diff(x, x_ls), "robust_vs_baarda": _diff(x, x_b), "baarda_vs_ls": _diff(x_b, x_ls),
                },
            }
        else:
            robust_block = _robust_linear_block(
                Am[:n_obs], Lm[:n_obs], Q0[:n_obs, :n_obs], owner, [o.label for o in hds],
                ["leveling"] * n_obs, unknown, ["H"], x_b,
                list(snoop.removed_labels), robust, robust_k0, robust_k1, robust_c, robust_scale)
    from .reliability import measured_reliability_levels, merge_reliability, reliability_of_system
    try:
        ra, rp = measured_reliability_levels(reliability_alpha, reliability_power)
    except ValueError as exc:
        raise MeasuredNetworkError(str(exc)) from exc
    rel = reliability_of_system(
        final.A, final.Ql, final.Cx, labels=list(final.row_labels),
        kinds=["leveling"] * final.n_rows, param_names=list(final.parameter_names),
        alpha=ra, power=rp)
    merge_reliability(obs_out, rel)
    out = _finite_or_none({
        "mode": "measured", "network_type": "leveling", "engine": "ctrlnet.robust leveling LS",
        "datum": datum_used, "n_observations": len(records), "n_active": final.n_observations,
        "n_unknowns": int(final.rank), "dof": int(final.dof), "sigma0_prior": 1.0,
        "converged": bool(final.converged and initial.converged), "iterations": int(final.iterations),
        "sigma0_hat": float(final.sigma0_hat), "vtpv": float(final.sigma0_hat ** 2 * final.dof),
        "global_test_initial": gt(g0), "global_test": gt(g1),
        "snooping": {"test": test, "alpha": float(alpha), "critical_value": critical,
                     "removed": list(snoop.removed_labels), "rounds": len(snoop.rounds),
                     "stopped_by_limit": bool(snoop.rounds and snoop.rounds[-1].stopped_by_limit)},
        "points": pts_out, "observations": obs_out, "reliability": rel,
    })
    if robust_block is not None:
        out["robust"] = _finite_or_none(robust_block)
    return out


def _check_test(test: str) -> str:
    test = str(test).lower()
    if test not in ("w", "tau"):
        raise ValueError("test 只能是 'w' 或 'tau'")
    return test


# ---------------------------------------------------------------------------
# GNSS 3-D baselines
# ---------------------------------------------------------------------------

def _covariance(row: Mapping[str, Any], ident: str) -> np.ndarray:
    cov = row.get("covariance") or row.get("cov")
    if cov is None and all(_f(row, k) is not None for k in ("sxx", "sxy", "sxz", "syy", "syz", "szz")):
        cov = [_f(row, k) for k in ("sxx", "sxy", "sxz", "syy", "syz", "szz")]
    if cov is None and all(_f(row, k) is not None for k in ("sigma_x", "sigma_y", "sigma_z")):
        cov = np.diag([_f(row, "sigma_x") ** 2, _f(row, "sigma_y") ** 2, _f(row, "sigma_z") ** 2])
    if cov is None:
        raise MeasuredNetworkError(f"{ident}: 缺少协方差（covariance 3x3 / 6 个上三角元素 / sigma_x,y,z）")
    arr = np.asarray(cov, dtype=float)
    if arr.shape == (6,):
        a = arr
        arr = np.array([[a[0], a[1], a[2]], [a[1], a[3], a[4]], [a[2], a[4], a[5]]])
    if arr.shape != (3, 3) or not np.all(np.isfinite(arr)):
        raise MeasuredNetworkError(f"{ident}: 协方差须为 3x3 或 6 元素（m²）")
    arr = 0.5 * (arr + arr.T)
    if np.linalg.eigvalsh(arr).min() <= 0.0:
        raise MeasuredNetworkError(f"{ident}: 协方差不是正定矩阵")
    return arr


def _xyz(p: Mapping[str, Any]) -> Optional[np.ndarray]:
    x, y, z = _f(p, "X", "x"), _f(p, "Y", "y"), _f(p, "Z", "z")
    if x is not None and y is not None and z is not None:
        return np.array([x, y, z])
    lat, lon = _f(p, "lat", "lat_deg"), _f(p, "lon", "lon_deg")
    if lat is not None and lon is not None:
        from .gnss import geodetic_to_ecef
        return np.asarray(geodetic_to_ecef(lat, lon, _f(p, "h", "height") or 0.0), dtype=float)
    return None


def _solve_gnss_lsq(unknown: List[str], ctrl: Mapping[str, np.ndarray], base: List[Dict[str, Any]],
                    active: List[int], corr: Optional[Mapping[Tuple[int, int], np.ndarray]] = None) -> Dict[str, Any]:
    """Linear LS of the active baselines.  ``corr`` = cross blocks ``{(i, j): Cov(Δ_i, Δ_j)}`` between baselines of one
    session (:mod:`ctrlnet.gnss_corr`); ``None`` keeps the independent-baseline model (block-diagonal covariance)."""
    idx = {n: i for i, n in enumerate(unknown)}
    m, u = 3 * len(active), 3 * len(unknown)
    A, L, P = np.zeros((m, u)), np.zeros(m), np.zeros((m, m))
    for r, k in enumerate(active):
        b = base[k]
        rows = slice(3 * r, 3 * r + 3)
        L[rows] = b["delta"]
        for name, sign in ((b["to"], 1.0), (b["from"], -1.0)):
            if name in idx:
                A[rows, 3 * idx[name]:3 * idx[name] + 3] += sign * np.eye(3)
            else:
                L[rows] -= sign * ctrl[name]
        P[rows, rows] = np.linalg.inv(b["cov"])
    Qy = None
    if corr:
        from .gnss_corr import assemble_covariance
        Qy = assemble_covariance([b["cov"] for b in base], corr, active)
        P = np.linalg.inv(Qy)
    N = A.T @ P @ A
    if u and np.linalg.matrix_rank(N) < u:
        raise MeasuredNetworkError("法方程秩亏：有未知点未通过有效基线与固定点连通")
    Q = np.linalg.inv(N) if u else np.zeros((0, 0))
    x = Q @ A.T @ P @ L if u else np.zeros(0)
    v = L - A @ x  # observed - adjusted (ctrlnet convention)
    dof = m - u
    vtpv = float(v @ P @ v)
    Qv = (np.linalg.inv(P) if Qy is None else Qy) - A @ Q @ A.T
    PQvP = P @ Qv @ P
    red = np.clip(np.diag(Qv @ P), 0.0, 1.0)
    denom = np.sqrt(np.clip(np.diag(PQvP), 0.0, None))
    Pv = P @ v
    testable = (red > REDUNDANCY_EPS) & (denom > 0.0)  # r ~ 0 (e.g. a spur baseline): untestable
    w = np.full(m, np.nan)
    w[testable] = Pv[testable] / denom[testable]
    return {"x": x, "Q": Q, "A": A, "P": P, "v": v, "w": w, "dof": dof, "vtpv": vtpv, "red": red, "active": list(active),
            "Qv": Qv, "Qy": Qy}


JOINT_SNOOPING_MODES = ("chi2", "f")


def _joint_tests(sol: Mapping[str, Any], mode: str, alpha: float) -> List[Dict[str, Any]]:
    """Whole-baseline test of every active baseline of ``sol`` (``chi2``: T_q ~ χ²(q); ``f``: Studentized F, σ0 unknown).

    Returns one dict per baseline with a usable statistic: position ``r`` in ``sol["active"]``, statistic, critical value,
    p-value, ``flagged``.  Baselines whose three directions are all unobservable (or, for ``f``, ``r − q < 1``) are left out.
    """
    from scipy.stats import chi2 as chi2_dist

    from .joint_test import joint_group_test

    out: List[Dict[str, Any]] = []
    for r, k in enumerate(sol["active"]):
        jt = joint_group_test(sol["P"], sol["Qv"], range(3 * r, 3 * r + 3), alpha=alpha, power=0.80, residuals=sol["v"],
                              vtpv=float(sol["vtpv"]), dof=int(sol["dof"]))
        stat = jt.get("statistic")
        if stat is None or jt.get("critical_value") is None:
            continue
        if mode == "chi2":
            rec = {"statistic": float(stat), "critical_value": float(jt["critical_value"]),
                   "p_value": float(chi2_dist.sf(stat, jt["q_eff"])), "df": (int(jt["q_eff"]),)}
        else:
            ft = jt.get("f_test")
            if not ft:
                continue
            rec = {"statistic": float(ft["statistic"]), "critical_value": float(ft["critical_value"]),
                   "p_value": float(ft["p_value"]), "df": (int(ft["df1"]), int(ft["df2"]))}
        rec.update(r=r, k=k, flagged=bool(rec["p_value"] < alpha))
        out.append(rec)
    return out


def adjust_gnss3d_measured(
    points: Sequence[Mapping[str, Any]],
    baselines: Sequence[Mapping[str, Any]],
    *,
    test: str = "w",
    alpha: float = DEFAULT_ALPHA,
    global_alpha: float = 0.05,
    max_remove: Optional[int] = None,
    robust: Optional[str] = None,
    robust_k0: float = 1.5,
    robust_k1: float = 3.0,
    robust_c: float = 1.345,
    robust_scale: str = "prior",
    reliability_alpha: Optional[float] = None,
    reliability_power: Optional[float] = None,
    joint_snooping: Optional[str] = None,
) -> Dict[str, Any]:
    """3-D ECEF baseline network adjustment (full covariance) + global test + data snooping.

    ``joint_snooping`` (default ``None`` = off, results unchanged) replaces the component-wise w snooping by an iterative
    whole-baseline test: ``"chi2"`` (T_q ~ χ²(q), σ0 known, Teunissen 2024 eq. 3.51) or ``"f"`` (Studentized F, σ0 unknown,
    Kok 1984).  Each round removes the baseline with the smallest p-value if it is below ``alpha``.

    ``robust`` = ``igg3`` | ``huber`` adds the equivalent-weight IRLS of :mod:`ctrlnet.robust_irls` as ``result["robust"]``
    (one factor per baseline, from its largest standardized component)."""
    test = _check_test(test)
    if joint_snooping in ("", "none", "off"):
        joint_snooping = None
    if joint_snooping is not None and joint_snooping not in JOINT_SNOOPING_MODES:
        raise MeasuredNetworkError(f"joint_snooping 只能是 {' / '.join(JOINT_SNOOPING_MODES)} 或不设（关）")
    names = [str(p.get("name") or p.get("id") or "") for p in points]
    if not names or any(not n for n in names):
        raise MeasuredNetworkError("每个点都需要 name")
    if len(set(names)) != len(names):
        raise MeasuredNetworkError("点名重复")
    fixed = [n for n, p in zip(names, points) if _truthy(p.get("fixed"))]
    coords = {n: _xyz(p) for n, p in zip(names, points)}
    problems: List[str] = []
    if not fixed:
        problems.append("至少需要一个 fixed 点（ECEF 坐标或经纬度+大地高）")
    for n in fixed:
        if coords[n] is None:
            problems.append(f"固定点 {n} 缺少坐标")
    base: List[Dict[str, Any]] = []
    cross_rows: List[Dict[str, Any]] = []
    for k, row in enumerate(baselines):
        ident = str(row.get("id") or row.get("label") or f"BL{k + 1}")
        frm, to = str(row.get("from") or row.get("frm") or ""), str(row.get("to") or "")
        d = [_f(row, "dX", "dx"), _f(row, "dY", "dy"), _f(row, "dZ", "dz")]
        if frm not in names or to not in names or frm == to:
            problems.append(f"{ident}: 端点 {frm!r}/{to!r} 无效")
            continue
        if any(v is None for v in d):
            problems.append(f"{ident}: 缺少 dX/dY/dZ")
            continue
        try:
            cov = _covariance(row, ident)
        except MeasuredNetworkError as exc:
            problems.append(str(exc))
            continue
        base.append({"id": ident, "from": frm, "to": to, "delta": np.array(d, dtype=float), "cov": cov,
                     "session": str(row.get("session") or "").strip() or None})
        cross_rows.append({"id": ident, "cross_cov": row.get("cross_cov")})
    ids = [b["id"] for b in base]
    dups = sorted({i for i in ids if ids.count(i) > 1})
    if dups:
        problems.append("基线编号重复：" + ", ".join(dups))
    if not base and not problems:
        problems.append("没有基线")
    if problems:
        raise MeasuredNetworkError("GNSS 实测平差输入不完整：\n" + "\n".join(problems))

    corr = None
    if any(r.get("cross_cov") for r in cross_rows):
        from .gnss_corr import CorrelationError, check_session_psd, cross_blocks_from_rows
        try:
            corr = cross_blocks_from_rows(cross_rows, [b["id"] for b in base]) or None
            if corr:
                check_session_psd([b["cov"] for b in base], corr, [b["id"] for b in base])
        except CorrelationError as exc:
            raise MeasuredNetworkError(str(exc)) from exc
    ctrl = {n: coords[n] for n in fixed}
    unknown = [n for n in names if n not in ctrl]
    approx = _propagate(names, ctrl, {n: c for n, c in coords.items() if c is not None},
                        [(b["from"], b["to"], b["delta"]) for b in base])
    critical_w = _w_critical(alpha)
    active = list(range(len(base)))
    sol0 = _solve_gnss_lsq(unknown, ctrl, base, active, corr)
    if max_remove is None:
        max_remove = max(1, sol0["dof"] // 3)
    sol, rounds, removed = sol0, [], []
    while True:
        s0 = sqrt(sol["vtpv"] / sol["dof"]) if sol["dof"] > 0 else float("nan")
        if joint_snooping is None:
            stat = sol["w"] if test == "w" else sol["w"] / s0
            crit = critical_w if test == "w" else (tau_critical(sol["dof"], alpha) if sol["dof"] > 1 else float("inf"))
            absstat = np.abs(np.nan_to_num(stat, nan=0.0))
            j = int(np.argmax(absstat)) if absstat.size else -1
            worst = float(absstat[j]) if j >= 0 else 0.0
            bl = sol["active"][j // 3] if j >= 0 else None
            rnd = {"round": len(rounds) + 1, "critical_value": float(crit), "max_abs_statistic": worst,
                   "candidate": base[bl]["id"] if bl is not None else None,
                   "component": "XYZ"[j % 3] if j >= 0 else None, "removed": None, "stopped_by_limit": False}
            hit = bool(j >= 0 and worst > crit)
        else:
            tests = _joint_tests(sol, joint_snooping, alpha)
            top = min(tests, key=lambda t: (t["p_value"], -t["statistic"])) if tests else None
            bl = top["k"] if top is not None else None
            hit = bool(top is not None and top["flagged"])
            rnd = {"round": len(rounds) + 1,
                   "critical_value": float(top["critical_value"]) if top else float("inf"),
                   "max_abs_statistic": float(top["statistic"]) if top else 0.0,
                   "candidate": base[bl]["id"] if bl is not None else None, "component": None, "removed": None,
                   "stopped_by_limit": False, "joint_test": joint_snooping,
                   "p_value": top["p_value"] if top else None, "df": list(top["df"]) if top else None,
                   "n_tested": len(tests), "n_flagged": sum(1 for t in tests if t["flagged"])}
        rounds.append(rnd)
        if not hit:
            break
        if len(removed) >= max_remove or sol["dof"] - 3 <= 0:
            rnd["stopped_by_limit"] = True
            break
        rest = [k for k in sol["active"] if k != bl]
        try:
            nxt = _solve_gnss_lsq(unknown, ctrl, base, rest, corr)
        except MeasuredNetworkError:
            rnd["stopped_by_limit"] = True  # removing it would disconnect a point
            break
        rnd["removed"] = base[bl]["id"]
        removed.append(bl)
        sol = nxt
    first_stats = sol0["w"] if test == "w" else sol0["w"] / (sqrt(sol0["vtpv"] / sol0["dof"]) if sol0["dof"] > 0 else float("nan"))
    s0_final = sqrt(sol["vtpv"] / sol["dof"]) if sol["dof"] > 0 else float("nan")
    final_stats = sol["w"] if test == "w" else sol["w"] / s0_final
    crit_final = rounds[-1]["critical_value"]
    pos = {k: r for r, k in enumerate(sol["active"])}
    pos0 = {k: r for r, k in enumerate(sol0["active"])}
    final_joint = {t["k"]: t for t in _joint_tests(sol, joint_snooping, alpha)} if joint_snooping is not None else {}

    obs_out = []
    for k, b in enumerate(base):
        sig = np.sqrt(np.diag(b["cov"])) * 1000.0
        item: Dict[str, Any] = {
            "id": b["id"], "kind": "gnss3d", "from": b["from"], "to": b["to"],
            "dX_m": float(b["delta"][0]), "dY_m": float(b["delta"][1]), "dZ_m": float(b["delta"][2]),
            "sigma_mm": [float(s) for s in sig], "status": "ok",
            "initial_statistic": [float(first_stats[3 * pos0[k] + c]) for c in range(3)],
        }
        if k in removed:
            rnd = next(r for r in rounds if r["removed"] == b["id"])
            item.update(status="removed", removed_in_round=rnd["round"], statistic_at_removal=rnd["max_abs_statistic"])
        else:
            r = pos[k]
            item["residual_mm"] = [float(sol["v"][3 * r + c]) * 1000.0 for c in range(3)]
            item["statistic"] = [float(final_stats[3 * r + c]) for c in range(3)]
            item["redundancy"] = [float(sol["red"][3 * r + c]) for c in range(3)]
            if joint_snooping is not None:
                if final_joint.get(k, {}).get("flagged"):
                    item["status"] = "flagged"
            elif any(isfinite(s) and abs(s) > crit_final for s in item["statistic"]):
                item["status"] = "flagged"
        obs_out.append(item)

    from .gnss import covariance_ecef_to_enu, ecef_to_geodetic
    scale = s0_final if sol["dof"] > 0 else 1.0
    idx = {n: i for i, n in enumerate(unknown)}
    pts_out = []
    ell_items: List[Any] = []
    geo: Dict[str, Any] = {}
    for n in names:
        xyz = ctrl[n] if n in ctrl else sol["x"][3 * idx[n]:3 * idx[n] + 3]
        lat, lon, h = ecef_to_geodetic(xyz)
        row: Dict[str, Any] = {"name": n, "fixed": n in ctrl, "X": float(xyz[0]), "Y": float(xyz[1]),
                               "Z": float(xyz[2]), "lat_deg": float(lat), "lon_deg": float(lon), "h": float(h)}
        if coords[n] is not None and n not in ctrl:
            row["dXYZ_mm"] = [float(v) for v in (xyz - coords[n]) * 1000.0]
        if n in idx:
            Qp = sol["Q"][3 * idx[n]:3 * idx[n] + 3, 3 * idx[n]:3 * idx[n] + 3]
            row["sigma_XYZ_mm_prior"] = [float(v) for v in np.sqrt(np.diag(Qp)) * 1000.0]
            row["sigma_XYZ_mm"] = [float(v) * scale for v in row["sigma_XYZ_mm_prior"]]
            enu = covariance_ecef_to_enu(Qp * scale ** 2, lat, lon)
            row["sigma_ENU_mm"] = [float(v) for v in np.sqrt(np.clip(np.diag(enu), 0.0, None)) * 1000.0]
            ell_items.append((n, enu))
        geo[n] = (lat, lon, xyz)
        pts_out.append(row)
    # relative ENU ellipses per active baseline (covariance of the coordinate difference, rotated at its start)
    from .ellipses import enu_ellipses
    from .gnss import ecef_to_enu_matrix

    def qblock(a: str, b: str) -> np.ndarray:
        if a not in idx or b not in idx:
            return np.zeros((3, 3))
        return sol["Q"][3 * idx[a]:3 * idx[a] + 3, 3 * idx[b]:3 * idx[b] + 3]

    rel, seen = [], set()
    for k in sol["active"]:
        a, b = base[k]["from"], base[k]["to"]
        key = tuple(sorted((a, b)))
        if a == b or key in seen or (a not in idx and b not in idx):
            continue
        seen.add(key)
        p, q = key
        Cd = (qblock(p, p) + qblock(q, q) - qblock(p, q) - qblock(q, p)) * scale ** 2
        lat, lon, xyz_p = geo[p]
        R = ecef_to_enu_matrix(lat, lon)
        d_enu = R @ (geo[q][2] - xyz_p)
        rel.append((p, q, R @ Cd @ R.T, float(np.hypot(d_enu[0], d_enu[1]))))
    ellipses = enu_ellipses(ell_items, rel, dof=int(sol["dof"]), posterior=sol["dof"] > 0)
    by_name = {e["name"]: e for e in ellipses["points"]}
    for row in pts_out:
        e = by_name.get(row["name"])
        if e:
            row.update(ellipse_a_mm=e["a_mm"], ellipse_b_mm=e["b_mm"], ellipse_t_deg=e["t_deg"],
                       ellipse95_a_mm=e["a_conf_mm"], ellipse95_b_mm=e["b_conf_mm"], sigma_U_mm=e["sigma_U_mm"],
                       U95_mm=e["U_conf_mm"], ellipsoid_axes_mm=e["axes3d_mm"],
                       ellipsoid95_axes_mm=e["axes3d_conf_mm"])
    _ = approx  # approximations only validate connectivity (the model is linear)

    robust_block = None
    if robust not in (None, "none"):
        m, u = 3 * len(base), 3 * len(unknown)
        Am, Lm, Q0 = np.zeros((m, u)), np.zeros(m), np.zeros((m, m))
        for k, b in enumerate(base):
            rows = slice(3 * k, 3 * k + 3)
            Lm[rows] = b["delta"]
            Q0[rows, rows] = b["cov"]
            for nm, sign in ((b["to"], 1.0), (b["from"], -1.0)):
                if nm in idx:
                    Am[rows, 3 * idx[nm]:3 * idx[nm] + 3] += sign * np.eye(3)
                else:
                    Lm[rows] -= sign * ctrl[nm]
        if corr:
            from .gnss_corr import assemble_covariance
            Q0 = assemble_covariance([b["cov"] for b in base], corr, list(range(len(base))))
        robust_block = _robust_linear_block(
            Am, Lm, Q0, np.repeat(np.arange(len(base)), 3), [b["id"] for b in base], ["gnss3d"] * len(base), unknown,
            ["X", "Y", "Z"], np.asarray(sol["x"], dtype=float), [base[k]["id"] for k in removed],
            robust, robust_k0, robust_k1, robust_c, robust_scale)
    from .reliability import measured_reliability_levels, merge_reliability, reliability_of_system
    try:
        ra, rp = measured_reliability_levels(reliability_alpha, reliability_power)
    except ValueError as exc:
        raise MeasuredNetworkError(str(exc)) from exc
    labels, kinds = [], []
    for k in sol["active"]:
        labels.extend([base[k]["id"]] * 3)
        kinds.extend(["gnss3d"] * 3)
    names = [f"{c}_{n}" for n in unknown for c in "XYZ"]
    Qobs = sol["Qy"] if sol.get("Qy") is not None else (np.linalg.inv(sol["P"]) if sol["P"].size else sol["P"])
    groups_kw: Dict[str, Any] = {}
    corr_info = None
    if corr:
        from .gnss_corr import groups_from_blocks
        gl = groups_from_blocks(corr, {k: b["id"] for k, b in enumerate(base)},
                                {k: b.get("session") for k, b in enumerate(base)}, sol["active"])
        groups_kw = {"joint_groups": gl}
        corr_info = {"n_groups": len(gl), "n_cross_blocks": len(corr),
                     "groups": [{"id": k, "baselines": v} for k, v in gl.items()],
                     "note": "含跨基线协方差：同一时段的基线按全协方差（3n×3n）平差；r_i、MDB、外部可靠性、整条基线检验"
                             "均用完整的观测协方差；时段整体检验见 reliability.group_joint。"}
    rel = reliability_of_system(sol["A"], Qobs, sol["Q"], labels=labels, kinds=kinds, param_names=names,
                                alpha=ra, power=rp, residuals=sol["v"],
                                vtpv=float(sol["vtpv"]), dof=int(sol["dof"]), **groups_kw)
    merge_reliability(obs_out, rel)
    out = _finite_or_none({
        "mode": "measured", "network_type": "gnss3d", "engine": "ctrlnet.measured_networks linear LS (full baseline covariance)",
        "datum": "fixed", "n_observations": len(base), "n_active": len(sol["active"]),
        "n_unknowns": 3 * len(unknown), "dof": int(sol["dof"]), "sigma0_prior": 1.0,
        "converged": True, "iterations": 1,  # linear model: one solve per snooping round
        "sigma0_hat": float(s0_final), "vtpv": float(sol["vtpv"]),
        "global_test_initial": _global(sol0["vtpv"], sol0["dof"], global_alpha),
        "global_test": _global(sol["vtpv"], sol["dof"], global_alpha),
        "snooping": {"test": test, "alpha": float(alpha), "critical_value": float(crit_final),
                     **({"joint_snooping": joint_snooping} if joint_snooping is not None else {}),
                     "removed": [base[k]["id"] for k in removed], "rounds": len(rounds),
                     "stopped_by_limit": bool(rounds[-1]["stopped_by_limit"]), "history": rounds},
        "points": pts_out, "observations": obs_out, "ellipses": ellipses, "reliability": rel,
    })
    if corr_info is not None:
        out["correlation"] = _finite_or_none(corr_info)
    if robust_block is not None:
        out["robust"] = _finite_or_none(robust_block)
    return out


# ---------------------------------------------------------------------------
# I/O, dispatch, report
# ---------------------------------------------------------------------------

def _read_csv(path: Path) -> List[Dict[str, str]]:
    text = path.read_text(encoding="utf-8-sig")
    sample = text[:2048]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    return [{(k or "").strip(): (v or "").strip() for k, v in row.items()}
            for row in csv.DictReader(io.StringIO(text), dialect=dialect)]


def load_network_input(path: Path | str, observations: Optional[Path | str] = None,
                       network_type: Optional[str] = None) -> Dict[str, Any]:
    """Read a JSON network file, or a points CSV + observations CSV pair."""
    import json
    path = Path(path)
    if path.suffix.lower() == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        if network_type:
            data["type"] = network_type
        return data
    if observations is None:
        raise MeasuredNetworkError("CSV 输入需要点文件和观测文件两个 CSV")
    if not network_type:
        raise MeasuredNetworkError("CSV 输入需要 --type leveling|gnss3d")
    pts = _read_csv(path)
    obs = _read_csv(Path(observations))
    key = "baselines" if network_type == "gnss3d" else "observations"
    return {"type": network_type, "points": pts, key: obs}


def adjust_network_measured(data: Mapping[str, Any], **kwargs: Any) -> Dict[str, Any]:
    kind = str(data.get("type") or data.get("network_type") or "").lower()
    if kind in ("leveling", "levelling", "level"):
        return adjust_leveling_measured(data.get("points") or [], data.get("observations") or [], **kwargs)
    if kind in ("gnss3d", "gnss", "gps"):
        kwargs.pop("datum", None)
        kwargs.pop("quasi_stable", None)
        return adjust_gnss3d_measured(data.get("points") or [], data.get("baselines") or data.get("observations") or [], **kwargs)
    raise MeasuredNetworkError(f"未知网类型 {kind!r}（leveling 或 gnss3d）")


def _n(v: Any, d: int = 2) -> str:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return "—"
    return f"{x:.{d}f}" if isfinite(x) else "—"


def _md_row(cells: Sequence[Any]) -> str:
    return "| " + " | ".join(str(c) for c in cells) + " |"


def _snooping_label(sn: Mapping[str, Any]) -> str:
    js = sn.get("joint_snooping")
    if js == "chi2":
        return "整条基线 T_q（χ²，σ0 已知；逐轮剔除 p 值最小者）"
    if js == "f":
        return "整条基线 F（σ0 未知，Kok 1984；逐轮剔除 p 值最小者）"
    return "Baarda w" if sn.get("test") == "w" else "Pope τ"


def component_markdown(result: Mapping[str, Any], heading: str = "##") -> List[str]:
    """Markdown lines (statistics + tables) for one levelling / 3-D GNSS result; ``heading`` sets the level."""
    kind = result.get("network_type")
    g0, g = result.get("global_test_initial") or {}, result.get("global_test") or {}
    sn = result.get("snooping") or {}
    out = [f"- 观测 {result.get('n_observations')}（有效 {result.get('n_active')}），未知数 {result.get('n_unknowns')}，"
           f"多余观测 {result.get('dof')}",
           f"- 验后单位权中误差 σ̂0 = {_n(result.get('sigma0_hat'), 4)}（先验 1），vᵀPv = {_n(result.get('vtpv'), 5)}",
           f"- 整体检验（α = {g.get('alpha')}，初始）χ² = {_n(g0.get('statistic'), 3)}，临界 {_n(g0.get('critical_value'), 3)}，"
           f"{'通过' if g0.get('passed') else '未通过'}；最终 χ² = {_n(g.get('statistic'), 3)}，{'通过' if g.get('passed') else '未通过'}",
           f"- 数据探测：{_snooping_label(sn)} 检验，临界值 {_n(sn.get('critical_value'), 2)}，剔除 "
           f"{', '.join(sn.get('removed') or []) or '无'}" + ("（达到剔除上限）" if sn.get("stopped_by_limit") else ""), ""]
    status = {"ok": "正常", "removed": "已剔除", "flagged": "超限"}
    if kind == "leveling":
        out += [f"{heading} 高程", "", _md_row(["点", "固定", "H (m)", "ΔH (mm)", "σH (mm)"]), "|---|---|---:|---:|---:|"]
        for p in result.get("points", []):
            out.append(_md_row([p["name"], "是" if p["fixed"] else "", f"{p['H']:.4f}", _n(p.get("dH_mm")),
                                _n(p.get("sigma_H_mm"))]))
        out += ["", f"{heading} 高差观测", "",
                _md_row(["观测", "自", "至", "dh (m)", "σ (mm)", "残差 (mm)", "统计量", "r", "MDB (mm)", "外部/mm", "状态"]),
                "|---|---|---|---:|---:|---:|---:|---:|---:|---:|---|"]
        for o in result.get("observations", []):
            stat = o.get("statistic") if o.get("statistic") is not None else o.get("statistic_at_removal")
            out.append(_md_row([o["id"], o["from"], o["to"], f"{o['dh_m']:.4f}", _n(o["sigma_mm"]),
                                _n(o.get("residual_mm")), _n(stat), _n(o.get("redundancy") if o.get("redundancy") is not None else o.get("r_i"), 3),
                                _n(o.get("mdb"), 1), _n(o.get("external_max_norm_mm") if o.get("external_max_norm_mm") is not None else o.get("external_max_mm"), 2),
                                status.get(o["status"], o["status"])]))
    else:
        out += [f"{heading} 坐标（ECEF）", "",
                _md_row(["点", "固定", "X (m)", "Y (m)", "Z (m)", "σX/σY/σZ (mm)", "σE/σN/σU (mm)"]),
                "|---|---|---:|---:|---:|---:|---:|"]
        for p in result.get("points", []):
            sx = "/".join(_n(v) for v in p.get("sigma_XYZ_mm", [])) or "—"
            se = "/".join(_n(v) for v in p.get("sigma_ENU_mm", [])) or "—"
            out.append(_md_row([p["name"], "是" if p["fixed"] else "", f"{p['X']:.4f}", f"{p['Y']:.4f}",
                                f"{p['Z']:.4f}", sx, se]))
        out += ["", f"{heading} 基线", "",
                _md_row(["基线", "自", "至", "残差 X/Y/Z (mm)", "统计量 X/Y/Z", "r_i", "MDB (mm)", "外部/mm", "状态"]),
                "|---|---|---|---:|---:|---:|---:|---:|---|"]
        for o in result.get("observations", []):
            res = "/".join(_n(v) for v in o.get("residual_mm", [])) or "—"
            st = "/".join(_n(v) for v in o.get("statistic", [])) if o.get("statistic") else _n(o.get("statistic_at_removal"))
            rtxt = "/".join(_n(v, 3) for v in o.get("r_xyz") or o.get("r_components") or []) or _n(o.get("r_i") or o.get("redundancy"), 3)
            mtxt = "/".join(_n(v, 1) for v in (o.get("mdb_xyz") or o.get("mdb_components") or []) if True) or _n(o.get("mdb"), 1)
            out.append(_md_row([o["id"], o["from"], o["to"], res, st, rtxt, mtxt,
                                _n(o.get("external_max_norm_mm") if o.get("external_max_norm_mm") is not None else o.get("external_max_mm"), 2),
                                status.get(o["status"], o["status"])]))
    if result.get("reliability"):
        from .reliability import reliability_markdown
        out += [""] + reliability_markdown(result["reliability"], heading)
    out += ["", "残差 = 观测值 − 平差值；σ 为验后（乘 σ̂0）。", ""]
    if result.get("robust"):
        from .robust_irls import robust_markdown
        out += robust_markdown(result["robust"], heading)
    return out


def network_report_markdown(result: Mapping[str, Any], title: Optional[str] = None) -> str:
    kind = result.get("network_type")
    title = title or ("水准网实测平差报告" if kind == "leveling" else "GNSS 三维基线网实测平差报告")
    return "\n".join([f"# {title}", ""] + component_markdown(result, "##"))


def scalar_statistic(o: Mapping[str, Any]) -> Optional[float]:
    """Largest |statistic| of an observation (GNSS 3-D carries one per component); None if untestable."""
    v = o.get("statistic") if o.get("statistic") is not None else o.get("statistic_at_removal")
    if isinstance(v, (list, tuple)):
        vals = [abs(float(x)) for x in v if x is not None]
        return max(vals) if vals else None
    return None if v is None else float(v)


# ---------------------------------------------------------------------------
# design precision (no observed values needed)
# ---------------------------------------------------------------------------

def _design_common(names: List[str], fixed: set, rows: List[Dict[str, Any]], dim: int,
                   inner: Optional[np.ndarray] = None,
                   cross: Optional[Mapping[Tuple[int, int], np.ndarray]] = None) -> Dict[str, Any]:
    """Linear design: rows carry from/to/cov (dim x dim). Returns Qxx blocks, r_i, MDB (planar λ0 convention).

    ``inner`` is the inner-constraint matrix G (u×d) for a free / quasi-stable levelling net (dim=1).
    """
    from .reliability import LAMBDA0_DEFAULT

    unknown = [n for n in names if n not in fixed]
    idx = {n: i for i, n in enumerate(unknown)}
    m, u = dim * len(rows), dim * len(unknown)
    A, P = np.zeros((m, u)), np.zeros((m, m))
    for r, row in enumerate(rows):
        sl = slice(dim * r, dim * r + dim)
        for name, sign in ((row["to"], 1.0), (row["from"], -1.0)):
            if name in idx:
                A[sl, dim * idx[name]:dim * idx[name] + dim] += sign * np.eye(dim)
        P[sl, sl] = np.linalg.inv(row["cov"])
    Qy = None
    if cross:  # cross-baseline covariance of one session (3-D GNSS only)
        from .gnss_corr import assemble_covariance
        Qy = assemble_covariance([r["cov"] for r in rows], cross, list(range(len(rows))))
        P = np.linalg.inv(Qy)
    N = A.T @ P @ A
    if inner is not None:
        from .robust import RankDeficientError, _solve_normal
        try:
            Q, _x, rank = _solve_normal(N, np.zeros(u), inner)
        except (np.linalg.LinAlgError, RankDeficientError, ValueError) as exc:
            raise MeasuredNetworkError("设计矩阵秩亏：自由网/拟稳内约束无法确定，或网不连通") from exc
        dof = m - int(rank)
    else:
        if u and np.linalg.matrix_rank(N) < u:
            raise MeasuredNetworkError("设计矩阵秩亏：有待定点未与固定点连通")
        Q = np.linalg.inv(N) if u else np.zeros((0, 0))
        rank = u
        dof = m - u
    Qv = (np.linalg.inv(P) if Qy is None else Qy) - A @ Q @ A.T
    red = np.clip(np.diag(Qv @ P), 0.0, 1.0)
    pqp = np.clip(np.diag(P @ Qv @ P), 0.0, None)
    delta0 = sqrt(LAMBDA0_DEFAULT)
    mdb = np.full(m, np.nan)
    ok = (red > REDUNDANCY_EPS) & (pqp > 0.0)
    mdb[ok] = delta0 / np.sqrt(pqp[ok])
    return {"unknown": unknown, "Q": Q, "A": A, "P": P, "red": red, "mdb": mdb, "dof": int(dof),
            "lambda0": LAMBDA0_DEFAULT, "rank": int(rank), "Qy": Qy, "cross": dict(cross) if cross else None}



def _attach_design_reliability(d: Mapping[str, Any], rows: Sequence[Mapping[str, Any]], dim: int, kind: str
                               ) -> Dict[str, Any]:
    """External reliability (and a check of r_i / MDB) at the design-stage λ0 = 7.849."""
    from .reliability import reliability_of_system
    labels, kinds = [], []
    for r in rows:
        for _ in range(dim):
            labels.append(str(r["id"]))
            kinds.append(kind)
    if dim == 1:
        names: List[Any] = list(d["unknown"])
    else:
        names = [f"{c}_{n}" for n in d["unknown"] for c in "XYZ"]
    Q = d["Qy"] if d.get("Qy") is not None else (np.linalg.inv(d["P"]) if d["P"].size else d["P"])
    kw: Dict[str, Any] = {}
    if d.get("Qy") is not None and d.get("cross"):
        from .gnss_corr import groups_from_blocks
        gl = groups_from_blocks(d["cross"], {k: str(r["id"]) for k, r in enumerate(rows)},
                                {k: r.get("session") for k, r in enumerate(rows)}, list(range(len(rows))))
        if gl:
            kw["joint_groups"] = gl
    return reliability_of_system(d["A"], Q, d["Q"], labels=labels, kinds=kinds, param_names=names,
                                 alpha=0.05, power=0.80, **kw)


WEIGHTED_HEIGHT_UNSUPPORTED = "加权高程点（sigma_h_mm）已支持：不指定 datum 时自动按加权基准平差；也可显式 datum=weighted"


def _reject_weighted_heights(heights: Sequence[Mapping[str, Any]]) -> None:
    """Kept for compatibility: weighted heights are now supported; this is a no-op."""
    return


def design_leveling(heights: Sequence[Mapping[str, Any]], observations: Sequence[Mapping[str, Any]],
                    *, datum: Any = None, quasi_stable: Optional[Sequence[str]] = None) -> Dict[str, Any]:
    """A-priori height precision and reliability of a levelling network (values not needed)."""
    from .leveling import HeightDifference
    from .robust import _leveling_datum_mode, _leveling_stable_names

    names = [str(h["id"]) for h in heights]
    # design does not need observed H; fabricate placeholders so auto-datum can resolve
    fake_pts = [{"name": h.get("id"), "fixed": h.get("fixed"), "sigma_H": h.get("sigma_H"),
                 "H": h.get("H") if h.get("H") is not None else 0.0} for h in heights]
    try:
        datum_used = _compose_leveling_datum(datum, quasi_stable, fake_pts)
        mode = _leveling_datum_mode(datum_used)
    except (MeasuredNetworkError, ValueError) as exc:
        raise MeasuredNetworkError(str(exc)) from exc
    fixed = {str(h["id"]) for h in heights if h.get("fixed")}
    inner = None
    if mode in ("minimal", "quasi"):
        fixed = set()
        u = len(names)
        if mode == "minimal":
            inner = np.ones((u, 1))
        else:
            stable = _leveling_stable_names(datum_used)
            if not stable:
                raise MeasuredNetworkError("拟稳基准须指定稳定点，如 datum='quasi:A,B'")
            idx = {n: i for i, n in enumerate(names)}
            missing = [n for n in stable if n not in idx]
            if missing:
                raise MeasuredNetworkError("拟稳稳定点不在网中：" + ", ".join(missing))
            inner = np.zeros((u, 1))
            for n in stable:
                inner[idx[n], 0] = 1.0
    elif mode == "fixed" and not fixed:
        raise MeasuredNetworkError("水准网至少需要一个高程固定点（metadata.fixed_h），或改用加权 / 自由网 / 拟稳基准")
    rows = []
    for o in observations:
        hd = HeightDifference(o["from"], o["to"], 0.0, sigma_mm=o.get("sigma_mm"), length_km=o.get("length_km"),
                              sigma_per_km_mm=o.get("sigma_per_km_mm", 1.0), n_stations=o.get("n_stations"),
                              sigma_per_station_mm=o.get("sigma_per_station_mm"))
        rows.append({"id": str(o.get("id")), "from": str(o["from"]), "to": str(o["to"]),
                     "cov": np.array([[float(hd.sigma) ** 2]]), "sigma": float(hd.sigma)})
    if mode == "weighted":
        for h in heights:
            if h.get("sigma_H") is not None and not h.get("fixed"):
                sig = float(h["sigma_H"])
                if sig <= 0:
                    raise MeasuredNetworkError(f"点 {h['id']} 的 sigma_H 须为正")
                rows.append({"id": f"H:{h['id']}", "from": "__DATUM__", "to": str(h["id"]),
                             "cov": np.array([[sig ** 2]]), "sigma": sig})
    d = _design_common(names, fixed, rows, 1, inner=inner)
    pts = []
    for n in names:
        row: Dict[str, Any] = {"name": n, "fixed": n in fixed}
        if n in d["unknown"]:
            i = d["unknown"].index(n)
            row["sigma_H_mm"] = float(sqrt(max(d["Q"][i, i], 0.0))) * 1000.0
        pts.append(row)
    obs = [{"id": r["id"], "kind": "leveling", "label": f"{r['id']} {r['from']}→{r['to']}", "from": r["from"],
            "to": r["to"], "sigma": r["sigma"] * 1000.0,
            "sigma_unit": "mm", "r_i": float(d["red"][k]),
            "mdb": None if not isfinite(d["mdb"][k]) else float(d["mdb"][k]) * 1000.0, "mdb_unit": "mm"}
           for k, r in enumerate(rows) if r.get("from") != "__DATUM__"]
    from .reliability import merge_reliability
    rel = _attach_design_reliability(d, rows, 1, "leveling")
    merge_reliability(obs, rel)
    return _finite_or_none({"network_type": "leveling", "datum": datum_used,
                            "dof": int(d["dof"]), "n_unknowns": int(d.get("rank", len(d["unknown"]))),
                            "lambda0": d["lambda0"], "delta0": rel["delta0"], "reliability": rel,
                            "points": pts, "observations": obs,
                            "max_sigma_H_mm": max((p.get("sigma_H_mm", 0.0) for p in pts), default=0.0)})


def _gnss_design_ellipses(d: Mapping[str, Any], rows: Sequence[Mapping[str, Any]], coords: Mapping[str, Any],
                          pts: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """A-priori ENU ellipses (σ0 = 1, χ² factors): each station's ECEF covariance rotated at its own position,
    relative ellipses per baseline rotated at the start point, as in :func:`adjust_gnss3d_measured`."""
    from .ellipses import enu_ellipses
    from .gnss import ecef_to_enu_matrix, ecef_to_geodetic

    idx = {n: i for i, n in enumerate(d["unknown"])}
    if any(coords.get(n) is None for n in list(idx) + [r["from"] for r in rows] + [r["to"] for r in rows]):
        return None  # positions needed for the local ENU frame

    def q(a: str, b: str) -> np.ndarray:
        if a not in idx or b not in idx:
            return np.zeros((3, 3))
        return d["Q"][3 * idx[a]:3 * idx[a] + 3, 3 * idx[b]:3 * idx[b] + 3]

    def R(n: str) -> np.ndarray:
        lat, lon, _h = ecef_to_geodetic(np.asarray(coords[n], dtype=float))
        return ecef_to_enu_matrix(lat, lon)

    items = [(n, R(n) @ q(n, n) @ R(n).T) for n in d["unknown"]]
    rel, seen = [], set()
    for r in rows:
        key = tuple(sorted((r["from"], r["to"])))
        if r["from"] == r["to"] or key in seen or (key[0] not in idx and key[1] not in idx):
            continue
        seen.add(key)
        a, b = key
        Ra = R(a)
        dv = Ra @ (np.asarray(coords[b], dtype=float) - np.asarray(coords[a], dtype=float))
        rel.append((a, b, Ra @ (q(a, a) + q(b, b) - q(a, b) - q(b, a)) @ Ra.T, float(np.hypot(dv[0], dv[1]))))
    ell = enu_ellipses(items, rel, dof=int(d["dof"]), posterior=False)
    ell["a_priori"] = True
    by = {e["name"]: e for e in ell["points"]}
    for p in pts:
        e = by.get(p["name"])
        if e:
            p.update(ellipse_a_mm=e["a_mm"], ellipse_b_mm=e["b_mm"], ellipse_t_deg=e["t_deg"],
                     ellipse95_a_mm=e["a_conf_mm"], ellipse95_b_mm=e["b_conf_mm"], U95_mm=e["U_conf_mm"])
    return ell


def design_gnss3d(ecef: Sequence[Mapping[str, Any]], baselines: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    """A-priori 3-D precision and per-component reliability of a GNSS baseline network."""
    from .gnss import covariance_ecef_to_enu, ecef_to_geodetic

    names = [str(p["id"]) for p in ecef]
    fixed = {str(p["id"]) for p in ecef if p.get("fixed")}
    if not fixed:
        raise MeasuredNetworkError("GNSS 三维网至少需要一个固定点（metadata.fixed_3d）")
    rows = []
    for o in baselines:
        rows.append({"id": str(o.get("id")), "from": str(o["from"]), "to": str(o["to"]),
                     "cov": _covariance(o, str(o.get("id"))),
                     "session": str(o.get("session") or "").strip() or None})
    cross = None
    if any(o.get("cross_cov") for o in baselines):
        from .gnss_corr import CorrelationError, check_session_psd, cross_blocks_from_rows
        try:
            cross = cross_blocks_from_rows([dict(o, id=r["id"]) for o, r in zip(baselines, rows)],
                                           [r["id"] for r in rows]) or None
            if cross:
                check_session_psd([r["cov"] for r in rows], cross, [r["id"] for r in rows])
        except CorrelationError as exc:
            raise MeasuredNetworkError(str(exc)) from exc
    d = _design_common(names, fixed, rows, 3, cross=cross)
    coords = {str(p["id"]): _xyz({"X": p.get("X"), "Y": p.get("Y"), "Z": p.get("Z"), "lat": p.get("lat"),
                                  "lon": p.get("lon"), "h": p.get("h")}) for p in ecef}
    ref = next((c for c in coords.values() if c is not None), None)
    lat, lon = (ecef_to_geodetic(ref)[:2] if ref is not None else (None, None))
    pts = []
    for n in names:
        row: Dict[str, Any] = {"name": n, "fixed": n in fixed}
        if n in d["unknown"]:
            i = d["unknown"].index(n)
            Qp = d["Q"][3 * i:3 * i + 3, 3 * i:3 * i + 3]
            row["sigma_XYZ_mm"] = [float(v) for v in np.sqrt(np.clip(np.diag(Qp), 0.0, None)) * 1000.0]
            if lat is not None:
                enu = covariance_ecef_to_enu(Qp, lat, lon)
                row["sigma_ENU_mm"] = [float(v) for v in np.sqrt(np.clip(np.diag(enu), 0.0, None)) * 1000.0]
        pts.append(row)
    ellipses = _gnss_design_ellipses(d, rows, coords, pts)
    obs = []
    for k, r in enumerate(rows):
        sl = slice(3 * k, 3 * k + 3)
        mdb = [None if not isfinite(v) else float(v) * 1000.0 for v in d["mdb"][sl]]
        obs.append({"id": r["id"], "kind": "gnss3d", "label": f"{r['id']} {r['from']}→{r['to']}",
                    "from": r["from"], "to": r["to"],
                    "sigma": float(np.sqrt(np.trace(r["cov"]))) * 1000.0, "sigma_unit": "mm",
                    "r_i": float(min(d["red"][sl])), "r_xyz": [float(v) for v in d["red"][sl]],
                    "mdb": max((v for v in mdb if v is not None), default=None), "mdb_xyz": mdb, "mdb_unit": "mm"})
    from .reliability import merge_reliability
    rel = _attach_design_reliability(d, rows, 3, "gnss3d")
    merge_reliability(obs, rel)
    return _finite_or_none({"network_type": "gnss3d", "dof": int(d["dof"]), "n_unknowns": 3 * len(d["unknown"]),
                            "lambda0": d["lambda0"], "delta0": rel["delta0"], "reliability": rel,
                            "points": pts, "observations": obs, "ellipses": ellipses,
                            "enu_reference": None if lat is None else {"lat_deg": float(lat), "lon_deg": float(lon)},
                            "max_sigma_3d_mm": max((float(np.linalg.norm(p["sigma_XYZ_mm"])) for p in pts
                                                    if "sigma_XYZ_mm" in p), default=0.0)})
