"""Field observation import (CSV / JSON / Leica GSI) and measured-result export (CSV / GeoJSON / DXF)."""
from __future__ import annotations

import json
import shutil
from math import atan2, cos, degrees, hypot, radians, sin
from pathlib import Path

import pytest

from ctrlnet.cli import main as cli_main
from ctrlnet.fieldio import (
    FieldImportError, export_measured, export_project_measured, import_observations, merge_observations,
    parse_angle, parse_csv, parse_gsi, parse_json,
)
from ctrlnet.measured import run_measured_adjustment
from ctrlnet.store import get_scenario, save_project, snapshot

REF = Path(__file__).resolve().parents[1] / "data" / "reference" / "ghilani_example_16_2.json"


def _ghilani_points():
    ref = json.loads(REF.read_text(encoding="utf-8"))
    pts = [{"name": "Q", "E": 1000.0, "N": 1000.0, "fixed": True}]
    pts += [{"name": k, "E": v[0], "N": v[1]} for k, v in ref["approximate"].items()]
    return ref, pts


def _ghilani_csv(ref) -> str:
    lines = ["type,id,from,backsight,to,value,unit,sigma,a_mm,b_ppm"]
    for i, f, t, v, s in ref["distances"]:
        lines.append(f"distance,{i},{f},,{t},{v},usft,,{s * 1000 * 1200 / 3937},0")
    for i, b, st, f, v, s in ref["angles"]:
        lines.append(f"angle,{i},{st},{b},{f},{v.replace(' ', '-')},dms,{s},,")
    for i, f, t, v, s in ref["azimuths"]:
        lines.append(f"azimuth,{i},{f},,{t},\"{v.split()[0]}°{v.split()[1]}'{v.split()[2]}\"\"\",dms,{s},,")
    return "\n".join(lines) + "\n"


def test_parse_angle_forms():
    assert parse_angle("38 48 50.7") == pytest.approx(38 + 48 / 60 + 50.7 / 3600)
    assert parse_angle("38-48-50.7") == parse_angle("38°48'50.7\"") == parse_angle("38 48 50.7")
    assert parse_angle("38.48507") == pytest.approx(38 + 48 / 60 + 50.7 / 3600, abs=1e-9)
    assert parse_angle("100", "gon") == pytest.approx(90.0)
    assert parse_angle("1.5707963267948966", "rad") == pytest.approx(90.0)
    assert parse_angle("12.5", "deg") == 12.5
    with pytest.raises(ValueError):
        parse_angle("10 61 00")


def test_csv_import_reproduces_ghilani_example(tmp_path):
    """Importing the textbook data as a field CSV (US survey feet, DMS) gives the published result."""
    ref, pts = _ghilani_points()
    path = tmp_path / "g.sqlite"
    save_project(path, {"id": "g", "name": "g", "points": pts, "observations": []})
    summary = import_observations(path, None, _ghilani_csv(ref), "csv", mode="replace")
    assert summary["imported"] == 19 and summary["observations"] == 19
    result = run_measured_adjustment(path)
    assert result["snooping"]["removed"] == ["QTR"]
    assert result["sigma0_hat"] ** 2 == pytest.approx(0.1243, abs=0.00006)
    R = {p["name"]: p for p in result["points"]}["R"]
    # distances were converted from US ft to metres on import while Q stays at (1000, 1000) and the
    # azimuth fixes orientation, so the network is the book's scaled by 1200/3937 about Q
    # (book R = 1003.06, 2640.01 ft; 0.01 ft rounding = 0.003 m)
    assert R["E"] == pytest.approx(1000 + (1003.06 - 1000) * 1200 / 3937, abs=0.004)
    assert R["N"] == pytest.approx(1000 + (2640.01 - 1000) * 1200 / 3937, abs=0.004)


def test_csv_errors_are_listed():
    with pytest.raises(FieldImportError) as exc:
        parse_csv("type,from,to,value\ndistance,A,B,-1\nangle,A,B,10 00 00\nfoo,A,B,1\n")
    text = str(exc.value)
    assert "第 2 行" in text and "第 3 行" in text and "第 4 行" in text
    with pytest.raises(FieldImportError):
        parse_csv("from,to\nA,B\n")


def test_semicolon_csv_and_json():
    obs = parse_csv("type;from;to;value;unit\ndistance;A;B;100,5;m\ndirection;A;B;10.5;deg\n")
    assert obs[0]["value_m"] == 100.5 and obs[1]["value_deg"] == 10.5 and obs[1]["kind"] == "direction"
    data = parse_json(json.dumps({"observations": [{"kind": "distance", "from": "A", "to": "B", "value_m": 3.0}]}))
    assert data[0]["value_m"] == 3.0
    with pytest.raises(FieldImportError):
        parse_json('[{"kind": "gnss"}]')


def test_merge_by_id_then_geometry():
    existing = [{"id": "d1", "kind": "distance", "from": "A", "to": "B", "a_m": 0.002, "b_ppm": 2.0},
                {"id": "a1", "kind": "angle", "backsight": "B", "station": "A", "foresight": "C", "sigma_arcsec": 2.0}]
    imported = [{"kind": "distance", "from": "B", "to": "A", "value_m": 10.0},  # matched by geometry (reversed)
                {"id": "a1", "kind": "angle", "backsight": "B", "station": "A", "foresight": "C", "value_deg": 45.0},
                {"kind": "distance", "from": "A", "to": "C", "value_m": 7.0}]
    merged, summary = merge_observations(existing, imported)
    assert summary == {"mode": "merge", "updated": 2, "added": 1, "unchanged": 0}
    assert merged[0]["value_m"] == 10.0 and merged[0]["a_m"] == 0.002 and merged[1]["value_deg"] == 45.0
    assert merged[2]["to"] == "C"
    with pytest.raises(FieldImportError, match="d1"):
        merge_observations(existing, [{"id": "d1", "kind": "distance", "from": "A", "to": "C", "value_m": 1.0}])


def _gsi_word(wi: str, unit: str, value: int | str, wide: bool) -> str:
    width = 16 if wide else 8
    sign = "-" if isinstance(value, int) and value < 0 else "+"
    data = str(abs(value)) if isinstance(value, int) else str(value)
    return f"{wi}..{'0' if wi in ('31', '32') else '1'}{unit}{sign}{data.rjust(width, '0')}"


def _synthetic_gsi(coords, setups, orientation_deg, wide=False):
    """Leica GSI lines generated from known coordinates: setups + face I/II pointings."""
    lines = []
    for stn, targets in setups:
        e, n = coords[stn]
        lines.append(" ".join([f"110001+{stn.rjust(16 if wide else 8, '0')}",
                               _gsi_word("84", "0", round(e * 1000), wide), _gsi_word("85", "0", round(n * 1000), wide)]))
        for tgt in targets:
            te, tn = coords[tgt]
            az = degrees(atan2(te - e, tn - n))
            hz = (az - orientation_deg[stn]) % 360.0
            hd = hypot(te - e, tn - n)
            zen = 92.0
            sd = hd / sin(radians(zen))
            for face in (1, 2):
                h = hz if face == 1 else (hz + 180.0) % 360.0
                z = zen if face == 1 else 360.0 - zen
                lines.append(" ".join([f"110002+{tgt.rjust(16 if wide else 8, '0')}",
                                       _gsi_word("21", "2", round(h / 0.9 * 100000), wide),
                                       _gsi_word("22", "2", round(z / 0.9 * 100000), wide),
                                       _gsi_word("31", "0", round(sd * 1000), wide)]))
    return "\n".join(lines) + "\n"


@pytest.mark.parametrize("wide", [False, True])
def test_gsi_import_and_adjust(tmp_path, wide):
    coords = {"P1": (500.0, 500.0), "P2": (800.0, 520.0), "P3": (650.0, 760.0), "P4": (430.0, 700.0)}
    setups = [("P1", ["P2", "P3", "P4"]), ("P2", ["P3", "P1"]), ("P3", ["P4", "P1", "P2"])]
    text = _synthetic_gsi(coords, setups, {"P1": 37.5, "P2": 201.25, "P3": 300.0}, wide=wide)
    obs = parse_gsi(text, a_mm=2.0, b_ppm=2.0, sigma_arcsec=1.0)
    assert sum(o["kind"] == "direction" for o in obs) == 8 and sum(o["kind"] == "distance" for o in obs) == 8
    d12 = next(o for o in obs if o["id"] == "gsi1-P1-P2-hd")
    assert d12["value_m"] == pytest.approx(hypot(300, 20), abs=0.0015)  # slope reduced with zenith; mm rounding
    path = tmp_path / "gsi.sqlite"
    pts = [{"name": k, "E": v[0] + (0.0 if k in ("P1", "P2") else 0.3), "N": v[1] - (0.0 if k in ("P1", "P2") else 0.2),
            "fixed": k in ("P1", "P2")} for k, v in coords.items()]
    save_project(path, {"id": "gsi", "name": "gsi", "points": pts, "observations": []})
    gsi_file = tmp_path / "field.gsi"
    gsi_file.write_text(text, encoding="utf-8")
    assert cli_main(["import", str(gsi_file), "--project", str(path), "--mode", "replace", "--a-mm", "2", "--b-ppm", "2",
                     "--sigma", "1"]) == 0
    result = run_measured_adjustment(path)
    got = {p["name"]: (p["E"], p["N"]) for p in result["points"]}
    for name in ("P3", "P4"):
        assert got[name][0] == pytest.approx(coords[name][0], abs=0.002)
        assert got[name][1] == pytest.approx(coords[name][1], abs=0.002)
    assert result["snooping"]["removed"] == []


def test_gsi_errors():
    with pytest.raises(FieldImportError):
        parse_gsi("110002+0000000A 21.102+05013520\n")  # pointing before any setup
    with pytest.raises(FieldImportError):
        parse_gsi("")


def test_import_rejects_unknown_points_and_locked_scenario(tmp_path):
    path = tmp_path / "p.sqlite"
    save_project(path, {"id": "p", "name": "p", "points": [{"name": "A", "E": 0, "N": 0, "fixed": True},
                                                            {"name": "B", "E": 10, "N": 0}], "observations": []})
    with pytest.raises(FieldImportError, match="Z"):
        import_observations(path, None, "type,from,to,value\ndistance,A,Z,5\n", "csv")
    sid = get_scenario(path, "base")["id"]
    assert import_observations(path, sid, "type,from,to,value\ndistance,A,B,10.001\n", "csv")["added"] == 1


def _adjusted_project(tmp_path):
    ref, pts = _ghilani_points()
    path = tmp_path / "g.sqlite"
    save_project(path, {"id": "g", "name": "g", "crs": "LOCAL:US-ft", "points": pts, "observations": []})
    import_observations(path, None, _ghilani_csv(ref), "csv", mode="replace")
    return path


def test_exports_csv_geojson_dxf(tmp_path):
    path = _adjusted_project(tmp_path)
    content, media, suffix = export_project_measured(path, None, "csv")
    lines = content.splitlines()
    assert lines[0].startswith("name,fixed,E,N") and len(lines) == 5 and suffix == "csv"
    obs_csv = export_project_measured(path, None, "obs-csv")[0].splitlines()
    assert len(obs_csv) == 20
    qtr = next(l for l in obs_csv if l.startswith("QTR,"))
    assert qtr.endswith(",removed")
    gj = json.loads(export_project_measured(path, None, "geojson")[0])
    kinds = [f["properties"]["kind"] for f in gj["features"]]
    assert kinds.count("station") == 4 and kinds.count("angle") == 12 and kinds.count("distance") == 6
    assert kinds.count("azimuth") == 1 and gj["crs"]["properties"]["name"] == "LOCAL:US-ft"
    angle = next(f for f in gj["features"] if f["properties"].get("id") == "QTR")
    assert angle["geometry"]["type"] == "LineString" and len(angle["geometry"]["coordinates"]) == 3
    assert angle["properties"]["status"] == "removed"
    dxf = export_project_measured(path, None, "dxf")[0]
    pairs = dxf.splitlines()
    assert pairs[0].strip() == "0" and pairs[1] == "SECTION" and pairs[-1] == "EOF" and len(pairs) % 2 == 0
    entities = [pairs[i + 1] for i in range(0, len(pairs), 2) if pairs[i].strip() == "0"]
    # 4 point labels + 1 error-ellipse scale note; ellipses: 3 free points × (standard, 95 %) + relative ones
    assert entities.count("POINT") == 4 and entities.count("TEXT") == 5
    assert entities.count("POLYLINE") >= 6 and entities.count("POLYLINE") == entities.count("SEQEND")
    assert entities.count("LINE") == 6 + 12 * 2 + 1
    assert "OBS_REMOVED" in dxf and "AC1009" in dxf
    with pytest.raises(FieldImportError):
        export_measured({}, {}, "shp")


def test_dxf_parses_with_ezdxf_if_available(tmp_path):
    ezdxf = pytest.importorskip("ezdxf")
    path = _adjusted_project(tmp_path)
    out = tmp_path / "m.dxf"
    out.write_text(export_project_measured(path, None, "dxf")[0], encoding="ascii")
    doc = ezdxf.readfile(out)
    assert len(doc.modelspace().query("LINE")) == 31


def test_cli_and_api_exports(tmp_path, capsys):
    path = _adjusted_project(tmp_path)
    out = tmp_path / "r.geojson"
    assert cli_main(["adjust", "--project", str(path), "--measured", "--format", "geojson", "--out", str(out)]) == 0
    assert json.loads(out.read_text(encoding="utf-8"))["type"] == "FeatureCollection"
    with pytest.raises(SystemExit):
        cli_main(["adjust", "--project", str(path), "--format", "csv"])  # dxf / geojson / ellipse-csv: a-priori ellipses
    bad = tmp_path / "bad.csv"
    bad.write_text("type,from,to,value\ndistance,A,B,1\n", encoding="utf-8")
    assert cli_main(["import", str(bad), "--project", str(path)]) == 2
    assert "不存在的点" in capsys.readouterr().err


def test_web_import_and_export(tmp_path):
    from fastapi.testclient import TestClient
    from ctrlnet.webmap.app import create_app
    ref, pts = _ghilani_points()
    path = tmp_path / "web.sqlite"
    save_project(path, {"id": "w", "name": "w", "points": pts, "observations": [
        {"id": "seed", "kind": "distance", "from": "Q", "to": "R", "value_m": 1.0}]})
    client = TestClient(create_app(project_path=path, tiles_dir=tmp_path))
    r = client.post("/api/observations/import", json={"text": _ghilani_csv(ref), "filename": "obs.csv", "mode": "replace"})
    assert r.status_code == 200, r.text
    assert r.json()["observations"] == 19
    assert client.get("/api/adjust/measured").json()["snooping"]["removed"] == ["QTR"]
    for fmt, media in (("csv", "text/csv"), ("obs-csv", "text/csv"), ("geojson", "application/geo+json"), ("dxf", "application/dxf")):
        resp = client.get(f"/api/adjust/measured?format={fmt}")
        assert resp.status_code == 200 and resp.headers["content-type"].startswith(media)
        assert "attachment" in resp.headers["content-disposition"]
    bad = client.post("/api/observations/import", json={"text": "type,from,to,value\ndistance,Q,ZZ,5\n"})
    assert bad.status_code == 422 and "ZZ" in bad.json()["detail"]
    assert client.post("/api/observations/import", json={"text": ""}).status_code == 422
    assert client.post("/api/observations/import", json={"text": "x", "format": "shp"}).status_code == 422
