"""GB/T 18314 Table 3 side-count caps, Table 2 mean lengths, and time-based session inference."""

from __future__ import annotations

import json
import subprocess
import sys
from math import sqrt
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ctrlnet.closures import (
    GNSS_ASYNC_N_MAX,
    GNSS_MEAN_LENGTH_KM,
    ClosureError,
    closures_markdown,
    gnss_closures,
    infer_sessions,
    network_shape,
)
from ctrlnet.fieldio import parse_observations

ROOT = Path(__file__).resolve().parents[1]


def _ring(n, length=1000.0, bump=None):
    """Regular n-gon in the XY plane with given side length (m). Optional (edge_index, axis, mm) bump."""
    pts, rows = [], []
    from math import cos, pi, sin
    radius = length / (2 * sin(pi / n))
    for i in range(n):
        name = chr(ord("A") + i)
        x, y = radius * cos(2 * pi * i / n), radius * sin(2 * pi * i / n)
        pts.append({"name": name, "x": x, "y": y, "z": 0.0, "fixed": i == 0})
    for i in range(n):
        a, b = pts[i]["name"], pts[(i + 1) % n]["name"]
        dx = pts[(i + 1) % n]["x"] - pts[i]["x"]
        dy = pts[(i + 1) % n]["y"] - pts[i]["y"]
        if bump and bump[0] == i:
            if bump[1] == 0:
                dx += bump[2] / 1000.0
            else:
                dy += bump[2] / 1000.0
        rows.append({"id": a + b, "from": a, "to": b, "dX": dx, "dY": dy, "dZ": 0.0})
    return pts, rows


def test_table3_caps_match_verified_coefficients():
    assert GNSS_ASYNC_N_MAX == {"B": 6, "C": 6, "D": 8, "E": 10}
    assert GNSS_MEAN_LENGTH_KM["2009"] == {"B": 50.0, "C": 20.0, "D": 5.0, "E": 3.0}
    assert GNSS_MEAN_LENGTH_KM["2024"] == {"B": 50.0, "C": 15.0, "D": 5.0, "E": 2.0}


def test_async_loop_side_count_by_grade():
    pts, rows = _ring(7)  # one 7-edge independent loop
    # no grade: n listed, not failed
    res = gnss_closures(pts, rows, a_mm=5, b_ppm=0)
    lp = next(x for x in res["loops"] if x["kind"] == "loop")
    assert lp["n"] == 7 and lp["n_limit"] is None and lp["n_ok"] is None and lp["ok"]
    # B and C cap at 6
    for g in ("B", "C"):
        r = gnss_closures(pts, rows, a_mm=5, b_ppm=0, gnss_grade=g)
        lp = next(x for x in r["loops"] if x["kind"] == "loop")
        assert lp["n_limit"] == 6 and lp["n_ok"] is False and lp["w_ok"] is True and not lp["ok"]
        assert r["n_failed"] == 1
        md = closures_markdown({"networks": [r]})
        assert "边数 7＞6" in md and "表 3" in md
    # D cap 8, E cap 10: 7 is ok
    for g, cap in (("D", 8), ("E", 10)):
        r = gnss_closures(pts, rows, a_mm=5, b_ppm=0, gnss_grade=g)
        lp = next(x for x in r["loops"] if x["kind"] == "loop")
        assert lp["n_limit"] == cap and lp["n_ok"] is True and lp["ok"]
    # 6-edge at B is ok (应不大于, inclusive)
    pts6, rows6 = _ring(6)
    r = gnss_closures(pts6, rows6, a_mm=5, b_ppm=0, gnss_grade="B")
    lp = next(x for x in r["loops"] if x["kind"] == "loop")
    assert lp["n"] == 6 and lp["n_ok"] and lp["ok"]
    # 9-edge fails D, passes E; 11-edge fails E
    for n, g, expect_ok in ((8, "D", True), (9, "D", False), (10, "E", True), (11, "E", False)):
        p, b = _ring(n)
        r = gnss_closures(p, b, a_mm=5, b_ppm=0, gnss_grade=g)
        lp = next(x for x in r["loops"] if x["kind"] == "loop")
        assert lp["n"] == n and lp["n_ok"] is expect_ok and lp["ok"] is expect_ok, (n, g, lp)


def test_2024_does_not_fail_routes_on_table3_but_2009_does():
    # a 7-edge route between two known points (a line of 8 points, ends fixed)
    pts = [{"name": chr(ord("A") + i), "x": 1000.0 * i, "y": 0.0, "z": 0.0, "fixed": i in (0, 7)} for i in range(8)]
    rows = [{"id": f"S{i}", "from": chr(ord("A") + i), "to": chr(ord("A") + i + 1),
             "dX": 1000.0, "dY": 0.0, "dZ": 0.0} for i in range(7)]
    r24 = gnss_closures(pts, rows, a_mm=5, b_ppm=0, gnss_grade="B", edition="2024")
    rt = next(x for x in r24["loops"] if x["kind"] == "route")
    assert rt["n"] == 7 and rt["n_limit"] is None and rt["n_ok"] is None and rt["ok"]
    assert "未写附合路线" in (rt["n_limit_source"] or "")
    r09 = gnss_closures(pts, rows, a_mm=5, b_ppm=0, gnss_grade="B", edition="2009")
    rt = next(x for x in r09["loops"] if x["kind"] == "route")
    assert rt["n_limit"] == 6 and rt["n_ok"] is False and not rt["ok"]
    # custom cap applies to the route under both editions
    rcu = gnss_closures(pts, rows, a_mm=5, b_ppm=0, edition="2024", max_async_n=5)
    rt = next(x for x in rcu["loops"] if x["kind"] == "route")
    assert rt["n_limit"] == 5 and rt["n_ok"] is False and "自定义" in rt["n_limit_source"]


def test_grade_a_and_unknown():
    pts, rows = _ring(7)
    r = gnss_closures(pts, rows, a_mm=5, b_ppm=0, gnss_grade="A")
    lp = next(x for x in r["loops"] if x["kind"] == "loop")
    assert lp["n_limit"] is None and lp["ok"]
    assert any("GB/T 28588" in n for n in r["shape"]["notes"])
    with pytest.raises(ClosureError):
        gnss_closures(pts, rows, gnss_grade="F")


def test_mean_length_table2_and_span_advice():
    # three 17 km sides (equilateral)
    pts, rows = _ring(3, length=17_000.0)
    sh09 = gnss_closures(pts, rows, a_mm=5, b_ppm=0, gnss_grade="C", edition="2009")["shape"]
    sh24 = gnss_closures(pts, rows, a_mm=5, b_ppm=0, gnss_grade="C", edition="2024")["shape"]
    assert sh09["nominal_mean_km"] == 20 and sh09["mean_ok"] is True  # 17 ≤ 20
    assert sh24["nominal_mean_km"] == 15 and sh24["mean_ok"] is False  # 17 > 15
    assert sh24["n_warnings"] >= 1
    # custom mean cap
    sh = gnss_closures(pts, rows, a_mm=5, b_ppm=0, mean_length_km=10)["shape"]
    assert sh["nominal_mean_km"] == 10 and sh["mean_ok"] is False
    # long/short span: sides 3, 2, 1 km — mean 2, max=3 <= 2*mean, min=1 < (2/3)*mean
    pts = [{"name": "A", "x": 0, "y": 0, "z": 0, "fixed": True},
           {"name": "B", "x": 3000, "y": 0, "z": 0, "fixed": False},
           {"name": "C", "x": 1000, "y": 0, "z": 0, "fixed": False}]  # sides AB=3, AC=1, BC=2 km? C at 1000 → AC=1, BC=2, AB=3
    rows = [{"id": "AB", "from": "A", "to": "B", "dX": 3000, "dY": 0, "dZ": 0},
            {"id": "AC", "from": "A", "to": "C", "dX": 1000, "dY": 0, "dZ": 0},
            {"id": "BC", "from": "B", "to": "C", "dX": -2000, "dY": 0, "dZ": 0}]
    r24 = gnss_closures(pts, rows, a_mm=5, b_ppm=0, edition="2024")
    sh = r24["shape"]
    assert sh["mean_km"] == pytest.approx(2.0)  # (3+1+2)/3
    assert sh["max_km"] == pytest.approx(3.0) and sh["min_km"] == pytest.approx(1.0)
    assert sh["max_span_ok"] is True  # 3 <= 2*2
    assert sh["min_span_ok"] is False  # 1 < 2/3*2
    r09 = gnss_closures(pts, rows, a_mm=5, b_ppm=0, edition="2009")
    assert r09["shape"]["min_span_ok"] is None  # 2009 has no 2/3 rule
    # a path of unique sides 10, 1, 1 km (triangle inequality would forbid this as a 3-cycle):
    # mean 4 km, 2×mean = 8 km, longest 10 km 不宜
    pts2 = [{"name": n, "x": x, "y": 0, "z": 0, "fixed": n == "A"}
            for n, x in (("A", 0), ("B", 10000), ("C", 11000), ("D", 12000))]
    rows2 = [{"id": "AB", "from": "A", "to": "B", "dX": 10000, "dY": 0, "dZ": 0},
             {"id": "BC", "from": "B", "to": "C", "dX": 1000, "dY": 0, "dZ": 0},
             {"id": "CD", "from": "C", "to": "D", "dX": 1000, "dY": 0, "dZ": 0}]
    sh = gnss_closures(pts2, rows2, a_mm=5, b_ppm=0, edition="2024")["shape"]
    assert sh["mean_km"] == pytest.approx(4.0)
    assert sh["max_km"] == pytest.approx(10) and sh["max_span_ok"] is False  # 10 > 2*4


def test_infer_sessions_by_overlapping_times():
    rows = [
        {"id": "AB", "from": "A", "to": "B", "start": "2024-06-01 10:00:00", "end": "2024-06-01 11:00:00"},
        {"id": "AC", "from": "A", "to": "C", "start": "2024-06-01 10:30:00", "end": "2024-06-01 11:30:00"},
        {"id": "BC", "from": "B", "to": "C", "start": "2024-06-01 10:00:00", "end": "2024-06-01 11:00:00"},
        {"id": "DE", "from": "D", "to": "E", "start": "2024-06-01 12:00:00", "end": "2024-06-01 13:00:00"},
        {"id": "EF", "from": "E", "to": "F", "start": "2024-06-01 12:30:00", "end": "2024-06-01 13:30:00"},
        {"id": "GH", "from": "G", "to": "H", "start": "2024-06-01 15:00:00"},  # incomplete
    ]
    out, meta = infer_sessions(rows)
    by = {r["id"]: r["session"] for r in out if r.get("session")}
    assert by["AB"] == by["AC"] == by["BC"] == "T1"
    assert by["DE"] == by["EF"] == "T2"
    assert "GH" not in by and meta["n_incomplete_times"] == 1 and meta["n_sessions"] == 2
    # pre-labelled row is not overwritten
    rows[0]["session"] = "S-keep"
    out, _ = infer_sessions(rows)
    assert out[0]["session"] == "S-keep" and out[1]["session"] == "T1"


def test_closures_infer_times_into_sync_loops():
    # same geometry as a 3-receiver session, times overlap, no session column
    pts = [{"name": n, "x": x, "y": y, "z": 0.0, "fixed": n == "A"}
           for n, x, y in (("A", 0, 0), ("B", 1000, 0), ("C", 1000, 1000))]
    rows = [{"id": a + b, "from": a, "to": b, "dX": dx, "dY": dy, "dZ": 0.0,
             "start": "2024-01-01T08:00:00", "end": "2024-01-01T10:00:00"}
            for a, b, dx, dy in (("A", "B", 1000, 0), ("B", "C", 0, 1000), ("C", "A", -1000, -1000))]
    res = gnss_closures(pts, rows, a_mm=5, b_ppm=0)
    assert res["n_sync_loops"] == 1 and res["n_loops"] == 0
    assert res["sessions"]["inferred"]["n_sessions"] == 1
    assert "按观测起止时间" in res["sessions"]["note"]
    # can be disabled
    off = gnss_closures(pts, rows, a_mm=5, b_ppm=0, infer_session=False)
    assert off["n_sync_loops"] == 0 and off["n_loops"] == 1 and "没有 session" in off["sessions"]["note"]


def test_csv_import_infers_and_keeps_times(tmp_path):
    csv = "\n".join([
        "id,type,from,to,dx,dy,dz,sigma_x_mm,sigma_y_mm,sigma_z_mm,start,end",
        "AB,gnss3d,A,B,1000,0,0,5,5,5,2024-01-01 08:00:00,2024-01-01 10:00:00",
        "BC,gnss3d,B,C,0,1000,0,5,5,5,2024-01-01 08:30:00,2024-01-01 10:30:00",
        "CA,gnss3d,C,A,-1000,-1000,0,5,5,5,2024-01-01 08:00:00,2024-01-01 10:00:00",
    ]) + "\n"
    rows = parse_observations(csv, "csv", require_value=True)
    assert all(r.get("session") == "T1" for r in rows)
    assert all(r.get("session_source") == "inferred" for r in rows)
    assert rows[0]["start"].startswith("2024-01-01")
    from ctrlnet.fieldio import create_project
    from ctrlnet.store import snapshot
    pts = "name,ecef_x,ecef_y,ecef_z,fixed_3d\nA,0,0,0,1\nB,1000,0,0,0\nC,1000,1000,0,0\n"
    db = tmp_path / "t.sqlite"
    create_project(db, pts, observations_text=csv, name="times", crs="LOCAL")
    payload = snapshot(db, None)["payload"]
    assert {r.get("session") for r in payload["observations"]} == {"T1"}
    assert all(r.get("start") and r.get("end") for r in payload["observations"])
    # CLI --gnss-grade
    net = tmp_path / "n.json"
    pts7, rows7 = _ring(7)
    net.write_text(json.dumps({"type": "gnss3d", "points": pts7, "baselines": rows7}))
    out = subprocess.run([sys.executable, "-m", "ctrlnet.cli", "closures", str(net), "--gnss-a", "5", "--gnss-b", "0",
                          "--gnss-grade", "B", "--format", "json"], capture_output=True, text=True,
                         env={"PYTHONPATH": str(ROOT / "src"), "PATH": "/usr/bin:/bin"}, cwd=ROOT)
    assert out.returncode == 0, out.stderr
    data = json.loads(out.stdout)
    lp = next(x for x in data["networks"][0]["loops"] if x["kind"] == "loop")
    assert lp["n"] == 7 and lp["n_ok"] is False


def test_api_grade_and_session_hint(tmp_path):
    from ctrlnet.fieldio import create_project
    from ctrlnet.webmap.app import create_app
    pts, rows = _ring(7)
    pts_csv = "name,ecef_x,ecef_y,ecef_z,fixed_3d\n" + "\n".join(
        f"{p['name']},{p['x']},{p['y']},{p['z']},{int(p['fixed'])}" for p in pts) + "\n"
    obs_csv = "id,type,from,to,dx,dy,dz,sigma_x_mm,sigma_y_mm,sigma_z_mm\n" + "\n".join(
        f"{r['id']},gnss3d,{r['from']},{r['to']},{r['dX']},{r['dY']},{r['dZ']},5,5,5" for r in rows) + "\n"
    db = tmp_path / "g.sqlite"
    create_project(db, pts_csv, observations_text=obs_csv, name="ring7", crs="LOCAL")
    with TestClient(create_app(db)) as client:
        page = client.get("/").text
        assert "closure-session-hint" in page and "session" in page
        assert "closure-gnss-grade" in page and 'id="measured-import"' in page
        assert "可选 session" in page
        r = client.get("/api/closures?gnss_a=5&gnss_b=0")
        assert r.status_code == 200 and r.json()["networks"][0]["loops"][0]["n_ok"] is None
        r = client.get("/api/closures?gnss_a=5&gnss_b=0&gnss_grade=B&edition=2024")
        net = r.json()["networks"][0]
        assert net["table3"]["n_max"] == 6 and net["n_failed"] == 1
        assert "没有 session" in net["sessions"]["note"]
        bad = client.get("/api/closures?edition=2018")
        assert bad.status_code == 422
