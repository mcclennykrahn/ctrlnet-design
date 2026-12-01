"""Datum transformation of whole projects and common-point estimation (on top of :mod:`ctrlnet.helmert`).

* :func:`parse_common_points` — CSV of common points: ``name, xs, ys, zs, xt, yt, zt`` (geocentric, m) or
  ``name, lat_s, lon_s, h_s, lat_t, lon_t, h_t`` (degrees / m on the given source / target ellipsoids), optional
  target weight ``w`` / ``sigma_mm`` (``sigma_t_mm``) and source weight ``ws`` / ``sigma_s_mm``.
* :func:`estimate_from_text` — Helmert 7p / 3p (PV or CF, small-angle or exact, optional centroid pivot) with
  residuals (XYZ and local ENU), σ0, parameter σ and correlations; optional symmetric adjustment (source
  coordinates with errors, Gauss–Helmert / WTLS) and Baarda / Pope data snooping with the removed points listed;
  :func:`estimate_markdown` renders a report.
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
from .geodesy import horizontal_shift_m
from .helmert import (
    Helmert, HelmertError, estimate_transformation, geocentric_to_geodetic, geodetic_to_geocentric,
    snoop_transformation,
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


def parse_common_points(text: str, *, src_ellipsoid: Any = "WGS84", dst_ellipsoid: Any = "WGS84",
                        with_source: bool = False) -> Tuple[Any, ...]:
    """Return ``(names, src (n,3), dst (n,3), weights or None)`` in geocentric metres.

    With ``with_source=True``: ``(names, src, dst, target weights or None, source weights or None, info)``
    where ``info`` says which weights were absolute (from σ in mm, weight = 1/σ² in m⁻²)."""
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
    weights: List[Optional[float]] = []
    sweights: List[Optional[float]] = []
    abs_t: List[bool] = []
    abs_s: List[bool] = []
    problems: List[str] = []

    def weight(row: Mapping[str, str], wkeys: Sequence[str], skeys: Sequence[str]) -> Tuple[Optional[float], bool]:
        w = _pick(row, wkeys)
        if w is not None:
            return float(w), False
        sig = _pick(row, skeys)
        if sig is not None:
            if not float(sig) > 0:
                raise ValueError("中误差须为正")
            return 1.0 / (float(sig) / 1000.0) ** 2, True
        return None, False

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
            wt, at = weight(row, ("w", "weight", "wt", "w_t"), ("sigma_mm", "sigma", "sigma_t_mm", "sigma_t"))
            wsrc, asrc = weight(row, ("ws", "w_s"), ("sigma_s_mm", "sigma_s"))
            for v in (wt, wsrc):
                if v is not None and not v > 0:
                    raise ValueError("权须为正")
            weights.append(wt)
            sweights.append(wsrc)
            abs_t.append(at)
            abs_s.append(asrc)
            names.append(str(name))
            src.append(pair[0])
            dst.append(pair[1])
        except (ValueError, TypeError) as exc:
            problems.append(f"第 {i} 行：{exc}")
    if problems:
        raise DatumTransformError("公共点 CSV 有误：\n" + "\n".join(problems))
    if len(set(names)) != len(names):
        raise DatumTransformError("公共点点名重复")
    for col, label in ((weights, "目标"), (sweights, "源")):
        if any(v is not None for v in col) and any(v is None for v in col):
            raise DatumTransformError(f"{label}坐标的权 / 中误差列须每行都填（或都不填）")
    w_arr = None if weights[0] is None or all(v == 1.0 for v in weights) and not any(abs_t) else np.asarray(weights, float)
    if not with_source:
        return names, np.asarray(src), np.asarray(dst), w_arr
    s_arr = None if sweights[0] is None else np.asarray(sweights, float)
    info = {"target_weights_absolute": bool(weights[0] is not None and all(abs_t)),
            "source_weights_absolute": bool(sweights[0] is not None and all(abs_s))}
    return names, np.asarray(src), np.asarray(dst), w_arr, s_arr, info


def estimate_from_text(text: str, *, model: str = "7p", convention: str = "position_vector", exact: bool = False,
                       pivot: Any = None, src_ellipsoid: Any = "WGS84", dst_ellipsoid: Any = "WGS84",
                       symmetric: bool = False, src_sigma_mm: Optional[float] = None,
                       dst_sigma_mm: Optional[float] = None, snoop: bool = False, alpha: float = 0.001,
                       sigma_known: Optional[bool] = None) -> Dict[str, Any]:
    """Estimate from a common-points CSV.

    ``dst_sigma_mm`` / ``src_sigma_mm``: one σ for all target / source coordinates when the CSV has no weight
    columns.  ``symmetric``: source coordinates carry errors too (Gauss–Helmert / WTLS); without any source
    weights the source points get the target weights (equal precision).  ``sigma_known`` (default: all weights
    given as σ in mm) selects Baarda's w-test with σ0 = 1, otherwise Pope's τ-test with σ̂0.  ``snoop`` removes
    outlying common points iteratively at level ``alpha`` and lists them."""
    names, src, dst, w, ws, info = parse_common_points(text, src_ellipsoid=src_ellipsoid, dst_ellipsoid=dst_ellipsoid,
                                                       with_source=True)
    n = len(names)
    notes: List[str] = []
    for val, label in ((dst_sigma_mm, "目标"), (src_sigma_mm, "源")):
        if val is not None and not float(val) > 0:
            raise DatumTransformError(f"{label}坐标中误差须为正")
    if w is None and dst_sigma_mm is not None:
        w = np.full(n, 1.0 / (float(dst_sigma_mm) / 1000.0) ** 2)
        info["target_weights_absolute"] = True
    if symmetric:
        if ws is None and src_sigma_mm is not None:
            ws = np.full(n, 1.0 / (float(src_sigma_mm) / 1000.0) ** 2)
            info["source_weights_absolute"] = True
        if ws is None:
            ws = np.ones(n) if w is None else np.asarray(w, float).copy()
            info["source_weights_absolute"] = info["target_weights_absolute"]
            notes.append("源坐标未给权，按与目标坐标同精度处理")
    elif ws is not None or src_sigma_mm is not None:
        notes.append("给出了源坐标权但未选“源坐标含误差”，源坐标仍按无误差处理")
        ws = None
    if sigma_known is None:
        sigma_known = info["target_weights_absolute"] and (ws is None or info["source_weights_absolute"])
    kwargs = dict(model=model, convention=convention, exact=exact, pivot=pivot, weights=w, src_weights=ws,
                  sigma_known=bool(sigma_known), alpha=alpha, names=names, enu_ellipsoid=dst_ellipsoid)
    try:
        est = snoop_transformation(src, dst, **kwargs) if snoop else estimate_transformation(src, dst, **kwargs)
    except HelmertError as exc:
        raise DatumTransformError(str(exc)) from exc
    out = est.as_dict()
    absolute = info["target_weights_absolute"] and (ws is None or info["source_weights_absolute"])
    if absolute:
        # weights 1/σ² (m⁻²): σ̂0 is the dimensionless a-posteriori variance factor (a-priori 1), not a length
        out["variance_factor"] = out["sigma0"]
        out["sigma0_mm"] = None
    out.update({"weights_absolute": bool(absolute)})
    out.update({"src_ellipsoid": str(src_ellipsoid), "dst_ellipsoid": str(dst_ellipsoid), "weighted": w is not None,
                "sigma_known": bool(sigma_known), "snooping": bool(snoop), "n_input_points": n, "notes": notes})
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
             f"- 公共点 {result['n_points']}，多余观测 {result['dof']}，"
             + (f"验后单位权中误差 σ̂0 = {_f(result['variance_factor'], 3)}（无量纲，验前 σ0 = 1；权按给定中误差），"
                if result.get("sigma0_mm") is None and result.get("variance_factor") is not None
                else f"单位权中误差 σ0 = {_f(result['sigma0_mm'], 2)} mm，")
             + f"三维残差 RMS {_f(result.get('rms_3d_mm'), 2)} mm、最大 {_f(result.get('max_3d_mm'), 2)} mm",
             ""]
    if p.get("pivot"):
        lines += [f"- 旋转中心（Molodensky–Badekas pivot）：{', '.join(f'{v:.3f}' for v in p['pivot'])} m", ""]
    lines.append("- 平差模型：" + ("对称平差（源、目标坐标均含误差，Gauss–Helmert / 加权总体最小二乘）"
                                if result.get("symmetric") else "源坐标视为无误差（Gauss–Markov 加权最小二乘）"))
    if result.get("test_critical") is not None:
        test = ("Baarda w 检验（验前 σ0 = 1）" if result.get("test") == "w" else "Pope τ 检验（验后 σ̂0）")
        lines.append(f"- 粗差检验：{test}，α = {result.get('test_alpha')}，临界值 {_f(result.get('test_critical'), 3)}"
                     + ("；已迭代剔除（data snooping）" if result.get("snooping") else "；仅检验、未剔除"))
    g = result.get("global_test")
    if g:
        lines.append(f"- 全局 χ² 检验：vᵀPv = {g['vtpv']:.3f}，自由度 {g['dof']}，95 % 区间 [{g['chi2_lower']:.3f}, "
                     f"{g['chi2_upper']:.3f}] → {'通过' if g['passed'] else '不通过（验前精度与残差不符）'}")
    for note in result.get("notes") or []:
        lines.append(f"- 注意：{note}")
    lines.append("")
    removed = result.get("removed") or []
    if removed:
        lines += [f"剔除的公共点（{len(removed)} 个，按剔除顺序）：", "",
                  "| 轮次 | 点 | 分量 | 统计量 | 临界值 | 当轮残差/mm | 最终参数下的偏差 |v|/mm |",
                  "|---:|---|---|---:|---:|---:|---:|"]
        for r in removed:
            lines.append(f"| {r['round']} | {r['name']} | {r['component']} | {r['statistic']:.2f} | {r['critical']:.2f} | "
                         f"{r['residual_mm']:.1f} | {_f(r.get('misfit_final_3d_mm'), 1)} |")
        lines.append("")
    lines += ["| 参数 | 值 | 中误差 | 单位 |", "|---|---:|---:|---|"]
    digits = {"m": 4, "arcsec": 5, "ppm": 5}
    for k in ("tx", "ty", "tz", "rx", "ry", "rz", "ds"):
        unit = p["units"][k]
        lines.append(f"| {k} | {p[k]:.{digits[unit]}f} | {_f(sig.get(k), digits[unit]) if k in sig else '（未估计）'} | {unit} |")
    tname = "w" if result.get("test") == "w" else "τ"
    lines += ["", f"| 点 | vX/mm | vY/mm | vZ/mm | vE/mm | vN/mm | vU/mm | |v|/mm | max|{tname}| | r_min |",
              "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for r in result["residuals"]:
        flag = " ⚠" if r.get("flagged") else ""
        lines.append(f"| {r['name']} | {r['vx_mm']:.2f} | {r['vy_mm']:.2f} | {r['vz_mm']:.2f} | {_f(r.get('ve_mm'), 2)} | "
                     f"{_f(r.get('vn_mm'), 2)} | {_f(r.get('vu_mm'), 2)} | {r['v3d_mm']:.2f} | "
                     f"{_f(r.get('test_max'), 2)}{flag} | {_f(r.get('r_min'), 3)} |")
    if result.get("symmetric"):
        lines += ["", "源 / 目标坐标改正数（平差值 − 观测值）：", "",
                  "| 点 | vsX/mm | vsY/mm | vsZ/mm | vtX/mm | vtY/mm | vtZ/mm |", "|---|---:|---:|---:|---:|---:|---:|"]
        for r in result["residuals"]:
            lines.append(f"| {r['name']} | {_f(r.get('vs_x_mm'), 2)} | {_f(r.get('vs_y_mm'), 2)} | {_f(r.get('vs_z_mm'), 2)} | "
                         f"{_f(r.get('vt_x_mm'), 2)} | {_f(r.get('vt_y_mm'), 2)} | {_f(r.get('vt_z_mm'), 2)} |")
    est = result.get("estimated") or []
    corr = result.get("correlation") or []
    if len(est) > 1 and corr:
        lines += ["", "参数相关系数：", "", "| | " + " | ".join(est) + " |", "|---|" + "---:|" * len(est)]
        for k, row in zip(est, corr):
            lines.append(f"| {k} | " + " | ".join(f"{v:.3f}" for v in row) + " |")
    lines += ["", "残差 = 目标坐标 − 转换后源坐标；σ0² = vᵀPv / (3n − u)；统计量 = 残差 / (σ·√Q_ee)，"
              "Q_ee = M − A N⁻¹ Aᵀ；r_min 为该点三个分量中最小的多余观测分量。"
              " 参数可用于 `ctrlnet helmert project` 或面板“应用到本工程（预览）”。", ""]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# projects
# ---------------------------------------------------------------------------
def _ellipsoid_for(crs: Any, override: Any) -> Any:
    from .geodesy import Ellipsoid
    from .tmcrs import tm_params
    if isinstance(override, Ellipsoid):
        return override
    if override:
        return str(override)
    p = tm_params(crs)
    return p["ellipsoid"] if p else "WGS84"


def _ell_name(e: Any) -> str:
    return str(getattr(e, "name", e))


def _same_ellipsoid(a: Any, b: Any) -> bool:
    from .geodesy import get_ellipsoid
    ea, eb = get_ellipsoid(a), get_ellipsoid(b)
    return abs(ea.a - eb.a) < 1e-3 and abs(ea.f - eb.f) < 1e-12


def transform_project(path: Any, helmert: Optional[Helmert] = None, *, out_path: Any = None, reverse: bool = False,
                      method: str = "exact", exact: bool = False, epoch: Optional[float] = None,
                      target_crs: Optional[str] = None, source_ellipsoid: Any = None, target_ellipsoid: Any = None,
                      dry_run: bool = False, overwrite: bool = False, epsg: Any = None) -> Dict[str, Any]:
    """Transform every point (and 3-D GNSS baseline) of a project; write a new project unless ``dry_run``.

    ``epsg``: use a transformation of the built-in library (:mod:`ctrlnet.helmert_library`) instead of ``helmert``;
    its source / target ellipsoids are used (swapped for ``reverse``) unless overridden, and the EPSG code and
    dataset provenance go into the audit record."""
    from .store import load_project, save_project
    from .tmcrs import tm_forward, tm_inverse, tm_params

    if method not in REVERSE_METHODS:
        raise DatumTransformError(f"method 只能是 {REVERSE_METHODS}")
    library = None
    entry = None
    if epsg not in (None, ""):
        from .helmert_library import get_transformation, provenance
        try:
            entry = get_transformation(epsg)
        except HelmertError as exc:
            raise DatumTransformError(str(exc)) from exc
        helmert = entry.helmert
        sides = ("target", "source") if reverse else ("source", "target")
        source_ellipsoid = source_ellipsoid or entry.ellipsoid(sides[0])
        target_ellipsoid = target_ellipsoid or entry.ellipsoid(sides[1])
        library = {"epsg": f"EPSG:{entry.code}", "name": entry.name, "method": entry.data["method"],
                   "accuracy_m": entry.data.get("accuracy_m"), "area_of_use": entry.data["area_of_use"]["name"],
                   "provenance": provenance()}
    if helmert is None:
        raise DatumTransformError("需要转换参数（helmert）或内置参数库的 EPSG 代码")
    project = load_project(path)
    src_crs = project.get("crs")
    dst_crs = target_crs or src_crs
    src_tm, dst_tm = tm_params(src_crs), tm_params(dst_crs)
    src_ell, dst_ell = _ellipsoid_for(src_crs, source_ellipsoid), _ellipsoid_for(dst_crs, target_ellipsoid)
    crs_warnings: List[str] = []
    if src_tm is not None and not _same_ellipsoid(src_tm["ellipsoid"], src_ell):
        crs_warnings.append(f"工程 CRS {src_crs} 的椭球（{src_tm['ellipsoid']}）与转换源椭球（{_ell_name(src_ell)}）不一致："
                            "平面坐标按工程 CRS 反算经纬度，再按源椭球转地心坐标——请确认工程 CRS")
    if dst_tm is not None and not _same_ellipsoid(dst_tm["ellipsoid"], dst_ell):
        crs_warnings.append(f"目标 CRS {dst_crs} 的椭球（{dst_tm['ellipsoid']}）与转换目标椭球（{_ell_name(dst_ell)}）不一致："
                            "请用 target_crs 指定目标基准下的投影")
    if dst_tm is None and dst_crs not in (None, "") and str(dst_crs).upper() != "LOCAL":
        raise DatumTransformError(f"目标 CRS {dst_crs} 不是支持的横轴墨卡托投影（UTM / CGCS2000 3° / MGA）")

    def fwd(v: np.ndarray) -> np.ndarray:
        return helmert.reverse(v, method=method, exact=exact, epoch=epoch) if reverse else helmert.apply(v, exact=exact, epoch=epoch)

    rows: List[Dict[str, Any]] = []
    problems: List[str] = []
    no_height: List[str] = []
    outside: List[str] = []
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
            lat_s, lon_s, _ = geocentric_to_geodetic(xs, src_ell)
            if entry is not None:
                if not entry.contains(lat_s, lon_s):
                    outside.append(name)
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
                         "lat": lat_s, "lon": lon_s, "lat_new": lat_t, "lon_new": lon_t,
                         "shift_m": horizontal_shift_m(lat_s, lon_s, lat_t, lon_t, dst_ell),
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
              "source_ellipsoid": _ell_name(src_ell), "target_ellipsoid": _ell_name(dst_ell), "points": len(new_points),
              "gnss3d_baselines": n_gnss, "source_project": str(path),
              "points_without_height": no_height, **({"library": library} if library else {})}
    # horizontal length of the change of geodetic position, not the E/N difference: with a target_crs in another
    # zone / projection the E/N difference also holds the change of false easting and central meridian
    shifts = [r["shift_m"] for r in rows]
    if outside:
        a = entry.data["area_of_use"]
        how = (f"EPSG 区域多边形 {a.get('extent_code')}" if entry.extent_polygon() is not None
               else f"范围框 纬度 {a['south']}–{a['north']}，经度 {a['west']}–{a['east']}")
        crs_warnings.append(f"{len(outside)} 个点不在 EPSG:{entry.code} 的适用区域（{a['name']}；按{how}判断）内："
                            f"{', '.join(outside[:10])}{' …' if len(outside) > 10 else ''}——该参数在区域外没有精度保证")
        record["points_outside_area_of_use"] = outside
        record["area_of_use_check"] = "polygon" if entry.extent_polygon() is not None else "bbox"
    summary: Dict[str, Any] = {"record": record, "rows": rows, "dry_run": bool(dry_run),
                               "max_horizontal_shift_m": max(shifts) if shifts else None,
                               "warnings": crs_warnings + ([f"以下点无高程/大地高，按 h = 0 转换（平面影响通常可忽略）：{', '.join(no_height)}"]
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
