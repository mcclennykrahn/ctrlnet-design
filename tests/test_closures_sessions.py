"""GNSS 同步环 / 异步环 split by observation session (GB/T 18314) and levelling 山区 limits (GB/T 12898 表 9).

Reference examples are exact hand-built geometries (sigma = 5 mm, b = 0), so every limit is a closed form:
  同步 (附录 F, n = 3):  W_X,Y,Z ≤ √3/5·σ = 1.7321 mm,  W_S ≤ 3/5·σ = 3.0000 mm
  异步 (n = 6):          W_X,Y,Z ≤ 3√6·σ = 36.742 mm (GB 50026: 2√6·σ = 24.495 mm),  W_S ≤ 3√18·σ = 63.640 mm
  水准 山区:             三等 ±15√L, 四等 ±25√L; per station ±15/√16·√n = ±3.75√n
"""

from __future__ import annotations

import json
import subprocess
import sys
from math import sqrt
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ctrlnet.closures import ClosureError, closures_from_payload, closures_markdown, gnss_closures, leveling_closures

ROOT = Path(__file__).resolve().parents[1]
P = {"A": (0.0, 0.0, 0.0), "B": (1000.0, 0.0, 0.0), "C": (2000.0, 0.0, 0.0), "D": (3000.0, 0.0, 0.0),
     "E": (3000.0, 1000.0, 0.0), "F": (2000.0, 1000.0, 0.0)}
SESSIONS = {"S1": ["AB", "AC", "AD", "BC", "BD", "CD"], "S2": ["DE", "DF", "EF"], None: ["AF"]}


def _points():
    return [{"name": n, "x": v[0], "y": v[1], "z": v[2], "fixed": n == "A"} for n, v in P.items()]


def _baselines(bump=None, sessions=True):
    rows = []
    for sess, pairs in SESSIONS.items():
        for pr in pairs:
            a, b = pr
            d = [P[b][i] - P[a][i] for i in range(3)]
            if bump and bump[0] == pr:
                d[bump[1]] += bump[2] / 1000.0
            row = {"id": pr, "from": a, "to": b, "dX": d[0], "dY": d[1], "dZ": d[2]}
            if sess and sessions:
                row["session"] = sess
            rows.append(row)
    return rows


def _by_id(res, kind):
    return [lp for lp in res["loops"] if lp["kind"] == kind]


def test_sync_triangles_hand_limits_and_failures():
    res = gnss_closures(_points(), _baselines(bump=("AB", 0, 1.5)), a_mm=5, b_ppm=0)
    assert res["sigma_mm"] == pytest.approx(5.0)
    sync = _by_id(res, "sync_loop")
    # K4 session S1 has 4 triangles, S2 one → 5; limits are the appendix-F closed forms
    assert len(sync) == 5 and res["n_sync_loops"] == 5
    for lp in sync:
        assert lp["n"] == 3 and lp["limit_component_mm"] == pytest.approx(sqrt(3) / 5 * 5, abs=1e-12)
        assert lp["limit_mm"] == pytest.approx(3.0, abs=1e-12)
    hit = [lp for lp in sync if "AB" in " ".join(lp["observations"]).replace("−", "")]
    assert len(hit) == 2 and all(abs(lp["wx_mm"]) == pytest.approx(1.5, abs=1e-6) and lp["ok"] for lp in hit)  # 1.5 < 1.7321
    res2 = gnss_closures(_points(), _baselines(bump=("AB", 0, 2.0)), a_mm=5, b_ppm=0)
    bad = [lp for lp in _by_id(res2, "sync_loop") if not lp["ok"]]
    assert len(bad) == 2 and all(lp["ws_mm"] == pytest.approx(2.0) and lp["ws_mm"] <= lp["limit_mm"] for lp in bad)  # component limit bites
    assert res2["n_failed"] >= 2


def test_session_reduction_and_async_loop():
    res = gnss_closures(_points(), _baselines(bump=("AF", 0, 30.0)), a_mm=5, b_ppm=0)
    assert res["sessions"]["redundant"] == ["AC", "AD", "BD", "DF"]  # not in the shortest spanning tree of S1 / S2
    asy = _by_id(res, "loop")
    assert len(asy) == 1 and res["n_loops"] == 1  # 10 baselines, 6 points: 5 independent loops, 4 of them inside sessions
    lp = asy[0]
    assert lp["n"] == 6 and lp["route"].count("→") == 6
    assert abs(lp["wx_mm"]) == pytest.approx(30.0, abs=1e-6)
    assert lp["limit_component_mm"] == pytest.approx(3 * sqrt(6) * 5) and lp["limit_mm"] == pytest.approx(3 * sqrt(18) * 5)
    assert lp["ok"]  # 30 < 36.742
    # GB 50026-2007: 2√n σ = 24.495 mm → the same 30 mm closure now fails
    r50 = gnss_closures(_points(), _baselines(bump=("AF", 0, 30.0)), a_mm=5, b_ppm=0, rule="gb50026")
    l50 = _by_id(r50, "loop")[0]
    assert l50["limit_component_mm"] == pytest.approx(2 * sqrt(6) * 5) and not l50["ok"] and r50["async_rule"] == "gb50026"
    assert "GB 50026" in r50["rule"]
    with pytest.raises(ClosureError):
        gnss_closures(_points(), _baselines(), rule="x")


def test_without_session_falls_back_and_says_so():
    res = gnss_closures(_points(), _baselines(sessions=False), a_mm=5, b_ppm=0)
    assert res["n_sync_loops"] == 0 and res["n_loops"] == 5  # 10 − 6 + 1 independent loops, all asynchronous
    assert "没有 session" in res["sessions"]["note"] and res["sessions"]["redundant"] == []
    md = closures_markdown({"networks": [res]})
    assert "没有 session（观测时段）字段" in md and "同步环" not in md.split("独立")[0]
    # partly labelled: the unlabelled baseline (AF) stays its own session
    mixed = gnss_closures(_points(), _baselines(), a_mm=5, b_ppm=0)
    assert mixed["sessions"]["n_sessions"] == 2 and mixed["sessions"]["n_unlabelled"] == 1
    md2 = closures_markdown({"networks": [mixed]})
    assert "同步环 5" in md2 and "| 同步环（S1） |" in md2 and "| 异步环 |" in md2


def test_session_survives_csv_import_and_project(tmp_path):
    from ctrlnet.fieldio import create_project
    from ctrlnet.store import snapshot
    pts = ["name,ecef_x,ecef_y,ecef_z,fixed_3d"] + [f"{n},{v[0]},{v[1]},{v[2]},{int(n == 'A')}" for n, v in P.items()]
    obs = ["id,type,from,to,dx,dy,dz,sigma_x_mm,sigma_y_mm,sigma_z_mm,session"]
    for r in _baselines(bump=("AF", 0, 30.0)):
        obs.append(",".join(str(x) for x in (r["id"], "gnss3d", r["from"], r["to"], r["dX"], r["dY"], r["dZ"], 5, 5, 5,
                                             r.get("session", ""))))
    db = tmp_path / "s.sqlite"
    create_project(db, "\n".join(pts) + "\n", observations_text="\n".join(obs) + "\n", name="sessions", crs="LOCAL")
    payload = snapshot(db, None)["payload"]
    assert {r.get("session") for r in payload["observations"]} == {"S1", "S2", None}
    res = closures_from_payload(payload, a_mm=5, b_ppm=0)["networks"][0]
    assert res["n_sync_loops"] == 5 and res["n_loops"] == 1
    # CLI on the JSON network + options on the project
    net = tmp_path / "n.json"
    net.write_text(json.dumps({"type": "gnss3d", "points": _points(), "baselines": _baselines(bump=("AF", 0, 30.0))}))
    out = subprocess.run([sys.executable, "-m", "ctrlnet.cli", "closures", str(net), "--gnss-a", "5", "--gnss-b", "0",
                          "--gnss-rule", "gb50026", "--format", "json"], capture_output=True, text=True,
                         env={"PYTHONPATH": str(ROOT / "src"), "PATH": "/usr/bin:/bin"}, cwd=ROOT)
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout)["networks"][0]
    assert got["n_sync_loops"] == 5 and got["async_rule"] == "gb50026" and got["n_failed"] == 1
    from ctrlnet.webmap.app import create_app
    with TestClient(create_app(db)) as client:
        j = client.get("/api/closures?gnss_a=5&gnss_b=0&gnss_rule=gb50026").json()["networks"][0]
        assert j["n_sync_loops"] == 5 and j["n_failed"] == 1
        assert client.get("/api/closures?gnss_rule=bogus").status_code == 422


# ---- levelling 山区 ---------------------------------------------------------------------------------
def _loop(n_stations=16, last=-2.472):
    pts = [{"name": n, "H": 100.0 if n == "A" else None, "fixed": n == "A"} for n in "ABCD"]
    dh = {"AB": 1.0, "BC": 2.0, "CD": -0.5, "DA": last}
    obs = [{"id": k, "from": k[0], "to": k[1], "dh": v, "length_km": 1.0,
            **({"n_stations": n_stations} if n_stations else {})} for k, v in dh.items()]
    return pts, obs


def test_mountain_limits_hand_values():
    pts, obs = _loop()  # W = +28 mm, L = 4 km, n = 64 stations
    plain = leveling_closures(pts, obs, grade="3")["loops"][0]
    assert plain["w_mm"] == pytest.approx(28.0) and plain["limit_mm"] == pytest.approx(12 * 2) and not plain["ok"]
    mt = leveling_closures(pts, obs, grade="3", terrain="mountain")
    lp = mt["loops"][0]
    assert lp["limit_basis"] == "n" and lp["stations"] == 64
    assert lp["limit_mm"] == pytest.approx(15 / 4 * 8) and lp["ok"]  # 3.75·√64 = 30 mm = 15·√4 (16 stations per km)
    no_n = leveling_closures(pts, _loop(n_stations=None)[1], grade="3", terrain="mountain")["loops"][0]
    assert no_n["limit_basis"] == "L" and no_n["limit_mm"] == pytest.approx(15 * 2)
    g4 = leveling_closures(pts, obs, grade="4", terrain="mountain")["loops"][0]
    assert g4["limit_mm"] == pytest.approx(25 / 4 * 8)  # 50 mm
    # 20 stations per segment: n = 80 → 3.75·√80 = 33.541 mm accepts W = 32 mm that ±15√L = 30 mm would reject
    pts2, obs2 = _loop(n_stations=20, last=-2.468)
    st = leveling_closures(pts2, obs2, grade="3", terrain="mountain")["loops"][0]
    assert st["w_mm"] == pytest.approx(32.0) and st["limit_mm"] == pytest.approx(3.75 * sqrt(80)) and st["ok"]
    assert not leveling_closures(pts2, _loop(n_stations=None, last=-2.468)[1], grade="3", terrain="mountain")["loops"][0]["ok"]
    # 二等 / custom k have no 山区 column; 往返 stays plain
    sec = leveling_closures(pts, obs, grade="2", terrain="mountain")
    assert sec["terrain_note"] and sec["loops"][0]["limit_mm"] == pytest.approx(4 * 2)
    rep = obs + [{"id": "AB2", "from": "B", "to": "A", "dh": -1.0, "length_km": 1.0}]
    assert leveling_closures(pts, rep, grade="3", terrain="mountain")["repeats"][0]["limit_mm"] == pytest.approx(12.0)
    with pytest.raises(ClosureError):
        leveling_closures(pts, obs, terrain="alpine")
    md = closures_markdown({"networks": [mt]})
    assert "山区限差（GB/T 12898-2009 表 9）" in md and "3.75√n" in md and "（64 站）" in md


def test_mountain_option_through_report_and_api(tmp_path):
    sys.path.insert(0, str(ROOT / "tests"))
    from mixed_fixtures import build
    from ctrlnet.reportgen import build_report
    db = tmp_path / "lev.sqlite"
    build("leveling", db)
    md = build_report(db, out_dir=tmp_path / "o", closure_options={"terrain": "mountain"})["markdown"]
    assert "--terrain mountain" in md and "山区 环线 / 附合 ±15√L mm" in md
    assert "--terrain" not in build_report(db, out_dir=tmp_path / "o2")["markdown"]
    from ctrlnet.webmap.app import create_app
    with TestClient(create_app(db)) as client:
        assert "山区" in client.get("/api/closures?terrain=mountain&format=md").text
        assert client.get("/api/closures?terrain=alpine").status_code == 422
        r = client.get("/api/report?format=md&terrain=mountain")
        assert r.status_code == 200 and "山区 环线" in r.text


def test_four_edge_simultaneous_loop_uses_general_form():
    pts = [{"name": n, "x": x, "y": y, "z": 0.0, "fixed": n == "A"} for n, (x, y) in
           {"A": (0, 0), "B": (1000, 0), "C": (1000, 1000), "D": (0, 1000)}.items()]
    rows = [{"id": a + b, "from": a, "to": b, "session": "Q", "dX": dx, "dY": dy, "dZ": 0.0}
            for a, b, dx, dy in (("A", "B", 1000.0, 0.0), ("B", "C", 0.0, 1000.0), ("C", "D", -1000.0, 0.0),
                                 ("D", "A", 0.0, -1000.0 + 0.004))]  # closure 4 mm in Y
    res = gnss_closures(pts, rows, a_mm=5, b_ppm=0)
    (lp,) = res["loops"]
    assert lp["kind"] == "sync_loop" and lp["n"] == 4 and abs(lp["wy_mm"]) == pytest.approx(4.0, abs=1e-6)
    assert lp["limit_component_mm"] == pytest.approx(sqrt(4) / 5 * 5)  # 2.0 mm
    assert lp["limit_mm"] == pytest.approx(sqrt(12) / 5 * 5) and not lp["ok"]
    # 4 stations → 3 independent baselines: the longest of the loop (CD = 1000 m, DA is 4 mm shorter) is redundant
    assert res["sessions"]["redundant"] == ["CD"]
