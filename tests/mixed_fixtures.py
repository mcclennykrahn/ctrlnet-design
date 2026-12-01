"""Project builders for levelling / 3-D GNSS / mixed store tests and the browser e2e.

* ``gnss`` – Ghilani & Wolf §17.8 GPS network (ECEF points, two fixed 3-D stations, CRS LOCAL:
  E/N are derived as local ENU by ``create_project``).  Unknown points carry the book's adjusted
  ECEF rounded to 1 m as approximate coordinates.
* ``leveling`` – Ghilani & Wolf Example 12.1; the book has no plan positions, so E/N are a
  1 km square layout for the map only (they do not enter the adjustment).
* ``mixed`` – a *composite test fixture*: the planar Example 16.2 network (Q, R, S, T) plus the
  Example 12.1 levelling relabelled A→Q, B→R, C→S, D→T.  The two books' data are unrelated;
  because planar and levelling parts are adjusted separately each part must reproduce its book.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Tuple

ROOT = Path(__file__).resolve().parents[1]
REF = ROOT / "data" / "reference"
US_FT = 1200.0 / 3937.0
RELABEL = {"A": "Q", "B": "R", "C": "S", "D": "T"}


def _load(name: str) -> dict:
    return json.loads((REF / name).read_text(encoding="utf-8"))


def gnss_files() -> Tuple[str, str]:
    g = _load("ghilani_section_17_8_gps.json")
    ex = g["expected"]["XYZ"]
    pts = ["name,ecef_x,ecef_y,ecef_z,fixed_3d"]
    for p in g["points"]:
        if p.get("fixed"):
            pts.append(f"{p['name']},{p['X']!r},{p['Y']!r},{p['Z']!r},1")
        else:
            x, y, z = (round(v) for v in ex[p["name"]])
            pts.append(f"{p['name']},{x},{y},{z},0")
    obs = ["id,type,from,to,dx,dy,dz,sxx,sxy,sxz,syy,syz,szz"]
    for b in g["baselines"]:
        obs.append(",".join([b["id"], "gnss3d", b["from"], b["to"], repr(b["dX"]), repr(b["dY"]), repr(b["dZ"])]
                            + [repr(c) for c in b["cov"]]))
    return "\n".join(pts) + "\n", "\n".join(obs) + "\n"


def leveling_files() -> Tuple[str, str]:
    lev = _load("ghilani_example_12_1.json")
    layout = {"A": (0, 0, 437.596, 1), "B": (1000, 0, 448, 0), "C": (1000, 1000, 453, 0), "D": (0, 1000, 445, 0)}
    pts = ["name,E,N,H,fixed_h"] + [f"{n},{e},{nn},{h},{f}" for n, (e, nn, h, f) in layout.items()]
    obs = ["id,type,from,to,value,sigma_mm"]
    obs += [f"{o['id']},leveling,{o['from']},{o['to']},{o['dh']},{o['sigma_mm']}" for o in lev["observations"]]
    return "\n".join(pts) + "\n", "\n".join(obs) + "\n"


def mixed_files() -> Tuple[str, str]:
    """Points and observations in US survey feet (planar) / metres (levelling dh)."""
    ref = _load("ghilani_example_16_2.json")
    lev = _load("ghilani_example_12_1.json")
    h_approx = {"Q": 437.596, "R": 448.0, "S": 453.0, "T": 445.0}
    pts = ["name,E,N,H,fixed,fixed_h"]
    for k, v in ref["control"].items():
        pts.append(f"{k},{v[0]},{v[1]},{h_approx[k] / US_FT!r},1,{int(k == 'Q')}")
    for k, v in ref["approximate"].items():
        pts.append(f"{k},{v[0]},{v[1]},{h_approx[k] / US_FT!r},0,0")
    rows = ["id,type,from,to,backsight,value,unit,sigma,a_mm,b_ppm"]
    rows += [f"{i},distance,{f},{t},,{v},usft,,{s * US_FT * 1000:.6f},0" for i, f, t, v, s in ref["distances"]]
    rows += [f"{i},angle,{st},{fo},{b},{v},dms,{s},," for i, b, st, fo, v, s in ref["angles"]]
    rows += [f"{i},azimuth,{f},{t},,{v},dms,{s},," for i, f, t, v, s in ref["azimuths"]]
    rows += [f"L{o['id']},leveling,{RELABEL[o['from']]},{RELABEL[o['to']]},,{o['dh']},m,,{o['sigma_mm']},"
             for o in lev["observations"]]
    return "\n".join(pts) + "\n", "\n".join(rows) + "\n"


def build(kind: str, db: Path, *, overwrite: bool = True) -> dict:
    from ctrlnet.fieldio import create_project
    if kind == "gnss":
        p, o = gnss_files()
        return create_project(db, p, observations_text=o, name="Ghilani 17.8 GNSS", crs="LOCAL", overwrite=overwrite)
    if kind == "leveling":
        p, o = leveling_files()
        return create_project(db, p, observations_text=o, name="Ghilani 12.1 水准", crs="LOCAL", overwrite=overwrite)
    if kind == "mixed":
        p, o = mixed_files()
        return create_project(db, p, observations_text=o, name="16.2 平面 + 12.1 水准（组合测试）", crs="local",
                              unit="usft", overwrite=overwrite)
    raise ValueError(kind)


# --- synthetic coupled network for the hybrid adjustment ----------------------------------------
# Six stations in UTM 50N (EPSG:32650) around 30.5 N / 117.0 E with a height-anomaly plane
# zeta = -8.000 m + 0.020 m/km * dE - 0.015 m/km * dN.  Everything below is SYNTHETIC: observations
# are computed from this truth (grid distances / angles, levelled dh, ECEF baselines), optionally with
# seeded Gaussian noise at the stated sigmas and one blunder.
HYB_CRS = "EPSG:32650"
HYB_TRUTH = {  # name: (E, N, H)
    "P1": (500000.0, 3375000.0, 52.310), "P2": (503800.0, 3376200.0, 61.775),
    "P3": (502100.0, 3379300.0, 48.902), "P4": (498300.0, 3378600.0, 70.441),
    "P5": (505200.0, 3379900.0, 55.018), "P6": (500900.0, 3381800.0, 66.630),
}
HYB_ZETA = (-8.0, 0.020, -0.015)  # zeta0 [m], slope E, slope N [m/km]
HYB_SIG = {"dist_a_m": 0.003, "dist_b_ppm": 1.0, "angle_arcsec": 2.0, "lev_per_km_mm": 1.5,
           "gnss_h_mm": 3.0, "gnss_v_mm": 6.0}


def hyb_zeta(e: float, n: float) -> float:
    import numpy as np
    pts = list(HYB_TRUTH.values())
    e0, n0 = float(np.mean([p[0] for p in pts])), float(np.mean([p[1] for p in pts]))
    return HYB_ZETA[0] + HYB_ZETA[1] * (e - e0) / 1000.0 + HYB_ZETA[2] * (n - n0) / 1000.0


def hyb_ecef(name: str, zeta_fn=None):
    from ctrlnet.gnss import geodetic_to_ecef
    from ctrlnet.tmcrs import tm_inverse, tm_params
    e, n, h_n = HYB_TRUTH[name]
    lat, lon = tm_inverse(e, n, tm_params(HYB_CRS))
    return geodetic_to_ecef(lat, lon, h_n + (zeta_fn or hyb_zeta)(e, n))


def hyb_geoid_grid(offset: float = 0.0):
    """Synthetic 1'-grid over the hybrid network (not a plane: 4 mm/km² curvature + a ripple), as GeoidGrid.
    ``offset`` is added to the stored values (for zeta='grid_offset')."""
    import numpy as np
    from ctrlnet.geoidgrid import GeoidGrid
    from ctrlnet.tmcrs import tm_inverse, tm_params
    tm = tm_params(HYB_CRS)
    lat_c, lon_c = tm_inverse(501900.0, 3378400.0, tm)
    d = 1.0 / 60.0
    lat0, lon0 = round(lat_c / d) * d - 6 * d, round(lon_c / d) * d - 6 * d
    lats, lons = lat0 + d * np.arange(13), lon0 + d * np.arange(13)
    y, x = np.meshgrid((lats - lat_c) * 111.0, (lons - lon_c) * 96.0, indexing="ij")  # km
    vals = -8.0 + 0.02 * x - 0.015 * y + 0.004 * (x * x + 0.5 * y * y) + 0.01 * np.sin(x) * np.cos(0.7 * y)
    return GeoidGrid(float(lat0), float(lon0), d, d, vals + offset, name="synthetic_hyb_grid", source_format="test")


def hyb_plane_grid():
    """1'-grid whose nodes carry the plane :func:`hyb_zeta` (via TM forward), i.e. the true zeta of the default
    synthetic network as a grid file (for the browser e2e of zeta='grid')."""
    import numpy as np
    from ctrlnet.tmcrs import tm_forward, tm_params
    g, tm = hyb_geoid_grid(), tm_params(HYB_CRS)
    vals = np.array([[hyb_zeta(*tm_forward(g.lat0 + i * g.dlat, g.lon0 + j * g.dlon, tm)) for j in range(g.nlon)]
                     for i in range(g.nlat)])
    g.values, g.name = vals, "synthetic_plane_grid"
    return g


def hyb_grid_zeta_fn(grid=None):
    """zeta(E, N) = bilinear value of :func:`hyb_geoid_grid` (truth for the grid models)."""
    from ctrlnet.tmcrs import tm_inverse, tm_params
    g, tm = grid or hyb_geoid_grid(), tm_params(HYB_CRS)
    return lambda e, n: g.undulation(*tm_inverse(e, n, tm))


def hybrid_synthetic(seed=None, blunder=None, zeta_fn=None):
    """Points and observation rows (adjust_hybrid format) of the synthetic network.

    P1 fixed in 3-D; P2, P3 levelling benchmarks (fixed_h); P4..P6 free.  GNSS: P1-P2, P1-P3, P2-P5,
    P3-P4, P4-P5, P3-P5, P2-P3; levelling loop P2-P3-P4-P6-P5-P2 + P3-P5; grid distances P4-P6,
    P6-P5, P3-P6, P1-P4; angles at P6 and P4.  ``blunder``: (obs id, offset in the obs unit, m or rad).
    ``zeta_fn(E, N)``: true height anomaly (default: the plane :func:`hyb_zeta`).
    """
    import numpy as np
    from math import atan2, hypot, pi, sqrt
    rng = np.random.default_rng(seed) if seed is not None else None
    T = HYB_TRUTH
    s = HYB_SIG

    def noise(sigma):
        return float(rng.normal(0.0, sigma)) if rng is not None else 0.0

    pts = []
    for name, (e, n, h_n) in T.items():
        p = {"name": name, "E": e + (0 if name == "P1" else noise(0.5)), "N": n + (0 if name == "P1" else noise(0.5))}
        if name == "P1":
            p.update(fixed_3d=True, ecef=[float(v) for v in hyb_ecef(name, zeta_fn)])
        if name in ("P2", "P3"):
            p.update(fixed_h=True, H=h_n)
        if name in ("P2", "P3", "P4", "P5"):
            approx = hyb_ecef(name, zeta_fn)
            p.setdefault("ecef", [round(float(v), 0) for v in approx])  # 1 m approximations
        pts.append(p)
    rows = []
    for a, b in [("P1", "P2"), ("P1", "P3"), ("P2", "P5"), ("P3", "P4"), ("P4", "P5"), ("P3", "P5"), ("P2", "P3")]:
        d = hyb_ecef(b, zeta_fn) - hyb_ecef(a, zeta_fn)
        sh, sv = s["gnss_h_mm"] / 1000.0, s["gnss_v_mm"] / 1000.0
        cov = [sh * sh, 0.0, 0.0, sh * sh, 0.0, sv * sv]  # diagonal in XYZ (simple synthetic model)
        sig = [sh, sh, sv]
        rows.append({"id": f"G{a[1]}{b[1]}", "kind": "gnss3d", "from": a, "to": b,
                     "dX": float(d[0]) + noise(sig[0]), "dY": float(d[1]) + noise(sig[1]),
                     "dZ": float(d[2]) + noise(sig[2]), "cov": cov})
    for a, b in [("P2", "P3"), ("P3", "P4"), ("P4", "P6"), ("P6", "P5"), ("P5", "P2"), ("P3", "P5")]:
        length = hypot(T[b][0] - T[a][0], T[b][1] - T[a][1]) / 1000.0
        sig = s["lev_per_km_mm"] * sqrt(length) / 1000.0
        rows.append({"id": f"L{a[1]}{b[1]}", "kind": "leveling", "from": a, "to": b,
                     "value_m": T[b][2] - T[a][2] + noise(sig), "length_km": length,
                     "sigma_per_km_mm": s["lev_per_km_mm"]})
    for a, b in [("P4", "P6"), ("P6", "P5"), ("P3", "P6"), ("P1", "P4")]:
        dist = hypot(T[b][0] - T[a][0], T[b][1] - T[a][1])
        sig = hypot(s["dist_a_m"], s["dist_b_ppm"] * 1e-6 * dist)
        rows.append({"id": f"D{a[1]}{b[1]}", "kind": "distance", "from": a, "to": b, "value_m": dist + noise(sig),
                     "a_m": s["dist_a_m"], "b_ppm": s["dist_b_ppm"]})

    def az(a, b):
        return atan2(T[b][0] - T[a][0], T[b][1] - T[a][1]) % (2 * pi)

    sa = s["angle_arcsec"] * pi / 648000.0
    for rear, st, front in [("P4", "P6", "P5"), ("P3", "P6", "P4"), ("P1", "P4", "P6"), ("P6", "P4", "P3")]:
        val = (az(st, front) - az(st, rear)) % (2 * pi) + noise(sa)
        rows.append({"id": f"A{rear[1]}{st[1]}{front[1]}", "kind": "angle", "rear": rear, "station": st,
                     "front": front, "value_rad": val, "sigma_arcsec": s["angle_arcsec"]})
    if blunder:
        rid, off = blunder
        r = next(r for r in rows if r["id"] == rid)
        key = {"leveling": "value_m", "distance": "value_m", "angle": "value_rad", "gnss3d": "dZ"}[r["kind"]]
        r[key] += off
    return pts, rows


def hybrid_files(seed=7, blunder=None, zeta_fn=None):
    """Points CSV + observations JSON of :func:`hybrid_synthetic` for ``create_project`` (CRS EPSG:32650)."""
    import json as _json
    pts, rows = hybrid_synthetic(seed=seed, blunder=blunder, zeta_fn=zeta_fn)
    lines = ["name,E,N,H,fixed_h,ecef_x,ecef_y,ecef_z,fixed_3d"]
    for p in pts:
        ecef = p.get("ecef") or ["", "", ""]
        lines.append(",".join(str(v) for v in [p["name"], repr(p["E"]), repr(p["N"]), p.get("H", ""),
                                                int(bool(p.get("fixed_h"))), *ecef, int(bool(p.get("fixed_3d")))]))
    return "\n".join(lines) + "\n", _json.dumps({"observations": rows})


def build_hybrid(db, seed=7, blunder=None, overwrite=True, zeta_fn=None):
    from ctrlnet.fieldio import create_project
    p, o = hybrid_files(seed=seed, blunder=blunder, zeta_fn=zeta_fn)
    return create_project(db, p, observations_text=o, observations_format="json",
                          name="联合平差合成网（UTM 50N，合成数据）", crs=HYB_CRS, overwrite=overwrite)
