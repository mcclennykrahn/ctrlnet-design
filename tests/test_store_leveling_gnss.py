"""Projects holding levelling and 3-D GNSS networks: store, import, measured, design, report, exports, web."""
from __future__ import annotations

import csv
import io
import json
import math

import pytest
from fastapi.testclient import TestClient

from ctrlnet import store
from ctrlnet.fieldio import FieldImportError, export_project_measured, fill_planar_from_geodetic, \
    import_observations, parse_observations, parse_points
from ctrlnet.measured import run_measured_adjustment
from ctrlnet.tmcrs import tm_forward, tm_inverse, tm_params

from mixed_fixtures import RELABEL, US_FT, _load, build


@pytest.fixture(scope="module")
def projects(tmp_path_factory):
    root = tmp_path_factory.mktemp("netproj")
    out = {}
    for kind in ("gnss", "leveling", "mixed"):
        out[kind + "_summary"] = build(kind, root / f"{kind}.sqlite")
        out[kind] = root / f"{kind}.sqlite"
    return out


# --- import / store ---------------------------------------------------------------------------

def test_create_project_summaries(projects):
    g, lev, mix = projects["gnss_summary"], projects["leveling_summary"], projects["mixed_summary"]
    assert g["observations"] == {"gnss3d": 13} and g["fixed_3d"] == 2 and g["points"] == 6 and g["warnings"] == []
    assert g["planar_from_geodetic"]["method"] == "local_enu"
    assert lev["observations"] == {"leveling": 6} and lev["fixed_h"] == 1 and "fixed_3d" not in lev
    assert mix["observations"] == {"distance": 6, "angle": 12, "azimuth": 1, "leveling": 6}
    assert mix["fixed"] == 1 and mix["fixed_h"] == 1 and mix["warnings"] == []


def test_snapshot_sections_only_for_non_planar(projects, tmp_path):
    snap = store.snapshot(projects["gnss"], "base")["payload"]
    assert snap["network"]["kind"] == "gnss3d" and snap["points"] == [] and "heights" not in snap
    fixed = {r["id"] for r in snap["ecef"] if r["fixed"]}
    assert fixed == {"A", "B"} and all({"X", "Y", "Z", "e", "n"} <= set(r) for r in snap["ecef"])
    mix = store.snapshot(projects["mixed"], "base")["payload"]
    assert mix["network"]["kind"] == "planar+leveling" and len(mix["points"]) == 4
    assert [r["id"] for r in mix["heights"] if r["fixed"]] == ["Q"]
    assert mix["heights"][0]["H"] == pytest.approx(437.596, abs=1e-9)  # usft input scaled back to metres
    # planar-only projects carry none of the new sections
    planar = tmp_path / "p.sqlite"
    store.save_project(planar, {"id": "p", "name": "p", "points": [
        {"name": "A", "E": 0, "N": 0, "fixed": True}, {"name": "B", "E": 100, "N": 0}],
        "observations": [{"id": "d", "kind": "distance", "from": "A", "to": "B", "value_m": 100.0}]})
    p = store.snapshot(planar, "base")["payload"]
    assert "heights" not in p and "ecef" not in p and p["network"]["kind"] == "planar"


def test_observation_kind_aliases_and_validation():
    rows = parse_observations(json.dumps({"observations": [
        {"id": "h1", "kind": "levelling", "from": "A", "to": "B", "dh": 1.25, "length_km": 2.0, "sigma_per_km_mm": 1.5},
        {"id": "g1", "type": "gnss_3d", "from": "A", "to": "B", "dX": 1.0, "dY": 2.0, "dZ": 3.0,
         "cov": [1e-6, 0, 0, 1e-6, 0, 1e-6]}]}), "json")
    assert [r["kind"] for r in rows] == ["leveling", "gnss3d"]
    assert rows[0]["value_m"] == 1.25 and rows[0]["length_km"] == 2.0
    csv_rows = parse_observations("type,id,from,to,dx,dy,dz,sigma_x_mm,sigma_y_mm,sigma_z_mm\n"
                                  "gnss3d,g,A,B,1,2,3,5,5,8\n", "csv")
    assert csv_rows[0]["cov"][0] == pytest.approx(25e-6) and csv_rows[0]["cov"][5] == pytest.approx(64e-6)
    with pytest.raises(FieldImportError):
        parse_observations("type,id,from,to,value\nleveling,h,A,B,abc\n", "csv")


def test_points_geodetic_columns():
    pts = parse_points("name,ecef_x,ecef_y,ecef_z,fixed_3d,H,fixed_h,sigma_h_mm\nA,1,2,3,1,10,1,2\n")
    meta = pts[0]["metadata"]
    assert meta["ecef"] == [1.0, 2.0, 3.0] and meta["fixed_3d"] is True and meta["fixed_h"] is True
    assert meta["sigma_h_m"] == pytest.approx(0.002) and pts[0].get("E") is None
    with pytest.raises(FieldImportError):
        parse_points("name,H\nA,10\n")  # neither E/N nor ECEF / lat-lon


def test_merge_import_into_leveling_project(projects, tmp_path):
    db = tmp_path / "lev.sqlite"
    build("leveling", db)
    res = import_observations(db, "base", "type,id,from,to,value,sigma_mm\nleveling,AB,A,B,10.549,6\n", "csv")
    assert res["updated"] == 1 and res["added"] == 0
    r = run_measured_adjustment(db, "base", test="w")
    ab = next(o for o in r["observations"] if o["id"] == "AB")
    assert ab["dh_m"] == pytest.approx(10.549) and r["snooping"]["removed"] == ["AB"]  # 40 mm blunder found


# --- measured: each component reproduces its book -----------------------------------------------

def test_gnss_project_reproduces_section_17_8(projects):
    exp = _load("ghilani_section_17_8_gps.json")["expected"]
    r = run_measured_adjustment(projects["gnss"], "base")
    assert r["network_types"] == ["gnss3d"] and len(r["components"]) == 1
    assert r["dof"] == exp["dof"] == 27 and round(r["sigma0_hat"] ** 2, 4) == exp["reference_variance"]
    for p in r["points"]:
        if not p["fixed"]:
            for i, k in enumerate("XYZ"):
                assert p[k] == pytest.approx(exp["XYZ"][p["name"]][i], abs=1e-5)
            assert [round(s / 1000.0, 4) for s in p["sigma_XYZ_mm"]] == exp["sigma_XYZ"][p["name"]]


def test_leveling_project_reproduces_example_12_1(projects):
    exp = _load("ghilani_example_12_1.json")["expected"]
    r = run_measured_adjustment(projects["leveling"], "base")
    assert r["network_types"] == ["leveling"] and r["dof"] == 3
    assert r["sigma0_hat"] == pytest.approx(0.6512, abs=1e-4)
    for p in r["points"]:
        if p["name"] in exp["H"]:
            assert p["H"] == pytest.approx(exp["H"][p["name"]], abs=1e-4)


def test_mixed_project_planar_and_leveling_reproduce_both_books(projects):
    ref = _load("ghilani_example_16_2.json")["published_without_QTR"]
    lev = _load("ghilani_example_12_1.json")["expected"]
    r = run_measured_adjustment(projects["mixed"], "base", test="w")
    assert r["network_types"] == ["planar", "leveling"]
    # planar top level: Baarda snooping removes QTR, as in the book's readjustment (Fig. 25.3)
    assert r["snooping"]["removed"] == ["QTR"] and r["dof"] == ref["redundancy"] == 12
    assert round(r["sigma0_hat"] ** 2, 4) == pytest.approx(ref["reference_variance"], abs=2e-4)
    for p in r["points"]:
        if p["name"] in ref["stations"]:
            e, n = ref["stations"][p["name"]][:2]
            assert p["E"] / US_FT == pytest.approx(e, abs=0.006) and p["N"] / US_FT == pytest.approx(n, abs=0.006)
    comp = r["components"][0]
    assert comp["network_type"] == "leveling" and comp["dof"] == 3
    inverse = {v: k for k, v in RELABEL.items()}
    for p in comp["points"]:
        if inverse[p["name"]] in lev["H"]:
            assert p["H"] == pytest.approx(lev["H"][inverse[p["name"]]], abs=1e-4)
    assert any(o["kind"] == "leveling" for o in r["observations"]) is False  # top level stays planar
    assert "notes" not in r  # no robust estimation requested: no notes


def test_mixed_robust_applies_to_every_network_type(projects):
    r = run_measured_adjustment(projects["mixed"], "base", robust="igg3")
    assert r["robust"]["method"] == "igg3" and r["robust"]["outliers"] == ["QTR"]
    comp = r["components"][0]
    assert comp["network_type"] == "leveling" and comp["robust"]["method"] == "igg3"  # levelling is robust too now
    assert comp["robust"]["rejected"] == [] and comp["robust"]["converged"]  # the book's data hold no blunder
    assert "notes" not in r and r["robust"]["iterations"][0]["factors"]  # per-iteration factors, also for planar


# --- design (pre-analysis) -------------------------------------------------------------------

@pytest.mark.parametrize("kind,dof,key", [("gnss", 27, "gnss3d_dof"), ("leveling", 3, "leveling_dof")])
def test_design_components_redundancy_sums_to_dof(projects, kind, dof, key):
    res = store.get_or_compute_result(projects[kind], "base", options={"confidence": 0.95})
    assert res["summary"][key] == dof
    assert list(res["components"]) == [kind if kind == "leveling" else "gnss3d"]
    comp = next(iter(res["components"].values()))
    total = 0.0
    for o in comp["observations"]:
        total += sum(o["r_xyz"]) if "r_xyz" in o else o["r_i"]
        if "r_xyz" in o:
            assert o["r_i"] == pytest.approx(min(o["r_xyz"]))
        assert o["label"] and "None" not in str(o["label"])
    assert total == pytest.approx(dof, abs=1e-6)
    if kind == "leveling":
        assert res["summary"]["max_sigma_H_mm"] == pytest.approx(4.048, abs=1e-3)
    else:
        assert res["summary"]["max_sigma_3d_mm"] == pytest.approx(14.83, abs=0.01)


def test_mixed_design_keeps_planar_result(projects):
    res = store.get_or_compute_result(projects["mixed"], "base", options={"confidence": 0.95})
    assert res["summary"]["network_kind"] == "planar+leveling"
    planar_ids = {o["id"] for o in res["observations"] if o.get("kind") not in ("leveling", "gnss3d")}
    assert {"QR", "RS", "QTR"} <= planar_ids and res["summary"]["leveling_dof"] == 3


# --- report / exports / web ------------------------------------------------------------------

def test_reports_have_component_sections(projects, tmp_path):
    from ctrlnet.measured import measured_report_markdown
    from ctrlnet.reportgen import build_report
    md = measured_report_markdown(run_measured_adjustment(projects["gnss"], "base"))
    assert "## GNSS 三维网" in md and "AC" in md and "## 平面网" not in md
    for kind, word in (("gnss", "GNSS 三维"), ("leveling", "水准"), ("mixed", "水准")):
        data = build_report(projects[kind], scenario="base", out_dir=tmp_path / kind, measured="on")
        full = data["markdown"]
        assert word in full and "| None |" not in full and "None→" not in full
        assert (tmp_path / kind).is_dir()
    text = export_project_measured(projects["mixed"], "base", "csv")[0]
    rows = list(csv.DictReader(io.StringIO(text)))
    assert [r["name"] for r in rows] == ["Q", "R", "S", "T"]
    assert float(rows[1]["H"]) == pytest.approx(448.1087, abs=1e-4) and rows[1]["E"] and rows[1]["sigma_H_mm"]


def test_exports_cover_components(projects):
    text, _, _ = export_project_measured(projects["gnss"], "base", "obs-csv")
    rows = list(csv.DictReader(io.StringIO(text)))
    assert len(rows) == 39 and rows[0]["id"] == "AC.X" and rows[0]["kind"] == "gnss3d"
    gj = json.loads(export_project_measured(projects["gnss"], "base", "geojson")[0])
    kinds = [f["properties"]["kind"] for f in gj["features"]]
    assert kinds.count("station") == 6 and kinds.count("gnss3d") == 13
    dxf = export_project_measured(projects["mixed"], "base", "dxf")[0]
    assert "OBS_LEVELING" in dxf and "OBS_DISTANCE" in dxf
    lev = export_project_measured(projects["leveling"], "base", "obs-csv")[0]
    assert lev.splitlines()[1].startswith("AB,leveling,A→B,10.509")


def test_web_api_and_report_for_network_projects(projects):
    from ctrlnet.webmap.app import create_app
    with TestClient(create_app(projects["mixed"], thesis_db=projects["mixed"].parent / "t.sqlite")) as client:
        body = client.get("/api/adjust/measured", params={"scenario": "base"}).json()
        assert body["network_types"] == ["planar", "leveling"] and body["components"][0]["dof"] == 3
        md = client.get("/api/adjust/measured", params={"scenario": "base", "format": "md"}).text
        assert "## 平面网" in md and "## 水准网（高程）" in md and "LAB" in md and "QTR" in md
        for fmt in ("csv", "obs-csv", "geojson", "dxf"):
            assert client.get("/api/adjust/measured", params={"scenario": "base", "format": fmt}).status_code == 200
        report = client.get("/api/report", params={"scenario": "base"})
        assert report.status_code == 200
    with TestClient(create_app(projects["gnss"], thesis_db=projects["gnss"].parent / "t2.sqlite")) as client:
        assert client.get("/api/project").status_code == 200
        layers = client.get("/api/layers", params={"scenario": "base", "terrain": "false"})
        assert layers.status_code == 200
        by_id = {layer["id"]: layer["geojson"]["features"] for layer in layers.json()["layers"]}
        lines = [f["properties"] for f in by_id["observations"]]
        assert len(lines) == 13 and {p["kind"] for p in lines} == {"gnss3d"}
        assert all(p["dX"] is not None and 0 < p["r_i"] < 1 for p in lines)
        pts = {f["properties"]["name"]: f["properties"] for f in by_id["points"]}
        assert sorted(n for n, p in pts.items() if p["fixed"]) == ["A", "B"] and pts["A"]["fixed_3d"]
        assert pts["C"]["sigma_3d_mm"] == pytest.approx(math.hypot(8.5915, 8.6549, 8.4414), abs=0.01)
        summary = client.get("/api/project").json()["summary"]
        assert summary["network_kind"] == "gnss3d" and summary["max_sigma_3d_mm"] == pytest.approx(14.83, abs=0.01)
        body = client.get("/api/adjust/measured", params={"scenario": "base"}).json()
        assert body["network_types"] == ["gnss3d"] and body["dof"] == 27


# --- TM projection without pyproj -------------------------------------------------------------

def test_tm_params_families():
    assert tm_params("EPSG:32616")["cm"] == -87.0 and tm_params("epsg:32750")["fn"] == 1e7
    assert tm_params("EPSG:4545")["cm"] == 108.0 and tm_params("EPSG:4524")["fe"] == 36_500_000.0
    assert tm_params("EPSG:4326") is None and tm_params("LOCAL") is None


def test_tm_forward_meridian_arc_and_round_trip():
    p = tm_params("EPSG:32631")  # CM 3 E
    e, n = tm_forward(45.0, 3.0, p)
    assert e == pytest.approx(500000.0, abs=1e-6)
    assert n == pytest.approx(0.9996 * 4984944.378, abs=0.005)  # WGS84 meridian arc to 45 deg
    e1, n1 = tm_forward(30.0, 5.5, p)
    e2, n2 = tm_forward(30.0, 0.5, p)
    assert e1 - 500000.0 == pytest.approx(500000.0 - e2, abs=1e-6) and n1 == pytest.approx(n2, abs=1e-6)
    for lat, lon, code in [(43.3, -89.9, "EPSG:32616"), (-33.9, 151.2, "EPSG:32756"), (39.9, 116.4, "EPSG:4527")]:
        q = tm_params(code)
        la, lo = tm_inverse(*tm_forward(lat, lon, q), q)
        assert la == pytest.approx(lat, abs=1e-9) and lo == pytest.approx(lon, abs=1e-9)


def test_fill_planar_from_geodetic_utm_and_enu():
    from ctrlnet.gnss import geodetic_to_ecef
    x, y, z = geodetic_to_ecef(43.3, -89.9, 300.0)
    pts = [{"name": "A", "metadata": {"ecef": [x, y, z]}}]
    info = fill_planar_from_geodetic(pts, "EPSG:32616")
    e, n = tm_forward(43.3, -89.9, tm_params("EPSG:32616"))
    assert info["method"] == "tm" and pts[0]["E"] == pytest.approx(e, abs=1e-3) and pts[0]["N"] == pytest.approx(n, abs=1e-3)
    pts = [{"name": "A", "metadata": {"ecef": [x, y, z]}}, {"name": "B", "lat": 43.301, "lon": -89.9, "metadata": {"h_ell": 300.0}}]
    info = fill_planar_from_geodetic(pts, None)
    assert info["method"] == "local_enu" and math.hypot(pts[1]["E"] - pts[0]["E"], pts[1]["N"] - pts[0]["N"]) == \
        pytest.approx(111.08, abs=0.2)


def test_missing_datum_or_coordinates_degrade_instead_of_500(tmp_path):
    from ctrlnet.fieldio import create_project
    from ctrlnet.webmap.app import create_app
    lev = tmp_path / "nofix.sqlite"
    s = create_project(lev, "name,E,N,H\nA,0,0,100\nB,10,0,101\n",
                       observations_text="type,id,from,to,value,sigma_mm\nleveling,1,A,B,1.0,2\nleveling,2,A,B,1.004,2\n",
                       crs="LOCAL")
    assert any("fixed_h" in w for w in s["warnings"])
    res = store.get_or_compute_result(lev, "base", options={"confidence": 0.95})
    assert "fixed_h" in res["components"]["leveling"]["error"] and "max_sigma_H_mm" not in res["summary"]
    gps = tmp_path / "noxyz.sqlite"
    s = create_project(gps, "name,E,N,fixed_3d\nA,0,0,1\nB,10,0,0\n",
                       observations_text="type,id,from,to,dx,dy,dz,sigma_x_mm,sigma_y_mm,sigma_z_mm\n"
                                         "gnss3d,1,A,B,1,2,3,5,5,5\n", crs="LOCAL")
    assert any("ECEF" in w and "A, B" in w for w in s["warnings"])
    for db in (lev, gps):
        with TestClient(create_app(db, thesis_db=tmp_path / f"{db.stem}-t.sqlite")) as client:
            assert client.get("/api/project").status_code == 200
            assert client.get("/api/layers", params={"scenario": "base", "terrain": "false"}).status_code == 200
            assert client.get("/api/report", params={"scenario": "base"}).status_code == 200
            measured = client.get("/api/adjust/measured", params={"scenario": "base"})
            assert measured.status_code == 422 and measured.json()["detail"]


def test_weighted_height_points_are_adjusted(tmp_path):
    from ctrlnet.fieldio import create_project
    db = tmp_path / "wh.sqlite"
    s = create_project(db, "name,E,N,H,fixed_h,sigma_h_mm\nA,0,0,100,1,\nB,10,0,101,0,1\nC,10,10,102,0,\n",
                       observations_text="type,id,from,to,value,sigma_mm\nleveling,1,A,B,1.0,2\n"
                                         "leveling,2,B,C,1.0,2\nleveling,3,A,C,2.006,3\n", crs="LOCAL")
    assert any("sigma_h_mm" in w and "加权" in w for w in s["warnings"])
    res = store.get_or_compute_result(db, "base", options={"confidence": 0.95})
    lev = res["components"]["leveling"]
    assert "error" not in lev and lev["datum"] == "weighted" and lev["dof"] >= 1
    out = run_measured_adjustment(db, "base")
    comp = next(c for c in (out.get("components") or [out]) if c.get("network_type") == "leveling" or "H" in (c.get("points") or [{}])[0])
    if out.get("network_types") or out.get("components"):
        comp = next(c for c in out["components"] if c["network_type"] == "leveling")
    else:
        comp = out
    assert comp["datum"] == "weighted"
    got = {p["name"]: p["H"] for p in comp["points"]}
    assert got["A"] == pytest.approx(100.0, abs=1e-12)  # A is hard-fixed
    assert "B" in got and "C" in got
