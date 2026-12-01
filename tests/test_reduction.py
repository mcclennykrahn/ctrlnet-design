"""Grid reduction of raw terrestrial observations (ctrlnet.reduction).

Validation sources:
* textbook: GDA Technical Manual worked example Flinders Peak – Buninyong (MGA zone 55, GRS80), values as
  reproduced in Geoscience Australia's GeodePy test suite (tests/test_geodesy.py, tests/test_convert.py);
* PROJ 9.8.1: tests/data/reduction/proj_reference.json (scripts/reduction_proj_reference.py — geodesic,
  projection, get_factors and ECEF slope/zenith all computed by PROJ; 48 lines in 4 CRS).
"""
from __future__ import annotations

import json
from math import atan2, cos, degrees, hypot, radians, sin, sqrt
from pathlib import Path

import numpy as np
import pytest

from ctrlnet.cli import main as cli_main
from ctrlnet.fieldio import FieldImportError, create_project, import_observations, merge_observations, parse_csv, parse_gsi
from ctrlnet.geodesy import get_ellipsoid
from ctrlnet.projection import edge_reduction
from ctrlnet.reduction import (
    ReductionError, ReductionOptions, line_geometry, radius_in_azimuth, reduce_observations,
    reduce_project_observations, slope_to_arc, tm_projection_spec,
)
from ctrlnet.store import get_scenario, save_project
from ctrlnet.tmcrs import tm_params

REF = json.loads((Path(__file__).parent / "data" / "reduction" / "proj_reference.json").read_text(encoding="utf-8"))
LINES = [(c["crs"], line) for c in REF["cases"] for line in c["lines"]]


def dms(d, m, s):
    sign = -1.0 if d < 0 else 1.0
    return sign * (abs(d) + m / 60.0 + s / 3600.0)


def ecef(lat, lon, h, ell):
    e = get_ellipsoid(ell)
    p, l = radians(lat), radians(lon)
    n = e.a / sqrt(1.0 - e.e2 * sin(p) ** 2)
    return np.array([(n + h) * cos(p) * cos(l), (n + h) * cos(p) * sin(l), (n * (1.0 - e.e2) + h) * sin(p)])


# ---------------------------------------------------------------------------
# textbook: GDA Technical Manual, Flinders Peak – Buninyong (MGA55)
# ---------------------------------------------------------------------------
FP = (dms(-37, 57, 3.7203), dms(144, 25, 29.5244), 273741.2966, 5796489.7769)
BU = (dms(-37, 39, 10.1561), dms(143, 55, 35.3839), 228854.0513, 5828259.0384)


def test_mga_crs_params_and_textbook_coordinates():
    p = tm_params("EPSG:28355")
    assert p["cm"] == 147.0 and p["ellipsoid"] == "GRS80" and p["fn"] == 10000000.0
    assert tm_params("EPSG:7855")["cm"] == 147.0 and tm_params("EPSG:7846")["cm"] == 93.0
    assert tm_params("EPSG:28348")["cm"] == 105.0 and tm_params("EPSG:28359") is None
    spec = tm_projection_spec("EPSG:28355")
    for lat, lon, e, n in (FP, BU):
        ge, gn = spec.forward(lat, lon)
        assert ge == pytest.approx(e, abs=0.0002) and gn == pytest.approx(n, abs=0.0002)


def test_textbook_line_scale_factor_and_arc_to_chord():
    spec = tm_projection_spec("EPSG:28355")
    g = line_geometry(spec, FP[2], FP[3], BU[2], BU[3])
    r = line_geometry(spec, BU[2], BU[3], FP[2], FP[3])
    assert g.ellipsoid_m == pytest.approx(54972.271, abs=0.0005)           # published ellipsoidal distance
    assert g.line_scale == pytest.approx(1.00036397, abs=5e-9)               # published line scale factor
    assert g.ellipsoid_m * g.line_scale == pytest.approx(54992.279, abs=0.0005)  # published grid distance
    assert (g.azimuth_deg - dms(306, 52, 5.37)) * 3600 == pytest.approx(0.0, abs=0.006)
    assert (r.azimuth_deg - dms(127, 10, 25.07)) * 3600 == pytest.approx(0.0, abs=0.006)
    # published tangent grid bearings (azimuth + convergence in the GDA sign convention)
    t12, t21 = dms(305, 17, 1.7259), dms(125, 17, 41.8518)
    assert (g.azimuth_deg - g.gamma_deg - t12) * 3600 == pytest.approx(0.0, abs=0.006)
    assert (r.azimuth_deg - r.gamma_deg - t21) * 3600 == pytest.approx(0.0, abs=0.006)
    # arc-to-chord: chord bearing of the published coordinates minus the published tangent bearing
    T12 = degrees(atan2(BU[2] - FP[2], BU[3] - FP[3])) % 360.0
    assert g.delta_arcsec == pytest.approx((T12 - t12) * 3600, abs=0.006)
    assert r.delta_arcsec == pytest.approx(((T12 + 180.0) % 360.0 - t21) * 3600, abs=0.006)
    assert g.delta_arcsec == pytest.approx(19.459, abs=0.001) and r.delta_arcsec == pytest.approx(-20.667, abs=0.001)


def test_textbook_point_scale_factor_and_convergence():
    spec = tm_projection_spec("EPSG:28355")
    lat, lon = dms(-37, 48, 26.67598), dms(144, 58, 16.44114)
    e, n = spec.forward(lat, lon)
    assert e == pytest.approx(321405.5592, abs=0.0005) and n == pytest.approx(5813614.1613, abs=0.0005)
    assert spec.scale(lat, lon) == pytest.approx(0.99999287, abs=5e-9)
    # GeodePy/GDA convention: grid bearing = azimuth + convergence; ctrlnet: γ = true − grid (opposite sign)
    assert spec.convergence(lat, lon) == pytest.approx(1.2439811331, abs=1e-9)


def test_textbook_full_chain_from_edm_chord():
    """Exact EDM chord at h = 0 (GRS80 ECEF) -> reduce -> published grid distance 54992.279 m."""
    S = float(np.linalg.norm(ecef(BU[0], BU[1], 0.0, "GRS80") - ecef(FP[0], FP[1], 0.0, "GRS80")))
    pts = [{"name": "FP", "E": FP[2], "N": FP[3], "elevation_m": 0.0, "metadata": {"zeta_m": 0.0}},
           {"name": "BU", "E": BU[2], "N": BU[3], "elevation_m": 0.0, "metadata": {"zeta_m": 0.0}}]
    obs = [{"kind": "distance", "id": "d", "from": "FP", "to": "BU", "value_m": S, "distance_type": "slope"}]
    out, summary = reduce_observations(pts, obs, "EPSG:28355")
    assert out[0]["value_m"] == pytest.approx(54992.279, abs=0.001)
    assert out[0]["metadata"]["reduction"]["arc_m"] == pytest.approx(54972.271, abs=0.001)
    assert summary["counts"]["distance"] == 1


# ---------------------------------------------------------------------------
# PROJ reference
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("crs,line", LINES, ids=[ln["id"] for _, ln in LINES])
def test_against_proj(crs, line):
    spec = tm_projection_spec(crs)
    p1, p2 = line["p1"], line["p2"]
    g = line_geometry(spec, p1["E"], p1["N"], p2["E"], p2["N"])
    r = line_geometry(spec, p2["E"], p2["N"], p1["E"], p1["N"])
    assert g.ellipsoid_m == pytest.approx(line["ellipsoid_m"], abs=1e-5)
    assert g.line_scale == pytest.approx(line["line_scale"], abs=1e-10)
    assert g.delta_arcsec == pytest.approx(line["delta12_arcsec"], abs=0.003)
    assert r.delta_arcsec == pytest.approx(line["delta21_arcsec"], abs=0.003)
    assert g.k_start == pytest.approx(p1["k"], abs=1e-10) and g.k_end == pytest.approx(p2["k"], abs=1e-10)
    assert (g.gamma_deg - p1["convergence_deg"]) * 3600 == pytest.approx(0.0, abs=1e-4)
    # slope -> ellipsoid arc, by zenith (geometric, k = 0) and by heights
    for zen in (line["zenith_deg"], None):
        red = slope_to_arc(line["slope_m"], radius_m=g.radius_m, h_inst_m=p1["h_ell"] + line["hi_m"],
                           h_target_m=None if zen else p2["h_ell"] + line["ht_m"], zenith_deg=zen, refraction_k=0.0)
        assert red["arc_m"] == pytest.approx(line["ellipsoid_m"], abs=2e-5)
    # end to end: raw slope + zenith + geodetic azimuth -> grid distance = PROJ chord, grid bearing = PROJ chord bearing
    pts = [{"name": "A", "E": p1["E"], "N": p1["N"], "metadata": {"h_ell": p1["h_ell"]}},
           {"name": "B", "E": p2["E"], "N": p2["N"], "metadata": {"h_ell": p2["h_ell"]}}]
    obs = [{"kind": "distance", "id": "d", "from": "A", "to": "B", "value_m": line["slope_m"],
            "zenith_deg": line["zenith_deg"], "hi_m": line["hi_m"], "ht_m": line["ht_m"]},
           {"kind": "azimuth", "id": "a", "from": "A", "to": "B", "value_deg": line["az12_deg"]},
           {"kind": "azimuth", "id": "b", "from": "B", "to": "A", "value_deg": line["az21_deg"]}]
    out, _ = reduce_observations(pts, obs, crs, ReductionOptions(refraction_k=0.0, azimuth="geodetic"))
    assert out[0]["value_m"] == pytest.approx(line["chord_m"], abs=3e-5)
    assert ((out[1]["value_deg"] - line["chord_bearing12_deg"] + 180) % 360 - 180) * 3600 == pytest.approx(0.0, abs=0.003)
    assert ((out[2]["value_deg"] - line["chord_bearing21_deg"] + 180) % 360 - 180) * 3600 == pytest.approx(0.0, abs=0.003)


def test_proj_reference_metadata():
    assert REF["proj"] == "9.8.1" and len(LINES) == 48
    assert {c["crs"] for c in REF["cases"]} == {"EPSG:32650", "EPSG:4547", "EPSG:4527", "EPSG:7855"}


def test_cross_check_with_edge_reduction():
    for crs, line in LINES[::7]:
        spec = tm_projection_spec(crs)
        p1, p2 = line["p1"], line["p2"]
        g = line_geometry(spec, p1["E"], p1["N"], p2["E"], p2["N"])
        e = edge_reduction(p1["lat"], p1["lon"], p2["lat"], p2["lon"], spec=spec, intervals=64)
        assert e.grid_chord_m / e.ellipsoid_distance_m == pytest.approx(g.line_scale, abs=2e-9)
        assert degrees(e.delta_rad) * 3600 == pytest.approx(g.delta_arcsec, abs=0.01)


# ---------------------------------------------------------------------------
# formulas / options
# ---------------------------------------------------------------------------
def test_refraction_round_trip_and_sealevel():
    _, line = LINES[5]
    spec = tm_projection_spec(LINES[5][0])
    g = line_geometry(spec, line["p1"]["E"], line["p1"]["N"], line["p2"]["E"], line["p2"]["N"])
    S, k = line["slope_m"], 0.13
    apparent = line["zenith_deg"] - degrees(k * S / (2 * g.radius_m))  # refraction lifts the line of sight
    red = slope_to_arc(S, radius_m=g.radius_m, h_inst_m=line["p1"]["h_ell"] + line["hi_m"], zenith_deg=apparent,
                       refraction_k=k)
    assert red["arc_m"] == pytest.approx(line["ellipsoid_m"], abs=2e-5)
    # sea level vs ellipsoid: N = 30 m lowers the reference surface -> longer arc by ≈ s·N/R (0.157 ppm/m)
    pts = [{"name": "A", "E": line["p1"]["E"], "N": line["p1"]["N"], "elevation_m": 500.0},
           {"name": "B", "E": line["p2"]["E"], "N": line["p2"]["N"], "elevation_m": 520.0}]
    obs = [{"kind": "distance", "from": "A", "to": "B", "value_m": 5000.0, "distance_type": "horizontal"}]
    sea, _ = reduce_observations(pts, obs, LINES[5][0], ReductionOptions(surface="sealevel", to_grid=False))
    ell, _ = reduce_observations(pts, obs, LINES[5][0], ReductionOptions(geoid_n_m=30.0, to_grid=False))
    ratio = (sea[0]["value_m"] - ell[0]["value_m"]) / ell[0]["value_m"]
    assert ratio == pytest.approx(30.0 / g.radius_m, rel=2e-3)
    assert ratio / 30.0 * 1e6 == pytest.approx(0.157, abs=0.002)


def test_radius_in_azimuth_limits():
    e = get_ellipsoid("GRS80")
    lat = 30.0
    w = sqrt(1 - e.e2 * sin(radians(lat)) ** 2)
    assert radius_in_azimuth(lat, 0.0, "GRS80") == pytest.approx(e.a * (1 - e.e2) / w ** 3, rel=1e-12)
    assert radius_in_azimuth(lat, 90.0, "GRS80") == pytest.approx(e.a / w, rel=1e-12)


def test_angle_and_direction_corrections_and_skip():
    _, line = LINES[0]
    crs = LINES[0][0]
    pts = [{"name": "A", "E": line["p1"]["E"], "N": line["p1"]["N"], "elevation_m": 10.0},
           {"name": "B", "E": line["p2"]["E"], "N": line["p2"]["N"], "elevation_m": 10.0},
           {"name": "C", "E": line["p1"]["E"] + 3000.0, "N": line["p1"]["N"] - 2000.0, "elevation_m": 10.0}]
    obs = [{"kind": "direction", "id": "r1", "station": "A", "target": "B", "value_deg": 10.0},
           {"kind": "direction", "id": "r2", "station": "A", "target": "C", "value_rad": 1.0},
           {"kind": "angle", "id": "w", "backsight": "B", "station": "A", "foresight": "C", "value_deg": 100.0},
           {"kind": "azimuth", "id": "az", "from": "A", "to": "B", "value_deg": 45.0},
           {"kind": "leveling", "id": "lv", "from": "A", "to": "B", "value_m": 0.1},
           {"kind": "direction", "id": "design", "station": "B", "target": "C"}]
    out, s = reduce_observations(pts, obs, crs, ReductionOptions(geoid_n_m=0.0))
    spec = tm_projection_spec(crs)
    dab = line_geometry(spec, pts[0]["E"], pts[0]["N"], pts[1]["E"], pts[1]["N"]).delta_arcsec
    dac = line_geometry(spec, pts[0]["E"], pts[0]["N"], pts[2]["E"], pts[2]["N"]).delta_arcsec
    assert (out[0]["value_deg"] - 10.0) * 3600 == pytest.approx(dab, abs=1e-6)
    assert degrees(out[1]["value_rad"] - 1.0) * 3600 == pytest.approx(dac, abs=1e-6)
    assert (out[2]["value_deg"] - 100.0) * 3600 == pytest.approx(dac - dab, abs=1e-6)
    assert out[3]["value_deg"] == 45.0 and "metadata" not in out[3]  # azimuth skipped by default
    assert out[4] == obs[4] and out[5] == obs[5]
    assert s["counts"] == {"distance": 0, "direction": 2, "angle": 1, "azimuth": 0, "skipped": 3, "already": 0}
    again, s2 = reduce_observations(pts, out, crs, ReductionOptions(geoid_n_m=0.0))
    assert again[0]["value_deg"] == out[0]["value_deg"] and s2["counts"]["already"] == 3  # never twice


def test_errors():
    with pytest.raises(ReductionError, match="横轴墨卡托"):
        tm_projection_spec("EPSG:3857")
    with pytest.raises(ReductionError):
        ReductionOptions(surface="geoid")
    with pytest.raises(ReductionError):
        ReductionOptions(refraction_k=1.5)
    pts = [{"name": "A", "E": 500000.0, "N": 3000000.0, "elevation_m": 10.0},
           {"name": "B", "E": 501000.0, "N": 3000500.0}]
    obs = [{"kind": "distance", "id": "d1", "from": "A", "to": "B", "value_m": 1118.0, "distance_type": "slope"}]
    with pytest.raises(ReductionError, match="d1.*缺少 A, B 的大地高"):
        reduce_observations(pts, obs, "EPSG:4547")
    with pytest.raises(ReductionError, match="缺少 B 的高程"):
        reduce_observations(pts, obs, "EPSG:4547", ReductionOptions(surface="sealevel"))
    # zenith route only needs the instrument station height
    out, _ = reduce_observations(pts, [dict(obs[0], zenith_deg=89.5)], "EPSG:4547", ReductionOptions(surface="sealevel"))
    assert out[0]["metadata"]["reduction"]["input"] == "slope_zenith"
    with pytest.raises(ReductionError, match="高差"):
        slope_to_arc(10.0, radius_m=6.4e6, h_inst_m=0.0, h_target_m=20.0)
    with pytest.raises(ReductionError, match="天顶距"):
        slope_to_arc(10.0, radius_m=6.4e6, h_inst_m=0.0, zenith_deg=181.0)


# ---------------------------------------------------------------------------
# import / project / CLI / API / report
# ---------------------------------------------------------------------------
def test_csv_raw_columns():
    obs = parse_csv("type,id,from,to,value,zenith,hi,ht\ndistance,d,A,B,1000.123,89-30-15,1.55,1.80\n")
    assert obs[0]["zenith_deg"] == pytest.approx(89.50416666666666) and obs[0]["hi_m"] == 1.55
    assert obs[0]["ht_m"] == 1.8 and obs[0]["distance_type"] == "slope"
    obs = parse_csv("type,from,to,value,distance_type\ndistance,A,B,10,hd\n")
    assert obs[0]["distance_type"] == "horizontal"
    with pytest.raises(FieldImportError, match="天顶距"):
        parse_csv("type,from,to,value,zenith,zenith_unit\ndistance,A,B,10,190,deg\n")
    with pytest.raises(FieldImportError, match="斜距"):
        parse_csv("type,from,to,value,zenith,distance_type\ndistance,A,B,10,89,horizontal\n")


def _gsi_word(wi, unit, value, wide=False):
    sign = "-" if value < 0 else "+"
    return f"{wi}..{'0' if wi in ('31', '32', '87', '88') else '1'}{unit}{sign}{str(abs(value)).rjust(16 if wide else 8, '0')}"


def test_gsi_raw_slope():
    text = "\n".join([
        "110001+00000S01 84..10+00500000 85..10+00500000 " + _gsi_word("88", "0", 1550),
        "110002+00000T01 " + " ".join([_gsi_word("21", "2", 5000000), _gsi_word("22", "2", round(92 / 0.9 * 100000)),
                                       _gsi_word("31", "0", 1234567), _gsi_word("87", "0", 1800)]),
        "110002+00000T01 " + " ".join([_gsi_word("21", "2", 25000000), _gsi_word("22", "2", round(268 / 0.9 * 100000)),
                                       _gsi_word("31", "0", 1234569), _gsi_word("87", "0", 1800)]),
    ]) + "\n"
    levelled = [o for o in parse_gsi(text) if o["kind"] == "distance"][0]
    raw = [o for o in parse_gsi(text, raw_slope=True) if o["kind"] == "distance"][0]
    assert levelled["value_m"] == pytest.approx(1234.568 * sin(radians(92)), abs=1e-5)  # GSI zenith in 1e-5 gon
    assert raw["value_m"] == pytest.approx(1234.568) and raw["zenith_deg"] == pytest.approx(92.0)
    assert raw["hi_m"] == pytest.approx(1.55) and raw["ht_m"] == pytest.approx(1.8) and raw["distance_type"] == "slope"


def test_merge_keeps_reduction_record_consistent():
    existing = [{"kind": "distance", "id": "d", "from": "A", "to": "B", "value_m": 1.0,
                 "metadata": {"reduction": {"raw_value_m": 0.9}, "note": "x"}}]
    merged, _ = merge_observations(existing, [{"kind": "distance", "id": "d", "from": "A", "to": "B", "value_m": 2.0,
                                                "zenith_deg": 88.0}])
    assert merged[0]["value_m"] == 2.0 and merged[0]["zenith_deg"] == 88.0
    assert merged[0]["metadata"] == {"note": "x"}  # stale record dropped: value is raw again


# synthetic CGCS2000 3-degree network (CM 114E) far from the CM, 300–900 m high
TRUE = {"K1": (23.10, 115.30, 312.0), "K2": (23.16, 115.36, 655.0), "K3": (23.05, 115.40, 880.0),
        "K4": (23.12, 115.45, 420.0)}
ZETA = -6.5  # height anomaly used for every point (h = H + ζ)


def _network_files(tmp_path, k=0.13):
    from geographiclib.geodesic import Geodesic

    spec = tm_projection_spec("EPSG:4547")
    ell = spec.ellipsoid_model
    geod = Geodesic(ell.a, ell.f)
    grid = {n: spec.forward(lat, lon) for n, (lat, lon, _) in TRUE.items()}
    lines = ["name,E,N,H,zeta_m,fixed"]
    for n, (lat, lon, h) in TRUE.items():
        e, nn = grid[n]
        shift = (0.0, 0.0) if n in ("K1", "K2") else (0.35, -0.25)
        lines.append(f"{n},{e + shift[0]:.4f},{nn + shift[1]:.4f},{h - ZETA:.3f},{ZETA},{int(n in ('K1', 'K2'))}")
    (tmp_path / "pts.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")
    hi, ht = 1.52, 1.75
    rows = ["type,id,from,to,value,unit,zenith,zenith_unit,hi,ht"]
    orient = {"K1": 12.5, "K2": 200.0, "K3": 301.25, "K4": 77.0}
    for st, targets in {"K1": ["K2", "K3", "K4"], "K2": ["K3", "K4", "K1"], "K3": ["K4", "K1", "K2"], "K4": ["K1", "K2"]}.items():
        lat1, lon1, h1 = TRUE[st]
        for tg in targets:
            lat2, lon2, h2 = TRUE[tg]
            a = ecef(lat1, lon1, h1 + hi, ell)
            b = ecef(lat2, lon2, h2 + ht, ell)
            v = b - a
            S = float(np.linalg.norm(v))
            up = np.array([cos(radians(lat1)) * cos(radians(lon1)), cos(radians(lat1)) * sin(radians(lon1)), sin(radians(lat1))])
            zg = degrees(np.arccos(float(v @ up) / S))
            inv = geod.Inverse(lat1, lon1, lat2, lon2)
            mid = geod.InverseLine(lat1, lon1, lat2, lon2).Position(0.5 * inv["s12"])
            R = radius_in_azimuth(mid["lat2"], mid["azi2"], ell)
            zapp = zg - degrees(k * S / (2 * R))
            rows.append(f"distance,{st}-{tg}-d,{st},{tg},{S:.6f},m,{zapp:.9f},deg,{hi},{ht}")
            rows.append(f"direction,{st}-{tg}-r,{st},{tg},{(inv['azi1'] - orient[st]) % 360:.10f},deg,,,,")
    (tmp_path / "obs.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")
    return grid


def test_network_import_reduce_and_adjust_recovers_true_grid(tmp_path):
    from ctrlnet.measured import run_measured_adjustment

    grid = _network_files(tmp_path)
    path = tmp_path / "net.sqlite"
    assert cli_main(["new", str(path), "--points", str(tmp_path / "pts.csv"), "--crs", "EPSG:4547"]) == 0
    raw_path = tmp_path / "raw.sqlite"
    assert cli_main(["new", str(raw_path), "--points", str(tmp_path / "pts.csv"), "--crs", "EPSG:4547"]) == 0
    summary = import_observations(path, None, (tmp_path / "obs.csv").read_text(encoding="utf-8"), "csv",
                                  mode="replace", reduce={"surface": "ellipsoid", "refraction_k": 0.13})
    red = summary["reduction"]
    assert red["counts"]["distance"] == 11 and red["counts"]["direction"] == 11
    assert 1.0001 < red["line_scale_min"] < red["line_scale_max"] < 1.0003
    raw = import_observations(raw_path, None, (tmp_path / "obs.csv").read_text(encoding="utf-8"), "csv", mode="replace")
    assert "未归算" in raw["warnings"][0]
    res = run_measured_adjustment(path)
    res_raw = run_measured_adjustment(raw_path)
    err = max(hypot(p["E"] - grid[p["name"]][0], p["N"] - grid[p["name"]][1]) for p in res["points"])
    err_raw = max(hypot(p["E"] - grid[p["name"]][0], p["N"] - grid[p["name"]][1]) for p in res_raw["points"])
    assert err < 0.001          # reduced raw observations reproduce the true grid coordinates (sub-mm)
    assert err_raw > 0.05       # the same observations unreduced are off by > 5 cm
    stored = get_scenario(path, "base")["observations"]
    rec = next(o for o in stored if o["id"] == "K1-K2-d")["metadata"]["reduction"]
    assert rec["input"] == "slope_zenith" and rec["crs"] == "EPSG:4547" and rec["refraction_k"] == 0.13


def test_project_reduce_cli_api_and_report(tmp_path, capsys):
    from fastapi.testclient import TestClient

    from ctrlnet.reportgen import build_report
    from ctrlnet.webmap.app import create_app

    _network_files(tmp_path)
    path = tmp_path / "p.sqlite"
    assert cli_main(["new", str(path), "--points", str(tmp_path / "pts.csv"), "--observations", str(tmp_path / "obs.csv"),
                     "--crs", "EPSG:4547"]) == 0
    capsys.readouterr()
    v0 = get_scenario(path, "base")["version"]
    assert cli_main(["reduce", str(path), "--dry-run"]) == 0
    preview = json.loads(capsys.readouterr().out)
    assert preview["dry_run"] and preview["counts"]["distance"] == 11 and get_scenario(path, "base")["version"] == v0
    app = create_app(path)
    with TestClient(app) as client:
        r = client.post("/api/observations/reduce", json={"scenario": "base", "options": {"surface": "ellipsoid"}})
        assert r.status_code == 200, r.text
        assert r.json()["counts"]["direction"] == 11
        again = client.post("/api/observations/reduce", json={"scenario": "base"}).json()
        assert again["counts"]["already"] == 22 and again["counts"]["distance"] == 0
        bad = client.post("/api/observations/import", json={"scenario": "base", "text": "type,from,to,value\n", "reduce": 3})
        assert bad.status_code == 422
        bad_k = client.post("/api/observations/reduce", json={"scenario": "base", "options": {"refraction_k": "x"}})
        assert bad_k.status_code == 422 and "归算选项无效" in bad_k.json()["detail"]
        bad_s = client.post("/api/observations/import", json={"scenario": "base", "text": "type,from,to,value\ndistance,K1,K2,5\n",
                                                              "reduce": {"surface": "moon"}})
        assert bad_s.status_code == 422 and "归算选项无效" in bad_s.json()["detail"]
        text = (tmp_path / "obs.csv").read_text(encoding="utf-8")
        imp = client.post("/api/observations/import", json={"scenario": "base", "text": text, "filename": "o.csv",
                                                            "mode": "replace", "reduce": {"refraction_k": 0.13}})
        assert imp.status_code == 200, imp.text
        assert imp.json()["reduction"]["counts"]["distance"] == 11
    data = build_report(path, out_dir=tmp_path / "rep", measured="off")
    assert "### 2.3 观测归算至投影面" in data["markdown"]
    assert len(data["reduction_rows"]) == 22 and "斜距+天顶距" in data["markdown"]


def test_create_project_reduce_and_non_tm_error(tmp_path):
    _network_files(tmp_path)
    pts, obs = (tmp_path / "pts.csv").read_text(), (tmp_path / "obs.csv").read_text()
    s = create_project(tmp_path / "a.sqlite", pts, observations_text=obs, crs="EPSG:4547", reduce={})
    assert s["reduction"]["counts"]["distance"] == 11 and s["warnings"] == []
    s2 = create_project(tmp_path / "b.sqlite", pts, observations_text=obs, crs="EPSG:4547")
    assert any("未归算" in w for w in s2["warnings"])
    with pytest.raises(FieldImportError, match="横轴墨卡托"):
        create_project(tmp_path / "c.sqlite", pts, observations_text=obs, crs="LOCAL", reduce={})
    path = tmp_path / "local.sqlite"
    save_project(path, {"id": "l", "name": "l", "crs": "LOCAL", "points": [{"name": "A", "E": 0, "N": 0, "fixed": True},
                                                                          {"name": "B", "E": 10, "N": 0}],
                        "observations": [{"kind": "distance", "from": "A", "to": "B", "value_m": 10.0}]})
    with pytest.raises(ReductionError):
        reduce_project_observations(path)
