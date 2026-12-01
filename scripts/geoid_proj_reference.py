"""Regenerate tests/data/geoid/proj_reference.json: undulations computed by PROJ (vgridshift, bilinear).

Not a project dependency: run with any Python that has pyproj, e.g.
    python scripts/geoid_proj_reference.py /path/to/us_nga_egm96_15.tif
us_nga_egm96_15.tif: https://cdn.proj.org/us_nga_egm96_15.tif (sha256 recorded in the JSON).
"""
import hashlib
import json
import sys
from pathlib import Path

import numpy as np
from pyproj import Transformer, proj_version_str

HERE = Path(__file__).resolve().parent.parent / "tests" / "data" / "geoid"


def proj_values(grid, lats, lons):
    t = Transformer.from_pipeline(
        "+proj=pipeline +step +proj=unitconvert +xy_in=deg +xy_out=rad "
        f"+step +proj=vgridshift +grids={grid} +multiplier=1 "
        "+step +proj=unitconvert +xy_in=rad +xy_out=deg")
    return t.transform(lons, lats, np.zeros_like(lats))[2]


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def main(official_tif):
    rng = np.random.default_rng(20261201)
    sets = {}
    glat, glon = rng.uniform(-85, 85, 200), rng.uniform(-180, 180, 200)
    blat, blon = rng.uniform(39.0, 41.25, 200), rng.uniform(115.0, 117.5, 200)
    cases = [("egm96_15_downsampled.gtx", str(HERE / "egm96_15_downsampled.gtx"), glat, glon),
             ("us_nga_egm96_15.tif", official_tif, blat, blon),
             ("egm96_15_beijing_crop.gtx", str(HERE / "egm96_15_beijing_crop.gtx"), blat, blon)]
    for name, path, la, lo in cases:
        sets[name] = {"sha256": sha(path), "lat": la.round(6).tolist(), "lon": lo.round(6).tolist()}
        sets[name]["N"] = proj_values(path, np.array(sets[name]["lat"]), np.array(sets[name]["lon"])).tolist()
    out = {"generator": "scripts/geoid_proj_reference.py", "proj": proj_version_str,
           "method": "PROJ vgridshift +multiplier=1 at h=0 (bilinear)", "sets": sets}
    (HERE / "proj_reference.json").write_text(json.dumps(out, indent=1))
    print(proj_version_str, {k: len(v["N"]) for k, v in sets.items()})


if __name__ == "__main__":
    main(sys.argv[1])
