"""Cross-check ctrlnet.epsg_extents against shapely on the *unquantised* EPSG API polygons (validation only; shapely
and the API cache are not project dependencies). Writes ``tests/data/helmert/epsg_extent_check.json``.

    python scripts/epsg_extent_check.py --polygon-cache DIR [--n 4000]
"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np
from shapely.geometry import Point, shape
from shapely.prepared import prep

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from ctrlnet.epsg_extents import _load, extent_polygon  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--polygon-cache", required=True)
    ap.add_argument("--n", type=int, default=4000)
    a = ap.parse_args()
    rng = np.random.default_rng(20261201)
    out = {"per_extent": {}, "n_per_extent": a.n, "seed": 20261201,
           "sampling": "uniform in the polygon's lon/lat range widened by 0.5 degree"}
    tot = mism = 0
    worst_dist_m = 0.0
    for code in sorted(_load()["extents"], key=int):
        geom = shape(json.loads((Path(a.polygon_cache) / f"poly_{code}.json").read_text()))
        pg = prep(geom)
        ours = extent_polygon(int(code))
        lo0, lo1 = ours.lon_range
        la0, la1 = ours.lat_range
        lats = rng.uniform(max(la0 - 0.5, -90), min(la1 + 0.5, 90), a.n)
        lons = rng.uniform(lo0 - 0.5, lo1 + 0.5, a.n)
        bad = []
        n_in = 0
        for la, lo in zip(lats, lons):
            ref = any(pg.contains(Point(x, la)) for x in (lo, lo + 360.0, lo - 360.0))
            got = ours.contains(la, ((lo + 180.0) % 360.0) - 180.0)
            n_in += ref
            if ref != got:
                bad.append(min(geom.boundary.distance(Point(x, la)) for x in (lo, lo + 360.0, lo - 360.0)) * 111320.0)
        tot += a.n
        mism += len(bad)
        worst = max(bad) if bad else 0.0
        worst_dist_m = max(worst_dist_m, worst)
        out["per_extent"][code] = {"name": ours.name, "inside_ref": int(n_in), "mismatches": len(bad),
                                   "max_boundary_distance_m": worst}
        print(code, ours.name, "inside", n_in, "/", a.n, "mismatches", len(bad), "max dist to boundary %.3f m" % worst)
    out.update(total=tot, mismatches=mism, max_boundary_distance_m=worst_dist_m)
    print("total", tot, "mismatches", mism, "max boundary distance (deg*111320) %.3f m" % worst_dist_m)
    (ROOT / "tests" / "data" / "helmert" / "epsg_extent_check.json").write_text(json.dumps(out, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
