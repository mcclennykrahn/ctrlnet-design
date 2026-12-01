"""Generate PROJ reference values for ``ctrlnet.reduction`` (run once; pyproj is NOT a ctrlnet dependency).

    python scripts/reduction_proj_reference.py tests/data/reduction/proj_reference.json

For each CRS, seeded random lines (0.3–25 km, mark heights 0–3000 m, instrument/target heights) are
synthesised and every reference quantity is taken from PROJ only:

* ECEF of instrument axis / target (``+proj=geocent`` with the CRS's own ellipsoid) -> slope distance and
  geometric zenith angle (angle from the ellipsoid normal at the instrument);
* ``pyproj.Geod`` inverse -> ellipsoid geodesic length and azimuths;
* the CRS projection (``Transformer`` geographic -> projected) -> grid E/N, grid chord length and chord bearing;
* the tangent grid bearing at each end from projecting a point 1 m along the geodesic -> arc-to-chord
  ``delta = chord bearing - tangent bearing`` (convention-free; no formula involved);
* ``Proj.get_factors`` -> point scale factor and meridian convergence at both ends.
"""
from __future__ import annotations

import json
import math
import random
import sys

import numpy as np
import pyproj
from pyproj import CRS, Geod, Proj, Transformer

CASES = [
    # crs, lat range, lon range
    ("EPSG:32650", (24.0, 42.0), (114.2, 119.8)),    # UTM 50N, WGS 84
    ("EPSG:4547", (21.0, 40.0), (112.6, 115.4)),     # CGCS2000 3-degree CM 114E
    ("EPSG:4527", (25.0, 41.0), (115.6, 118.4)),     # CGCS2000 3-degree zone 39 (zone-prefixed easting)
    ("EPSG:7855", (-39.0, -28.0), (144.1, 149.9)),   # GDA2020 / MGA zone 55 (GRS80)
]


def bearing(de: float, dn: float) -> float:
    return math.degrees(math.atan2(de, dn)) % 360.0


def wrap_arcsec(deg: float) -> float:
    return ((deg + 180.0) % 360.0 - 180.0) * 3600.0


def main(out_path: str) -> None:
    rng = random.Random(20261201)
    cases = []
    for code, (la0, la1), (lo0, lo1) in CASES:
        crs = CRS.from_user_input(code)
        ell = crs.ellipsoid
        a, rf = ell.semi_major_metre, ell.inverse_flattening
        geod = Geod(a=a, rf=rf)
        geog = crs.geodetic_crs
        to_grid = Transformer.from_crs(geog, crs, always_xy=True)
        to_ecef = Transformer.from_crs(CRS.from_proj4(f"+proj=longlat +a={a} +rf={rf} +no_defs"),
                                       CRS.from_proj4(f"+proj=geocent +a={a} +rf={rf} +units=m +no_defs"),
                                       always_xy=True)
        proj = Proj(crs)
        lines = []
        for i in range(12):
            lat1, lon1 = rng.uniform(la0, la1), rng.uniform(lo0, lo1)
            s_target = math.exp(rng.uniform(math.log(300.0), math.log(25000.0)))
            az = rng.uniform(0.0, 360.0)
            lon2, lat2, _ = geod.fwd(lon1, lat1, az, s_target)
            h1, h2 = rng.uniform(0.0, 3000.0), None
            h2 = max(0.0, h1 + rng.uniform(-1.0, 1.0) * min(800.0, 0.15 * s_target))
            hi, ht = round(rng.uniform(1.3, 1.7), 3), round(rng.uniform(1.5, 2.2), 3)
            az12, az21, s = geod.inv(lon1, lat1, lon2, lat2)
            E1, N1 = to_grid.transform(lon1, lat1)
            E2, N2 = to_grid.transform(lon2, lat2)
            p1 = np.array(to_ecef.transform(lon1, lat1, h1 + hi))
            p2 = np.array(to_ecef.transform(lon2, lat2, h2 + ht))
            v = p2 - p1
            S = float(np.linalg.norm(v))
            phi, lam = math.radians(lat1), math.radians(lon1)
            up = np.array([math.cos(phi) * math.cos(lam), math.cos(phi) * math.sin(lam), math.sin(phi)])
            zen = math.degrees(math.acos(float(v @ up) / S))
            chord = math.hypot(E2 - E1, N2 - N1)
            T12, T21 = bearing(E2 - E1, N2 - N1), bearing(E1 - E2, N1 - N2)
            # tangent grid bearing: project a point 1 m along the geodesic from each end
            lo_a, la_a, _ = geod.fwd(lon1, lat1, az12, 1.0)
            Ea, Na = to_grid.transform(lo_a, la_a)
            lo_b, la_b, _ = geod.fwd(lon2, lat2, az21, 1.0)
            Eb, Nb = to_grid.transform(lo_b, la_b)
            t12, t21 = bearing(Ea - E1, Na - N1), bearing(Eb - E2, Nb - N2)
            f1, f2 = proj.get_factors(lon1, lat1), proj.get_factors(lon2, lat2)
            lines.append({
                "id": f"{code}-{i + 1:02d}",
                "p1": {"lat": lat1, "lon": lon1, "h_ell": h1, "E": E1, "N": N1,
                        "k": f1.meridional_scale, "convergence_deg": f1.meridian_convergence},
                "p2": {"lat": lat2, "lon": lon2, "h_ell": h2, "E": E2, "N": N2,
                        "k": f2.meridional_scale, "convergence_deg": f2.meridian_convergence},
                "hi_m": hi, "ht_m": ht,
                "slope_m": S, "zenith_deg": zen,
                "ellipsoid_m": s, "az12_deg": az12 % 360.0, "az21_deg": az21 % 360.0,
                "chord_m": chord, "line_scale": chord / s,
                "chord_bearing12_deg": T12, "chord_bearing21_deg": T21,
                "delta12_arcsec": wrap_arcsec(T12 - t12), "delta21_arcsec": wrap_arcsec(T21 - t21),
            })
        cases.append({"crs": code, "ellipsoid": {"a": a, "rf": rf, "name": ell.name}, "lines": lines})
    doc = {"generator": "scripts/reduction_proj_reference.py",
           "pyproj": pyproj.__version__, "proj": pyproj.proj_version_str, "seed": 20261201,
           "note": "All reference values computed by PROJ/pyproj (Geod, Transformer, get_factors).",
           "cases": cases}
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, ensure_ascii=False, indent=1)
    print(f"wrote {out_path}: {sum(len(c['lines']) for c in cases)} lines, PROJ {pyproj.proj_version_str}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "tests/data/reduction/proj_reference.json")
