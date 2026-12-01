"""Horizontal grid shifts (NTv2 / PROJ GeoTIFF) against PROJ 9.8.1 ``hgridshift`` on PROJ's own test grids.

``tests/data/gridshift/proj_reference.json`` is produced by ``scripts/gridshift_proj_reference.py``. The grids come
from PROJ ``data/tests`` (MIT) and PROJ-data: BETA2007 (AdV, free redistribution), ntf_r93 (IGN, Licence Ouverte),
ntv2_0_downsampled (derived from NRCan ntv2_0, OGL-Canada). See ``tests/data/gridshift/README.md``.
"""
import base64
import json
import math
from pathlib import Path

import numpy as np
import pytest

from ctrlnet.gridshift import (GridShiftError, grid_from_record, grid_to_record, import_project_grid, project_grid,
                               read_grid, transform_project_grid)

DATA = Path(__file__).parent / "data" / "gridshift"
REF = json.loads((DATA / "proj_reference.json").read_text(encoding="utf-8"))
TM_REF = json.loads((DATA / "tm_reference.json").read_text(encoding="utf-8"))
# documented deliberate difference: PROJ's inverse accepts |lat| > 90° and returns a point beyond the pole;
# ctrlnet rejects such input in both directions
KNOWN = {("test_hgrid_tiled.tif", "IFD0:n_out_1e-06", "inv"), ("test_hgrid_tiled_separate.tif", "IFD0:n_out_1e-06", "inv")}


def _metres(a, b):
    return max(abs(a[0] - b[0]) * 111320.0, abs(a[1] - b[1]) * 111320.0 * math.cos(math.radians(b[0])))


@pytest.mark.parametrize("case", REF["cases"], ids=lambda c: c["file"])
def test_matches_proj_hgridshift(case):
    gs = read_grid(DATA / case["file"])
    assert gs.meta["source_sha256"] == case["sha256"]
    for p in case["points"]:
        for key, inv in (("fwd", False), ("inv", True)):
            try:
                got = gs.apply(p["lat"], p["lon"], inverse=inv)
            except GridShiftError:
                got = None
            ref = p[key]
            if (case["file"], p["tag"], key) in KNOWN:
                assert got is None and ref is not None
                continue
            assert (got is None) == (ref is None), (p, key, got, ref)
            if got is not None:
                assert _metres(got, ref) < 1e-8, (p, key, got, ref)


def test_reference_coverage():
    n = sum(len(c["points"]) for c in REF["cases"])
    tags = {p["tag"].split(":")[-1] for c in REF["cases"] for p in c["points"]}
    assert n == 1313 and len(REF["cases"]) == 21
    assert {"interior", "corner", "node", "edge_w", "w_out_1e-06", "n_in_0.001", "outside"} <= tags
    assert REF["meta"]["proj"] == "9.8.1"


def test_ntv2_structure_and_byte_order():
    gs = read_grid(DATA / "ntv2_0_downsampled.gsb")
    d = gs.describe()
    assert d["subgrid_count"] == 7 and d["top_level"] == 4 and d["max_depth"] == 1
    names = {s["name"]: s for s in d["subgrids"]}
    assert names["ONwinsor"]["parent"] == "CAeast" and names["ONwinsor"]["depth"] == 1
    assert gs.meta["system_from"] == "" and gs.meta["major_from"] == 6378206.4
    le, be = read_grid(DATA / "test_hgrid_little_endian.gsb"), read_grid(DATA / "test_hgrid_big_endian.gsb")
    assert be.meta["byte_order"] == "big" and le.meta["byte_order"] == "little"
    np.testing.assert_array_equal(le.grids[0].lat_shift, be.grids[0].lat_shift)
    np.testing.assert_array_equal(le.grids[0].lon_shift, be.grids[0].lon_shift)
    with pytest.raises(GridShiftError, match="GS_COUNT|数据不完整"):
        read_grid(DATA / "test_hgrid_ntv2_oversized_width.gsb")


def test_subgrid_selection():
    gs = read_grid(DATA / "ntv2_0_downsampled.gsb")
    win = next(g for g, _ in gs.subgrids() if g.name == "ONwinsor")
    lat_c, lon_c = math.degrees((win.south + win.north) / 2), math.degrees((win.west + win.east) / 2)
    assert gs.apply_detail(lat_c, lon_c)["subgrid"] == "ONwinsor"
    just_out = math.degrees(win.north) + 0.01
    assert gs.apply_detail(just_out, lon_c)["subgrid"] == "CAeast"
    # GeoTIFF sub-grids nested by parent_grid_name and by extent (two levels, no names)
    tif = read_grid(DATA / "test_hgrid_with_subgrid.tif")
    assert {s["name"]: s["parent"] for s in tif.describe()["subgrids"]}["ALbanff"] == "CAwest"
    # no names: nesting by extent only. IFD1 sticks out of IFD0 (north 85° > 81°) -> second top-level grid; IFD2 lies
    # inside IFD0 but not IFD1 (south 2.8° < 5°) -> child of IFD0; same as PROJ (reference points in all three match)
    two = read_grid(DATA / "test_hgrid_with_two_level_of_subgrids_no_grid_name.tif").describe()
    assert [(x["name"], x["depth"]) for x in two["subgrids"]] == [("IFD0", 0), ("IFD2", 1), ("IFD1", 0)]
    assert two["top_level"] == 2


def test_same_grid_in_both_formats():
    # PROJ-data GeoTIFFs are converted from these NTv2 files: node values and results must agree
    for gsb, tif in (("BETA2007.gsb", "de_adv_BETA2007.tif"), ("ntf_r93.gsb", "fr_ign_ntf_r93.tif")):
        a, b = read_grid(DATA / gsb), read_grid(DATA / tif)
        ga, gb = a.grids[0], b.grids[0]
        assert ga.lat_shift.shape == gb.lat_shift.shape
        np.testing.assert_array_equal(ga.lat_shift, gb.lat_shift)
        np.testing.assert_array_equal(ga.lon_shift, gb.lon_shift)
        rng = np.random.default_rng(7)
        for _ in range(50):
            lat = math.degrees(rng.uniform(ga.south, ga.north))
            lon = math.degrees(rng.uniform(ga.west, ga.east))
            assert _metres(a.apply(lat, lon), b.apply(lat, lon)) < 1e-6


def test_inverse_round_trip_and_storage():
    gs = read_grid(DATA / "ntv2_0_downsampled.gsb")
    rng = np.random.default_rng(3)
    worst = 0.0
    for g, _ in gs.subgrids():
        for _ in range(20):
            lat = math.degrees(rng.uniform(g.south, g.north))
            lon = math.degrees(rng.uniform(g.west, g.east))
            try:
                f = gs.apply(lat, lon)
                b = gs.apply(*f, inverse=True)
            except GridShiftError:
                continue
            worst = max(worst, _metres(b, (lat, lon)))
    assert worst < 1e-6
    back = grid_from_record(json.loads(json.dumps(grid_to_record(gs))))
    for g0, g1 in zip(gs.subgrids(), back.subgrids()):
        np.testing.assert_array_equal(g0[0].lon_shift, g1[0].lon_shift)
        assert (g0[0].name, g0[1], g0[0].west) == (g1[0].name, g1[1], g1[0].west)
    # crop to a box around Windsor: identical results inside the box, ONwinsor kept
    crop = gs.crop(42.0, 42.5, -83.2, -82.5)
    assert {g.name for g, _ in crop.subgrids()} == {"CAeast", "ONwinsor"}
    for lat, lon in ((42.1, -83.0), (42.3, -82.7), (42.45, -83.15)):
        assert crop.apply(lat, lon) == pytest.approx(gs.apply(lat, lon), abs=1e-13)
        assert crop.apply(lat, lon, inverse=True) == pytest.approx(gs.apply(lat, lon, inverse=True), abs=1e-13)


@pytest.mark.parametrize("row", TM_REF["points"], ids=lambda r: r["crs"])
def test_new_tm_crs_match_proj(row):
    from ctrlnet.tmcrs import tm_forward, tm_inverse, tm_params
    e, n = tm_forward(row["lat"], row["lon"], tm_params(row["crs"]))
    assert abs(e - row["E"]) < 1e-8 and abs(n - row["N"]) < 1e-8
    lat, lon = tm_inverse(row["E"], row["N"], tm_params(row["crs"]))
    assert abs(lat - row["lat"]) < 1e-12 and abs(lon - row["lon"]) < 1e-12


def _dhdn_project(tmp_path, crs="EPSG:31467"):
    from ctrlnet.helmert import geodetic_to_geocentric
    from ctrlnet.store import save_project
    from ctrlnet.tmcrs import tm_forward, tm_params
    p = tm_params(crs)
    pts, ecef = [], {}
    for name, lat, lon, H in (("A", 50.10, 8.60, 110.0), ("B", 50.16, 8.72, 150.0), ("C", 50.05, 8.80, 95.0)):
        e, n = tm_forward(lat, lon, p)
        pts.append({"name": name, "E": e, "N": n, "fixed": name == "A", "elevation_m": H, "metadata": {"zeta_m": 47.5}})
        ecef[name] = geodetic_to_geocentric(lat, lon, H + 47.5, "BESSEL")
    d = ecef["B"] - ecef["A"]
    obs = [{"kind": "gnss3d", "id": "AB", "from": "A", "to": "B", "dX": d[0], "dY": d[1], "dZ": d[2],
            "cov": (np.eye(3) * 1e-6).tolist()},
           {"kind": "distance", "id": "BC", "from": "B", "to": "C", "value_m": 1000.0}]
    path = tmp_path / "dhdn.sqlite"
    save_project(path, {"name": "DHDN", "crs": crs, "points": pts, "observations": obs})
    return path, ecef


def test_project_transformation(tmp_path):
    from ctrlnet.helmert import geocentric_to_geodetic, geodetic_to_geocentric
    from ctrlnet.store import load_project
    from ctrlnet.tmcrs import tm_forward, tm_inverse, tm_params
    path, ecef = _dhdn_project(tmp_path)
    info = import_project_grid(path, DATA / "BETA2007.gsb")
    assert info["subgrid_count"] == 1 and info["nodes"] < 200
    gs_full = read_grid(DATA / "BETA2007.gsb")
    out = tmp_path / "etrs.sqlite"
    s = transform_project_grid(path, target_crs="EPSG:25832", out_path=out)
    assert s["warnings"] == []           # BETA2007 header: Bessel -> GRS80, matches DHDN GK -> ETRS89 UTM
    src = {p["name"]: p for p in load_project(path)["points"]}
    new = {p["name"]: p for p in load_project(out)["points"]}
    for name, p in src.items():
        lat, lon = tm_inverse(p["E"], p["N"], tm_params("EPSG:31467"))
        la, lo = gs_full.apply(lat, lon)
        e, n = tm_forward(la, lo, tm_params("EPSG:25832"))
        assert abs(new[name]["E"] - e) < 1e-6 and abs(new[name]["N"] - n) < 1e-6
        assert new[name]["elevation_m"] == p["elevation_m"]
    proj = load_project(out)
    rec = proj["metadata"]["datum_transformations"][-1]
    assert rec["kind"] == "grid_shift" and rec["grid"]["subgrids_used"] == {"DHDN90": 3}
    assert rec["grid"]["sha256"] == gs_full.meta["source_sha256"] and rec["gnss3d_baselines"] == 1
    assert "horizontal_grid" not in proj["metadata"]
    gb = next(o for o in proj["scenarios"][0]["observations"] if o["kind"] == "gnss3d")

    def T(x):
        la, lo, h = geocentric_to_geodetic(x, "BESSEL")
        la2, lo2 = gs_full.apply(la, lo)
        return geodetic_to_geocentric(la2, lo2, h, "GRS80")
    np.testing.assert_allclose([gb["dX"], gb["dY"], gb["dZ"]], T(ecef["B"]) - T(ecef["A"]), atol=1e-6)
    assert np.allclose(np.asarray(gb["cov"]), np.eye(3) * 1e-6, rtol=1e-3)
    # inverse back to DHDN (grid given explicitly: the transformed project no longer stores it)
    back = tmp_path / "back.sqlite"
    transform_project_grid(out, gs_full, inverse=True, target_crs="EPSG:31467", out_path=back)
    for p in load_project(back)["points"]:
        assert abs(p["E"] - src[p["name"]]["E"]) < 1e-5 and abs(p["N"] - src[p["name"]]["N"]) < 1e-5
    # wrong target ellipsoid is warned about
    s2 = transform_project_grid(path, dry_run=True)
    assert any("目标 CRS EPSG:31467" in w for w in s2["warnings"])
    # report section 1.1 names the grid, its file and checksum
    from fastapi.testclient import TestClient
    from ctrlnet.webmap.app import create_app
    md = TestClient(create_app(out)).get("/api/report.md").text
    assert f"水平格网改正 BETA2007（NTv2，文件 BETA2007.gsb，SHA-256 {gs_full.meta['source_sha256'][:12]}…）" in md
    assert "所用子格网：DHDN90 3 点；DHDN90 → ETRS89；高程不变" in md


def test_import_rejects_points_outside(tmp_path):
    path, _ = _dhdn_project(tmp_path)
    with pytest.raises(GridShiftError, match="不在格网有效范围内|不相交"):
        import_project_grid(path, DATA / "ntv2_0_downsampled.gsb")
    with pytest.raises(GridShiftError, match="没有导入水平格网"):
        transform_project_grid(path, dry_run=True)


def test_cli(tmp_path, capsys):
    from ctrlnet.cli import main
    assert main(["gridshift", "info", str(DATA / "ntv2_0_downsampled.gsb")]) == 0
    assert json.loads(capsys.readouterr().out)["subgrid_count"] == 7
    case = next(c for c in REF["cases"] if c["file"] == "BETA2007.gsb")
    p = next(q for q in case["points"] if q["tag"].endswith("interior"))
    assert main(["gridshift", "apply", str(DATA / "BETA2007.gsb"), "--at", str(p["lat"]), str(p["lon"])]) == 0
    r = json.loads(capsys.readouterr().out)["points"][0]
    assert _metres((r["lat"], r["lon"]), p["fwd"]) < 1e-8
    pts = tmp_path / "pts.csv"
    pts.write_text(f"name,lat,lon\nP1,{p['lat']},{p['lon']}\nFAR,10,10\n", encoding="utf-8")
    assert main(["gridshift", "apply", str(DATA / "BETA2007.gsb"), "--points", str(pts), "--inverse"]) == 2
    rows = json.loads(capsys.readouterr().out)["points"]
    assert _metres((rows[0]["lat"], rows[0]["lon"]), p["inv"]) < 1e-8 and "error" in rows[1]
    path, _ = _dhdn_project(tmp_path)
    assert main(["gridshift", "import", str(path), str(DATA / "de_adv_BETA2007.tif")]) == 0
    capsys.readouterr()
    assert main(["gridshift", "show", str(path)]) == 0
    assert json.loads(capsys.readouterr().out)["format"] == "gtiff"
    assert main(["gridshift", "project", str(path), "--target-crs", "EPSG:25832", "--dry-run", "--rows"]) == 0
    s = json.loads(capsys.readouterr().out)
    assert s["dry_run"] and len(s["rows"]) == 3 and s["record"]["grid"]["format"] == "gtiff"
    assert main(["gridshift", "clear", str(path)]) == 0
    capsys.readouterr()
    assert project_grid(path) is None


def test_api(tmp_path):
    from fastapi.testclient import TestClient
    from ctrlnet.webmap.app import create_app
    path, _ = _dhdn_project(tmp_path)
    c = TestClient(create_app(path))
    assert c.get("/api/gridshift").json() == {"grid": None, "points": []}
    assert c.post("/api/gridshift/preview", json={}).status_code == 422
    raw = (DATA / "BETA2007.gsb").read_bytes()
    r = c.post("/api/gridshift", json={"filename": "BETA2007.gsb", "data_b64": base64.b64encode(raw).decode()})
    assert r.status_code == 200
    st = r.json()
    assert st["grid"]["name"] == "BETA2007" and [p["subgrid"] for p in st["points"]] == ["DHDN90"] * 3
    assert st["imported_from"]["file"] == "BETA2007.gsb"
    pv = c.post("/api/gridshift/preview", json={"target_crs": "EPSG:25832"}).json()
    assert pv["record"]["kind"] == "grid_shift" and pv["warnings"] == [] and 100 < pv["max_horizontal_shift_m"] < 300
    # across CRSs the E/N difference also holds the change of zone/false easting; the reported shift does not
    assert max(abs(r["dE_m"]) for r in pv["rows"]) > 1e5
    same = c.post("/api/gridshift/preview", json={}).json()
    for r, q in zip(same["rows"], pv["rows"]):
        assert r["shift_m"] == pytest.approx(q["shift_m"], abs=1e-9)
        # same CRS: E/N difference = ground shift times the GK point scale (< 1.0003 here), within 0.1 m
        assert math.hypot(r["dE_m"], r["dN_m"]) == pytest.approx(r["shift_m"], abs=0.1)
    bad = c.post("/api/gridshift", json={"filename": "x.gsb", "data_b64": base64.b64encode(b"NUM_ORECxx").decode()})
    assert bad.status_code == 422
    assert c.delete("/api/gridshift").json()["grid"] is None


def test_shift_detail_across_antimeridian():
    from ctrlnet.gridshift import HorizontalGridSet, SubGrid
    deg = math.pi / 180
    shift = np.full((3, 3), 0.001 * deg, dtype=np.float32)   # 3.6" north and east everywhere
    g = SubGrid("AM", 179.0 * deg, 181.0 * deg, -1.0 * deg, 1.0 * deg, 1.0 * deg, 1.0 * deg, shift, shift)
    gs = HorizontalGridSet([g], "am")
    d = gs.apply_detail(0.0, 179.9995)
    assert d["lon"] == pytest.approx(-179.9995, abs=1e-9)          # wrapped like PROJ
    assert d["dlon_arcsec"] == pytest.approx(3.6, abs=1e-4) and d["dlat_arcsec"] == pytest.approx(3.6, abs=1e-4)
    back = gs.apply_detail(d["lat"], d["lon"], inverse=True)
    assert back["lon"] == pytest.approx(179.9995, abs=1e-9) and back["dlon_arcsec"] == pytest.approx(-3.6, abs=1e-4)


def test_damaged_geotiff_raises_grid_error(tmp_path):
    # strip offsets / data of the GeoTIFF overwritten: GDAL fails while reading; must surface as GridShiftError
    raw = bytearray((DATA / "de_adv_BETA2007.tif").read_bytes())
    for i in range(len(raw) // 2, len(raw), 97):
        raw[i] = 0xFF
    raw = raw[: len(raw) * 3 // 4]
    p = tmp_path / "broken.tif"
    p.write_bytes(bytes(raw))
    with pytest.raises(GridShiftError):
        read_grid(p)
    p.write_bytes(b"II*\x00" + b"\x00" * 60)
    with pytest.raises(GridShiftError):
        read_grid(p)


def test_import_rejects_bad_margin(tmp_path):
    path, _ = _dhdn_project(tmp_path)
    for m in (float("nan"), -0.1, float("inf")):
        with pytest.raises(GridShiftError, match="裁剪边距"):
            import_project_grid(path, DATA / "BETA2007.gsb", margin_deg=m)
