"""Multi-dimensional (q > 1) testing and reliability of one observation group — e.g. a whole 3-D GNSS baseline.

A GNSS baseline contributes q = 3 correlated observations (ΔX, ΔY, ΔZ).  The component-wise w-tests and MDBs of
:mod:`ctrlnet.reliability` look at one component at a time.  A gross error that affects the *whole* baseline (a wrong
antenna height, a wrong station, a bad ambiguity fix) is a q-dimensional alternative hypothesis
``E{y} = A x + C ∇`` with ``C`` selecting the three rows of the baseline.  Formulas (Teunissen, *Network quality
control*, 2nd ed., TU Delft OPEN 2024, doi:10.59490/tb.100, chap. 3 — equation numbers below are that edition's) and
Baarda (1968), *A testing procedure for use in geodetic networks*, Publ. on Geodesy N.S. 2(5), summary item 3:

* test statistic (eq. 3.51)   ``T_q = êᵀ Qy⁻¹ C [Cᵀ Qy⁻¹ Qê Qy⁻¹ C]⁻¹ Cᵀ Qy⁻¹ ê``;
  ``T_q ~ χ²(q, 0)`` under H0 and ``χ²(q, λ)`` under HA (eq. 3.52), ``λ = ∇ᵀ Cᵀ Qy⁻¹ Qê Qy⁻¹ C ∇`` (3.53);
  H0 is rejected when ``T_q > χ²_α(q, 0)``;
* non-centrality ``λ0 = λ(α, q, γ)`` is the inverse of the power function ``γ = γ(α, q, λ)`` (3.58, 3.59) — here
  solved numerically from the non-central χ² distribution;
* minimal detectable bias along a unit direction ``d`` (3.65):
  ``|∇|(d) = sqrt(λ0 / (dᵀ Cᵀ Qy⁻¹ Qê Qy⁻¹ C d))`` — d sweeps the unit sphere, so the MDB is an ellipsoid whose
  extreme directions are the eigen-directions of ``M = Cᵀ Qy⁻¹ Qê Qy⁻¹ C``;
* Baarda's equal-bound rule (Baarda 1968; the same rule as Teunissen 3.62 for the overall model test): to give a q-dimensional test the same
  bound ``λ0`` as the one-dimensional w-test (e.g. α0 = 0.001, γ = 0.80, λ0 = 17.075) its significance level
  ``α_q`` has to depend on q; :func:`equal_lambda_alpha` returns it.

σ0 = 1 (a priori covariance) is assumed for the χ² test and the MDB, as in the rest of the measured-adjustment path.

Unknown variance factor (Studentized test).  Teunissen (2024) assumes Qy known and does not treat it, so the F-type
statistic follows Kok (1984), *On data snooping and multiple outlier testing*, NOAA Tech. Rep. NOS NGS 30, eqs. (24)/(34):
``F = [T_q / q] / [(v̂ᵀPv̂ − T_q) / (r − q)]  ~  F(q, r − q)`` under H0, with ``T_q = v̄_cᵀ (I_cᵀ Q_v̄ I_c)⁻¹ v̄_c``
(v̄ = P v̂, Q_v̄ = P Q_v̂ P — the same quantity as the T_q above) and r the redundancy of the nominal adjustment; it does
not depend on σ0.  Pope's form (Kok eqs. 25/35/26) is ``T2 = (T_q / v̂ᵀPv̂)·(r/q) = r F / ((r − q) + q F)``, the same
test.  Kok states that the reliability (power / MDB) theory is not available in operational form for Studentized
tests, so no Studentized MDB is computed here: the MDB above keeps its known-σ0 meaning.
"""

from __future__ import annotations

from functools import lru_cache
from math import isfinite, sqrt
from typing import Any, Dict, Optional, Sequence

import numpy as np

# generalized-redundancy (eigenvalue of Pbb⁻¹·M, in [0,1]) below which a direction of the group is unobservable
DIRECTION_EPS = 1e-9


def _check_levels(q: int, alpha: float, power: float) -> None:
    if int(q) != q or q < 1:
        raise ValueError("维数 q 必须是正整数")
    if not (0.0 < alpha < 1.0):
        raise ValueError("alpha 必须满足 0 < alpha < 1")
    if not (0.0 < power < 1.0):
        raise ValueError("power 必须满足 0 < power < 1")
    if power <= alpha:
        raise ValueError("功效必须大于显著性水平 α，否则非中心参数无意义")


def chi2_critical_value(q: int, alpha: float) -> float:
    """Critical value ``χ²_α(q, 0)``: P(χ²(q,0) > value) = α."""
    from scipy.stats import chi2

    if not (0.0 < alpha < 1.0) or int(q) != q or q < 1:
        raise ValueError("需要整数 q ≥ 1 和 0 < alpha < 1")
    return float(chi2.isf(alpha, int(q)))


def _noncentrality_solve(q: int, alpha: float, power: float) -> float:
    """λ0 = λ(α, q, γ): the λ for which P(χ²(q, λ) > χ²_α(q, 0)) = γ, solved numerically (Teunissen 3.58–3.59).

    ``alpha`` is the significance level of the q-dimensional χ² test itself (one-sided in the χ² statistic).  For q = 1
    this equals the two-sided w-test: λ(0.001, 1, 0.8) = 17.0746 (Baarda's rounded 17.075).
    """
    from scipy.optimize import brentq
    from scipy.stats import ncx2

    q = int(q)
    alpha, power = float(alpha), float(power)
    _check_levels(q, alpha, power)
    crit = chi2_critical_value(q, alpha)

    def f(lam: float) -> float:
        return float(ncx2.sf(crit, q, lam)) - power

    hi = max(10.0, 4.0 * crit)
    for _ in range(60):
        if f(hi) > 0.0:
            break
        hi *= 2.0
    else:  # pragma: no cover - cannot happen for power < 1
        raise ValueError("非中心参数求解不收敛")
    return float(brentq(f, 0.0, hi, xtol=1e-13, rtol=1e-13, maxiter=500))


@lru_cache(maxsize=512)
def _noncentrality_cached(q: int, alpha: float, power: float) -> float:
    return _noncentrality_solve(q, alpha, power)


def joint_noncentrality(q: int, alpha: float, power: float) -> float:
    """λ0 = λ(α, q, γ) solved numerically from the non-central χ² (Teunissen 3.58–3.59); see :func:`_noncentrality_solve`.

    ``alpha`` is the level of the q-dimensional χ² test itself.  λ(0.001, 1, 0.8) = 17.0746 (Baarda's rounded 17.075).
    Results are memoised: one adjustment asks for the same (q, α, γ) once per baseline.
    """
    return _noncentrality_cached(int(q), float(alpha), float(power))


def joint_power(q: int, alpha: float, lam: float) -> float:
    """γ(α, q, λ) = P(χ²(q, λ) > χ²_α(q, 0)) — the power of the q-dimensional test (Teunissen 3.55–3.58)."""
    from scipy.stats import ncx2

    return float(ncx2.sf(chi2_critical_value(q, alpha), int(q), float(lam)))


@lru_cache(maxsize=512)
def _equal_lambda_alpha_cached(q: int, lambda0: float, power: float) -> float:
    return _equal_lambda_alpha_solve(q, lambda0, power)


def equal_lambda_alpha(q: int, lambda0: float, power: float) -> float:
    """Baarda's α_q with the same bound λ0 as the one-dimensional test (memoised); see :func:`_equal_lambda_alpha_solve`."""
    return _equal_lambda_alpha_cached(int(q), float(lambda0), float(power))


def _equal_lambda_alpha_solve(q: int, lambda0: float, power: float) -> float:
    """Significance level α_q at which the q-dimensional test has the same bound λ0 as the one-dimensional test.

    Solves λ(α_q, q, γ) = λ0 (Baarda 1968; Teunissen 3.62).  For q = 1 and λ0 = λ(α0, 1, γ) this returns α0.
    Needs λ0 > the λ of a trivially significant test, i.e. it exists for power < 1 and λ0 > 0.
    """
    from scipy.optimize import brentq

    q = int(q)
    lambda0, power = float(lambda0), float(power)
    if lambda0 <= 0.0 or not isfinite(lambda0):
        raise ValueError("lambda0 必须为正的有限值")
    lo, hi = 1e-14, power - 1e-9
    if joint_noncentrality(q, hi, power) > lambda0:
        raise ValueError("给定 λ0 太小，q 维检验在 α < 功效 范围内无解")

    def g(a: float) -> float:
        return joint_noncentrality(q, a, power) - lambda0

    if g(lo) < 0.0:
        raise ValueError("给定 λ0 太大，α_q 小于 1e-14")
    return float(brentq(g, lo, hi, xtol=1e-14, rtol=1e-12, maxiter=500))


def studentized_f_test(t_q: float, q: int, vtpv: float, dof: int, alpha: float) -> Optional[Dict[str, Any]]:
    """F-type test of a q-dimensional outlier hypothesis when σ0 is unknown (Kok 1984, eqs. 24/34; Pope's T2 as ``tau``).

    ``t_q`` = the quadratic form T_q (σ0 = 1 scale), ``vtpv`` = v̂ᵀPv̂, ``dof`` = r.  Returns ``None`` when the
    alternative model has no redundancy left (``r − q < 1``).
    """
    from scipy.stats import f as f_dist

    q, dof = int(q), int(dof)
    df2 = dof - q
    if q < 1 or df2 < 1 or not (0.0 < alpha < 1.0):
        return None
    rest = float(vtpv) - float(t_q)
    if rest <= 0.0:
        stat = float("inf")
    else:
        stat = (float(t_q) / q) / (rest / df2)
    crit = float(f_dist.isf(alpha, q, df2))
    tau = float(t_q) / float(vtpv) * dof / q if vtpv > 0 else float("inf")
    return {"statistic": stat, "df1": q, "df2": df2, "critical_value": crit,
            "p_value": float(f_dist.sf(stat, q, df2)) if np.isfinite(stat) else 0.0, "flagged": bool(stat > crit),
            "tau_statistic": tau, "sigma0_hat_sq": float(vtpv) / dof,
            "sigma0_hat_sq_alt": (rest / df2) if rest > 0 else 0.0, "alpha": float(alpha),
            "reference": "Kok 1984, NOAA Tech. Rep. NOS NGS 30, eq. 24/34 (F), 25/35 (Pope T2)"}


def joint_group_test(
    P: np.ndarray,
    Qv: np.ndarray,
    rows: Sequence[int],
    *,
    alpha: float,
    power: float,
    residuals: Optional[np.ndarray] = None,
    scale: float = 1000.0,
    unit: str = "mm",
    lambda0_equal: Optional[float] = None,
    vtpv: Optional[float] = None,
    dof: Optional[int] = None,
) -> Dict[str, Any]:
    """q-dimensional test and MDB of the observation rows ``rows`` (a whole baseline).

    ``P`` = Qy⁻¹ (all rows), ``Qv`` = Qê (all rows), ``residuals`` = ê (optional; observed − adjusted — the sign does
    not matter).  ``M = Cᵀ P Qv P C`` is the q×q block of ``P Qv P``.  Directions of the group with generalized
    redundancy ≤ ``DIRECTION_EPS`` cannot be tested (their MDB is infinite); the test then runs on the
    ``q_eff`` remaining directions.  MDBs are returned in ``unit`` (``scale`` × metres).

    ``alpha`` is the level of the χ² test itself.  ``lambda0_equal`` (optional) is the one-dimensional bound
    (e.g. 17.075); when given, Baarda's α_q with the same λ0 is returned as ``alpha_q_equal_lambda``.

    ``vtpv`` (v̂ᵀ P v̂ of the whole adjustment) and ``dof`` (its redundancy r), together with ``residuals``, add
    ``f_test``: the Studentized F statistic for unknown σ0 (module docstring), only when ``r − q_eff ≥ 1``.
    """
    idx = [int(i) for i in rows]
    q = len(idx)
    P = np.asarray(P, dtype=float)
    Qv = np.asarray(Qv, dtype=float)
    sub = np.ix_(idx, idx)
    Pbb = P[sub]
    PQvP = P @ Qv @ P
    M = PQvP[sub]
    M = 0.5 * (M + M.T)
    Pbb = 0.5 * (Pbb + Pbb.T)
    out: Dict[str, Any] = {"q": q, "alpha": float(alpha), "power": float(power), "unit": unit}
    if q < 2:
        out["q_eff"] = q
        return out
    # generalized eigenproblem M u = ρ Pbb u  →  ρ in [0,1] is the redundancy along that (whitened) direction
    w, V = np.linalg.eigh(Pbb)
    if np.min(w) <= 0.0:
        raise ValueError("基线观测权阵不正定")
    Wm = V @ np.diag(1.0 / np.sqrt(w)) @ V.T  # Pbb^{-1/2}
    rho, U = np.linalg.eigh(Wm @ M @ Wm)
    rho = np.clip(rho, 0.0, None)
    ok = rho > DIRECTION_EPS
    q_eff = int(np.sum(ok))
    out["q_eff"] = q_eff
    out["redundancy_eigenvalues"] = [float(v) for v in rho[::-1]]
    out["undetectable_directions"] = q - q_eff
    if q_eff == 0:
        out.update(critical_value=None, lambda0=None, mdb_min=None, mdb_max=None, mdb_axes=[None] * q,
                   statistic=None, flagged=False, undetectable=True)
        return out
    crit = chi2_critical_value(q_eff, alpha)
    lam = joint_noncentrality(q_eff, alpha, power)
    out["critical_value"] = crit
    out["lambda0"] = lam
    out["undetectable"] = q_eff < q
    if lambda0_equal is not None:
        try:
            out["alpha_q_equal_lambda"] = equal_lambda_alpha(q_eff, float(lambda0_equal), power)
        except ValueError:
            out["alpha_q_equal_lambda"] = None
    # MDB(d) = sqrt(λ0 / dᵀ M d), d unit in the observation space (metres): eigen-directions of M itself
    mw, MV = np.linalg.eigh(M)
    mw = np.clip(mw, 0.0, None)
    mmax = float(mw[-1])
    out["mdb_min"] = float(sqrt(lam / mmax) * scale) if mmax > 0.0 else None
    if q_eff == q:
        out["mdb_max"] = float(sqrt(lam / float(mw[0])) * scale)
        out["weakest_direction"] = [float(v) for v in MV[:, 0]]
    else:
        out["mdb_max"] = None  # infinite along an unobservable direction
        out["weakest_direction"] = None
    axes = []
    for j in range(q):
        mjj = float(M[j, j])
        axes.append(float(sqrt(lam / mjj) * scale) if mjj > 0.0 and q_eff == q else None)
    out["mdb_axes"] = axes
    if residuals is not None:
        v = np.asarray(residuals, dtype=float).reshape(-1)
        u = (P @ v)[idx]
        # T_q = uᵀ M⁺ u on the observable subspace (M⁻¹ when q_eff = q)
        if q_eff == q:
            Minv = MV @ np.diag(1.0 / mw) @ MV.T
        else:
            # pseudo-inverse over the q_eff observable directions of the whitened problem
            Uk = U[:, ok]
            Minv = Wm @ Uk @ np.diag(1.0 / rho[ok]) @ Uk.T @ Wm
        stat = float(u @ Minv @ u)
        from scipy.stats import chi2

        out["statistic"] = stat
        out["p_value"] = float(chi2.sf(stat, q_eff))
        out["flagged"] = bool(stat > crit)
        out["statistic_over_critical"] = float(stat / crit) if crit > 0 else None
        if vtpv is not None and dof is not None:
            out["f_test"] = studentized_f_test(stat, q_eff, float(vtpv), int(dof), alpha)
    return out


__all__ = [
    "DIRECTION_EPS",
    "chi2_critical_value",
    "joint_noncentrality",
    "joint_power",
    "equal_lambda_alpha",
    "joint_group_test",
    "studentized_f_test",
]
