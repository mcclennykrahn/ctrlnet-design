"""Synthetic 4 x 4 network with known true variance factors for the variance-component tests.

Points on a 750 m grid (perturbed), P00 fixed in 3-D, P03 and P30 levelling benchmarks.  Observations: every grid
edge and both diagonals as distances, the angles between consecutive neighbours at each station, levelling on
every edge, GNSS baselines on every edge.  The *nominal* sigmas written into the rows are fixed; the noise is drawn
with ``sigma * sqrt(true_factor[group])`` so the prior precision of some groups is deliberately wrong.
"""
from __future__ import annotations

from math import atan2, hypot, pi, sqrt
from typing import Dict, Mapping, Optional, Tuple

import numpy as np

from mixed_fixtures import HYB_CRS

NOMINAL = {"dist_a_m": 0.003, "dist_b_ppm": 1.0, "angle_arcsec": 2.0, "lev_per_km_mm": 1.5, "gnss_h_mm": 3.0,
           "gnss_v_mm": 6.0}
TRUE_FACTORS = {"distance": 4.0, "angle": 0.25, "leveling": 2.25, "gnss3d": 1.0}
SPACING = 750.0
E0, N0 = 501500.0, 3378000.0


def _truth(n: int = 4):
    rng = np.random.default_rng(2026)
    pts = {}
    for i in range(n):
        for j in range(n):
            e = E0 + SPACING * i + rng.uniform(-80, 80)
            nn = N0 + SPACING * j + rng.uniform(-80, 80)
            h = 50.0 + 0.004 * (e - E0) - 0.003 * (nn - N0) + 3.0 * np.sin(0.002 * e) + rng.uniform(-1, 1)
            pts[f"P{i}{j}"] = (float(e), float(nn), float(h))
    return pts


def vce_network(seed: Optional[int], true_factors: Optional[Mapping[str, float]] = None, n: int = 4,
                with_gnss: bool = True, with_leveling: bool = True, only: Optional[Tuple[str, ...]] = None):
    from ctrlnet.gnss import geodetic_to_ecef
    from ctrlnet.tmcrs import tm_inverse, tm_params

    f = dict(TRUE_FACTORS)
    f.update(true_factors or {})
    rng = np.random.default_rng(seed) if seed is not None else None
    T = _truth(n)
    tm = tm_params(HYB_CRS)

    def noise(sig: float, group: str) -> float:
        return float(rng.normal(0.0, sig * sqrt(f[group]))) if rng is not None else 0.0

    def ecef(name: str) -> np.ndarray:
        e, nn, h = T[name]
        lat, lon = tm_inverse(e, nn, tm)
        return np.asarray(geodetic_to_ecef(lat, lon, h), float)

    pts = []
    for name, (e, nn, h) in T.items():
        p = {"name": name, "E": e + (0.0 if name == "P00" else (float(rng.normal(0, 0.4)) if rng is not None else 0.0)),
             "N": nn + (0.0 if name == "P00" else (float(rng.normal(0, 0.4)) if rng is not None else 0.0))}
        p["ecef"] = [float(v) for v in ecef(name)] if name == "P00" else [round(float(v), 0) for v in ecef(name)]
        if name == "P00":
            p["fixed_3d"] = True
        if name in (f"P0{n - 1}", f"P{n - 1}0"):
            p.update(fixed_h=True, H=h)
        pts.append(p)
    names = list(T)
    edges = [(f"P{i}{j}", f"P{i + 1}{j}") for i in range(n - 1) for j in range(n)] + \
            [(f"P{i}{j}", f"P{i}{j + 1}") for i in range(n) for j in range(n - 1)]
    diags = [(f"P{i}{j}", f"P{i + 1}{j + 1}") for i in range(n - 1) for j in range(n - 1)] + \
            [(f"P{i + 1}{j}", f"P{i}{j + 1}") for i in range(n - 1) for j in range(n - 1)]
    rows = []
    keep = (lambda g: True) if only is None else (lambda g: g in only)
    if with_gnss and keep("gnss3d"):
        for a, b in edges:
            d = ecef(b) - ecef(a)
            sh, sv = NOMINAL["gnss_h_mm"] / 1000.0, NOMINAL["gnss_v_mm"] / 1000.0
            cov = [sh * sh, 0.0, 0.0, sh * sh, 0.0, sv * sv]
            rows.append({"id": f"G{a[1:]}_{b[1:]}", "kind": "gnss3d", "from": a, "to": b,
                         "dX": float(d[0]) + noise(sh, "gnss3d"), "dY": float(d[1]) + noise(sh, "gnss3d"),
                         "dZ": float(d[2]) + noise(sv, "gnss3d"), "cov": cov})
    if with_leveling and keep("leveling"):
        for a, b in edges:
            length = hypot(T[b][0] - T[a][0], T[b][1] - T[a][1]) / 1000.0
            sig = NOMINAL["lev_per_km_mm"] * sqrt(length) / 1000.0
            rows.append({"id": f"L{a[1:]}_{b[1:]}", "kind": "leveling", "from": a, "to": b,
                         "value_m": T[b][2] - T[a][2] + noise(sig, "leveling"), "length_km": length,
                         "sigma_per_km_mm": NOMINAL["lev_per_km_mm"]})
    if keep("distance"):
        for a, b in edges + diags:
            dist = hypot(T[b][0] - T[a][0], T[b][1] - T[a][1])
            sig = hypot(NOMINAL["dist_a_m"], NOMINAL["dist_b_ppm"] * 1e-6 * dist)
            rows.append({"id": f"D{a[1:]}_{b[1:]}", "kind": "distance", "from": a, "to": b,
                         "value_m": dist + noise(sig, "distance"), "a_m": NOMINAL["dist_a_m"],
                         "b_ppm": NOMINAL["dist_b_ppm"]})

    def az(a, b):
        return atan2(T[b][0] - T[a][0], T[b][1] - T[a][1]) % (2 * pi)

    if keep("angle"):
        sa = NOMINAL["angle_arcsec"] * pi / 648000.0
        for i in range(n):
            for j in range(n):
                st = f"P{i}{j}"
                nbr = [f"P{i + di}{j + dj}" for di, dj in ((1, 0), (0, 1), (-1, 0), (0, -1))
                       if 0 <= i + di < n and 0 <= j + dj < n]
                nbr.sort(key=lambda q: az(st, q))
                for k in range(len(nbr) - 1):
                    rear, front = nbr[k], nbr[k + 1]
                    val = (az(st, front) - az(st, rear)) % (2 * pi) + noise(sa, "angle")
                    rows.append({"id": f"A{rear[1:]}_{st[1:]}_{front[1:]}", "kind": "angle", "rear": rear,
                                 "station": st, "front": front, "value_rad": val,
                                 "sigma_arcsec": NOMINAL["angle_arcsec"]})
    return pts, rows


def truth_factors() -> Dict[str, float]:
    return dict(TRUE_FACTORS)
