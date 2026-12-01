"""Generate PROJ reference values for ``ctrlnet.helmert.Helmert`` (run once; pyproj is NOT a ctrlnet dependency).

    python scripts/helmert_proj_reference.py tests/data/helmert/proj_reference.json

Seeded random parameter sets (typical: t ≤ 300 m, r ≤ 5″, dS ≤ 10 ppm; large: r ≤ 60″, dS ≤ 30 ppm) in both
rotation conventions, with and without ``+exact``, time-dependent sets (+dx…+ds, +t_epoch) and Molodensky–Badekas
(``+proj=molobadekas``); for each, 8 random geocentric points (|h| ≤ 5 km) transformed forward and
inverse by PROJ.  All output values come from PROJ.
"""
from __future__ import annotations

import json
import math
import random
import sys

import pyproj
from pyproj import Transformer


def main(out_path: str) -> None:
    rng = random.Random(20261202)
    cases = []

    def points():
        pts = []
        for _ in range(8):
            lat, lon, h = math.degrees(math.asin(rng.uniform(-1, 1))), rng.uniform(-180, 180), rng.uniform(-100, 5000)
            p, l = math.radians(lat), math.radians(lon)
            a, e2 = 6378137.0, 0.00669437999014
            n = a / math.sqrt(1 - e2 * math.sin(p) ** 2)
            pts.append([(n + h) * math.cos(p) * math.cos(l), (n + h) * math.cos(p) * math.sin(l), (n * (1 - e2) + h) * math.sin(p)])
        return pts

    def run(pipeline, pts, t=None):
        tr = Transformer.from_pipeline(pipeline)
        fwd, inv = [], []
        for x in pts:
            args = tuple(x) + ((t,) if t is not None else ())
            y = tr.transform(*args)[:3]
            fwd.append(list(y))
            inv.append(list(tr.transform(*(tuple(y) + ((t,) if t is not None else ())), direction="INVERSE")[:3]))
        return fwd, inv

    for size, tmax, rmax, smax in (("typical", 300.0, 5.0, 10.0), ("large", 300.0, 60.0, 30.0)):
        for conv in ("position_vector", "coordinate_frame"):
            for k in range(3):
                p = {"tx": rng.uniform(-tmax, tmax), "ty": rng.uniform(-tmax, tmax), "tz": rng.uniform(-tmax, tmax),
                     "rx": rng.uniform(-rmax, rmax), "ry": rng.uniform(-rmax, rmax), "rz": rng.uniform(-rmax, rmax),
                     "ds": rng.uniform(-smax, smax), "convention": conv}
                pts = points()
                base = (f"+proj=helmert +x={p['tx']!r} +y={p['ty']!r} +z={p['tz']!r} +rx={p['rx']!r} +ry={p['ry']!r} "
                        f"+rz={p['rz']!r} +s={p['ds']!r} +convention={conv}")
                for exact in (False, True):
                    pipe = base + (" +exact" if exact else "")
                    fwd, inv = run(pipe, pts)
                    cases.append({"id": f"{size}-{conv}-{k}-{'exact' if exact else 'approx'}", "kind": "helmert",
                                  "params": p, "exact": exact, "pipeline": pipe, "points": pts, "forward": fwd, "inverse": inv})
    for conv in ("position_vector", "coordinate_frame"):
        p = {"tx": -0.08468, "ty": -0.01942, "tz": 0.03201, "rx": -0.0004254, "ry": 0.0022578, "rz": 0.0024015, "ds": 0.00971,
             "convention": conv, "rates": [0.00142, 0.00134, 0.00090, 0.0015461, 0.0011820, 0.0011551, 0.000109], "epoch": 1994.0}
        pts = points()
        r = p["rates"]
        pipe = (f"+proj=helmert +x={p['tx']} +y={p['ty']} +z={p['tz']} +rx={p['rx']} +ry={p['ry']} +rz={p['rz']} "
                f"+s={p['ds']} +dx={r[0]} +dy={r[1]} +dz={r[2]} +drx={r[3]} +dry={r[4]} +drz={r[5]} +ds={r[6]} "
                f"+t_epoch=1994.0 +convention={conv}")
        fwd, inv = run(pipe, pts, t=2013.9)
        cases.append({"id": f"timedep-{conv}", "kind": "helmert", "params": p, "exact": False, "coordinate_epoch": 2013.9,
                      "pipeline": pipe, "points": pts, "forward": fwd, "inverse": inv})
    for k, conv in enumerate(("coordinate_frame", "position_vector")):
        p = {"tx": rng.uniform(-300, 300), "ty": rng.uniform(-300, 300), "tz": rng.uniform(-300, 300),
             "rx": rng.uniform(-6, 6), "ry": rng.uniform(-6, 6), "rz": rng.uniform(-6, 6), "ds": rng.uniform(-10, 10),
             "convention": conv}
        pts = points()
        piv = pts[0]
        p["pivot"] = piv
        pipe = (f"+proj=molobadekas +x={p['tx']!r} +y={p['ty']!r} +z={p['tz']!r} +rx={p['rx']!r} +ry={p['ry']!r} "
                f"+rz={p['rz']!r} +s={p['ds']!r} +px={piv[0]!r} +py={piv[1]!r} +pz={piv[2]!r} +convention={conv}")
        fwd, inv = run(pipe, pts)
        cases.append({"id": f"mb-{conv}", "kind": "molodensky_badekas", "params": p, "exact": False, "pipeline": pipe,
                      "points": pts, "forward": fwd, "inverse": inv})
    # IOGP GN7-2 worked examples run through PROJ (inputs and parameters as published)
    gn = [
        ("gn7_2-1238-position_vector", "+proj=helmert +x=0 +y=0 +z=4.5 +rx=0 +ry=0 +rz=0.554 +s=0.219 +convention=position_vector",
         [3657660.66, 255768.55, 5201382.11], None),
        ("gn7_2-1238-coordinate_frame", "+proj=helmert +x=0 +y=0 +z=4.5 +rx=0 +ry=0 +rz=-0.554 +s=0.219 +convention=coordinate_frame",
         [3657660.66, 255768.55, 5201382.11], None),
        ("gn7_2-1031-translations", "+proj=helmert +x=84.87 +y=96.49 +z=116.95", [3771793.97, 140253.34, 5124304.35], None),
        ("gn7_2-6276-timedep-cf", "+proj=helmert +x=-0.08468 +y=-0.01942 +z=0.03201 +rx=-0.0004254 +ry=0.0022578 +rz=0.0024015 "
         "+s=0.00971 +dx=0.00142 +dy=0.00134 +dz=0.00090 +drx=0.0015461 +dry=0.0011820 +drz=0.0011551 +ds=0.000109 "
         "+t_epoch=1994.0 +convention=coordinate_frame", [-3789470.710, 4841770.404, -1690893.952], 2013.9),
        ("gn7_2-1771-molobadekas-cf", "+proj=molobadekas +x=-270.933 +y=115.599 +z=-360.226 +rx=-5.266 +ry=-1.238 +rz=2.381 "
         "+s=-5.109 +px=2464351.59 +py=-5783466.61 +pz=974809.81 +convention=coordinate_frame",
         [2550408.96, -5749912.26, 1054891.11], None),
    ]
    examples = []
    for ident, pipe, x, t in gn:
        fwd, inv = run(pipe, [x], t=t)
        examples.append({"id": ident, "pipeline": pipe, "input": x, "coordinate_epoch": t, "forward": fwd[0], "inverse": inv[0]})
    # GN7-2 1771 step 2 / step 4 (geographic <-> geocentric) through PROJ
    to_cart = Transformer.from_pipeline("+proj=pipeline +step +proj=unitconvert +xy_in=deg +xy_out=rad +step +proj=cart +ellps=intl")
    from_cart = Transformer.from_pipeline("+proj=pipeline +step +inv +proj=cart +ellps=WGS84 +step +proj=unitconvert +xy_in=rad +xy_out=deg")
    lat_s, lon_s = 9 + 35 / 60 + 0.386 / 3600, -(66 + 4 / 60 + 48.091 / 3600)
    step2 = list(to_cart.transform(lon_s, lat_s, 201.46))
    mb = Transformer.from_pipeline(gn[4][1])
    step3 = list(mb.transform(*step2))
    step4 = list(from_cart.transform(*step3))
    examples.append({"id": "gn7_2-1771-chain", "step2_xyz": step2, "step3_xyz": step3,
                     "step4_lon_lat_h": step4, "input_lat_lon_h": [lat_s, lon_s, 201.46]})
    doc = {"generator": "scripts/helmert_proj_reference.py", "pyproj": pyproj.__version__, "proj": pyproj.proj_version_str,
           "seed": 20261202, "note": "forward/inverse values computed by PROJ", "cases": cases, "gn7_2": examples}
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=1)
    print(f"wrote {out_path}: {len(cases)} cases, PROJ {pyproj.proj_version_str}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "tests/data/helmert/proj_reference.json")
