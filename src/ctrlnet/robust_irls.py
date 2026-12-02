"""Equivalent-weight robust estimation (IGG-III, Huber) for linear / linearised systems.

Used by the combined (:mod:`ctrlnet.hybrid`) and the stand-alone levelling / 3-D GNSS adjustments. The planar
engine in :mod:`ctrlnet.robust` has its own implementation of the same weight functions.

Weight functions (``u`` = |standardized residual| / scale):

* **IGG-III** (周江文 1989 IGG scheme; 杨元喜 1994 equivalent-weight form, 《抗差估计理论及其应用》)::

      p̄_i = p_i                                   |u| ≤ k0
      p̄_i = p_i · (k0/|u|) · ((k1−|u|)/(k1−k0))²   k0 < |u| ≤ k1
      p̄_i = 0                                     |u| > k1

  Literature ranges: k0 = 1.0–1.5, k1 = 2.5–8.0 (杨元喜 et al. 2013 Acta Geod. Cartogr. Sin. 42(4): k0 1.0–1.5,
  k1 3.0–8.5; Liu et al. 2023 Meas. Sci. Technol. 34: k0 ∈ [1.0, 1.5], k1 ∈ [2.5, 8.0]; teaching texts 2.5–3.0).
  Defaults here: k0 = 1.5, k1 = 3.0. A rejected observation keeps a tiny weight 1e-10 so the normal matrix stays
  regular (Liu et al. 2023).
* **Huber**: p̄_i = p_i for |u| ≤ c, p_i·c/|u| otherwise; c = 1.345 (Huber 1981, 95 % efficiency at the normal
  model).

Standardized residual: ``z_i = v_i / sqrt([(I−H̄) Q (I−H̄)ᵀ]_ii)`` with ``H̄ = A (AᵀP̄A)⁻¹ AᵀP̄``. This is the exact
standard deviation of residual ``i`` of the equivalent-weight solution under the nominal covariance ``Q``; with
``P̄ = P`` it reduces to ``Q − A(AᵀPA)⁻¹Aᵀ`` and, for uncorrelated observations, ``z_i`` equals Baarda's ``w_i`` (the
redundancy number r_i is inside; correlated GNSS components: ``z`` is v_i/σ(v_i), w_i is the projection on Pv). A multi-component observation (GNSS baseline) gets one factor, from its largest component.
Scale: ``prior`` uses σ0 = 1 (σ0 known, as the Baarda test here); ``mad`` uses 1.4826·median|z|.
"""
from __future__ import annotations

from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence

import numpy as np

IGG3_K0 = 1.5
IGG3_K1 = 3.0
HUBER_C = 1.345
GAMMA_MIN = 1e-10
REJECT_BELOW = 1e-9
METHODS = ("igg3", "huber")
SCALES = ("prior", "mad")


class RobustError(ValueError):
    pass


def check_method(method: str) -> str:
    m = str(method or "").strip().lower()
    if m not in METHODS:
        raise RobustError("稳健方法须为 igg3 或 huber")
    return m


def weight_factor(u: np.ndarray, method: str, k0: float = IGG3_K0, k1: float = IGG3_K1,
                  c: float = HUBER_C) -> np.ndarray:
    """Equivalent-weight factor w(|u|) in [0, 1] (before the 1e-10 floor)."""
    a = np.abs(np.asarray(u, dtype=float))
    out = np.ones_like(a)
    if method == "huber":
        m = a > c
        out[m] = c / a[m]
        return out
    if method == "igg3":
        m1 = (a > k0) & (a <= k1)
        out[m1] = (k0 / a[m1]) * ((k1 - a[m1]) / (k1 - k0)) ** 2
        out[a > k1] = 0.0
        return out
    raise RobustError("稳健方法须为 igg3 或 huber")


def check_params(method: str, k0: float, k1: float, c: float, scale: str) -> None:
    if method == "igg3" and not (0.0 < k0 < k1):
        raise RobustError("IGG-III 要求 0 < k0 < k1（文献常用 k0 1.0–1.5，k1 2.5–8.0）")
    if method == "huber" and not c > 0.0:
        raise RobustError("Huber 常数 c 必须为正")
    if scale not in SCALES:
        raise RobustError("scale 须为 prior 或 mad")


def equivalent_cov(Q0: np.ndarray, g_rows: np.ndarray) -> np.ndarray:
    """Q̄ = G^{-1/2} Q G^{-1/2} (a block with one factor becomes Q/γ)."""
    s = 1.0 / np.sqrt(np.maximum(np.asarray(g_rows, dtype=float), GAMMA_MIN))
    return Q0 * np.outer(s, s)


def standardized(A: np.ndarray, v: np.ndarray, Q0: np.ndarray, g_rows: np.ndarray) -> np.ndarray:
    """z_i = v_i / σ(v_i) of the equivalent-weight solution (see module docstring); NaN where σ(v_i) ≈ 0."""
    n = A.shape[0]
    Pb = np.linalg.inv(equivalent_cov(Q0, g_rows))
    Qx = np.linalg.inv(A.T @ Pb @ A)
    M = np.eye(n) - A @ Qx @ A.T @ Pb
    Qv = M @ Q0 @ M.T
    d = np.sqrt(np.clip(np.diag(Qv), 0.0, None))
    ref = np.sqrt(np.clip(np.diag(Q0), 1e-300, None))
    z = np.full(n, np.nan)
    ok = d > 1e-7 * ref
    z[ok] = v[ok] / d[ok]
    return z


def ls_redundancy(A: np.ndarray, Q0: np.ndarray) -> np.ndarray:
    """Redundancy numbers r_i = diag((Q − A (AᵀPA)⁻¹ Aᵀ) P) of the original (least-squares) system."""
    P = np.linalg.inv(Q0)
    Qx = np.linalg.inv(A.T @ P @ A)
    return np.clip(np.diag((Q0 - A @ Qx @ A.T) @ P), 0.0, 1.0)


def _obs_max(z: np.ndarray, owner: np.ndarray, n_obs: int) -> np.ndarray:
    out = np.zeros(n_obs)
    for i, k in enumerate(owner):
        if k >= 0 and np.isfinite(z[i]):
            out[k] = max(out[k], abs(z[i]))
    return out


def _try(solve: Callable[[np.ndarray], Mapping[str, Any]], gamma: np.ndarray) -> Optional[Mapping[str, Any]]:
    """solve(gamma) if the system with the rejected observations (factor ≤ 1e-9) taken out stays estimable."""
    try:
        sol = solve(gamma)
    except (ValueError, np.linalg.LinAlgError):
        return None
    owner = np.asarray(sol["owner"], dtype=int)
    g = np.where(owner >= 0, gamma[np.clip(owner, 0, None)], 1.0)
    g = np.where(g <= REJECT_BELOW, 0.0, g)
    A = np.asarray(sol["A"])
    N = A.T @ (np.linalg.inv(sol["Q0"]) * np.outer(np.sqrt(g), np.sqrt(g))) @ A
    d = np.diag(N)
    if np.any(d <= 0.0) or np.linalg.matrix_rank(N / np.sqrt(np.outer(d, d)), tol=1e-9) < N.shape[0]:
        return None
    return sol


def irls(solve: Callable[[np.ndarray], Mapping[str, Any]], n_obs: int, labels: Sequence[str], *,
         method: str = "igg3", k0: float = IGG3_K0, k1: float = IGG3_K1, c: float = HUBER_C,
         scale: str = "prior", max_iter: int = 50, tol: float = 1e-6, warm_start: bool = True) -> Dict[str, Any]:
    """Iteratively reweighted least squares.

    ``solve(gamma_obs)`` solves the system with factor ``gamma_obs[k]`` on observation ``k`` and returns a mapping with
    ``A`` (rows × unknowns), ``v`` (observed − adjusted), ``Q0`` (nominal covariance of the rows), ``owner`` (observation
    index per row, −1 for pseudo-observations) and anything else the caller wants to keep (e.g. ``x``).
    """
    method = check_method(method)
    check_params(method, k0, k1, c, scale)
    gamma = np.ones(n_obs)
    history: List[Dict[str, Any]] = []
    converged = False
    z_first: Optional[np.ndarray] = None
    red: Optional[np.ndarray] = None
    first_owner: Optional[np.ndarray] = None
    pending: Optional[Mapping[str, Any]] = None
    fallback: Optional[str] = None
    huber_gamma: Optional[np.ndarray] = None
    # IGG-III is redescending: started from the least-squares solution, one blunder smears into its neighbours and
    # several good observations are rejected at once (the iteration can even lose rank). The usual remedy is a
    # robust starting solution; here a Huber phase (convex, unique) precedes IGG-III and is shown as phase "huber".
    phases = [("huber", min(max_iter, 30)), ("igg3", max_iter)] if (method == "igg3" and warm_start) else [(method, max_iter)]
    for phase, limit in phases:
        converged = False
        if phase == "igg3" and len(phases) == 2:
            huber_gamma = gamma.copy()
        for _ in range(limit):
            it = len(history) + 1
            sol = pending if pending is not None else solve(gamma)
            pending = None
            owner = np.asarray(sol["owner"], dtype=int)
            g_rows = np.where(owner >= 0, gamma[np.clip(owner, 0, None)], 1.0)
            z = standardized(sol["A"], sol["v"], sol["Q0"], g_rows)
            zobs = _obs_max(z, owner, n_obs)
            if it == 1:
                z_first = zobs.copy()
                red = ls_redundancy(sol["A"], sol["Q0"])
                first_owner = owner.copy()
            sc = 1.0
            if scale == "mad":
                vals = np.abs(z[np.isfinite(z) & (owner >= 0)])
                sc = max(1.4826 * float(np.median(vals)), 1e-6) if vals.size else 1.0
            new = np.maximum(weight_factor(zobs / sc, phase, k0, k1, c), GAMMA_MIN)
            held: List[str] = []
            newly = [k for k in range(n_obs) if new[k] <= REJECT_BELOW < gamma[k]]
            if newly:
                # rank protection: a blunder spread over the few observations that fix one parameter can make the
                # iteration reject all of them; the rejected set must leave the system estimable. Otherwise reject
                # only the largest standardized residuals that fit (as data snooping does) and hold the others.
                pending = _try(solve, new)
                if pending is None:
                    order = sorted(newly, key=lambda k: -zobs[k])
                    for keep in range(len(order) - 1, -1, -1):
                        trial = new.copy()
                        for k in order[keep:]:
                            trial[k] = gamma[k]
                        pending = _try(solve, trial)
                        if pending is not None:
                            held = [labels[k] for k in order[keep:]]
                            new = trial
                            break
                    if pending is None:
                        raise RobustError("稳健迭代无法保持法方程满秩：粗差与关键观测无法区分，请改用 Huber 或检查数据")
            if phase == "igg3" and huber_gamma is not None and len(history) >= 8 \
                    and all(h["max_weight_change"] > 0.3 for h in history[-6:] if h["phase"] == "igg3") \
                    and sum(1 for h in history if h["phase"] == "igg3") >= 6:
                # hard rejection flips between two sets (the blunder is spread over observations that fix one
                # parameter, so it cannot be told apart): fall back to the Huber solution, which is unique
                fallback = "huber"
                gamma = huber_gamma
                pending = None
                converged = True
                break
            change = float(np.max(np.abs(new - gamma))) if n_obs else 0.0
            history.append({
                "iteration": it, "phase": phase, "scale": float(sc), "max_weight_change": change,
                "n_downweighted": int(np.sum((new < 1.0 - 1e-9) & (new > REJECT_BELOW))),
                "n_rejected": int(np.sum(new <= REJECT_BELOW)),
                "factors": {labels[k]: float(0.0 if new[k] <= REJECT_BELOW else new[k]) for k in range(n_obs) if new[k] < 1.0 - 1e-9},
                "max_abs_z": float(zobs.max()) if n_obs else 0.0, "held_back": held,
            })
            gamma = new
            if change <= tol:
                converged = True
                break
    sol = pending if pending is not None else solve(gamma)
    owner = np.asarray(sol["owner"], dtype=int)
    g_rows = np.where(owner >= 0, gamma[np.clip(owner, 0, None)], 1.0)
    z_final = _obs_max(standardized(sol["A"], sol["v"], sol["Q0"], g_rows), owner, n_obs)
    rows_per_obs = np.bincount(owner[owner >= 0], minlength=n_obs).astype(float)
    r_obs = np.zeros(n_obs)
    if red is not None:  # r_i of the LS system: mean over the rows of an observation
        sums = np.zeros(n_obs)
        for i, k in enumerate(first_owner):
            if k >= 0:
                sums[k] += red[i]
        r_obs = np.divide(sums, rows_per_obs, out=np.zeros(n_obs), where=rows_per_obs > 0)
    status = ["rejected" if g <= REJECT_BELOW else ("downweighted" if g < 1.0 - 1e-9 else "ok") for g in gamma]
    return {
        "method": method, "warm_start": bool(warm_start and method == "igg3"), "k0": k0 if method == "igg3" else None, "k1": k1 if method == "igg3" else None,
        "c": c if method == "huber" else None, "scale_mode": scale, "converged": converged,
        "iterations": history, "n_iterations": len(history), "gamma": gamma, "status": status,
        "z_initial": z_first if z_first is not None else np.zeros(n_obs), "z_final": z_final,
        "redundancy": r_obs, "solution": sol,
        "fallback": fallback,
        "rank_protected": sorted({lab for h in history for lab in h.get("held_back", [])}),
        "rejected": [labels[k] for k in range(n_obs) if status[k] == "rejected"],
        "downweighted": [labels[k] for k in range(n_obs) if status[k] == "downweighted"],
    }


def _fmt(v: Any, d: int = 3) -> str:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return "—"
    return f"{x:.{d}f}" if np.isfinite(x) else "—"


def robust_markdown(rb: Mapping[str, Any], heading: str = "##") -> List[str]:
    """Markdown lines for a ``result["robust"]`` block: parameters, iteration table (factors of the down-weighted /
    rejected observations per iteration), final weights and the comparison with Baarda data snooping."""
    method = rb.get("method")
    name = {"igg3": "IGG-III（杨元喜等价权）", "huber": "Huber"}.get(method, str(method))
    par = (f"k0 = {_fmt(rb.get('k0'), 2)}, k1 = {_fmt(rb.get('k1'), 2)}" if method == "igg3" else f"c = {_fmt(rb.get('c'), 3)}")
    scale = {"prior": "先验 σ0 = 1", "mad": "1.4826·MAD(z)"}.get(rb.get("scale_mode"), str(rb.get("scale_mode")))
    out = [f"{heading} 稳健估计（{name}）", "",
           f"- 参数：{par}；尺度：{scale}；标准化残差 z = v/σ(v)（已含多余观测分量 r_i）",
           f"- 迭代 {rb.get('n_iterations')} 次，{'收敛' if rb.get('converged') else '未收敛'}"
           + ("；IGG-III 起算前先做 Huber 预迭代（稳健初值）" if rb.get("warm_start") else "")]
    if rb.get("fallback") == "huber":
        out.append("- ⚠ IGG-III 在两组剔除集之间振荡（粗差摊到几个共同决定同一参数的观测上，无法区分），已回退为 Huber 解")
    if rb.get("rank_protected"):
        out.append("- 为保持法方程满秩，未剔除：" + ", ".join(rb["rank_protected"]))
    out += ["", f"{heading}# 每次迭代的权因子（仅列出 < 1 的观测；0 = 剔除）", "",
            "| 迭代 | 阶段 | 尺度 | max|z| | 最大权变化 | 降权 | 剔除 | 权因子 |", "|---:|---|---:|---:|---:|---:|---:|---|"]
    for h in rb.get("iterations") or []:
        fac = h.get("factors") or {}
        text = ", ".join(f"{k}={_fmt(v, 3)}" for k, v in fac.items()) or "—"
        n_rej = h.get("n_rejected", sum(1 for v in fac.values() if v <= 1e-9))
        n_dw = h.get("n_downweighted", len(fac) - n_rej)
        out.append(f"| {h.get('iteration')} | {h.get('phase', method)} | {_fmt(h.get('scale'), 3)} | {_fmt(h.get('max_abs_z'), 2)} | "
                   f"{_fmt(h.get('max_weight_change'), 4)} | {n_dw} | {n_rej} | {text} |")
    obs = [o for o in rb.get("observations") or [] if o.get("status") != "ok"]
    out += ["", f"{heading}# 被降权 / 剔除的观测", ""]
    if obs:
        out += ["| 观测 | 类型 | 状态 | 最终权因子 | |z| 初始 | |z| 最终 | r_i |", "|---|---|---|---:|---:|---:|---:|"]
        for o in obs:
            out.append(f"| {o['id']} | {o.get('kind', '')} | {'剔除' if o['status'] == 'rejected' else '降权'} | {_fmt(o.get('weight'), 4)} | "
                       f"{_fmt(o.get('z_initial'), 2)} | {_fmt(o.get('z_final'), 2)} | {_fmt(o.get('redundancy'), 3)} |")
    else:
        out.append("无（所有观测保持原权）")
    cmp_ = rb.get("comparison") or {}
    if cmp_:
        out += ["", f"{heading}# 与 Baarda 数据探测对照", "",
                f"- Baarda 剔除：{', '.join(cmp_.get('baarda_removed') or []) or '无'}；稳健剔除：{', '.join(cmp_.get('robust_rejected') or []) or '无'}"
                f"（{'一致' if cmp_.get('agree') else '不一致'}）"]
        if cmp_.get("only_baarda"):
            out.append("- 仅 Baarda 剔除：" + ", ".join(cmp_["only_baarda"]))
        if cmp_.get("only_robust"):
            out.append("- 仅稳健剔除：" + ", ".join(cmp_["only_robust"]))
        if cmp_.get("robust_downweighted_not_baarda"):
            out.append("- 稳健仅降权（Baarda 未剔除）：" + ", ".join(cmp_["robust_downweighted_not_baarda"]))
        for key, label in (("robust_vs_ls", "稳健 − 最小二乘"), ("robust_vs_baarda", "稳健 − Baarda 剔除后解"), ("baarda_vs_ls", "Baarda 剔除后 − 最小二乘")):
            d = cmp_.get(key)
            if d:
                out.append(f"- {label}：坐标最大差 {_fmt(d.get('max_mm'), 2)} mm（点 {d.get('at') or '—'}）")
    return out + [""]
