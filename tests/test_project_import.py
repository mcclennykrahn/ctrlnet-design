"""Whole-project creation from generic point + observation files (no thesis rules, no DEM)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from ctrlnet import store
from ctrlnet.cli import main
from ctrlnet.fieldio import FieldImportError, create_project, parse_points
from ctrlnet.measured import run_measured_adjustment

ROOT = Path(__file__).resolve().parents[1]
REF = json.loads((ROOT / "data" / "reference" / "ghilani_example_16_2.json").read_text(encoding="utf-8"))
US_FT = 1200.0 / 3937.0


def ghilani_files(tmp_path):
    pts = ["name,E,N,fixed"] + [f"{k},{v[0]},{v[1]},1" for k, v in REF["control"].items()]
    pts += [f"{k},{v[0]},{v[1]},0" for k, v in REF["approximate"].items()]
    rows = ["id,type,from,to,backsight,value,unit,sigma,a_mm,b_ppm"]
    rows += [f"{i},distance,{f},{t},,{v},usft,,{s * US_FT * 1000:.6f},0" for i, f, t, v, s in REF["distances"]]
    rows += [f"{i},angle,{st},{fo},{b},{v},dms,{s},," for i, b, st, fo, v, s in REF["angles"]]
    rows += [f"{i},azimuth,{f},{t},,{v},dms,{s},," for i, f, t, v, s in REF["azimuths"]]
    p, o = tmp_path / "pts.csv", tmp_path / "obs.csv"
    p.write_text("\n".join(pts) + "\n", encoding="utf-8")
    o.write_text("\n".join(rows) + "\n", encoding="utf-8")
    return p, o


def test_points_csv_aliases_units_and_flags():
    text = "点号;x;y;高程;固定;sigma_E_mm;sigma_N_mm\nA;100;200;10;是;;\nB 2;150;250;;0;5;6\n"
    pts = parse_points(text, "csv")
    assert pts[0] == {"name": "A", "E": 200.0, "N": 100.0, "fixed": True, "elevation_m": 10.0}
    assert pts[1]["name"] == "B 2" and pts[1]["sigma_E"] == pytest.approx(0.005) and pts[1]["fixed"] is False
    math = parse_points("name,x,y\nA,100,200\n", xy="math")
    assert (math[0]["E"], math[0]["N"]) == (100.0, 200.0)
    ft = parse_points("name,E,N,sigma_E\nA,3937,1200,3937\n", unit="usft")
    assert ft[0]["E"] == pytest.approx(1200.0) and ft[0]["N"] == pytest.approx(1200 * US_FT) and ft[0]["sigma_E"] == pytest.approx(1200.0)


def test_points_json_and_all_problems_reported():
    pts = parse_points(json.dumps({"points": [{"Name": "K1", "East": 1, "North": 2, "fixed": True}]}), "json")
    assert pts == [{"name": "K1", "E": 1.0, "N": 2.0, "fixed": True}]
    with pytest.raises(FieldImportError) as exc:
        parse_points("name,E,N,fixed\nA,1,2,maybe\nA,1,2,0\nB,,2,0\nA,3,4,0\n")
    msg = str(exc.value)
    assert "第 2 行" in msg and "maybe" in msg and "第 4 行" in msg and "第 5 行" in msg and "点名重复" in msg
    with pytest.raises(FieldImportError):
        parse_points("E,N\n1,2\n")


def test_ghilani_project_from_generic_files_reproduces_book(tmp_path):
    p, o = ghilani_files(tmp_path)
    db = tmp_path / "g.sqlite"
    summary = create_project(db, p.read_text(), observations_text=o.read_text(), name="Ghilani 16.2",
                             crs="local", unit="usft")
    assert summary["points"] == 4 and summary["fixed"] == 1 and summary["crs"] == "local"
    assert summary["observations"] == {"distance": 6, "angle": 12, "azimuth": 1} and summary["warnings"] == []
    full = REF["published_full"]
    result = run_measured_adjustment(db, test="w")
    initial = result["global_test_initial"]
    assert initial["dof"] == full["redundancy"] and initial["sigma0_hat"] ** 2 == pytest.approx(full["reference_variance"], abs=0.005)
    rejected = [o["id"] for o in result["observations"] if o["status"] == "removed"]
    final = REF["published_without_QTR"]
    assert rejected == ["QTR"] and result["dof"] == final["redundancy"]
    assert result["sigma0_hat"] ** 2 == pytest.approx(final["reference_variance"], abs=5e-4)
    for point in result["points"]:
        if point["name"] in final["stations"]:
            E, N = final["stations"][point["name"]][:2]
            assert point["E"] / US_FT == pytest.approx(E, abs=0.006) and point["N"] / US_FT == pytest.approx(N, abs=0.006)


def test_design_only_topology_any_names_and_zone_prefixed_coordinates(tmp_path):
    pts = "点号,x,y,固定\n控制点A,3800000,38500000,是\nGPS-02,3800000,38501000,1\nP 3,3800800,38500500,0\n"
    obs = "type,from,to,backsight,a_mm,b_ppm,sigma\ndistance,控制点A,P 3,,3,2,\ndistance,GPS-02,P 3,,3,2,\nangle,控制点A,P 3,GPS-02,,,2\n"
    db = tmp_path / "d.sqlite"
    summary = create_project(db, pts, observations_text=obs, crs="epsg:4527")
    assert summary["crs"] == "EPSG:4527" and any("没有观测值" in w for w in summary["warnings"])
    result = store.get_or_compute_result(db, "base")
    p3 = next(p for p in result["points"] if p["name"] == "P 3")
    assert p3["E"] == pytest.approx(38500500.0) and p3["mp_mm"] > 0


def test_create_project_errors(tmp_path):
    db = tmp_path / "x.sqlite"
    with pytest.raises(FieldImportError, match="不存在的点"):
        create_project(db, "name,E,N,fixed\nA,0,0,1\n", observations_text="type,from,to,value\ndistance,A,Z,10\n")
    create_project(db, "name,E,N,fixed\nA,0,0,1\nB,10,0,0\n", observations_text="type,from,to,value\ndistance,A,B,10\n")
    with pytest.raises(FieldImportError, match="已存在"):
        create_project(db, "name,E,N\nA,0,0\n")
    assert any("固定点" in w for w in create_project(db, "name,E,N\nA,0,0\nB,1,1\n", overwrite=True)["warnings"])
    with pytest.raises(FieldImportError, match="编号重复"):
        create_project(db, "name,E,N\nA,0,0\nB,1,1\n", overwrite=True,
                       observations_text="id,type,from,to,value\nd1,distance,A,B,1\nd1,distance,B,A,1\n")


def test_cli_new_then_measured(tmp_path, capsys):
    p, o = ghilani_files(tmp_path)
    db = tmp_path / "cli.sqlite"
    assert main(["new", str(db), "--points", str(p), "--observations", str(o), "--unit", "usft", "--crs", "LOCAL"]) == 0
    assert json.loads(capsys.readouterr().out)["points"] == 4
    assert main(["new", str(db), "--points", str(p)]) == 2 and "已存在" in capsys.readouterr().err
    assert main(["adjust", "--project", str(db), "--measured", "--format", "md"]) == 0
    assert "剔除：QTR" in capsys.readouterr().out


def test_geographic_layers_reject_non_utm_crs_clearly(tmp_path):
    from fastapi.testclient import TestClient
    from ctrlnet.webmap.app import create_app
    p, o = ghilani_files(tmp_path)
    db = tmp_path / "web.sqlite"
    create_project(db, p.read_text(), observations_text=o.read_text(), crs="LOCAL", unit="usft")
    response = TestClient(create_app(db)).get("/api/layers/geographic")
    assert response.status_code == 400 and "LOCAL" in response.json()["detail"]


def test_overwrite_only_replaces_sqlite_and_auto_ids_avoid_given_ids(tmp_path):
    not_db = tmp_path / "points.csv"
    not_db.write_text("name,E,N\nA,0,0\n", encoding="utf-8")
    with pytest.raises(FieldImportError, match="不是 SQLite"):
        create_project(not_db, "name,E,N\nA,0,0\n", overwrite=True)
    assert not_db.read_text(encoding="utf-8").startswith("name")
    db = tmp_path / "p.sqlite"
    obs = "id,type,from,to,value\ndis-2,distance,A,B,1\n,distance,B,A,1\n"
    create_project(db, "name,E,N,fixed\nA,0,0,1\nB,1,0,0\n", observations_text=obs)
    ids = [o["id"] for o in store.load_project(db)["scenarios"][0]["observations"]]
    assert len(set(ids)) == 2 and "dis-2" in ids
