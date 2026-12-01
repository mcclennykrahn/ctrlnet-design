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
