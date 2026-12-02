"""Group variance component estimation (VCE) of Helmert type for grouped observations.

The stochastic model is ``C = V0 + sum_g f_g Q_g`` where ``Q_g`` is the nominal (a priori) covariance of the
observations of group ``g`` (angles, distances, levelling, GNSS baselines ...), ``f_g`` is the unknown *variance
factor* of the group (``f_g = 1`` means the a priori precision is right, ``sqrt(f_g)`` rescales its standard
deviations) and ``V0`` is a part that is not estimated (reference group, groups with too little redundancy,
pseudo-observations of the height datum).

Rigorous Helmert estimator (Helmert 1907; Grafarend and Schaffrin 1979; Teunissen and Amiri-Simkooei 2008), for
the current covariance ``C = V0 + sum_g V_g`` with ``V_g = f_g Q_g``::

    P = C^-1,  N = A^T P A,  W = P - P A N^-1 A^T P  (= P Qv P),   v = adjustment residuals
    H_gh = tr(W V_g W V_h),   q_g = v^T P V_g P v - tr(W V_g W V_0),   H s = q
    f_g <- f_g * s_g                                   (iterate until s = 1)

For block-diagonal ``C`` this is the textbook Helmert equation (Sahin et al. 1992, Yavuz 2011)::

    h_gg = n_g - 2 tr(N^-1 N_g) + tr((N^-1 N_g)^2),  h_gh = tr(N^-1 N_g N^-1 N_h),  q_g = v_g^T P_g v_g,

with ``N_g = A_g^T P_g A_g`` (``tests/test_vce.py`` evaluates this literal form independently).

Förstner's iterative form assumes ``s = 1`` inside the expectation::

    s_g = v^T P V_g P v / tr(W V_g) = v_g^T P_g v_g / r_g,        r_g = n_g - tr(N^-1 N_g)

(the group redundancy ``r_g``); its fixed point is the restricted-maximum-likelihood (REML) solution, which the
tests confirm by maximising the REML log-likelihood numerically.

Software rules (not literature algorithms, all user-controllable): a group whose redundancy falls below
``min_redundancy`` is not estimated (factor kept at its start value, flagged); a non-positive rigorous Helmert
estimate sets the factor to ``floor`` and freezes it (flagged "negative"); factors are limited to ``[floor, cap]``;
with ``reference`` one group is held at 1 so that the others are relative to it.  With no reference all factors are
free and the total ``v^T P v`` equals the degrees of freedom by construction, so the global chi-square test is
trivially satisfied; the group tests below are the informative ones.
"""
from __future__ import annotations

from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence

import numpy as np

METHODS = ("helmert", "forstner")
DEFAULT_MIN_REDUNDANCY = 2.0
DEFAULT_FLOOR = 1e-2
DEFAULT_CAP = 1e4
DEFAULT_TOL = 1e-4
DEFAULT_MAX_ITER = 100

#: observation kind -> variance component group
KIND_GROUP = {"distance": "distance", "angle": "angle", "direction": "angle", "azimuth": "angle",
              "leveling": "leveling", "gnss3d": "gnss3d"}
GROUP_LABEL = {"distance": "距离", "angle": "角度（角 / 方向 / 方位角）", "leveling": "水准高差", "gnss3d": "GNSS 基线"}
GROUPS = tuple(GROUP_LABEL)


class VarCompError(ValueError):
    """Invalid variance-component request or an estimate that cannot be formed."""


def vce_kwargs(method: Optional[str], params: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    """Validated VCE settings (method, reference, min_redundancy, tol, max_iter, floor, cap)."""
    m = str(method or "none").strip().lower()
    if m in ("", "none", "off"):
        return {"method": None}
    if m not in METHODS:
        raise VarCompError("方差分量估计方法只能是 none / helmert / forstner")
    p = dict(params or {})
    ref = p.get("reference")
    ref = None if ref in (None, "", "none") else str(ref).strip().lower()
    if ref is not None and ref not in GROUPS:
        raise VarCompError("基准组只能是 " + " / ".join(GROUPS))

    def num(key: str, default: float, lo: float, hi: float, label: str) -> float:
        v = p.get(key)
        if v in (None, ""):
            return default
        try:
            x = float(v)
        except (TypeError, ValueError) as exc:
            raise VarCompError(f"{label}须为数字") from exc
        if not (lo <= x <= hi):
            raise VarCompError(f"{label}应在 [{lo:g}, {hi:g}]")
        return x

    return {"method": m, "reference": ref,
            "min_redundancy": num("min_redundancy", DEFAULT_MIN_REDUNDANCY, 0.0, 1e6, "最小多余度"),
            "tol": num("tol", DEFAULT_TOL, 1e-10, 0.5, "收敛限差"),
            "max_iter": int(num("max_iter", DEFAULT_MAX_ITER, 1, 1000, "最大迭代次数")),
            "floor": num("floor", DEFAULT_FLOOR, 1e-8, 1.0, "方差因子下限"),
            "cap": num("cap", DEFAULT_CAP, 1.0, 1e9, "方差因子上限")}


def _sub(M: np.ndarray, i: np.ndarray, j: np.ndarray) -> np.ndarray:
    return M[np.ix_(i, j)]


def quadratic_statistics(A: np.ndarray, v: np.ndarray, Q0: np.ndarray, masks: Mapping[str, np.ndarray],
                         f: Mapping[str, float], free: Sequence[str]) -> Dict[str, Any]:
    """Helmert statistics at the current factors ``f``.

    ``masks[g]`` flags the rows of group ``g``; rows in no group (and groups not in ``free``) form ``V0``.
    Returns per-group redundancy ``r``, quadratic form ``T = v^T P V_g P v``, row counts, and for the free
    groups the Helmert matrix ``H`` and right-hand side ``q``."""
    m = A.shape[0]
    names = list(masks)
    idx = {g: np.flatnonzero(masks[g]) for g in names}
    C = np.zeros((m, m))
    in_group = np.zeros(m, dtype=bool)
    for g in names:
        in_group |= masks[g]
    rest_rows = np.flatnonzero(~in_group)
    if rest_rows.size:
        C[np.ix_(rest_rows, rest_rows)] = _sub(Q0, rest_rows, rest_rows)
    V = {}
    for g in names:
        V[g] = float(f[g]) * _sub(Q0, idx[g], idx[g])
        C[np.ix_(idx[g], idx[g])] = V[g]
    P = np.linalg.inv(C)
    PA = P @ A
    N = A.T @ PA
    W = P - PA @ np.linalg.solve(N, PA.T)
    W = 0.5 * (W + W.T)
    Pv = P @ v
    r, T = {}, {}
    for g in names:
        ig = idx[g]
        r[g] = float(np.sum(_sub(W, ig, ig) * V[g].T))
        pv = Pv[ig]
        T[g] = float(pv @ V[g] @ pv)
    out: Dict[str, Any] = {"r": r, "T": T, "n_rows": {g: int(idx[g].size) for g in names}, "free": list(free)}
    if free:
        # V0 = everything that is not a free group, at its current scale
        fixed_rows = np.flatnonzero(~np.isin(np.arange(m), np.concatenate([idx[g] for g in free])))
        k = len(free)
        H = np.zeros((k, k))
        q = np.zeros(k)
        for a, g in enumerate(free):
            ig = idx[g]
            q[a] = float(Pv[ig] @ V[g] @ Pv[ig])
            if fixed_rows.size:
                M0 = _sub(W, fixed_rows, ig) @ V[g] @ _sub(W, ig, fixed_rows)
                q[a] -= float(np.sum(M0 * _sub(C, fixed_rows, fixed_rows).T))
            for b, h in enumerate(free):
                ih = idx[h]
                Mgh = _sub(W, ih, ig) @ V[g] @ _sub(W, ig, ih)
                H[a, b] = float(np.sum(Mgh * V[h].T))
        H = 0.5 * (H + H.T)
        out.update(H=H, q=q)
    return out


def estimate_variance_components(solve: Callable[[Mapping[str, float]], Mapping[str, Any]], groups: Sequence[str], *,
                                 method: str = "helmert", reference: Optional[str] = None,
                                 min_redundancy: float = DEFAULT_MIN_REDUNDANCY, tol: float = DEFAULT_TOL,
                                 max_iter: int = DEFAULT_MAX_ITER, floor: float = DEFAULT_FLOOR,
                                 cap: float = DEFAULT_CAP, alpha: float = 0.05,
                                 initial: Optional[Mapping[str, float]] = None) -> Dict[str, Any]:
    """Iterate the Helmert (or Förstner) variance factors of ``groups`` until every ``s`` equals 1.

    ``solve(f)`` must adjust the network with the covariance ``Q = V0 + sum f_g Q0_g`` and return
    ``{"A", "v", "Q0", "masks"}`` (design matrix, residuals, the *unscaled* nominal covariance of all rows and the
    boolean row masks of the groups)."""
    from scipy.stats import chi2

    if method not in METHODS:
        raise VarCompError("方差分量估计方法只能是 helmert / forstner")
    groups = list(groups)
    if not groups:
        raise VarCompError("没有可分组的观测")
    if reference is not None and reference not in groups:
        raise VarCompError(f"基准组 {reference!r} 在当前观测中不存在（现有：{', '.join(groups)}）")
    f = {g: float((initial or {}).get(g, 1.0)) for g in groups}
    start = dict(f)
    frozen: Dict[str, str] = {}
    if reference is not None:
        frozen[reference] = "reference"
        f[reference] = 1.0
    if len(frozen) >= len(groups):
        raise VarCompError("只有基准组，没有需要估计的方差分量")
    prior: Optional[Dict[str, Any]] = None
    history: List[Dict[str, Any]] = []
    converged = False
    st: Dict[str, Any] = {}
    last_s: Dict[str, float] = {}
    for it in range(1, int(max_iter) + 1):
        newly_frozen = False
        while True:
            sol = solve(f)
            A, v, Q0, masks = np.asarray(sol["A"], float), np.asarray(sol["v"], float), np.asarray(sol["Q0"], float), sol["masks"]
            free = [g for g in groups if g not in frozen]
            st = quadratic_statistics(A, v, Q0, masks, f, free)
            low = [g for g in free if st["r"][g] < min_redundancy]
            if not low:
                break
            for g in low:  # not estimable: back to its start value (a drifted factor would hide the problem)
                frozen[g] = "low_redundancy"
                f[g] = start[g]
            newly_frozen = True
        if prior is None:
            prior = {"f": dict(f), "r": dict(st["r"]), "T": dict(st["T"]), "n_rows": dict(st["n_rows"])}
        if not free:
            converged = True
            history.append({"iteration": it, "factors": dict(f), "s": {}, "redundancy": dict(st["r"]),
                            "max_change": 0.0, "frozen": dict(frozen)})
            break
        if method == "helmert":
            s_vec = np.linalg.lstsq(st["H"], st["q"], rcond=None)[0]
        else:
            s_vec = np.array([st["T"][g] / st["r"][g] for g in free])
        s = {g: float(s_vec[i]) for i, g in enumerate(free)}
        last_s = s
        change = max(abs(s[g] - 1.0) for g in free)
        history.append({"iteration": it, "factors": dict(f), "s": dict(s), "redundancy": dict(st["r"]),
                        "max_change": float(change), "frozen": dict(frozen)})
        if change < tol and not newly_frozen:
            converged = True
            break
        for g in free:
            new = f[g] * s[g]
            if new <= floor:
                f[g] = floor
                frozen[g] = "negative" if new <= 0.0 else "floor"
            else:
                f[g] = min(new, cap)
                if new > cap:
                    frozen[g] = "cap"
    if not converged:  # statistics at the last factors
        sol = solve(f)
        free = [g for g in groups if g not in frozen]
        st = quadratic_statistics(np.asarray(sol["A"], float), np.asarray(sol["v"], float), np.asarray(sol["Q0"], float),
                                  sol["masks"], f, free)
    free = st["free"]
    std: Dict[str, Optional[float]] = {g: None for g in groups}
    if free and "H" in st:
        try:
            Hinv = np.linalg.pinv(st["H"])
            for i, g in enumerate(free):
                std[g] = float(f[g] * np.sqrt(max(2.0 * Hinv[i, i], 0.0)))
        except np.linalg.LinAlgError:
            pass
    out_groups = []
    for g in groups:
        r, T = st["r"][g], st["T"][g]
        status = frozen.get(g, "estimated")
        r0, T0 = prior["r"][g], prior["T"][g]
        item: Dict[str, Any] = {
            "group": g, "label": GROUP_LABEL.get(g, g), "n_rows": st["n_rows"][g], "status": status,
            "factor": float(f[g]), "sigma_factor": float(np.sqrt(f[g])), "std_factor": std[g],
            "redundancy": float(r), "redundancy_prior": float(r0),
            "ratio_to_reference": float(f[g] / f[reference]) if reference else None,
            "quadratic_form": float(T),
        }
        # group chi-square of the a priori model (factor 1): T0 = v^T P V_g P v at the start vs chi2(r0)
        if r0 > 0.5:
            lo, hi = float(chi2.ppf(alpha / 2.0, r0)), float(chi2.ppf(1.0 - alpha / 2.0, r0))
            item["group_test_initial"] = {"statistic": float(T0), "dof": float(r0), "lower": lo, "upper": hi,
                                          "alpha": alpha, "passed": bool(lo <= T0 <= hi),
                                          "note": "近似检验：组内 v^T P v ≈ χ²(r_g)，r_g 为分数自由度"}
        else:
            item["group_test_initial"] = None
        if r > 0.5 and status in ("estimated", "reference", "floor", "negative", "cap"):
            ci = (float(f[g] * r / chi2.ppf(1.0 - alpha / 2.0, r)), float(f[g] * r / chi2.ppf(alpha / 2.0, r)))
            item["factor_interval"] = {"lower": ci[0], "upper": ci[1], "alpha": alpha}
            item["prior_consistent"] = True if status == "reference" else bool(ci[0] <= 1.0 <= ci[1])
        out_groups.append(item)
    return {"method": method, "reference": reference, "converged": bool(converged), "iterations": len(history),
            "tolerance": float(tol), "max_iter": int(max_iter), "min_redundancy": float(min_redundancy),
            "floor": float(floor), "cap": float(cap), "alpha": float(alpha),
            "final_s": dict(last_s), "groups": out_groups, "history": history,
            "factors": {g: float(f[g]) for g in groups}}


def vce_markdown(block: Mapping[str, Any], heading: str = "##") -> List[str]:
    """Markdown lines for a ``result["vce"]`` block."""
    def n(v: Any, d: int = 3) -> str:
        return "—" if v is None else f"{float(v):.{d}f}"

    meth = {"helmert": "Helmert 严密公式", "forstner": "Förstner 迭代式"}.get(block.get("method"), str(block.get("method")))
    ref = block.get("reference")
    lines = [f"{heading} 方差分量估计（{meth}）", "",
             f"- 迭代 {block.get('iterations')} 次，{'收敛' if block.get('converged') else '未收敛'}（判据 max|ŝ−1| < {block.get('tolerance'):g}）；"
             + (f"基准组：{GROUP_LABEL.get(ref, ref)}（因子固定为 1，其余为相对值）" if ref else "各组因子全部估计（总 vᵀPv 等于自由度，整体 χ² 检验因此必然通过，请看各组检验）"),
             f"- 因子 f 乘以该组先验方差（f = 1 表示先验精度合适），σ 因子 = √f；多余度小于 {block.get('min_redundancy'):g} 的组不估计；"
             f"非正估计取下限 {block.get('floor'):g}。"]
    order = block.get("order")
    if order:
        lines.append("- 与粗差处理的顺序：" + str(order))
    pr = block.get("prior")
    if pr:
        lines.append(f"- 估计前（先验随机模型）：σ̂0 = {n(pr.get('sigma0_hat'))}，χ² {n(pr.get('statistic'), 2)} / 临界 {n(pr.get('critical_value'), 2)}"
                     f"（{'通过' if pr.get('passed') else '拒绝'}），Baarda 剔除：{', '.join(pr.get('removed') or []) or '无'}")
    lines += ["", "| 组 | 行数 | 多余度 r（先验权 / 终） | 方差因子 f | σ 因子 | f 的 95% 区间 | 相对基准 | 先验模型组内 χ² | 状态 |",
              "|---|---:|---:|---:|---:|---|---:|---|---|"]
    status = {"estimated": "已估计", "reference": "基准组", "low_redundancy": "多余度过小，未估计",
              "negative": "负方差，取下限", "floor": "低于下限，取下限", "cap": "超过上限，取上限"}
    for g in block.get("groups") or []:
        iv = g.get("factor_interval")
        gt = g.get("group_test_initial")
        t = (f"{n(gt['statistic'], 2)} ∈ [{n(gt['lower'], 2)}, {n(gt['upper'], 2)}]：{'通过' if gt['passed'] else '不通过'}"
             if gt else "—")
        lines.append(f"| {g['label']} | {g['n_rows']} | {n(g['redundancy_prior'], 2)} / {n(g['redundancy'], 2)} | {n(g['factor'], 4)} | "
                     f"{n(g['sigma_factor'], 4)} | {('[' + n(iv['lower'], 3) + ', ' + n(iv['upper'], 3) + ']') if iv else '—'} | "
                     f"{n(g.get('ratio_to_reference'), 3)} | {t} | {status.get(g['status'], g['status'])} |")
    lines += ["", "迭代历史（每轮开始时的因子 f；ŝ 为该轮 Helmert 修正量，收敛时为 1）：", "",
              "| 轮 | " + " | ".join(g["label"].split("（")[0] + " f" for g in block.get("groups") or []) + " | max ∣ŝ−1∣ | 冻结 |",
              "|---|" + "---:|" * (len(block.get("groups") or []) + 1) + "---|"]
    for h in block.get("history") or []:
        cells = [n(h["factors"].get(g["group"]), 4) for g in block.get("groups") or []]
        fr = ", ".join(f"{GROUP_LABEL.get(k, k).split('（')[0]}:{status.get(v, v)}" for k, v in (h.get("frozen") or {}).items())
        lines.append(f"| {h['iteration']} | " + " | ".join(cells) + f" | {n(h['max_change'], 5)} | {fr or '—'} |")
    for note in block.get("notes") or []:
        lines.append("")
        lines.append("> " + note)
    return lines
