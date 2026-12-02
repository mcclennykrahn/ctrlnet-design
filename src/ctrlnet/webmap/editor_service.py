"""中性编辑器服务：工程草稿、撤销/重做、点线角编辑、计算、导出与 SQLite 持久化。

不含任何论文页面、示例、底图或预设数据，也不导入 :mod:`ctrlnet.webmap.thesis_web`。
``/editor`` 页面与 ``/api/editor/*`` 直接使用本模块；论文模式（:class:`ThesisService`）是其子类，
只追加论文算例、离线底图与论文措辞。计算核仍用库级的 :mod:`ctrlnet.thesis`。
"""

from __future__ import annotations

import copy
import json
import math
import sqlite3
import threading
from functools import wraps
from math import hypot, isfinite
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np

from ..store import connect
from ..editor_text import export_angle_topology, export_coordinate_text, parse_coordinate_text
from ..thesis import (  # 论文模式计算核（legacy）；文本导入导出已迁到 editor_text
    build_network,
    check_tolerance,
    error_ellipse,
)
from ..netgrades import (
    CUSTOM_GRADE_NAME,
    GB50026_2020_EDITION,
    GB50026_2020_ORIGIN,
    GB50026_2020_SOURCES,
    GB50026_TABLE_ID,
    THESIS_TABLE_ID,
    custom_grade,
    grade_table_options,
    suggest_grade,
    verify_thesis_table,
)
from .editor_core import (
    DEFAULT_PROJECT_NAME,
    SCHEMA,
    EditorError,
    ORIGIN_LAT,
    ORIGIN_LON,
    _empty_state,
    _public_state as _core_public_state,
    _angle_by_id,
    _angle_value,
    _ensure_geometry,
    _finite,
    _grade_payload,
    _ids,
    _inverse_xy,
    _line_by_id,
    _line_geometry,
    _local_origin,
    _next_name,
    _now,
    _origin_xy,
    _plane_length_azimuth,
    _point_by_ref,
    _project_xy,
    _projection,
    _refresh_derived,
    _reindex_names,
    _round,
    _touch,
)

# 论文核（库级 ctrlnet.thesis）的口径：Q 按 cm²/″² 缩放显示，边长分母取 S/0.01 m。只有论文模式（ThesisService）沿用。
LEGACY_Q_UNIT = "Qxx/Qyy 数值口径（cm²/″²，等于严格 mm² 值÷100；严格 mm² 值同时给出）"
LEGACY_CALC_NOTE = (
    "Qxx/Qyy/M 按缩放口径显示（严格 mm² 口径见 qxx_mm2/qyy_mm2/mp_mm）。"
    "边长相对中误差分母按 S/0.01 m 取。"
)
# 中性编辑器：新平差引擎，严格单位。
Q_UNIT = "Qxx/Qyy（严格，mm²/″²；点位协方差 mm² = mw²·Q，mw 为测角中误差 ″）"
CALC_NOTE = (
    "新平差引擎，严格单位：Qxx/Qyy 为 mm²/″²，协方差 cov_*_mm2 为 mm²，M、E、F 为 mm，不再做 cm² 缩放。"
    "边长相对中误差分母按协方差传播的 S/σ_S 取（两端都是已知点的边 σ_S=0，不限）。"
)
ENGINE_LEGACY = "legacy"
ENGINE_ADJUSTMENT = "adjustment"
UNSET_TOLERANCE_TEXT = "未设限差，不判定"
USER_TOLERANCE_SOURCE = "工程设定的点位限差（严格 mm）"
THESIS_DEFAULT_TOLERANCE_MM = 20.0
THESIS_TOLERANCE_SOURCE = "论文模式默认 20 mm"
MAX_POINT_TOLERANCE_MM = 1_000_000.0  # 校验上限，防止把米当成毫米


def _calculate_impl(
    state: Mapping[str, Any],
    *,
    observed_edges: Sequence[str],
    observed_angles: Sequence[str],
    added_edges: Sequence[str],
    added_angles: Sequence[str],
    grade_name: str,
    tolerance_mm: Optional[float] = None,
    q_unit: str = LEGACY_Q_UNIT,
    note: str = LEGACY_CALC_NOTE,
    engine: str = ENGINE_LEGACY,
    default_tolerance_mm: Optional[float] = THESIS_DEFAULT_TOLERANCE_MM,
) -> Dict[str, Any]:
    network_cfg = state.get("network") if isinstance(state.get("network"), Mapping) else None
    grade = _grade_payload(grade_name, network_cfg)
    points = {str(p["name"]): (float(p["x"]), float(p["y"])) for p in state.get("points", [])}
    if not points:
        raise EditorError("点库为空，无法计算")
    unknown = [str(p["name"]) for p in state.get("points", []) if not p.get("fixed")]
    known = [str(p["name"]) for p in state.get("points", []) if p.get("fixed")]
    if not unknown:
        raise EditorError("没有未知点：请至少保留一个未知点")

    line_by_id = {str(line["id"]): line for line in state.get("lines", [])}
    angle_by_id = {str(angle["id"]): angle for angle in state.get("angles", [])}
    angle_ids = list(dict.fromkeys([*observed_angles, *added_angles]))
    edge_ids = list(dict.fromkeys([*observed_edges, *added_edges]))
    angles: List[Tuple[str, str, str]] = []
    for angle_id in angle_ids:
        angle = angle_by_id[angle_id]
        angles.append(
            (
                str(_point_by_ref(state, angle["backsight"])["name"]),
                str(_point_by_ref(state, angle["station"])["name"]),
                str(_point_by_ref(state, angle["foresight"])["name"]),
            )
        )
    distances: List[Tuple[str, str]] = []
    for edge_id in edge_ids:
        line = line_by_id[edge_id]
        distances.append(
            (
                str(_point_by_ref(state, line["from"])["name"]),
                str(_point_by_ref(state, line["to"])["name"]),
            )
        )
    if not angles and not distances:
        raise EditorError("请至少勾选一个观测角或观测边")

    if engine == ENGINE_ADJUSTMENT:
        if tolerance_mm is None:
            tolerance_mm, tolerance_source = _resolve_point_tolerance(
                state.get("network") or {}, default_mm=default_tolerance_mm
            )
        else:
            tolerance_source = USER_TOLERANCE_SOURCE
        return _calculate_strict(
            state, grade=grade, network_cfg=network_cfg, points=points, unknown=unknown, known=known,
            angles=angles, distances=distances, observed_edges=observed_edges, observed_angles=observed_angles,
            added_edges=added_edges, added_angles=added_angles, grade_name=grade_name,
            tolerance_mm=tolerance_mm, tolerance_source=tolerance_source, q_unit=q_unit, note=note,
        )
    if engine != ENGINE_LEGACY:
        raise EditorError(f"未知计算核：{engine!r}", status_code=400)
    if tolerance_mm is None:
        # legacy (thesis) engine: the project's own point tolerance, as before ae44972; the default only when unset
        raw = ((state.get("network") if isinstance(state, Mapping) else None) or {}).get("tolerance_mm")
        tolerance_mm = float(raw if raw is not None else
                             (default_tolerance_mm if default_tolerance_mm is not None else THESIS_DEFAULT_TOLERANCE_MM))
    try:
        result = build_network(
            points,
            unknown=unknown,
            known=known,
            angles=angles,
            distances=distances,
            mw_arcsec=float(grade["angle_sigma_arcsec"]),
            coordinate_unit_mm=1.0,
            distance_a_mm=float(grade["a_mm"]),
            distance_b_ppm=float(grade["b_ppm"]),
            distance_sigma_model="linear",
            distance_weights=bool(distances),
            sigma0=float(grade["angle_sigma_arcsec"]),
        )
    except np.linalg.LinAlgError as exc:
        raise EditorError(f"法方程秩亏，网形或已知点不足：{exc}", status_code=422) from exc
    except (ValueError, KeyError) as exc:
        raise EditorError(f"计算失败：{exc}", status_code=422) from exc

    weakest = result.weakest_point()
    qxx, qyy, qxy = result.paper_q(weakest)
    strict_qxx, strict_qyy, strict_qxy = result.point_q(weakest)
    mw = float(grade["angle_sigma_arcsec"])
    ellipse_paper = error_ellipse(qxx, qyy, qxy, mw=mw)
    paper_mp_mm = float(result.paper_mp_mm(weakest))
    strict_mp_mm = float(result.mp_mm(weakest))
    ok, tolerance_text = check_tolerance(paper_mp_mm, tolerance_mm=float(tolerance_mm))
    mp_cm = paper_mp_mm / 10.0
    message = (
        f"最弱点 {weakest}：M={paper_mp_mm:.2f} mm（{mp_cm:.2f} cm），"
        + ("满足精度要求" if ok else "不满足精度要求")
        + f"（限差 {float(tolerance_mm):.1f} mm）"
    )

    ellipses = []
    for name in result.unknown:
        qx, qy, qz = result.paper_q(name)
        e = error_ellipse(qx, qy, qz, mw=mw)
        ellipses.append(
            {
                "name": name,
                "Qxx": _round(qx, 6),
                "Qyy": _round(qy, 6),
                "Qxy": _round(qz, 6),
                "E_mm": _round(e.E, 6),
                "F_mm": _round(e.F, 6),
                "phi_E_deg": _round(e.phi_E_deg, 6),
                "M_mm": _round(float(result.paper_mp_mm(name)), 6),
            }
        )

    observed_edge_set = set(edge_ids)
    edge_rows = []
    point_by_name = {str(p["name"]): p for p in state.get("points", [])}
    for line in state.get("lines", []):
        a = point_by_name[str(_point_by_ref(state, line["from"])["name"])]
        b = point_by_name[str(_point_by_ref(state, line["to"])["name"])]
        calc_length, calc_azimuth = _plane_length_azimuth(a["x"], a["y"], b["x"], b["y"])
        length = float(line.get("length") or calc_length)
        azimuth = float(line.get("azimuth") or calc_azimuth)
        denominator = length / 0.01 if length > 0 else float("inf")
        edge_rows.append(
            {
                "id": line["id"],
                "number": int(line.get("name", 0)),
                "from": a["name"],
                "to": b["name"],
                "length": _round(length, 4),
                "azimuth": _round(azimuth, 4),
                "denominator": _round(denominator, 1) if math.isfinite(denominator) else None,
                "limit": float(grade["max_relative_denominator"]),
                "passes": bool(denominator >= float(grade["max_relative_denominator"])),
                "observed": line["id"] in observed_edge_set,
                "status": (
                    "added"
                    if line["id"] in set(added_edges)
                    else "observed"
                    if line["id"] in set(observed_edges)
                    else "graph"
                ),
            }
        )
    finite_edges = [row for row in edge_rows if row["denominator"] is not None]
    weakest_edge = min(finite_edges, key=lambda row: row["denominator"]) if finite_edges else None

    comparison = None
    if added_edges or added_angles:
        base = _calculate_impl(
            state,
            observed_edges=observed_edges,
            observed_angles=observed_angles,
            added_edges=[],
            added_angles=[],
            grade_name=grade_name,
            tolerance_mm=tolerance_mm,
        )
        comparison = {
            "base_weakest_point": base["weakest_point"],
            "base_mp_mm": base["mp_paper_mm"],
            "base_mp_cm": base["mp_cm"],
            "optimized_mp_mm": paper_mp_mm,
            "optimized_mp_cm": mp_cm,
            "improved": bool(paper_mp_mm < base["mp_paper_mm"] - 1e-12),
            "base_n_observations": base["n_observations"],
            "optimized_n_observations": int(result.metadata.get("n_rows", 0)),
        }

    lengths = []
    for row in edge_rows:
        lengths.append(row["length"])
    mean_side = float(np.mean(lengths)) if lengths else 0.0
    try:
        suggested = (
            suggest_grade(mean_side, (network_cfg or {}).get("grade_table")).name
            if mean_side > 0 else grade["name"]
        )
    except ValueError:
        suggested = grade["name"]

    return {
        "ok": True,
        "grade": grade["name"],
        "grade_params": grade,
        "n_points": len(points),
        "n_unknown": len(unknown),
        "n_known": len(known),
        "n_observations": int(result.metadata.get("n_rows", 0)),
        "n_angles": len(angles),
        "n_observed_edges": len(distances),
        "n_added_observations": len(added_angles) + len(added_edges),
        "B_shape": [int(result.B.shape[0]), int(result.B.shape[1])],
        "rank": int(result.metadata.get("rank", 0)),
        "redundancy": int(result.metadata.get("redundancy", 0)),
        "weakest_point": weakest,
        "qxx": _round(qxx, 6),
        "qyy": _round(qyy, 6),
        "qxy": _round(qxy, 6),
        "q_unit": q_unit,
        "qxx_mm2": _round(strict_qxx, 6),
        "qyy_mm2": _round(strict_qyy, 6),
        "qxy_mm2": _round(strict_qxy, 6),
        "mp_paper_mm": _round(paper_mp_mm, 6),
        "mp_mm": _round(strict_mp_mm, 6),
        "mp_cm": _round(mp_cm, 6),
        "mw_arcsec": mw,
        "tolerance_mm": float(tolerance_mm),
        "satisfied": bool(ok),
        "tolerance_text": tolerance_text,
        "message": message,
        "ellipse": {
            "E_mm": _round(ellipse_paper.E, 6),
            "F_mm": _round(ellipse_paper.F, 6),
            "phi_E_deg": _round(ellipse_paper.phi_E_deg, 6),
        },
        "ellipses": ellipses,
        "edge_denominators": edge_rows,
        "weakest_edge": weakest_edge,
        "mean_side_m": _round(mean_side, 4),
        "suggested_grade": suggested,
        "comparison": comparison,
        "note": note,
    }


def _check_tolerance(mp_mm: float, tolerance_mm: float) -> Tuple[bool, str]:
    ok = float(mp_mm) <= float(tolerance_mm)
    text = f"{mp_mm:.2f} mm {'≤' if ok else '>'} {tolerance_mm:.2f} mm"
    return ok, ("满足精度要求：" if ok else "不满足精度要求：") + text



def parse_point_tolerance_mm(value: Any) -> float:
    """工程里填写的点位限差：必须是正的有限值，单位严格 mm。"""
    number = _finite(value, "点位限差")
    if number <= 0:
        raise EditorError("点位限差必须为正")
    if number > MAX_POINT_TOLERANCE_MM:
        raise EditorError(f"点位限差不得超过 {MAX_POINT_TOLERANCE_MM:g} mm")
    return number


def _resolve_point_tolerance(
    network: Mapping[str, Any],
    *,
    default_mm: Optional[float] = None,
    default_source: Optional[str] = None,
) -> Tuple[Optional[float], Optional[str]]:
    """取出要用于判定的点位限差。等级表没有点位限差字段，这里不编造。

    工程里写了 ``tolerance_mm`` 就用工程值；否则用调用方给出的默认值（论文模式 20 mm）。
    中性编辑器默认值为空，此时不判定。
    """
    raw = (network or {}).get("tolerance_mm")
    if raw is not None and raw != "":
        return parse_point_tolerance_mm(raw), USER_TOLERANCE_SOURCE
    if default_mm is not None:
        return float(default_mm), default_source or THESIS_TOLERANCE_SOURCE
    return None, None


def _tolerance_verdict(mp_mm: float, tolerance_mm: Optional[float], source: Optional[str]) -> Dict[str, Any]:
    if tolerance_mm is None:
        return {
            "satisfied": None,
            "tolerance_mm": None,
            "tolerance_source": None,
            "tolerance_text": UNSET_TOLERANCE_TEXT,
            "message_tail": UNSET_TOLERANCE_TEXT,
        }
    ok, text = _check_tolerance(mp_mm, float(tolerance_mm))
    return {
        "satisfied": bool(ok),
        "tolerance_mm": float(tolerance_mm),
        "tolerance_source": source,
        "tolerance_text": text,
        "message_tail": ("满足精度要求" if ok else "不满足精度要求") + f"（限差 {float(tolerance_mm):.1f} mm，依据：{source}）",
    }


def calculate_state(
    state: Mapping[str, Any],
    *,
    q_unit: str = LEGACY_Q_UNIT,
    note: str = LEGACY_CALC_NOTE,
    engine: str = ENGINE_LEGACY,
    default_tolerance_mm: Optional[float] = THESIS_DEFAULT_TOLERANCE_MM,
) -> Dict[str, Any]:
    network = state.get("network", {}) if isinstance(state, Mapping) else {}
    points = state.get("points", [])
    if not points:
        raise EditorError("点库为空，无法计算")
    observed_edges = [str(v) for v in network.get("observed_edges", [])]
    observed_angles = [str(v) for v in network.get("observed_angles", [])]
    added_edges = [str(v) for v in network.get("added_edges", [])]
    added_angles = [str(v) for v in network.get("added_angles", [])]
    return _calculate_impl(
        state,
        observed_edges=observed_edges,
        observed_angles=observed_angles,
        added_edges=added_edges,
        added_angles=added_angles,
        grade_name=str(network.get("grade", "二级")),
        q_unit=q_unit,
        note=note,
        engine=engine,
        default_tolerance_mm=default_tolerance_mm,
    )


def _calculate_strict(
    state: Mapping[str, Any],
    *,
    grade: Mapping[str, Any],
    network_cfg: Optional[Mapping[str, Any]],
    points: Mapping[str, Tuple[float, float]],
    unknown: Sequence[str],
    known: Sequence[str],
    angles: Sequence[Tuple[str, str, str]],
    distances: Sequence[Tuple[str, str]],
    observed_edges: Sequence[str],
    observed_angles: Sequence[str],
    added_edges: Sequence[str],
    added_angles: Sequence[str],
    grade_name: str,
    tolerance_mm: Optional[float],
    q_unit: str,
    note: str,
    tolerance_source: Optional[str] = None,
) -> Dict[str, Any]:
    """中性编辑器的计算：产品新平差引擎 + 严格单位（见 :mod:`ctrlnet.editor_engine`）。"""
    from ..exceptions import AdjustmentError, CtrlnetError
    from ..editor_engine import solve_design

    mw = float(grade["angle_sigma_arcsec"])
    repeats_info = None
    factors = None
    line_repeats = (network_cfg or {}).get("repeats") or {}
    if line_repeats:  # 只在设置了重复观测时才走这条路径；没有设置时与以前逐字节相同
        from ..repeats import mean_factor
        ids = list(dict.fromkeys([*observed_edges, *added_edges]))
        factors = [mean_factor(int(line_repeats[i]["n"]), float(line_repeats[i]["correlation"])) if i in line_repeats else 1.0 for i in ids]
        repeats_info = [{"line": i, "n": int(line_repeats[i]["n"]), "correlation": float(line_repeats[i]["correlation"]),
                         "sigma_factor": _round(f, 6)} for i, f in zip(ids, factors) if i in line_repeats]
    try:
        prec = solve_design(
            dict(points), unknown=unknown, known=known, angles=angles, distances=distances,
            mw_arcsec=mw, distance_a_mm=float(grade["a_mm"]), distance_b_ppm=float(grade["b_ppm"]),
            **({"distance_factors": factors} if factors is not None else {}),
        )
    except AdjustmentError as exc:
        raise EditorError(f"法方程秩亏，网形或已知点不足：{exc}", status_code=422) from exc
    except (CtrlnetError, ValueError, KeyError) as exc:
        raise EditorError(f"计算失败：{exc}", status_code=422) from exc

    weakest = prec.weakest_point()
    cxx, cyy, cxy = prec.cov_mm2(weakest)
    qxx, qyy, qxy = prec.q(weakest)
    mp_mm = prec.mp_mm(weakest)
    verdict = _tolerance_verdict(mp_mm, tolerance_mm, tolerance_source)
    ok, tolerance_text = verdict["satisfied"], verdict["tolerance_text"]
    message = f"最弱点 {weakest}：M={mp_mm:.2f} mm（{mp_mm / 10.0:.2f} cm），" + verdict["message_tail"]

    ellipses = []
    for name in prec.unknown:
        qx, qy, qz = prec.q(name)
        vx, vy, vz = prec.cov_mm2(name)
        e = prec.ellipse(name)
        ellipses.append(
            {
                "name": name,
                "Qxx": _round(qx, 6), "Qyy": _round(qy, 6), "Qxy": _round(qz, 6),
                "cov_xx_mm2": _round(vx, 6), "cov_yy_mm2": _round(vy, 6), "cov_xy_mm2": _round(vz, 6),
                "E_mm": _round(e["E_mm"], 6), "F_mm": _round(e["F_mm"], 6), "phi_E_deg": _round(e["phi_E_deg"], 6),
                "M_mm": _round(prec.mp_mm(name), 6),
            }
        )

    edge_ids_obs = set(observed_edges)
    edge_ids_added = set(added_edges)
    point_by_name = {str(p["name"]): p for p in state.get("points", [])}
    edge_rows = []
    limit_denominator = float(grade["max_relative_denominator"])
    for line in state.get("lines", []):
        a = point_by_name[str(_point_by_ref(state, line["from"])["name"])]
        b = point_by_name[str(_point_by_ref(state, line["to"])["name"])]
        calc_length, calc_azimuth = _plane_length_azimuth(a["x"], a["y"], b["x"], b["y"])
        length = float(line.get("length") or calc_length)
        azimuth = float(line.get("azimuth") or calc_azimuth)
        sigma_s = prec.edge_sigma_mm(str(a["name"]), str(b["name"]))
        denominator = (length * 1000.0 / sigma_s) if sigma_s > 0 and length > 0 else float("inf")
        edge_rows.append(
            {
                "id": line["id"],
                "number": int(line.get("name", 0)),
                "from": a["name"],
                "to": b["name"],
                "length": _round(length, 4),
                "azimuth": _round(azimuth, 4),
                "sigma_s_mm": _round(sigma_s, 6),
                "denominator": _round(denominator, 1) if math.isfinite(denominator) else None,
                "limit": limit_denominator,
                "passes": bool(denominator >= limit_denominator),
                "observed": line["id"] in edge_ids_obs or line["id"] in edge_ids_added,
                "status": "added" if line["id"] in edge_ids_added else "observed" if line["id"] in edge_ids_obs else "graph",
            }
        )
    finite_edges = [row for row in edge_rows if row["denominator"] is not None]
    weakest_edge = min(finite_edges, key=lambda row: row["denominator"]) if finite_edges else None

    comparison = None
    if added_edges or added_angles:
        base = _calculate_impl(
            state, observed_edges=observed_edges, observed_angles=observed_angles,
            added_edges=[], added_angles=[], grade_name=grade_name, tolerance_mm=tolerance_mm,
            q_unit=q_unit, note=note, engine=ENGINE_ADJUSTMENT,
        )
        comparison = {
            "base_weakest_point": base["weakest_point"],
            "base_mp_mm": base["mp_mm"],
            "base_mp_cm": base["mp_cm"],
            "optimized_mp_mm": _round(mp_mm, 6),
            "optimized_mp_cm": _round(mp_mm / 10.0, 6),
            "improved": bool(mp_mm < base["mp_mm"] - 1e-12),
            "base_n_observations": base["n_observations"],
            "optimized_n_observations": prec.n_rows,
        }

    lengths = [row["length"] for row in edge_rows]
    mean_side = float(np.mean(lengths)) if lengths else 0.0
    try:
        suggested = (
            suggest_grade(mean_side, (network_cfg or {}).get("grade_table")).name
            if mean_side > 0 else grade["name"]
        )
    except ValueError:
        suggested = grade["name"]

    rows, cols = prec.design_shape
    return {
        "ok": True,
        "engine": ENGINE_ADJUSTMENT,
        "units": "strict",
        "grade": grade["name"],
        "grade_params": grade,
        "n_points": len(points),
        "n_unknown": len(unknown),
        "n_known": len(known),
        "n_observations": prec.n_rows,
        "n_angles": len(angles),
        "n_observed_edges": len(distances),
        "n_added_observations": len(added_angles) + len(added_edges),
        "B_shape": [rows, cols],
        "rank": prec.rank,
        "redundancy": prec.redundancy,
        "weakest_point": weakest,
        "qxx": _round(qxx, 6),
        "qyy": _round(qyy, 6),
        "qxy": _round(qxy, 6),
        "q_unit": q_unit,
        "qxx_mm2": _round(qxx, 6),
        "qyy_mm2": _round(qyy, 6),
        "qxy_mm2": _round(qxy, 6),
        "cov_xx_mm2": _round(cxx, 6),
        "cov_yy_mm2": _round(cyy, 6),
        "cov_xy_mm2": _round(cxy, 6),
        "mp_mm": _round(mp_mm, 6),
        "mp_cm": _round(mp_mm / 10.0, 6),
        "mw_arcsec": mw,
        "tolerance_mm": verdict["tolerance_mm"],
        "tolerance_source": verdict["tolerance_source"],
        "satisfied": ok,
        "tolerance_text": tolerance_text,
        "message": message,
        "ellipse": {k: _round(v, 6) for k, v in prec.ellipse(weakest).items()},
        "ellipses": ellipses,
        "edge_denominators": edge_rows,
        "weakest_edge": weakest_edge,
        "mean_side_m": _round(mean_side, 4),
        "suggested_grade": suggested,
        "comparison": comparison,
        "note": note,
        **({"repeats": {"lines": repeats_info,
                        "note": "设计阶段：该边按 n 次重复观测的等权平均计，σ 乘 √((1+(n−1)ρ)/n)（a、b 同乘）；ρ 为重复观测间的相关系数。"}}
           if repeats_info else {}),
    }


class EditorRepository:
    """编辑器工程 JSON 的 SQLite 存储（兼容旧 ``thesis_projects`` 表名）；与 ctrlnet.store 使用同一个连接入口。"""

    MISSING_LABEL = "工程"
    DEFAULT_PATH: Optional[Path] = None

    def __init__(self, path: Optional[Path | str] = None) -> None:
        chosen = path if path else self.DEFAULT_PATH
        if chosen is None:
            raise EditorError("必须指定编辑器 SQLite 路径")
        self.path = Path(chosen).expanduser().resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _init_schema(self) -> None:
        conn = connect(self.path)
        try:
            with conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS thesis_projects (
                        name TEXT PRIMARY KEY,
                        state_json TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    )
                    """
                )
        finally:
            conn.close()

    def save(self, name: str, state: Mapping[str, Any], *, draft=None) -> Dict[str, Any]:
        text = str(name or "").strip()
        if not text:
            raise EditorError("工程名不能为空")
        now = _now()
        conn = connect(self.path)
        try:
            with conn:
                existing = conn.execute(
                    "SELECT created_at FROM thesis_projects WHERE name=?", (text,)
                ).fetchone()
                created = str(existing["created_at"]) if existing else now
                conn.execute(
                    "INSERT INTO thesis_projects(name, state_json, created_at, updated_at) "
                    "VALUES (?,?,?,?) ON CONFLICT(name) DO UPDATE SET "
                    "state_json=excluded.state_json, updated_at=excluded.updated_at",
                    (
                        text,
                        json.dumps(state, ensure_ascii=False, separators=(",", ":")),
                        created,
                        now,
                    ),
                )
                if draft is not None:
                    conn.execute("INSERT INTO thesis_draft(id,payload) VALUES(1,?) ON CONFLICT(id) DO UPDATE SET payload=excluded.payload",
                                 (json.dumps(draft, ensure_ascii=False),))
        finally:
            conn.close()
        return self.get(text)

    def get(self, name: str) -> Dict[str, Any]:
        conn = connect(self.path)
        try:
            row = conn.execute(
                "SELECT * FROM thesis_projects WHERE name=?", (str(name),)
            ).fetchone()
        finally:
            conn.close()
        if row is None:
            raise EditorError(f"不存在{self.MISSING_LABEL} {name!r}", status_code=404)
        payload = json.loads(row["state_json"])
        payload.setdefault("schema", SCHEMA)
        payload["saved_name"] = str(row["name"])
        payload["saved_created_at"] = str(row["created_at"])
        payload["saved_updated_at"] = str(row["updated_at"])
        return payload

    def list(self) -> List[Dict[str, Any]]:
        conn = connect(self.path)
        try:
            where = " WHERE archived_at IS NULL" if "archived_at" in self._columns(conn) else ""
            rows = conn.execute(
                "SELECT name, created_at, updated_at, state_json FROM thesis_projects" + where +
                " ORDER BY updated_at DESC, name"
            ).fetchall()
        finally:
            conn.close()
        records = []
        for row in rows:
            try:
                state = json.loads(row["state_json"])
            except ValueError:
                state = {}
            records.append(
                {
                    "name": str(row["name"]),
                    "created_at": str(row["created_at"]),
                    "updated_at": str(row["updated_at"]),
                    "n_points": len(state.get("points", [])),
                    "n_lines": len(state.get("lines", [])),
                    "n_angles": len(state.get("angles", [])),
                    "grade": (state.get("network") or {}).get("grade", "二级"),
                }
            )
        return records


    # ------------------------------------------------------------------ 多工程管理（中性编辑器；论文模式不调用）
    @staticmethod
    def _columns(conn) -> set:
        return {r[1] for r in conn.execute("PRAGMA table_info(thesis_projects)")}

    def _ensure_managed(self) -> None:
        """Add the nullable ``archived_at`` / ``opened_at`` columns on first use (old databases stay readable)."""
        conn = connect(self.path)
        try:
            have = self._columns(conn)
            for col in ("archived_at", "opened_at"):
                if col not in have:
                    try:
                        with conn:
                            conn.execute(f"ALTER TABLE thesis_projects ADD COLUMN {col} TEXT")
                    except sqlite3.OperationalError:
                        if col not in self._columns(conn):  # another connection added it first: fine
                            raise
        finally:
            conn.close()

    @staticmethod
    def _crs_label(state: Mapping[str, Any]) -> str:
        pr = state.get("projection")
        if not isinstance(pr, Mapping):
            return "高斯 3° 带 CM 117°E（默认）"
        conv = "UTM" if pr.get("convention") == "utm" else "高斯"
        cm = pr.get("central_meridian", 117)
        return f"{conv} {pr.get('zone_width', 3)}° 带 CM {cm:g}°E" if isinstance(cm, (int, float)) else conv

    def list_managed(self, *, q: Optional[str] = None, sort: str = "updated", order: Optional[str] = None,
                     archived: bool = False) -> List[Dict[str, Any]]:
        keys = ("name", "created", "updated", "crs", "points", "observations", "opened")
        if sort not in keys:
            raise EditorError(f"排序键须为 {'/'.join(keys)}")
        if order not in (None, "asc", "desc"):
            raise EditorError("order 须为 asc 或 desc")
        self._ensure_managed()
        conn = connect(self.path)
        try:
            rows = conn.execute(
                "SELECT name, created_at, updated_at, opened_at, archived_at, state_json FROM thesis_projects "
                "WHERE archived_at IS " + ("NOT NULL" if archived else "NULL")).fetchall()
        finally:
            conn.close()
        out = []
        for row in rows:
            try:
                state = json.loads(row["state_json"])
            except ValueError:
                state = {}
            net = state.get("network") or {}
            out.append({
                "name": str(row["name"]), "key": str(row["name"]), "created_at": str(row["created_at"]),
                "updated_at": str(row["updated_at"]), "last_opened_at": row["opened_at"],
                "archived_at": row["archived_at"], "archived": bool(archived),
                "crs": self._crs_label(state), "n_points": len(state.get("points", [])),
                "n_lines": len(state.get("lines", [])), "n_angles": len(state.get("angles", [])),
                "n_observations": len(net.get("observed_edges", [])) + len(net.get("added_edges", []))
                + len(net.get("observed_angles", [])) + len(net.get("added_angles", [])),
                "grade": net.get("grade", "二级"), "status": "ok",
            })
        if q:
            needle = q.strip().casefold()
            out = [r for r in out if needle in f"{r['name']} {r['crs']} {r['grade']}".casefold()]
        field = {"name": "name", "created": "created_at", "updated": "updated_at", "crs": "crs", "points": "n_points",
                 "observations": "n_observations", "opened": "last_opened_at"}[sort]
        blank = "" if sort in ("name", "crs", "created", "updated", "opened") else -1

        def keyf(r):
            v = r.get(field)
            v = blank if v is None else v
            return v.casefold() if isinstance(v, str) else v
        default = "asc" if sort in ("name", "crs") else "desc"
        out.sort(key=lambda r: (keyf(r), r["name"].casefold()), reverse=(order or default) == "desc")
        return out

    def _require(self, conn, name: str):
        row = conn.execute("SELECT * FROM thesis_projects WHERE name=?", (name,)).fetchone()
        if row is None:
            raise EditorError(f"不存在{self.MISSING_LABEL} {name!r}", status_code=404)
        return row

    @staticmethod
    def _valid_name(name: Any) -> str:
        text = str(name or "").strip()
        if not text or len(text) > 120 or any(ord(c) < 32 for c in text):
            raise EditorError("工程名须为 1–120 个字符，不能含控制字符")
        return text

    def is_archived(self, name: str) -> bool:
        self._ensure_managed()
        conn = connect(self.path)
        try:
            row = conn.execute("SELECT archived_at FROM thesis_projects WHERE name=?", (str(name).strip(),)).fetchone()
            return bool(row and row["archived_at"])
        finally:
            conn.close()

    def rename(self, old: str, new: str) -> Dict[str, Any]:
        new = self._valid_name(new)
        self._ensure_managed()
        conn = connect(self.path)
        try:
            with conn:
                conn.execute("BEGIN IMMEDIATE") if not conn.in_transaction else None
                row = self._require(conn, str(old))
                if new != old and conn.execute(
                        "SELECT 1 FROM thesis_projects WHERE name=? COLLATE NOCASE AND name<>?", (new, str(old))).fetchone():
                    raise EditorError(f"已有同名工程 {new!r}（含归档里的）", status_code=409)
                state = json.loads(row["state_json"])
                if state.get("name") == old:
                    state["name"] = new
                conn.execute("UPDATE thesis_projects SET name=?, state_json=?, updated_at=? WHERE name=?",
                             (new, json.dumps(state, ensure_ascii=False, separators=(",", ":")), _now(), str(old)))
        finally:
            conn.close()
        return self.get(new)

    def copy(self, old: str, new: str) -> Dict[str, Any]:
        new = self._valid_name(new)
        self._ensure_managed()
        conn = connect(self.path)
        try:
            with conn:
                conn.execute("BEGIN IMMEDIATE") if not conn.in_transaction else None
                row = self._require(conn, str(old))
                if row["archived_at"]:
                    raise EditorError("归档里的工程不能复制，先恢复", status_code=409)
                if conn.execute("SELECT 1 FROM thesis_projects WHERE name=? COLLATE NOCASE", (new,)).fetchone():
                    raise EditorError(f"已有同名工程 {new!r}（含归档里的）", status_code=409)
                state = json.loads(row["state_json"])
                state["name"] = new
                now = _now()
                conn.execute("INSERT INTO thesis_projects(name, state_json, created_at, updated_at) VALUES (?,?,?,?)",
                             (new, json.dumps(state, ensure_ascii=False, separators=(",", ":")), now, now))
        finally:
            conn.close()
        return self.get(new)

    def archive(self, name: str, *, confirm: bool = False) -> Dict[str, Any]:
        if confirm is not True:
            raise EditorError("归档需要确认（confirm=true）")
        self._ensure_managed()
        conn = connect(self.path)
        try:
            with conn:
                self._require(conn, str(name))
                conn.execute("UPDATE thesis_projects SET archived_at=? WHERE name=? AND archived_at IS NULL", (_now(), str(name)))
        finally:
            conn.close()
        return {"archived": str(name)}

    def restore(self, name: str) -> Dict[str, Any]:
        self._ensure_managed()
        conn = connect(self.path)
        try:
            with conn:
                row = self._require(conn, str(name))
                if not row["archived_at"]:
                    raise EditorError("这个工程没有被归档", status_code=409)
                conn.execute("UPDATE thesis_projects SET archived_at=NULL WHERE name=?", (str(name),))
        finally:
            conn.close()
        return {"restored": str(name)}

    def purge(self, name: str, *, confirm_name: Any = None) -> Dict[str, Any]:
        self._ensure_managed()
        conn = connect(self.path)
        try:
            with conn:
                row = self._require(conn, str(name))
                if not row["archived_at"]:
                    raise EditorError("只能永久删除已归档的工程：先归档")
                if confirm_name != str(name):
                    raise EditorError("永久删除需要逐字输入工程名确认（confirm_name）")
                conn.execute("DELETE FROM thesis_projects WHERE name=? AND archived_at IS NOT NULL", (str(name),))
        finally:
            conn.close()
        return {"purged": str(name)}

    def mark_opened(self, name: str) -> None:
        self._ensure_managed()
        conn = connect(self.path)
        try:
            with conn:
                conn.execute("UPDATE thesis_projects SET opened_at=? WHERE name=?", (_now(), str(name)))
        finally:
            conn.close()

    def recent(self, limit: int = 10) -> List[Dict[str, Any]]:
        rows = [r for r in self.list_managed(sort="opened") if r["last_opened_at"]]
        return rows[:max(1, min(int(limit), 20))]


def _durable_edit(method):
    """Commit draft and bounded history together; failed edits leave neither changed."""
    @wraps(method)
    def edit(self, *args, **kwargs):
        with self._lock:
            before = copy.deepcopy(self.state)
            undo, redo = copy.deepcopy(self._undo), copy.deepcopy(self._redo)
            try:
                result = method(self, *args, **kwargs)
                if self.state != before:
                    self._undo = (undo + [before])[-20:]
                    self._redo = []
                    self._persist_draft()
                return result
            except Exception:
                self.state, self._undo, self._redo = before, undo, redo
                raise
    return edit



class EditorService:
    """当前浏览器工程的进程内状态；页面单用户使用。

中性编辑器草稿提供者：不含论文示例、论文底图或任何预设数据；``ThesisService`` 在其上追加论文专用内容。
"""

    DEFAULT_NAME = DEFAULT_PROJECT_NAME
    IMPORT_NAME = "导入坐标"
    COORD_FORMAT = "坐标转换文本"
    ANGLE_FORMAT = "角度拓扑文本（(测站,后视,前视)；已知点记 -1,-2…）"
    Q_UNIT = Q_UNIT
    CALC_NOTE = CALC_NOTE
    ENGINE = ENGINE_ADJUSTMENT  # 中性编辑器：产品新平差引擎 + 严格单位；论文模式（ThesisService）仍用库级论文核
    DEFAULT_TOLERANCE_MM = None  # 中性编辑页不预设 20 mm 点位限差；未填写则不判定
    REPOSITORY = EditorRepository
    GRADE_OPTIONS = True  # 中性编辑器：可选 GB 50026-2020 核对表、自定义等级与局部原点；论文模式（ThesisService）关闭
    AUTO_ZONE = True  # 中性编辑器：空工程首点按经度自动选 3° 带；论文模式（ThesisService）关闭，保持固定 117°E

    def __init__(
        self,
        db_path: Optional[Path | str] = None,
    ) -> None:
        self.repository = self.REPOSITORY(db_path)
        self._lock = threading.RLock()
        self.state = self._new_state()
        self._undo, self._redo = [], []
        conn = connect(self.repository.path)
        try:
            with conn:
                conn.execute("CREATE TABLE IF NOT EXISTS thesis_draft (id INTEGER PRIMARY KEY CHECK(id=1), payload TEXT NOT NULL)")
                row = conn.execute("SELECT payload FROM thesis_draft WHERE id=1").fetchone()
            if row:
                draft = json.loads(row["payload"])
                self.state = draft["state"]
                self._undo, self._redo = draft["undo"], draft["redo"]
        finally:
            conn.close()

    def _new_state(self, name: Optional[str] = None):
        return _empty_state(name or self.DEFAULT_NAME, tolerance_mm=self.DEFAULT_TOLERANCE_MM)

    VIEW_BOUNDS = [73.0, 18.0, 135.0, 54.0]  # 中性编辑页的初始视野（中国大陆范围），不含任何底图影像

    def public_state(self, state):
        """编辑器页面与共享工程桥接使用的公开状态（子类可追加字段）。"""
        payload = _core_public_state(state)
        payload["basemap"] = {"bounds": list(self.VIEW_BOUNDS), "png_exists": False}
        if self.GRADE_OPTIONS:
            payload["network"].setdefault("grade_table", THESIS_TABLE_ID)
            if (state.get("network") or {}).get("repeats"):
                payload["network"]["repeats"] = {k: dict(v) for k, v in state["network"]["repeats"].items()}
            payload["grade_tables"] = grade_table_options()
            payload["grade_custom_name"] = CUSTOM_GRADE_NAME
            payload["grade_verification"] = {
                "edition": GB50026_2020_EDITION,
                "origin": GB50026_2020_ORIGIN,
                "sources": [dict(row) for row in GB50026_2020_SOURCES],
                "thesis_vs_standard": verify_thesis_table(),
            }
            lat, lon = _local_origin(state)
            payload["local_origin"] = {
                "lat": lat, "lon": lon, "custom": isinstance(state.get("local_origin"), Mapping),
                "default_lat": ORIGIN_LAT, "default_lon": ORIGIN_LON,
            }
        return payload

    def _persist_draft(self):
        conn = connect(self.repository.path)
        try:
            with conn:
                conn.execute("INSERT INTO thesis_draft(id,payload) VALUES(1,?) ON CONFLICT(id) DO UPDATE SET payload=excluded.payload",
                             (json.dumps(dict(state=self.state, undo=self._undo, redo=self._redo), ensure_ascii=False),))
        finally:
            conn.close()

    def save_named(self, name):
        with self._lock:
            candidate = copy.deepcopy(self.state)
            candidate["name"] = name.strip() or candidate["name"]
            undo = (self._undo + [copy.deepcopy(self.state)])[-20:] if candidate != self.state else self._undo
            redo = [] if candidate != self.state else self._redo
            saved = self.repository.save(name, candidate, draft=dict(state=candidate, undo=undo, redo=redo))
            self.state, self._undo, self._redo = candidate, undo, redo
            return saved

    def set_basemap_preference(self, settings):
        """Store the editor's basemap choice in the draft (saved with named projects / JSON export).

        Not an undoable edit, and undo/redo keep the current choice.
        """
        from .basemaps import normalize_basemap_preference
        try:
            pref = normalize_basemap_preference(settings)
        except ValueError as exc:
            raise EditorError(str(exc)) from exc
        with self._lock:
            merged = dict(self.state.get("basemap_preference") or {})
            merged.update(pref)
            self.state["basemap_preference"] = merged
            self._persist_draft()
            return dict(merged)

    # --- 自定义影像来源（草稿内；与 basemap_preference 一样不属于可撤销编辑，且不含密钥） ---
    def tile_sources(self):
        with self._lock:
            return copy.deepcopy(self.state.get("tile_sources") or [])

    def set_tile_sources(self, sources):
        with self._lock:
            if sources:
                self.state["tile_sources"] = copy.deepcopy(sources)
            else:
                self.state.pop("tile_sources", None)
            self._persist_draft()

    def restore_history(self, direction):
        with self._lock:
            source, target = (self._undo, self._redo) if direction == "undo" else (self._redo, self._undo)
            if not source:
                raise EditorError("没有可撤销/重做的修改")
            before = copy.deepcopy((self.state, self._undo, self._redo))
            try:
                target.append(copy.deepcopy(self.state))
                keep = self.state.get("basemap_preference")
                keep_sources = self.state.get("tile_sources")
                self.state = source.pop()
                if keep is not None:
                    self.state["basemap_preference"] = keep
                else:
                    self.state.pop("basemap_preference", None)
                if keep_sources:
                    self.state["tile_sources"] = keep_sources
                else:
                    self.state.pop("tile_sources", None)
                result = self.public_state(self.state)
                self._persist_draft()
                return result
            except Exception:
                self.state, self._undo, self._redo = before
                raise

    @_durable_edit
    def replace_draft(self, state):
        self.state = copy.deepcopy(state)
        return self.public_state(self.state)

    def _snap_geometry(self, x, y, tolerance, exclude=None):
        tolerance = _finite(tolerance, "点线吸附距离")
        if not 0 <= tolerance <= 1000:
            raise EditorError("点线吸附距离须为0–1000米")
        if not tolerance:
            return x, y
        points = {p["id"]: p for p in self.state["points"]}
        candidates = []
        for pid, point in points.items():
            if pid != exclude:
                candidates.append((hypot(x-point["x"], y-point["y"]), 0, str(pid), point["x"], point["y"]))
        for line in self.state["lines"]:
            if exclude in (line["from"], line["to"]):
                continue
            a, b = points[line["from"]], points[line["to"]]
            dx, dy = b["x"]-a["x"], b["y"]-a["y"]
            length2 = dx*dx + dy*dy
            if not length2:
                continue
            t = max(0, min(1, ((x-a["x"])*dx + (y-a["y"])*dy)/length2))
            sx, sy = a["x"]+t*dx, a["y"]+t*dy
            candidates.append((hypot(x-sx, y-sy), 1, str(line["id"]), sx, sy))
        eligible = [c for c in candidates if c[0] <= tolerance]
        if eligible:
            best = min(eligible)
            return best[3], best[4]
        return x, y

    @_durable_edit
    def reset(self, name: Optional[str] = None) -> Dict[str, Any]:
        with self._lock:
            self.state = self._new_state(name)
            return self.public_state(self.state)

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            return self.public_state(self.state)

    @_durable_edit
    def add_point(self, lon: float, lat: float, fixed: bool = False, snap_m: float = 0, snap_geometry_m: float = 0) -> Dict[str, Any]:
        lon = _finite(lon, "经度")
        lat = _finite(lat, "纬度")
        if not (-180.0 <= lon <= 180.0 and -90.0 < lat < 90.0):
            raise EditorError("经纬度超出合理范围")
        if self.AUTO_ZONE and not self.state["points"] and "projection" not in self.state:
            # 空工程第一次放点：按该点经度选标准 3° 带（高斯，中央子午线 = 3°×round(L/3°)），用户之后仍可手动改投影。
            self.state["projection"] = _projection({"projection": dict(
                central_meridian=float(3 * round(lon / 3)), zone_width=3, convention="gauss", false_easting_m=500000)})
        _project_xy(self.state, lat, lon)
        with self._lock:
            _ensure_geometry(self.state)
            seq = int(self.state["seq"].get("point", 0)) + 1
            name = _next_name(self.state, "points")
            x, y = _project_xy(self.state, lat, lon)
            if any(abs(p["x"]) < 100000 for p in self.state["points"]):
                ox, oy = _origin_xy(self.state)
                x, y = x - ox, y - oy
            step = _finite(snap_m, "吸附间距")
            if not 0 <= step <= 1000:
                raise EditorError("吸附间距须为0–1000米")
            if step:
                x, y = round(x / step) * step, round(y / step) * step
            x, y = self._snap_geometry(x, y, snap_geometry_m)
            if step or snap_geometry_m:
                ox, oy = _origin_xy(self.state) if any(abs(p["x"]) < 100000 for p in self.state["points"]) else (0, 0)
                lat, lon = _inverse_xy(self.state, x + ox, y + oy)
                _project_xy(self.state, lat, lon)
            point = {
                "id": f"p{seq}",
                "name": str(name),
                "lon": lon,
                "lat": lat,
                "x": x,
                "y": y,
                "fixed": bool(fixed),
            }
            self.state["points"].append(point)
            self.state["seq"]["point"] = seq
            _touch(self.state)
            return self.public_state(self.state)

    @_durable_edit
    def import_coordinates(self, text: str, name: str) -> Dict[str, Any]:
        """原子替换：论文高斯坐标文本，不把局部坐标猜成绝对坐标。"""
        if len(text.encode("utf-8")) > 1_000_000:
            raise EditorError("坐标文本不得超过 1 MB")
        try:
            coords = parse_coordinate_text(text)
        except ValueError as exc:
            raise EditorError(str(exc)) from exc
        if len(coords) > 2000:
            raise EditorError("本入口最多导入 2000 点")
        candidate = self._new_state(name.strip() or self.IMPORT_NAME)
        candidate["projection"] = _projection(self.state)
        for index, (label, (x, y)) in enumerate(coords.items(), 1):
            if not label.isdigit() or int(label) < 1 or str(int(label)) != label:
                raise EditorError("点号必须为无前导零的正整数，以便构线构角")
            if not isfinite(x) or not isfinite(y) or not 0 < x < 10000000 or not abs(y - candidate["projection"]["false_easting_m"]) < 900000:
                raise EditorError(f"点 {label} 需要绝对高斯坐标 x北/y东（m），不接受局部坐标或非有限数")
            lat, lon = _inverse_xy(candidate, x, y)
            _project_xy(candidate, lat, lon)
            candidate["points"].append(dict(id=f"p{index}", name=label, x=x, y=y,
                                            lon=lon, lat=lat, fixed=False))
        candidate["seq"]["point"] = len(coords)
        with self._lock:
            self.state = candidate
            return self.public_state(self.state)

    @_durable_edit
    def set_projection(self, settings):
        with self._lock:
            candidate = copy.deepcopy(self.state)
            candidate["projection"] = _projection({"projection": settings})
            local = any(abs(p["x"]) < 100000 for p in candidate["points"])
            origin = _origin_xy(candidate) if local else (0, 0)
            for point in candidate["points"]:
                x, y = _project_xy(candidate, point["lat"], point["lon"])
                point["x"], point["y"] = x - origin[0], y - origin[1]
            payload = self.public_state(candidate)
            self.state = candidate
            return payload

    @_durable_edit
    def import_state(self, raw):
        """先完整校验副本，再提交；引用使用稳定 id。"""
        try:
            if not isinstance(raw, dict) or raw.get("schema") != SCHEMA:
                raise EditorError(f"JSON schema 必须为 {SCHEMA}")
            if len(json.dumps(raw)) > 4000000:
                raise EditorError("JSON 不得超过 4 MB")
            candidate = self._new_state(str(raw.get("name") or "导入工程"))
            candidate["projection"] = _projection(raw)
            origin = raw.get("local_origin")
            if origin is not None:
                if not isinstance(origin, dict):
                    raise EditorError("local_origin 必须是 {lat, lon} 对象")
                if origin.get("custom", True):  # 导出的公开状态里 custom=false 表示默认值，不当作工程设置
                    candidate["local_origin"] = dict(lat=origin.get("lat"), lon=origin.get("lon"))
                    _local_origin(candidate)
            if raw.get("basemap_preference"):
                from .basemaps import normalize_basemap_preference
                try:
                    candidate["basemap_preference"] = normalize_basemap_preference(raw["basemap_preference"])
                except ValueError:
                    pass  # an invalid display preference must not block importing the network
            if isinstance(raw.get("tile_sources"), list):
                from .. import tilesource as _ts
                kept = []
                for item in raw["tile_sources"][:_ts.MAX_SOURCES]:
                    try:  # invalid / unsafe sources are dropped, never block importing the network; a literal key in a URL is not kept
                        clean, _secret = _ts.normalize_source(item)
                        kept.append(clean)
                    except _ts.TileSourceError:
                        continue
                if kept:
                    candidate["tile_sources"] = kept
            for key in ("points", "lines", "angles"):
                rows = raw.get(key)
                if not isinstance(rows, list) or len(rows) > 2000:
                    raise EditorError(f"{key} 必须为数组且不超过 2000 项")
                candidate[key] = copy.deepcopy(rows)
                ids = [str(row["id"]) for row in rows]
                if len(set(ids)) != len(ids) or any(not v for v in ids):
                    raise EditorError(f"{key} 编号重复或为空")
                candidate["seq"][key[:-1] if key != "points" else "point"] = max(
                    [len(rows)] + [int(v[1:]) for v in ids if v[1:].isdigit()])
            names = [str(p["name"]) for p in candidate["points"]]
            if len(set(names)) != len(names) or any(not v.isdigit() or int(v) < 1 for v in names):
                raise EditorError("点名必须为唯一正整数")
            for point in candidate["points"]:
                for key in ("x", "y", "lon", "lat"):
                    point[key] = _finite(point[key], key)
                _project_xy(candidate, point["lat"], point["lon"])
            local = any(abs(p["x"]) < 100000 for p in candidate["points"])
            origin = _origin_xy(candidate) if local else (0, 0)
            for point in candidate["points"]:
                x, y = _project_xy(candidate, point["lat"], point["lon"])
                if max(abs(point["x"] - (x - origin[0])), abs(point["y"] - (y - origin[1]))) > .05:
                    raise EditorError("JSON 双坐标与所选投影不一致（允许 0.05 m 舍入误差）")
            for line in candidate["lines"]:
                line.pop("_keep_length", None)
                line.pop("_keep_azimuth", None)
                if line["from"] == line["to"]:
                    raise EditorError("线的两端不能相同")
            for angle in candidate["angles"]:
                if len({angle[k] for k in ("backsight", "station", "foresight")}) != 3:
                    raise EditorError("角需要三个不同点")
            candidate["network"].update(raw.get("network", {}))
            network = candidate["network"]
            if not self.GRADE_OPTIONS:
                network.pop("grade_table", None)  # 论文模式只用表 3-1，不接受工程里的标准表 / 自定义等级
                network.pop("custom_grade", None)
            else:
                self._check_grade_config(network)
            _grade_payload(network["grade"], network)
            if network.get("tolerance_mm") is None or network.get("tolerance_mm") == "":
                if self.DEFAULT_TOLERANCE_MM is None:
                    network.pop("tolerance_mm", None)
                else:
                    network["tolerance_mm"] = float(self.DEFAULT_TOLERANCE_MM)
            else:
                network["tolerance_mm"] = parse_point_tolerance_mm(network["tolerance_mm"])
            if _finite(network.get("ellipse_scale", 2000.0), "ellipse_scale") <= 0:
                raise EditorError("ellipse_scale 必须为正数")
            for key in ("observed_edges", "added_edges", "observed_angles", "added_angles"):
                allowed = {r["id"] for r in candidate["lines" if "edges" in key else "angles"]}
                network[key] = _ids(network.get(key), allowed, key)
            self._check_repeats(network, candidate["lines"])
            payload = self.public_state(candidate)
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            raise EditorError(f"JSON 拓扑无效：{exc}") from exc
        with self._lock:
            self.state = candidate
        return payload

    @_durable_edit
    def move_point(self, point_id, lon, lat, snap_m=0, snap_geometry_m=0):
        with self._lock:
            if _point_by_ref(self.state, point_id).get("fixed"):
                raise EditorError("已知点默认锁定；请先在点库明确改为未知点后移动")
            lon, lat = _finite(lon, "经度"), _finite(lat, "纬度")
            step = _finite(snap_m, "吸附间距")
            if not 0 <= step <= 1000:
                raise EditorError("吸附间距须为0–1000米")
            x, y = _project_xy(self.state, lat, lon)
            local = any(abs(p["x"]) < 100000 for p in self.state["points"])
            ox, oy = _origin_xy(self.state) if local else (0, 0)
            x, y = x - ox, y - oy
            if step:
                x, y = round(x / step) * step, round(y / step) * step
            x, y = self._snap_geometry(x, y, snap_geometry_m, point_id)
            lat, lon = _inverse_xy(self.state, x + ox, y + oy)
            _project_xy(self.state, lat, lon)
            point = _point_by_ref(self.state, point_id)
            point.update(x=x, y=y, lon=lon, lat=lat)
            for line in self.state["lines"]:
                if point_id in (line["from"], line["to"]):
                    line.pop("_keep_length", None)
                    line.pop("_keep_azimuth", None)
            _touch(self.state)
            return self.public_state(self.state)

    @_durable_edit
    def set_point_fixed(self, point_id: str, fixed: bool) -> Dict[str, Any]:
        with self._lock:
            point = _point_by_ref(self.state, point_id)
            point["fixed"] = bool(fixed)
            _touch(self.state)
            return self.public_state(self.state)

    @_durable_edit
    def delete_point(self, point_id: str) -> Dict[str, Any]:
        with self._lock:
            point = _point_by_ref(self.state, point_id)
            pid = str(point["id"])
            self.state["points"] = [
                item for item in self.state["points"] if str(item["id"]) != pid
            ]
            removed_lines = {
                str(line["id"])
                for line in self.state["lines"]
                if pid in (str(line["from"]), str(line["to"]))
            }
            self.state["lines"] = [
                line for line in self.state["lines"] if str(line["id"]) not in removed_lines
            ]
            removed_angles = {
                str(angle["id"])
                for angle in self.state["angles"]
                if pid
                in (
                    str(angle["backsight"]),
                    str(angle["station"]),
                    str(angle["foresight"]),
                )
            }
            self.state["angles"] = [
                angle
                for angle in self.state["angles"]
                if str(angle["id"]) not in removed_angles
            ]
            network = self.state["network"]
            for key in ("observed_edges", "added_edges"):
                network[key] = [
                    item for item in network.get(key, []) if item not in removed_lines
                ]
            for key in ("observed_angles", "added_angles"):
                network[key] = [
                    item for item in network.get(key, []) if item not in removed_angles
                ]
            _reindex_names(self.state)
            _touch(self.state)
            return self.public_state(self.state)

    @_durable_edit
    def add_line(self, from_ref: str, to_ref: str) -> Dict[str, Any]:
        with self._lock:
            _ensure_geometry(self.state)
            a = _point_by_ref(self.state, from_ref)
            b = _point_by_ref(self.state, to_ref)
            if a["id"] == b["id"]:
                raise EditorError("起点与终点不能相同")
            for line in self.state["lines"]:
                if {str(line["from"]), str(line["to"])} == {str(a["id"]), str(b["id"])}:
                    raise EditorError("该边已存在", status_code=409)
            seq = int(self.state["seq"].get("line", 0)) + 1
            line = {
                "id": f"l{seq}",
                "name": _next_name(self.state, "lines"),
                "from": a["id"],
                "to": b["id"],
            }
            length, azimuth = _line_geometry(self.state, line)
            line["length"] = length
            line["azimuth"] = azimuth
            self.state["lines"].append(line)
            self.state["seq"]["line"] = seq
            _touch(self.state)
            return self.public_state(self.state)

    @_durable_edit
    def delete_line(self, line_id: str) -> Dict[str, Any]:
        with self._lock:
            line = _line_by_id(self.state, line_id)
            lid = str(line["id"])
            self.state["lines"] = [
                item for item in self.state["lines"] if str(item["id"]) != lid
            ]
            network = self.state["network"]
            network["observed_edges"] = [
                item for item in network.get("observed_edges", []) if item != lid
            ]
            network["added_edges"] = [
                item for item in network.get("added_edges", []) if item != lid
            ]
            if isinstance(network.get("repeats"), dict):
                network["repeats"].pop(lid, None)
                if not network["repeats"]:
                    network.pop("repeats", None)
            _reindex_names(self.state)
            _touch(self.state)
            return self.public_state(self.state)

    @_durable_edit
    def add_angle(
        self, backsight_ref: str, station_ref: str, foresight_ref: str
    ) -> Dict[str, Any]:
        with self._lock:
            _ensure_geometry(self.state)
            b = _point_by_ref(self.state, backsight_ref)
            s = _point_by_ref(self.state, station_ref)
            f = _point_by_ref(self.state, foresight_ref)
            if len({str(b["id"]), str(s["id"]), str(f["id"])}) < 3:
                raise EditorError("后视、测站、前视必须是三个不同的点")
            for angle in self.state["angles"]:
                if (
                    str(angle["backsight"]) == str(b["id"])
                    and str(angle["station"]) == str(s["id"])
                    and str(angle["foresight"]) == str(f["id"])
                ):
                    raise EditorError("该角已存在", status_code=409)
            seq = int(self.state["seq"].get("angle", 0)) + 1
            angle = {
                "id": f"a{seq}",
                "name": _next_name(self.state, "angles"),
                "backsight": b["id"],
                "station": s["id"],
                "foresight": f["id"],
            }
            angle["value"] = _angle_value(self.state, angle)
            self.state["angles"].append(angle)
            self.state["seq"]["angle"] = seq
            _touch(self.state)
            return self.public_state(self.state)

    @_durable_edit
    def delete_angle(self, angle_id: str) -> Dict[str, Any]:
        with self._lock:
            angle = _angle_by_id(self.state, angle_id)
            aid = str(angle["id"])
            self.state["angles"] = [
                item for item in self.state["angles"] if str(item["id"]) != aid
            ]
            network = self.state["network"]
            network["observed_angles"] = [
                item for item in network.get("observed_angles", []) if item != aid
            ]
            network["added_angles"] = [
                item for item in network.get("added_angles", []) if item != aid
            ]
            _reindex_names(self.state)
            _touch(self.state)
            return self.public_state(self.state)

    @_durable_edit
    def configure_network(self, payload: Mapping[str, Any]) -> Dict[str, Any]:
        network = self.state["network"]
        known_edges = {str(line["id"]) for line in self.state["lines"]}
        known_angles = {str(angle["id"]) for angle in self.state["angles"]}
        if self.GRADE_OPTIONS:
            self._configure_grade(network, payload)
        if "grade" in payload and payload["grade"] is not None:
            _grade_payload(str(payload["grade"]), network)
            network["grade"] = str(payload["grade"])
        _grade_payload(str(network.get("grade", "二级")), network)  # 表 / 自定义参数变化后，当前等级必须仍然有效
        if "observed_edges" in payload:
            network["observed_edges"] = _ids(
                payload.get("observed_edges"), known_edges, "观测边"
            )
        if "observed_angles" in payload:
            network["observed_angles"] = _ids(
                payload.get("observed_angles"), known_angles, "观测角"
            )
        if "added_edges" in payload:
            network["added_edges"] = _ids(
                payload.get("added_edges"), known_edges, "新增观测边"
            )
        if "added_angles" in payload:
            network["added_angles"] = _ids(
                payload.get("added_angles"), known_angles, "新增观测角"
            )
        if "tolerance_mm" in payload:
            raw = payload["tolerance_mm"]
            if raw is None or raw == "":
                if self.DEFAULT_TOLERANCE_MM is None:
                    network.pop("tolerance_mm", None)
                else:
                    network["tolerance_mm"] = float(self.DEFAULT_TOLERANCE_MM)
            else:
                network["tolerance_mm"] = parse_point_tolerance_mm(raw)
        if "ellipse_scale" in payload and payload["ellipse_scale"] is not None:
            scale = _finite(payload["ellipse_scale"], "误差椭圆放大倍数")
            if scale <= 0:
                raise EditorError("误差椭圆放大倍数必须为正")
            network["ellipse_scale"] = scale
        if "show_ellipses" in payload:
            network["show_ellipses"] = bool(payload["show_ellipses"])
        if "repeats" in payload:
            if not self.GRADE_OPTIONS:
                raise EditorError("论文模式不支持重复观测设置", status_code=404)
            network["repeats"] = payload["repeats"]
            self._check_repeats(network, self.state["lines"])
        # “新增观测”必须相对基准观测集是新增的，避免同一观测被重复计数。
        network["added_edges"] = [
            item
            for item in network.get("added_edges", [])
            if item not in network.get("observed_edges", [])
        ]
        network["added_angles"] = [
            item
            for item in network.get("added_angles", [])
            if item not in network.get("observed_angles", [])
        ]
        _touch(self.state)
        return self.public_state(self.state)

    def _check_repeats(self, network: Dict[str, Any], lines: Sequence[Mapping[str, Any]]) -> None:
        """中性编辑器：``network.repeats`` = {线 id: {n, correlation}}；论文模式不接受；空则去掉键。"""
        from ..repeats import RepeatsError, normalize_line_repeats
        if "repeats" not in network:
            return
        if not self.GRADE_OPTIONS:
            network.pop("repeats", None)
            return
        try:
            clean = normalize_line_repeats(network["repeats"], [str(line["id"]) for line in lines])
        except RepeatsError as exc:
            raise EditorError(str(exc)) from exc
        if clean:
            network["repeats"] = clean
        else:
            network.pop("repeats", None)

    @staticmethod
    def _check_grade_config(network: Dict[str, Any]) -> None:
        """校验并规范化工程里的 ``grade_table`` / ``custom_grade``（失败抛 :class:`EditorError`）。"""
        table = network.get("grade_table")
        if table in (None, "", THESIS_TABLE_ID):
            network.pop("grade_table", None)
        elif table != GB50026_TABLE_ID:
            raise EditorError(f"未知等级表 {table!r}，可选：{THESIS_TABLE_ID}, {GB50026_TABLE_ID}")
        if network.get("custom_grade") is None:
            network.pop("custom_grade", None)
        else:
            try:
                g = custom_grade(network["custom_grade"])
            except ValueError as exc:
                raise EditorError(str(exc)) from exc
            network["custom_grade"] = dict(
                mean_side_km=g.mean_side_km, angle_sigma_arcsec=g.angle_sigma_arcsec, a_mm=g.a_mm,
                b_ppm=g.b_ppm, max_relative_denominator=g.max_relative_denominator,
            )

    @classmethod
    def _configure_grade(cls, network: Dict[str, Any], payload: Mapping[str, Any]) -> None:
        if "grade_table" in payload:
            network["grade_table"] = payload["grade_table"]
        if "custom_grade" in payload:
            network["custom_grade"] = payload["custom_grade"]
            if payload["custom_grade"] is None and "grade" not in payload and network.get("grade") == CUSTOM_GRADE_NAME:
                network["grade"] = "二级"
        cls._check_grade_config(network)

    @_durable_edit
    def set_local_origin(self, payload: Mapping[str, Any]) -> Dict[str, Any]:
        """设置（或用 ``reset`` 恢复默认的）局部坐标原点经纬度。

        只对“局部（小数值）平面坐标”的工程有几何意义：平面坐标 x/y 不变，点的经纬度（地图位置）按新原点重算，
        因此平差结果不受影响；``auto_zone`` 为真时同时把投影设为原点经度所在的 3° 高斯带。
        """
        if not self.GRADE_OPTIONS:
            raise EditorError("论文模式不提供局部原点设置", status_code=404)
        if not isinstance(payload, Mapping):
            raise EditorError("请求体必须是对象")
        with self._lock:
            candidate = copy.deepcopy(self.state)
            if payload.get("reset"):
                candidate.pop("local_origin", None)
            else:
                lat = _finite(payload.get("lat"), "局部原点纬度")
                lon = _finite(payload.get("lon"), "局部原点经度")
                candidate["local_origin"] = dict(lat=lat, lon=lon)
            _local_origin(candidate)  # 范围校验
            if payload.get("auto_zone"):
                lon = _local_origin(candidate)[1]
                candidate["projection"] = _projection({"projection": dict(
                    central_meridian=float(3 * round(lon / 3)), zone_width=3, convention="gauss", false_easting_m=500000)})
            _project_xy(candidate, *_local_origin(candidate))  # 原点必须落在当前投影带内
            if any(abs(p["x"]) < 100000 for p in candidate["points"]):
                ox, oy = _origin_xy(candidate)
                for point in candidate["points"]:
                    lat, lon = _inverse_xy(candidate, float(point["x"]) + ox, float(point["y"]) + oy)
                    _project_xy(candidate, lat, lon)  # 跨带则报错并整体回滚
                    point["lat"], point["lon"] = lat, lon
            _touch(candidate)
            payload_out = self.public_state(candidate)
            self.state = candidate
            return payload_out

    def calculate(self) -> Dict[str, Any]:
        with self._lock:
            _ensure_geometry(self.state)
            result = calculate_state(
                self.state, q_unit=self.Q_UNIT, note=self.CALC_NOTE, engine=self.ENGINE,
                default_tolerance_mm=self.DEFAULT_TOLERANCE_MM,
            )
            result["projection"] = _projection(self.state)
            return result

    def export_coordinates(self) -> Dict[str, Any]:
        with self._lock:
            _ensure_geometry(self.state)
            coords = {
                str(point["name"]): (float(point["x"]), float(point["y"]))
                for point in self.state["points"]
            }
            if not coords:
                raise EditorError("点库为空，无法导出")
            names = [str(point["name"]) for point in self.state["points"]]
            text = export_coordinate_text(coords, names, precision=9)
            return {
                "format": self.COORD_FORMAT,
                "text": text,
                "n_points": len(names),
                "separator": "点号；x，y",
            }

    def export_angles(self) -> Dict[str, Any]:
        with self._lock:
            _ensure_geometry(self.state)
            if not self.state["angles"]:
                raise EditorError("角库为空，无法导出")
            fixed = [
                str(point["name"])
                for point in self.state["points"]
                if point.get("fixed")
            ]
            unknown = [
                str(point["name"])
                for point in self.state["points"]
                if not point.get("fixed")
            ]
            unknown_ids = {name: index + 1 for index, name in enumerate(unknown)}
            triples = []
            for angle in self.state["angles"]:
                triples.append(
                    (
                        str(_point_by_ref(self.state, angle["backsight"])["name"]),
                        str(_point_by_ref(self.state, angle["station"])["name"]),
                        str(_point_by_ref(self.state, angle["foresight"])["name"]),
                    )
                )
            text = export_angle_topology(
                triples,
                known_names=fixed,
                order="station_first",
                unknown_ids=unknown_ids,
            )
            return {
                "format": self.ANGLE_FORMAT,
                "text": text,
                "n_angles": len(triples),
                "known_names": fixed,
                "unknown_ids": unknown_ids,
            }

