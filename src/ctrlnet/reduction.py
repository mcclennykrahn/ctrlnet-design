"""Reduction of raw terrestrial observations to the projection (grid) plane.

Supported plane CRS: everything :func:`ctrlnet.tmcrs.tm_params` knows (UTM WGS 84 EPSG:326xx/327xx,
CGCS2000 3-degree EPSG:4513–4554, GDA94/GDA2020 MGA EPSG:28348–28358 / 7846–7859).

Chain for a distance (``value_m``)::

    slope S ──(zenith Z + refraction k, or heights)──▶ height difference Δh
            ──(sphere of radius R_α, heights h₁ h₂)──▶ ellipsoid (or sea-level) arc s
            ──(line scale factor K = grid chord / geodesic length)──▶ grid distance L = K·s

* zenith route: geometric zenith ``Z_g = Z + k·S/(2R)`` (refraction angle), target axis height from the
  exact spherical triangle ``(R+h_t)² = (R+h_i)² + S² + 2(R+h_i)·S·cos Z_g``;
* heights route (no zenith, ``distance_type: slope``): ``Δh = (H₂+ht) − (H₁+hi)``;
* horizontal distances (no zenith, default) are taken at the mean height of the two axes;
* ellipsoid chord ``s₀ = √((S²−Δh²)/((1+h₁/R)(1+h₂/R)))``, arc ``s = 2R·asin(s₀/2R)``,
  ``R = R_α = MN/(M sin²α + N cos²α)`` at mid-line;
* ``surface="ellipsoid"`` uses ellipsoidal heights ``h`` (point ``metadata.h_ell``, else ``H + N`` with
  ``N`` = point ``metadata.zeta_m`` or the constant ``geoid_n_m``); ``surface="sealevel"`` uses the
  orthometric/normal heights ``H`` (classical sea-level distance; ignoring N shifts scale by N/R,
  ≈0.157 ppm per metre — NOAA Manual NOS NGS 5 §4.1);
* ``K`` and the arc-to-chord correction ``δ = T − t`` (chord bearing minus tangent grid bearing,
  ``t = α − γ``, γ = true − grid north) come from the geodesic between the points' geographic positions
  (TM inverse of the project E/N, :mod:`geographiclib`): exact, no series truncation.

Directions get ``+δ(station→target)``; angles ``+δ(station→front) − δ(station→rear)``; geodetic
azimuths (opt-in, ``azimuth="geodetic"``) become grid chord bearings ``α − γ + δ``.  Deflection of the
vertical, skew-normal and normal-section/geodesic terms are neglected (sub-0.01″ for lines < 30 km
except in strong deflection areas).  Priors (σ) are left unchanged.  Each reduced observation keeps an
audit record in ``metadata.reduction`` (raw value, heights, R, s, K, δ …) and is never reduced twice.
"""
from __future__ import annotations

from dataclasses import dataclass
from math import asin, atan2, cos, degrees, hypot, radians, sin, sqrt
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from .exceptions import CtrlnetError
from .geodesy import get_ellipsoid
from .projection import ProjectionSpec
from .tmcrs import tm_params

__all__ = ["ReductionError", "ReductionOptions", "tm_projection_spec", "radius_in_azimuth",
           "slope_to_arc", "LineGeometry", "line_geometry", "reduce_observations",
           "reduce_project_observations", "has_raw_terrain", "SURFACES"]

SURFACES = ("ellipsoid", "sealevel")
AZIMUTH_MODES = ("skip", "geodetic")
RAW_KEYS = ("zenith_deg", "hi_m", "ht_m", "distance_type")


class ReductionError(CtrlnetError, ValueError):
    """Observations cannot be reduced (all problems listed)."""


@dataclass(frozen=True)
class ReductionOptions:
    surface: str = "ellipsoid"
    refraction_k: float = 0.13
    geoid_n_m: Optional[float] = None
    to_grid: bool = True
    arc_to_chord: bool = True
    azimuth: str = "skip"

    def __post_init__(self) -> None:
        if self.surface not in SURFACES:
            raise ReductionError(f"surface 只能是 {SURFACES}")
        if self.azimuth not in AZIMUTH_MODES:
            raise ReductionError(f"azimuth 只能是 {AZIMUTH_MODES}")
        if not -1.0 < float(self.refraction_k) < 1.0:
            raise ReductionError("折光系数 k 须在 (−1, 1) 内")
        if self.geoid_n_m is not None and not abs(float(self.geoid_n_m)) < 200.0:
            raise ReductionError("高程异常/大地水准面差距须在 ±200 m 内")

    @classmethod
    def from_mapping(cls, data: Optional[Mapping[str, Any]]) -> "ReductionOptions":
        data = dict(data or {})
        n = data.get("geoid_n_m")
        return cls(surface=str(data.get("surface") or "ellipsoid"),
                   refraction_k=float(0.13 if data.get("refraction_k") in (None, "") else data["refraction_k"]),
                   geoid_n_m=None if n in (None, "") else float(n),
                   to_grid=bool(data.get("to_grid", True)), arc_to_chord=bool(data.get("arc_to_chord", True)),
                   azimuth=str(data.get("azimuth") or "skip"))

    def as_dict(self) -> Dict[str, Any]:
        return {"surface": self.surface, "refraction_k": self.refraction_k, "geoid_n_m": self.geoid_n_m,
                "to_grid": self.to_grid, "arc_to_chord": self.arc_to_chord, "azimuth": self.azimuth}


def tm_projection_spec(crs: Any) -> ProjectionSpec:
    p = tm_params(crs)
    if p is None:
        raise ReductionError(f"CRS {crs!r} 不是支持的横轴墨卡托投影（UTM EPSG:326xx/327xx、CGCS2000 3° 带 "
                             "EPSG:4513–4554、MGA EPSG:28348–28358/7846–7859），无法归算至投影面")
    return ProjectionSpec(central_meridian=p["cm"], ellipsoid=p["ellipsoid"], zone_width=p["zone_width"],
                          scale_factor=p["k0"], false_easting=p["fe"], false_northing=p["fn"],
                          convention="utm" if p["zone_width"] == 6.0 else "gauss", name=p["crs"])


def radius_in_azimuth(lat_deg: float, azimuth_deg: float, ellipsoid: Any = "CGCS2000") -> float:
    """Euler radius ``R_α = MN / (M sin²α + N cos²α)`` (m)."""
    ell = get_ellipsoid(ellipsoid)
    s = sin(radians(lat_deg))
    w = sqrt(1.0 - ell.e2 * s * s)
    m = ell.a * (1.0 - ell.e2) / w ** 3
    n = ell.a / w
    a = radians(azimuth_deg)
    return m * n / (m * sin(a) ** 2 + n * cos(a) ** 2)


def slope_to_arc(slope_m: float, *, radius_m: float, h_inst_m: float, h_target_m: Optional[float] = None,
                 zenith_deg: Optional[float] = None, refraction_k: float = 0.13,
                 horizontal: bool = False) -> Dict[str, float]:
    """Measured distance -> arc on the reference surface (sphere of radius ``radius_m``).

    ``zenith_deg`` given: Δh from the zenith (refraction-corrected); else ``h_target_m`` is needed.
    ``horizontal=True``: the value is already a horizontal distance at the mean axis height.
    Returns ``dh_m``, ``horizontal_m`` (√(S²−Δh²)), ``chord0_m`` (zero-height chord) and ``arc_m``.
    """
    S, R = float(slope_m), float(radius_m)
    if not S > 0.0:
        raise ReductionError("距离必须为正")
    h1 = float(h_inst_m)
    if horizontal:
        if h_target_m is None:
            raise ReductionError("平距归算需要两端高程")
        hm = 0.5 * (h1 + float(h_target_m))
        c0 = S / (1.0 + hm / R)
        return {"dh_m": 0.0, "horizontal_m": S, "chord0_m": c0, "arc_m": 2.0 * R * asin(c0 / (2.0 * R))}
    if zenith_deg is not None:
        z = float(zenith_deg)
        if not 0.0 < z < 180.0:
            raise ReductionError(f"天顶距 {z}° 超出 (0°, 180°)")
        zg = radians(z) + float(refraction_k) * S / (2.0 * R)
        h2 = sqrt((R + h1) ** 2 + S * S + 2.0 * (R + h1) * S * cos(zg)) - R
    elif h_target_m is None:
        raise ReductionError("斜距归算需要天顶距或两端高程")
    else:
        h2 = float(h_target_m)
    dh = h2 - h1
    if abs(dh) >= S:
        raise ReductionError(f"高差 {dh:.3f} m 不小于斜距 {S:.3f} m")
    c0 = sqrt((S * S - dh * dh) / ((1.0 + h1 / R) * (1.0 + h2 / R)))
    return {"dh_m": dh, "horizontal_m": sqrt(S * S - dh * dh), "chord0_m": c0,
            "arc_m": 2.0 * R * asin(c0 / (2.0 * R)), "h_target_m": h2}


@dataclass(frozen=True)
class LineGeometry:
    ellipsoid_m: float      # geodesic length
    azimuth_deg: float      # geodetic azimuth at the start
    grid_chord_m: float
    chord_bearing_deg: float
    line_scale: float       # K = grid chord / geodesic length
    gamma_deg: float        # meridian convergence at the start (true − grid north)
    delta_arcsec: float     # arc-to-chord δ = T − t, t = α − γ
    radius_m: float         # R_α at mid-line
    k_start: float          # point scale factors
    k_end: float


def _wrap180(x: float) -> float:
    return (x + 180.0) % 360.0 - 180.0


def line_geometry(spec: ProjectionSpec, e1: float, n1: float, e2: float, n2: float) -> LineGeometry:
    from geographiclib.geodesic import Geodesic

    ell = spec.ellipsoid_model
    lat1, lon1 = spec.inverse(e1, n1)
    lat2, lon2 = spec.inverse(e2, n2)
    inv = Geodesic(ell.a, ell.f).Inverse(lat1, lon1, lat2, lon2)
    s, az = float(inv["s12"]), float(inv["azi1"]) % 360.0
    chord = hypot(e2 - e1, n2 - n1)
    if not (s > 0.0 and chord > 0.0):
        raise ReductionError("两点重合，无法归算")
    T = degrees(atan2(e2 - e1, n2 - n1)) % 360.0
    gamma = spec.convergence(lat1, lon1)
    delta = _wrap180(T - (az - gamma)) * 3600.0
    mid = Geodesic(ell.a, ell.f).InverseLine(lat1, lon1, lat2, lon2).Position(0.5 * s)
    R = radius_in_azimuth(mid["lat2"], mid["azi2"], ell)
    return LineGeometry(s, az, chord, T, chord / s, gamma, delta, R, spec.scale(lat1, lon1), spec.scale(lat2, lon2))


# ---------------------------------------------------------------------------
# observation lists
# ---------------------------------------------------------------------------
def has_raw_terrain(observations: Sequence[Mapping[str, Any]]) -> bool:
    """True when some unreduced distance carries a zenith angle or is flagged as a slope distance."""
    return any(str(o.get("kind")) == "distance" and not (o.get("metadata") or {}).get("reduction")
               and (o.get("zenith_deg") is not None or str(o.get("distance_type") or "") == "slope")
               for o in observations)


def _heights(points: Mapping[str, Mapping[str, Any]], opts: ReductionOptions) -> Dict[str, Optional[float]]:
    out: Dict[str, Optional[float]] = {}
    for name, p in points.items():
        meta = p.get("metadata") or {}
        H = p.get("elevation_m", p.get("H"))
        N = meta.get("zeta_m", opts.geoid_n_m)
        h_ell = meta.get("h_ell")
        if opts.surface == "ellipsoid":
            if h_ell is not None:
                out[name] = float(h_ell)
            elif H is not None and N is not None:
                out[name] = float(H) + float(N)
            else:
                out[name] = None
        else:
            if H is not None:
                out[name] = float(H)
            elif h_ell is not None and N is not None:
                out[name] = float(h_ell) - float(N)
            else:
                out[name] = None
    return out


def _angle_value(obs: Mapping[str, Any]) -> Tuple[str, float]:
    if obs.get("value_rad") is not None:
        return "value_rad", float(obs["value_rad"])
    if obs.get("value_deg") is not None:
        return "value_deg", float(obs["value_deg"])
    return "", 0.0


def reduce_observations(points: Sequence[Mapping[str, Any]], observations: Sequence[Mapping[str, Any]],
                        crs: Any, options: Optional[ReductionOptions] = None) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Return ``(reduced observations, summary)``; observations without a value or already reduced pass."""
    opts = options or ReductionOptions()
    spec = tm_projection_spec(crs)
    pts = {str(p["name"]): p for p in points}
    heights = _heights(pts, opts)
    cache: Dict[Tuple[str, str], LineGeometry] = {}
    problems: List[str] = []

    def geom(a: str, b: str) -> LineGeometry:
        key = (a, b)
        if key not in cache:
            pa, pb = pts.get(a), pts.get(b)
            if pa is None or pb is None:
                raise ReductionError(f"点 {a if pa is None else b} 不在工程中")
            if None in (pa.get("E"), pa.get("N"), pb.get("E"), pb.get("N")):
                raise ReductionError(f"{a}–{b} 缺少平面坐标")
            cache[key] = line_geometry(spec, float(pa["E"]), float(pa["N"]), float(pb["E"]), float(pb["N"]))
        return cache[key]

    out: List[Dict[str, Any]] = []
    rows: List[Dict[str, Any]] = []
    counts = {"distance": 0, "direction": 0, "angle": 0, "azimuth": 0, "skipped": 0, "already": 0}
    for idx, src in enumerate(observations):
        obs = {k: (dict(v) if isinstance(v, dict) else v) for k, v in src.items()}
        kind = str(obs.get("kind") or obs.get("type") or "")
        meta = dict(obs.get("metadata") or {})
        label = str(obs.get("id") or f"#{idx + 1}")
        if meta.get("reduction"):
            counts["already"] += 1
            out.append(obs)
            continue
        try:
            if kind == "distance" and obs.get("value_m") is not None:
                a, b = str(obs.get("from", obs.get("frm"))), str(obs.get("to"))
                g = geom(a, b)
                ha, hb = heights.get(a), heights.get(b)
                hi, ht = float(obs.get("hi_m") or 0.0), float(obs.get("ht_m") or 0.0)
                zen = obs.get("zenith_deg")
                slope = zen is not None or str(obs.get("distance_type") or "") == "slope"
                need = [n for n, h in ((a, ha), (b, hb)) if h is None and not (zen is not None and n == b)]
                if need:
                    kind_h = "大地高（h_ell，或 H + 高程异常 zeta_m / --geoid-n）" if opts.surface == "ellipsoid" else "高程 H"
                    raise ReductionError(f"缺少 {', '.join(need)} 的{kind_h}")
                raw = float(obs["value_m"])
                red = slope_to_arc(raw, radius_m=g.radius_m, h_inst_m=ha + hi,
                                   h_target_m=None if hb is None else hb + ht,
                                   zenith_deg=None if zen is None else float(zen),
                                   refraction_k=opts.refraction_k, horizontal=not slope)
                value = red["arc_m"] * (g.line_scale if opts.to_grid else 1.0)
                obs["value_m"] = value
                rec = {"raw_value_m": raw, "input": "slope_zenith" if zen is not None else ("slope_heights" if slope else "horizontal"),
                       "h_inst_m": ha + hi, "dh_m": red["dh_m"], "radius_m": g.radius_m,
                       "horizontal_m": red["horizontal_m"], "arc_m": red["arc_m"],
                       "line_scale": g.line_scale if opts.to_grid else None}
                counts["distance"] += 1
                rows.append({"id": label, "kind": kind, "line": f"{a}→{b}", "raw": raw, "reduced": value,
                             "change_mm": (value - raw) * 1000.0, "line_scale": g.line_scale, "arc_m": red["arc_m"],
                             "dh_m": red["dh_m"]})
            elif kind in ("direction", "angle", "azimuth") and _angle_value(obs)[0]:
                key, raw = _angle_value(obs)
                if kind == "direction":
                    st, tg = str(obs.get("station")), str(obs.get("target"))
                    d_arcsec = geom(st, tg).delta_arcsec if opts.arc_to_chord else 0.0
                    line = f"{st}→{tg}"
                elif kind == "angle":
                    st = str(obs.get("station"))
                    rear, front = str(obs.get("backsight", obs.get("rear"))), str(obs.get("foresight", obs.get("front")))
                    d_arcsec = (geom(st, front).delta_arcsec - geom(st, rear).delta_arcsec) if opts.arc_to_chord else 0.0
                    line = f"{rear}–{st}–{front}"
                else:
                    if opts.azimuth != "geodetic":
                        counts["skipped"] += 1
                        out.append(obs)
                        continue
                    st, tg = str(obs.get("from", obs.get("station"))), str(obs.get("to", obs.get("target")))
                    g = geom(st, tg)
                    d_arcsec = -g.gamma_deg * 3600.0 + (g.delta_arcsec if opts.arc_to_chord else 0.0)
                    line = f"{st}→{tg}"
                if key == "value_rad":
                    obs[key] = raw + radians(d_arcsec / 3600.0)
                else:
                    obs[key] = (raw + d_arcsec / 3600.0) % 360.0
                rec = {"raw_" + key: raw, "correction_arcsec": d_arcsec}
                counts[kind] += 1
                rows.append({"id": label, "kind": kind, "line": line, "raw": raw, "reduced": obs[key],
                             "correction_arcsec": d_arcsec})
            else:
                counts["skipped"] += 1
                out.append(obs)
                continue
        except ReductionError as exc:
            problems.append(f"{label}：{exc}")
            out.append(obs)
            continue
        rec.update({"crs": spec.name, "surface": opts.surface, "to_grid": opts.to_grid, "arc_to_chord": opts.arc_to_chord})
        if kind == "distance" and obs.get("zenith_deg") is not None:
            rec["refraction_k"] = opts.refraction_k
        meta["reduction"] = rec
        obs["metadata"] = meta
        out.append(obs)
    if problems:
        raise ReductionError("观测归算失败（未写入）：\n" + "\n".join(problems))
    scales = [r["line_scale"] for r in rows if "line_scale" in r]
    corr = [abs(r["correction_arcsec"]) for r in rows if "correction_arcsec" in r]
    changes = [abs(r["change_mm"]) for r in rows if "change_mm" in r]
    summary: Dict[str, Any] = {"crs": spec.name, "options": opts.as_dict(), "counts": counts,
                               "line_scale_min": min(scales) if scales else None,
                               "line_scale_max": max(scales) if scales else None,
                               "max_distance_change_mm": max(changes) if changes else None,
                               "max_angular_correction_arcsec": max(corr) if corr else None,
                               "rows": rows}
    return out, summary


def reduce_project_observations(path: Any, scenario_id: Optional[str] = None, *,
                                options: Optional[ReductionOptions] = None, dry_run: bool = False) -> Dict[str, Any]:
    """Reduce a project scenario's raw observations in place (new scenario version) or preview them."""
    from .fieldio import _scenario_id
    from .store import get_scenario, load_project, update_observations

    sid = _scenario_id(path, scenario_id)
    scenario = get_scenario(path, sid)
    project = load_project(path)
    points = scenario.get("metadata", {}).get("editor_points") or project.get("points") or []
    reduced, summary = reduce_observations(points, scenario.get("observations") or [], project.get("crs"), options)
    summary.update({"scenario": sid, "dry_run": bool(dry_run)})
    if not dry_run:
        updated = update_observations(path, sid, reduced, expected_version=scenario.get("version"))
        summary["version"] = updated.get("version")
    return summary
