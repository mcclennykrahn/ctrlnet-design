"""中性编辑器核心：工程状态（点/线/角/网）、投影、几何派生与公开状态序列化。

本模块不含任何论文专用页面、示例或持久化逻辑，也不依赖 :class:`ThesisService`；
``/thesis`` 页面（:mod:`ctrlnet.webmap.thesis_web`）、共享工程桥接
（:mod:`ctrlnet.webmap.project_bridge`）与方案树（:mod:`ctrlnet.webmap.scenario_tree`）
共用这里的纯函数。状态结构 ``SCHEMA`` 保持 ``ctrlnet.thesis.web/1``，以兼容已保存的存档与方案元数据。
默认状态为空工程，不预设任何点位或算例。
"""

from __future__ import annotations

import copy
from datetime import datetime, timezone
from math import atan2, degrees, hypot, isfinite
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

import numpy as np

from ..store import EDITOR_STATE_KEY  # noqa: F401  (re-exported)
from ..geodesy import gauss_forward, gauss_inverse
from ..netgrades import (
    CUSTOM_GRADE_NAME,
    GB50026_TABLE_ID,
    GRADES,
    THESIS_TABLE_ID,
    custom_grade,
    get_grade,
    grade_row,
    grade_table,
    suggest_grade,
)

DEFAULT_CENTRAL_MERIDIAN = 117.0
# 旧版工程（局部小坐标）沿用的历史锚点；仅用于补齐缺失的经纬度，不是产品默认数据。
ORIGIN_LAT = 34.200
ORIGIN_LON = 117.200
SCHEMA = "ctrlnet.thesis.web/1"
DEFAULT_PROJECT_NAME = "未命名工程"


class EditorError(Exception):
    """带 HTTP 状态码的业务错误。"""

    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = int(status_code)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _finite(value: Any, field: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise EditorError(f"{field} 必须是数值") from None
    if not isfinite(number):
        raise EditorError(f"{field} 必须是有限数值")
    return number


def _round(value: float, digits: int) -> float:
    return float(f"{float(value):.{int(digits)}f}")


def _plane_length_azimuth(
    x1: float, y1: float, x2: float, y2: float
) -> Tuple[float, float]:
    dx = float(x2) - float(x1)
    dy = float(y2) - float(y1)
    return hypot(dx, dy), degrees(atan2(dy, dx)) % 360.0


def _angle_at(
    backsight: Mapping[str, Any],
    station: Mapping[str, Any],
    foresight: Mapping[str, Any],
) -> float:
    _, az_back = _plane_length_azimuth(
        float(station["x"]), float(station["y"]), float(backsight["x"]), float(backsight["y"])
    )
    _, az_fore = _plane_length_azimuth(
        float(station["x"]), float(station["y"]), float(foresight["x"]), float(foresight["y"])
    )
    return (az_fore - az_back) % 360.0


def _lonlat_from_local(x: float, y: float) -> Tuple[float, float]:
    """把算例 2 的局部平面坐标放到徐州附近。

    局部坐标以已知点 8 为原点；这里用高斯反算把它锚定到
    ``ORIGIN_LAT/ORIGIN_LON`` 对应的平面位置，保证“反算经纬度 → 地图点击
    → 正算平面坐标”能还原同一组局部坐标（往返误差 < 1e-6 m），而不是用
    固定 110574 m/° 的近似换算引入米级缩放。
    """
    origin_x, origin_y = gauss_forward(
        ORIGIN_LAT, ORIGIN_LON, central_meridian=DEFAULT_CENTRAL_MERIDIAN
    )
    lat, lon = gauss_inverse(
        origin_x + float(x),
        origin_y + float(y),
        central_meridian=DEFAULT_CENTRAL_MERIDIAN,
    )
    return lon, lat


def _local_from_lonlat(lon: float, lat: float) -> Tuple[float, float]:
    origin_x, origin_y = gauss_forward(
        ORIGIN_LAT, ORIGIN_LON, central_meridian=DEFAULT_CENTRAL_MERIDIAN
    )
    x, y = gauss_forward(
        float(lat), float(lon), central_meridian=DEFAULT_CENTRAL_MERIDIAN
    )
    return x - origin_x, y - origin_y


def _projection(state):
    raw = state.get("projection", {})
    cm = _finite(raw.get("central_meridian", 117), "中央子午线")
    width = _finite(raw.get("zone_width", 3), "带宽")
    convention = raw.get("convention", "gauss")
    fe = _finite(raw.get("false_easting_m", 500000), "假东")
    if not -180 <= cm <= 180 or width not in (3, 6) or convention not in ("gauss", "utm") or abs(fe) > 10000000:
        raise EditorError("投影参数无效：中央子午线 -180～180，带宽 3/6，约定 gauss/utm")
    return dict(central_meridian=cm, zone_width=width, convention=convention,
                false_easting_m=fe, zone_number=round(cm / width) if convention == "gauss" else round((cm + 183) / 6),
                ellipsoid="CGCS2000" if convention == "gauss" else "WGS84",
                axis="x 北 / y 东（m）", map_crs="WGS84 / EPSG:3857")


def _project_xy(state, lat, lon):
    p = _projection(state)
    if abs(lon - p["central_meridian"]) > p["zone_width"] / 2 or not -85 < lat < 85:
        raise EditorError(f"跨带/带外坐标：超出中央子午线 {p['central_meridian']}° 的 {p['zone_width']}° 带")
    x, y = gauss_forward(lat, lon, central_meridian=p["central_meridian"],
                         zone_width=p["zone_width"], false_easting=0, ellipsoid=p["ellipsoid"])
    k = .9996 if p["convention"] == "utm" else 1
    return x * k, y * k + p["false_easting_m"]


def _inverse_xy(state, x, y):
    p = _projection(state)
    k = .9996 if p["convention"] == "utm" else 1
    return gauss_inverse(x / k, (y - p["false_easting_m"]) / k,
                         central_meridian=p["central_meridian"], zone_width=p["zone_width"],
                         false_easting=0, ellipsoid=p["ellipsoid"])


def _local_origin(state: Mapping[str, Any]) -> Tuple[float, float]:
    """局部（小数值）平面坐标对应的经纬度锚点：优先用工程自带的 ``local_origin``，否则沿用历史默认值。"""
    raw = state.get("local_origin") if isinstance(state, Mapping) else None
    if isinstance(raw, Mapping):
        lat = _finite(raw.get("lat"), "局部原点纬度")
        lon = _finite(raw.get("lon"), "局部原点经度")
        if not (-85 < lat < 85 and -180 <= lon <= 180):
            raise EditorError("局部原点经纬度超出范围")
        return lat, lon
    return ORIGIN_LAT, ORIGIN_LON


def _origin_xy(state: Mapping[str, Any]) -> Tuple[float, float]:
    lat, lon = _local_origin(state)
    return _project_xy(state, lat, lon)


def _empty_state(name: str = DEFAULT_PROJECT_NAME, *, tolerance_mm: Optional[float] = None) -> Dict[str, Any]:
    """中性空工程默认不设点位限差（``tolerance_mm=None``）。论文模式传入 20.0。"""
    network = {
        "grade": "二级",
        "observed_edges": [],
        "observed_angles": [],
        "added_edges": [],
        "added_angles": [],
        "ellipse_scale": 2000.0,
        "show_ellipses": True,
    }
    if tolerance_mm is not None:
        network["tolerance_mm"] = float(tolerance_mm)
    return {
        "schema": SCHEMA,
        "name": name,
        "created_at": _now(),
        "updated_at": _now(),
        "points": [],
        "lines": [],
        "angles": [],
        "network": network,
        "seq": {"point": 0, "line": 0, "angle": 0},
    }


def _point_by_ref(state: Mapping[str, Any], ref: Any) -> Dict[str, Any]:
    text = str(ref).strip()
    if not text:
        raise EditorError("点号不能为空")
    for point in state.get("points", []):
        if str(point.get("id")) == text:
            return point
    for point in state.get("points", []):
        if str(point.get("name")) == text:
            return point
    raise EditorError(f"不存在点 {text!r}", status_code=404)


def _line_by_id(state: Mapping[str, Any], line_id: str) -> Dict[str, Any]:
    for line in state.get("lines", []):
        if str(line.get("id")) == str(line_id):
            return line
    raise EditorError(f"不存在线 {line_id!r}", status_code=404)


def _angle_by_id(state: Mapping[str, Any], angle_id: str) -> Dict[str, Any]:
    for angle in state.get("angles", []):
        if str(angle.get("id")) == str(angle_id):
            return angle
    raise EditorError(f"不存在角 {angle_id!r}", status_code=404)


def _ids(values: Any, allowed: set[str], label: str) -> List[str]:
    if values is None:
        return []
    if not isinstance(values, (list, tuple, set)):
        raise EditorError(f"{label} 必须是数组")
    result: List[str] = []
    for value in values:
        text = str(value)
        if text and text not in allowed:
            raise EditorError(f"{label} 中存在无效编号 {text!r}")
        if text and text not in result:
            result.append(text)
    return result


def _reindex_names(state: Dict[str, Any]) -> None:
    """按当前顺序重排点名/线号/角号；引用使用稳定 id，不受影响。"""
    for index, point in enumerate(state.get("points", []), start=1):
        point["name"] = str(index)
    for index, line in enumerate(state.get("lines", []), start=1):
        line["name"] = index
    for index, angle in enumerate(state.get("angles", []), start=1):
        angle["name"] = index


def _next_name(state: Mapping[str, Any], key: str) -> int:
    existing = [
        int(item.get("name"))
        for item in state.get(key, [])
        if str(item.get("name", "")).isdigit()
    ]
    return max([*existing, 0]) + 1


def _touch(state: Dict[str, Any]) -> None:
    state["updated_at"] = _now()


def _ensure_geometry(state: Dict[str, Any]) -> None:
    """按工程投影补齐坐标；旧工程沿用徐州默认值。"""
    for point in state.get("points", []):
        lon = point.get("lon")
        lat = point.get("lat")
        x = point.get("x")
        y = point.get("y")
        if (x is None or y is None) and lon is not None and lat is not None:
            x, y = _project_xy(state, float(lat), float(lon))
            point["x"], point["y"] = x, y
        if (lon is None or lat is None) and x is not None and y is not None:
            ox, oy = _origin_xy(state) if abs(float(x)) < 100000 else (0, 0)
            lat, lon = _inverse_xy(state, float(x) + ox, float(y) + oy)
            point["lon"], point["lat"] = lon, lat
        if x is None or y is None or lon is None or lat is None:
            raise EditorError(f"点 {point.get('name')!r} 缺少坐标")
        point["x"] = float(x)
        point["y"] = float(y)
        point["lon"] = float(lon)
        point["lat"] = float(lat)
        point["fixed"] = bool(point.get("fixed", False))


def _line_geometry(state: Mapping[str, Any], line: Mapping[str, Any]) -> Tuple[float, float]:
    a = _point_by_ref(state, line.get("from"))
    b = _point_by_ref(state, line.get("to"))
    return _plane_length_azimuth(a["x"], a["y"], b["x"], b["y"])


def _angle_value(state: Mapping[str, Any], angle: Mapping[str, Any]) -> float:
    b = _point_by_ref(state, angle.get("backsight"))
    s = _point_by_ref(state, angle.get("station"))
    f = _point_by_ref(state, angle.get("foresight"))
    return _angle_at(b, s, f)


def _refresh_derived(state: Dict[str, Any]) -> None:
    for line in state.get("lines", []):
        length, azimuth = _line_geometry(state, line)
        if line.get("_keep_length"):
            line["length"] = float(line.get("length", length))
        else:
            line["length"] = length
        if line.get("_keep_azimuth"):
            line["azimuth"] = float(line.get("azimuth", azimuth))
        else:
            line["azimuth"] = azimuth
    for angle in state.get("angles", []):
        angle["value"] = _angle_value(state, angle)


LOCAL_NOTE = "局部平面坐标；经纬度仅用于地图显示，不代表真实位置"
LEGACY_LOCAL_NOTE = "局部平面锚定徐州原点"  # 仅 /thesis 论文模式沿用（thesis_web 传入）


def _public_state(state: Dict[str, Any], *, local_note: str = LOCAL_NOTE) -> Dict[str, Any]:
    """中性公开状态；``/thesis`` 页面在其上追加论文离线底图元数据，并沿用历史局部坐标注记（见 thesis_web）。"""
    _ensure_geometry(state)
    _refresh_derived(state)
    network = state.get("network", {})
    point_by_id = {str(p["id"]): p for p in state.get("points", [])}
    lines = []
    for line in state.get("lines", []):
        a = point_by_id[str(line["from"])]
        b = point_by_id[str(line["to"])]
        lines.append(
            {
                "id": line["id"],
                "name": int(line.get("name", 0)),
                "from": line["from"],
                "to": line["to"],
                "from_name": a["name"],
                "to_name": b["name"],
                "length": _round(line["length"], 4),
                "azimuth": _round(line["azimuth"], 4),
                "status": (
                    "added"
                    if line["id"] in network.get("added_edges", [])
                    else "observed"
                    if line["id"] in network.get("observed_edges", [])
                    else "graph"
                ),
            }
        )
    angles = []
    for angle in state.get("angles", []):
        b = point_by_id[str(angle["backsight"])]
        s = point_by_id[str(angle["station"])]
        f = point_by_id[str(angle["foresight"])]
        angles.append(
            {
                "id": angle["id"],
                "name": int(angle.get("name", 0)),
                "backsight": angle["backsight"],
                "station": angle["station"],
                "foresight": angle["foresight"],
                "backsight_name": b["name"],
                "station_name": s["name"],
                "foresight_name": f["name"],
                "value": _round(angle["value"], 4),
                "status": (
                    "added"
                    if angle["id"] in network.get("added_angles", [])
                    else "observed"
                    if angle["id"] in network.get("observed_angles", [])
                    else "graph"
                ),
            }
        )
    points = []
    for point in state.get("points", []):
        points.append(
            {
                "id": point["id"],
                "name": point["name"],
                "lon": float(point["lon"]),
                "lat": float(point["lat"]),
                "x": float(point["x"]),
                "y": float(point["y"]),
                "fixed": bool(point.get("fixed", False)),
            }
        )
    lengths = [line["length"] for line in lines]
    mean_side = float(np.mean(lengths)) if lengths else 0.0
    try:
        suggested = (
            suggest_grade(mean_side, network.get("grade_table")).name
            if mean_side > 0 else str(network.get("grade", "二级"))
        )
    except ValueError:
        suggested = str(network.get("grade", "二级"))
    payload = {
        "projection": dict(_projection(state),
            local=any(abs(p["x"]) < 100000 for p in points),
            note=local_note if any(abs(p["x"]) < 100000 for p in points) else "工程投影；WGS84 显示未应用基准七参数"),
        "schema": state.get("schema", SCHEMA),
        "name": state.get("name", DEFAULT_PROJECT_NAME),
        "created_at": state.get("created_at"),
        "updated_at": state.get("updated_at"),
        "points": points,
        "lines": lines,
        "angles": angles,
        "network": {
            "grade": str(network.get("grade", "二级")),
            "observed_edges": list(network.get("observed_edges", [])),
            "observed_angles": list(network.get("observed_angles", [])),
            "added_edges": list(network.get("added_edges", [])),
            "added_angles": list(network.get("added_angles", [])),
            "tolerance_mm": (None if network.get("tolerance_mm") is None else float(network["tolerance_mm"])),
            "ellipse_scale": float(network.get("ellipse_scale", 200.0)),
            "show_ellipses": bool(network.get("show_ellipses", True)),
            # 仅在工程显式选择了标准表或自定义等级时出现；缺省时与历史公开状态逐字节一致
            **({"grade_table": str(network["grade_table"])} if network.get("grade_table") else {}),
            **({"custom_grade": dict(network["custom_grade"])} if isinstance(network.get("custom_grade"), Mapping) else {}),
        },
        "seq": dict(state.get("seq", {})),
        "summary": {
            "n_points": len(points),
            "n_known": sum(1 for point in points if point["fixed"]),
            "n_unknown": sum(1 for point in points if not point["fixed"]),
            "n_lines": len(lines),
            "n_angles": len(angles),
            "avg_side_m": _round(mean_side, 4),
            "suggested_grade": suggested,
        },
        "grade_table": [
            grade_row(grade)
            for grade in (
                grade_table(network.get("grade_table")).values()
                if network.get("grade_table") else GRADES
            )
        ],
        "basemap_preference": state.get("basemap_preference"),
        "offline": True,
        "server_bind": "127.0.0.1",
    }
    if state.get("tile_sources"):  # 项目自定义影像来源（不含密钥）；没有时不出现该字段，保持论文模式输出不变
        payload["tile_sources"] = copy.deepcopy(state["tile_sources"])
    return payload


def _grade_payload(name: str, network: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    """等级参数。``network`` 给出时按工程选择的等级表 / 自定义等级解析；默认（缺省）与论文表 3-1 完全一致。"""
    table = (network or {}).get("grade_table") if isinstance(network, Mapping) else None
    if str(name).strip() == CUSTOM_GRADE_NAME:
        try:
            raw = network.get("custom_grade") if isinstance(network, Mapping) else None
            if raw is None:
                raise ValueError("尚未设置自定义等级参数")
            return dict(grade_row(custom_grade(raw)), source="custom")
        except ValueError as exc:
            raise EditorError(str(exc)) from exc
    try:
        grade = get_grade(name, table)
    except ValueError as exc:
        raise EditorError(str(exc)) from exc
    payload = grade_row(grade)
    if table not in (None, "", THESIS_TABLE_ID):
        payload["source"] = str(table)
    return payload


