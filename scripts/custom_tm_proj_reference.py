"""Build tests/data/custom_tm_proj_reference.json from PROJ 9.8.1 (same ellipsoid, no datum shift).

Each case is a local TM (arbitrary CM, k0, FE, FN) and, when h0 is set, the same TM on the
ellipsoid magnified by a' = a (1 + h0 / R), R = √(M N) at lat0, flattening unchanged.
The source geographic CRS is lon/lat on that same ellipsoid (not EPSG:4326, which would introduce
a datum shift).
"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pyproj
from pyproj import CRS, Transformer

# import ctrlnet only for the formula of a' (independent of the TM series)
import sys
sys.path[:0] = [str(Path(__file__).resolve().parents[1] / "src")]
from ctrlnet.geodesy import get_ellipsoid  # noqa: E402
from ctrlnet.tmcrs import magnified_ellipsoid  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "tests" / "data" / "custom_tm_proj_reference.json"

POINTS = [  # (lat, lon offset from CM)
    (20.0, 0.0), (35.2, 0.8), (45.0, -1.5), (30.5, 2.4), (55.1, 0.25),
]

CASES = [
    {"id": "cgcs_cm113.5", "ell": "CGCS2000", "cm": 113.5, "k0": 1.0, "fe": 500000.0, "fn": 0.0, "h0": 0.0},
    {"id": "iag75_cm108.25_zonefe", "ell": "IAG75", "cm": 108.25, "k0": 1.0, "fe": 36500000.0, "fn": 0.0, "h0": 0.0},
    {"id": "wgs84_utm_like", "ell": "WGS84", "cm": 117.0, "k0": 0.9996, "fe": 500000.0, "fn": 0.0, "h0": 0.0},
    {"id": "krass_cm106_h0_400", "ell": "KRASS", "cm": 106.0, "k0": 1.0, "fe": 500000.0, "fn": 0.0, "h0": 400.0, "lat0": 36.0},
    {"id": "cgcs_cm114.2_h0_80", "ell": "CGCS2000", "cm": 114.2, "k0": 1.0, "fe": 500000.0, "fn": 200000.0, "h0": 80.0, "lat0": 30.5},
    {"id": "grs80_k09995_fn", "ell": "GRS80", "cm": 121.0, "k0": 0.9995, "fe": 250000.0, "fn": -1800000.0, "h0": 0.0},
]


def transformer(ell_name: str, a: float, f: float, cm: float, k0: float, fe: float, fn: float) -> Transformer:
    rf = 1.0 / f
    src = CRS.from_proj4(f"+proj=longlat +a={a:.12f} +rf={rf:.12f} +no_defs")
    dst = CRS.from_proj4(
        f"+proj=tmerc +lat_0=0 +lon_0={cm} +k={k0} +x_0={fe} +y_0={fn} +a={a:.12f} +rf={rf:.12f} +units=m +no_defs"
    )
    return Transformer.from_crs(src, dst, always_xy=True)


def main() -> None:
    cases = []
    for c in CASES:
        ell = get_ellipsoid(c["ell"])
        a, f = ell.a, ell.f
        extra = {}
        if c["h0"]:
            mag, extra = magnified_ellipsoid(ell, c["h0"], c["lat0"])
            a, f = mag.a, mag.f
        fwd = transformer(c["ell"], a, f, c["cm"], c["k0"], c["fe"], c["fn"])
        inv = Transformer.from_crs(fwd.target_crs, fwd.source_crs, always_xy=True)
        points = []
        for lat, dlon in POINTS:
            lon = c["cm"] + dlon
            E, N = fwd.transform(lon, lat)
            lon_b, lat_b = inv.transform(E, N)
            points.append({"lat": lat, "lon": lon, "E": E, "N": N, "lat_back": lat_b, "lon_back": lon_b})
        rec = dict(c, a=ell.a, f=ell.f, a_used=a, f_used=f, points=points)
        rec.update({k: extra[k] for k in ("R", "a_prime") if k in extra})
        cases.append(rec)
    payload = {
        "provenance": {
            "via": f"PROJ {pyproj.__proj_version__} / pyproj {pyproj.__version__}",
            "source_crs": "longlat on the same ellipsoid as the TM (no datum shift)",
            "h0_formula": "a' = a (1 + h0 / R), R = sqrt(M N) at lat0, f unchanged",
            "date": str(date.today()),
        },
        "cases": cases,
    }
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {OUT} ({len(cases)} cases, {sum(len(c['points']) for c in cases)} points)")


if __name__ == "__main__":
    main()
