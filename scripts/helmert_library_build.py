"""Build ``src/ctrlnet/helmert_library.json`` from the EPSG Dataset and record PROJ reference results.

The parameters come from the EPSG Dataset as shipped in PROJ's ``proj.db`` (table
``helmert_transformation_table``; units converted with ``unit_of_measure.conv_factor``), together with the
source/target CRS, their ellipsoids, the area of use, the accuracy and the dataset version.  Nothing is typed in by
hand.  For every entry, PROJ itself (``urn:ogc:def:coordinateOperation:EPSG::<code>``) transforms a few points in
the area of use; the results go to ``tests/data/helmert/library_proj_reference.json``, which
``tests/test_helmert_library.py`` compares against :mod:`ctrlnet.helmert_library`.

The area-of-use *polygons* are not in proj.db (its ``extent`` table only has bounding boxes). They are fetched from
the EPSG registry API (``https://apps.epsg.org/api/v1/Extent/<code>/polygon``), checked against the proj.db bounding
box, quantised to 1e-5 degree, delta-encoded and zlib-compressed into ``src/ctrlnet/epsg_extent_polygons.json``.

Run with any Python that has pyproj (pyproj is *not* a ctrlnet dependency)::

    python scripts/helmert_library_build.py [--polygon-cache DIR]
"""
import argparse
import base64
import json
import os
import urllib.request
import zlib
import sqlite3
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pyproj
from pyproj import Transformer

ROOT = Path(__file__).resolve().parents[1]
CODES = [1133, 1173, 1305, 15918, 1311, 1626, 1314, 1776, 4833, 1753, 15929, 15865, 8048, 6276, 7790, 8049, 1771,
         15919, 15920, 15921, 15935, 15936]   # + Beijing 1954 to WGS 84 (2)-(6): all EPSG has for Beijing 1954
ARCSEC = 4.84813681109536e-06          # rad
YEAR_S = None                          # filled from unit_of_measure (EPSG:1029 year)
METHOD = {   # EPSG method code -> (model, convention, time_dependent, molodensky_badekas)
    9603: ("3p", None, False, False), 1031: ("3p", None, False, False), 1035: ("3p", None, False, False),
    9606: ("7p", "position_vector", False, False), 1033: ("7p", "position_vector", False, False),
    1037: ("7p", "position_vector", False, False),
    9607: ("7p", "coordinate_frame", False, False), 1032: ("7p", "coordinate_frame", False, False),
    1038: ("7p", "coordinate_frame", False, False),
    1053: ("7p", "position_vector", True, False), 1054: ("7p", "position_vector", True, False),
    1055: ("7p", "position_vector", True, False),
    1056: ("7p", "coordinate_frame", True, False), 1057: ("7p", "coordinate_frame", True, False),
    1058: ("7p", "coordinate_frame", True, False),
    9636: ("7p", "coordinate_frame", False, True), 1034: ("7p", "coordinate_frame", False, True),
    1039: ("7p", "coordinate_frame", False, True), 1063: ("7p", "coordinate_frame", False, True),
    1061: ("7p", "position_vector", False, True), 1062: ("7p", "position_vector", False, True),
}


POLY_Q = 1e-5     # degrees per quantisation step
API = "https://apps.epsg.org/api/v1/Extent/{code}/{what}"


def _fetch(code, what, cache):
    path = Path(cache) / f"{'poly' if what == 'polygon' else 'meta'}_{code}.json" if cache else None
    if path is not None and path.is_file():
        return json.loads(path.read_text(encoding="utf-8"))
    req = urllib.request.Request(API.format(code=code, what=what), headers={"User-Agent": "ctrlnet-build/0.8"})
    with urllib.request.urlopen(req, timeout=120) as r:
        data = r.read()
    if path is not None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return json.loads(data)


def _encode_polygon(geom):
    polys = geom["coordinates"] if geom["type"] == "MultiPolygon" else [geom["coordinates"]]
    if geom["type"] not in ("Polygon", "MultiPolygon"):
        raise ValueError(f"unexpected geometry {geom['type']}")
    ring_counts, ring_lengths, chunks = [], [], []
    for poly in polys:
        ring_counts.append(len(poly))
        for ring in poly:
            q = np.round(np.asarray(ring, dtype=float) * (1.0 / POLY_Q)).astype(np.int64)
            ring_lengths.append(len(q))
            chunks.append(np.diff(q, axis=0, prepend=np.zeros((1, 2), dtype=np.int64)).astype("<i4").tobytes())
    blob = base64.b64encode(zlib.compress(b"".join(chunks), 9)).decode("ascii")
    pts = np.array([pt for poly in polys for ring in poly for pt in ring], dtype=float)
    return {"polygon_ring_counts": ring_counts, "ring_lengths": ring_lengths, "points": int(len(pts)), "data": blob,
            "lon_range": [float(pts[:, 0].min()), float(pts[:, 0].max())],
            "lat_range": [float(pts[:, 1].min()), float(pts[:, 1].max())]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--polygon-cache", help="directory caching the EPSG API responses")
    args = ap.parse_args()
    db = os.path.join(pyproj.datadir.get_data_dir(), "proj.db")
    con = sqlite3.connect(db)
    con.row_factory = sqlite3.Row
    meta = dict(con.execute("select key, value from metadata").fetchall())
    uom = {str(r["code"]): r for r in con.execute("select code, name, type, conv_factor from unit_of_measure where auth_name='EPSG'")}
    year_s = float(uom["1029"]["conv_factor"])

    def conv(value, code, kind, rate=False):
        if value is None:
            return 0.0
        f = float(uom[str(code)]["conv_factor"]) * (year_s if rate else 1.0)
        v = float(value) * f
        return float(f"{({'length': v, 'angle': v / ARCSEC, 'scale': v * 1e6}[kind]):.12g}")   # drop conversion residue

    def crs(code):
        r = con.execute("select g.code, g.name, g.type, g.datum_code, d.name as datum, e.code as ell_code, e.name as ell, "
                        "e.semi_major_axis, e.inv_flattening, e.semi_minor_axis, e.uom_code "
                        "from geodetic_crs g join geodetic_datum d on d.auth_name=g.datum_auth_name and d.code=g.datum_code "
                        "join ellipsoid e on e.auth_name=d.ellipsoid_auth_name and e.code=d.ellipsoid_code "
                        "where g.auth_name='EPSG' and g.code=?", (str(code),)).fetchone()
        if r is None:
            raise SystemExit(f"CRS EPSG:{code} not found / not geodetic")
        a = float(r["semi_major_axis"]) * float(uom[str(r["uom_code"])]["conv_factor"])
        inv_f = r["inv_flattening"]
        if inv_f is None:
            b = float(r["semi_minor_axis"]) * float(uom[str(r["uom_code"])]["conv_factor"])
            inv_f = a / (a - b)
        return {"code": int(r["code"]), "name": r["name"], "type": r["type"], "datum": r["datum"],
                "ellipsoid": {"code": int(r["ell_code"]), "name": r["ell"], "a": a, "inv_f": float(inv_f)}}

    entries, refs = [], []
    for code in CODES:
        r = con.execute("select * from helmert_transformation_table where auth_name='EPSG' and code=?", (str(code),)).fetchone()
        if r is None or r["deprecated"]:
            raise SystemExit(f"EPSG:{code} missing or deprecated in EPSG {meta.get('EPSG.VERSION')}")
        method = con.execute("select name from coordinate_operation_method where auth_name=? and code=?",
                             (r["method_auth_name"], r["method_code"])).fetchone()["name"]
        model, convention, timedep, mb = METHOD[int(r["method_code"])]
        tu = r["translation_uom_code"]
        params = {"tx": conv(r["tx"], tu, "length"), "ty": conv(r["ty"], tu, "length"), "tz": conv(r["tz"], tu, "length")}
        if model == "7p":
            ru, su = r["rotation_uom_code"], r["scale_difference_uom_code"]
            params.update({"rx": conv(r["rx"], ru, "angle"), "ry": conv(r["ry"], ru, "angle"), "rz": conv(r["rz"], ru, "angle"),
                           "ds": conv(r["scale_difference"], su, "scale")})
        else:
            params.update({"rx": 0.0, "ry": 0.0, "rz": 0.0, "ds": 0.0})
        entry = {"code": code, "name": r["name"], "method": method, "method_code": int(r["method_code"]), "model": model,
                 "convention": convention or "position_vector", "parameters": params,
                 "accuracy_m": None if r["accuracy"] is None else float(r["accuracy"]),
                 "operation_version": r["operation_version"],
                 "source_crs": crs(r["source_crs_code"]), "target_crs": crs(r["target_crs_code"])}
        if timedep:
            rt, rr, rs = r["rate_translation_uom_code"], r["rate_rotation_uom_code"], r["rate_scale_difference_uom_code"]
            entry["rates"] = [conv(r["rate_tx"], rt, "length", True), conv(r["rate_ty"], rt, "length", True),
                              conv(r["rate_tz"], rt, "length", True), conv(r["rate_rx"], rr, "angle", True),
                              conv(r["rate_ry"], rr, "angle", True), conv(r["rate_rz"], rr, "angle", True),
                              conv(r["rate_scale_difference"], rs, "scale", True)]
            entry["epoch"] = float(r["epoch"]) * (1.0 if str(r["epoch_uom_code"]) == "1029" else float(uom[str(r["epoch_uom_code"])]["conv_factor"]) / year_s)
        if mb:
            pu = r["pivot_uom_code"]
            entry["pivot"] = [conv(r["px"], pu, "length"), conv(r["py"], pu, "length"), conv(r["pz"], pu, "length")]
        ext = con.execute("select e.code, e.name, e.south_lat, e.north_lat, e.west_lon, e.east_lon from usage u join extent e "
                          "on e.auth_name=u.extent_auth_name and e.code=u.extent_code where u.object_table_name="
                          "'helmert_transformation' and u.object_auth_name='EPSG' and u.object_code=?", (str(code),)).fetchone()
        entry["area_of_use"] = {"extent_code": int(ext["code"]), "name": ext["name"], "south": ext["south_lat"],
                                "north": ext["north_lat"], "west": ext["west_lon"], "east": ext["east_lon"]}
        entries.append(entry)

        # PROJ reference points inside the area-of-use bounding box
        s, n, w, e = ext["south_lat"], ext["north_lat"], ext["west_lon"], ext["east_lon"]
        if e < w:            # area crosses the antimeridian
            e += 360.0
        pts = [(s + (n - s) * fy, ((w + (e - w) * fx + 180.0) % 360.0) - 180.0)
               for fy, fx in ((0.5, 0.5), (0.25, 0.25), (0.25, 0.75), (0.75, 0.25), (0.75, 0.75))]
        t = Transformer.from_pipeline(f"urn:ogc:def:coordinateOperation:EPSG::{code}")
        src_type = entry["source_crs"]["type"]
        case = {"code": code, "proj_definition": t.definition, "source_type": src_type, "points": []}
        if src_type == "geocentric":
            src_ell = entry["source_crs"]["ellipsoid"]
            geod = pyproj.CRS.from_proj4(f"+proj=longlat +a={src_ell['a']!r} +rf={src_ell['inv_f']!r} +no_defs")
            to_cart = Transformer.from_crs(geod, pyproj.CRS.from_proj4(f"+proj=geocent +a={src_ell['a']!r} +rf={src_ell['inv_f']!r} +no_defs"), always_xy=True)
            epoch = 2026.0   # differs from every reference epoch (8049 is the identity at 2020.0)
            for lat, lon in pts:
                x, y, z = to_cart.transform(lon, lat, 100.0)
                out = t.transform(x, y, z, epoch)
                case["points"].append({"xyz": [x, y, z], "epoch": epoch, "xyz_out": list(out[:3])})
        else:
            for lat, lon in pts:
                out = t.transform(lat, lon, 0.0)   # EPSG axis order lat, lon; height passes through (push/pop v_3)
                case["points"].append({"lat": lat, "lon": lon, "h": 0.0, "lat_out": out[0], "lon_out": out[1]})
        refs.append(case)

    # TM CRSs added to ctrlnet.tmcrs for library use (Beijing 1954 3° GK, ED50 UTM): PROJ forward reference
    tm_ref = []
    for tm_code, pts_ll in ((2401, [(30.0, 74.0), (40.0, 76.2)]), (2431, [(25.0, 102.5), (35.0, 101.0)]),
                            (2421, [(45.0, 134.0)]), (23031, [(52.0, 3.0), (43.0, 1.5)]), (23038, [(40.0, 46.0)])):
        tr = Transformer.from_crs("EPSG:4326", f"EPSG:{tm_code}", always_xy=True)
        geog = pyproj.CRS.from_epsg(tm_code).geodetic_crs
        tg = Transformer.from_crs(geog, f"EPSG:{tm_code}", always_xy=True)
        for lat, lon in pts_ll:
            e_, n_ = tg.transform(lon, lat)
            tm_ref.append({"crs": f"EPSG:{tm_code}", "lat": lat, "lon": lon, "E": e_, "N": n_})
        del tr
    provenance = {"source": f"EPSG Dataset {meta.get('EPSG.VERSION')} ({meta.get('EPSG.DATE')})",
                  "via": f"PROJ {meta.get('PROJ.VERSION')} proj.db (pyproj {pyproj.__version__})",
                  "extracted_by": "scripts/helmert_library_build.py", "extracted_on": date.today().isoformat(),
                  "terms": "EPSG Dataset terms of use: https://epsg.org/terms-of-use.html",
                  "units": "translations m, rotations arc-seconds, scale ppm; rates per year; converted from the EPSG units "
                           "with unit_of_measure.conv_factor"}
    # area-of-use polygons (EPSG registry API; proj.db has bounding boxes only)
    extents = {}
    for entry in entries:
        a = entry["area_of_use"]
        code = a["extent_code"]
        if str(code) in extents:
            continue
        meta_e = _fetch(code, "", args.polygon_cache)
        geom = _fetch(code, "polygon", args.polygon_cache)
        api_bbox = [meta_e["BoundingBoxSouthBoundLatitude"], meta_e["BoundingBoxNorthBoundLatitude"],
                    meta_e["BoundingBoxWestBoundLongitude"], meta_e["BoundingBoxEastBoundLongitude"]]
        db_bbox = [a["south"], a["north"], a["west"], a["east"]]
        enc = _encode_polygon(geom)
        extents[str(code)] = {"code": code, "name": meta_e["Name"], "revision_date": meta_e.get("RevisionDate"),
                              "bbox": api_bbox, "bbox_matches_proj_db": api_bbox == db_bbox and meta_e["Name"] == a["name"],
                              **enc}
        if not extents[str(code)]["bbox_matches_proj_db"]:
            print(f"WARNING extent {code}: API bbox/name {api_bbox} {meta_e['Name']!r} != proj.db {db_bbox} {a['name']!r}")
    poly_out = ROOT / "src" / "ctrlnet" / "epsg_extent_polygons.json"
    poly_out.write_text(json.dumps({"provenance": {
        "source": "EPSG registry API, https://apps.epsg.org/api/v1/Extent/<code>/polygon (GeoJSON)",
        "fetched_on": date.today().isoformat(),
        "dataset_cross_check": f"name and bounding box compared with {meta.get('EPSG.VERSION')} proj.db extent table",
        "encoding": f"per ring: int32 little-endian (lon, lat) deltas of round(degree / {POLY_Q:g}); first point absolute; "
                    "all rings concatenated, zlib, base64; polygon_ring_counts / ring_lengths give the structure",
        "quantisation_deg": POLY_Q,
        "terms": "EPSG Dataset terms of use: https://epsg.org/terms-of-use.html"}, "extents": extents}, indent=1) + "\n",
        encoding="utf-8")
    print(f"{len(extents)} extent polygons -> {poly_out.relative_to(ROOT)} ({poly_out.stat().st_size} bytes)")
    out = ROOT / "src" / "ctrlnet" / "helmert_library.json"
    out.write_text(json.dumps({"provenance": provenance, "transformations": entries}, indent=1, ensure_ascii=False) + "\n",
                   encoding="utf-8")
    ref = ROOT / "tests" / "data" / "helmert" / "library_proj_reference.json"
    ref.write_text(json.dumps({"provenance": provenance, "cases": refs, "tm_reference": tm_ref}, indent=1) + "\n",
                   encoding="utf-8")
    print(f"{len(entries)} transformations -> {out.relative_to(ROOT)}; PROJ reference -> {ref.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
