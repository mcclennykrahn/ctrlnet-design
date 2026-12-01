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
        if tolerance is not None:
            allow = tolerance[0] + tolerance[1] * dist * 1e-3
            row.update(allowable_mm=allow, passed=bool(row["a_conf_mm"] <= allow))
        relative.append(row)
    out = {"confidence": confidence, "factor": c, "method": method, "dof": dof, "posterior": posterior,
           "points": points, "relative": relative}
    if tolerance is not None:
        out["tolerance"] = {"c_mm": tolerance[0], "ppm": tolerance[1],
                            "failed": [f"{r['from']}–{r['to']}" for r in relative if not r["passed"]]}
    return out


__all__ = ["f_critical_2", "confidence_factor", "ellipse", "outline", "planar_ellipses"]
