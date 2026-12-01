"""三维七参数 Helmert 小角相似变换。

参数顺序为 TX, TY, TZ（米）, RX, RY, RZ（弧度）, s（ppm）。采用
右手系主动旋转（position-vector）约定：y = t + (1+s*1e-6)x + r×x。
这是同时忽略角度平方及尺度与角度乘积的一阶近似，不是有限角旋转。
坐标以米表示；逆变换精确求解上述线性模型，不以参数取负近似。
"""

from __future__ import annotations

from typing import NamedTuple

import numpy as np


class HelmertResult(NamedTuple):
    """参数、参数协方差、dst−forward(src) 残差及单位权方差。"""

    params: np.ndarray
    covariance: np.ndarray
    residuals: np.ndarray
    sigma0_sq: float


def _points(points):
    values = np.asarray(points, dtype=float)
    if values.ndim != 2 or values.shape[1] != 3 or not np.all(np.isfinite(values)):
        raise ValueError("坐标必须是有限的 (n, 3) 数组")
    return values


def _transform(params):
    p = np.asarray(params, dtype=float)
    if p.shape != (7,) or not np.all(np.isfinite(p)):
        raise ValueError("params 必须是长度 7 的有限参数向量")
    rx, ry, rz = p[3:6]
    matrix = np.array([[0, -rz, ry], [rz, 0, -rx], [-ry, rx, 0]], dtype=float)
    matrix += (1.0 + p[6] * 1e-6) * np.eye(3)
    return p[:3], matrix


def forward(points, params):
    """将 (n,3) 米制坐标正向变换；参数单位及小角约定见模块说明。"""
    translation, matrix = _transform(params)
    return _points(points) @ matrix.T + translation


def inverse(points, params):
    """将 (n,3) 米制坐标逆变换，精确求逆小角模型的矩阵。"""
    translation, matrix = _transform(params)
    try:
        return np.linalg.solve(matrix, (_points(points) - translation).T).T
    except np.linalg.LinAlgError as exc:
        raise ValueError("变换矩阵不可逆") from exc


def estimate(src, dst, weights=None):
    """以至少三个非共线公共点估计七参数（源坐标视为无误差）。

    src/dst 为 (n,3) 米制坐标。weights 为正的相对逆方差，可为每点
    (n,) 或每分量 (n,3)/(3*n,)；默认等权，不支持相关权阵。
    返回可解包的 HelmertResult，参数顺序及单位见模块说明；协方差
    顺序相同，单位为相应参数单位的乘积，计算为 σ0²(AᵀWA)⁻¹。
    残差为 dst−forward(src)，形状 (n,3)；σ0²=vᵀWv/(3*n−7)。
    点数不足、几何退化或输入无效时抛出 ValueError。
    """
    source, target = _points(src), _points(dst)
    if source.shape != target.shape:
        raise ValueError("src 与 dst 形状必须相同")
    n = len(source)
    if n < 3:
        raise ValueError("至少需要 3 个公共点")
    design = np.zeros((n, 3, 7))
    design[:, :, :3] = np.eye(3)
    x, y, z = source.T
    design[:, 0, 4], design[:, 0, 5] = z, -y
    design[:, 1, 3], design[:, 1, 5] = -z, x
    design[:, 2, 3], design[:, 2, 4] = y, -x
    design[:, :, 6] = source * 1e-6
    design = design.reshape(-1, 7)
    if weights is None:
        weight = np.ones(3 * n)
    else:
        weight = np.asarray(weights, dtype=float)
        if weight.shape == (n,):
            weight = np.repeat(weight, 3)
        elif weight.shape == (n, 3):
            weight = weight.ravel()
        if weight.shape != (3 * n,) or not np.all(np.isfinite(weight)) or np.any(weight <= 0):
            raise ValueError("weights 必须为正的有限每点或每分量权")
    whitened = design * np.sqrt(weight)[:, None]
    observations = (target - source).ravel() * np.sqrt(weight)
    # 列归一化避免米、弧度、ppm 的量级差影响秩判定与求解。
    scales = np.linalg.norm(whitened, axis=0)
    if np.any(scales == 0):
        raise ValueError("公共点几何退化")
    normalized = whitened / scales
    u, singular, vt = np.linalg.svd(normalized, full_matrices=False)
    if singular[-1] <= np.finfo(float).eps * max(normalized.shape) * singular[0]:
        raise ValueError("公共点几何退化（共线或重合）")
    params = (vt.T @ ((u.T @ observations) / singular)) / scales
    residuals = target - forward(source, params)
    sigma0_sq = float(np.dot(residuals.ravel() * weight, residuals.ravel()) / (3 * n - 7))
    factor = vt.T / singular / scales[:, None]
    covariance = sigma0_sq * (factor @ factor.T)
    return HelmertResult(params, covariance, residuals, sigma0_sq)


# ===========================================================================
# EPSG-style datum transformations (IOGP Guidance Note 7-2 §4.2)
# ===========================================================================
#
# ``Helmert`` carries parameters the way they are published: translations in metres, rotations in arc-seconds,
# scale difference dS in ppm, an explicit rotation convention (EPSG 1033 Position Vector / 1032 Coordinate Frame),
# an optional pivot point (Molodensky–Badekas, EPSG 1061 / 1034) and optional rates + reference epoch
# (time-dependent, EPSG 1053 / 1056).  ``rx = ry = rz = ds = 0`` is the 3-parameter geocentric translation
# (EPSG 1031).  The forward model is GN7-2's  V_T = M·R·(V_S − V_P) + V_P + T,  M = 1 + dS, with either the
# small-angle R (the EPSG definition) or the exact compounded rotation (X, then Y, then Z; ``exact=True``).
# Reverse: ``method="exact"`` solves the model (V_S = R⁻¹(V_T − V_P − T)/M + V_P); ``"approximate"`` is the
# EPSG convention of applying the forward formula with all parameter signs changed (round-trip error stated by
# GN7-2 as usually < 2 cm); ``"transpose"`` is PROJ's inverse V_S = Rᵀ(V_T − V_P − T)/M + V_P (identical to
# ``exact`` for the exact rotation; for the small-angle R it differs by O(r²), a few mm for 5″ rotations).

from dataclasses import dataclass, field, replace  # noqa: E402
from math import cos, radians, sin, sqrt, atan2, degrees, hypot  # noqa: E402
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple  # noqa: E402
from statistics import NormalDist  # noqa: E402
from .robust import chi2_critical, tau_critical  # noqa: E402

ARCSEC = np.pi / (180.0 * 3600.0)
CONVENTIONS = ("position_vector", "coordinate_frame")
_CONV_ALIASES = {"pv": "position_vector", "position_vector": "position_vector", "position-vector": "position_vector",
                 "1033": "position_vector", "cf": "coordinate_frame", "coordinate_frame": "coordinate_frame",
                 "coordinate-frame": "coordinate_frame", "1032": "coordinate_frame", "bursa-wolf": "coordinate_frame"}
PARAM_NAMES = ("tx", "ty", "tz", "rx", "ry", "rz", "ds")
PARAM_UNITS = ("m", "m", "m", "arcsec", "arcsec", "arcsec", "ppm")


class HelmertError(ValueError):
    """Invalid transformation parameters or common points."""


def _convention(value: Any) -> str:
    key = str(value or "position_vector").strip().lower()
    if key not in _CONV_ALIASES:
        raise HelmertError(f"未知旋转约定 {value!r}（position_vector / coordinate_frame）")
    return _CONV_ALIASES[key]


def rotation_matrix(rx: float, ry: float, rz: float, convention: str = "position_vector", *,
                    exact: bool = False) -> np.ndarray:
    """R of GN7-2 §4.2.1 for rotations in **radians** in the given convention.

    Coordinate Frame exact = R_Z·R_Y·R_X with GN7-2's frame-rotation matrices (rotations about X, then Y, then Z);
    Position Vector exact is its transpose for the same angles (r_PV = −r_CF).  Small-angle forms as GN7-2.
    """
    conv = _convention(convention)
    if exact:
        cx, sx, cy, sy, cz, sz = cos(rx), sin(rx), cos(ry), sin(ry), cos(rz), sin(rz)
        r_cf = np.array([
            [cy * cz, cx * sz + sx * sy * cz, sx * sz - cx * sy * cz],
            [-cy * sz, cx * cz - sx * sy * sz, sx * cz + cx * sy * sz],
            [sy, -sx * cy, cx * cy]])
        return r_cf if conv == "coordinate_frame" else r_cf.T
    r_pv = np.array([[1.0, -rz, ry], [rz, 1.0, -rx], [-ry, rx, 1.0]])
    return r_pv if conv == "position_vector" else r_pv.T


@dataclass(frozen=True)
class Helmert:
    tx: float = 0.0
    ty: float = 0.0
    tz: float = 0.0
    rx: float = 0.0  # arc-seconds
    ry: float = 0.0
    rz: float = 0.0
    ds: float = 0.0  # ppm
    convention: str = "position_vector"
    pivot: Optional[Tuple[float, float, float]] = None
    rates: Optional[Tuple[float, ...]] = None  # d(tx..tz) m/yr, d(rx..rz) arcsec/yr, d(ds) ppm/yr
    epoch: Optional[float] = None              # parameter reference epoch t0 (decimal year)
    name: str = ""

    def __post_init__(self) -> None:
        values = [self.tx, self.ty, self.tz, self.rx, self.ry, self.rz, self.ds]
        if not all(np.isfinite(float(v)) for v in values):
            raise HelmertError("参数必须为有限数")
        object.__setattr__(self, "convention", _convention(self.convention))
        if self.pivot is not None:
            pv = tuple(float(v) for v in self.pivot)
            if len(pv) != 3 or not all(np.isfinite(pv)):
                raise HelmertError("pivot 需为 3 个有限坐标（m）")
            object.__setattr__(self, "pivot", pv)
        if self.rates is not None:
            rt = tuple(float(v) for v in self.rates)
            if len(rt) != 7 or not all(np.isfinite(rt)):
                raise HelmertError("rates 需为 7 个有限数（m/yr、″/yr、ppm/yr）")
            if self.epoch is None:
                raise HelmertError("给出参数变化率时需给出参考历元 epoch")
            object.__setattr__(self, "rates", rt)
        if abs(self.ds) > 1e5:
            raise HelmertError("尺度差 dS 超出 ±1e5 ppm")

    # ---- construction / export ------------------------------------------------
    @property
    def values(self) -> np.ndarray:
        return np.array([self.tx, self.ty, self.tz, self.rx, self.ry, self.rz, self.ds], dtype=float)

    @classmethod
    def from_values(cls, values: Sequence[float], **kwargs: Any) -> "Helmert":
        v = [float(x) for x in values]
        if len(v) != 7:
            raise HelmertError("需要 7 个参数 tx ty tz (m) rx ry rz (″) ds (ppm)")
        return cls(*v, **kwargs)

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> "Helmert":
        """Accepts ``tx…tz`` (m), ``rx…rz`` (″; or ``rx_rad``…), ``ds``/``s``/``ds_ppm`` (ppm), ``convention``,
        ``pivot`` [x, y, z] or ``px/py/pz``, ``rates`` (7 values or ``dtx…dds`` keys) and ``epoch``."""
        if not isinstance(data, Mapping):
            raise HelmertError("参数需为对象")
        d = {str(k).lower(): v for k, v in data.items()}

        def num(*keys: str, default: float = 0.0, scale: float = 1.0) -> float:
            for k in keys:
                if d.get(k) not in (None, ""):
                    return float(d[k]) * scale
            return default
        rot = []
        for axis in ("x", "y", "z"):
            if d.get(f"r{axis}_rad") not in (None, ""):
                rot.append(float(d[f"r{axis}_rad"]) / ARCSEC)
            else:
                rot.append(num(f"r{axis}", f"r{axis}_arcsec"))
        pivot = d.get("pivot")
        if pivot is None and any(d.get(k) not in (None, "") for k in ("px", "py", "pz")):
            pivot = [num("px"), num("py"), num("pz")]
        rates = d.get("rates")
        if rates is None and any(d.get(k) not in (None, "") for k in ("dtx", "dty", "dtz", "drx", "dry", "drz", "dds")):
            rates = [num("dtx"), num("dty"), num("dtz"), num("drx"), num("dry"), num("drz"), num("dds")]
        if isinstance(rates, Mapping):
            rates = [float(rates.get(k, 0.0)) for k in ("dtx", "dty", "dtz", "drx", "dry", "drz", "dds")]
        return cls(num("tx", "x"), num("ty", "y"), num("tz", "z"), rot[0], rot[1], rot[2],
                   num("ds", "ds_ppm", "s", "scale_ppm"), convention=d.get("convention") or "position_vector",
                   pivot=None if pivot is None else tuple(pivot), rates=None if rates is None else tuple(rates),
                   epoch=None if d.get("epoch") in (None, "") else float(d["epoch"]), name=str(d.get("name") or ""))

    def as_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {k: float(v) for k, v in zip(PARAM_NAMES, self.values)}
        out.update({"convention": self.convention, "units": dict(zip(PARAM_NAMES, PARAM_UNITS)),
                    "method": self.method_name})
        if self.pivot is not None:
            out["pivot"] = list(self.pivot)
        if self.rates is not None:
            out["rates"] = dict(zip(("dtx", "dty", "dtz", "drx", "dry", "drz", "dds"), self.rates))
            out["epoch"] = self.epoch
        if self.name:
            out["name"] = self.name
        return out

    @property
    def is_translation_only(self) -> bool:
        return not any(self.values[3:]) and self.pivot is None and (self.rates is None or not any(self.rates[3:]))

    @property
    def method_name(self) -> str:
        if self.is_translation_only and self.rates is None:
            return "Geocentric translations (EPSG 1031)"
        base = {"position_vector": ("Position Vector", 1033, 1061, 1053),
                "coordinate_frame": ("Coordinate Frame", 1032, 1034, 1056)}[self.convention]
        if self.pivot is not None:
            return f"Molodensky-Badekas ({'PV' if base[0][0] == 'P' else 'CF'}, EPSG {base[2]})"
        if self.rates is not None:
            return f"Time-dependent {base[0]} (EPSG {base[3]})"
        return f"{base[0]} (EPSG {base[1]})"

    def to_convention(self, convention: str) -> "Helmert":
        conv = _convention(convention)
        if conv == self.convention:
            return self
        rates = None if self.rates is None else self.rates[:3] + tuple(-r for r in self.rates[3:6]) + self.rates[6:]
        return replace(self, rx=-self.rx, ry=-self.ry, rz=-self.rz, convention=conv, rates=rates)

    def at_epoch(self, epoch: Optional[float]) -> "Helmert":
        """Time-adjusted parameters p' = p + ṗ (t − t0) (GN7-2 §4.2.5); unchanged when there are no rates."""
        if self.rates is None:
            return self
        if epoch is None:
            raise HelmertError("时间相关参数需要坐标历元 epoch")
        dt = float(epoch) - float(self.epoch)
        v = self.values + np.asarray(self.rates) * dt
        return replace(self, tx=v[0], ty=v[1], tz=v[2], rx=v[3], ry=v[4], rz=v[5], ds=v[6], rates=None, epoch=None)

    def negated(self) -> "Helmert":
        """All parameter signs changed (rates too, pivot and reference epoch kept): the EPSG approximate reverse."""
        rates = None if self.rates is None else tuple(-r for r in self.rates)
        return replace(self, tx=-self.tx, ty=-self.ty, tz=-self.tz, rx=-self.rx, ry=-self.ry, rz=-self.rz,
                       ds=-self.ds, rates=rates)

    # ---- application -----------------------------------------------------------
    def matrix(self, *, exact: bool = False) -> np.ndarray:
        """M·R (3×3)."""
        return (1.0 + self.ds * 1e-6) * rotation_matrix(self.rx * ARCSEC, self.ry * ARCSEC, self.rz * ARCSEC,
                                                        self.convention, exact=exact)

    def apply(self, points: Any, *, exact: bool = False, epoch: Optional[float] = None) -> np.ndarray:
        """Forward transform of (n, 3) or (3,) geocentric coordinates (m)."""
        h = self.at_epoch(epoch)
        pts = np.asarray(points, dtype=float)
        single = pts.ndim == 1
        v = _points(pts.reshape(1, 3) if single else pts)
        pivot = np.zeros(3) if h.pivot is None else np.asarray(h.pivot)
        out = (v - pivot) @ h.matrix(exact=exact).T + pivot + np.array([h.tx, h.ty, h.tz])
        return out[0] if single else out

    def reverse(self, points: Any, *, method: str = "exact", exact: bool = False,
                epoch: Optional[float] = None) -> np.ndarray:
        """Target -> source.  ``method``: ``exact`` (solve the model) or ``approximate`` (EPSG sign reversal)."""
        if method == "approximate":
            return self.negated().apply(points, exact=exact, epoch=epoch)
        if method in ("transpose", "proj"):
            # PROJ's inverse of +proj=helmert: V_S = Rᵀ(V_T − V_P − T)/M + V_P (exact when R is orthonormal)
            h = self.at_epoch(epoch)
            pts = np.asarray(points, dtype=float)
            single = pts.ndim == 1
            v = _points(pts.reshape(1, 3) if single else pts)
            pivot = np.zeros(3) if h.pivot is None else np.asarray(h.pivot)
            m = 1.0 + h.ds * 1e-6
            r = rotation_matrix(h.rx * ARCSEC, h.ry * ARCSEC, h.rz * ARCSEC, h.convention, exact=exact)
            out = (v - pivot - np.array([h.tx, h.ty, h.tz])) @ r / m + pivot
            return out[0] if single else out
        if method != "exact":
            raise HelmertError("method 只能是 exact、approximate 或 transpose")
        h = self.at_epoch(epoch)
        pts = np.asarray(points, dtype=float)
        single = pts.ndim == 1
        v = _points(pts.reshape(1, 3) if single else pts)
        pivot = np.zeros(3) if h.pivot is None else np.asarray(h.pivot)
        out = np.linalg.solve(h.matrix(exact=exact), (v - pivot - np.array([h.tx, h.ty, h.tz])).T).T + pivot
        return out[0] if single else out

    def apply_vectors(self, vectors: Any, *, exact: bool = False, epoch: Optional[float] = None) -> np.ndarray:
        """Baseline / difference vectors: translations cancel, ΔV_T = M·R·ΔV_S."""
        v = np.asarray(vectors, dtype=float)
        return v @ self.at_epoch(epoch).matrix(exact=exact).T

    def apply_covariance(self, cov: Any, *, exact: bool = False, epoch: Optional[float] = None) -> np.ndarray:
        m = self.at_epoch(epoch).matrix(exact=exact)
        return m @ np.asarray(cov, dtype=float) @ m.T

    def proj_string(self, *, exact: bool = False) -> str:
        """Equivalent PROJ pipeline step (for cross-checking with ``cs2cs`` / ``pyproj``)."""
        if self.pivot is not None:
            raise HelmertError("Molodensky–Badekas 请用 +proj=molobadekas")
        s = (f"+proj=helmert +x={self.tx!r} +y={self.ty!r} +z={self.tz!r} +rx={self.rx!r} +ry={self.ry!r} "
             f"+rz={self.rz!r} +s={self.ds!r} +convention={self.convention}")
        if self.rates is not None:
            r = self.rates
            s += (f" +dx={r[0]!r} +dy={r[1]!r} +dz={r[2]!r} +drx={r[3]!r} +dry={r[4]!r} +drz={r[5]!r}"
                  f" +ds={r[6]!r} +t_epoch={self.epoch!r}")
        return s + (" +exact" if exact else "")


# ---------------------------------------------------------------------------
# geodetic <-> geocentric on any ellipsoid (GN7-2 §4.1.1)
# ---------------------------------------------------------------------------
def geodetic_to_geocentric(lat_deg: float, lon_deg: float, h: float, ellipsoid: Any = "WGS84") -> np.ndarray:
    from .geodesy import get_ellipsoid
    e = get_ellipsoid(ellipsoid)
    p, lam = radians(lat_deg), radians(lon_deg)
    n = e.a / sqrt(1.0 - e.e2 * sin(p) ** 2)
    return np.array([(n + h) * cos(p) * cos(lam), (n + h) * cos(p) * sin(lam), (n * (1.0 - e.e2) + h) * sin(p)])


def geocentric_to_geodetic(xyz: Any, ellipsoid: Any = "WGS84") -> Tuple[float, float, float]:
    """Bowring start + Newton iteration on latitude; returns (lat°, lon°, h m)."""
    from .geodesy import get_ellipsoid
    e = get_ellipsoid(ellipsoid)
    x, y, z = (float(v) for v in xyz)
    lon = atan2(y, x)
    p = hypot(x, y)
    b = e.b
    ep2 = (e.a ** 2 - b ** 2) / b ** 2
    th = atan2(z * e.a, p * b)
    lat = atan2(z + ep2 * b * sin(th) ** 3, p - e.e2 * e.a * cos(th) ** 3)
    for _ in range(5):
        n = e.a / sqrt(1.0 - e.e2 * sin(lat) ** 2)
        h = p / cos(lat) - n if abs(cos(lat)) > 1e-12 else abs(z) - b
        new = atan2(z, p * (1.0 - e.e2 * n / (n + h)))
        if abs(new - lat) < 1e-15:
            lat = new
            break
        lat = new
    n = e.a / sqrt(1.0 - e.e2 * sin(lat) ** 2)
    h = p / cos(lat) - n if abs(cos(lat)) > 1e-12 else abs(z) - b
    return degrees(lat), degrees(lon), h


def enu_rotation(lat_deg: float, lon_deg: float) -> np.ndarray:
    p, lam = radians(lat_deg), radians(lon_deg)
    return np.array([[-sin(lam), cos(lam), 0.0],
                     [-sin(p) * cos(lam), -sin(p) * sin(lam), cos(p)],
                     [cos(p) * cos(lam), cos(p) * sin(lam), sin(p)]])


# ---------------------------------------------------------------------------
# estimation from common points
# ---------------------------------------------------------------------------
@dataclass
class HelmertEstimate:
    helmert: Helmert
    model: str
    exact: bool
    sigma: np.ndarray          # per estimated parameter, units of PARAM_UNITS
    covariance: np.ndarray     # of estimated parameters (estimated order)
    estimated: Tuple[str, ...]
    residuals: np.ndarray      # (n, 3) dst − T(src), m (apparent misfit at the observed source coordinates)
    residuals_enu: Optional[np.ndarray]
    sigma0: float
    dof: int
    iterations: int
    names: List[str] = field(default_factory=list)
    symmetric: bool = False                       # source coordinates carry errors (Gauss–Helmert model)
    corrections_src: Optional[np.ndarray] = None  # (n, 3) v_s = ŝ − s (adjusted − observed), m
    corrections_dst: Optional[np.ndarray] = None  # (n, 3) v_t = t̂ − t, m
    test: str = "tau"                             # "w" (Baarda, σ0 = 1 known) or "tau" (Pope, σ̂0)
    test_alpha: float = 0.001
    test_critical: float = float("inf")
    test_statistics: Optional[np.ndarray] = None  # (n, 3) normalised residuals for ``test``
    redundancy: Optional[np.ndarray] = None       # (n, 3) redundancy numbers r_i
    global_test: Optional[Dict[str, Any]] = None  # χ² test of σ̂0² against 1 (only with a-priori σ)
    removed: List[Dict[str, Any]] = field(default_factory=list)  # data snooping: points removed, in order

    @property
    def correlation(self) -> np.ndarray:
        d = np.sqrt(np.diag(self.covariance))
        with np.errstate(invalid="ignore", divide="ignore"):
            c = self.covariance / np.outer(d, d)
        return np.nan_to_num(c)

    def as_dict(self) -> Dict[str, Any]:
        sig = dict(zip(self.estimated, (float(v) for v in self.sigma)))
        rows = []
        for i, v in enumerate(self.residuals):
            row: Dict[str, Any] = {"name": self.names[i] if i < len(self.names) else str(i + 1),
                                   "vx_mm": float(v[0] * 1000), "vy_mm": float(v[1] * 1000), "vz_mm": float(v[2] * 1000),
                                   "v3d_mm": float(np.linalg.norm(v) * 1000)}
            if self.residuals_enu is not None:
                e = self.residuals_enu[i]
                row.update({"ve_mm": float(e[0] * 1000), "vn_mm": float(e[1] * 1000), "vu_mm": float(e[2] * 1000)})
            if self.test_statistics is not None:
                ts = self.test_statistics[i]
                row.update({"test_x": float(ts[0]), "test_y": float(ts[1]), "test_z": float(ts[2]),
                            "test_max": float(np.max(np.abs(ts))), "flagged": bool(np.max(np.abs(ts)) > self.test_critical)})
            if self.redundancy is not None:
                row["r_min"] = float(np.min(self.redundancy[i]))
            if self.corrections_src is not None:
                c = self.corrections_src[i]
                row.update({"vs_x_mm": float(c[0] * 1000), "vs_y_mm": float(c[1] * 1000), "vs_z_mm": float(c[2] * 1000)})
            if self.corrections_dst is not None:
                c = self.corrections_dst[i]
                row.update({"vt_x_mm": float(c[0] * 1000), "vt_y_mm": float(c[1] * 1000), "vt_z_mm": float(c[2] * 1000)})
            rows.append(row)
        v3 = [r["v3d_mm"] for r in rows]
        return {"model": self.model, "exact_rotation": self.exact, "parameters": self.helmert.as_dict(),
                "sigma": sig, "estimated": list(self.estimated),
                "correlation": self.correlation.round(6).tolist(), "sigma0": self.sigma0, "sigma0_mm": self.sigma0 * 1000.0,
                "dof": self.dof, "iterations": self.iterations, "n_points": len(self.residuals),
                "rms_3d_mm": float(np.sqrt(np.mean(np.square(v3)))) if v3 else None,
                "max_3d_mm": max(v3) if v3 else None, "residuals": rows,
                "symmetric": self.symmetric, "test": self.test, "test_alpha": self.test_alpha,
                "test_critical": None if not np.isfinite(self.test_critical) else float(self.test_critical),
                "global_test": self.global_test, "removed": list(self.removed)}


def _weights(weights: Any, n: int, what: str = "weights") -> np.ndarray:
    if weights is None:
        return np.ones(3 * n)
    w = np.asarray(weights, dtype=float)
    if w.ndim == 0:
        w = np.full(n, float(w))
    if w.shape == (n,):
        w = np.repeat(w, 3)
    elif w.shape == (n, 3):
        w = w.ravel()
    if w.shape != (3 * n,) or not np.all(np.isfinite(w)) or np.any(w <= 0):
        raise HelmertError(f"{what} 必须为正的有限每点或每分量权")
    return w


def _matrix_derivatives(h: Helmert, est: Sequence[int], exact: bool) -> Dict[int, np.ndarray]:
    """∂(M·R)/∂p for the rotation (″) and scale (ppm) parameters.

    Differentiated on the 3×3 matrix (entries ~1) by central differences with a 1″ / 1 ppm step: truncation
    O(h²) ≈ 1e-11 and cancellation ≈ 1e-11 relative, i.e. effectively analytic.  (Differencing the transformed
    geocentric coordinates (~6e6 m) instead would leave ~1e-7″ of noise in the solution.)"""
    out: Dict[int, np.ndarray] = {}
    base = h.values
    for k in est:
        if k < 3:
            continue
        dv = np.zeros(7)
        dv[k] = 1.0
        hp = Helmert.from_values(base + dv, convention=h.convention, pivot=h.pivot)
        hm = Helmert.from_values(base - dv, convention=h.convention, pivot=h.pivot)
        out[k] = (hp.matrix(exact=exact) - hm.matrix(exact=exact)) / 2.0
    return out


def estimate_transformation(src: Any, dst: Any, *, model: str = "7p", convention: str = "position_vector",
                            exact: bool = False, pivot: Any = None, weights: Any = None,
                            src_weights: Any = None, sigma_known: bool = False, alpha: float = 0.001,
                            names: Optional[Sequence[str]] = None, enu_ellipsoid: Any = "WGS84",
                            max_iter: int = 30) -> HelmertEstimate:
    """Least-squares Helmert parameters from common points.

    ``model``: ``"7p"`` (tx..ds) or ``"3p"`` (translations only).  ``pivot``: None, ``"centroid"`` (Molodensky–
    Badekas with the source centroid as pivot; 7 parameters, much lower correlations) or explicit [x, y, z].

    ``weights`` are the target-coordinate weights (per point or component, 1/σ² in m⁻² when ``sigma_known``).
    ``src_weights`` (optional) declares the source coordinates as observations too: the symmetric / weighted
    total least-squares adjustment in the Gauss–Helmert model (condition T(ŝ) − t̂ = 0).  Without it the
    source coordinates are error-free and the solution is the ordinary weighted Gauss–Markov one.

    The model (M·R with small-angle or exact R) is iterated from zero with an analytic Jacobian; the parameter
    covariance is σ²·N⁻¹ with σ² = σ̂0² (or 1 when ``sigma_known``), σ̂0² = vᵀPv / (3n − u).

    Outlier statistics per coordinate component use the discrepancy e = t − T(s) with cofactor
    Q_ee = M − A N⁻¹ Aᵀ (M = J Q_s Jᵀ + Q_t): Baarda's w = e/√Q_ee (σ0 = 1 known, critical N(1 − α/2)) or Pope's
    τ = e/(σ̂0 √Q_ee) (critical from the τ distribution with 3n − u degrees of freedom).
    """
    s, t = _points(src), _points(dst)
    if s.shape != t.shape:
        raise HelmertError("src 与 dst 点数必须相同")
    n = len(s)
    model = str(model).lower().replace("-", "")
    if model in ("3", "3p", "translation", "1031"):
        est = (0, 1, 2)
        model = "3p"
    elif model in ("7", "7p", "helmert"):
        est = tuple(range(7))
        model = "7p"
    else:
        raise HelmertError("model 只能是 7p 或 3p")
    u = len(est)
    need = 1 if model == "3p" else 3
    if n < need:
        raise HelmertError(f"{model} 至少需要 {need} 个公共点")
    if pivot is not None and model == "3p":
        raise HelmertError("三参数模型不使用 pivot")
    if not 0.0 < float(alpha) < 0.5:
        raise HelmertError("alpha 须在 (0, 0.5) 内")
    piv = None
    if isinstance(pivot, str):
        if pivot != "centroid":
            raise HelmertError("pivot 只能是 centroid 或 [x, y, z]")
        piv = tuple(float(v) for v in s.mean(axis=0))
    elif pivot is not None:
        piv = tuple(float(v) for v in pivot)
    wt = _weights(weights, n).reshape(n, 3)
    symmetric = src_weights is not None
    ws = _weights(src_weights, n, "src_weights").reshape(n, 3) if symmetric else None
    qt = 1.0 / wt
    qs = 1.0 / ws if symmetric else np.zeros((n, 3))
    conv = _convention(convention)
    values = np.zeros(7)
    pivot_v = np.zeros(3) if piv is None else np.asarray(piv)

    def make(v: np.ndarray) -> Helmert:
        return Helmert.from_values(v, convention=conv, pivot=piv)

    sh, th = s.copy(), t.copy()   # current estimates of the true source / target coordinates
    it = 0
    for it in range(1, max_iter + 1):
        h = make(values)
        mr = h.matrix(exact=exact)
        d_m = _matrix_derivatives(h, est, exact)
        rel = sh - pivot_v
        a = np.zeros((n, 3, u))
        for j, k in enumerate(est):
            if k < 3:
                a[:, k, j] = 1.0
            else:
                a[:, :, j] = rel @ d_m[k].T
        # misclosure of T(ŝ) − t̂ = 0 linearised at (x, ŝ, t̂), evaluated for the observed (s, t)
        wv = (h.apply(sh, exact=exact) - th) + (s - sh) @ mr.T - (t - th)
        m_blk = np.einsum("ij,nj,kj->nik", mr, qs, mr) + np.einsum("nj,jk->njk", qt, np.eye(3))
        m_inv = np.linalg.inv(m_blk)
        chol = np.linalg.cholesky(m_inv)                      # L Lᵀ = M⁻¹ ; whitening with Lᵀ
        aw = np.einsum("nji,njk->nik", chol, a).reshape(3 * n, u)
        ww = np.einsum("nji,nj->ni", chol, wv).ravel()
        scales = np.linalg.norm(aw, axis=0)
        if np.any(scales == 0):
            raise HelmertError("公共点几何退化")
        un, sv, vt = np.linalg.svd(aw / scales, full_matrices=False)
        if sv[-1] <= np.finfo(float).eps * max(aw.shape) * sv[0] * 1e3:
            raise HelmertError("公共点几何退化（共线或重合），无法估计七参数")
        delta = -(vt.T @ ((un.T @ ww) / sv)) / scales
        k_vec = -np.einsum("nij,nj->ni", m_inv, np.einsum("nij,j->ni", a, delta) + wv)
        sh = s + qs * (k_vec @ mr)          # v_s = Q_s Jᵀ k
        th = t - qt * k_vec                 # v_t = −Q_t k
        values[list(est)] += delta
        if np.max(np.abs(delta)) < 1e-7:  # m, ″, ppm (6e6 m coordinates: rounding ~1e-9 m)
            break
    final = make(values)
    residuals = t - final.apply(s, exact=exact)
    v_s, v_t = sh - s, th - t
    dof = 3 * n - u
    vtpv = float(np.sum(v_t ** 2 * wt) + (np.sum(v_s ** 2 * ws) if symmetric else 0.0))
    sigma0 = sqrt(vtpv / dof) if dof > 0 else 0.0
    factor = vt.T / sv / scales[:, None]
    n_inv = factor @ factor.T                                  # N⁻¹ (estimated order)
    var = 1.0 if sigma_known else (sigma0 ** 2 if dof > 0 else 1.0)
    cov = var * n_inv
    # outlier statistics: Q_ee (diagonal blocks) = M − A N⁻¹ Aᵀ
    q_ee = m_blk - np.einsum("nij,jk,nlk->nil", a, n_inv, a)
    q_diag = np.clip(np.einsum("nii->ni", q_ee), 0.0, None)
    m_diag = np.einsum("nii->ni", m_blk)
    redundancy = q_diag / m_diag
    tests = None
    critical = float("inf")
    if dof > 0:
        with np.errstate(divide="ignore", invalid="ignore"):
            if sigma_known:
                tests = np.where(q_diag > 1e-12 * m_diag, residuals / np.sqrt(q_diag), 0.0)
                critical = NormalDist().inv_cdf(1.0 - float(alpha) / 2.0)
            else:
                tests = np.where((q_diag > 1e-12 * m_diag) & (sigma0 > 0), residuals / (sigma0 * np.sqrt(q_diag)), 0.0)
                critical = tau_critical(dof, float(alpha))
    global_test = None
    if sigma_known and dof > 0:
        lo, hi = chi2_critical(dof, 1.0 - 0.025), chi2_critical(dof, 0.025)   # two-sided 95 %
        global_test = {"vtpv": vtpv, "dof": dof, "sigma0_sq": vtpv / dof, "chi2_lower": lo, "chi2_upper": hi,
                       "passed": bool(lo <= vtpv <= hi)}
    enu = None
    try:
        enu = np.array([enu_rotation(*geocentric_to_geodetic(p, enu_ellipsoid)[:2]) @ v for p, v in zip(t, residuals)])
    except Exception:  # pragma: no cover - degenerate coordinates (e.g. near the geocentre)
        enu = None
    return HelmertEstimate(final, model, bool(exact), np.sqrt(np.diag(cov)), cov,
                           tuple(PARAM_NAMES[k] for k in est), residuals, enu, sigma0, dof, it,
                           list(names) if names is not None else [], symmetric=symmetric,
                           corrections_src=v_s if symmetric else None, corrections_dst=v_t,
                           test="w" if sigma_known else "tau", test_alpha=float(alpha), test_critical=critical,
                           test_statistics=tests, redundancy=redundancy, global_test=global_test)


def snoop_transformation(src: Any, dst: Any, *, alpha: float = 0.001, max_removals: Optional[int] = None,
                         names: Optional[Sequence[str]] = None, weights: Any = None, src_weights: Any = None,
                         **kwargs: Any) -> HelmertEstimate:
    """Iterative data snooping: re-estimate, remove the common point with the largest |w| (or |τ|) above the
    critical value, repeat until none exceeds it (or the redundancy would drop below 1 / ``max_removals``).

    The returned estimate uses the remaining points; ``removed`` lists every removed point in order with the
    statistic that removed it and its misfit under the *final* parameters (out-of-sample)."""
    s, t = _points(src), _points(dst)
    n = len(s)
    labels = list(names) if names is not None else [str(i + 1) for i in range(n)]
    wt = _weights(weights, n).reshape(n, 3)
    ws = _weights(src_weights, n, "src_weights").reshape(n, 3) if src_weights is not None else None
    keep = list(range(n))
    removed: List[Dict[str, Any]] = []
    model = str(kwargs.get("model", "7p")).lower().replace("-", "")
    u = 3 if model in ("3", "3p", "translation", "1031") else 7
    need = 1 if u == 3 else 3
    while True:
        e = estimate_transformation(s[keep], t[keep], alpha=alpha, names=[labels[i] for i in keep],
                                    weights=wt[keep], src_weights=None if ws is None else ws[keep], **kwargs)
        if e.test_statistics is None:
            break
        stat = np.abs(e.test_statistics)
        i_loc, comp = np.unravel_index(int(np.argmax(stat)), stat.shape)
        worst = float(stat[i_loc, comp])
        if worst <= e.test_critical:
            break
        if len(keep) - 1 < need or 3 * (len(keep) - 1) - u < 1:
            break
        if max_removals is not None and len(removed) >= max_removals:
            break
        idx = keep[int(i_loc)]
        removed.append({"name": labels[idx], "component": "XYZ"[int(comp)], "statistic": float(e.test_statistics[i_loc, comp]),
                        "critical": float(e.test_critical), "test": e.test, "round": len(removed) + 1,
                        "residual_mm": float(e.residuals[i_loc, comp] * 1000.0)})
        keep.remove(idx)
    final = e
    for r in removed:
        idx = labels.index(r["name"])
        mis = t[idx] - final.helmert.apply(s[idx], exact=final.exact)
        r["misfit_final_mm"] = [float(v * 1000.0) for v in mis]
        r["misfit_final_3d_mm"] = float(np.linalg.norm(mis) * 1000.0)
    final.removed = removed
    return final
