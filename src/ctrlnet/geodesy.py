"""Neutral geodesy: reference ellipsoids, Gauss-Krüger / UTM projection, geodesic inverse.

Moved out of :mod:`ctrlnet.thesis` so that core modules (``projection``, the web editor) do not
depend on the thesis module; :mod:`ctrlnet.thesis` re-exports every name for compatibility.

* Gauss-Krüger forward/inverse (Krüger n-series, CGCS2000 / WGS84 / ...), any central meridian,
  3° or 6° zones, configurable false easting and scale factor;
* geodesic inverse on the ellipsoid and comparison with the plane solution.
"""

from __future__ import annotations

from dataclasses import dataclass
from math import asin, asinh, atan, atan2, cos, cosh, degrees, hypot, isfinite, pi, radians, sin, sinh, sqrt, tan
from typing import Dict, Optional, Tuple, Union

# ---------------------------------------------------------------------------
# 椭球与高斯投影
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Ellipsoid:
    """旋转椭球。``a`` 为长半轴，``f`` 为扁率。"""

    name: str
    a: float
    f: float

    @property
    def b(self) -> float:
        return self.a * (1.0 - self.f)

    @property
    def e2(self) -> float:
        return self.f * (2.0 - self.f)

    @property
    def e(self) -> float:
        return sqrt(self.e2)

    @property
    def n(self) -> float:
        return self.f / (2.0 - self.f)


ELLIPSOIDS: Dict[str, Ellipsoid] = {
    "CGCS2000": Ellipsoid("CGCS2000", 6378137.0, 1.0 / 298.257222101),
    "WGS84": Ellipsoid("WGS84", 6378137.0, 1.0 / 298.257223563),
    "GRS80": Ellipsoid("GRS80", 6378137.0, 1.0 / 298.257222101),
    "INTL1924": Ellipsoid("INTL1924", 6378388.0, 1.0 / 297.0),        # International 1924 (ED50, La Canoa)
    "KRASS": Ellipsoid("KRASS", 6378245.0, 1.0 / 298.3),              # Krassowsky 1940 (Beijing 1954)
    "IAG75": Ellipsoid("IAG75", 6378140.0, 1.0 / 298.257),            # IAG 1975 (Xian 1980)
    "BESSEL": Ellipsoid("BESSEL", 6377397.155, 1.0 / 299.1528128),    # Bessel 1841
    "CLARKE1866": Ellipsoid("CLARKE1866", 6378206.4, 1.0 / 294.9786982138982),
    "AIRY": Ellipsoid("AIRY", 6377563.396, 1.0 / 299.3249646),        # Airy 1830 (OSGB36)
}


def get_ellipsoid(name: Union[str, Ellipsoid] = "CGCS2000") -> Ellipsoid:
    """按名称取椭球；也接受 :class:`Ellipsoid` 实例。"""
    if isinstance(name, Ellipsoid):
        return name
    key = str(name).strip()
    for candidate in (key, key.upper(), key.replace("-", "")):
        if candidate in ELLIPSOIDS:
            return ELLIPSOIDS[candidate]
    aliases = {
        "CGCS-2000": "CGCS2000",
        "CGC2000": "CGCS2000",
        "WGS-84": "WGS84",
        "WGS1984": "WGS84",
        "INTERNATIONAL1924": "INTL1924",
        "INTL": "INTL1924",
        "HAYFORD": "INTL1924",
        "KRASSOWSKY": "KRASS",
        "KRASOVSKY": "KRASS",
        "XIAN80": "IAG75",
        "IAG1975": "IAG75",
    }
    if key.upper() in aliases:
        return ELLIPSOIDS[aliases[key.upper()]]
    raise ValueError(f"未知椭球 {name!r}，可选：{', '.join(ELLIPSOIDS)}")


def central_meridian(lon_deg: float, zone_width: float = 3.0) -> float:
    """按经度计算 3°（或指定带宽）带的中央子午线。"""
    width = float(zone_width)
    if width <= 0.0 or not isfinite(width):
        raise ValueError("zone_width 必须为正的有限值")
    return width * round(float(lon_deg) / width)


def _central_meridian_for(lon_deg: float, zone_width: float) -> float:
    """内部辅助函数，避免与 ``central_meridian`` 形参同名遮蔽。"""
    width = float(zone_width)
    if width <= 0.0 or not isfinite(width):
        raise ValueError("zone_width 必须为正的有限值")
    return width * round(float(lon_deg) / width)


def _alpha_coefficients(n: float) -> Tuple[float, ...]:
    """Krüger 正算 α 系数（Karney 2011，展开到 n⁶）。"""
    return (
        n / 2
        - 2 * n**2 / 3
        + 5 * n**3 / 16
        + 41 * n**4 / 180
        - 127 * n**5 / 288
        + 7891 * n**6 / 37800,
        13 * n**2 / 48
        - 3 * n**3 / 5
        + 557 * n**4 / 1440
        + 281 * n**5 / 630
        - 1983433 * n**6 / 1935360,
        61 * n**3 / 240
        - 103 * n**4 / 140
        + 15061 * n**5 / 26880
        + 167603 * n**6 / 181440,
        49561 * n**4 / 161280
        - 179 * n**5 / 168
        + 6601661 * n**6 / 7257600,
        34729 * n**5 / 80640 - 3418889 * n**6 / 1995840,
        212378941 * n**6 / 319334400,
    )


def _beta_coefficients(n: float) -> Tuple[float, ...]:
    """Krüger 反算 β 系数（Karney 2011，展开到 n⁶）。"""
    return (
        n / 2
        - 2 * n**2 / 3
        + 37 * n**3 / 96
        - n**4 / 360
        - 81 * n**5 / 512
        + 96199 * n**6 / 604800,
        n**2 / 48
        + n**3 / 15
        - 437 * n**4 / 1440
        + 46 * n**5 / 105
        - 1118711 * n**6 / 3870720,
        17 * n**3 / 480
        - 37 * n**4 / 840
        - 209 * n**5 / 4480
        + 5569 * n**6 / 90720,
        4397 * n**4 / 161280
        - 11 * n**5 / 504
        - 830251 * n**6 / 7257600,
        4583 * n**5 / 161280 - 108847 * n**6 / 3991680,
        20648693 * n**6 / 638668800,
    )


def _rectifying_radius(ellipsoid: Ellipsoid) -> float:
    n = ellipsoid.n
    return (
        ellipsoid.a
        / (1.0 + n)
        * (1.0 + n**2 / 4.0 + n**4 / 64.0 + n**6 / 256.0)
    )


def gauss_forward(
    lat_deg: float,
    lon_deg: float,
    *,
    central_meridian: Optional[float] = None,
    ellipsoid: Union[str, Ellipsoid] = "CGCS2000",
    false_easting: float = 500000.0,
    zone_width: float = 3.0,
) -> Tuple[float, float]:
    """经纬度 → 高斯平面坐标 ``(x 北, y 东)``。

    ``central_meridian=None`` 时按 3° 带自动选取中央子午线；``y`` 默认加
    500 km 东偏移。返回单位 m。
    """
    ell = get_ellipsoid(ellipsoid)
    lat = radians(float(lat_deg))
    lon = radians(float(lon_deg))
    if not (-pi / 2.0 < lat < pi / 2.0):
        raise ValueError("纬度必须位于 (-90°, 90°)")
    if central_meridian is None:
        l0_deg = _central_meridian_for(lon_deg, zone_width)
    else:
        l0_deg = float(central_meridian)
    lam = lon - radians(l0_deg)
    if abs(lam) > radians(zone_width * 1.5 + 0.1):
        # 允许少量越带，但明显的中央子午线错误应尽早暴露。
        raise ValueError(
            f"经差 {degrees(lam):.4f}° 超出 {zone_width}° 带的合理范围"
        )

    e = ell.e
    sin_lat = sin(lat)
    chi = 2.0 * atan(
        tan(pi / 4.0 + lat / 2.0)
        * ((1.0 - e * sin_lat) / (1.0 + e * sin_lat)) ** (e / 2.0)
    ) - pi / 2.0

    tan_chi = tan(chi)
    xi_p = atan2(tan_chi, cos(lam))
    eta_p = asinh(sin(lam) / hypot(tan_chi, cos(lam)))

    xi = xi_p
    eta = eta_p
    for j, alpha in enumerate(_alpha_coefficients(ell.n), start=1):
        xi += alpha * sin(2.0 * j * xi_p) * cosh(2.0 * j * eta_p)
        eta += alpha * cos(2.0 * j * xi_p) * sinh(2.0 * j * eta_p)

    scale = _rectifying_radius(ell)
    return scale * xi, scale * eta + float(false_easting)


def gauss_inverse(
    x: float,
    y: float,
    *,
    central_meridian: Optional[float] = None,
    ellipsoid: Union[str, Ellipsoid] = "CGCS2000",
    false_easting: float = 500000.0,
    zone_width: float = 3.0,
    lon_hint: Optional[float] = None,
) -> Tuple[float, float]:
    """高斯平面坐标 ``(x 北, y 东)`` → ``(纬度, 经度)``，单位度。

    若 ``y`` 含带号前缀（``带号*1e6 + 500km``），可自动识别带号；
    否则必须给出 ``central_meridian`` 或 ``lon_hint`` 才能确定中央子午线。
    """
    ell = get_ellipsoid(ellipsoid)
    easting = float(y)
    l0_deg = central_meridian
    if l0_deg is None:
        if easting >= 1_000_000.0:
            zone = int(easting // 1_000_000.0)
            easting -= zone * 1_000_000.0
            l0_deg = zone * float(zone_width)
        elif lon_hint is not None:
            l0_deg = _central_meridian_for(float(lon_hint), zone_width)
        else:
            raise ValueError(
                "反算需要 central_meridian、lon_hint，或含带号的 y 坐标"
            )

    scale = _rectifying_radius(ell)
    xi = float(x) / scale
    eta = (easting - float(false_easting)) / scale

    xi_p = xi
    eta_p = eta
    for j, beta in enumerate(_beta_coefficients(ell.n), start=1):
        xi_p -= beta * sin(2.0 * j * xi) * cosh(2.0 * j * eta)
        eta_p -= beta * cos(2.0 * j * xi) * sinh(2.0 * j * eta)

    sin_chi = sin(xi_p) / cosh(eta_p)
    sin_chi = min(1.0, max(-1.0, sin_chi))
    chi = asin(sin_chi)
    lam = atan2(sinh(eta_p), cos(xi_p))

    e = ell.e
    phi = chi
    for _ in range(20):
        phi_new = 2.0 * atan(
            tan(pi / 4.0 + chi / 2.0)
            * ((1.0 + e * sin(phi)) / (1.0 - e * sin(phi))) ** (e / 2.0)
        ) - pi / 2.0
        if abs(phi_new - phi) < 1e-15:
            phi = phi_new
            break
        phi = phi_new

    lon = radians(float(l0_deg)) + lam
    return degrees(phi), degrees(lon)


# ---------------------------------------------------------------------------
# 椭球面距离与方位角
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class GeodesicResult:
    """椭球面大地线反算结果。"""

    distance: float
    azimuth: float
    back_azimuth: float
    iterations: int = 0

    @property
    def azimuth_deg(self) -> float:
        return self.azimuth

    @property
    def back_azimuth_deg(self) -> float:
        return self.back_azimuth


def geodesic_inverse(
    lat1_deg: float,
    lon1_deg: float,
    lat2_deg: float,
    lon2_deg: float,
    *,
    ellipsoid: Union[str, Ellipsoid] = "CGCS2000",
    tolerance: float = 1e-13,
    max_iterations: int = 200,
) -> GeodesicResult:
    """Vincenty 大地线反算：距离（m）与正/反方位角（°，从北顺时针）。"""
    ell = get_ellipsoid(ellipsoid)
    a, b, f = ell.a, ell.b, ell.f
    phi1, phi2 = radians(float(lat1_deg)), radians(float(lat2_deg))
    L = radians(float(lon2_deg) - float(lon1_deg))
    if not all(isfinite(v) for v in (phi1, phi2, L)):
        raise ValueError("经纬度必须是有限值")

    U1 = atan((1.0 - f) * tan(phi1))
    U2 = atan((1.0 - f) * tan(phi2))
    sinU1, cosU1 = sin(U1), cos(U1)
    sinU2, cosU2 = sin(U2), cos(U2)

    lam = L
    for iteration in range(1, max_iterations + 1):
        sin_lam, cos_lam = sin(lam), cos(lam)
        sin_sigma = hypot(
            cosU2 * sin_lam, cosU1 * sinU2 - sinU1 * cosU2 * cos_lam
        )
        if sin_sigma == 0.0:
            return GeodesicResult(0.0, 0.0, 0.0, iteration)
        cos_sigma = sinU1 * sinU2 + cosU1 * cosU2 * cos_lam
        sigma = atan2(sin_sigma, cos_sigma)
        sin_alpha = cosU1 * cosU2 * sin_lam / sin_sigma
        cos2_alpha = 1.0 - sin_alpha * sin_alpha
        if cos2_alpha == 0.0:
            cos2_sigma_m = 0.0
        else:
            cos2_sigma_m = cos_sigma - 2.0 * sinU1 * sinU2 / cos2_alpha
        C = f / 16.0 * cos2_alpha * (4.0 + f * (4.0 - 3.0 * cos2_alpha))
        lam_prev = lam
        lam = L + (1.0 - C) * f * sin_alpha * (
            sigma
            + C
            * sin_sigma
            * (
                cos2_sigma_m
                + C * cos_sigma * (-1.0 + 2.0 * cos2_sigma_m * cos2_sigma_m)
            )
        )
        if abs(lam - lam_prev) < tolerance:
            break
    else:  # pragma: no cover - 近对跖点才会触发
        raise ArithmeticError("Vincenty 反算未收敛（可能为近对跖点）")

    u2 = cos2_alpha * (a * a - b * b) / (b * b)
    A = 1.0 + u2 / 16384.0 * (
        4096.0 + u2 * (-768.0 + u2 * (320.0 - 175.0 * u2))
    )
    B = u2 / 1024.0 * (256.0 + u2 * (-128.0 + u2 * (74.0 - 47.0 * u2)))
    delta_sigma = B * sin_sigma * (
        cos2_sigma_m
        + B
        / 4.0
        * (
            cos_sigma * (-1.0 + 2.0 * cos2_sigma_m * cos2_sigma_m)
            - B
            / 6.0
            * cos2_sigma_m
            * (-3.0 + 4.0 * sin_sigma * sin_sigma)
            * (-3.0 + 4.0 * cos2_sigma_m * cos2_sigma_m)
        )
    )
    distance = b * A * (sigma - delta_sigma)

    az1 = atan2(
        cosU2 * sin(lam),
        cosU1 * sinU2 - sinU1 * cosU2 * cos(lam),
    )
    az2 = atan2(
        cosU1 * sin(lam),
        -sinU1 * cosU2 + cosU1 * sinU2 * cos(lam),
    )
    az1_deg = degrees(az1) % 360.0
    # az2 是沿大地线到达点 2 后的前进方向；B→A 的反方位角与其相差 180°。
    back_azimuth_deg = (degrees(az2) + 180.0) % 360.0
    return GeodesicResult(distance, az1_deg, back_azimuth_deg, iteration)


def plane_distance_azimuth(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
) -> Tuple[float, float]:
    """高斯平面两点距离与方位角（°）；``x`` 北、``y`` 东。"""
    dx = float(x2) - float(x1)
    dy = float(y2) - float(y1)
    distance = hypot(dx, dy)
    azimuth = degrees(atan2(dy, dx)) % 360.0
    return distance, azimuth


@dataclass(frozen=True)
class GeodesicPlaneComparison:
    """同一对点的椭球面结果与高斯平面反算结果。"""

    geodesic_distance: float
    geodesic_azimuth: float
    plane_distance: float
    plane_azimuth: float
    distance_difference: float
    azimuth_difference: float


def compare_geodesic_and_plane(
    lat1_deg: float,
    lon1_deg: float,
    lat2_deg: float,
    lon2_deg: float,
    *,
    central_meridian: Optional[float] = None,
    ellipsoid: Union[str, Ellipsoid] = "CGCS2000",
) -> GeodesicPlaneComparison:
    """椭球面距离/方位角与高斯平面反算的对比（差值：椭球 − 平面）。"""
    geo = geodesic_inverse(lat1_deg, lon1_deg, lat2_deg, lon2_deg, ellipsoid=ellipsoid)
    x1, y1 = gauss_forward(
        lat1_deg, lon1_deg, central_meridian=central_meridian, ellipsoid=ellipsoid
    )
    x2, y2 = gauss_forward(
        lat2_deg, lon2_deg, central_meridian=central_meridian, ellipsoid=ellipsoid
    )
    plane_s, plane_az = plane_distance_azimuth(x1, y1, x2, y2)
    daz = (geo.azimuth - plane_az + 180.0) % 360.0 - 180.0
    return GeodesicPlaneComparison(
        geodesic_distance=geo.distance,
        geodesic_azimuth=geo.azimuth,
        plane_distance=plane_s,
        plane_azimuth=plane_az,
        distance_difference=geo.distance - plane_s,
        azimuth_difference=daz,
    )


__all__ = [
    "Ellipsoid",
    "ELLIPSOIDS",
    "get_ellipsoid",
    "central_meridian",
    "_central_meridian_for",
    "_alpha_coefficients",
    "_beta_coefficients",
    "_rectifying_radius",
    "gauss_forward",
    "gauss_inverse",
    "GeodesicResult",
    "geodesic_inverse",
    "plane_distance_azimuth",
    "GeodesicPlaneComparison",
    "compare_geodesic_and_plane",
]


def horizontal_shift_m(lat1: float, lon1: float, lat2: float, lon2: float, ellipsoid: Union[str, Ellipsoid] = "WGS84") -> float:
    """Horizontal length on the ground of a coordinate shift (lat1, lon1) → (lat2, lon2), degrees.

    Local radii of curvature at the mean latitude: hypot(M·Δφ, N·cos φ·Δλ), Δλ wrapped to ±180°. Used for datum and
    grid-shift previews, where the E/N difference would also contain a change of projection or zone. For shifts of a few
    hundred metres the omitted terms are below 10⁻⁶ m (checked against the geodesic in tests)."""
    ell = get_ellipsoid(ellipsoid)
    e2 = ell.f * (2.0 - ell.f)
    phi = radians((lat1 + lat2) / 2.0)
    w = sqrt(1.0 - e2 * sin(phi) ** 2)
    n_rad = ell.a / w
    m_rad = ell.a * (1.0 - e2) / w ** 3
    dlon = (lon2 - lon1 + 180.0) % 360.0 - 180.0
    return hypot(m_rad * radians(lat2 - lat1), n_rad * cos(phi) * radians(dlon))
