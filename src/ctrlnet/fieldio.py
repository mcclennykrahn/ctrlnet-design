"""Field observation import and adjustment-result export.

Import (into a project scenario, ``import_observations``):

* ``csv``  — generic table with a header row (comma, semicolon or tab separated).
  Columns (case-insensitive, aliases in brackets): ``type`` [kind] = distance | angle |
  direction | azimuth; ``id``; ``from`` [station, at, occupied]; ``to`` [target, foresight,
  sighted]; ``backsight`` [rear] (angles); ``value``; ``unit`` = m | ft | usft | deg | dms |
  gon | rad (default m / dms); ``sigma`` (arc-seconds for angular kinds); ``a_mm`` [sigma_mm]
  and ``b_ppm`` (distances).  Angles take ``from`` = station, ``backsight`` and ``to`` =
  foresight.  DMS values accept ``38 48 50.7``, ``38-48-50.7``, ``38°48'50.7"`` or the packed
  ``38.48507`` (ddd.mmss).
* ``json`` — ``[{...}]`` or ``{"observations": [...]}`` in the project observation format
  (``kind``/``type``, ``from``/``to``, ``value_m`` / ``value_deg`` / ``value_rad`` ...).
* ``gsi``  — Leica GSI-8 / GSI-16 subset: a block with words 84/85 (station E/N) and no
  Hz word starts a setup at the point named in word 11; a block with word 21 (Hz) is a pointing
  from the current setup to the point in word 11, with 32 (horizontal distance) or 31 (slope
  distance, reduced with zenith angle 22).  Face-II pointings (zenith > 180°) are reduced to
  face I, and repeated pointings to one target within a setup are averaged.  Output:
  ``direction`` observations (one orientation unknown per station) and ``distance``
  observations.  Units are read from the word-info unit digit (distances 0/6/8 = m with
  1 / 0.1 / 0.01 mm resolution, 1/7 = ft with 1/1000 / 1/10000 ft; angles 2 = gon,
  3 = decimal degrees, 4 = packed DDDMMSSs, 5 = mil).  Other words are ignored.

Levelling formats are not imported: projects store planar networks only.

New project (``create_project`` / ``ctrlnet new``): a points file (CSV header ``name,E,N`` plus
optional ``H``, ``fixed``, ``sigma_E_mm``/``sigma_N_mm``; ``x``/``y`` read as survey x = north
unless ``xy="math"``; Chinese headers 点号/高程/固定 accepted; or JSON ``[...]`` /
``{"points": [...]}``) and an optional observation file in any import format.  Point names are
free text (≤ 64 characters), coordinates are planar in whatever CRS the user names (stored, never
transformed), and observations without a value are kept for design-precision analysis.

Export (``export_measured``): ``csv`` (adjusted points), ``obs-csv`` (observations with
residuals), ``geojson`` (points + observation lines in the project's planar E/N coordinates,
a non-standard ``crs`` member names the project CRS) and ``dxf`` (AutoCAD R12 ASCII:
POINT + TEXT per station, LINE per observation, one layer per kind).
"""
from __future__ import annotations

import csv
import io
import json
import re
from math import atan2, cos, degrees, isfinite, pi, radians, sin
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from .exceptions import CtrlnetError

FORMATS_IN = ("csv", "json", "gsi")
FORMATS_OUT = ("csv", "obs-csv", "geojson", "dxf")
ANGULAR = ("angle", "direction", "azimuth")
KINDS = ("distance",) + ANGULAR
US_FOOT = 1200.0 / 3937.0
FOOT = 0.3048


class FieldImportError(CtrlnetError, ValueError):
    """Field observation file cannot be parsed or applied (all problems listed)."""


# ---------------------------------------------------------------------------
# value parsing
# ---------------------------------------------------------------------------
def parse_angle(text: Any, unit: str = "dms") -> float:
    """Angle text -> decimal degrees. ``unit``: dms | deg | gon | rad."""
    unit = (unit or "dms").strip().lower()
    if isinstance(text, (int, float)) and unit != "dms":
        value = float(text)
    else:
        s = str(text).strip()
        if not s:
            raise ValueError("空角度值")
        if unit == "dms":
            parts = [p for p in re.split(r"[\s°º:'′\"″dms\-]+", s.replace(",", ".")) if p]
            neg = s.startswith("-")
            if len(parts) == 1:  # packed ddd.mmss
                raw = abs(float(parts[0]))
                d = int(raw)
                frac = f"{raw - d:.8f}"[2:]
                m = int(frac[:2])
                sec = float(frac[2:4] + "." + frac[4:])
                parts_f = [float(d), float(m), sec]
            elif len(parts) in (2, 3):
                parts_f = [abs(float(p)) for p in parts] + [0.0] * (3 - len(parts))
            else:
                raise ValueError(f"无法解析度分秒：{s!r}")
            d, m, sec = parts_f
            if m >= 60 or sec >= 60:
                raise ValueError(f"分或秒超过 60：{s!r}")
            value = d + m / 60.0 + sec / 3600.0
            return -value if neg else value
        value = float(s.replace(",", "."))
    if unit in ("deg", "degree", "degrees", "°"):
        return value
    if unit in ("gon", "grad"):
        return value * 0.9
    if unit in ("rad", "radian"):
        return degrees(value)
    raise ValueError(f"未知角度单位 {unit!r}（dms/deg/gon/rad）")


def _distance_m(value: Any, unit: str) -> float:
    unit = (unit or "m").strip().lower()
    v = float(str(value).replace(",", "."))
    if unit in ("m", "meter", "metre", ""):
        return v
    if unit in ("ft", "foot", "feet", "ift"):
        return v * FOOT
    if unit in ("usft", "us_ft", "survey_ft", "sft"):
        return v * US_FOOT
    if unit == "mm":
        return v / 1000.0
    raise ValueError(f"未知距离单位 {unit!r}（m/ft/usft/mm）")


# ---------------------------------------------------------------------------
# parsers
# ---------------------------------------------------------------------------
_ALIASES = {
    "kind": "type", "from": "from", "station": "from", "at": "from", "occupied": "from", "inst": "from",
    "to": "to", "target": "to", "foresight": "to", "sighted": "to", "front": "to",
    "backsight": "backsight", "rear": "backsight", "bs": "backsight",
    "value": "value", "obs": "value", "observation": "value", "unit": "unit", "units": "unit",
    "sigma": "sigma", "sigma_arcsec": "sigma", "a_mm": "a_mm", "sigma_mm": "a_mm", "b_ppm": "b_ppm",
    "id": "id", "name": "id", "type": "type",
}


def parse_csv(text: str, *, require_value: bool = True) -> List[Dict[str, Any]]:
    text = text.lstrip("\ufeff")
    lines = [ln for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
    if not lines:
        raise FieldImportError("CSV 为空")
    try:
        dialect = csv.Sniffer().sniff(lines[0], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    reader = csv.reader(lines, dialect)
    header = [h.strip().lower() for h in next(reader)]
    cols = [_ALIASES.get(h, h) for h in header]
    if "type" not in cols or ("value" not in cols and require_value):
        raise FieldImportError("CSV 表头至少需要 type 与 value 列（另需 from/to，角度需 backsight）")
    out: List[Dict[str, Any]] = []
    problems: List[str] = []
    for line_no, raw in enumerate(reader, start=2):
        row = {c: (v.strip() if isinstance(v, str) else v) for c, v in zip(cols, raw)}
        try:
            out.append(_row_to_observation(row, line_no, require_value=require_value))
        except (ValueError, KeyError) as exc:
            problems.append(f"第 {line_no} 行：{exc}")
    if problems:
        raise FieldImportError("CSV 观测有误：\n" + "\n".join(problems))
    return out


def _row_to_observation(row: Mapping[str, Any], line_no: int, *, require_value: bool = True) -> Dict[str, Any]:
    kind = str(row.get("type") or "").lower()
    if kind not in KINDS:
        raise ValueError(f"观测类型 {kind!r} 不支持（{', '.join(KINDS)}）")
    frm, to = str(row.get("from") or ""), str(row.get("to") or "")
    if not frm or not to:
        raise ValueError("缺少 from / to")
    ident = str(row.get("id") or "") or None
    unit = str(row.get("unit") or "").strip()
    has_value = row.get("value") not in (None, "")
    if not has_value and require_value:
        raise ValueError("缺少观测值 value")
    if kind == "distance":
        obs: Dict[str, Any] = {"kind": "distance", "from": frm, "to": to}
        if has_value:
            obs["value_m"] = _distance_m(row["value"], unit or "m")
            if obs["value_m"] <= 0:
                raise ValueError("距离必须为正")
        if row.get("a_mm") not in (None, ""):
            obs["a_m"] = float(row["a_mm"]) / 1000.0
        if row.get("b_ppm") not in (None, ""):
            obs["b_ppm"] = float(row["b_ppm"])
    else:
        obs = {"kind": kind}
        if has_value:
            obs["value_deg"] = parse_angle(row["value"], unit or "dms") % 360.0
        if kind == "angle":
            bs = str(row.get("backsight") or "")
            if not bs:
                raise ValueError("角度观测缺少 backsight")
            obs.update({"backsight": bs, "station": frm, "foresight": to})
        elif kind == "direction":
            obs.update({"station": frm, "target": to})
        else:
            obs.update({"from": frm, "to": to})
        if row.get("sigma") not in (None, ""):
            obs["sigma_arcsec"] = float(row["sigma"])
    if ident:
        obs["id"] = ident
    return obs


def parse_json(text: str) -> List[Dict[str, Any]]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise FieldImportError(f"JSON 无法解析：{exc}") from exc
    items = data.get("observations") if isinstance(data, Mapping) else data
    if not isinstance(items, list) or not all(isinstance(i, Mapping) for i in items):
        raise FieldImportError("JSON 需为观测列表或 {\"observations\": [...]} ")
    problems = []
    out = []
    for n, item in enumerate(items, start=1):
        kind = str(item.get("kind") or item.get("type") or "").lower()
        if kind not in KINDS:
            problems.append(f"第 {n} 条：观测类型 {kind!r} 不支持")
            continue
        out.append(dict(item, kind=kind))
    if problems:
        raise FieldImportError("JSON 观测有误：\n" + "\n".join(problems))
    return out


_GSI_WORD = re.compile(r"\*?(\d{2})([0-9.]{4})([+-])(\S+)")


def _gsi_words(line: str) -> Dict[str, Tuple[str, str, str]]:
    words: Dict[str, Tuple[str, str, str]] = {}
    for token in line.strip().lstrip("*").split():
        m = _GSI_WORD.fullmatch(token)
        if not m:
            continue
        wi, info, sign, data = m.groups()
        if len(wi) == 2 and wi[0] in "1234589" and wi not in words:
            words[wi] = (info, sign, data)
    return words


def _gsi_name(word: Tuple[str, str, str]) -> str:
    return word[2].lstrip("0") or "0"


def _gsi_distance(word: Tuple[str, str, str]) -> float:
    info, sign, data = word
    unit = info[-1]
    scale = {"0": 0.001, "6": 0.0001, "8": 0.00001, "1": 0.001 * FOOT, "7": 0.0001 * FOOT}.get(unit)
    if scale is None:
        raise ValueError(f"GSI 距离单位码 {unit!r} 不支持")
    return (-1 if sign == "-" else 1) * int(data) * scale


def _gsi_angle_deg(word: Tuple[str, str, str]) -> float:
    info, sign, data = word
    unit = info[-1]
    n = int(data)
    if unit == "2":
        value = n / 100000.0 * 0.9
    elif unit == "3":
        value = n / 100000.0
    elif unit == "4":
        s = f"{n:08d}" if n < 10 ** 8 else str(n)
        d, m, sec = int(s[:-5]), int(s[-5:-3]), int(s[-3:]) / 10.0
        value = d + m / 60.0 + sec / 3600.0
    elif unit == "5":
        value = n / 10000.0 * 360.0 / 6400.0
    else:
        raise ValueError(f"GSI 角度单位码 {unit!r} 不支持")
    return -value if sign == "-" else value


def parse_gsi(text: str, *, a_mm: Optional[float] = None, b_ppm: Optional[float] = None,
              sigma_arcsec: Optional[float] = None) -> List[Dict[str, Any]]:
    station: Optional[str] = None
    setups: List[Tuple[str, Dict[str, List[Tuple[float, Optional[float]]]]]] = []
    problems: List[str] = []
    for line_no, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        w = _gsi_words(line)
        if "11" not in w:
            continue
        try:
            if "21" not in w and ("84" in w and "85" in w):
                station = _gsi_name(w["11"])
                setups.append((station, {}))
                continue
            if "21" not in w:
                continue
            if station is None:
                raise ValueError("观测出现在测站记录（含 84/85）之前")
            target = _gsi_name(w["11"])
            hz = _gsi_angle_deg(w["21"])
            hd: Optional[float] = None
            zen = _gsi_angle_deg(w["22"]) if "22" in w else None
            if zen is not None and zen > 180.0:  # face II -> face I
                hz = (hz + 180.0) % 360.0
                zen = 360.0 - zen
            if "32" in w:
                hd = _gsi_distance(w["32"])
            elif "31" in w:
                if zen is None:
                    raise ValueError("只有斜距（31）而无天顶距（22），无法归算平距")
                hd = _gsi_distance(w["31"]) * sin(radians(zen))
            setups[-1][1].setdefault(target, []).append((hz % 360.0, hd))
        except ValueError as exc:
            problems.append(f"第 {line_no} 行：{exc}")
    if problems:
        raise FieldImportError("GSI 解析有误：\n" + "\n".join(problems))
    if not setups:
        raise FieldImportError("GSI 中没有测站记录（含 11 + 84/85 的数据块）")
    out: List[Dict[str, Any]] = []
    for k, (stn, targets) in enumerate(setups, start=1):
        for target, readings in targets.items():
            ang = [radians(h) for h, _ in readings]
            mean = degrees(atan2(sum(sin(a) for a in ang), sum(cos(a) for a in ang))) % 360.0
            obs = {"kind": "direction", "id": f"gsi{k}-{stn}-{target}-hz", "station": stn, "target": target,
                   "value_deg": mean}
            if sigma_arcsec is not None:
                obs["sigma_arcsec"] = float(sigma_arcsec)
            out.append(obs)
            dists = [d for _, d in readings if d is not None]
            if dists:
                dobs = {"kind": "distance", "id": f"gsi{k}-{stn}-{target}-hd", "from": stn, "to": target,
                        "value_m": sum(dists) / len(dists)}
                if a_mm is not None:
                    dobs["a_m"] = float(a_mm) / 1000.0
                if b_ppm is not None:
                    dobs["b_ppm"] = float(b_ppm)
                out.append(dobs)
    return out


def parse_observations(text: str, fmt: str, *, require_value: bool = True, **options: Any) -> List[Dict[str, Any]]:
    fmt = str(fmt).lower()
    if fmt == "csv":
        return parse_csv(text, require_value=require_value)
    if fmt == "json":
        return parse_json(text)
    if fmt == "gsi":
        return parse_gsi(text, **options)
    raise FieldImportError(f"未知导入格式 {fmt!r}（{', '.join(FORMATS_IN)}）")


def guess_format(filename: str) -> str:
    suffix = Path(filename).suffix.lower()
    return {".csv": "csv", ".txt": "csv", ".tsv": "csv", ".json": "json", ".gsi": "gsi"}.get(suffix, "csv")


# ---------------------------------------------------------------------------
# apply to project
# ---------------------------------------------------------------------------
def _endpoints(obs: Mapping[str, Any]) -> Tuple[str, ...]:
    kind = str(obs.get("kind") or obs.get("type") or "").lower()
    if kind == "angle":
        return ("angle", str(obs.get("backsight", obs.get("rear"))), str(obs.get("station")),
                str(obs.get("foresight", obs.get("front"))))
    if kind == "direction":
        return ("direction", str(obs.get("station")), str(obs.get("target")))
    if kind == "distance":
        a, b = str(obs.get("from", obs.get("frm"))), str(obs.get("to"))
        return ("distance",) + tuple(sorted((a, b)))
    return (kind, str(obs.get("from", obs.get("frm"))), str(obs.get("to")))


_VALUE_KEYS = ("value_m", "value_deg", "value_rad", "value")
_PRIOR_KEYS = ("a_m", "b_ppm", "sigma_arcsec")


def merge_observations(existing: Sequence[Mapping[str, Any]], imported: Sequence[Mapping[str, Any]],
                       *, mode: str = "merge") -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Merge imported field values into a scenario's observations.

    ``merge``: match by id, then by kind + endpoints; set the value (and any given prior); unmatched
    imported observations are appended.  ``replace``: the imported list replaces everything.
    """
    if mode not in ("merge", "replace"):
        raise FieldImportError("mode 只能是 merge 或 replace")
    if mode == "replace":
        return [dict(o) for o in imported], {"mode": mode, "updated": 0, "added": len(imported), "unchanged": 0}
    result = [dict(o) for o in existing]
    by_id = {str(o.get("id")): i for i, o in enumerate(result) if o.get("id") is not None}
    by_geom: Dict[Tuple[str, ...], List[int]] = {}
    for i, o in enumerate(result):
        by_geom.setdefault(_endpoints(o), []).append(i)
    used: set = set()
    updated = added = 0
    conflicts: List[str] = []
    for obs in imported:
        idx = by_id.get(str(obs.get("id"))) if obs.get("id") is not None else None
        if idx is not None and _endpoints(result[idx]) != _endpoints(obs):
            conflicts.append(f"{obs.get('id')}: 工程中同名观测为 {'/'.join(_endpoints(result[idx]))}，"
                             f"文件中为 {'/'.join(_endpoints(obs))}")
            continue
        if idx is None:
            idx = next((i for i in by_geom.get(_endpoints(obs), []) if i not in used), None)
        if idx is None:
            result.append(dict(obs))
            added += 1
            continue
        used.add(idx)
        target = result[idx]
        for key in _VALUE_KEYS:
            target.pop(key, None)
        for key in _VALUE_KEYS + _PRIOR_KEYS:
            if key in obs:
                target[key] = obs[key]
        updated += 1
    if conflicts:
        raise FieldImportError("观测 id 与工程中的类型/端点不一致（未写入）：\n" + "\n".join(conflicts))
    return result, {"mode": mode, "updated": updated, "added": added, "unchanged": len(existing) - updated}


def import_observations(path: Path | str, scenario_id: Optional[str], text: str, fmt: str, *,
                        mode: str = "merge", **options: Any) -> Dict[str, Any]:
    """Parse field observations and write them into a project scenario (new scenario version)."""
    from .store import get_scenario, load_project, update_observations

    imported = parse_observations(text, fmt, **options)
    if not imported:
        raise FieldImportError("文件中没有观测")
    sid = _scenario_id(path, scenario_id)
    scenario = get_scenario(path, sid)
    project = load_project(path)
    names = {str(p["name"]) for p in (scenario.get("metadata", {}).get("editor_points") or project.get("points") or [])}
    missing = sorted({n for o in imported for n in _endpoints(o)[1:] if n not in names})
    if missing:
        raise FieldImportError("观测引用了工程中不存在的点：" + ", ".join(missing))
    merged, summary = merge_observations(scenario.get("observations") or [], imported, mode=mode)
    updated = update_observations(path, sid, merged, expected_version=scenario.get("version"))
    summary.update({"scenario": sid, "format": fmt, "imported": len(imported),
                    "observations": len(updated.get("observations") or []), "version": updated.get("version")})
    return summary


def _scenario_id(path: Path | str, scenario_id: Optional[str]) -> str:
    from .store import _resolve_scenario_id, connect

    conn = connect(path)
    try:
        return _resolve_scenario_id(conn, scenario_id)
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# points and whole-project creation
# ---------------------------------------------------------------------------
_POINT_ALIASES = {
    "name": "name", "point": "name", "pt": "name", "id": "name", "station": "name", "点号": "name", "点名": "name",
    "e": "E", "east": "E", "easting": "E", "东": "E", "东坐标": "E",
    "n": "N", "north": "N", "northing": "N", "北": "N", "北坐标": "N",
    "x": "x", "y": "y",
    "h": "elevation_m", "z": "elevation_m", "elev": "elevation_m", "elevation": "elevation_m",
    "height": "elevation_m", "elevation_m": "elevation_m", "高程": "elevation_m",
    "fixed": "fixed", "control": "fixed", "known": "fixed", "固定": "fixed", "已知": "fixed",
    "sigma_e": "sigma_E", "sigma_n": "sigma_N", "sigma_e_mm": "sigma_E_mm", "sigma_n_mm": "sigma_N_mm",
}
_TRUE = {"1", "true", "yes", "y", "t", "fixed", "control", "known", "是", "固定", "已知"}
_FALSE = {"", "0", "false", "no", "n", "f", "free", "unknown", "否", "待定"}
COORD_UNITS = {"m": 1.0, "ft": FOOT, "usft": US_FOOT}


def _flag(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    text = str(value if value is not None else "").strip().lower()
    if text in _TRUE:
        return True
    if text in _FALSE:
        return False
    raise ValueError(f"fixed 列无法识别 {value!r}（可用 1/0、true/false、yes/no）")


def _point_from_row(row: Mapping[str, Any], *, scale: float, xy: str) -> Dict[str, Any]:
    name = str(row.get("name") or "").strip()
    if not name:
        raise ValueError("点名为空")
    if len(name) > 64:
        raise ValueError(f"点名过长（>64）：{name[:20]}…")
    e, n = row.get("E"), row.get("N")
    if e in (None, "") and n in (None, "") and ("x" in row or "y" in row):
        # survey convention (default): x = northing, y = easting; ``math``: x = easting.
        e, n = (row.get("y"), row.get("x")) if xy == "survey" else (row.get("x"), row.get("y"))
    if e in (None, "") or n in (None, ""):
        raise ValueError("缺少坐标（E/N，或 x/y）")
    point: Dict[str, Any] = {"name": name, "E": float(e) * scale, "N": float(n) * scale,
                             "fixed": _flag(row.get("fixed"))}
    if not (isfinite(point["E"]) and isfinite(point["N"])):
        raise ValueError("坐标须为有限数")
    if row.get("elevation_m") not in (None, ""):
        point["elevation_m"] = float(row["elevation_m"]) * scale
    for axis in ("E", "N"):
        if row.get(f"sigma_{axis}_mm") not in (None, ""):
            point[f"sigma_{axis}"] = float(row[f"sigma_{axis}_mm"]) / 1000.0
        elif row.get(f"sigma_{axis}") not in (None, ""):
            point[f"sigma_{axis}"] = float(row[f"sigma_{axis}"]) * scale
        if point.get(f"sigma_{axis}") is not None and not (point[f"sigma_{axis}"] > 0 and isfinite(point[f"sigma_{axis}"])):
            raise ValueError(f"sigma_{axis} 须为正")
    return point


def parse_points(text: str, fmt: str = "csv", *, unit: str = "m", xy: str = "survey") -> List[Dict[str, Any]]:
    """Points from CSV (header row) or JSON (``[...]`` / ``{"points": [...]}``); any point names.

    Coordinates are planar in the project CRS; ``unit`` (m | ft | usft) scales coordinates,
    elevations and ``sigma_E``/``sigma_N``; ``sigma_E_mm``/``sigma_N_mm`` are always millimetres.
    A point with ``sigma_E``/``sigma_N`` and ``fixed`` false is a weighted datum point.
    """
    if unit not in COORD_UNITS:
        raise FieldImportError(f"坐标单位 {unit!r} 不支持（{', '.join(COORD_UNITS)}）")
    if xy not in ("survey", "math"):
        raise FieldImportError("xy 须为 survey（x=北）或 math（x=东）")
    scale = COORD_UNITS[unit]
    fmt = str(fmt).lower()
    rows: List[Tuple[int, Dict[str, Any]]] = []
    if fmt == "json":
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise FieldImportError(f"JSON 无法解析：{exc}") from exc
        items = data.get("points") if isinstance(data, Mapping) else data
        if not isinstance(items, list) or not all(isinstance(i, Mapping) for i in items):
            raise FieldImportError('点 JSON 需为列表或 {"points": [...]}')
        for n, item in enumerate(items, start=1):
            rows.append((n, {_POINT_ALIASES.get(str(k).strip().lower(), _POINT_ALIASES.get(str(k), k)): v
                             for k, v in item.items()}))
    elif fmt == "csv":
        lines = [ln for ln in text.lstrip("\ufeff").splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
        if not lines:
            raise FieldImportError("点 CSV 为空")
        try:
            dialect = csv.Sniffer().sniff(lines[0], delimiters=",;\t")
        except csv.Error:
            dialect = csv.excel
        reader = csv.reader(lines, dialect)
        cols = [_POINT_ALIASES.get(h.strip().lower(), h.strip()) for h in next(reader)]
        if "name" not in cols:
            raise FieldImportError("点 CSV 表头需要 name（或 point/id/点号）列，以及 E/N 或 x/y")
        for line_no, raw in enumerate(reader, start=2):
            rows.append((line_no, {c: v.strip() for c, v in zip(cols, raw)}))
    else:
        raise FieldImportError(f"未知点格式 {fmt!r}（csv, json）")
    points, problems, seen = [], [], set()
    for where, row in rows:
        try:
            point = _point_from_row(row, scale=scale, xy=xy)
        except (ValueError, TypeError) as exc:
            problems.append(f"第 {where} {'行' if fmt == 'csv' else '条'}：{exc}")
            continue
        if point["name"] in seen:
            problems.append(f"第 {where} {'行' if fmt == 'csv' else '条'}：点名重复 {point['name']!r}")
            continue
        seen.add(point["name"])
        points.append(point)
    if problems:
        raise FieldImportError("点文件有误：\n" + "\n".join(problems))
    if not points:
        raise FieldImportError("点文件中没有点")
    return points


def build_project(points: Sequence[Mapping[str, Any]], observations: Sequence[Mapping[str, Any]], *,
                  name: str, crs: Optional[str] = None, description: Optional[str] = None,
                  scenario_name: str = "基准方案", source: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    """Validate a whole topology and return a ``store.save_project`` payload (no DEM, no thesis rules)."""
    names = {str(p["name"]) for p in points}
    missing = sorted({n for o in observations for n in _endpoints(o)[1:] if n not in names})
    if missing:
        raise FieldImportError("观测引用了点文件中不存在的点：" + ", ".join(missing))
    if crs is not None:
        crs = str(crs).strip()
        if not crs or len(crs) > 64:
            raise FieldImportError("CRS 须为 1–64 个字符，例如 EPSG:4547 或 LOCAL")
        if re.fullmatch(r"(?i)epsg:\d+", crs):
            crs = crs.upper()
    given = [str(o["id"]) for o in observations if o.get("id")]
    duplicates = sorted({i for i in given if given.count(i) > 1})
    if duplicates:
        raise FieldImportError("观测编号重复：" + ", ".join(duplicates))
    ids, used = [], set(given)
    for i, obs in enumerate(observations, start=1):
        ident = str(obs.get("id") or "")
        if not ident:
            ident, k = f"{obs['kind'][:3]}-{i}", i
            while ident in used:
                k += 1000
                ident = f"{obs['kind'][:3]}-{k}"
            used.add(ident)
        ids.append(dict(obs, id=ident))
    return {"name": str(name or "导入工程"), "description": description, "crs": crs, "points": list(points),
            "metadata": {"source": dict(source or {}), "created_by": "ctrlnet.fieldio.create_project"},
            "scenarios": [{"id": "base", "name": scenario_name, "version": 1, "observations": ids}]}


def project_warnings(points: Sequence[Mapping[str, Any]], observations: Sequence[Mapping[str, Any]]) -> List[str]:
    """Plain checks a user should see before adjusting (nothing is changed)."""
    warnings = []
    fixed = [p for p in points if p.get("fixed")]
    weighted = [p for p in points if not p.get("fixed") and p.get("sigma_E") is not None]
    if not fixed and not weighted:
        warnings.append("没有固定点或加权基准点：平差需要自由网/最小约束基准")
    used = {n for o in observations for n in _endpoints(o)[1:]}
    unused = sorted(str(p["name"]) for p in points if str(p["name"]) not in used and not p.get("fixed"))
    if unused:
        warnings.append("以下待定点没有任何观测：" + ", ".join(unused[:20]) + (" …" if len(unused) > 20 else ""))
    without = sum(1 for o in observations if o.get("value_m") is None and o.get("value_deg") is None
                  and o.get("value_rad") is None)
    if without:
        warnings.append(f"{without} 条观测没有观测值：可做设计精度分析，不能做实测平差")
    return warnings


def create_project(path: Path | str, points_text: str, *, points_format: str = "csv",
                   observations_text: Optional[str] = None, observations_format: str = "csv",
                   name: str = "导入工程", crs: Optional[str] = None, unit: str = "m", xy: str = "survey",
                   overwrite: bool = False, source: Optional[Mapping[str, Any]] = None,
                   **gsi_options: Any) -> Dict[str, Any]:
    """Create a SQLite project from generic point + observation files and return a summary."""
    from .store import save_project

    points = parse_points(points_text, points_format, unit=unit, xy=xy)
    observations: List[Dict[str, Any]] = []
    if observations_text is not None and observations_text.strip():
        observations = parse_observations(observations_text, observations_format, require_value=False, **gsi_options)
    payload = build_project(points, observations, name=name, crs=crs, source=source)
    db_path = Path(path)
    if db_path.exists() and not overwrite:
        raise FieldImportError(f"{db_path} 已存在；如需覆盖请加 --overwrite")
    if db_path.exists():
        with open(db_path, "rb") as fh:
            if fh.read(16) != b"SQLite format 3\x00":
                raise FieldImportError(f"{db_path} 不是 SQLite 工程文件，拒绝覆盖")
        for sidecar in ("-wal", "-shm", "-journal"):
            Path(str(db_path) + sidecar).unlink(missing_ok=True)
        db_path.unlink()
    saved = save_project(db_path, payload)
    kinds: Dict[str, int] = {}
    for o in saved["scenarios"][0]["observations"]:
        kinds[o["kind"]] = kinds.get(o["kind"], 0) + 1
    return {"path": str(db_path), "project_id": saved["id"], "name": saved["name"], "crs": saved.get("crs"),
            "points": len(saved["points"]), "fixed": sum(1 for p in saved["points"] if p.get("fixed")),
            "observations": kinds, "scenario": saved["scenarios"][0]["id"],
            "warnings": project_warnings(saved["points"], saved["scenarios"][0]["observations"])}


# ---------------------------------------------------------------------------
# export
# ---------------------------------------------------------------------------
def _obs_geometry(obs: Mapping[str, Any], coords: Mapping[str, Tuple[float, float]], row: Mapping[str, Any]) -> List[Tuple[float, float]]:
    kind = obs.get("kind")
    try:
        if kind == "angle":
            names = [row.get("backsight", row.get("rear")), row.get("station"), row.get("foresight", row.get("front"))]
        elif kind == "direction":
            names = [row.get("station"), row.get("target")]
        else:
            names = [row.get("from", row.get("frm")), row.get("to")]
        return [coords[str(n)] for n in names]
    except KeyError:
        return []


def _csv(rows: Iterable[Sequence[Any]]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    for r in rows:
        writer.writerow(["" if v is None else (f"{v:.6f}" if isinstance(v, float) else v) for v in r])
    return buf.getvalue()


def export_measured(result: Mapping[str, Any], payload: Mapping[str, Any], fmt: str, *,
                    crs: Optional[str] = None) -> Tuple[str, str, str]:
    """Return ``(content, media_type, file_suffix)`` for an adjustment result."""
    fmt = str(fmt).lower()
    points = list(result.get("points") or [])
    coords = {str(p["name"]): (float(p["E"]), float(p["N"])) for p in points}
    rows_by_id = {str(r.get("id")): r for r in payload.get("observations") or []}
    observations = list(result.get("observations") or [])
    if fmt == "csv":
        header = ["name", "fixed", "E", "N", "dE_mm", "dN_mm", "sigma_E_mm", "sigma_N_mm"]
        return _csv([header] + [[p["name"], int(bool(p["fixed"])), p["E"], p["N"], p.get("dE_mm"), p.get("dN_mm"),
                                  p.get("sigma_E_mm"), p.get("sigma_N_mm")] for p in points]), "text/csv; charset=utf-8", "csv"
    if fmt == "obs-csv":
        header = ["id", "kind", "label", "value", "unit", "sigma", "residual", "statistic", "redundancy", "status"]
        data = []
        for o in observations:
            value = o["value"] if o["unit"] == "mm" else degrees(o["value"])
            data.append([o["id"], o["kind"], o["label"], value, "m" if o["unit"] == "mm" else "deg",
                         o.get("sigma"), o.get("residual"), o.get("statistic", o.get("statistic_at_removal")),
                         o.get("redundancy"), o["status"]])
        return _csv([header] + data), "text/csv; charset=utf-8", "csv"
    if fmt == "geojson":
        features = []
        for p in points:
            features.append({"type": "Feature", "geometry": {"type": "Point", "coordinates": [p["E"], p["N"]]},
                             "properties": {"kind": "station", **{k: p.get(k) for k in (
                                 "name", "fixed", "dE_mm", "dN_mm", "sigma_E_mm", "sigma_N_mm")}}})
        for o in observations:
            geom = _obs_geometry(o, coords, rows_by_id.get(str(o["id"]), {}))
            if len(geom) < 2:
                continue
            features.append({"type": "Feature", "geometry": {"type": "LineString", "coordinates": [list(c) for c in geom]},
                             "properties": {"kind": o["kind"], **{k: o.get(k) for k in (
                                 "id", "label", "unit", "sigma", "residual", "statistic", "redundancy", "status")}}})
        doc: Dict[str, Any] = {"type": "FeatureCollection", "features": features,
                               "ctrlnet": {"coordinates": "planar E/N of the project (not WGS84)",
                                           "sigma0_hat": result.get("sigma0_hat"), "dof": result.get("dof")}}
        if crs:
            doc["crs"] = {"type": "name", "properties": {"name": str(crs)}}
        return json.dumps(doc, ensure_ascii=False, indent=1) + "\n", "application/geo+json", "geojson"
    if fmt == "dxf":
        return _dxf(points, observations, rows_by_id, coords), "application/dxf", "dxf"
    raise FieldImportError(f"未知导出格式 {fmt!r}（{', '.join(FORMATS_OUT)}）")


def export_project_measured(path: Path | str, scenario_id: Optional[str], fmt: str, *, test: str = "w",
                            alpha: float = 0.001, robust: Optional[str] = None) -> Tuple[str, str, str]:
    """Run (or reuse the cached) measured adjustment of a scenario and export it."""
    from .measured import run_measured_adjustment
    from .store import load_project, snapshot

    sid = _scenario_id(path, scenario_id)
    result = run_measured_adjustment(path, sid, test=test, alpha=alpha, robust=robust)
    payload = snapshot(path, sid)["payload"]
    return export_measured(result, payload, fmt, crs=load_project(path).get("crs"))


_DXF_COLORS = {"CTRL_FIXED": 1, "CTRL_FREE": 5, "LABELS": 7, "OBS_DISTANCE": 3, "OBS_ANGLE": 4,
               "OBS_DIRECTION": 6, "OBS_AZIMUTH": 2, "OBS_REMOVED": 1}


def _dxf_text(value: str) -> str:
    # R12 ASCII is not Unicode: escape non-ASCII as \U+XXXX (AutoCAD convention)
    return "".join(ch if 32 <= ord(ch) < 127 else f"\\U+{ord(ch):04X}" for ch in str(value))


def _dxf(points, observations, rows_by_id, coords) -> str:
    out: List[str] = []

    def g(code: int, value: Any) -> None:
        out.append(f"{code:>3}")
        out.append(f"{value:.6f}" if isinstance(value, float) else str(value))

    xs = [c[0] for c in coords.values()] or [0.0]
    ys = [c[1] for c in coords.values()] or [0.0]
    extent = max(max(xs) - min(xs), max(ys) - min(ys), 1.0)
    height = extent / 150.0
    g(0, "SECTION"); g(2, "HEADER")
    g(9, "$ACADVER"); g(1, "AC1009")
    g(9, "$EXTMIN"); g(10, float(min(xs))); g(20, float(min(ys)))
    g(9, "$EXTMAX"); g(10, float(max(xs))); g(20, float(max(ys)))
    g(0, "ENDSEC")
    g(0, "SECTION"); g(2, "TABLES"); g(0, "TABLE"); g(2, "LAYER"); g(70, len(_DXF_COLORS))
    for name, color in _DXF_COLORS.items():
        g(0, "LAYER"); g(2, name); g(70, 0); g(62, color); g(6, "CONTINUOUS")
    g(0, "ENDTAB"); g(0, "ENDSEC")
    g(0, "SECTION"); g(2, "ENTITIES")
    for o in observations:
        geom = _obs_geometry(o, coords, rows_by_id.get(str(o["id"]), {}))
        layer = "OBS_REMOVED" if o["status"] == "removed" else f"OBS_{str(o['kind']).upper()}"
        if layer not in _DXF_COLORS:
            layer = "OBS_DISTANCE"
        for (x1, y1), (x2, y2) in zip(geom, geom[1:]):
            g(0, "LINE"); g(8, layer); g(10, float(x1)); g(20, float(y1)); g(30, 0.0)
            g(11, float(x2)); g(21, float(y2)); g(31, 0.0)
    for p in points:
        layer = "CTRL_FIXED" if p["fixed"] else "CTRL_FREE"
        g(0, "POINT"); g(8, layer); g(10, float(p["E"])); g(20, float(p["N"])); g(30, 0.0)
        g(0, "TEXT"); g(8, "LABELS"); g(10, float(p["E"]) + height); g(20, float(p["N"]) + height); g(30, 0.0)
        g(40, float(height)); g(1, _dxf_text(p["name"]))
    g(0, "ENDSEC"); g(0, "EOF")
    return "\n".join(out) + "\n"


__all__ = ["FieldImportError", "FORMATS_IN", "FORMATS_OUT", "parse_angle", "parse_csv", "parse_json", "parse_gsi",
           "parse_observations", "guess_format", "merge_observations", "import_observations", "export_measured",
           "export_project_measured"]
