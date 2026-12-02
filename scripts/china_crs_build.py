"""Build ``src/ctrlnet/china_crs.json`` (Chinese coordinate systems) and PROJ reference results from proj.db.

Everything is read from the EPSG Dataset shipped in PROJ's ``proj.db`` (not typed in by hand): the projected CRS of
CGCS2000 (EPSG:4491-4554), Xian 1980 (2327-2390), Beijing 1954 (2401-2442, 21413-21423, 21453-21463) with their
Transverse Mercator parameters, the base geographic CRS (CGCS2000 4490/4480, Xian 1980 4610, Beijing 1954 4214,
New Beijing 4555), datum and ellipsoid, area of use, and *every coordinate operation EPSG lists for these datums*
(which is the evidence for "EPSG has no public parameters for X → Y").  PROJ itself then projects test points
(forward and inverse) into ``tests/data/china_crs_proj_reference.json``.

Run with any Python that has pyproj (pyproj is *not* a ctrlnet dependency)::

    python scripts/china_crs_build.py
"""
import json
import os
import sqlite3
from datetime import date
from pathlib import Path

import pyproj
from pyproj import Transformer

ROOT = Path(__file__).resolve().parents[1]
PROJECTED = list(range(4491, 4555)) + list(range(2327, 2391)) + list(range(2401, 2443)) \
    + list(range(21413, 21424)) + list(range(21453, 21464))
GEOGRAPHIC = [4490, 4480, 4479, 4610, 4214, 4555]
PARAM = {8801: "lat_0", 8802: "lon_0", 8805: "k_0", 8806: "fe", 8807: "fn"}


def main():
    db = os.path.join(pyproj.datadir.get_data_dir(), "proj.db")
    con = sqlite3.connect(db)
    con.row_factory = sqlite3.Row
    meta = dict(con.execute("select key, value from metadata").fetchall())
    uom = {str(r["code"]): float(r["conv_factor"]) for r in con.execute("select code, conv_factor from unit_of_measure where auth_name='EPSG' and conv_factor is not null")}

    def ellipsoid(code):
        r = con.execute("select * from ellipsoid where auth_name='EPSG' and code=?", (str(code),)).fetchone()
        a = float(r["semi_major_axis"]) * uom[str(r["uom_code"])]
        inv_f = r["inv_flattening"]
        if inv_f is None:
            b = float(r["semi_minor_axis"]) * uom[str(r["uom_code"])]
            inv_f = a / (a - b)
        return {"code": int(r["code"]), "name": r["name"], "a": a, "inv_f": float(inv_f)}

    def area(table, code):
        r = con.execute("select e.code, e.name, e.south_lat, e.north_lat, e.west_lon, e.east_lon from usage u "
                        "join extent e on e.auth_name=u.extent_auth_name and e.code=u.extent_code "
                        "where u.object_table_name=? and u.object_auth_name='EPSG' and u.object_code=?", (table, str(code))).fetchone()
        return None if r is None else {"extent_code": int(r["code"]), "name": r["name"],
                                       "bbox": [r["south_lat"], r["west_lon"], r["north_lat"], r["east_lon"]]}

    geo = {}
    for code in GEOGRAPHIC:
        r = con.execute("select g.code, g.name, g.type, g.datum_code, d.name as datum, d.ellipsoid_code, g.deprecated "
                        "from geodetic_crs g join geodetic_datum d on d.auth_name=g.datum_auth_name and d.code=g.datum_code "
                        "where g.auth_name='EPSG' and g.code=?", (str(code),)).fetchone()
        geo[code] = {"code": code, "name": r["name"], "type": r["type"], "datum": r["datum"], "datum_code": int(r["datum_code"]),
                     "ellipsoid": ellipsoid(r["ellipsoid_code"]), "deprecated": bool(r["deprecated"]),
                     "area_of_use": area("geodetic_crs", code)}
    projected = []
    for code in PROJECTED:
        r = con.execute("select * from projected_crs where auth_name='EPSG' and code=?", (str(code),)).fetchone()
        conv = con.execute("select * from conversion_table where auth_name=? and code=?", (r["conversion_auth_name"], r["conversion_code"])).fetchone()
        if int(conv["method_code"]) != 9807:
            raise SystemExit(f"EPSG:{code}: method {conv['method_name']} is not Transverse Mercator")
        p = {}
        for i in range(1, 8):
            pc = conv[f"param{i}_code"]
            if pc in PARAM:
                p[PARAM[pc]] = float(conv[f"param{i}_value"]) * uom[str(conv[f"param{i}_uom_code"])]
        base = int(r["geodetic_crs_code"])
        if base not in geo:
            raise SystemExit(f"EPSG:{code}: base CRS {base} not in GEOGRAPHIC")
        # lon_0 / lat_0 come in degrees after conv_factor (radians) → degrees
        import math
        cm, lat0 = math.degrees(p["lon_0"]), math.degrees(p["lat_0"])
        projected.append({"code": code, "name": r["name"], "base_crs": base, "datum": geo[base]["datum"],
                          "ellipsoid": geo[base]["ellipsoid"]["name"], "cm": round(cm, 9), "lat_0": round(lat0, 9),
                          "k0": p["k_0"], "fe": p["fe"], "fn": p["fn"], "deprecated": bool(r["deprecated"]),
                          "area_of_use": area("projected_crs", code)})
    # every operation EPSG lists for the Chinese datums (CGCS2000, Xian 1980, Beijing 1954, New Beijing)
    codes = [str(c) for c in GEOGRAPHIC]
    ph = ",".join("?" * len(codes))
    ops = []
    for r in con.execute(f"select table_name, code, name, method_name, source_crs_code, target_crs_code, accuracy, deprecated "
                         f"from coordinate_operation_view where auth_name='EPSG' and (source_crs_code in ({ph}) or target_crs_code in ({ph})) "
                         "order by table_name, cast(code as int)", codes + codes):
        ops.append({"code": int(r["code"]), "name": r["name"], "method": r["method_name"], "source": int(r["source_crs_code"]),
                    "target": int(r["target_crs_code"]), "accuracy_m": r["accuracy"], "deprecated": bool(r["deprecated"]),
                    "table": r["table_name"]})
    out = {"provenance": {"source": f"EPSG Dataset {meta['EPSG.VERSION']} ({meta['EPSG.DATE']})",
                          "via": f"PROJ {pyproj.proj_version_str} proj.db (pyproj {pyproj.__version__})",
                          "extracted_by": "scripts/china_crs_build.py", "extracted_on": date.today().isoformat(),
                          "terms": "EPSG Dataset terms of use: https://epsg.org/terms-of-use.html",
                          "units": "metres, degrees (central meridian / latitude of origin converted from radians)"},
           "geographic": [geo[c] for c in GEOGRAPHIC], "projected": projected, "operations": ops}
    (ROOT / "src" / "ctrlnet" / "china_crs.json").write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    # PROJ reference: base geographic CRS -> projected CRS (same datum, pure projection), forward and inverse
    refs = []
    for p in projected:
        half = 1.5 if "3-degree" in p["name"] else 3.0
        fwd = Transformer.from_crs(p["base_crs"], p["code"], always_xy=True)
        inv = Transformer.from_crs(p["code"], p["base_crs"], always_xy=True)
        pts = []
        for lat, f in ((23.5, -0.95), (36.2, 0.1), (48.7, 0.95)):
            lon = p["cm"] + f * half
            e, n = fwd.transform(lon, lat)
            lon2, lat2 = inv.transform(e, n)
            pts.append({"lat": lat, "lon": lon, "E": e, "N": n, "lon_back": lon2, "lat_back": lat2})
        refs.append({"code": p["code"], "points": pts})
    ref_path = ROOT / "tests" / "data" / "china_crs_proj_reference.json"
    ref_path.write_text(json.dumps({"proj": pyproj.proj_version_str, "pyproj": pyproj.__version__, "epsg": meta["EPSG.VERSION"],
                                    "crs": refs}, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"{len(projected)} projected / {len(GEOGRAPHIC)} geographic CRS, {len(ops)} operations -> china_crs.json; PROJ reference -> {ref_path}")


if __name__ == "__main__":
    main()
