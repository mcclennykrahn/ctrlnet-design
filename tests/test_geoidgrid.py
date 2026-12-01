"""Geoid / height-anomaly grids (ctrlnet.geoidgrid) and the hybrid zeta='grid' / 'grid_offset' models.

Reference values in tests/data/geoid/proj_reference.json were computed by PROJ (vgridshift, bilinear) with
scripts/geoid_proj_reference.py; egm96_15_downsampled.gtx is PROJ's own test grid, egm96_15_beijing_crop.gtx a
crop of https://cdn.proj.org/us_nga_egm96_15.tif. The ISG files are the three examples of the ISG 2.0 format
specification.
"""
import base64
import hashlib
import json
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from ctrlnet.geoidgrid import (GeoidGrid, GeoidGridError, clear_project_geoid, grid_from_record, grid_to_record,
                               import_project_geoid, project_geoid, read_geoid_grid, write_asc, write_gtx, write_isg)
from ctrlnet.hybrid import HybridError, adjust_hybrid, design_hybrid, hybrid_inputs_from_payload
from ctrlnet.measured import MeasuredDataError, run_hybrid_design, run_measured_adjustment
from ctrlnet.store import snapshot

from mixed_fixtures import HYB_CRS, HYB_TRUTH, build_hybrid, hyb_geoid_grid, hyb_grid_zeta_fn, hybrid_synthetic

DATA = Path(__file__).parent / "data" / "geoid"
REF = json.loads((DATA / "proj_reference.json").read_text())


def _mine(grid, s):
    return np.array([grid.undulation(a, b) for a, b in zip(s["lat"], s["lon"])])


@pytest.mark.parametrize("name", ["egm96_15_downsampled.gtx", "egm96_15_beijing_crop.gtx"])
def test_gtx_bilinear_equals_proj(name):
    s = REF["sets"][name]
    assert hashlib.sha256((DATA / name).read_bytes()).hexdigest() == s["sha256"]
    diff = np.abs(_mine(read_geoid_grid(DATA / name), s) - np.array(s["N"]))
    assert diff.max() < 1e-9  # measured 6e-13 m (global, incl. the date line wrap)


def test_beijing_crop_equals_proj_on_the_official_geotiff():
    s = REF["sets"]["us_nga_egm96_15.tif"]
    crop = read_geoid_grid(DATA / "egm96_15_beijing_crop.gtx")
    assert np.abs(_mine(crop, s) - np.array(s["N"])).max() < 1e-9
    assert -14.0 < min(s["N"]) and max(s["N"]) < -4.0  # sanity: EGM96 around Beijing (PROJ: -13.24 … -5.00 m)


def test_downsampled_header_and_wrap():
    g = read_geoid_grid(DATA / "egm96_15_downsampled.gtx")
    assert (g.nlat, g.nlon) == (180, 360) and g.wraps and g.describe()["n_missing"] == 0
    assert g.undulation(10.0, 179.9) == pytest.approx(g.undulation(10.0, -180.1), abs=1e-12)
    with pytest.raises(GeoidGridError):
        g.undulation(89.9, 0.0)  # north of the last row (89.62°): no extrapolation


def test_round_trips_gtx_isg_asc_and_record(tmp_path):
    crop = read_geoid_grid(DATA / "egm96_15_beijing_crop.gtx")
    rng = np.random.default_rng(1)
    lat, lon = rng.uniform(39.0, 41.25, 100), rng.uniform(115.0, 117.5, 100)
    want = np.array([crop.undulation(a, b) for a, b in zip(lat, lon)])
    for writer, ext, tol in ((write_gtx, "gtx", 0.0), (write_asc, "asc", 0.0), (write_isg, "isg", 5e-5)):
        write_out = tmp_path / f"g.{ext}"
        writer(crop, write_out)
        back = read_geoid_grid(write_out)
        assert back.source_format == ext
        assert (back.nlat, back.nlon) == (crop.nlat, crop.nlon)
        assert back.lat0 == pytest.approx(crop.lat0, abs=1e-9) and back.dlon == pytest.approx(crop.dlon, abs=1e-9)
        got = np.array([back.undulation(a, b) for a, b in zip(lat, lon)])
        assert np.abs(got - want).max() <= tol + 1e-12
    rec = grid_to_record(crop)
    json.dumps(rec)
    assert np.array_equal(grid_from_record(rec).values, crop.values)


def test_esri_ascii_corner_origin_and_nodata(tmp_path):
    f = tmp_path / "c.asc"
    f.write_text("ncols 3\nnrows 2\nxllcorner 116.0\nyllcorner 39.0\ncellsize 0.5\nNODATA_value -9999\n"
                 "1 2 -9999\n4 5 6\n")
    g = read_geoid_grid(f)
    assert (g.lat0, g.lon0, g.dlat, g.nlat, g.nlon) == (39.25, 116.25, 0.5, 2, 3)  # corner + half a cell
    assert g.values[0].tolist() == [4.0, 5.0, 6.0] and np.isnan(g.values[1, 2])  # last text row = south
    assert g.undulation(39.5, 116.5) == pytest.approx(3.0)  # mean of 1, 2, 4, 5
    with pytest.raises(GeoidGridError):
        g.undulation(39.5, 117.0)  # cell with the nodata node
    f.write_text("ncols 1\nnrows 1\nxllcorner 0\nyllcorner 0\ncellsize 1\nx\n")
    with pytest.raises(GeoidGridError):
        read_geoid_grid(f)


def test_crop_clips_to_the_grid():
    g = hyb_geoid_grid()
    c = g.crop(g.lat0 - 1.0, g.lat1 + 1.0, g.lon0 - 0.5, g.lon1 + 0.5)  # box larger than the grid: whole grid
    assert (c.lat0, c.lon0, c.nlat, c.nlon) == (g.lat0, g.lon0, g.nlat, g.nlon)
    c = g.crop(g.lat0 + 0.05, g.lat0 + 0.06, g.lon0 - 1.0, g.lon0 + 0.02, margin_nodes=1)
    assert c.lon0 == g.lon0 and c.nlon == 4 and c.nlat == 4  # cols 0..3: node 1-2 cell + 1 margin node (left clipped)


def test_bilinear_is_exact_for_bilinear_fields():
    lats, lons = 30.0 + 0.1 * np.arange(11), 100.0 + 0.2 * np.arange(9)
    la, lo = np.meshgrid(lats, lons, indexing="ij")
    f = lambda a, b: 1.5 - 0.3 * a + 0.7 * b + 0.05 * a * b  # noqa: E731
    g = GeoidGrid(30.0, 100.0, 0.1, 0.2, f(la, lo))
    rng = np.random.default_rng(2)
    for a, b in zip(rng.uniform(30.0, 31.0, 200), rng.uniform(100.0, 101.6, 200)):
        assert g.undulation(a, b) == pytest.approx(f(a, b), abs=1e-9)
    g.values[3, 4] = np.nan
    with pytest.raises(GeoidGridError):
        g.undulation(30.35, 100.85)  # cell touching the missing node
    assert g.undulation(30.05, 100.05) == pytest.approx(f(30.05, 100.05), abs=1e-9)


def test_isg_spec_examples():
    e1, e2, e3 = (read_geoid_grid(DATA / f"isg_spec_example{i}.isg") for i in (1, 2, 3))
    # Ex. 1: dms, cell bounds 39°50'..41°10'; Ex. 2: deg, node bounds with rounded deltas -> same nodes
    for g in (e1, e2):
        assert (g.nlat, g.nlon) == (4, 6)
        assert g.lat0 == pytest.approx(40.0, abs=1e-9) and g.lon0 == pytest.approx(120.0, abs=1e-9)
        # Ex. 2 header has 6 decimals (lon max 121.666667): spacing re-derived from it is 1/3 to 1e-7
        assert g.dlat == pytest.approx(1 / 3, abs=1e-6) and g.dlon == pytest.approx(1 / 3, abs=1e-6)
        assert g.values[-1, 0] == pytest.approx(30.1234) and g.values[0, 0] == pytest.approx(61.9999)  # N-to-S
        assert np.isnan(g.values[:2, 4:]).all() and g.describe()["n_missing"] == 4
    assert e1.dlon == pytest.approx(1 / 3, abs=1e-12)  # dms header is exact
    np.testing.assert_array_equal(e1.values, e2.values)
    # Ex. 3 lists 30.1234 at 40.0°N (the spec's own coordinates) although Ex. 1/2 put it at 41°N; each file is
    # read by its own coordinates, so Ex. 3 is Ex. 1 mirrored in latitude
    assert e3.lat0 == pytest.approx(40.0, abs=1e-9) and e3.dlat == pytest.approx(1 / 3, abs=1e-6)
    np.testing.assert_allclose(e3.values, e1.values[::-1], equal_nan=True)
    centre = np.mean([42.2345, 43.3333, 52.9753, 53.6543])  # cell centre = mean of its 4 nodes
    assert e1.undulation(40.5, 120.5) == pytest.approx(centre, abs=1e-9)
    assert e2.undulation(40.5, 120.5) == pytest.approx(centre, abs=1e-6)


def test_reader_errors(tmp_path):
    bad = tmp_path / "x.isg"
    bad.write_text("begin_of_head\nlat min = a\nend_of_head\n1 2\n")
    with pytest.raises(GeoidGridError):
        read_geoid_grid(bad)
    short = tmp_path / "x.gtx"
    short.write_bytes(b"\0" * 10)
    with pytest.raises(GeoidGridError):
        read_geoid_grid(short)
    unknown = tmp_path / "x.unknown"
    unknown.write_text("1")
    with pytest.raises(GeoidGridError):
        read_geoid_grid(unknown)


# --- hybrid models -----------------------------------------------------------------------------------------
def test_grid_models_recover_truth_exactly():
    g = hyb_geoid_grid()
    pts, rows = hybrid_synthetic(zeta_fn=hyb_grid_zeta_fn(g))
    r = adjust_hybrid(pts, rows, crs=HYB_CRS, zeta="grid", geoid=g)
    assert r["snooping"]["removed"] == [] and r["dof"] == 22 and r["zeta"] == []
    assert max(abs(p["H"] - HYB_TRUTH[p["name"]][2]) for p in r["points"] if p.get("H") is not None) < 1e-6
    assert r["zeta_grid"]["name"] == "synthetic_hyb_grid"
    off = adjust_hybrid(pts, rows, crs=HYB_CRS, zeta="grid_offset", geoid=hyb_geoid_grid(0.35))
    assert off["dof"] == 21 and off["zeta"][0]["value"] == pytest.approx(-0.35, abs=1e-6)
    assert max(abs(p["H"] - HYB_TRUTH[p["name"]][2]) for p in off["points"] if p.get("H") is not None) < 1e-6
    # the plane model cannot represent this field: model error is mistaken for blunders, H off by > 5 cm
    plane = adjust_hybrid(pts, rows, crs=HYB_CRS, zeta="plane")
    assert plane["snooping"]["removed"]
    assert max(abs(p["H"] - HYB_TRUTH[p["name"]][2]) for p in plane["points"] if p.get("H") is not None) > 0.05


def test_grid_design_equals_given_zeta_design():
    g = hyb_geoid_grid()
    zf = hyb_grid_zeta_fn(g)
    pts, rows = hybrid_synthetic(zeta_fn=zf)
    a = design_hybrid(pts, rows, crs=HYB_CRS, zeta="grid", geoid=g)
    given = [dict(p, zeta_m=zf(p["E"], p["N"])) for p in pts]
    b = design_hybrid(given, rows, crs=HYB_CRS, zeta="given")
    assert a["summary"]["dof"] == b["summary"]["dof"] == 22
    for pa, pb in zip(a["points"], b["points"]):
        for k in ("sigma_E_mm", "sigma_N_mm", "sigma_H_mm"):
            if pa.get(k) is not None:
                assert pa[k] == pytest.approx(pb[k], abs=1e-6)
    for oa, ob in zip(a["observations"], b["observations"]):
        assert oa["r_i"] == pytest.approx(ob["r_i"], abs=1e-9)


def test_grid_model_errors():
    g = hyb_geoid_grid()
    pts, rows = hybrid_synthetic(zeta_fn=hyb_grid_zeta_fn(g))
    with pytest.raises(HybridError, match="导入"):
        adjust_hybrid(pts, rows, crs=HYB_CRS, zeta="grid")
    lev = [r for r in rows if r["kind"] == "leveling"]
    with pytest.raises(HybridError, match="横轴墨卡托"):
        adjust_hybrid(pts, lev, crs="EPSG:4326", zeta="grid", geoid=g)
    tiny = g.crop(g.lat0, g.lat0 + 2 * g.dlat, g.lon0, g.lon0 + 2 * g.dlon, margin_nodes=0)
    with pytest.raises(HybridError, match="无法从格网内插"):
        adjust_hybrid(pts, rows, crs=HYB_CRS, zeta="grid", geoid=tiny)


# --- project storage, cache, CLI, API ----------------------------------------------------------------------
def test_project_import_hash_cache_cli_api_report(tmp_path, capsys):
    g = hyb_geoid_grid()
    db = tmp_path / "h.sqlite"
    build_hybrid(db, seed=7, zeta_fn=hyb_grid_zeta_fn(g))
    h0 = snapshot(db, "base")["hash"]
    with pytest.raises(MeasuredDataError, match="导入"):
        run_measured_adjustment(db, "base", model="hybrid", zeta="grid")
    gfile = tmp_path / "syn.gtx"
    write_gtx(g, gfile)  # float32 storage: the stored grid differs from g by < 1e-6 m
    full = import_project_geoid(db, gfile)  # default margin 0.1° > grid extent: clipped to the grid
    assert (full["nrows"], full["ncols"]) == (g.nlat, g.nlon)
    info = import_project_geoid(db, gfile, margin_deg=0.01)
    assert info["nrows"] < g.nlat or info["ncols"] < g.nlon  # cropped to the points + margin
    payload = snapshot(db, "base")["payload"]
    assert snapshot(db, "base")["hash"] != h0 and "geoid" in payload
    r = run_measured_adjustment(db, "base", model="hybrid", zeta="grid")
    direct = adjust_hybrid(*hybrid_inputs_from_payload(payload)[:2], crs=HYB_CRS, zeta="grid", geoid=g)
    for pa, pb in zip(r["points"], direct["points"]):
        if pa.get("H") is not None:
            assert pa["H"] == pytest.approx(pb["H"], abs=1e-5)
    assert run_hybrid_design(db, "base", zeta="grid")["summary"]["dof"] == 22
    assert project_geoid(db).describe()["nrows"] == info["nrows"]

    from ctrlnet.cli import main
    assert main(["geoid", "show", "--project", str(db)]) == 0
    shown = json.loads(capsys.readouterr().out)
    assert len(shown["points"]) == 6 and all(p["zeta_m"] is not None for p in shown["points"])
    assert main(["adjust", "--project", str(db), "--scenario", "base", "--measured", "--model", "hybrid",
                 "--zeta", "grid", "--format", "md"]) == 0
    md = capsys.readouterr().out
    assert "高程异常格网" in md and "syn.gtx" in md

    from ctrlnet.reportgen import build_report
    text = build_report(db, scenario="base", out_dir=tmp_path / "r", measured_model="hybrid",
                        measured_zeta="grid")["markdown"]
    assert "高程异常格网" in text and "ζ 格网：" in text and "联合设计精度" in text

    from ctrlnet.webmap.app import create_app
    client = TestClient(create_app(db))
    st = client.get("/api/geoid").json()
    assert st["grid"]["nrows"] == info["nrows"] and len(st["points"]) == 6
    assert client.get("/api/design/hybrid", params={"scenario": "base", "zeta": "grid_offset"}).status_code == 200
    assert client.delete("/api/geoid").json()["grid"] is None
    assert client.get("/api/adjust/measured", params={"scenario": "base", "model": "hybrid",
                                                      "zeta": "grid"}).status_code == 422
    assert snapshot(db, "base")["hash"] == h0  # cleared -> original payload/hash again
    up = client.post("/api/geoid", json={"filename": "syn.gtx", "margin_deg": 0.01,
                                         "data_b64": base64.b64encode(gfile.read_bytes()).decode()})
    assert up.status_code == 200 and up.json()["grid"]["nrows"] == info["nrows"]
    far = GeoidGrid(0.0, 0.0, 0.1, 0.1, np.zeros((5, 5)))
    write_gtx(far, tmp_path / "far.gtx")
    bad = client.post("/api/geoid", json={"filename": "far.gtx",
                                          "data_b64": base64.b64encode((tmp_path / "far.gtx").read_bytes()).decode()})
    assert bad.status_code == 422
    assert client.post("/api/geoid", json={"filename": "a.gtx", "data_b64": "!!"}).status_code == 422
    from ctrlnet.package import export_project_package, import_project_package
    pkg = export_project_package(db, tmp_path / "h.ctrlnet.zip")  # embedded grid: no false file dependency
    assert not any("syn.gtx" in json.dumps(d, ensure_ascii=False) for d in pkg["manifest"]["dependencies"])
    imported = import_project_package(pkg["zip_path"], tmp_path / "restored")
    assert project_geoid(imported["project_path"]).describe()["nrows"] == info["nrows"]
    assert snapshot(imported["project_path"], "base")["hash"] == snapshot(db, "base")["hash"]
    clear_project_geoid(db)
    assert project_geoid(db) is None


def test_geotiff_reader_equals_existing_egm_reader():
    pytest.importorskip("rasterio")
    from ctrlnet.gnss import EGMGrid
    tif = Path(__file__).resolve().parent.parent / "data" / "sample" / "egm96_beijing.tif"
    ours, old = read_geoid_grid(tif), EGMGrid.from_geotiff(tif)
    assert ours.source_format == "tif" and (ours.nlat, ours.nlon) == old.shape
    rng = np.random.default_rng(3)
    lat = rng.uniform(ours.lat0, ours.lat1, 200)
    lon = rng.uniform(ours.lon0, ours.lon1, 200)
    got = np.array([ours.undulation(a, b) for a, b in zip(lat, lon)])
    want = np.array([float(old.undulation(b, a)) for a, b in zip(lat, lon)])
    assert np.abs(got - want).max() < 1e-9
