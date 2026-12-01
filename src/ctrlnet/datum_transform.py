"""Datum transformation of whole projects and common-point estimation (on top of :mod:`ctrlnet.helmert`).

* :func:`parse_common_points` — CSV of common points: ``name, xs, ys, zs, xt, yt, zt`` (geocentric, m) or
  ``name, lat_s, lon_s, h_s, lat_t, lon_t, h_t`` (degrees / m on the given source / target ellipsoids), optional
  ``w`` (weight) or ``sigma_mm``.
* :func:`estimate_from_text` — Helmert 7p / 3p (PV or CF, small-angle or exact, optional centroid pivot) with
  residuals (XYZ and local ENU), σ0, parameter σ and correlations; :func:`estimate_markdown` renders a report.
* :func:`transform_project` — applies a :class:`~ctrlnet.helmert.Helmert` to every point of a project (geocentric via
  ``metadata.ecef``, lat/lon/h or TM E/N + h) and to 3-D GNSS baselines (ΔX' = M·R·ΔX, C' = (MR)·C·(MR)ᵀ), and
  writes a **new** project file (never in place) with ``metadata.datum_transformations`` recording what was done.
"""
from __future__ import annotations

import csv
import io
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np

from .exceptions import CtrlnetError
from .helmert import (
    Helmert, HelmertError, estimate_transformation, geocentric_to_geodetic, geodetic_to_geocentric,
)

__all__ = ["DatumTransformError", "parse_common_points", "estimate_from_text", "estimate_markdown",
           "transform_project", "REVERSE_METHODS"]

REVERSE_METHODS = ("exact", "approximate", "transpose")
_SRC_XYZ = (("xs", "x_s", "src_x", "x1"), ("ys", "y_s", "src_y", "y1"), ("zs", "z_s", "src_z", "z1"))
_DST_XYZ = (("xt", "x_t", "dst_x", "x2"), ("yt", "y_t", "dst_y", "y2"), ("zt", "z_t", "dst_z", "z2"))
_SRC_GEO = (("lat_s", "lats", "src_lat", "lat1"), ("lon_s", "lons", "src_lon", "lon1"), ("h_s", "hs", "src_h", "h1"))
_DST_GEO = (("lat_t", "latt", "dst_lat", "lat2"), ("lon_t", "lont", "dst_lon", "lon2"), ("h_t", "ht", "dst_h", "h2"))


class DatumTransformError(CtrlnetError, ValueError):
    """Common points or a project cannot be transformed (all problems listed)."""


def _pick(row: Mapping[str, str], names: Sequence[str]) -> Optional[str]:
    for n in names:
        if row.get(n) not in (None, ""):
            return row[n]
    return None


def parse_common_points(text: str, *, src_ellipsoid: Any = "WGS84", dst_ellipsoid: Any = "WGS84"
                        ) -> Tuple[List[str], np.ndarray, np.ndarray, Optional[np.ndarray]]:
    """Return ``(names, src (n,3), dst (n,3), weights or None)`` in geocentric metres."""
    lines = [ln for ln in text.lstrip("\ufeff").splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
    if len(lines) < 2:
        raise DatumTransformError("公共点 CSV 需表头 + 至少一行")
    try:
        dialect = csv.Sniffer().sniff(lines[0], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    reader = csv.DictReader(io.StringIO("\n".join(lines)), dialect=dialect)
    reader.fieldnames = [str(h).strip().lower() for h in reader.fieldnames or []]
    names: List[str] = []
    src: List[List[float]] = []
    dst: List[List[float]] = []
    weights: List[float] = []
    problems: List[str] = []
    for i, raw in enumerate(reader, start=2):
        row = {k: (v.strip() if isinstance(v, str) else v) for k, v in raw.items() if k}
        try:
            name = row.get("name") or row.get("point") or row.get("id") or f"P{i - 1}"
            pair = []
            for xyz, geo, ell, side in ((_SRC_XYZ, _SRC_GEO, src_ellipsoid, "源"), (_DST_XYZ, _DST_GEO, dst_ellipsoid, "目标")):
                vals = [_pick(row, a) for a in xyz]
                if all(v is not None for v in vals):
                    pair.append([float(v) for v in vals])
                    continue
                g = [_pick(row, a) for a in geo]
                if g[0] is None or g[1] is None:
                    raise ValueError(f"缺少{side}坐标（xs/ys/zs… 或 lat_s/lon_s/h_s…）")
                pair.append(list(geodetic_to_geocentric(float(g[0]), float(g[1]), float(g[2] or 0.0), ell)))
            if not all(math.isfinite(v) for p in pair for v in p):
                raise ValueError("坐标须为有限数")
            w = _pick(row, ("w", "weight"))
            sig = _pick(row, ("sigma_mm", "sigma"))
            weights.append(float(w) if w is not None else (1.0 / (float(sig) / 1000.0) ** 2 if sig is not None else 1.0))
            if not weights[-1] > 0:
                raise ValueError("权须为正")
            names.append(str(name))
            src.append(pair[0])
            dst.append(pair[1])
        except (ValueError, TypeError) as exc:
            problems.append(f"第 {i} 行：{exc}")
    if problems:
        raise DatumTransformError("公共点 CSV 有误：\n" + "\n".join(problems))
    if len(set(names)) != len(names):
        raise DatumTransformError("公共点点名重复")
    w_arr = np.asarray(weights)
    return names, np.asarray(src), np.asarray(dst), (None if np.all(w_arr == 1.0) else w_arr)


def estimate_from_text(text: str, *, model: str = "7p", convention: str = "position_vector", exact: bool = False,
                       pivot: Any = None, src_ellipsoid: Any = "WGS84", dst_ellipsoid: Any = "WGS84") -> Dict[str, Any]:
    names, src, dst, w = parse_common_points(text, src_ellipsoid=src_ellipsoid, dst_ellipsoid=dst_ellipsoid)
    try:
        est = estimate_transformation(src, dst, model=model, convention=convention, exact=exact, pivot=pivot,
                                      weights=w, names=names, enu_ellipsoid=dst_ellipsoid)
    except HelmertError as exc:
        raise DatumTransformError(str(exc)) from exc
    out = est.as_dict()
    out.update({"src_ellipsoid": str(src_ellipsoid), "dst_ellipsoid": str(dst_ellipsoid), "weighted": w is not None})
    out["markdown"] = estimate_markdown(out)
    return out


def _f(v: Any, d: int) -> str:
    return "—" if v is None else f"{float(v):.{d}f}"


def estimate_markdown(result: Mapping[str, Any], *, title: str = "坐标基准转换参数估计") -> str:
    p = result["parameters"]
    sig = result.get("sigma") or {}
    lines = [f"# {title}", "",
             f"- 方法：{p.get('method')}；旋转约定：{p.get('convention')}；旋转矩阵："
             f"{'严密（X→Y→Z 复合旋转）' if result.get('exact_rotation') else '小角近似（EPSG 定义）'}",
             f"- 公共点 {result['n_points']}，多余观测 {result['dof']}，单位权中误差 σ0 = {_f(result['sigma0_mm'], 2)} mm，"
             f"三维残差 RMS {_f(result.get('rms_3d_mm'), 2)} mm、最大 {_f(result.get('max_3d_mm'), 2)} mm",
             ""]
    if p.get("pivot"):
        lines += [f"- 旋转中心（Molodensky–Badekas pivot）：{', '.join(f'{v:.3f}' for v in p['pivot'])} m", ""]
    lines += ["| 参数 | 值 | 中误差 | 单位 |", "|---|---:|---:|---|"]
    digits = {"m": 4, "arcsec": 5, "ppm": 5}
    for k in ("tx", "ty", "tz", "rx", "ry", "rz", "ds"):
        unit = p["units"][k]
        lines.append(f"| {k} | {p[k]:.{digits[unit]}f} | {_f(sig.get(k), digits[unit]) if k in sig else '（未估计）'} | {unit} |")
    lines += ["", "| 点 | vX/mm | vY/mm | vZ/mm | vE/mm | vN/mm | vU/mm | |v|/mm |", "|---|---:|---:|---:|---:|---:|---:|---:|"]
    for r in result["residuals"]:
        lines.append(f"| {r['name']} | {r['vx_mm']:.2f} | {r['vy_mm']:.2f} | {r['vz_mm']:.2f} | {_f(r.get('ve_mm'), 2)} | "
                     f"{_f(r.get('vn_mm'), 2)} | {_f(r.get('vu_mm'), 2)} | {r['v3d_mm']:.2f} |")
    est = result.get("estimated") or []
    corr = result.get("correlation") or []
    if len(est) > 1 and corr:
        lines += ["", "参数相关系数：", "", "| | " + " | ".join(est) + " |", "|---|" + "---:|" * len(est)]
        for k, row in zip(est, corr):
            lines.append(f"| {k} | " + " | ".join(f"{v:.3f}" for v in row) + " |")
    lines += ["", "残差 = 目标坐标 − 转换后源坐标；源坐标视为无误差；σ0² = vᵀPv / (3n − u)。"
              " 参数可用于 `ctrlnet helmert project` 或面板“应用到本工程（预览）”。", ""]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# projects
# ---------------------------------------------------------------------------
def _ellipsoid_for(crs: Any, override: Any) -> str:
    from .tmcrs import tm_params
    if override:
        return str(override)
    p = tm_params(crs)
    return p["ellipsoid"] if p else "WGS84"


def transform_project(path: Any, helmert: Helmert, *, out_path: Any = None, reverse: bool = False,
                      method: str = "exact", exact: bool = False, epoch: Optional[float] = None,
                      target_crs: Optional[str] = None, source_ellipsoid: Any = None, target_ellipsoid: Any = None,
                      dry_run: bool = False, overwrite: bool = False) -> Dict[str, Any]:
    """Transform every point (and 3-D GNSS baseline) of a project; write a new project unless ``dry_run``."""
    from .store import load_project, save_project
    from .tmcrs import tm_forward, tm_inverse, tm_params

    if method not in REVERSE_METHODS:
        raise DatumTransformError(f"method 只能是 {REVERSE_METHODS}")
    project = load_project(path)
    src_crs = project.get("crs")
    dst_crs = target_crs or src_crs
    src_tm, dst_tm = tm_params(src_crs), tm_params(dst_crs)
    src_ell, dst_ell = _ellipsoid_for(src_crs, source_ellipsoid), _ellipsoid_for(dst_crs, target_ellipsoid)
    if dst_tm is None and dst_crs not in (None, "") and str(dst_crs).upper() != "LOCAL":
        raise DatumTransformError(f"目标 CRS {dst_crs} 不是支持的横轴墨卡托投影（UTM / CGCS2000 3° / MGA）")

    def fwd(v: np.ndarray) -> np.ndarray:
        return helmert.reverse(v, method=method, exact=exact, epoch=epoch) if reverse else helmert.apply(v, exact=exact, epoch=epoch)

    rows: List[Dict[str, Any]] = []
    problems: List[str] = []
    no_height: List[str] = []
    new_points: List[Dict[str, Any]] = []
    for p in project.get("points") or []:
        meta = dict(p.get("metadata") or {})
        name = str(p["name"])
        try:
            h = meta.get("h_ell")
            if h is None and p.get("elevation_m") is not None:
                h = float(p["elevation_m"]) + float(meta.get("zeta_m") or 0.0)
            if h is None:
                h = 0.0
                no_height.append(name)
            if meta.get("ecef") is not None:
                xs = np.asarray(meta["ecef"], dtype=float)
            elif p.get("lat") is not None and p.get("lon") is not None:
                xs = geodetic_to_geocentric(float(p["lat"]), float(p["lon"]), float(h), src_ell)
            elif src_tm is not None:
                lat, lon = tm_inverse(float(p["E"]), float(p["N"]), src_tm)
                xs = geodetic_to_geocentric(lat, lon, float(h), src_ell)
            else:
                raise ValueError("无地心/经纬度坐标且工程 CRS 不是横轴墨卡托，无法转换")
            xt = fwd(xs)
            lat_t, lon_t, h_t = geocentric_to_geodetic(xt, dst_ell)
            if dst_tm is not None:
                e_t, n_t = tm_forward(lat_t, lon_t, dst_tm)
            else:
                e_t, n_t = float(p["E"]), float(p["N"])
            q = dict(p)
            q.update({"E": e_t, "N": n_t, "lat": lat_t, "lon": lon_t})
            meta["h_ell"] = h_t
            if meta.get("ecef") is not None:
                meta["ecef"] = [float(v) for v in xt]
            if meta.get("zeta_m") is not None and p.get("elevation_m") is not None:
                meta["zeta_m"] = h_t - float(p["elevation_m"])  # same geoid, new ellipsoid: ζ' = h' − H
            q["metadata"] = meta
            new_points.append(q)
            rows.append({"name": name, "E": p.get("E"), "N": p.get("N"), "h": h, "E_new": e_t, "N_new": n_t, "h_new": h_t,
                         "dE_m": None if p.get("E") is None else e_t - float(p["E"]),
                         "dN_m": None if p.get("N") is None else n_t - float(p["N"]), "dh_m": h_t - float(h),
                         "X": float(xs[0]), "Y": float(xs[1]), "Z": float(xs[2]),
                         "X_new": float(xt[0]), "Y_new": float(xt[1]), "Z_new": float(xt[2])})
        except (ValueError, TypeError, HelmertError) as exc:
            problems.append(f"{name}：{exc}")
    if problems:
        raise DatumTransformError("坐标转换失败（未写入）：\n" + "\n".join(problems))
    # 3-D GNSS baselines: rotate + scale (translations cancel)
    h_eff = helmert.at_epoch(epoch)
    mr = h_eff.matrix(exact=exact)
    if reverse:
        mr = np.linalg.inv(mr) if method == "exact" else (
            h_eff.negated().matrix(exact=exact) if method == "approximate" else mr.T / (1.0 + h_eff.ds * 1e-6) ** 2)
    n_gnss = 0
    scenarios = []
    for sc in project.get("scenarios") or []:
        sc = dict(sc)
        obs_out = []
        for o in sc.get("observations") or []:
            o = dict(o)
            if str(o.get("kind")) == "gnss3d" and all(o.get(k) is not None for k in ("dX", "dY", "dZ")):
                v = mr @ np.array([o["dX"], o["dY"], o["dZ"]], dtype=float)
                o["dX"], o["dY"], o["dZ"] = (float(x) for x in v)
                if o.get("cov") is not None:
                    o["cov"] = (mr @ np.asarray(o["cov"], dtype=float) @ mr.T).tolist()
                n_gnss += 1
            obs_out.append(o)
        sc["observations"] = obs_out
        scenarios.append(sc)
    record = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "helmert": helmert.as_dict(),
              "direction": "reverse" if reverse else "forward", "reverse_method": method if reverse else None,
              "exact_rotation": bool(exact), "epoch": epoch, "source_crs": src_crs, "target_crs": dst_crs,
              "source_ellipsoid": src_ell, "target_ellipsoid": dst_ell, "points": len(new_points),
              "gnss3d_baselines": n_gnss, "source_project": str(path),
              "points_without_height": no_height}
    shifts = [math.hypot(r["dE_m"], r["dN_m"]) for r in rows if r["dE_m"] is not None]
    summary: Dict[str, Any] = {"record": record, "rows": rows, "dry_run": bool(dry_run),
                               "max_horizontal_shift_m": max(shifts) if shifts else None,
                               "warnings": ([f"以下点无高程/大地高，按 h = 0 转换（平面影响通常可忽略）：{', '.join(no_height)}"]
                                            if no_height else [])}
    if any((o.get("metadata") or {}).get("reduction") for sc in scenarios for o in sc["observations"]) and dst_crs != src_crs:
        summary["warnings"].append("工程含已归算至原投影面的观测（metadata.reduction）；更换 CRS 后需重新归算原始观测")
    if dry_run:
        return summary
    if out_path is None:
        raise DatumTransformError("写入需要 out_path（不会原地修改工程）")
    if Path(out_path).resolve() == Path(path).resolve():
        raise DatumTransformError("out_path 不能与源工程相同（不原地修改）")
    payload = dict(project)
    payload.pop("id", None)
    payload["crs"] = dst_crs
    payload["points"] = new_points
    payload["scenarios"] = scenarios
    meta = dict(project.get("metadata") or {})
    meta["datum_transformations"] = list(meta.get("datum_transformations") or []) + [record]
    payload["metadata"] = meta
    if Path(out_path).exists() and not overwrite:
        raise DatumTransformError(f"{out_path} 已存在；如需覆盖请加 --overwrite")
    if Path(out_path).exists():
        Path(out_path).unlink()
    saved = save_project(out_path, payload)
    summary.update({"out_path": str(out_path), "project_id": saved["id"]})
    return summary
