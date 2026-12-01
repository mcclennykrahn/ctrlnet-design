"""Compare ctrlnet.geoidgrid bilinear interpolation with PROJ (vgridshift) on full grid files.

Needs pyproj (not a project dependency) and ctrlnet importable, e.g.
    PYTHONPATH=src python scripts/geoid_validate_vs_proj.py us_nga_egm96_15.tif tests/data/geoid/egm96_15_downsampled.gtx
"""
import hashlib
import sys
from pathlib import Path

import numpy as np
from pyproj import Transformer, proj_version_str

from ctrlnet.geoidgrid import read_geoid_grid


def proj_values(grid, lats, lons):
    t = Transformer.from_pipeline(
        "+proj=pipeline +step +proj=unitconvert +xy_in=deg +xy_out=rad "
        f"+step +proj=vgridshift +grids={Path(grid).resolve()} +multiplier=1 "
        "+step +proj=unitconvert +xy_in=rad +xy_out=deg")
    return t.transform(lons, lats, np.zeros_like(lats))[2]


def main(files):
    rng = np.random.default_rng(20261201)
    sets = {"global (-85..85, -180..180), 2000": (rng.uniform(-85, 85, 2000), rng.uniform(-180, 180, 2000)),
            "Beijing (39.2..41, 115.2..117), 500": (rng.uniform(39.2, 41.0, 500), rng.uniform(115.2, 117.0, 500))}
    print(f"PROJ {proj_version_str}")
    for f in files:
        g = read_geoid_grid(f)
        print(f"{Path(f).name}  sha256 {hashlib.sha256(Path(f).read_bytes()).hexdigest()[:16]}…  "
              f"{g.nlat}x{g.nlon}, d {g.dlat:.6f}x{g.dlon:.6f} deg, lat {g.lat0:.4f}..{g.lat1:.4f}, lon {g.lon0:.4f}..{g.lon1:.4f}")
        for label, (la, lo) in sets.items():
            ref = proj_values(f, la, lo)
            mine = np.array([g.undulation(a, b) for a, b in zip(la, lo)])
            d = np.abs(mine - ref)
            print(f"  {label}: max |ours - PROJ| = {d.max():.2e} m, rms {np.sqrt((d ** 2).mean()):.2e} m, "
                  f"N range {ref.min():.3f}..{ref.max():.3f} m")


if __name__ == "__main__":
    main(sys.argv[1:])
