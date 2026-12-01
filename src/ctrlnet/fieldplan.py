"""Field observation plan and polar stakeout sheet (观测计划表 / 极坐标放样表): grid → ground.

For an instrument station, a backsight and a list of targets, the values a total station should read:

* grid bearing T (chord bearing on the projection plane) and the clockwise horizontal angle from the
  backsight ``β = (T_tg − δ_tg) − (T_bs − δ_bs)``, δ the arc-to-chord correction (the inverse of the
  ``+δ`` that :mod:`ctrlnet.reduction` applies to field directions);
* the geodesic length ``s`` (= grid distance / line scale factor K) and, with point heights, the ground
  values that :func:`ctrlnet.reduction.slope_to_arc` reduces back to ``s``:
  zero-height chord ``c₀ = 2R·sin(s/2R)``; horizontal distance at the mean axis height
  ``D = c₀·(1 + h̄/R)``; slope distance ``S = √(c₀²(1 + h₁/R)(1 + h₂/R) + Δh²)`` with
  ``h₁ = H_st + hi``, ``h₂ = H_tg + ht``, ``Δh = h₂ − h₁``; geometric zenith from
  ``cos Z_g = ((R+h₂)² − (R+h₁)² − S²) / (2(R+h₁)S)`` and the reading ``Z = Z_g − k·S/(2R)``
  (refraction coefficient k).

Heights follow :mod:`ctrlnet.reduction` (surface ``ellipsoid``: ``h_ell`` or ``H + ζ``; ``sealevel``: H).
Without a supported transverse-Mercator CRS the sheet falls back to plane values (K = 1, δ = 0, R = 6371 km)
and says so. Everything is a pure function of the coordinates; nothing is written to the project.
"""

from __future__ import annotations

from math import acos, atan2, degrees, hypot, sin, sqrt
from typing import Any, Dict, List, Mapping, Optional, Sequence

from .reduction import ReductionError, ReductionOptions, _heights, line_geometry, tm_projection_spec

PLANE_RADIUS_M = 6371000.0


class PlanError(ValueError):
    pass


def dms(deg: Optional[float], digits: int = 1) -> str:
    """360-degree value → ddd°mm′ss.s″ (field book style)."""
    if deg is None:
        return "—"
    x = deg % 360.0
    d = int(x)
    m_full = (x - d) * 60.0
    m = int(m_full)
    s = round((m_full - m) * 60.0, digits)
    if s >= 60.0:
        s -= 60.0
        m += 1
    if m >= 60:
        m -= 60
        d = (d + 1) % 360
    width = 2 if digits <= 0 else 3 + digits
    return f"{d:d}°{m:02d}′{s:0{width}.{max(digits, 0)}f}″"


def _wrap360(x: float) -> float:
    return x % 360.0


class _Geometry:
    def __init__(self, points: Sequence[Mapping[str, Any]], crs: Any, options: ReductionOptions):
        self.pts = {str(p.get("name") or p.get("id")): p for p in points}
        self.opts = options
        self.heights = _heights(self.pts, options)
        try:
            self.spec = tm_projection_spec(crs)
            self.note = None
        except ReductionError:
            self.spec = None
            self.note = (f"CRS {crs!r} 不是支持的横轴墨卡托投影：按平面计算（K = 1、δ = 0、R = 6371 km），"
                         "地面距离未做投影改正")

    def xy(self, name: str):
        p = self.pts.get(name)
        if p is None:
            raise PlanError(f"点 {name} 不在工程中")
        if p.get("E") is None or p.get("N") is None:
            raise PlanError(f"点 {name} 缺少平面坐标")
        return float(p["E"]), float(p["N"])

    def line(self, a: str, b: str) -> Dict[str, float]:
        (e1, n1), (e2, n2) = self.xy(a), self.xy(b)
        if hypot(e2 - e1, n2 - n1) <= 0.0:
            raise PlanError(f"{a} 与 {b} 坐标重合")
        if self.spec is not None:
            g = line_geometry(self.spec, e1, n1, e2, n2)
            return {"T": g.chord_bearing_deg, "grid": g.grid_chord_m, "s": g.ellipsoid_m, "K": g.line_scale,
                    "delta": g.delta_arcsec, "R": g.radius_m}
        d = hypot(e2 - e1, n2 - n1)
        return {"T": degrees(atan2(e2 - e1, n2 - n1)) % 360.0, "grid": d, "s": d, "K": 1.0, "delta": 0.0,
                "R": PLANE_RADIUS_M}


def ground_values(s: float, R: float, h1: Optional[float], h2: Optional[float], k: float) -> Dict[str, Optional[float]]:
    """Geodesic length s → horizontal D, slope S, zenith reading Z (inverse of reduction.slope_to_arc)."""
    c0 = 2.0 * R * sin(s / (2.0 * R))
    if h1 is None or h2 is None:
        return {"chord0_m": c0, "horizontal_m": None, "slope_m": None, "zenith_deg": None, "dh_m": None}
    D = c0 * (1.0 + 0.5 * (h1 + h2) / R)
    dh = h2 - h1
    S = sqrt(c0 * c0 * (1.0 + h1 / R) * (1.0 + h2 / R) + dh * dh)
    cz = ((R + h2) ** 2 - (R + h1) ** 2 - S * S) / (2.0 * (R + h1) * S)
    zg = acos(max(-1.0, min(1.0, cz)))
    Z = degrees(zg - k * S / (2.0 * R))
    return {"chord0_m": c0, "horizontal_m": D, "slope_m": S, "zenith_deg": Z, "dh_m": dh}


def polar_sheet(points: Sequence[Mapping[str, Any]], station: str, backsight: str, targets: Sequence[str], *,
                crs: Any, hi: float = 0.0, ht: float = 0.0, options: Optional[ReductionOptions] = None) -> Dict[str, Any]:
    """Polar stakeout / observation sheet from ``station`` oriented on ``backsight`` (rows include the backsight)."""
    opts = options or ReductionOptions()
    geo = _Geometry(points, crs, opts)
    if station == backsight:
        raise PlanError("后视点不能与测站相同")
    geo.xy(station)
    bs = geo.line(station, backsight)
    h_st = geo.heights.get(station)
    rows: List[Dict[str, Any]] = []
    seen = set()
    for tg in [backsight] + [t for t in targets if t not in (station, backsight)]:
        if tg in seen:
            continue
        seen.add(tg)
        ln = bs if tg == backsight else geo.line(station, tg)
        beta = _wrap360((ln["T"] - ln["delta"] / 3600.0) - (bs["T"] - bs["delta"] / 3600.0))
        h_tg = geo.heights.get(tg)
        gv = ground_values(ln["s"], ln["R"], None if h_st is None else h_st + hi, None if h_tg is None else h_tg + ht,
                           opts.refraction_k)
        rows.append({"target": tg, "backsight": tg == backsight, "grid_bearing_deg": ln["T"],
                     "grid_bearing_dms": dms(ln["T"]), "angle_deg": beta, "angle_dms": dms(beta),
                     "grid_m": ln["grid"], "geodesic_m": ln["s"], "line_scale": ln["K"], "delta_arcsec": ln["delta"],
                     "radius_m": ln["R"], "horizontal_m": gv["horizontal_m"], "slope_m": gv["slope_m"],
                     "zenith_deg": gv["zenith_deg"], "zenith_dms": dms(gv["zenith_deg"]), "dh_m": gv["dh_m"],
                     "height_m": h_tg})
    missing = [r["target"] for r in rows if r["horizontal_m"] is None]
    notes = [geo.note] if geo.note else []
    if h_st is None or missing:
        kind = "大地高（h_ell，或 H + 高程异常 zeta_m / geoid_n）" if opts.surface == "ellipsoid" else "高程 H"
        notes.append(f"缺少 {', '.join(([station] if h_st is None else []) + [m for m in missing if m != station])} 的{kind}："
                     "只给出方位、水平角和网格/椭球距离，不给地面平距、斜距和天顶距")
    return {"station": station, "backsight": backsight, "hi_m": hi, "ht_m": ht, "station_height_m": h_st,
            "crs": getattr(geo.spec, "name", None), "options": opts.as_dict(), "rows": rows, "notes": notes}


def observation_plan(points: Sequence[Mapping[str, Any]], observations: Sequence[Mapping[str, Any]], *, crs: Any,
                     hi: float = 0.0, ht: float = 0.0, options: Optional[ReductionOptions] = None) -> Dict[str, Any]:
    """Per occupied station of the scenario's planar observations: targets to observe, oriented on the
    first fixed target (else the first target alphabetically)."""
    names = {str(p.get("name") or p.get("id")) for p in points}
    fixed = {str(p.get("name") or p.get("id")) for p in points if p.get("fixed") or p.get("role") == "fixed"}
    targets: Dict[str, set] = {}
    for o in observations:
        if o.get("enabled") is False:
            continue
        kind = str(o.get("kind") or o.get("type") or "")
        if kind == "distance":
            a, b = str(o.get("from")), str(o.get("to"))
            targets.setdefault(a, set()).add(b)
        elif kind == "angle":
            st = str(o.get("station"))
            targets.setdefault(st, set()).update({str(o.get("rear", o.get("backsight"))), str(o.get("front", o.get("foresight")))})
        elif kind in ("direction", "azimuth"):
            st = str(o.get("station", o.get("from")))
            targets.setdefault(st, set()).add(str(o.get("target", o.get("to"))))
    stations = []
    for st in sorted(targets):
        tg = sorted(t for t in targets[st] if t in names and t != st)
        if st not in names or not tg:
            continue
        bs = next((t for t in tg if t in fixed), tg[0])
        stations.append(polar_sheet(points, st, bs, tg, crs=crs, hi=hi, ht=ht, options=options))
    if not stations:
        raise PlanError("方案中没有平面观测（距离 / 角度 / 方向），无法生成观测计划")
    return {"stations": stations, "n_stations": len(stations), "n_rows": sum(len(s["rows"]) for s in stations)}


def plan_csv(plan: Mapping[str, Any]) -> str:
    import csv
    import io
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["station", "backsight", "target", "grid_bearing_deg", "grid_bearing_dms", "angle_from_bs_deg",
                "angle_from_bs_dms", "grid_m", "geodesic_m", "line_scale", "arc_to_chord_arcsec", "horizontal_m",
                "slope_m", "zenith_deg", "zenith_dms", "hi_m", "ht_m"])

    def f(v, d):
        return "" if v is None else f"{v:.{d}f}"
    for st in plan["stations"]:
        for r in st["rows"]:
            w.writerow([st["station"], st["backsight"], r["target"], f(r["grid_bearing_deg"], 8), r["grid_bearing_dms"],
                        f(r["angle_deg"], 8), r["angle_dms"], f(r["grid_m"], 4), f(r["geodesic_m"], 4),
                        f(r["line_scale"], 9), f(r["delta_arcsec"], 3), f(r["horizontal_m"], 4), f(r["slope_m"], 4),
                        f(r["zenith_deg"], 8), r["zenith_dms"] if r["zenith_deg"] is not None else "", st["hi_m"], st["ht_m"]])
    return buf.getvalue()


def plan_markdown(plan: Mapping[str, Any], title: str = "外业观测计划 / 放样表") -> str:
    def f(v, d):
        return "—" if v is None else f"{v:.{d}f}"
    lines = [f"# {title}", ""]
    first = plan["stations"][0]
    o = first["options"]
    lines += [f"CRS：{first['crs'] or '平面（未做投影改正）'}；归算面 {o['surface']}；折光系数 k = {o['refraction_k']}；"
              f"仪器高 hi = {first['hi_m']} m，目标高 ht = {first['ht_m']} m。水平角为自后视方向顺时针的读数"
              "（已扣除弧弦改正 δ），平距为两轴平均高程处的水平距离，天顶距含折光。", ""]
    for st in plan["stations"]:
        lines += [f"## 测站 {st['station']}（后视 {st['backsight']}）", ""]
        lines += [f"> {n}" for n in st["notes"]] + ([""] if st["notes"] else [])
        lines += ["| 目标 | 网格方位角 | 水平角（自后视） | 网格距离 (m) | 平距 (m) | 斜距 (m) | 天顶距 |", "|---|---|---|---|---|---|---|"]
        for r in st["rows"]:
            lines.append(f"| {r['target']}{'（后视）' if r['backsight'] else ''} | {r['grid_bearing_dms']} | {r['angle_dms']} | "
                         f"{f(r['grid_m'], 4)} | {f(r['horizontal_m'], 4)} | {f(r['slope_m'], 4)} | "
                         f"{r['zenith_dms'] if r['zenith_deg'] is not None else '—'} |")
        lines.append("")
    return "\n".join(lines)


def project_plan(path: Any, scenario_id: Optional[str] = None, *, station: Optional[str] = None,
                 backsight: Optional[str] = None, targets: Optional[Sequence[str]] = None, hi: float = 0.0,
                 ht: float = 0.0, refraction_k: float = 0.13, surface: str = "auto", geoid_n_m: Optional[float] = None,
                 fallback_heights: Optional[Mapping[str, float]] = None) -> Dict[str, Any]:
    """Observation plan of a project scenario, or a stakeout sheet when ``station`` is given.

    Points come from the scenario editor / project (as for the reduction); ``fallback_heights`` (e.g. DEM
    elevations of the dashboard) fill missing H and are reported. ``surface="auto"`` → ellipsoid when some point
    has ``h_ell`` / ``zeta_m`` or ``geoid_n_m`` is given, else sea level.
    """
    from .fieldio import _scenario_id
    from .store import get_scenario, load_project

    sid = _scenario_id(path, scenario_id)
    scenario = get_scenario(path, sid)
    project = load_project(path)
    points = [dict(p) for p in (scenario.get("metadata", {}).get("editor_points") or project.get("points") or [])]
    filled = []
    for p in points:
        if p.get("elevation_m") is None and p.get("H") is not None:
            p["elevation_m"] = p["H"]  # reduction._heights reads elevation_m first (a None key would hide H)
        if p.get("elevation_m") is None and p.get("H") is None and fallback_heights:
            h = fallback_heights.get(str(p.get("name")))
            if h is not None:
                p["elevation_m"] = float(h)
                filled.append(str(p.get("name")))
    if surface == "auto":
        has_ell = geoid_n_m is not None or any((p.get("metadata") or {}).get(k) is not None
                                               for p in points for k in ("h_ell", "zeta_m"))
        surface = "ellipsoid" if has_ell else "sealevel"
    try:
        opts = ReductionOptions(surface=surface, refraction_k=float(refraction_k), geoid_n_m=geoid_n_m)
    except ReductionError as exc:
        raise PlanError(str(exc)) from exc
    crs = project.get("crs")
    if station:
        if not backsight:
            raise PlanError("放样表需要后视点 backsight")
        names = [str(p.get("name")) for p in points]
        tg = list(targets) if targets else [n for n in names if n not in (station, backsight)]
        plan = {"stations": [polar_sheet(points, station, backsight, tg, crs=crs, hi=hi, ht=ht, options=opts)]}
        plan.update(n_stations=1, n_rows=len(plan["stations"][0]["rows"]), mode="stakeout")
    else:
        plan = observation_plan(points, scenario.get("observations") or [], crs=crs, hi=hi, ht=ht, options=opts)
        plan["mode"] = "plan"
    plan.update(scenario=sid, surface=surface, heights_from_fallback=filled)
    if filled:
        for st in plan["stations"]:
            st["notes"].append("高程取自 DEM（工程点无高程）：" + ", ".join(filled) + "；放样前请用实测高程复核")
    return plan
