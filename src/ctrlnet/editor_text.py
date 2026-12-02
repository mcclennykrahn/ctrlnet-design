"""中性的坐标文本与角度拓扑导入导出（「点1；x，y」「[-1,1,2;...]」）。

不依赖论文计算核。:mod:`ctrlnet.thesis` 为兼容旧导入而重新导出同名函数。
"""

from __future__ import annotations

import re
from math import isfinite
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple, Union


def _coerce_point_map(
    points: Union[Mapping[str, Sequence[float]], Iterable[Any]],
) -> Dict[str, Tuple[float, float]]:
    """把映射、带 name/N/E 的点对象或 ``(name, x, y)`` 序列统一为坐标表（x 北、y 东）。"""
    result: Dict[str, Tuple[float, float]] = {}
    if isinstance(points, Mapping):
        for name, value in points.items():
            if len(value) != 2:
                raise ValueError(f"点 {name!r} 的坐标必须是 (x, y)")
            result[str(name)] = (float(value[0]), float(value[1]))
        return result
    for item in points:
        if hasattr(item, "E") and hasattr(item, "N") and hasattr(item, "name"):
            result[str(item.name)] = (float(item.N), float(item.E))
        elif isinstance(item, (tuple, list)) and len(item) == 3:
            result[str(item[0])] = (float(item[1]), float(item[2]))
        else:
            raise TypeError(f"无法解析点坐标：{item!r}")
    return result


def _split_topology(text: str) -> List[List[int]]:
    raw = str(text).strip()
    raw = raw.replace("，", ",").replace("；", ";").replace(" ", "")
    if raw.startswith("["):
        raw = raw[1:]
    if raw.endswith("]"):
        raw = raw[:-1]
    triples: List[List[int]] = []
    for chunk in raw.split(";"):
        chunk = chunk.strip()
        if not chunk:
            continue
        parts = [p for p in chunk.split(",") if p != ""]
        if len(parts) != 3:
            raise ValueError(f"角度拓扑每组必须三个编号：{chunk!r}")
        triples.append([int(p) for p in parts])
    if not triples:
        raise ValueError("角度拓扑为空")
    return triples


def parse_angle_topology(
    text: str,
    *,
    known_names: Sequence[str] = ("8", "9"),
    order: str = "station_first",
) -> List[Tuple[str, str, str]]:
    """解析 ``[-1,1,2;-2,-1,2;...]`` 形式的角度拓扑。

    负编号 ``-1``、``-2`` … 依次映射到 ``known_names``；正编号保留为点名。
    返回规范化的 ``(后视, 测站, 前视)`` 三元组列表。

    ``order="station_first"`` 表示原文三元组为 ``(测站, 后视, 前视)``；
    ``order="backsight_first"`` 表示原文即为 ``(后视, 测站, 前视)``。
    """
    known = [str(k) for k in known_names]
    mode = str(order).strip().lower()
    if mode not in ("station_first", "backsight_first"):
        raise ValueError("order 只能是 'station_first' 或 'backsight_first'")
    angles: List[Tuple[str, str, str]] = []
    for triple in _split_topology(text):
        names: List[str] = []
        for value in triple:
            if value < 0:
                index = -value - 1
                if index >= len(known):
                    raise ValueError(
                        f"负编号 {value} 超出已知点表 {tuple(known_names)!r}"
                    )
                names.append(known[index])
            elif value == 0:
                raise ValueError("角度拓扑中不允许编号 0")
            else:
                names.append(str(value))
        if mode == "station_first":
            station, backsight, foresight = names
        else:
            backsight, station, foresight = names
        angles.append((backsight, station, foresight))
    return angles


def export_angle_topology(
    angles: Iterable[Sequence[str]],
    *,
    known_names: Sequence[str] = ("8", "9"),
    order: str = "station_first",
    unknown_ids: Optional[Mapping[str, int]] = None,
    include_brackets: bool = True,
) -> str:
    """把 ``(后视, 测站, 前视)`` 角列表导出为论文的 ``[-1,1,2;...]`` 文本。"""
    known = [str(k) for k in known_names]
    known_to_negative = {name: -(i + 1) for i, name in enumerate(known)}
    mapping = dict(unknown_ids or {})
    if mapping:
        used = set(mapping.values())
        if any(v <= 0 or int(v) != v for v in used):
            raise ValueError("unknown_ids 必须是正整数编号")
        if len(used) != len(mapping):
            raise ValueError("unknown_ids 的编号必须唯一")

    def code(name: Any) -> int:
        text = str(name)
        if text in known_to_negative:
            return known_to_negative[text]
        if text in mapping:
            return int(mapping[text])
        try:
            value = int(text)
        except ValueError:
            raise ValueError(
                f"未知点 {text!r} 没有数字编号；请提供 unknown_ids"
            ) from None
        if value <= 0:
            raise ValueError(f"未知点编号必须为正整数：{text!r}")
        return value

    mode = str(order).strip().lower()
    if mode not in ("station_first", "backsight_first"):
        raise ValueError("order 只能是 'station_first' 或 'backsight_first'")
    chunks: List[str] = []
    for angle in angles:
        if len(angle) != 3:
            raise ValueError("每个角度必须给出三个点")
        backsight, station, foresight = (str(v) for v in angle)
        if mode == "station_first":
            triple = (station, backsight, foresight)
        else:
            triple = (backsight, station, foresight)
        chunks.append(",".join(str(code(v)) for v in triple))
    text = ";".join(chunks)
    return f"[{text}]" if include_brackets else text


def export_coordinate_text(
    points: Union[Mapping[str, Sequence[float]], Iterable[Any]],
    names: Optional[Sequence[str]] = None,
    *,
    precision: int = 9,
    point_prefix: str = "点",
    separator: str = "；",
    coordinate_separator: str = "，",
) -> str:
    """导出“点1；x，y”逐行文本（``x`` 北、``y`` 东，单位 m）。"""
    coords = _coerce_point_map(points)
    order = [str(n) for n in names] if names is not None else list(coords)
    lines: List[str] = []
    for name in order:
        if name not in coords:
            raise KeyError(f"坐标表中不存在点 {name!r}")
        x, y = coords[name]
        lines.append(
            f"{point_prefix}{name}{separator}"
            f"{x:.{int(precision)}f}{coordinate_separator}{y:.{int(precision)}f}"
        )
    return "\n".join(lines)


def parse_coordinate_text(text: str) -> "Dict[str, Tuple[float, float]]":
    """解析“点1；x，y”逐行文本。"""
    result: Dict[str, Tuple[float, float]] = {}
    for raw in str(text).splitlines():
        line = raw.strip()
        if not line:
            continue
        line = re.sub(r"^点\s*", "", line)
        parts = [p for p in re.split(r"[；;，,\s]+", line) if p]
        if len(parts) != 3:
            raise ValueError(f"无法解析坐标行：{raw!r}")
        name = parts[0]
        try:
            x, y = float(parts[1]), float(parts[2])
        except ValueError as exc:
            raise ValueError(f"坐标不是数值：{raw!r}") from exc
        if name in result:
            raise ValueError(f"点号重复：{name}")
        if not isfinite(x) or not isfinite(y):
            raise ValueError(f"坐标必须为有限数：{name}")
        result[name] = (x, y)
    if not result:
        raise ValueError("坐标文本为空")
    return result


