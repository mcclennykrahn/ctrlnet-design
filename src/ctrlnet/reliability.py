"""可靠性指标：多余观测分量、内部/外部可靠性、w 检验。"""

from __future__ import annotations

from dataclasses import dataclass, field
from math import isfinite, sqrt
from statistics import NormalDist
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

import numpy as np

from .adjustment import AdjustmentResult
from .design import ObservationBlock
from .model import Distance, Direction, Angle, GnssBaseline2D, Network, Scenario, point_name


def noncentrality(alpha: float = 0.05, power: float = 0.80) -> float:
    """λ0 = (z_{1-α/2} + z_{power})²。

    α 为双侧显著性水平，power 为检验功效。α=0.05、power=0.80 时约 7.849。
    """
    alpha = float(alpha)
    power = float(power)
    if not (0.0 < alpha < 1.0):
        raise ValueError("alpha 必须满足 0 < alpha < 1")
    if not (0.0 < power < 1.0):
        raise ValueError("power 必须满足 0 < power < 1")
    nd = NormalDist()
    z_alpha = nd.inv_cdf(1.0 - alpha / 2.0)
    z_power = nd.inv_cdf(power)
    return (z_alpha + z_power) ** 2


# 设计回归采用惯用的三位小数 λ0=7.849（α=0.05，power=0.80）；
# noncentrality() 仍按 NormalDist 精确计算，供自定义显著性/功效使用。
LAMBDA0_DEFAULT = round(noncentrality(0.05, 0.80), 3)

# Baarda (1968) data-snooping convention used for measured-adjustment MDB:
# two-sided α0 = 0.001, power β0 complementary = 0.80 (type-II error 0.20).
# The conventional rounded figures are δ0 = 4.13 and λ0 = δ0² = 17.075.
# delta0() / noncentrality() return the exact NormalDist values (~4.13215 / 17.0747).
BAARDA_ALPHA0 = 0.001
BAARDA_POWER = 0.80
BAARDA_DELTA0_PUBLISHED = 4.13
BAARDA_LAMBDA0_PUBLISHED = 17.075



def validate_reliability_levels(alpha: float, power: float) -> Tuple[float, float]:
    """Check measured-path reliability α0 (two-sided) and power; return the pair as floats.

    Bounds: ``0 < α0 < 0.5``, ``0.5 ≤ power < 1``. These already guarantee δ0 = z_{1-α/2}+z_{power} > 0.
    Raises ``ValueError`` with a Chinese message. The design-stage default (0.05, 0.80) is inside the range
    but is not applied here — design keeps its own λ0 = 7.849 and is not configured by this helper.
    """
    try:
        a, p = float(alpha), float(power)
    except (TypeError, ValueError) as exc:
        raise ValueError("可靠性 α0 与功效必须是数字") from exc
    if not isfinite(a) or not isfinite(p):
        raise ValueError("可靠性 α0 与功效必须是有限值")
    if not (0.0 < a < 0.5):
        raise ValueError("可靠性 α0 必须在 (0, 0.5) 内（双侧）")
    if not (0.5 <= p < 1.0):
        raise ValueError("可靠性功效必须在 [0.5, 1) 内")
    return a, p


def measured_reliability_levels(alpha: Optional[float] = None, power: Optional[float] = None
                                ) -> Tuple[float, float]:
    """Baarda 1968 defaults (α0=0.001, power=0.80) unless the caller passes a value; then validate."""
    a = BAARDA_ALPHA0 if alpha is None else alpha
    p = BAARDA_POWER if power is None else power
    return validate_reliability_levels(a, p)


def reliability_cache_fields(alpha: Optional[float] = None, power: Optional[float] = None
                             ) -> Dict[str, float]:
    """Cache-key extras: only non-default α0 / power are stored, so historical default results stay valid."""
    a, p = measured_reliability_levels(alpha, power)
    extra: Dict[str, float] = {}
    if abs(a - BAARDA_ALPHA0) > 1e-15:
        extra["reliability_alpha"] = a
    if abs(p - BAARDA_POWER) > 1e-15:
        extra["reliability_power"] = p
    return extra

def delta0(alpha: float = BAARDA_ALPHA0, power: float = BAARDA_POWER) -> float:
    """Baarda's non-centrality shift δ0 = z_{1-α/2} + z_{power}; λ0 = δ0².

    Default arguments are the Baarda 1968 pair (α0=0.001, power=0.80), for which
    the usual rounded table values are δ0 = 4.13 and λ0 = 17.075.
    """
    return float(sqrt(noncentrality(alpha, power)))


def resolve_noncentrality(alpha: float, power: float, lambda0_value: Optional[float] = None
                          ) -> Tuple[float, float, float, float]:
    """Return ``(alpha, power, delta0, lambda0)``.

    The design default (α=0.05, power=0.80) keeps ``LAMBDA0_DEFAULT`` = 7.849 so existing
    design numbers do not move. Any other pair, or an explicit ``lambda0_value``, uses the
    exact formula (or ``sqrt(lambda0_value)`` for δ0).
    """
    a, p = float(alpha), float(power)
    if lambda0_value is not None:
        lam = float(lambda0_value)
        if not isfinite(lam) or lam <= 0.0:
            raise ValueError("lambda0 必须为正的有限值")
        return a, p, float(sqrt(lam)), lam
    if abs(a - 0.05) < 1e-15 and abs(p - 0.80) < 1e-15:
        return a, p, float(sqrt(LAMBDA0_DEFAULT)), float(LAMBDA0_DEFAULT)
    lam = noncentrality(a, p)
    return a, p, float(sqrt(lam)), float(lam)


@dataclass
class ReliabilityRecord:
    """单条观测的可靠性结果。

    r_i 为多余观测分量；GNSS 基线的 ``r_i=sum(r_components)``。
    mdb 在内部单位中保存（距离/基线为米，方向/角度为弧度），
    ``mdb_display`` 按观测类型转成 mm 或角秒。
    """

    label: str
    kind: str
    sigma: float
    r_i: float
    r_components: np.ndarray
    mdb: float
    mdb_components: np.ndarray
    mdb_unit: str
    external_max: float
    external_max_norm: float
    external_point: Optional[str]
    external_by_point: Dict[str, np.ndarray]
    external_dx: np.ndarray
    undetectable: bool = False
    observation: Any = None
    rows: Tuple[int, ...] = ()

    @property
    def r(self) -> float:
        return self.r_i

    @property
    def mdb_mm(self) -> Optional[float]:
        if self.undetectable or not isfinite(self.mdb):
            return float("inf")
        return self.mdb * 1000.0

    @property
    def mdb_display(self) -> float:
        if self.mdb_unit == "mm":
            return self.mdb * 1000.0
        if self.mdb_unit == "arcsec":
            return self.mdb * (180.0 * 3600.0 / np.pi)
        return self.mdb

    @property
    def external_max_mm(self) -> float:
        return self.external_max * 1000.0

    @property
    def external_max_component_mm(self) -> float:
        return self.external_max * 1000.0

    @property
    def external_max_norm_mm(self) -> float:
        return self.external_max_norm * 1000.0

    @property
    def mdb_sigma_ratio(self) -> float:
        """MDB_i / σ_i，即内部可靠性倍数。"""
        return self.mdb / self.sigma if self.sigma > 0.0 else float("inf")


@dataclass
class ReliabilityResult:
    result: AdjustmentResult
    records: List[ReliabilityRecord]
    lambda0_value: float
    alpha: float
    power: float
    trace_r: float
    expected_redundancy: int
    include_constraints: bool = False
    Qv: Optional[np.ndarray] = None
    R: Optional[np.ndarray] = None

    @property
    def rows(self) -> List[ReliabilityRecord]:
        return self.records

    @property
    def by_label(self) -> Dict[str, ReliabilityRecord]:
        return {row.label: row for row in self.records}

    @property
    def redundancy(self) -> int:
        return self.expected_redundancy

    @property
    def sum_r(self) -> float:
        return sum((row.r_i for row in self.records), 0.0)

    @property
    def min_r(self) -> float:
        return min((row.r_i for row in self.records), default=float("inf"))

    @property
    def max_mdb(self) -> float:
        return max((row.mdb for row in self.records), default=0.0)

    def __getitem__(self, label: str) -> ReliabilityRecord:
        return self.by_label[label]


JOINT_KINDS = ("gnss", "gnss3d")
JOINT_REFERENCE = ("Teunissen, Network quality control, 2nd ed., TU Delft OPEN 2024, doi:10.59490/tb.100, "
                   "eq. 3.51–3.53, 3.58–3.59, 3.65; Baarda 1968 (Publ. on Geodesy N.S. 2(5))")


def _display_unit(kind: str) -> str:
    if kind in ("distance", "gnss", "gnss3d", "constraint", "leveling", "height", "trig_height"):
        return "mm"
    if kind in ("angle", "direction", "azimuth"):
        return "arcsec"
    return "m"


def _group_sigma(block: ObservationBlock, Ql: np.ndarray) -> float:
    if block.row_count == 1:
        return float(sqrt(max(float(Ql[block.row_start, block.row_start]), 0.0)))
    return float(sqrt(max(float(np.trace(Ql[block.row_slice, block.row_slice])) / block.row_count, 0.0)))


def _external_by_point(
    result: AdjustmentResult, dx: np.ndarray
) -> Tuple[Dict[str, np.ndarray], float, float, Optional[str]]:
    by_point: Dict[str, np.ndarray] = {}
    best_norm = 0.0
    best_comp = 0.0
    best_name: Optional[str] = None
    for name, columns in result.index.point_columns.items():
        cols = tuple(int(c) for c in columns)
        vec = np.asarray([dx[c] for c in cols], dtype=float)
        by_point[name] = vec
        norm = float(np.linalg.norm(vec))
        comp = float(np.max(np.abs(vec))) if vec.size else 0.0
        if norm > best_norm:
            best_norm = norm
            best_name = name
        if comp > best_comp:
            best_comp = comp
    return by_point, best_norm, best_comp, best_name


def analyze_reliability(
    result: Any,
    alpha: float = 0.05,
    power: float = 0.80,
    *,
    lambda0_value: Optional[float] = None,
    include_constraints: bool = False,
) -> ReliabilityResult:
    """计算 r_i、MDB 与外部可靠性。

    对独立观测，``r_i = 1 - h_ii``（h 为白化设计矩阵的帽子矩阵对角元）；
    对 GNSS 2x2 基线，``r_i`` 取块内对角元之和。默认 α=0.05、power=0.80
    使用 λ0=7.849；其它 α/power 或显式 lambda0_value 时按公式计算。
    """
    if isinstance(result, Scenario):
        result = result.solve()
    elif isinstance(result, Network):
        from .adjustment import solve

        result = solve(result)
    required = ("Ql", "A", "Cx", "redundancy", "n_params", "design", "index")
    if not isinstance(result, AdjustmentResult) and not all(
        hasattr(result, name) for name in required
    ):
        raise TypeError("需要 AdjustmentResult、Scenario、Network 或兼容的平差结果")

    alpha, power, d0, lam = resolve_noncentrality(alpha, power, lambda0_value)

    Ql = np.asarray(result.Ql, dtype=float)
    A = np.asarray(result.A, dtype=float)
    Cx = np.asarray(result.Cx, dtype=float)
    if Ql.shape[0] == 0:
        qv = np.zeros((0, 0), dtype=float)
        return ReliabilityResult(
            result, [], lam, alpha, power, 0.0, result.redundancy, False, qv, qv
        )

    Ql_inv = np.linalg.inv(Ql)
    Qv = Ql - A @ Cx @ A.T
    Qv = 0.5 * (Qv + Qv.T)
    R = Qv @ Ql_inv
    r_diag = np.diag(R)
    K = Ql_inv @ Qv @ Ql_inv
    K = 0.5 * (K + K.T)
    k_diag = np.diag(K)

    # 每个观测共用同一参数影响矩阵，避免循环内重复矩阵乘法。
    influence = Cx @ A.T @ Ql_inv
    records: List[ReliabilityRecord] = []
    source_blocks = (
        result.design.blocks if include_constraints else result.design.observation_blocks
    )
    for block in source_blocks:
        rows = block.rows
        r_comp = np.array([r_diag[i] for i in rows], dtype=float)
        r_i = float(np.sum(r_comp))
        mdb_comp = np.empty(len(rows), dtype=float)
        undetectable = False
        for j, i in enumerate(rows):
            kk = float(k_diag[i])
            if not isfinite(kk) or kk <= 1e-30 or float(r_comp[j]) <= 1e-12:
                mdb_comp[j] = float("inf")
                undetectable = True
            else:
                mdb_comp[j] = sqrt(lam / kk)
        mdb = float(np.max(mdb_comp))

        # 外部可靠性：单条粗差未检出时对参数的影响。
        best_norm = 0.0
        best_comp = 0.0
        best_name: Optional[str] = None
        best_dx = np.zeros(result.n_params, dtype=float)
        best_by_point: Dict[str, np.ndarray] = {}
        for j, i in enumerate(rows):
            if not isfinite(mdb_comp[j]):
                continue
            dx = influence[:, i] * mdb_comp[j]
            by_point, norm, comp, name = _external_by_point(result, dx)
            if norm > best_norm:
                best_norm = norm
                best_comp = comp
                best_name = name
                best_dx = dx
                best_by_point = by_point
            elif norm == best_norm and comp > best_comp:
                best_comp = comp
                best_name = name
                best_dx = dx
                best_by_point = by_point

        records.append(
            ReliabilityRecord(
                label=block.label,
                kind=block.kind,
                sigma=_group_sigma(block, Ql),
                r_i=r_i,
                r_components=r_comp,
                mdb=mdb,
                mdb_components=mdb_comp,
                mdb_unit=_display_unit(block.kind),
                external_max=best_comp,
                external_max_norm=best_norm,
                external_point=best_name,
                external_by_point=best_by_point,
                external_dx=best_dx,
                undetectable=undetectable,
                observation=block.observation,
                rows=tuple(rows),
            )
        )

    trace_r = float(np.trace(R))
    return ReliabilityResult(
        result=result,
        records=records,
        lambda0_value=lam,
        alpha=float(alpha),
        power=float(power),
        trace_r=trace_r,
        expected_redundancy=result.redundancy,
        include_constraints=include_constraints,
        Qv=Qv,
        R=R,
    )


def redundancy_numbers(result: Any, **kwargs: Any) -> Dict[str, float]:
    rel = analyze_reliability(result, **kwargs)
    return {row.label: row.r_i for row in rel.records}


def mdb_values(result: Any, **kwargs: Any) -> Dict[str, float]:
    rel = analyze_reliability(result, **kwargs)
    return {row.label: row.mdb for row in rel.records}


def w_test(result: Any, residuals: Sequence[float]) -> np.ndarray:
    """给定原始残差 v（长度等于设计矩阵行数），返回逐行 w 检验量。"""
    if isinstance(result, (Scenario, Network)):
        from .adjustment import solve

        result = solve(result)
    if not isinstance(result, AdjustmentResult):
        raise TypeError("需要 AdjustmentResult")
    v = np.asarray(residuals, dtype=float).reshape(-1)
    m = result.n_rows
    if v.size != m:
        raise ValueError(f"残差长度应为 {m}，收到 {v.size}")
    Ql_inv = np.linalg.inv(result.Ql)
    Qv = result.Ql - result.A @ result.Cx @ result.A.T
    Qv = 0.5 * (Qv + Qv.T)
    Kdiag = np.diag(Ql_inv @ Qv @ Ql_inv)
    u = Ql_inv @ v
    denom = np.sqrt(np.maximum(Kdiag, 0.0))
    out = np.full(m, np.inf, dtype=float)
    good = denom > 0.0
    out[good] = u[good] / denom[good]
    return out


def w_test_statistics(result: Any, residuals: Sequence[float]) -> np.ndarray:
    return w_test(result, residuals)


__all__ = [
    "LAMBDA0_DEFAULT",
    "BAARDA_ALPHA0",
    "validate_reliability_levels",
    "measured_reliability_levels",
    "reliability_cache_fields",
    "BAARDA_POWER",
    "BAARDA_DELTA0_PUBLISHED",
    "BAARDA_LAMBDA0_PUBLISHED",
    "noncentrality",
    "delta0",
    "resolve_noncentrality",
    "ReliabilityRecord",
    "ReliabilityResult",
    "analyze_reliability",
    "reliability_of_system",
    "reliability_markdown",
    "joint_markdown",
    "redundancy_numbers",
    "mdb_values",
    "w_test",
    "w_test_statistics",
]



def _mdb_unit(kind: str) -> str:
    return _display_unit(kind or "")


def _mdb_scale(kind: str) -> float:
    unit = _mdb_unit(kind)
    if unit == "mm":
        return 1000.0
    if unit == "arcsec":
        return 180.0 * 3600.0 / np.pi
    return 1.0


def _group_params(param_names: Sequence[Any]) -> Dict[str, List[int]]:
    """Map a point name to the parameter columns that belong to it (E/N/h/X/Y/Z)."""
    by: Dict[str, List[int]] = {}
    for i, raw in enumerate(param_names):
        if isinstance(raw, tuple) and len(raw) >= 2:
            key, name = str(raw[0]), str(raw[1])
            if key in ("z", "w"):  # zeta / orientation unknowns are not a station
                continue
            by.setdefault(name, []).append(i)
            continue
        text = str(raw)
        for prefix in ("E_", "N_", "h_", "H_", "X_", "Y_", "Z_"):
            if text.startswith(prefix):
                by.setdefault(text[len(prefix):], []).append(i)
                break
        else:
            by.setdefault(text, []).append(i)
    return by


def reliability_of_system(
    A: np.ndarray,
    Q: np.ndarray,
    Qx: np.ndarray,
    *,
    labels: Sequence[str],
    kinds: Optional[Sequence[str]] = None,
    owner: Optional[np.ndarray] = None,
    param_names: Optional[Sequence[Any]] = None,
    alpha: float = BAARDA_ALPHA0,
    power: float = BAARDA_POWER,
    lambda0_value: Optional[float] = None,
    residuals: Optional[Sequence[float]] = None,
    joint: bool = True,
    vtpv: Optional[float] = None,
    dof: Optional[int] = None,
    joint_groups: Optional[Mapping[str, Sequence[str]]] = None,
) -> Dict[str, Any]:
    """r_i, internal reliability (MDB) and external reliability from A, Q, Qx (σ0 = 1).

    ``joint_groups`` (``{name: [baseline labels]}``, GNSS only): sets of correlated baselines of one session. Each gets
    one q-dimensional test over all its rows (``q`` = 3 × number of baselines) in ``result["group_joint"]``; needs the
    full (cross-baseline) covariance in ``Q`` to mean anything.

    ``labels[i]`` names the observation that row i belongs to. Rows with ``owner[i] < 0``
    (datum pseudo-observations) are skipped. A multi-row observation (a 3-D GNSS baseline)
    is reported once: ``r_i`` is the weakest component, ``mdb`` the largest MDB, with the
    per-component arrays alongside — the same convention as the hybrid / GNSS design output.

    External reliability is the effect of an undetected blunder of size MDB on the
    parameters, ``dx = Qx Aᵀ P e_i · MDB``; the largest point displacement (Euclidean
    norm of that point's coordinates) and the point name are stored.

    Default α/β are the Baarda 1968 pair (0.001 / 0.80). Pass α=0.05, power=0.80 to
    reproduce the design-stage λ0 = 7.849.

    A GNSS baseline (``kind`` ``gnss`` / ``gnss3d``, two or three rows) additionally gets ``item["joint"]``: the
    q-dimensional whole-baseline test and MDB of :mod:`ctrlnet.joint_test` (χ²(q, α) critical value, numerically
    solved λ0(q, α, γ), MDB along the weakest/strongest direction and along each axis; the statistic ``T_q`` and the
    flag when ``residuals`` (observed − adjusted, one per row of A) are given; with ``vtpv`` = v̂ᵀPv̂ and ``dof`` too, the F statistic
    for unknown σ0, ``joint["f_test"]``).  The component r_i / MDB above are
    unchanged.  ``joint=False`` switches it off.
    """
    A = np.asarray(A, dtype=float)
    Q = np.asarray(Q, dtype=float)
    Qx = np.asarray(Qx, dtype=float)
    n = A.shape[0]
    alpha, power, d0, lam = resolve_noncentrality(alpha, power, lambda0_value)
    if n == 0:
        return {"alpha": alpha, "power": power, "delta0": d0, "lambda0": lam,
                "trace_r": 0.0, "min_r_i": None, "max_mdb": None, "max_mdb_unit": None,
                "max_external_mm": None, "observations": []}
    if owner is None:
        owner = np.arange(n)
    else:
        owner = np.asarray(owner, dtype=int)
    kind_row = list(kinds) if kinds is not None else ["unknown"] * n
    if len(kind_row) != n or len(labels) != n:
        raise ValueError("labels / kinds 必须与 A 的行数一致")
    try:
        P = np.linalg.inv(Q)
    except np.linalg.LinAlgError as exc:
        raise ValueError("观测协方差不可逆，无法计算可靠性") from exc
    Qv = Q - A @ Qx @ A.T
    Qv = 0.5 * (Qv + Qv.T)
    red = np.clip(np.diag(Qv @ P), 0.0, 1.0)
    pqp = np.clip(np.diag(P @ Qv @ P), 0.0, None)
    influence = Qx @ A.T @ P
    groups: Dict[str, List[int]] = {}
    order: List[str] = []
    for i in range(n):
        if owner[i] < 0:
            continue
        lab = str(labels[i])
        if lab not in groups:
            groups[lab] = []
            order.append(lab)
        groups[lab].append(i)
    points = _group_params(param_names or [])
    rows_out: List[Dict[str, Any]] = []
    for lab in order:
        idx = groups[lab]
        kind = kind_row[idx[0]]
        scale = _mdb_scale(kind)
        unit = _mdb_unit(kind)
        r_comp = [float(red[i]) for i in idx]
        mdb_nat = []
        detectable = []
        for i in idx:
            if red[i] <= 1e-12 or pqp[i] <= 0.0 or not isfinite(pqp[i]):
                mdb_nat.append(float("inf"))
                detectable.append(False)
            else:
                mdb_nat.append(float(d0 / sqrt(pqp[i])))
                detectable.append(True)
        mdb_disp = [float(v * scale) if isfinite(v) else None for v in mdb_nat]
        finite = [v for v in mdb_disp if v is not None]
        best_norm = 0.0
        best_comp = 0.0
        best_name: Optional[str] = None
        best_dx = None
        for i, mdb, ok in zip(idx, mdb_nat, detectable):
            if not ok:
                continue
            dx = influence[:, i] * mdb
            if not points:
                norm = float(np.linalg.norm(dx))
                comp = float(np.max(np.abs(dx))) if dx.size else 0.0
                name = None
            else:
                norm = 0.0
                comp = 0.0
                name = None
                for pname, cols in points.items():
                    vec = np.asarray([dx[c] for c in cols], dtype=float)
                    nrm = float(np.linalg.norm(vec))
                    cmp = float(np.max(np.abs(vec))) if vec.size else 0.0
                    if nrm > norm:
                        norm, name = nrm, pname
                    if cmp > comp:
                        comp = cmp
            if norm > best_norm or (norm == best_norm and comp > best_comp):
                best_norm, best_comp, best_name, best_dx = norm, comp, name, dx
        item: Dict[str, Any] = {
            "id": lab, "kind": kind,
            "r_i": float(min(r_comp)) if r_comp else None,
            "r_components": r_comp,
            "mdb": None if not finite else float(max(finite)),
            "mdb_components": mdb_disp,
            "mdb_unit": unit,
            "undetectable": not all(detectable),
            "external_max_mm": None if best_dx is None else float(best_comp * 1000.0),
            "external_max_norm_mm": None if best_dx is None else float(best_norm * 1000.0),
            "external_point": best_name,
        }
        if joint and len(idx) > 1 and kind in JOINT_KINDS:
            from .joint_test import joint_group_test

            res_vec = None if residuals is None else np.asarray(residuals, dtype=float).reshape(-1)
            if res_vec is not None and res_vec.size != n:
                raise ValueError(f"残差长度应为 {n}，收到 {res_vec.size}")
            item["joint"] = joint_group_test(P, Qv, idx, alpha=alpha, power=power, residuals=res_vec,
                                             scale=scale, unit=unit, lambda0_equal=lam, vtpv=vtpv, dof=dof)
        rows_out.append(item)
    group_out: List[Dict[str, Any]] = []
    if joint_groups and joint:
        from .joint_test import joint_group_test

        res_vec = None if residuals is None else np.asarray(residuals, dtype=float).reshape(-1)
        for gname, labs in joint_groups.items():
            labs = [str(x) for x in labs if str(x) in groups]
            if len(labs) < 2:
                continue
            idx = [i for lab in labs for i in groups[lab]]
            kind0 = kind_row[idx[0]]
            jt = joint_group_test(P, Qv, idx, alpha=alpha, power=power, residuals=res_vec,
                                  scale=_mdb_scale(kind0), unit=_mdb_unit(kind0), lambda0_equal=lam, vtpv=vtpv, dof=dof)
            jt.update(id=str(gname), baselines=labs)
            group_out.append(jt)
    mdb_vals = [r["mdb"] for r in rows_out if r["mdb"] is not None]
    ext_vals = [r["external_max_norm_mm"] for r in rows_out if r["external_max_norm_mm"] is not None]
    r_vals = [r["r_i"] for r in rows_out if r["r_i"] is not None]
    real = [i for i in range(n) if owner[i] >= 0]
    joint_items = [r for r in rows_out if r.get("joint") and r["joint"].get("critical_value") is not None]
    joint_summary = None
    if joint_items:
        jm = [r["joint"]["mdb_max"] for r in joint_items if r["joint"].get("mdb_max") is not None]
        joint_summary = {
            "n_tested": len(joint_items), "alpha": alpha, "power": power,
            "flagged": [r["id"] for r in joint_items if r["joint"].get("flagged")],
            "f_flagged": [r["id"] for r in joint_items if (r["joint"].get("f_test") or {}).get("flagged")],
            "has_f_test": any(r["joint"].get("f_test") for r in joint_items),
            "has_statistic": any(r["joint"].get("statistic") is not None for r in joint_items),
            "max_mdb": (max(jm) if jm else None), "max_mdb_unit": joint_items[0]["joint"].get("unit"),
            "reference": JOINT_REFERENCE,
        }
    extra_joint = {"joint_summary": joint_summary} if joint_summary else {}
    if group_out:
        extra_joint["group_joint"] = group_out
    return {
        **extra_joint,
        "alpha": alpha, "power": power, "delta0": d0, "lambda0": lam,
        "convention": ("baarda-1968" if abs(alpha - BAARDA_ALPHA0) < 1e-15 and abs(power - BAARDA_POWER) < 1e-15
                       else "design-0.05" if abs(alpha - 0.05) < 1e-15 and abs(power - 0.80) < 1e-15
                       else "custom"),
        "trace_r": float(sum(red[i] for i in real)),
        "min_r_i": (min(r_vals) if r_vals else None),
        "max_mdb": (max(mdb_vals) if mdb_vals else None),
        "max_mdb_unit": (rows_out[int(np.argmax([r["mdb"] if r["mdb"] is not None else -1 for r in rows_out]))]["mdb_unit"]
                         if mdb_vals else None),
        "max_external_mm": (max(ext_vals) if ext_vals else None),
        "observations": rows_out,
    }


def merge_reliability(observations: Sequence[Mapping[str, Any]], block: Mapping[str, Any],
                      id_key: str = "id") -> None:
    """Copy r_i / MDB / external fields from ``block`` onto matching observation dicts (in place)."""
    by = {str(r["id"]): r for r in block.get("observations") or []}
    for o in observations:
        rec = by.get(str(o.get(id_key)))
        if not rec:
            continue
        o["r_i"] = rec["r_i"]
        o["mdb"] = rec["mdb"]
        o["mdb_unit"] = rec["mdb_unit"]
        if rec.get("joint"):
            o["joint"] = rec["joint"]
            if rec["joint"].get("statistic") is not None:
                o["joint_statistic"] = rec["joint"]["statistic"]
                o["joint_flagged"] = bool(rec["joint"].get("flagged"))
            if rec["joint"].get("f_test"):
                o["joint_f_statistic"] = rec["joint"]["f_test"]["statistic"]
                o["joint_f_flagged"] = bool(rec["joint"]["f_test"]["flagged"])
        if len(rec.get("r_components") or []) > 1:
            o["r_components"] = list(rec["r_components"])
            o["mdb_components"] = list(rec["mdb_components"])
        o["external_max_mm"] = rec["external_max_mm"]
        o["external_max_norm_mm"] = rec["external_max_norm_mm"]
        o["external_point"] = rec["external_point"]

def reliability_markdown(block: Mapping[str, Any], heading: str = "##") -> List[str]:
    """Markdown section for a :func:`reliability_of_system` (or compatible) block."""
    def f(v: Any, d: int = 3) -> str:
        try:
            x = float(v)
        except (TypeError, ValueError):
            return "—"
        return f"{x:.{d}f}" if isfinite(x) else "—"

    alpha, power = block.get("alpha"), block.get("power")
    d0, lam = block.get("delta0"), block.get("lambda0")
    conv = block.get("convention")
    note = ""
    if conv == "baarda-1968":
        note = f"（Baarda 1968 常用圆整值 δ0={BAARDA_DELTA0_PUBLISHED}、λ0={BAARDA_LAMBDA0_PUBLISHED}）"
    elif conv == "design-0.05":
        note = "（与设计阶段默认相同：α=0.05、功效 0.80，λ0=7.849）"
    elif conv == "custom":
        note = "（用户设定的 α0 / 功效，不是 Baarda 或设计阶段默认）"
    lines = [f"{heading} 可靠性（r_i / MDB / 外部）", "",
             f"- 双侧 α0={f(alpha, 4)}，检验功效 {f(power, 2)}；δ0={f(d0, 3)}，λ0={f(lam, 3)}{note}",
             f"- min r_i={f(block.get('min_r_i'), 4)}；最大 MDB="
             f"{f(block.get('max_mdb'), 2)}"
             + (f" {block['max_mdb_unit']}" if block.get("max_mdb_unit") else "")
             + f"；外部可靠性最大点位影响 {f(block.get('max_external_mm'), 2)} mm",
             "",
             "| 观测 | 类型 | r_i | MDB | 外部最大影响/mm | 影响点 |",
             "|---|---|---:|---:|---:|---|"]
    for o in block.get("observations") or []:
        unit = o.get("mdb_unit") or ""
        if o.get("mdb_components") and len(o["mdb_components"]) > 1:
            rtxt = "/".join(f(v, 3) for v in o["r_components"])
            mtxt = "/".join("—" if v is None else f(v, 1) for v in o["mdb_components"]) + (f" {unit}" if unit else "")
        else:
            rtxt = f(o.get("r_i"), 3)
            mtxt = "—" if o.get("mdb") is None else f"{f(o.get('mdb'), 2)} {unit}".strip()
        ext = f(o.get("external_max_norm_mm") if o.get("external_max_norm_mm") is not None else o.get("external_max_mm"), 2)
        lines.append(f"| {o.get('id')} | {o.get('kind') or ''} | {rtxt} | {mtxt} | {ext} | {o.get('external_point') or '—'} |")
    lines += _joint_markdown(block, heading, f)
    return lines


def _joint_markdown(block: Mapping[str, Any], heading: str, f: Any) -> List[str]:
    """Whole-baseline q-dimensional test table (only when the block carries ``joint`` results)."""
    rows = [o for o in block.get("observations") or [] if (o.get("joint") or {}).get("critical_value") is not None]
    if not rows:
        return []
    summ = block.get("joint_summary") or {}
    a = block.get("alpha")
    lines = ["", f"{heading}# 整条基线联合检验（q 维）", "",
             f"- 备择假设为整条基线粗差 E{{y}}=Ax+C∇（q=基线分量数）；统计量 T_q=êᵀQy⁻¹C[CᵀQy⁻¹QêQy⁻¹C]⁻¹CᵀQy⁻¹ê ~ χ²(q,0)，"
             f"取 α={f(a, 4)}、功效 {f(block.get('power'), 2)}，非中心参数 λ0(q,α,γ) 由非中心 χ² 数值求解；"
             "MDB(d)=√(λ0/dᵀCᵀQy⁻¹QêQy⁻¹Cd)，d 为单位方向，列出最强/最弱方向（分量指标见上表，未改动）。",
             f"- 来源：{summ.get('reference') or JOINT_REFERENCE}",
             "",
             ]
    has_f = bool(summ.get("has_f_test"))
    has_stat = any((o["joint"].get("statistic") is not None) for o in rows)
    if not has_stat:
        lines.insert(-1, "- 设计阶段没有观测值，只给 χ²(q,α) 临界值、λ0 和 MDB；T_q 统计量与 F 检验需要观测值。")
    if has_f:
        lines.insert(-1, "- σ0 未知时的 F 检验（Kok 1984，NOAA Tech. Rep. NOS NGS 30 式 24 / 34）："
                         "F=[T_q/q]/[(v̂ᵀPv̂−T_q)/(r−q)] ~ F(q, r−q)，与 σ0 无关；该检验没有可用的 MDB 理论（Kok），上面的 MDB 仍按 σ0 已知给出。")
    head = "| 基线 | q | χ²临界值 | λ0 | 同 λ0 的 α_q | T_q | 判定 | MDB 最强方向 | MDB 最弱方向 |"
    sep = "|---|---:|---:|---:|---:|---:|---|---:|---:|"
    if has_f:
        head += " F | F 临界值 | F 判定 |"
        sep += "---:|---:|---|"
    lines += [head, sep]
    for o in rows:
        j = o["joint"]
        unit = j.get("unit") or ""
        if j.get("statistic") is None:
            verdict = "—"
        else:
            verdict = "超限" if j.get("flagged") else "通过"
        weak = "∞" if j.get("mdb_max") is None else f"{f(j['mdb_max'], 2)} {unit}"
        row = (f"| {o.get('id')} | {j.get('q_eff')} | {f(j.get('critical_value'), 3)} | {f(j.get('lambda0'), 3)} | "
               f"{f(j.get('alpha_q_equal_lambda'), 4)} | {f(j.get('statistic'), 3)} | {verdict} | "
               f"{f(j.get('mdb_min'), 2)} {unit} | {weak} |")
        if has_f:
            ft = j.get("f_test")
            row += (" — | — | — |" if not ft else
                    f" {f(ft['statistic'], 3)} | {f(ft['critical_value'], 3)} | {'超限' if ft['flagged'] else '通过'} |")
        lines.append(row)
    groups = block.get("group_joint") or []
    if groups:
        lines += ["", f"{heading}# 同一时段相关基线的联合检验（q = 3×基线数）", "",
                  "- 含跨基线协方差（`cross_cov`）：同一时段共用接收机的基线按全协方差平差；下表对整个时段的全部基线分量做一个 q 维检验。"
                  "T_q 与 F 的定义同上；MDB 为该时段内最强 / 最弱方向的整体偏差范数。", "",
                  "| 时段 | 基线 | q | χ²临界值 | λ0 | T_q | 判定 | MDB 最强方向 | MDB 最弱方向 |",
                  "|---|---|---:|---:|---:|---:|---|---:|---:|"]
        for g in groups:
            unit = g.get("unit") or ""
            verdict = "—" if g.get("statistic") is None else ("超限" if g.get("flagged") else "通过")
            weak = "∞" if g.get("mdb_max") is None else f"{f(g['mdb_max'], 2)} {unit}"
            lines.append(f"| {g['id']} | {', '.join(g['baselines'])} | {g.get('q_eff')} | {f(g.get('critical_value'), 3)} | "
                         f"{f(g.get('lambda0'), 3)} | {f(g.get('statistic'), 3)} | {verdict} | "
                         f"{f(g.get('mdb_min'), 2)} {unit} | {weak} |")
    return lines


def joint_markdown(block: Mapping[str, Any], heading: str = "##") -> List[str]:
    """Public wrapper: the whole-baseline q-dimensional test table of a reliability block (empty if none)."""
    def f(v: Any, d: int = 3) -> str:
        try:
            x = float(v)
        except (TypeError, ValueError):
            return "—"
        return f"{x:.{d}f}" if isfinite(x) else "—"

    return _joint_markdown(block, heading, f)

# 常用别名
analyze = analyze_reliability
reliability = analyze_reliability

lambda0 = noncentrality
