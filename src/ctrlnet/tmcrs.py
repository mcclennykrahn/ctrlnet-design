"""Transverse Mercator CRS families without pyproj (forward / inverse via :mod:`ctrlnet.geodesy`).

Chinese systems (CGCS2000 / Xian 1980 / Beijing 1954, 6° and 3° Gauss-Krüger, EPSG:4491-4554, 2327-2390,
2401-2442, 21413-21423, 21453-21463) come from the EPSG table in :mod:`ctrlnet.china_crs` for every code the
hand-written branches below do not cover (the branches and the table are checked against each other in the tests).
Supported: WGS84 UTM north/south (EPSG:32601-32660 / 32701-32760); CGCS2000 3-degree Gauss-Krueger
without zone prefix (EPSG:4534-4554, CM 75..135 E) and with zone prefix (EPSG:4513-4533, zones 25..45); GDA94 / GDA2020 MGA (EPSG:28348-28358 / 7846-7859, GRS80);
ED50 / UTM 28N-38N (EPSG:23028-23038); Beijing 1954 3-degree GK (EPSG:2401-2442); ETRS89 / UTM 28N-38N
(EPSG:25828-25838); DHDN / 3-degree GK zones 2-5 (EPSG:31466-31469, Bessel); NAD27 / UTM 3N-22N (EPSG:26703-26722,
Clarke 1866); NAD83 / UTM 3N-23N (EPSG:26903-26923).
``tm_params`` returns None for anything else (callers then use a local ENU plane or report the CRS).
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from .geodesy import gauss_forward, gauss_inverse

__all__ = ["tm_params", "tm_forward", "tm_inverse"]


def tm_params(crs: Any) -> Optional[Dict[str, Any]]:
    m = re.fullmatch(r"(?i)\s*epsg:(\d+)\s*", str(crs or ""))
    if not m:
        return None
    code = int(m.group(1))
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
    from .china_crs import tm_params_for  # CGCS2000 / Xian 1980 / Beijing 1954 6° and 3° Gauss-Krüger from the EPSG table
    return tm_params_for(code)


def tm_forward(lat_deg: float, lon_deg: float, p: Dict[str, Any]) -> Tuple[float, float]:
    """(lat, lon) degrees -> (E, N) metres."""
    x, y = gauss_forward(lat_deg, lon_deg, central_meridian=p["cm"], ellipsoid=p["ellipsoid"],
                         false_easting=0.0, zone_width=p["zone_width"])
    return p["fe"] + p["k0"] * y, p["fn"] + p["k0"] * x


def tm_inverse(E: float, N: float, p: Dict[str, Any]) -> Tuple[float, float]:
    """(E, N) metres -> (lat, lon) degrees."""
    return gauss_inverse((N - p["fn"]) / p["k0"], (E - p["fe"]) / p["k0"], central_meridian=p["cm"],
                         ellipsoid=p["ellipsoid"], false_easting=0.0, zone_width=p["zone_width"])
