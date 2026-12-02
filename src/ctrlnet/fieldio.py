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
from math import atan2, cos, degrees, floor, isfinite, log10, pi, radians, sin
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from .ellipses import outline
from .exceptions import CtrlnetError

FORMATS_IN = ("csv", "json", "gsi")
FORMATS_OUT = ("csv", "obs-csv", "ellipse-csv", "geojson", "dxf")
ANGULAR = ("angle", "direction", "azimuth")
KINDS = ("distance",) + ANGULAR + ("leveling", "gnss3d")
_KIND_ALIASES = {"level": "leveling", "levelling": "leveling", "height_difference": "leveling", "dh": "leveling",
                 "gnss_3d": "gnss3d", "baseline3d": "gnss3d", "gnss_baseline_3d": "gnss3d"}
_COV_KEYS = ("sxx", "sxy", "sxz", "syy", "syz", "szz")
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
    "id": "id", "name": "id", "type": "type", "session": "session", "sess": "session",
    "start": "start", "start_time": "start", "t_start": "start", "obs_start": "start",
    "begin": "start", "time_start": "start",
    "end": "end", "end_time": "end", "t_end": "end", "obs_end": "end",
    "finish": "end", "time_end": "end", "stop": "end",
    "dx": "dX", "dy": "dY", "dz": "dZ", "length_km": "length_km", "sigma_per_km_mm": "sigma_per_km_mm",
    "n_stations": "n_stations", "sigma_per_station_mm": "sigma_per_station_mm",
    "sxx": "sxx", "sxy": "sxy", "sxz": "sxz", "syy": "syy", "syz": "syz", "szz": "szz",
    "sigma_x_mm": "sigma_x_mm", "sigma_y_mm": "sigma_y_mm", "sigma_z_mm": "sigma_z_mm",
    # raw terrain distances (reduced to the grid by ``ctrlnet.reduction`` on request)
    "zenith": "zenith", "zen": "zenith", "zenith_deg": "zenith", "za": "zenith", "vz": "zenith",
    "zenith_unit": "zenith_unit", "hi": "hi_m", "hi_m": "hi_m", "ih": "hi_m", "instrument_height": "hi_m",
    "ht": "ht_m", "ht_m": "ht_m", "th": "ht_m", "hr": "ht_m", "target_height": "ht_m", "prism_height": "ht_m",
    "distance_type": "distance_type", "dist_type": "distance_type",
}


def _raw_terrain(row: Mapping[str, Any]) -> Dict[str, Any]:
    """Optional raw-terrain fields of a distance row: zenith (deg), hi/ht (m), slope/horizontal flag."""
    out: Dict[str, Any] = {}
    if row.get("zenith") not in (None, ""):
        z = parse_angle(row["zenith"], str(row.get("zenith_unit") or "dms"))
        if not 0.0 < z < 180.0:
            raise ValueError(f"天顶距 {z:.6f}° 超出 (0°, 180°)")
        out["zenith_deg"] = z
    for key in ("hi_m", "ht_m"):
        if row.get(key) not in (None, ""):
            v = float(str(row[key]).replace(",", "."))
            if not (isfinite(v) and abs(v) < 100.0):
                raise ValueError(f"{key} 须为 ±100 m 内的有限数")
            out[key] = v
    kind = str(row.get("distance_type") or "").strip().lower()
    if kind:
        kind = {"s": "slope", "sd": "slope", "h": "horizontal", "hd": "horizontal"}.get(kind, kind)
        if kind not in ("slope", "horizontal"):
            raise ValueError("distance_type 只能是 slope 或 horizontal")
        if kind == "horizontal" and "zenith_deg" in out:
            raise ValueError("给出天顶距的距离应为斜距（distance_type=slope）")
        out["distance_type"] = kind
    elif "zenith_deg" in out:
        out["distance_type"] = "slope"
    return out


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
    if "type" not in cols or ("value" not in cols and "dX" not in cols and require_value):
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


def _vertical_or_3d(kind: str, row: Mapping[str, Any], require_value: bool) -> Dict[str, Any]:
    """CSV row -> leveling (value = dh, m/ft/usft) or gnss3d (dX/dY/dZ m + sxx..szz m² or sigma_x/y/z_mm)."""
    frm, to = str(row.get("from") or ""), str(row.get("to") or "")
    if not frm or not to:
        raise ValueError("缺少 from / to")
    obs: Dict[str, Any] = {"kind": kind, "from": frm, "to": to}
    if kind == "leveling":
        has_value = row.get("value") not in (None, "")
        if not has_value and require_value:
            raise ValueError("缺少高差 value")
        if has_value:
            unit = str(row.get("unit") or "m").strip() or "m"
            if unit not in COORD_UNITS:
                raise ValueError(f"高差单位 {unit!r} 不支持（m/ft/usft）")
            obs["value_m"] = float(row["value"]) * COORD_UNITS[unit]
        if row.get("a_mm") not in (None, ""):
            obs["sigma_mm"] = float(row["a_mm"])
        for key, cast in (("length_km", float), ("sigma_per_km_mm", float), ("n_stations", int),
                          ("sigma_per_station_mm", float)):
            if row.get(key) not in (None, ""):
                obs[key] = cast(float(row[key]))
        if not any(k in obs for k in ("sigma_mm", "length_km", "n_stations")):
            raise ValueError("水准观测需要 sigma_mm（或 a_mm）、length_km 或 n_stations")
        for key in ("sigma_mm", "length_km", "sigma_per_km_mm", "sigma_per_station_mm"):
            if key in obs and not (obs[key] > 0 and isfinite(obs[key])):
                raise ValueError(f"{key} 须为正")
        return obs
    values = [row.get(k) for k in ("dX", "dY", "dZ")]
    if all(v not in (None, "") for v in values):
        obs.update({k: float(v) for k, v in zip(("dX", "dY", "dZ"), values)})
    elif require_value:
        raise ValueError("缺少基线分量 dx/dy/dz")
    if str(row.get("session") or "").strip():
        obs["session"] = str(row["session"]).strip()
    if str(row.get("start") or "").strip():
        obs["start"] = str(row["start"]).strip()
    if str(row.get("end") or "").strip():
        obs["end"] = str(row["end"]).strip()
    if all(row.get(k) not in (None, "") for k in _COV_KEYS):
        obs["cov"] = [float(row[k]) for k in _COV_KEYS]
    elif all(row.get(k) not in (None, "") for k in ("sigma_x_mm", "sigma_y_mm", "sigma_z_mm")):
        sx, sy, sz = (float(row[k]) / 1000.0 for k in ("sigma_x_mm", "sigma_y_mm", "sigma_z_mm"))
        obs["cov"] = [sx * sx, 0.0, 0.0, sy * sy, 0.0, sz * sz]
    else:
        raise ValueError("GNSS 三维基线需要协方差 sxx,sxy,sxz,syy,syz,szz（m²）或 sigma_x_mm/sigma_y_mm/sigma_z_mm")
    return obs


def _row_to_observation(row: Mapping[str, Any], line_no: int, *, require_value: bool = True) -> Dict[str, Any]:
    kind = str(row.get("type") or "").lower()
    kind = _KIND_ALIASES.get(kind, kind)
    if kind in ("leveling", "gnss3d"):
        obs = _vertical_or_3d(kind, row, require_value)
        if str(row.get("id") or ""):
            obs["id"] = str(row["id"])
        return obs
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
        obs.update(_raw_terrain(row))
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
        kind = _KIND_ALIASES.get(kind, kind)
        if kind not in KINDS:
            problems.append(f"第 {n} 条：观测类型 {kind!r} 不支持")
            continue
        if kind in ("leveling", "gnss3d"):
            from .store import _observation_model_data
            try:
                norm = _observation_model_data(dict(item, kind=kind))
            except (ValueError, KeyError, TypeError) as exc:
                problems.append(f"第 {n} 条：{exc}")
                continue
            norm.pop("type", None)
            norm.pop("enabled", None)
            out.append(dict(norm, kind=kind))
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
              sigma_arcsec: Optional[float] = None, raw_slope: bool = False) -> List[Dict[str, Any]]:
    """Leica GSI-8/16.  ``raw_slope=True`` keeps slope distance (31) + zenith (22) + instrument (88) /
    reflector (87) heights for :mod:`ctrlnet.reduction`; otherwise slope is levelled as ``S·sin Z``."""
    station: Optional[str] = None
    setups: List[Tuple[str, Dict[str, List[Tuple[float, Optional[float]]]]]] = []
    raw: Dict[Tuple[int, str], List[Tuple[float, float, Optional[float]]]] = {}
    station_hi: Dict[int, Optional[float]] = {}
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
                station_hi[len(setups)] = _gsi_distance(w["88"]) if "88" in w else None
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
                if raw_slope:
                    raw.setdefault((len(setups), target), []).append(
                        (_gsi_distance(w["31"]), zen, _gsi_distance(w["87"]) if "87" in w else None))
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
            slopes = raw.get((k, target)) or []
            if slopes and len(slopes) == len(dists):
                hts = [t for _, _, t in slopes if t is not None]
                dobs = {"kind": "distance", "id": f"gsi{k}-{stn}-{target}-sd", "from": stn, "to": target,
                        "value_m": sum(s for s, _, _ in slopes) / len(slopes), "distance_type": "slope",
                        "zenith_deg": sum(z for _, z, _ in slopes) / len(slopes)}
                if station_hi.get(k) is not None:
                    dobs["hi_m"] = station_hi[k]
                if hts:
                    dobs["ht_m"] = sum(hts) / len(hts)
                if a_mm is not None:
                    dobs["a_m"] = float(a_mm) / 1000.0
                if b_ppm is not None:
                    dobs["b_ppm"] = float(b_ppm)
                out.append(dobs)
            elif dists:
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
        rows = parse_csv(text, require_value=require_value)
    elif fmt == "json":
        rows = parse_json(text)
    elif fmt == "gsi":
        rows = parse_gsi(text, **options)
    else:
        raise FieldImportError(f"未知导入格式 {fmt!r}（{', '.join(FORMATS_IN)}）")
    return _with_inferred_sessions(rows)


def _with_inferred_sessions(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """If GNSS baselines have start/end and no session, group overlapping intervals (software rule)."""
    if not any((r.get("start") and r.get("end") and not r.get("session")) for r in rows):
        return rows
    from .closures import ClosureError, infer_sessions
    try:
        out, _meta = infer_sessions(rows)
    except ClosureError as exc:
        raise FieldImportError(str(exc)) from exc
    return out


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


_VALUE_KEYS = ("value_m", "value_deg", "value_rad", "value", "dX", "dY", "dZ")
_RAW_KEYS = ("zenith_deg", "hi_m", "ht_m", "distance_type")
_PRIOR_KEYS = ("a_m", "b_ppm", "sigma_arcsec", "sigma_mm", "length_km", "sigma_per_km_mm", "n_stations",
               "sigma_per_station_mm", "cov")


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
        for key in _VALUE_KEYS + _PRIOR_KEYS + _RAW_KEYS + ("session", "start", "end", "session_source"):
            if key in obs:
                target[key] = obs[key]
        # the reduction record always describes the value now stored (drop a stale one)
        tmeta = dict(target.get("metadata") or {})
        tmeta.pop("reduction", None)
        if (obs.get("metadata") or {}).get("reduction"):
            tmeta["reduction"] = obs["metadata"]["reduction"]
        target["metadata"] = tmeta
        updated += 1
    if conflicts:
        raise FieldImportError("观测 id 与工程中的类型/端点不一致（未写入）：\n" + "\n".join(conflicts))
    return result, {"mode": mode, "updated": updated, "added": added, "unchanged": len(existing) - updated}


def import_observations(path: Path | str, scenario_id: Optional[str], text: str, fmt: str, *,
                        mode: str = "merge", reduce: Optional[Mapping[str, Any]] = None,
                        **options: Any) -> Dict[str, Any]:
    """Parse field observations and write them into a project scenario (new scenario version).

    ``reduce`` (optional, e.g. ``{"surface": "ellipsoid", "refraction_k": 0.13}``) reduces the imported
    raw terrain observations to the project's TM grid first (:mod:`ctrlnet.reduction`).
    """
    from .store import get_scenario, load_project, update_observations

    if reduce is not None and fmt == "gsi":
        options.setdefault("raw_slope", True)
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
    reduction = None
    if reduce is not None:
        imported, reduction = _reduce(project.get("points") if not scenario.get("metadata", {}).get("editor_points")
                                      else scenario["metadata"]["editor_points"], imported, project.get("crs"), reduce)
    merged, summary = merge_observations(scenario.get("observations") or [], imported, mode=mode)
    updated = update_observations(path, sid, merged, expected_version=scenario.get("version"))
    summary.update({"scenario": sid, "format": fmt, "imported": len(imported),
                    "observations": len(updated.get("observations") or []), "version": updated.get("version")})
    n_sess = sum(1 for o in imported if o.get("session"))
    n_inf = sum(1 for o in imported if o.get("session_source") == "inferred")
    n_times = sum(1 for o in imported if o.get("start") or o.get("end"))
    if n_sess or n_times:
        summary["sessions"] = {"n_labelled": n_sess, "n_inferred": n_inf, "n_with_times": n_times,
                               "note": (f"{n_sess} 条基线有 session（观测时段）"
                                        + (f"，其中 {n_inf} 条由起止时间重叠自动推断" if n_inf else "")
                                        + ("；同步环 / 异步环按此时段判定。" if n_sess else
                                           "；没有 session，闭合差将全部按异步环检核。"))}
    if reduction is not None:
        summary["reduction"] = reduction
    elif _has_raw(imported):
        summary.setdefault("warnings", []).append(
            "导入的距离含天顶距/斜距标记但未归算：平差将按平面距离使用其数值；如需归算请勾选“归算至投影面”（CLI --reduce）")
    return summary


def import_session_covariance(path: Path | str, scenario_id: Optional[str], text: str, fmt: str = "auto") -> Dict[str, Any]:
    """Attach full session covariances (cross-baseline correlation) to the GNSS baselines of a scenario.

    Formats: see :mod:`ctrlnet.gnss_corr` (JSON ``sessions`` with a 3n×3n matrix, or one-entry-per-line CSV).  The baselines
    must already be in the scenario (import them first); their own 3×3 blocks must agree with the file.  Writes a new
    scenario version; without this call nothing changes (independent baselines).
    """
    from .gnss_corr import CorrelationError, attach_session_covariance, parse_session_covariance
    from .store import get_scenario, update_observations

    try:
        sessions = parse_session_covariance(text, fmt)
    except CorrelationError as exc:
        raise FieldImportError(str(exc)) from exc
    sid = _scenario_id(path, scenario_id)
    scenario = get_scenario(path, sid)
    try:
        rows, info = attach_session_covariance(scenario.get("observations") or [], sessions)
    except CorrelationError as exc:
        raise FieldImportError(str(exc)) from exc
    updated = update_observations(path, sid, rows, expected_version=scenario.get("version"))
    info.update({"scenario": sid, "version": updated.get("version"),
                 "note": "同一时段的基线之后按全协方差平差；未导入时仍按独立基线。"})
    return info


def _has_raw(observations: Sequence[Mapping[str, Any]]) -> bool:
    from .reduction import has_raw_terrain
    return has_raw_terrain(observations)


def _reduce(points: Sequence[Mapping[str, Any]], observations: Sequence[Mapping[str, Any]], crs: Any,
            reduce: Mapping[str, Any]) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    from .reduction import ReductionError, ReductionOptions, reduce_observations
    try:
        options = ReductionOptions.from_mapping(reduce)
    except (TypeError, ValueError) as exc:
        raise FieldImportError(f"归算选项无效：{exc}") from exc
    try:
        return reduce_observations(points, observations, crs, options)
    except ReductionError as exc:
        raise FieldImportError(str(exc)) from exc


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
    "fixed_h": "fixed_h", "fixed_height": "fixed_h", "高程固定": "fixed_h", "sigma_h_mm": "sigma_h_mm",
    "ecef_x": "ecef_x", "ecef_y": "ecef_y", "ecef_z": "ecef_z", "x_ecef": "ecef_x", "y_ecef": "ecef_y", "z_ecef": "ecef_z",
    "lat": "lat", "latitude": "lat", "纬度": "lat", "lon": "lon", "longitude": "lon", "经度": "lon",
    "h_ell": "h_ell", "ellipsoidal_height": "h_ell", "大地高": "h_ell",
    "fixed_3d": "fixed_3d", "fixed_xyz": "fixed_3d", "三维固定": "fixed_3d",
    "zeta_m": "zeta_m", "zeta": "zeta_m", "height_anomaly": "zeta_m", "高程异常": "zeta_m",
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
    meta: Dict[str, Any] = {}
    ecef = [row.get(k) for k in ("ecef_x", "ecef_y", "ecef_z")]
    if any(v not in (None, "") for v in ecef):
        if any(v in (None, "") for v in ecef):
            raise ValueError("ECEF 坐标需同时给出 ecef_x/ecef_y/ecef_z")
        meta["ecef"] = [float(v) for v in ecef]  # metres, never scaled by the planar unit
    geo = {k: row.get(k) for k in ("lat", "lon")}
    if row.get("h_ell") not in (None, ""):
        meta["h_ell"] = float(row["h_ell"])
    if row.get("fixed_h") not in (None, ""):
        meta["fixed_h"] = _flag(row.get("fixed_h"))
    if row.get("fixed_3d") not in (None, ""):
        meta["fixed_3d"] = _flag(row.get("fixed_3d"))
    if row.get("zeta_m") not in (None, ""):
        meta["zeta_m"] = float(row["zeta_m"])  # height anomaly (m), metres regardless of --unit
    if row.get("sigma_h_mm") not in (None, ""):
        meta["sigma_h_m"] = float(row["sigma_h_mm"]) / 1000.0
        if not meta["sigma_h_m"] > 0:
            raise ValueError("sigma_h_mm 须为正")
    if e in (None, "") or n in (None, ""):
        if "ecef" not in meta and (geo["lat"] in (None, "") or geo["lon"] in (None, "")):
            raise ValueError("缺少坐标（E/N，或 x/y；GNSS 点也可只给 ecef_x/y/z 或 lat/lon）")
        e = n = None
    point: Dict[str, Any] = {"name": name, "E": None if e is None else float(e) * scale,
                             "N": None if n is None else float(n) * scale, "fixed": _flag(row.get("fixed"))}
    if e is not None and not (isfinite(point["E"]) and isfinite(point["N"])):
        raise ValueError("坐标须为有限数")
    if geo["lat"] not in (None, "") and geo["lon"] not in (None, ""):
        point["lat"], point["lon"] = float(geo["lat"]), float(geo["lon"])
    if meta:
        point["metadata"] = meta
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
    kinds = {str(o.get("kind") or o.get("type") or "") for o in observations}
    planar = kinds - {"leveling", "gnss3d"}
    fixed = [p for p in points if p.get("fixed") or (p.get("metadata") or {}).get("fixed_3d")]
    weighted = [p for p in points if not p.get("fixed") and p.get("sigma_E") is not None]
    if (planar or not kinds) and not fixed and not weighted:
        warnings.append("没有固定点或加权基准点：平差需要自由网/最小约束基准")
    meta = [p.get("metadata") or {} for p in points]
    if "leveling" in kinds and not any(m.get("fixed_h") for m in meta):
        warnings.append("水准观测没有高程固定点（fixed_h）")
    if "leveling" in kinds and any(m.get("sigma_h_m") is not None and not m.get("fixed_h") for m in meta):
        warnings.append("已识别加权高程点（sigma_h_mm）：不指定基准时按加权基准平差，固定点（fixed_h）仍保持固定")
    if "gnss3d" in kinds and not any(m.get("fixed_3d") for m in meta):
        warnings.append("GNSS 三维基线没有三维固定点（fixed_3d + ECEF 或经纬度/大地高）")
    if "gnss3d" in kinds:
        gnss_points = {n for o in observations if str(o.get("kind") or o.get("type") or "") == "gnss3d"
                       for n in _endpoints(o)[1:]}
        no_xyz = sorted(str(p["name"]) for p in points if str(p["name"]) in gnss_points
                        and (p.get("metadata") or {}).get("ecef") is None
                        and not (p.get("lat") is not None and (p.get("metadata") or {}).get("h_ell") is not None))
        if no_xyz:
            warnings.append("以下 GNSS 点没有 ECEF 或经纬度+大地高（实测平差需要固定点坐标与待定点近似坐标）："
                            + ", ".join(no_xyz[:20]) + (" …" if len(no_xyz) > 20 else ""))
    used = {n for o in observations for n in _endpoints(o)[1:]}
    unused = sorted(str(p["name"]) for p in points if str(p["name"]) not in used and not p.get("fixed"))
    if unused:
        warnings.append("以下待定点没有任何观测：" + ", ".join(unused[:20]) + (" …" if len(unused) > 20 else ""))
    without = sum(1 for o in observations if o.get("value_m") is None and o.get("value_deg") is None
                  and o.get("value_rad") is None and o.get("dX") is None)
    if without:
        warnings.append(f"{without} 条观测没有观测值：可做设计精度分析，不能做实测平差")
    return warnings


def fill_planar_from_geodetic(points: List[Dict[str, Any]], crs: Optional[str]) -> Optional[Dict[str, Any]]:
    """Give E/N to points that only carry ECEF or lat/lon (GNSS points); fill lat/lon from ECEF.

    Supported TM CRS (:mod:`ctrlnet.tmcrs`) -> projected; LOCAL / no CRS -> local ENU plane tangent at the
    mean of those points (only when *no* point has given E/N, so frames are never mixed).  Returns a
    note for the project metadata, or None when every point already had E/N.
    """
    import numpy as np

    from .gnss import ecef_to_enu_matrix, ecef_to_geodetic, geodetic_to_ecef
    from .tmcrs import tm_forward, tm_params

    for p in points:
        meta = p.get("metadata") or {}
        if meta.get("ecef") is not None and p.get("lat") is None:
            lat, lon, h = ecef_to_geodetic(meta["ecef"])
            p["lat"], p["lon"] = float(lat), float(lon)
            meta.setdefault("h_ell", float(h))
    missing = [p for p in points if p.get("E") is None]
    if not missing:
        return None
    params = tm_params(crs)
    if params is not None:
        for p in missing:
            p["E"], p["N"] = tm_forward(p["lat"], p["lon"], params)
        return {"method": "tm", "crs": params["crs"], "points": [p["name"] for p in missing]}
    if crs not in (None, "") and str(crs).strip().lower() != "local":
        raise FieldImportError(f"CRS {crs} 不支持由经纬度/ECEF 计算平面坐标（支持 UTM EPSG:326xx/327xx、"
                               "CGCS2000 3° 带 EPSG:4513–4554、MGA EPSG:28348–28358/7846–7859 与 LOCAL）；请在点文件中给出 E/N")
    given = [p["name"] for p in points if p.get("E") is not None]
    if given:
        raise FieldImportError("LOCAL 工程中部分点有 E/N、部分只有 ECEF/经纬度，平面框架无法统一："
                               + ", ".join(p["name"] for p in missing[:10]))
    xyz = []
    for p in missing:
        meta = p.get("metadata") or {}
        xyz.append(np.asarray(meta["ecef"] if meta.get("ecef") is not None
                              else geodetic_to_ecef(p["lat"], p["lon"], meta.get("h_ell", 0.0)), dtype=float))
    origin = np.mean(xyz, axis=0)
    lat0, lon0, _ = ecef_to_geodetic(origin)
    R = ecef_to_enu_matrix(lat0, lon0)
    for p, c in zip(missing, xyz):
        enu = R @ (c - origin)
        p["E"], p["N"] = float(enu[0]), float(enu[1])
    return {"method": "local_enu", "origin_lat_deg": float(lat0), "origin_lon_deg": float(lon0),
            "points": [p["name"] for p in missing]}


def create_project(path: Path | str, points_text: str, *, points_format: str = "csv",
                   observations_text: Optional[str] = None, observations_format: str = "csv",
                   name: str = "导入工程", crs: Optional[str] = None, unit: str = "m", xy: str = "survey",
                   overwrite: bool = False, source: Optional[Mapping[str, Any]] = None,
                   reduce: Optional[Mapping[str, Any]] = None, **gsi_options: Any) -> Dict[str, Any]:
    """Create a SQLite project from generic point + observation files and return a summary."""
    from .store import save_project

    points = parse_points(points_text, points_format, unit=unit, xy=xy)
    planar_source = fill_planar_from_geodetic(points, crs)
    observations: List[Dict[str, Any]] = []
    if observations_text is not None and observations_text.strip():
        if reduce is not None and observations_format == "gsi":
            gsi_options.setdefault("raw_slope", True)
        observations = parse_observations(observations_text, observations_format, require_value=False, **gsi_options)
    reduction = None
    if reduce is not None and observations:
        observations, reduction = _reduce(points, observations, crs, reduce)
    payload = build_project(points, observations, name=name, crs=crs, source=source)
    if planar_source:
        payload["metadata"]["planar_from_geodetic"] = planar_source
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
    summary: Dict[str, Any] = {
        "path": str(db_path), "project_id": saved["id"], "name": saved["name"], "crs": saved.get("crs"),
        "points": len(saved["points"]), "fixed": sum(1 for p in saved["points"] if p.get("fixed")),
        "observations": kinds, "scenario": saved["scenarios"][0]["id"],
        "warnings": project_warnings(saved["points"], saved["scenarios"][0]["observations"])}
    for key in ("fixed_h", "fixed_3d"):  # vertical / 3-D datum counts, only for projects that use them
        count = sum(1 for p in saved["points"] if (p.get("metadata") or {}).get(key))
        if count:
            summary[key] = count
    if planar_source:
        summary["planar_from_geodetic"] = planar_source
    if reduction is not None:
        summary["reduction"] = reduction
    elif _has_raw(observations):
        summary["warnings"].append("距离含天顶距/斜距标记但未归算（如需归算至投影面请加 --reduce）")
    return summary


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
    if result.get("network_type") == "hybrid":
        return _export_hybrid(result, payload, fmt, crs=crs)
    components = list(result.get("components") or [])
    if components:
        return _export_mixed(result, components, payload, fmt, crs=crs)
    points = list(result.get("points") or [])
    coords = {str(p["name"]): (float(p["E"]), float(p["N"])) for p in points}
    rows_by_id = {str(r.get("id")): r for r in payload.get("observations") or []}
    observations = list(result.get("observations") or [])
    if fmt == "csv":
        pc = _pct([("planar", result.get("ellipses"))])
        header = ["name", "fixed", "E", "N", "dE_mm", "dN_mm", "sigma_E_mm", "sigma_N_mm", "cov_EN_mm2",
                  "ellipse_a_mm", "ellipse_b_mm", "ellipse_t_deg", f"ellipse{pc}_a_mm", f"ellipse{pc}_b_mm"]
        return _csv([header] + [[p["name"], int(bool(p["fixed"])), p["E"], p["N"], p.get("dE_mm"), p.get("dN_mm"),
                                  p.get("sigma_E_mm"), p.get("sigma_N_mm"), p.get("cov_EN_mm2"), p.get("ellipse_a_mm"),
                                  p.get("ellipse_b_mm"), p.get("ellipse_t_deg"), p.get(f"ellipse{pc}_a_mm"),
                                  p.get(f"ellipse{pc}_b_mm")] for p in points]), "text/csv; charset=utf-8", "csv"
    if fmt == "ellipse-csv":
        return _ellipse_csv([("planar", result.get("ellipses"))]), "text/csv; charset=utf-8", "csv"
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
        ell = result.get("ellipses") or {}
        features += _ellipse_features(ell, coords)
        ell_meta = {k: ell.get(k) for k in ("confidence", "factor", "method")}
        ell_meta["size"] = "true size (not exaggerated)"
        doc: Dict[str, Any] = {"type": "FeatureCollection", "features": features,
                               "ctrlnet": {"coordinates": "planar E/N of the project (not WGS84)",
                                           "sigma0_hat": result.get("sigma0_hat"), "dof": result.get("dof"),
                                           "error_ellipses": ell_meta, "relative_ellipses": ell.get("relative") or []}}
        if crs:
            doc["crs"] = {"type": "name", "properties": {"name": str(crs)}}
        return json.dumps(doc, ensure_ascii=False, indent=1) + "\n", "application/geo+json", "geojson"
    if fmt == "dxf":
        return _dxf(points, observations, rows_by_id, coords, result.get("ellipses")), "application/dxf", "dxf"
    raise FieldImportError(f"未知导出格式 {fmt!r}（{', '.join(FORMATS_OUT)}）")


def _pct(sets: Sequence[Tuple[str, Optional[Mapping[str, Any]]]]) -> str:
    """Confidence label of the exported ellipse sets ("95" by default; column / layer names follow it)."""
    from .ellipses import conf_pct
    conf = next((e.get("confidence") for _n, e in sets if e), None)
    return conf_pct(conf if conf is not None else 0.95)


_ELL_EXTRA = ("sigma_U_mm", "U_conf_mm", "axes3d_mm", "axes3d_conf_mm", "allowable_mm", "passed")


def _ellipse_csv(sets: Sequence[Tuple[str, Optional[Mapping[str, Any]]]]) -> str:
    """Point + relative ellipses of one or more networks; vertical σ / 3-D ellipsoid axes when available,
    tolerance verdict when a relative tolerance was applied."""
    pc = _pct(sets)
    header = ["type", "name", "from", "to", "distance_m", "a_mm", "b_mm", "t_deg", f"a{pc}_mm", f"b{pc}_mm", f"ppm{pc}",
              "network", "sigma_U_mm", f"U{pc}_mm", "axes3d_mm", f"axes3d{pc}_mm", "allowable_mm", "passed"]

    def extra(e: Mapping[str, Any]) -> List[Any]:
        out: List[Any] = []
        for k in _ELL_EXTRA:
            v = e.get(k)
            out.append(";".join(f"{x:.4f}" for x in v) if isinstance(v, list) else (int(v) if isinstance(v, bool) else v))
        return out

    rows: List[List[Any]] = []
    for net, ell in sets:
        for e in (ell or {}).get("points") or []:
            rows.append(["point", e["name"], "", "", "", e["a_mm"], e["b_mm"], e["t_deg"], e["a_conf_mm"],
                         e["b_conf_mm"], "", net] + extra(e))
        for r in (ell or {}).get("relative") or []:
            rows.append(["relative", "", r["from"], r["to"], r["distance_m"], r["a_mm"], r["b_mm"], r["t_deg"],
                         r["a_conf_mm"], r["b_conf_mm"], r.get("ppm"), net] + extra(r))
    return _csv([header] + rows)


def _ellipse_features(ell: Optional[Mapping[str, Any]], coords: Mapping[str, Tuple[float, float]],
                      network: Optional[str] = None) -> List[Dict[str, Any]]:
    """True-size standard and confidence ellipse polygons around the exported point positions."""
    feats: List[Dict[str, Any]] = []
    for e in (ell or {}).get("points") or []:
        if e["name"] not in coords:
            continue
        E, N = coords[e["name"]]
        for level, a, b in (("standard", e["a_mm"], e["b_mm"]), (_pct([("", ell)]), e["a_conf_mm"], e["b_conf_mm"])):
            ring = outline(E, N, a / 1000.0, b / 1000.0, e["t_deg"])
            props: Dict[str, Any] = {"kind": "error_ellipse", "level": level, "name": e["name"], "a_mm": a,
                                     "b_mm": b, "t_deg": e["t_deg"]}
            if network:
                props["network"] = network
            if "sigma_U_mm" in e:
                props.update(sigma_U_mm=e["sigma_U_mm"] if level == "standard" else e["U_conf_mm"],
                             axes3d_mm=e["axes3d_mm"] if level == "standard" else e["axes3d_conf_mm"])
            feats.append({"type": "Feature", "geometry": {"type": "Polygon", "coordinates": [[list(c) for c in ring]]},
                          "properties": props})
    return feats


def _merge_ellipses(sets: Sequence[Tuple[str, Optional[Mapping[str, Any]]]]) -> Optional[Dict[str, Any]]:
    """One ellipse set for drawing (DXF): points / relative of all networks; factor kept only if common."""
    sets = [(n, e) for n, e in sets if e]
    if not sets:
        return None
    factors = {round(float(e["factor"]), 9) for _n, e in sets}
    first = sets[0][1]
    return {"confidence": first["confidence"], "factor": first["factor"] if len(factors) == 1 else None,
            "points": [p for _n, e in sets for p in e.get("points") or []],
            "relative": [r for _n, e in sets for r in e.get("relative") or []]}


def export_design_ellipses(design: Mapping[str, Any], payload: Mapping[str, Any], fmt: str, *,
                           crs: Optional[str] = None) -> Tuple[str, str, str]:
    """``ellipse-csv`` / ``geojson`` / ``dxf`` of a-priori (design) ellipses (:func:`ctrlnet.ellipse_report.design_ellipses`)."""
    from .ellipse_report import report_coords, result_ellipse_sets

    fmt = str(fmt).lower()
    sets = result_ellipse_sets(design)
    coords = report_coords(design, payload)
    if fmt == "ellipse-csv":
        return _ellipse_csv(sets), "text/csv; charset=utf-8", "csv"
    if fmt == "geojson":
        feats: List[Dict[str, Any]] = []
        for net, ell in sets:
            for f in _ellipse_features(ell, coords, net):
                f["properties"]["a_priori"] = True
                feats.append(f)
        doc: Dict[str, Any] = {"type": "FeatureCollection", "features": feats,
                               "ctrlnet": {"coordinates": "planar E/N of the project (not WGS84)", "a_priori": True,
                                           "error_ellipses": [dict({k: e.get(k) for k in (
                                               "confidence", "factor", "method", "factor_1d", "factor_3d", "tolerance")},
                                               network=n, size="true size (not exaggerated)") for n, e in sets],
                                           "relative_ellipses": [dict(r, network=n) for n, e in sets
                                                                 for r in e.get("relative") or []]}}
        if crs:
            doc["crs"] = {"type": "name", "properties": {"name": str(crs)}}
        return json.dumps(doc, ensure_ascii=False, indent=1) + "\n", "application/geo+json", "geojson"
    if fmt == "dxf":
        adjusted = {e["name"] for _n, ell in sets for e in ell.get("points") or []}
        names = {e["name"] for _n, ell in sets for e in ell.get("points") or []} | {
            x for _n, ell in sets for r in ell.get("relative") or [] for x in (r["from"], r["to"])}
        pts = [{"name": n, "fixed": n not in adjusted, "E": coords[n][0], "N": coords[n][1]} for n in sorted(names)
               if n in coords]
        rel = [r for _n, ell in sets for r in ell.get("relative") or []]
        lines = [{"id": f"rel{i}", "kind": "distance", "status": "ok"} for i in range(len(rel))]
        by_id = {f"rel{i}": {"from": r["from"], "to": r["to"]} for i, r in enumerate(rel)}
        return _dxf(pts, lines, by_id, coords, _merge_ellipses(sets)), "application/dxf", "dxf"
    raise FieldImportError(f"设计椭圆导出格式只支持 ellipse-csv / geojson / dxf，收到 {fmt!r}")


def _component_obs_rows(comp: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """Flatten levelling / 3-D GNSS observations to planar-style export rows (GNSS: one row per component)."""
    rows: List[Dict[str, Any]] = []
    for o in comp.get("observations") or []:
        base = {"from": o["from"], "to": o["to"], "status": o["status"]}
        if o["kind"] == "leveling":
            stat = o.get("statistic", o.get("statistic_at_removal"))
            rows.append(dict(base, id=o["id"], kind="leveling", label=f"{o['from']}→{o['to']}", value=o["dh_m"],
                             value_unit="m", sigma=o["sigma_mm"], residual=o.get("residual_mm"), statistic=stat,
                             redundancy=o.get("redundancy")))
        else:
            for c, axis in enumerate("XYZ"):
                stat = (o.get("statistic") or [None] * 3)[c] if o.get("statistic") else o.get("statistic_at_removal")
                rows.append(dict(base, id=f"{o['id']}.{axis}", kind="gnss3d", label=f"{o['from']}→{o['to']} Δ{axis}",
                                 value=o[f"d{axis}_m"], value_unit="m", sigma=o["sigma_mm"][c],
                                 residual=(o.get("residual_mm") or [None] * 3)[c], statistic=stat,
                                 redundancy=(o.get("redundancy") or [None] * 3)[c]))
    return rows


def _export_mixed(result: Mapping[str, Any], components: Sequence[Mapping[str, Any]], payload: Mapping[str, Any],
                  fmt: str, *, crs: Optional[str]) -> Tuple[str, str, str]:
    """Exports for scenarios with levelling / 3-D GNSS components (planar part, if any, included)."""
    planar = "planar" in (result.get("network_types") or [])
    table: Dict[str, Dict[str, Any]] = {}
    coords: Dict[str, Tuple[float, float]] = {}
    for section in ("heights", "ecef"):
        for r in payload.get(section) or []:
            coords[str(r["id"])] = (float(r["e"]), float(r["n"]))
    if planar:
        for p in result.get("points") or []:
            coords[str(p["name"])] = (float(p["E"]), float(p["N"]))
            table[p["name"]] = {"name": p["name"], "fixed": p["fixed"], "E": p["E"], "N": p["N"], "dE_mm": p.get("dE_mm"),
                                "dN_mm": p.get("dN_mm"), "sigma_E_mm": p.get("sigma_E_mm"), "sigma_N_mm": p.get("sigma_N_mm")}
    for comp in components:
        for p in comp.get("points") or []:
            row = table.setdefault(p["name"], {"name": p["name"], "fixed": False,
                                               "E": coords.get(p["name"], (None, None))[0],
                                               "N": coords.get(p["name"], (None, None))[1]})
            if comp["network_type"] == "leveling":
                row.update(H=p["H"], fixed_h=p["fixed"], sigma_H_mm=p.get("sigma_H_mm"))
            else:
                sx = p.get("sigma_XYZ_mm") or [None] * 3
                su = p.get("sigma_ENU_mm") or [None] * 3
                row.update(X=p["X"], Y=p["Y"], Z=p["Z"], fixed_3d=p["fixed"], sigma_X_mm=sx[0], sigma_Y_mm=sx[1],
                           sigma_Z_mm=sx[2], sigma_U_mm=su[2])
    obs_rows: List[Dict[str, Any]] = []
    if planar:
        for o in result.get("observations") or []:
            value = o["value"] if o["unit"] == "mm" else degrees(o["value"])
            obs_rows.append({"id": o["id"], "kind": o["kind"], "label": o["label"], "value": value,
                             "value_unit": "m" if o["unit"] == "mm" else "deg", "sigma": o.get("sigma"),
                             "residual": o.get("residual"), "statistic": o.get("statistic", o.get("statistic_at_removal")),
                             "redundancy": o.get("redundancy"), "status": o["status"],
                             "_row": next((r for r in payload.get("observations") or [] if str(r.get("id")) == o["id"]), {})})
    for comp in components:
        obs_rows += _component_obs_rows(comp)
    if fmt == "csv":
        cols = ["name", "fixed", "E", "N", "dE_mm", "dN_mm", "sigma_E_mm", "sigma_N_mm", "H", "fixed_h", "sigma_H_mm",
                "X", "Y", "Z", "fixed_3d", "sigma_X_mm", "sigma_Y_mm", "sigma_Z_mm", "sigma_U_mm"]
        data = [[(int(bool(r.get(c))) if c.startswith("fixed") and r.get(c) is not None else r.get(c)) for c in cols]
                for r in table.values()]
        return _csv([cols] + data), "text/csv; charset=utf-8", "csv"
    if fmt == "obs-csv":
        cols = ["id", "kind", "label", "value", "unit", "sigma", "residual", "statistic", "redundancy", "status"]
        data = [[o["id"], o["kind"], o["label"], o["value"], o["value_unit"], o.get("sigma"), o.get("residual"),
                 o.get("statistic"), o.get("redundancy"), o["status"]] for o in obs_rows]
        return _csv([cols] + data), "text/csv; charset=utf-8", "csv"

    def geom(o: Mapping[str, Any]) -> List[Tuple[float, float]]:
        if o.get("_row"):
            return _obs_geometry(o, coords, o["_row"])
        a, b = coords.get(str(o.get("from"))), coords.get(str(o.get("to")))
        return [a, b] if a and b else []

    lines = [o for o in obs_rows if not (o["kind"] == "gnss3d" and not o["id"].endswith(".X"))]  # one line per baseline
    ell_sets = ([("planar", result.get("ellipses"))] if planar else []) + [
        (str(c["network_type"]), c.get("ellipses")) for c in components if c.get("ellipses")]
    if fmt == "ellipse-csv":
        return _ellipse_csv(ell_sets), "text/csv; charset=utf-8", "csv"
    if fmt == "geojson":
        features = [{"type": "Feature", "geometry": {"type": "Point", "coordinates": [r["E"], r["N"]]},
                     "properties": {"kind": "station", **{k: v for k, v in r.items() if k not in ("E", "N")}}}
                    for r in table.values() if r.get("E") is not None]
        for o in lines:
            g = geom(o)
            if len(g) >= 2:
                features.append({"type": "Feature", "geometry": {"type": "LineString", "coordinates": [list(c) for c in g]},
                                 "properties": {k: v for k, v in o.items() if k != "_row"}})
        for net, ell in ell_sets:
            features += _ellipse_features(ell, coords, net)
        doc: Dict[str, Any] = {"type": "FeatureCollection", "features": features,
                               "ctrlnet": {"coordinates": "planar E/N of the project (not WGS84)",
                                           "network_types": result.get("network_types"),
                                           "components": [{"network_type": c["network_type"], "sigma0_hat": c.get("sigma0_hat"),
                                                           "dof": c.get("dof")} for c in components],
                                           "error_ellipses": [dict({k: e.get(k) for k in (
                                               "confidence", "factor", "method", "factor_1d", "factor_3d", "tolerance")},
                                               network=n, axes="local ENU at each point" if n == "gnss3d" else "grid E/N",
                                               size="true size (not exaggerated)") for n, e in ell_sets],
                                           "relative_ellipses": [dict(r, network=n) for n, e in ell_sets
                                                                 for r in e.get("relative") or []]}}
        if crs:
            doc["crs"] = {"type": "name", "properties": {"name": str(crs)}}
        return json.dumps(doc, ensure_ascii=False, indent=1) + "\n", "application/geo+json", "geojson"
    if fmt == "dxf":
        pts = [{"name": r["name"], "fixed": bool(r.get("fixed") or r.get("fixed_h") or r.get("fixed_3d")),
                "E": r["E"], "N": r["N"]} for r in table.values() if r.get("E") is not None]
        dxf_obs = [dict(o, id=o["id"]) for o in lines]
        by_id = {o["id"]: (o.get("_row") or {"from": o.get("from"), "to": o.get("to")}) for o in dxf_obs}
        return _dxf(pts, dxf_obs, by_id, coords, _merge_ellipses(ell_sets)), "application/dxf", "dxf"
    raise FieldImportError(f"未知导出格式 {fmt!r}（{', '.join(FORMATS_OUT)}）")


def _export_hybrid(result: Mapping[str, Any], payload: Mapping[str, Any], fmt: str, *,
                   crs: Optional[str]) -> Tuple[str, str, str]:
    """Exports of a combined (hybrid) adjustment: one point table with E/N/H/h/XYZ, all observations."""
    points = list(result.get("points") or [])
    coords = {str(p["name"]): (float(p["E"]), float(p["N"])) for p in points}
    if fmt == "csv":
        pc = _pct([("hybrid", result.get("ellipses"))])
        cols = ["name", "fixed", "fixed_h", "fixed_3d", "E", "N", "sigma_E_mm", "sigma_N_mm", "H", "sigma_H_mm",
                "h", "zeta_m", "X", "Y", "Z", "ellipse_a_mm", "ellipse_b_mm", "ellipse_t_deg", f"ellipse{pc}_a_mm",
                f"ellipse{pc}_b_mm", "sigma_h_mm", f"h{pc}_mm"]
        data = [[(int(bool(p.get(c))) if c.startswith("fixed") else p.get(c)) for c in cols] for p in points]
        return _csv([cols] + data), "text/csv; charset=utf-8", "csv"
    ell = result.get("ellipses")
    if fmt == "ellipse-csv":
        return _ellipse_csv([("hybrid", ell)]), "text/csv; charset=utf-8", "csv"
    rows: List[Dict[str, Any]] = []
    stored: Dict[str, Mapping[str, Any]] = {}
    for o in result.get("observations") or []:
        ends = [str(n) for n in (o.get("ends") or str(o["label"]).split("-"))]
        base = {"id": o["id"], "kind": o["kind"], "label": o["label"], "status": o["status"], "ends": ends}
        inp = {k: o[k] for k in ("value", "value_unit", "sigma", "sigma_unit") if k in o}
        if "value_unit" not in inp:  # a result cached before these fields existed: take them from the stored rows
            from .hybrid import hybrid_inputs_from_payload, observation_inputs
            if not stored:
                try:
                    stored = {str(r.get("id")): r for r in hybrid_inputs_from_payload(payload)[1]} or {"": {}}
                except (KeyError, TypeError, ValueError):
                    stored = {"": {}}
            try:
                inp = observation_inputs(stored[str(o["id"])]) if str(o["id"]) in stored else {}
            except (KeyError, TypeError, ValueError):
                inp = {}
        if o["kind"] == "gnss3d":
            for c, axis in enumerate("XYZ"):
                comp_in = {k: (v[c] if isinstance(v, (list, tuple)) else v) for k, v in inp.items()}
                rows.append(dict(base, **comp_in, id=f"{o['id']}.{axis}", unit="mm", mdb_unit="mm",
                                 mdb=(o.get("mdb_components") or [None] * 3)[c],
                                 residual=(o.get("residual_mm") or [None] * 3)[c],
                                 statistic=(o.get("statistic") or [o.get("statistic_at_removal")] * 3)[c],
                                 redundancy=(o.get("redundancy") or [None] * 3)[c], line=(c == 0)))
        else:
            rows.append(dict(base, **inp, unit=o.get("residual_unit"), mdb=o.get("mdb"), mdb_unit=o.get("mdb_unit"),
                             residual=o.get("residual"),
                             statistic=o.get("statistic", o.get("statistic_at_removal")),
                             redundancy=o.get("redundancy"), line=True))
    if fmt == "obs-csv":
        # ``unit`` is the unit of ``residual`` and ``mdb`` (mm for lengths/heights/GNSS components, arcsec for angles)
        # the first ten columns keep their earlier order; the observed value and its a-priori sigma are appended with
        # the separate-model units (value m | deg, sigma mm | arcsec)
        cols = ["id", "kind", "label", "residual", "unit", "statistic", "redundancy", "mdb", "mdb_unit", "status",
                "value", "value_unit", "sigma", "sigma_unit"]
        return _csv([cols] + [[r.get(c) for c in cols] for r in rows]), "text/csv; charset=utf-8", "csv"

    def geom(r: Mapping[str, Any]) -> List[Tuple[float, float]]:
        return [coords[n] for n in r["ends"] if n in coords]

    lines = [r for r in rows if r["line"]]
    if fmt == "geojson":
        feats = [{"type": "Feature", "geometry": {"type": "Point", "coordinates": [p["E"], p["N"]]},
                  "properties": {"kind": "station", **{k: v for k, v in p.items() if k not in ("E", "N")}}}
                 for p in points]
        for r in lines:
            g = geom(r)
            if len(g) >= 2:
                feats.append({"type": "Feature", "geometry": {"type": "LineString", "coordinates": [list(c) for c in g]},
                              "properties": {k: v for k, v in r.items() if k not in ("ends", "line")}})
        feats += _ellipse_features(ell, coords)
        doc: Dict[str, Any] = {"type": "FeatureCollection", "features": feats,
                               "ctrlnet": {"coordinates": "grid E/N of the project CRS (not WGS84)", "model": "hybrid",
                                           "zeta_model": result.get("zeta_model"), "zeta": result.get("zeta"),
                                           "sigma0_hat": result.get("sigma0_hat"), "dof": result.get("dof"),
                                           "error_ellipses": {k: (ell or {}).get(k) for k in (
                                               "confidence", "factor", "method", "factor_1d", "factor_3d", "axes",
                                               "tolerance")},
                                           "relative_ellipses": (ell or {}).get("relative") or []}}
        if crs:
            doc["crs"] = {"type": "name", "properties": {"name": str(crs)}}
        return json.dumps(doc, ensure_ascii=False, indent=1) + "\n", "application/geo+json", "geojson"
    if fmt == "dxf":
        pts = [{"name": p["name"], "fixed": bool(p.get("fixed") or p.get("fixed_h") or p.get("fixed_3d")),
                "E": p["E"], "N": p["N"]} for p in points]
        dxf_obs = [dict(r) for r in lines]
        by_id = {}
        for r in dxf_obs:
            ends = r["ends"]
            by_id[r["id"]] = ({"rear": ends[0], "station": ends[1], "front": ends[2]} if r["kind"] == "angle"
                              else {"station": ends[0], "target": ends[1]} if r["kind"] == "direction"
                              else {"from": ends[0], "to": ends[-1]})
        return _dxf(pts, dxf_obs, by_id, coords, ell), "application/dxf", "dxf"
    raise FieldImportError(f"未知导出格式 {fmt!r}（{', '.join(FORMATS_OUT)}）")


def export_project_measured(path: Path | str, scenario_id: Optional[str], fmt: str, *, test: str = "w",
                            alpha: float = 0.001, robust: Optional[str] = None, model: str = "separate",
                            zeta: str = "none") -> Tuple[str, str, str]:
    """Run (or reuse the cached) measured adjustment of a scenario and export it."""
    from .measured import run_measured_adjustment
    from .store import load_project, snapshot

    sid = _scenario_id(path, scenario_id)
    result = run_measured_adjustment(path, sid, test=test, alpha=alpha, robust=robust, model=model, zeta=zeta)
    payload = snapshot(path, sid)["payload"]
    return export_measured(result, payload, fmt, crs=load_project(path).get("crs"))


_DXF_COLORS = {"ELLIPSE_STD": 140, "ELLIPSE_95": 6, "ELLIPSE_REL95": 30, "CTRL_FIXED": 1, "CTRL_FREE": 5, "LABELS": 7, "OBS_DISTANCE": 3, "OBS_ANGLE": 4,
               "OBS_DIRECTION": 6, "OBS_AZIMUTH": 2, "OBS_REMOVED": 1, "OBS_LEVELING": 30, "OBS_GNSS3D": 140}


def _dxf_text(value: str) -> str:
    # R12 ASCII is not Unicode: escape non-ASCII as \U+XXXX (AutoCAD convention)
    return "".join(ch if 32 <= ord(ch) < 127 else f"\\U+{ord(ch):04X}" for ch in str(value))


def ellipse_plot_scale(ell: Optional[Mapping[str, Any]], coords: Mapping[str, Tuple[float, float]]) -> float:
    """Exaggeration for drawing ellipses: a power of ten making the largest 95 % semi-axis 1–10 % of the extent."""
    a = max([e["a_conf_mm"] for e in (ell or {}).get("points") or []] or [0.0]) / 1000.0
    if a <= 0 or not coords:
        return 1.0
    xs, ys = [c[0] for c in coords.values()], [c[1] for c in coords.values()]
    extent = max(max(xs) - min(xs), max(ys) - min(ys), 1.0)
    return float(10 ** floor(log10(0.1 * extent / a)))


def _dxf(points, observations, rows_by_id, coords, ell=None) -> str:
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
    pc = _pct([("", ell)])  # confidence layers follow the level: ELLIPSE_95 / ELLIPSE_REL95 by default
    colors = {(k.replace("95", pc) if k.startswith("ELLIPSE_") else k): v for k, v in _DXF_COLORS.items()}
    g(0, "SECTION"); g(2, "TABLES"); g(0, "TABLE"); g(2, "LAYER"); g(70, len(colors))
    for name, color in colors.items():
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
    if ell and ell.get("points"):
        scale = ellipse_plot_scale(ell, coords)

        def ring(layer: str, pts: Sequence[Tuple[float, float]]) -> None:  # R12 closed POLYLINE (no ELLIPSE in R12)
            g(0, "POLYLINE"); g(8, layer); g(66, 1); g(10, 0.0); g(20, 0.0); g(30, 0.0); g(70, 1)
            for x, y in pts[:-1]:
                g(0, "VERTEX"); g(8, layer); g(10, float(x)); g(20, float(y)); g(30, 0.0)
            g(0, "SEQEND"); g(8, layer)

        for e in ell["points"]:
            if e["name"] not in coords:
                continue
            E, N = coords[e["name"]]
            ring("ELLIPSE_STD", outline(E, N, e["a_mm"] / 1000.0, e["b_mm"] / 1000.0, e["t_deg"], scale))
            ring(f"ELLIPSE_{pc}", outline(E, N, e["a_conf_mm"] / 1000.0, e["b_conf_mm"] / 1000.0, e["t_deg"], scale))
        for r in ell.get("relative") or []:
            if r["from"] not in coords or r["to"] not in coords:
                continue
            (e1, n1), (e2, n2) = coords[r["from"]], coords[r["to"]]
            ring(f"ELLIPSE_REL{pc}", outline((e1 + e2) / 2, (n1 + n2) / 2, r["a_conf_mm"] / 1000.0, r["b_conf_mm"] / 1000.0,
                                          r["t_deg"], scale))
        g(0, "TEXT"); g(8, "LABELS"); g(10, float(min(xs))); g(20, float(min(ys)) - 3 * height); g(30, 0.0)
        g(40, float(height)); g(1, _dxf_text(f"Error ellipses x{scale:g}: standard and {ell['confidence'] * 100:g}% "
                                              + (f"(c={ell['factor']:.3f}, {ell.get('method', '')})" if ell.get("factor") else
                                               "(c per network)") + "; relative at line midpoints"))
    g(0, "ENDSEC"); g(0, "EOF")
    return "\n".join(out) + "\n"


__all__ = ["FieldImportError", "FORMATS_IN", "FORMATS_OUT", "parse_angle", "parse_csv", "parse_json", "parse_gsi",
           "parse_observations", "guess_format", "merge_observations", "import_observations", "export_measured",
           "export_project_measured"]
