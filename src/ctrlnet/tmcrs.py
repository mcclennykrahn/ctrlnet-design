"""Transverse Mercator CRS families without pyproj (forward / inverse via :mod:`ctrlnet.geodesy`).

Chinese systems (CGCS2000 / Xian 1980 / Beijing 1954, 6° and 3° Gauss-Krüger, EPSG:4491-4554, 2327-2390,
2401-2442, 21413-21423, 21453-21463) come from the EPSG table in :mod:`ctrlnet.china_crs` for every code the
hand-written branches below do not cover (the branches and the table are checked against each other in the tests).
Supported: WGS84 UTM north/south (EPSG:32601-32660 / 32701-32760); CGCS2000 3-degree Gauss-Krueger
without zone prefix (EPSG:4534-4554, CM 75..135 E) and with zone prefix (EPSG:4513-4533, zones 25..45); GDA94 / GDA2020 MGA (EPSG:28348-28358 / 7846-7859, GRS80);
ED50 / UTM 28N-38N (EPSG:23028-23038); Beijing 1954 3-degree GK (EPSG:2401-2442); ETRS89 / UTM 28N-38N
(EPSG:25828-25838); DHDN / 3-degree GK zones 2-5 (EPSG:31466-31469, Bessel); NAD27 / UTM 3N-22N (EPSG:26703-26722,
Clarke 1866); NAD83 / UTM 3N-23N (EPSG:26903-26923).

A local independent system (任意中央经线、加常数、投影高程面) is written as a ``TM:`` string, for example
``TM:ell=CGCS2000,cm=113.5,fe=500000,fn=0,k0=1,h0=80,lat0=30.5``. The height of the projection surface
``h0`` uses the ellipsoid-magnification formula (flattening unchanged): ``R = √(M N)`` at the reference
latitude ``lat0``, ``a' = a (1 + h0/R)``. ``tm_params`` returns None for anything else (callers then use a
local ENU plane or report the CRS).
"""
from __future__ import annotations

import re
from math import radians, sin, sqrt
from typing import Any, Dict, Iterable, List, Optional, Tuple

from .geodesy import Ellipsoid, gauss_forward, gauss_inverse, get_ellipsoid

__all__ = [
    "tm_params", "tm_forward", "tm_inverse", "define_tm", "format_tm", "describe_crs",
    "search_crs", "mean_curvature_radius", "magnified_ellipsoid", "projection_ellipsoid",
]

_NAME_OK = re.compile(r"^[\w\u4e00-\u9fff][\w\u4e00-\u9fff .()\-]{0,79}$")
_DEFAULTS = {"fe": 500000.0, "fn": 0.0, "k0": 1.0, "h0": 0.0, "zone_width": 6.0}


def mean_curvature_radius(lat_deg: float, ellipsoid: Any = "CGCS2000") -> float:
    """Mean radius of curvature ``R = √(M N)`` (m) at ``lat_deg``."""
    ell = get_ellipsoid(ellipsoid)
    s = sin(radians(float(lat_deg)))
    w = sqrt(1.0 - ell.e2 * s * s)
    m = ell.a * (1.0 - ell.e2) / w ** 3
    n = ell.a / w
    return sqrt(m * n)


def magnified_ellipsoid(ellipsoid: Any, h0_m: float, lat0_deg: float) -> Tuple[Ellipsoid, Dict[str, float]]:
    """Enlarge the ellipsoid to the projection surface at height ``h0_m`` (flattening unchanged).

    ``a' = a (1 + h0 / R)`` with ``R = √(M N)`` at the reference latitude ``lat0_deg``.
    Returns the new :class:`Ellipsoid` and a dict of ``R``, ``a``, ``a_prime``, ``h0``, ``lat0``.
    """
    ell = get_ellipsoid(ellipsoid)
    h0 = float(h0_m)
    if not abs(h0) < 20_000.0:
        raise ValueError(f"投影高程面 h0 须在 ±20 km 内（收到 {h0} m）")
    lat0 = float(lat0_deg)
    if not -90.0 < lat0 < 90.0:
        raise ValueError("参考纬度 lat0 须在 (−90°, 90°) 内")
    radius = mean_curvature_radius(lat0, ell)
    a_prime = ell.a * (1.0 + h0 / radius)
    out = Ellipsoid(f"{ell.name}+{h0:g}m@{lat0:g}", a_prime, ell.f)
    return out, {"R": radius, "a": ell.a, "a_prime": a_prime, "h0": h0, "lat0": lat0, "f": ell.f}


def projection_ellipsoid(p: Dict[str, Any]) -> Any:
    """Ellipsoid actually used in the TM series: the magnified one when ``h0`` is set, else the base."""
    h0 = float(p.get("h0") or 0.0)
    if h0 == 0.0:
        return p["ellipsoid"]
    if p.get("lat0") is None:
        raise ValueError("投影高程面 h0 ≠ 0 时必须给出参考纬度 lat0")
    return magnified_ellipsoid(p["ellipsoid"], h0, p["lat0"])[0]


def _fmt(value: float) -> str:
    return format(float(value), ".12g")


def format_tm(p: Dict[str, Any]) -> str:
    """Canonical ``TM:`` string (stable key order; default ``width=6`` and ``h0=0`` are omitted)."""
    parts = [f"ell={get_ellipsoid(p['ellipsoid']).name}", f"cm={_fmt(p['cm'])}",
             f"fe={_fmt(p['fe'])}", f"fn={_fmt(p['fn'])}", f"k0={_fmt(p['k0'])}"]
    if float(p.get("h0") or 0.0) != 0.0:
        parts.append(f"h0={_fmt(p['h0'])}")
        parts.append(f"lat0={_fmt(p['lat0'])}")
    if float(p.get("zone_width") or 6.0) != 6.0:
        parts.append(f"width={_fmt(p['zone_width'])}")
    name = str(p.get("name") or "").strip()
    if name:
        if not _NAME_OK.match(name):
            raise ValueError("自定义坐标系名称只能用汉字、字母、数字、空格和 .()-，最长 80 字")
        parts.append(f"name={name}")
    return "TM:" + ",".join(parts)


def define_tm(ellipsoid: Any = "CGCS2000", cm: float = 0.0, *, fe: float = 500000.0, fn: float = 0.0,
              k0: float = 1.0, h0: float = 0.0, lat0: Optional[float] = None, zone_width: float = 6.0,
              name: str = "") -> Dict[str, Any]:
    """Build a local TM parameter dict (and its canonical ``TM:`` id). Raises on invalid values."""
    ell = get_ellipsoid(ellipsoid)
    cm_f, k0_f, fe_f, fn_f, w, h0_f = (float(cm), float(k0), float(fe), float(fn), float(zone_width), float(h0))
    if not -180.0 <= cm_f <= 360.0:
        raise ValueError("中央经线 cm 须在 [−180, 360] 内")
    if k0_f <= 0.0 or k0_f > 2.0:
        raise ValueError("中央经线尺度 k0 须在 (0, 2] 内")
    if w <= 0.0 or w > 30.0:
        raise ValueError("带宽 width 须在 (0, 30] 度内")
    if abs(fe_f) > 1e8 or abs(fn_f) > 1e8:
        raise ValueError("加常数 fe / fn 须在 ±1e8 m 内")
    lat0_f: Optional[float] = None if lat0 is None and h0_f == 0.0 else (float(lat0) if lat0 is not None else None)
    if h0_f != 0.0 and lat0_f is None:
        raise ValueError("投影高程面 h0 ≠ 0 时必须给出参考纬度 lat0（用于计算平均曲率半径 R）")
    extra: Dict[str, float] = {}
    if h0_f != 0.0:
        _, extra = magnified_ellipsoid(ell, h0_f, lat0_f)
    p: Dict[str, Any] = {"ellipsoid": ell.name, "cm": cm_f, "k0": k0_f, "fe": fe_f, "fn": fn_f,
                         "zone_width": w, "h0": h0_f, "lat0": lat0_f, "name": str(name or "").strip()}
    p["crs"] = format_tm(p)
    if extra:
        p.update({k: extra[k] for k in ("R", "a_prime")})
    return p


def _parse_tm(text: str) -> Dict[str, Any]:
    body = text.split(":", 1)[1]
    raw: Dict[str, str] = {}
    for item in body.split(","):
        item = item.strip()
        if not item:
            continue
        if "=" not in item:
            raise ValueError(f"自定义 TM 参数缺少等号：{item!r}")
        key, value = item.split("=", 1)
        raw[key.strip().lower()] = value.strip()
    aliases = {"ell": "ellipsoid", "lon0": "cm", "lon_0": "cm", "x0": "fe", "y0": "fn",
               "width": "zone_width", "h": "h0", "phi0": "lat0", "lat_0": "lat0"}
    fields = {aliases.get(k, k): v for k, v in raw.items()}
    if "ellipsoid" not in fields or "cm" not in fields:
        raise ValueError("自定义 TM 必须给出 ell（椭球）和 cm（中央经线）")
    known = {"ellipsoid", "cm", "fe", "fn", "k0", "h0", "lat0", "zone_width", "name"}
    unknown = set(fields) - known
    if unknown:
        raise ValueError(f"自定义 TM 有未知参数：{', '.join(sorted(unknown))}")
    def _opt(key: str, default: Any) -> Any:
        return default if key not in fields or fields[key] == "" else fields[key]
    return define_tm(fields["ellipsoid"], float(fields["cm"]),
                     fe=float(_opt("fe", _DEFAULTS["fe"])), fn=float(_opt("fn", _DEFAULTS["fn"])),
                     k0=float(_opt("k0", _DEFAULTS["k0"])), h0=float(_opt("h0", 0.0)),
                     lat0=None if _opt("lat0", None) is None else float(fields["lat0"]),
                     zone_width=float(_opt("zone_width", 6.0)), name=str(_opt("name", "")))


def _from_mapping(data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    ident = data.get("crs") or data.get("id") or data.get("epsg")
    if ident is not None and not isinstance(ident, dict):
        text = str(ident).strip()
        if text.upper().startswith("EPSG:") or text.upper().startswith("TM:"):
            return tm_params(text)
    if "cm" in data and ("ellipsoid" in data or "ell" in data):
        return define_tm(data.get("ellipsoid") or data.get("ell"), data["cm"],
                         fe=data.get("fe", data.get("false_easting", 500000.0)),
                         fn=data.get("fn", data.get("false_northing", 0.0)),
                         k0=data.get("k0", data.get("scale_factor", 1.0)),
                         h0=data.get("h0", 0.0), lat0=data.get("lat0"),
                         zone_width=data.get("zone_width", data.get("width", 6.0)),
                         name=data.get("name") or "")
    return tm_params(ident) if ident is not None else None


def _epsg_params(code: int) -> Optional[Dict[str, Any]]:
    if 32601 <= code <= 32660 or 32701 <= code <= 32760:
        zone = code % 100
        return {"crs": f"EPSG:{code}", "ellipsoid": "WGS84", "cm": -183.0 + 6.0 * zone, "k0": 0.9996,
                "fe": 500000.0, "fn": 0.0 if code < 32700 else 10000000.0, "zone_width": 6.0}
    if 28348 <= code <= 28358 or 7846 <= code <= 7859:  # GDA94 / GDA2020 MGA (GRS80, UTM south parameters)
        zone = code - 28300 if code >= 28348 else code - 7800
        return {"crs": f"EPSG:{code}", "ellipsoid": "GRS80", "cm": -183.0 + 6.0 * zone, "k0": 0.9996,
                "fe": 500000.0, "fn": 10000000.0, "zone_width": 6.0}
    if 23028 <= code <= 23038:  # ED50 / UTM zones 28N–38N (International 1924)
        zone = code - 23000
        return {"crs": f"EPSG:{code}", "ellipsoid": "INTL1924", "cm": -183.0 + 6.0 * zone, "k0": 0.9996,
                "fe": 500000.0, "fn": 0.0, "zone_width": 6.0}
    if 2401 <= code <= 2421:  # Beijing 1954 / 3-degree Gauss-Kruger zone 25–45 (Krassowsky, zone-prefixed FE)
        zone = 25 + (code - 2401)
        return {"crs": f"EPSG:{code}", "ellipsoid": "KRASS", "cm": 3.0 * zone, "k0": 1.0,
                "fe": zone * 1_000_000.0 + 500000.0, "fn": 0.0, "zone_width": 3.0}
    if 2422 <= code <= 2442:  # Beijing 1954 / 3-degree Gauss-Kruger CM 75E–135E
        return {"crs": f"EPSG:{code}", "ellipsoid": "KRASS", "cm": 75.0 + 3.0 * (code - 2422), "k0": 1.0,
                "fe": 500000.0, "fn": 0.0, "zone_width": 3.0}
    if 25828 <= code <= 25838:  # ETRS89 / UTM zones 28N–38N (GRS80)
        zone = code - 25800
        return {"crs": f"EPSG:{code}", "ellipsoid": "GRS80", "cm": -183.0 + 6.0 * zone, "k0": 0.9996,
                "fe": 500000.0, "fn": 0.0, "zone_width": 6.0}
    if 31466 <= code <= 31469:  # DHDN / 3-degree Gauss-Kruger zones 2–5 (Bessel 1841, zone-prefixed FE)
        zone = code - 31464
        return {"crs": f"EPSG:{code}", "ellipsoid": "BESSEL", "cm": 3.0 * zone, "k0": 1.0,
                "fe": zone * 1_000_000.0 + 500000.0, "fn": 0.0, "zone_width": 3.0}
    if 26703 <= code <= 26722:  # NAD27 / UTM zones 3N–22N (Clarke 1866)
        zone = code - 26700
        return {"crs": f"EPSG:{code}", "ellipsoid": "CLARKE1866", "cm": -183.0 + 6.0 * zone, "k0": 0.9996,
                "fe": 500000.0, "fn": 0.0, "zone_width": 6.0}
    if 26903 <= code <= 26923:  # NAD83 / UTM zones 3N–23N (GRS80)
        zone = code - 26900
        return {"crs": f"EPSG:{code}", "ellipsoid": "GRS80", "cm": -183.0 + 6.0 * zone, "k0": 0.9996,
                "fe": 500000.0, "fn": 0.0, "zone_width": 6.0}
    if 4534 <= code <= 4554:
        return {"crs": f"EPSG:{code}", "ellipsoid": "CGCS2000", "cm": 75.0 + 3.0 * (code - 4534), "k0": 1.0,
                "fe": 500000.0, "fn": 0.0, "zone_width": 3.0}
    if 4513 <= code <= 4533:
        zone = 25 + (code - 4513)
        return {"crs": f"EPSG:{code}", "ellipsoid": "CGCS2000", "cm": 3.0 * zone, "k0": 1.0,
                "fe": zone * 1_000_000.0 + 500000.0, "fn": 0.0, "zone_width": 3.0}
    from .china_crs import tm_params_for
    return tm_params_for(code)


def tm_params(crs: Any) -> Optional[Dict[str, Any]]:
    if isinstance(crs, dict):
        try:
            return _from_mapping(crs)
        except (ValueError, TypeError, KeyError):
            return None
    text = str(crs or "").strip()
    if not text:
        return None
    if text[:3].upper() == "TM:":
        return _parse_tm(text)
    m = re.fullmatch(r"(?i)\s*epsg:(\d+)\s*", text)
    if not m:
        return None
    return _epsg_params(int(m.group(1)))


def tm_forward(lat_deg: float, lon_deg: float, p: Dict[str, Any]) -> Tuple[float, float]:
    """(lat, lon) degrees -> (E, N) metres."""
    x, y = gauss_forward(lat_deg, lon_deg, central_meridian=p["cm"], ellipsoid=projection_ellipsoid(p),
                         false_easting=0.0, zone_width=p["zone_width"])
    return p["fe"] + p["k0"] * y, p["fn"] + p["k0"] * x


def tm_inverse(E: float, N: float, p: Dict[str, Any]) -> Tuple[float, float]:
    """(E, N) metres -> (lat, lon) degrees."""
    return gauss_inverse((N - p["fn"]) / p["k0"], (E - p["fe"]) / p["k0"], central_meridian=p["cm"],
                         ellipsoid=projection_ellipsoid(p), false_easting=0.0, zone_width=p["zone_width"])


# ----- catalog / describe / search (China EPSG table + the families tm_params already knows) -----

def _epsg_label(code: int, p: Dict[str, Any]) -> str:
    cm, ell, w, fe = p["cm"], p["ellipsoid"], p["zone_width"], p["fe"]
    if 32601 <= code <= 32660:
        return f"WGS 84 / UTM zone {code - 32600}N"
    if 32701 <= code <= 32760:
        return f"WGS 84 / UTM zone {code - 32700}S"
    if 28348 <= code <= 28358:
        return f"GDA94 / MGA zone {code - 28300}"
    if 7846 <= code <= 7859:
        return f"GDA2020 / MGA zone {code - 7800}"
    if 23028 <= code <= 23038:
        return f"ED50 / UTM zone {code - 23000}N"
    if 25828 <= code <= 25838:
        return f"ETRS89 / UTM zone {code - 25800}N"
    if 31466 <= code <= 31469:
        return f"DHDN / 3-degree Gauss-Kruger zone {code - 31464}"
    if 26703 <= code <= 26722:
        return f"NAD27 / UTM zone {code - 26700}N"
    if 26903 <= code <= 26923:
        return f"NAD83 / UTM zone {code - 26900}N"
    zone = int(round((fe - 500000.0) / 1_000_000.0)) if fe > 500000.0 else None
    kind = f"{w:g}°" + (f" zone {zone}" if zone else f" CM {cm:g}E")
    return f"{ell} / Gauss-Kruger {kind}"


def _entry_from_params(p: Dict[str, Any], *, name: Optional[str] = None, area: Any = None,
                       datum: Optional[str] = None, bbox: Any = None) -> Dict[str, Any]:
    ident = p["crs"]
    rec = {"id": ident, "kind": "tm" if ident.startswith("TM:") else "epsg", "name": name or p.get("name") or ident,
           "ellipsoid": p["ellipsoid"], "cm": p["cm"], "k0": p["k0"], "fe": p["fe"], "fn": p["fn"],
           "zone_width": p["zone_width"], "h0": p.get("h0") or 0.0, "lat0": p.get("lat0"),
           "datum": datum, "area_of_use": area, "bbox": bbox}
    if p.get("R") is not None:
        rec["R"] = p["R"]
        rec["a_prime"] = p["a_prime"]
    return rec


def describe_crs(crs: Any) -> Optional[Dict[str, Any]]:
    """UI/API record for an EPSG or ``TM:`` CRS (ellipsoid, CM, FE/FN, area of use, h0)."""
    p = tm_params(crs)
    if p is None:
        return None
    ident = p["crs"]
    if ident.startswith("EPSG:"):
        from .china_crs import projected_crs
        rec = projected_crs(ident)
        if rec is not None:
            area = rec["area_of_use"]
            return _entry_from_params(p, name=rec["name"], area=area.get("name") if isinstance(area, dict) else area,
                                      datum=rec.get("datum"), bbox=(area or {}).get("bbox") if isinstance(area, dict) else None)
        return _entry_from_params(p, name=_epsg_label(int(ident[5:]), p), datum=p["ellipsoid"])
    if p.get("h0"):
        _, extra = magnified_ellipsoid(p["ellipsoid"], p["h0"], p["lat0"])
        p = dict(p, **extra)
    name = p.get("name") or f"地方独立坐标系（{p['ellipsoid']}，CM {p['cm']:g}°E" + (
        f"，投影面 {p['h0']:g} m）" if p.get("h0") else "）")
    return _entry_from_params(p, name=name, datum=p["ellipsoid"])


def _known_epsg_codes() -> Iterable[int]:
    yield from range(32601, 32661)
    yield from range(32701, 32761)
    yield from range(28348, 28359)
    yield from range(7846, 7860)
    yield from range(23028, 23039)
    yield from range(25828, 25839)
    yield from range(31466, 31470)
    yield from range(26703, 26723)
    yield from range(26903, 26924)
    from .china_crs import list_projected
    for rec in list_projected():
        yield rec["code"]


def search_crs(query: str = "", *, lon: Optional[float] = None, lat: Optional[float] = None,
               limit: int = 30) -> List[Dict[str, Any]]:
    """Search the China EPSG table and the TM families ``tm_params`` already knows.

    ``lon`` / ``lat`` (optional) boost CRS whose area or zone contains that point (for the selector).
    """
    q = str(query or "").strip().lower()
    tokens = [t for t in re.split(r"\s+", q) if t]
    limit = max(1, min(int(limit), 200))
    hits: List[Tuple[int, Dict[str, Any]]] = []
    seen = set()
    for code in _known_epsg_codes():
        if code in seen:
            continue
        seen.add(code)
        p = _epsg_params(code)
        if p is None:
            continue
        rec = describe_crs(p["crs"])
        if rec is None:
            continue
        blob = " ".join(str(rec.get(k) or "") for k in ("id", "name", "ellipsoid", "datum", "area_of_use", "cm")).lower()
        if tokens and not all(t in blob or t == _fmt(rec["cm"]) or t in rec["id"].lower() for t in tokens):
            continue
        score = 0
        ident = rec["id"].lower()
        if q and (ident == q or ident == f"epsg:{q}" or rec["name"].lower() == q):
            score += 100
        if q and q in ident:
            score += 20
        for t in tokens:
            try:
                if abs(float(t) - rec["cm"]) < 1e-9:
                    score += 40
            except ValueError:
                pass
        if lon is not None:
            half = rec["zone_width"] / 2.0
            dlon = abs(((lon - rec["cm"] + 180) % 360) - 180)
            if dlon <= half + 1e-9:
                score += 15 + int(round(10 * (1.0 - dlon / max(half, 1e-9))))
                if rec["zone_width"] <= 3.0:
                    score += 8  # prefer 3° belts when both 3° and 6° contain the point
            bbox = rec.get("bbox")
            if bbox and len(bbox) == 4 and bbox[1] <= lon <= bbox[3] and (lat is None or bbox[0] <= lat <= bbox[2]):
                score += 25
        if lon is None and not tokens:
            # no query: keep a short default list (China 3° CM + a few UTM), not all 400 zones
            if not (rec["id"].startswith("EPSG:45") or rec["id"] in {"EPSG:32650", "EPSG:32651", "EPSG:4547", "EPSG:4548"}):
                if rec.get("datum") not in {"China 2000", "Xian 1980", "Beijing 1954"} or rec["zone_width"] != 3 or rec["fe"] != 500000.0:
                    continue
        hits.append((-score, rec))
    hits.sort(key=lambda t: (t[0], t[1]["id"]))
    return [rec for _, rec in hits[:limit]]
