"""PROJ reference values for ctrlnet.gridshift (run with a Python that has pyproj; not a project dependency).

For every test grid: random interior points, exact corners, exact nodes and edge midpoints of every (sub-)grid,
points just inside / just outside each sub-grid edge (sub-grid selection), and points off the grid. Each is run
through PROJ ``+proj=hgridshift +grids=<file>`` forward and inverse. The output goes to
``tests/data/gridshift/proj_reference.json``.

    /path/to/venv-with-pyproj/bin/python scripts/gridshift_proj_reference.py [--extra-dir DIR]

``--extra-dir`` adds grids that are too large to commit (e.g. ca_nrc_ntv2_0.tif from cdn.proj.org) to a separate
file, ``proj_reference_extra.json``.
"""
import argparse
import hashlib
import json
import math
import sys
from pathlib import Path

import numpy as np
import pyproj
from pyproj import Transformer

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from ctrlnet.gridshift import DEG, read_grid  # noqa: E402

DATA = ROOT / "tests" / "data" / "gridshift"
COMMITTED = ["ntv2_0_downsampled.gsb", "BETA2007.gsb", "ntf_r93.gsb", "test_hgrid_little_endian.gsb",
             "test_hgrid_big_endian.gsb", "de_adv_BETA2007.tif", "fr_ign_ntf_r93.tif", "test_hgrid.tif",
             "test_hgrid_with_subgrid.tif", "test_hgrid_with_subgrid_no_grid_name.tif",
             "test_hgrid_with_two_level_of_subgrids_no_grid_name.tif", "test_hgrid_tiled.tif", "test_hgrid_tiled_separate.tif",
             "test_hgrid_separate.tif", "test_hgrid_strip.tif", "test_hgrid_positive_west.tif",
             "test_hgrid_lon_shift_first.tif", "test_hgrid_degree.tif", "test_hgrid_radian.tif",
             "test_hgrid_with_overview.tif", "test_hgrid_extra_ifd_with_other_info.tif"]


def points_for(path: Path, rng: np.random.Generator):
    gs = read_grid(path)
    pts = []
    subs = gs.subgrids()
    for g, depth in subs:
        s, n, w, e = g.south / DEG, g.north / DEG, g.west / DEG, g.east / DEG
        dy, dx = g.res_y / DEG, g.res_x / DEG
        k = 12 if depth == 0 else 8
        for _ in range(k):
            pts.append((float(rng.uniform(s, n)), float(rng.uniform(w, e)), f"{g.name}:interior"))
        for la, lo in ((s, w), (s, e), (n, w), (n, e)):
            pts.append((la, lo, f"{g.name}:corner"))
        # exact interior node and edge midpoints
        pts.append((s + dy * (g.height // 2), w + dx * (g.width // 2), f"{g.name}:node"))
        pts.append(((s + n) / 2, w, f"{g.name}:edge_w"))
        pts.append(((s + n) / 2, e, f"{g.name}:edge_e"))
        pts.append((s, (w + e) / 2, f"{g.name}:edge_s"))
        pts.append((n, (w + e) / 2, f"{g.name}:edge_n"))
        # just inside / just outside the edges (1e-6 of a cell and 1e-3 of a cell)
        for frac in (1e-6, 1e-3):
            for sign, tag in ((1, "in"), (-1, "out")):
                pts.append(((s + n) / 2, w + sign * frac * dx, f"{g.name}:w_{tag}_{frac:g}"))
                pts.append(((s + n) / 2, e - sign * frac * dx, f"{g.name}:e_{tag}_{frac:g}"))
                pts.append((s + sign * frac * dy, (w + e) / 2, f"{g.name}:s_{tag}_{frac:g}"))
                pts.append((n - sign * frac * dy, (w + e) / 2, f"{g.name}:n_{tag}_{frac:g}"))
    d = gs.describe()
    pts.append((d["lat_max"] + 1.0, d["lon_max"] + 1.0, "outside"))
    pts.append((d["lat_min"] - 0.5, (d["lon_min"] + d["lon_max"]) / 2, "outside"))
    return pts


def run(path: Path, pts):
    pipe = (f"+proj=pipeline +step +proj=unitconvert +xy_in=deg +xy_out=rad +step +proj=hgridshift +grids={path} "
            f"+step +proj=unitconvert +xy_in=rad +xy_out=deg")
    t = Transformer.from_pipeline(pipe)
    out = []
    for lat, lon, tag in pts:
        row = {"lat": lat, "lon": lon, "tag": tag}
        for direction, key in (("FORWARD", "fwd"), ("INVERSE", "inv")):
            try:
                x, y = t.transform(lon, lat, direction=direction, errcheck=True)
                row[key] = [y, x] if math.isfinite(x) and math.isfinite(y) else None
            except pyproj.exceptions.ProjError:
                row[key] = None
        out.append(row)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--extra-dir")
    args = ap.parse_args()
    pyproj.network.set_network_enabled(False)
    rng = np.random.default_rng(20261201)
    meta = {"proj": pyproj.proj_version_str, "pyproj": pyproj.__version__,
            "pipeline": "unitconvert deg->rad | hgridshift +grids=<file> | unitconvert rad->deg", "seed": 20261201}
    cases = []
    for name in COMMITTED:
        p = DATA / name
        cases.append({"file": name, "sha256": hashlib.sha256(p.read_bytes()).hexdigest(), "points": run(p, points_for(p, rng))})
    # TM CRSs added to ctrlnet.tmcrs for grid-shift projects: PROJ forward on each CRS's own geographic CRS
    tm_ref = []
    for crs, lat, lon in (("EPSG:31466", 50.5, 6.4), ("EPSG:31467", 52.0, 9.3), ("EPSG:31468", 48.2, 11.6),
                          ("EPSG:31469", 53.1, 14.9), ("EPSG:25832", 50.0, 8.4), ("EPSG:25833", 52.5, 13.4),
                          ("EPSG:25831", 48.8, 2.3), ("EPSG:26717", 44.0, -80.5), ("EPSG:26711", 51.1, -115.6),
                          ("EPSG:26917", 44.0, -80.5), ("EPSG:26911", 51.1, -115.6)):
        tg = Transformer.from_crs(pyproj.CRS(crs).geodetic_crs, crs, always_xy=True)
        e_, n_ = tg.transform(lon, lat)
        tm_ref.append({"crs": crs, "lat": lat, "lon": lon, "E": e_, "N": n_})
    (DATA / "tm_reference.json").write_text(json.dumps({"meta": meta, "points": tm_ref}, indent=1), encoding="utf-8")
    (DATA / "proj_reference.json").write_text(json.dumps({"meta": meta, "cases": cases}, indent=0), encoding="utf-8")
    print(len(cases), "grids,", sum(len(c["points"]) for c in cases), "points ->", DATA / "proj_reference.json")
    if args.extra_dir:
        extra = []
        for p in sorted(Path(args.extra_dir).glob("ca_nrc_ntv2_0.tif")):
            extra.append({"file": p.name, "sha256": hashlib.sha256(p.read_bytes()).hexdigest(), "points": run(p, points_for(p, rng))})
        (DATA / "proj_reference_extra.json").write_text(json.dumps({"meta": meta, "cases": extra}, indent=0), encoding="utf-8")
        print(len(extra), "extra grids,", sum(len(c["points"]) for c in extra), "points")


if __name__ == "__main__":
    main()
