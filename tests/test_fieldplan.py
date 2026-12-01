"""Field observation plan / polar stakeout sheet (ctrlnet.fieldplan): grid → total-station readings.

Independent checks:
* the exact ECEF forward model of tests/test_reduction.py (true geodetic positions → slope distance,
  ellipsoid-normal zenith with refraction, geodetic azimuths) is reproduced from the true grid coordinates;
* round trip: the sheet's raw readings reduced by ctrlnet.reduction give back the grid distances / angles.
"""

from __future__ import annotations

import csv
import io
import json
import shutil
import subprocess
import sys
from math import atan2, degrees, hypot, sin
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ctrlnet.fieldplan import PlanError, dms, observation_plan, plan_csv, plan_markdown, polar_sheet
from ctrlnet.reduction import ReductionOptions, reduce_observations, tm_projection_spec

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
from test_reduction import TRUE, ZETA, _network_files  # noqa: E402

CRS = "EPSG:4547"


def _true_points():
    spec = tm_projection_spec(CRS)
    pts = []
    for n, (lat, lon, h) in TRUE.items():
        e, nn = spec.forward(lat, lon)
        pts.append({"name": n, "E": e, "N": nn, "H": h - ZETA, "fixed": n in ("K1", "K2"), "metadata": {"zeta_m": ZETA}})
    return pts


def test_reproduces_independent_ecef_forward_model(tmp_path):
    _network_files(tmp_path)  # writes obs.csv from the exact ECEF / geodesic forward model (hi 1.52, ht 1.75, k 0.13)
    raw = {(r["from"], r["to"], r["type"]): r for r in csv.DictReader(open(tmp_path / "obs.csv", encoding="utf-8"))}
    pts = _true_points()
    n = 0
    for st, tg in {"K1": ["K2", "K3", "K4"], "K2": ["K3", "K4", "K1"], "K3": ["K4", "K1", "K2"], "K4": ["K1", "K2"]}.items():
        sheet = polar_sheet(pts, st, tg[0], tg, crs=CRS, hi=1.52, ht=1.75)
        assert sheet["notes"] == [] and [r["target"] for r in sheet["rows"]] == tg and sheet["rows"][0]["backsight"]
        d0 = float(raw[(st, tg[0], "direction")]["value"])
        for r in sheet["rows"]:
            d = raw[(st, r["target"], "distance")]
            assert abs(r["slope_m"] - float(d["value"])) < 1e-5, (st, r["target"])        # 0.01 mm on 9–16 km lines
            assert abs(r["zenith_deg"] - float(d["zenith"])) * 3600 < 0.005, (st, r["target"])
            want = (float(raw[(st, r["target"], "direction")]["value"]) - d0) % 360.0
            assert abs(((r["angle_deg"] - want + 180) % 360 - 180) * 3600) < 1e-4
            n += 1
    assert n == 11


def test_round_trip_through_reduction():
    pts = _true_points()
    sheet = polar_sheet(pts, "K3", "K1", ["K2", "K4"], crs=CRS, hi=1.4, ht=2.1,
                        options=ReductionOptions(surface="ellipsoid", refraction_k=0.13))
    obs = []
    for r in sheet["rows"]:
        obs.append({"kind": "distance", "id": r["target"] + "-sz", "from": "K3", "to": r["target"], "value_m": r["slope_m"],
                    "zenith_deg": r["zenith_deg"], "hi_m": 1.4, "ht_m": 2.1})
        obs.append({"kind": "distance", "id": r["target"] + "-h", "from": "K3", "to": r["target"], "value_m": r["horizontal_m"],
                    "hi_m": 1.4, "ht_m": 2.1})
        if not r["backsight"]:
            obs.append({"kind": "angle", "id": r["target"] + "-a", "station": "K3", "rear": "K1", "front": r["target"],
                        "value_deg": r["angle_deg"]})
    red, _ = reduce_observations(pts, obs, CRS, ReductionOptions(surface="ellipsoid", refraction_k=0.13))
    grid = {r["target"]: r for r in sheet["rows"]}
    p = {q["name"]: q for q in pts}
    for o in red:
        tg = o.get("to") or o.get("front")
        if o["kind"] == "distance":
            assert o["value_m"] == pytest.approx(grid[tg]["grid_m"], abs=1e-6), o["id"]
        else:
            t = lambda a: degrees(atan2(p[a]["E"] - p["K3"]["E"], p[a]["N"] - p["K3"]["N"]))  # noqa: E731
            assert ((o["value_deg"] - (t(tg) - t("K1"))) % 360 + 180) % 360 - 180 == pytest.approx(0.0, abs=1e-9)


def test_plane_fallback_and_missing_heights():
    pts = [{"name": "S", "E": 0.0, "N": 0.0, "H": 10.0}, {"name": "B", "E": 0.0, "N": 100.0, "H": 12.0},
           {"name": "T", "E": 100.0, "N": 0.0}]
    sheet = polar_sheet(pts, "S", "B", ["T"], crs="LOCAL", options=ReductionOptions(surface="sealevel"))
    b, t = sheet["rows"]
    assert b["angle_deg"] == 0.0 and t["angle_deg"] == pytest.approx(90.0) and t["grid_bearing_deg"] == pytest.approx(90.0)
    assert t["line_scale"] == 1.0 and t["delta_arcsec"] == 0.0 and t["horizontal_m"] is None
    R = 6371000.0
    c0 = 2 * R * sin(100.0 / (2 * R))  # zero-height chord of the 100 m arc
    assert b["horizontal_m"] == pytest.approx(c0 * (1 + 11.0 / R), rel=1e-13)
    assert b["slope_m"] == pytest.approx(hypot(c0 * (1 + 10 / R) ** 0.5 * (1 + 12 / R) ** 0.5, 2.0), rel=1e-13)
    assert any("横轴墨卡托" in n for n in sheet["notes"]) and any("缺少 T" in n for n in sheet["notes"])
    with pytest.raises(PlanError):
        polar_sheet(pts, "S", "S", ["T"], crs="LOCAL")
    with pytest.raises(PlanError):
        polar_sheet(pts, "S", "B", ["X"], crs="LOCAL")


def test_dms():
    assert dms(0.0) == "0°00′00.0″" and dms(359.99999) == "0°00′00.0″" and dms(65.2975) == "65°17′51.0″"
    assert dms(-90.0) == "270°00′00.0″" and dms(None) == "—" and dms(12.5, 0) == "12°30′00″"


def test_observation_plan_demo_and_exports(tmp_path):
    from ctrlnet.store import get_scenario, load_project
    db = tmp_path / "demo.sqlite"
    shutil.copy(ROOT / "data" / "sample" / "demo_project.sqlite", db)
    sc, pr = get_scenario(db, "dem-all"), load_project(db)
    pts = sc["metadata"].get("editor_points") or pr["points"]
    plan = observation_plan(pts, sc["observations"], crs=pr["crs"], options=ReductionOptions(surface="sealevel"))
    fixed = {p["name"] for p in pts if p.get("fixed")}
    for sheet in plan["stations"]:
        tg = [r["target"] for r in sheet["rows"]]
        assert sheet["rows"][0]["backsight"] and sheet["rows"][0]["angle_deg"] == 0.0
        assert sheet["backsight"] in fixed or not (set(tg) & fixed)
    # every observed angle of the scenario equals the sheet's reading + arc-to-chord (grid angle)
    rows = {(s["station"], r["target"]): r for s in plan["stations"] for r in s["rows"]}
    checked = 0
    for o in sc["observations"]:
        rear, front = o.get("backsight", o.get("rear")), o.get("foresight", o.get("front"))
        if (o.get("kind") or o.get("type")) == "angle" and (o["station"], rear) in rows and (o["station"], front) in rows:
            a, b = rows[(o["station"], front)], rows[(o["station"], rear)]
            grid_angle = (a["grid_bearing_deg"] - b["grid_bearing_deg"]) % 360
            assert ((grid_angle - o["value_deg"] + 180) % 360 - 180) * 3600 == pytest.approx(0.0, abs=1e-6)
            field = (a["angle_deg"] - b["angle_deg"]) % 360
            assert ((field - grid_angle + 180) % 360 - 180) * 3600 == pytest.approx(-(a["delta_arcsec"] - b["delta_arcsec"]), abs=1e-6)
            checked += 1
    assert checked > 10
    text = plan_csv(plan)
    parsed = list(csv.DictReader(io.StringIO(text)))
    assert len(parsed) == plan["n_rows"] and parsed[0]["angle_from_bs_dms"] == "0°00′00.0″"
    assert "## 测站 " in plan_markdown(plan)


def test_api_and_cli(tmp_path):
    from ctrlnet.webmap.app import create_app
    db = tmp_path / "demo.sqlite"
    shutil.copy(ROOT / "data" / "sample" / "demo_project.sqlite", db)
    with TestClient(create_app(db)) as client:
        r = client.get("/api/plan?scenario=dem-all")
        assert r.status_code == 200 and r.json()["mode"] == "plan" and r.json()["surface"] == "sealevel"
        s = client.get("/api/plan?scenario=dem-all&station=P1&backsight=P2&targets=P3,P5&hi=1.5&ht=1.8").json()
        rows = s["stations"][0]["rows"]
        assert s["mode"] == "stakeout" and [x["target"] for x in rows] == ["P2", "P3", "P5"]
        plan_rows = {x["target"]: x for x in r.json()["stations"][0]["rows"]} if r.json()["stations"][0]["station"] == "P1" else {}
        if plan_rows:  # same station / backsight: identical angles; the heights only change distances & zenith
            assert rows[1]["angle_deg"] == pytest.approx(plan_rows["P3"]["angle_deg"], abs=1e-12)
        c = client.get("/api/plan?scenario=dem-all&format=csv")
        assert c.status_code == 200 and c.text.lstrip("\ufeff").startswith("station,backsight,target")
        assert "attachment" in c.headers["content-disposition"]
        assert client.get("/api/plan?scenario=dem-all&format=md").text.startswith("# 外业观测计划")
        assert client.get("/api/plan?scenario=dem-all&station=P1").status_code == 422           # no backsight
        assert client.get("/api/plan?scenario=dem-all&station=P1&backsight=P1").status_code == 422
        assert client.get("/api/plan?scenario=dem-all&station=P1&backsight=ZZ").status_code == 422
        assert client.get("/api/plan?scenario=dem-all&k=2").status_code == 422
    env = {"PYTHONPATH": str(ROOT / "src"), "PATH": ""}
    run = subprocess.run([sys.executable, "-m", "ctrlnet", "plan", "--project", str(db), "--scenario", "dem-all",
                          "--station", "P1", "--backsight", "P2", "--format", "json"], capture_output=True, text=True,
                         cwd=ROOT, env=env)
    assert run.returncode == 0, run.stderr
    assert json.loads(run.stdout)["stations"][0]["rows"][0]["target"] == "P2"
    bad = subprocess.run([sys.executable, "-m", "ctrlnet", "plan", "--project", str(db), "--station", "P1"],
                         capture_output=True, text=True, cwd=ROOT, env=env)
    assert bad.returncode == 2 and "后视" in bad.stderr
