"""Absolute and relative error ellipses (confidence regions) for planar adjustment results.

Conventions follow Ghilani & Wolf, *Adjustment Computations* (4th ed., ch. 19): the standard ellipse has semi-axes
Su, Sv = sqrt of the eigenvalues of the 2x2 (E, N) covariance block, t = azimuth of the u (major) axis from north,
clockwise, in [0, 180). With an a posteriori reference variance (σ̂0 from the adjustment, dof > 0) the confidence
ellipse uses c = sqrt(2·F(α; 2, dof)) (Eq. 19.22); with σ0 known a priori, c = sqrt(χ²(α; 2)) = sqrt(−2 ln α).
For two numerator degrees of freedom the F quantile is closed-form: F(α; 2, ν) = ν/2 · (α^(−2/ν) − 1).
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np


def f_critical_2(alpha: float, dof: int) -> float:
    """Upper-α quantile of F(2, dof), exact."""
    if not 0 < alpha < 1 or dof < 1:
        raise ValueError("需要 0 < α < 1 且自由度 ≥ 1")
    return dof / 2.0 * (alpha ** (-2.0 / dof) - 1.0)


def confidence_factor(confidence: float, dof: int, posterior: bool) -> Tuple[float, str]:
    """(c, method) scaling the standard ellipse to ``confidence`` (e.g. 0.95)."""
    alpha = 1.0 - float(confidence)
    if posterior and dof >= 1:
        return math.sqrt(2.0 * f_critical_2(alpha, dof)), f"sqrt(2F({alpha:g};2,{dof}))"
    return math.sqrt(-2.0 * math.log(alpha)), f"sqrt(chi2({alpha:g};2))"


def ellipse(cov: Any) -> Dict[str, float]:
    """Standard ellipse of a 2x2 covariance ordered (E, N): a, b (same units as sqrt(cov)), t_deg."""
    C = np.asarray(cov, dtype=float)
    C = 0.5 * (C + C.T)
    see, snn, sen = C[0, 0], C[1, 1], C[0, 1]
    mid, rad = (see + snn) / 2.0, math.hypot((see - snn) / 2.0, sen)
    l1, l2 = mid + rad, max(mid - rad, 0.0)
    # u axis: direction (sin t, cos t) in (E, N) maximising the variance → tan 2t = 2 sEN / (sNN − sEE)
    t = 0.5 * math.degrees(math.atan2(2.0 * sen, snn - see)) % 180.0 if rad > 0 else 0.0
    return {"a": math.sqrt(max(l1, 0.0)), "b": math.sqrt(l2), "t_deg": t, "eig_max": l1, "eig_min": l2}


def outline(E: float, N: float, a: float, b: float, t_deg: float, scale: float = 1.0, n: int = 72) -> List[Tuple[float, float]]:
    """Closed ring of the ellipse (first point repeated), axes multiplied by ``scale``."""
    t = math.radians(t_deg)
    ue, un, ve, vn = math.sin(t), math.cos(t), math.cos(t), -math.sin(t)
    pts = []
    for k in range(n):
        th = 2 * math.pi * k / n
        x, y = a * scale * math.cos(th), b * scale * math.sin(th)
        pts.append((E + x * ue + y * ve, N + x * un + y * vn))
    pts.append(pts[0])
    return pts


def planar_ellipses(names: Sequence[str], index: Dict[str, Tuple[int, int]], cov: np.ndarray,
                    coords: Dict[str, Tuple[float, float]], pairs: Sequence[Tuple[str, str]], *, dof: int,
                    posterior: bool, confidence: float = 0.95,
                    tolerance: Optional[Tuple[float, float]] = None) -> Dict[str, Any]:
    """Point and relative ellipses in mm. ``cov``: full parameter covariance in m² (already scaled by σ̂0² when
    ``posterior``); ``index[name] = (iE, iN)`` for adjusted points (fixed points are absent: zero covariance).
    ``tolerance = (c_mm, ppm)``: relative check a_conf ≤ c + ppm·D (e.g. ALTA/NSPS 20 mm + 50 ppm)."""
    c, method = confidence_factor(confidence, dof, posterior)

    def block(i: Optional[Tuple[int, int]], j: Optional[Tuple[int, int]]) -> np.ndarray:
        if i is None or j is None:
            return np.zeros((2, 2))
        return cov[np.ix_(list(i), list(j))]

    points = []
    for n in names:
        if n not in index:
            continue
        C = block(index[n], index[n])
        e = ellipse(C)
        points.append({"name": n, "a_mm": e["a"] * 1e3, "b_mm": e["b"] * 1e3, "t_deg": e["t_deg"],
                       "a_conf_mm": e["a"] * c * 1e3, "b_conf_mm": e["b"] * c * 1e3,
                       "cov_EE_mm2": C[0, 0] * 1e6, "cov_NN_mm2": C[1, 1] * 1e6, "cov_EN_mm2": C[0, 1] * 1e6})
    relative = []
    seen = set()
    for p, q in pairs:
        key = tuple(sorted((p, q)))
        if p == q or key in seen or (p not in index and q not in index) or p not in coords or q not in coords:
            continue
        seen.add(key)
        ip, iq = index.get(key[0]), index.get(key[1])
        C = block(ip, ip) + block(iq, iq) - block(ip, iq) - block(iq, ip)
        e = ellipse(C)
        (e1, n1), (e2, n2) = coords[key[0]], coords[key[1]]
        dist = math.hypot(e2 - e1, n2 - n1)
        row = {"from": key[0], "to": key[1], "distance_m": dist, "a_mm": e["a"] * 1e3, "b_mm": e["b"] * 1e3,
               "t_deg": e["t_deg"], "a_conf_mm": e["a"] * c * 1e3, "b_conf_mm": e["b"] * c * 1e3,
               "ppm": e["a"] * c / dist * 1e6 if dist > 0 else None}
        relative.append(row)
    out = {"confidence": confidence, "factor": c, "method": method, "dof": dof, "posterior": posterior,
           "points": points, "relative": relative}
    return apply_tolerance(out, tolerance) if tolerance is not None else out


def confidence_factor_k(confidence: float, dof: int, posterior: bool, k: int) -> Tuple[float, str]:
    """k-dimensional confidence factor: sqrt(k·F(α; k, dof)) a posteriori, sqrt(χ²(α; k)) a priori
    (k = 1: vertical / 1-D interval, k = 2: ellipse, k = 3: ellipsoid; Ghilani & Wolf Table 19.4)."""
    from scipy.stats import chi2, f

    alpha = 1.0 - float(confidence)
    if posterior and dof >= 1:
        return math.sqrt(k * float(f.isf(alpha, k, dof))), f"sqrt({k}F({alpha:g};{k},{dof}))"
    return math.sqrt(float(chi2.isf(alpha, k))), f"sqrt(chi2({alpha:g};{k}))"


def _enu_row(C: np.ndarray, c2: float, c1: float, c3: float) -> Dict[str, Any]:
    C = 0.5 * (C + C.T)
    e = ellipse(C[:2, :2])
    row: Dict[str, Any] = {"a_mm": e["a"] * 1e3, "b_mm": e["b"] * 1e3, "t_deg": e["t_deg"],
                           "a_conf_mm": e["a"] * c2 * 1e3, "b_conf_mm": e["b"] * c2 * 1e3,
                           "cov_EE_mm2": C[0, 0] * 1e6, "cov_NN_mm2": C[1, 1] * 1e6, "cov_EN_mm2": C[0, 1] * 1e6}
    if C.shape[0] == 3:
        su = math.sqrt(max(C[2, 2], 0.0))
        ax = np.sqrt(np.clip(np.linalg.eigvalsh(C), 0.0, None))[::-1]
        row.update(sigma_U_mm=su * 1e3, U_conf_mm=su * c1 * 1e3, axes3d_mm=[float(v) * 1e3 for v in ax],
                   axes3d_conf_mm=[float(v) * c3 * 1e3 for v in ax])
    return row


def enu_ellipses(items: Sequence[Tuple[str, Any]], relative: Sequence[Tuple[str, str, Any, float]], *, dof: int,
                 posterior: bool, confidence: float = 0.95,
                 tolerance: Optional[Tuple[float, float]] = None) -> Dict[str, Any]:
    """Ellipses from local (E, N[, U]) covariances in m² (already scaled by σ̂0² when ``posterior``).

    ``items``: (name, C) per adjusted point; ``relative``: (from, to, C_difference, horizontal distance m).
    A 3x3 C adds σU with its 1-D confidence interval and the 3-D standard / confidence ellipsoid semi-axes."""
    c2, method = confidence_factor(confidence, dof, posterior)
    c1, m1 = confidence_factor_k(confidence, dof, posterior, 1)
    c3, m3 = confidence_factor_k(confidence, dof, posterior, 3)
    points = [dict(name=n, **_enu_row(np.asarray(C, dtype=float), c2, c1, c3)) for n, C in items]
    rel = []
    for p, q, C, dist in relative:
        row = dict({"from": p, "to": q, "distance_m": float(dist)}, **_enu_row(np.asarray(C, dtype=float), c2, c1, c3))
        row["ppm"] = row["a_conf_mm"] / (dist * 1e3) * 1e6 if dist > 0 else None
        rel.append(row)
    out = {"confidence": confidence, "factor": c2, "method": method, "factor_1d": c1, "method_1d": m1,
           "factor_3d": c3, "method_3d": m3, "dof": dof, "posterior": posterior, "points": points, "relative": rel}
    return apply_tolerance(out, tolerance) if tolerance is not None else out


def parse_tolerance(spec: Any) -> Optional[Tuple[float, float]]:
    """``"20mm+50ppm"`` / ``"0.02m+50ppm"`` / ``"20+50"`` → (20.0, 50.0); empty → None."""
    if spec is None or str(spec).strip() == "":
        return None
    if isinstance(spec, (tuple, list)) and len(spec) == 2:
        return float(spec[0]), float(spec[1])
    txt = str(spec).replace(" ", "").lower()
    parts = txt.split("+")
    if len(parts) > 2:
        raise ValueError(f"相对精度限差格式应为 20mm+50ppm：{spec!r}")
    c_mm, ppm = 0.0, 0.0
    try:
        for i, part in enumerate(parts):
            if part.endswith("ppm"):
                ppm = float(part[:-3])
            elif part.endswith("mm"):
                c_mm = float(part[:-2])
            elif part.endswith("m"):
                c_mm = float(part[:-1]) * 1000.0
            elif i == 0:
                c_mm = float(part)
            else:
                ppm = float(part)
    except ValueError as exc:
        raise ValueError(f"相对精度限差格式应为 20mm+50ppm：{spec!r}") from exc
    if c_mm < 0 or ppm < 0 or (c_mm == 0 and ppm == 0):
        raise ValueError(f"相对精度限差须为正：{spec!r}")
    return c_mm, ppm


def apply_tolerance(ell: Dict[str, Any], tolerance: Tuple[float, float]) -> Dict[str, Any]:
    """Relative check a_conf ≤ c + ppm·D on every relative ellipse (in place; returns ``ell``)."""
    c_mm, ppm = float(tolerance[0]), float(tolerance[1])
    for r in ell.get("relative") or []:
        allow = c_mm + ppm * float(r["distance_m"]) * 1e-3
        r.update(allowable_mm=allow, passed=bool(r["a_conf_mm"] <= allow))
    ell["tolerance"] = {"c_mm": c_mm, "ppm": ppm, "n_checked": len(ell.get("relative") or []),
                        "failed": [f"{r['from']}–{r['to']}" for r in ell.get("relative") or [] if not r["passed"]]}
    return ell


CONFIDENCE_CHOICES = (0.90, 0.95, 0.99)
_POINT_CONF_KEYS = {"ellipse95_a_mm": ("ellipse{p}_a_mm", "a_conf_mm"), "ellipse95_b_mm": ("ellipse{p}_b_mm", "b_conf_mm"),
                    "U95_mm": ("U{p}_mm", "U_conf_mm"), "h95_mm": ("h{p}_mm", "U_conf_mm")}


def parse_confidence(spec: Any) -> float:
    """``0.99`` / ``"99"`` / ``"99%"`` / ``"0.9"`` → probability in (0.5, 0.9999]; empty → 0.95 (default)."""
    if spec is None or str(spec).strip() == "":
        return 0.95
    txt = str(spec).strip().rstrip("%").strip()
    try:
        v = float(txt)
    except ValueError as exc:
        raise ValueError(f"椭圆置信水平应为 90 / 95 / 99（或 0.9 / 0.95 / 0.99）：{spec!r}") from exc
    if v > 1.0:
        v /= 100.0
    if not 0.5 < v <= 0.9999:
        raise ValueError(f"椭圆置信水平须在 50%–99.99% 之间：{spec!r}")
    return round(v, 6)


def conf_pct(confidence: float) -> str:
    """0.95 → ``"95"``, 0.999 → ``"99.9"`` (labels, column and layer names)."""
    return f"{round(float(confidence) * 100.0, 4):g}"


def rescale_confidence(ell: Dict[str, Any], confidence: float) -> Dict[str, Any]:
    """Re-derive the confidence factors of an ellipse set (F a posteriori with its dof, χ² a priori; same rule as when
    it was computed) and rescale every confidence quantity from the standard values (in place; returns ``ell``).
    A tolerance verdict computed at the old level is dropped (apply the tolerance afterwards)."""
    conf = parse_confidence(confidence)
    dof, post = int(ell.get("dof") or 0), bool(ell.get("posterior"))
    c2, m2 = confidence_factor(conf, dof, post)
    ell.update(confidence=conf, factor=c2, method=m2)
    c1 = c3 = None
    if "factor_1d" in ell or "factor_3d" in ell:
        c1, m1 = confidence_factor_k(conf, dof, post, 1)
        c3, m3 = confidence_factor_k(conf, dof, post, 3)
        ell.update(factor_1d=c1, method_1d=m1, factor_3d=c3, method_3d=m3)
    for row in list(ell.get("points") or []) + list(ell.get("relative") or []):
        row["a_conf_mm"], row["b_conf_mm"] = row["a_mm"] * c2, row["b_mm"] * c2
        if c1 is not None and "sigma_U_mm" in row:
            row["U_conf_mm"] = row["sigma_U_mm"] * c1
        if c3 is not None and "axes3d_mm" in row:
            row["axes3d_conf_mm"] = [v * c3 for v in row["axes3d_mm"]]
        if "distance_m" in row:
            d = float(row["distance_m"])
            row["ppm"] = row["a_conf_mm"] / (d * 1e3) * 1e6 if d > 0 else None
            row.pop("allowable_mm", None)
            row.pop("passed", None)
    ell.pop("tolerance", None)
    return ell


def _result_sets(out: Dict[str, Any]) -> List[Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]]]]:
    """(ellipse set, point rows that mirror it) of a result: top level and every component (list or dict)."""
    comps = out.get("components") or []
    comps = list(comps.values()) if isinstance(comps, dict) else list(comps)
    pairs = [(out.get("ellipses"), list(out.get("points") or []))]
    pairs += [(c.get("ellipses"), list(c.get("points") or [])) for c in comps if isinstance(c, dict)]
    return pairs


def apply_result_ellipse_options(result: Dict[str, Any], confidence: Any = None, tolerance: Any = None) -> Dict[str, Any]:
    """Copy of a result with every ellipse set at ``confidence`` (default 95 %) and the relative tolerance checked
    at that level. Point-row mirrors (``ellipse95_a_mm`` … ``U95_mm`` / ``h95_mm``) are rescaled and renamed
    (``ellipse99_a_mm`` …) when the level is not 95 %. Returns ``result`` itself when nothing changes."""
    import copy

    conf = parse_confidence(confidence)
    tol = parse_tolerance(tolerance)
    if tol is None and all(abs(float(ell.get("confidence", 0.95)) - conf) < 1e-12
                           for ell, _rows in _result_sets(result) if ell):
        return result  # already at the requested level, nothing to check
    out = copy.deepcopy(result)
    pct = conf_pct(conf)
    for ell, rows in _result_sets(out):
        if not ell:
            continue
        if abs(float(ell.get("confidence", 0.95)) - conf) > 1e-12:
            rescale_confidence(ell, conf)
            by_name = {e["name"]: e for e in ell.get("points") or []}
            for row in rows:
                e = by_name.get(row.get("name"))
                for old, (new, src) in _POINT_CONF_KEYS.items():
                    if old in row:
                        val = row.pop(old)
                        row[new.format(p=pct)] = e[src] if e is not None and src in e else val
        if tol is not None:
            apply_tolerance(ell, tol)
    return out


def apply_result_tolerance(result: Dict[str, Any], spec: Any) -> Dict[str, Any]:
    """Copy of an adjustment result with the relative tolerance check applied to every ellipse set
    (planar / GNSS / hybrid, including the components of a mixed result)."""
    return apply_result_ellipse_options(result, None, spec)


__all__ = ["CONFIDENCE_CHOICES", "parse_confidence", "conf_pct", "rescale_confidence", "apply_result_ellipse_options",
           "f_critical_2", "confidence_factor", "confidence_factor_k", "ellipse", "outline", "planar_ellipses",
           "enu_ellipses", "parse_tolerance", "apply_tolerance", "apply_result_tolerance"]
