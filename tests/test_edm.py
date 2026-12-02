"""测距与电磁波测距三角高程检核（GB 50026-2020 表 3.3.16、4.3.2、4.3.3）手算验证。

算例都是自己构造的、可以手算的数据，没有取自教科书的现成数字。

测距（三等，10 mm 级仪器，a = 2 mm，b = 2 mm/km）：
  往测 4 测回，每测回读两次（盘左 / 盘右），单位 m：
    (1000.0010, 1000.0050) 平均 1000.0030，读数较差 4.0 mm
    (1000.0020, 1000.0090) 平均 1000.0055，读数较差 7.0 mm
    (1000.0040, 1000.0040) 平均 1000.0040，读数较差 0
    (1000.0030, 1000.0070) 平均 1000.0050，读数较差 4.0 mm
  往测平均 1000.004375，测回较差 5.5 − 3.0 = 2.5 mm；
  返测 3 测回 (1000.0000, 1000.0040)、1000.0030（只给平均）、(1000.0010, 1000.0010)，平均 1000.002000；
  往返较差 2.375 mm，D = 1.0000031875 km，限差 2(2 + 2D) = 8.00001275 mm。

三角高程（四等，A 已知 100.0000，C 已知 100.3400）：
  A→B：D = 0.8 km，h往 = +1.2005，h返 = −1.2015，对向较差 1.0 mm，平均 +1.2010；
  B→C：D = 0.6 km，h往 = −0.8500，h返 = +0.8520，对向较差 2.0 mm，平均 −0.8510；
  附合路线 W = 0.3500 − 0.3400 = +10 mm，ΣD = 1.4 km，限差 20√1.4 = 23.664 mm，
  M_W = √(10²/1.4/1) = 8.4515 mm ≤ 10 mm。
  C 改为 100.3200 时 W = +30 mm 超限，M_W = 25.35 mm 超限。
  闭合环 A→B +1.000、B→C +0.500、C→A −1.504：W = −4 mm，ΣD = 1.5 km，限差 20√1.5 = 24.495 mm。
"""

from __future__ import annotations

import json
import subprocess
import sys
from math import sqrt
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ctrlnet.closures import ClosureError, closures_from_payload, closures_markdown, leveling_closures
from ctrlnet.edm import (edm_markdown, edm_networks, project_specs, ranging_check, ranging_closures, ranging_row,
                         save_project_specs, trig_height_closure, validate_specs)
from ctrlnet.gb50026_limits import DISTANCE_OBS_2020, TRIG_HEIGHT_2020, TRIG_VERTICAL_2020

ROOT = Path(__file__).resolve().parents[1]

FWD = [[1000.0010, 1000.0050], [1000.0020, 1000.0090], [1000.0040, 1000.0040], [1000.0030, 1000.0070]]
BACK = [[1000.0000, 1000.0040], 1000.0030, [1000.0010, 1000.0010]]


def side(**kw):
    base = {"name": "S1", "grade": "三等", "instrument_mm": 10, "a_mm": 2, "b_mm_per_km": 2,
            "forward_sets": FWD, "back_sets": BACK}
    base.update(kw)
    return base


def test_tables_as_read_from_the_scan():
    rows = {(r["grade"], r["instrument"]): r for r in DISTANCE_OBS_2020}
    assert [(r["sets_forward"], r["sets_back"], r["reading_diff_mm"], r["set_diff_mm"]) for r in DISTANCE_OBS_2020] == [
        (3, 3, 5.0, 7.0), (4, 4, 10.0, 15.0), (2, 2, 5.0, 7.0), (3, 3, 10.0, 15.0), (2, None, 10.0, 15.0), (1, None, 10.0, 15.0)]
    assert rows[("三等", "5mm 级")]["round_trip"] == "2(a+b·D)" and rows[("一级", "10mm 级")]["round_trip"] is None
    assert [(r["name"], r["sigma_km_mm"], r["side_km_max"], r["reciprocal_k"], r["loop_k"]) for r in TRIG_HEIGHT_2020] == [
        ("四等", 10.0, 1.0, 40.0, 20.0), ("五等", 15.0, 1.0, 60.0, 30.0)]
    assert [(r["name"], r["sets"], r["index_spread_arcsec"], r["set_spread_arcsec"]) for r in TRIG_VERTICAL_2020] == [
        ("四等", 3, 7.0, 7.0), ("五等", 2, 10.0, 10.0)]
    # 2007 表 3.3.18 的「总测回数」= 2020 往 + 返：三等 6 / 8，四等 4 / 6，一级 2，二、三级 1
    totals = [(r["sets_forward"] + (r["sets_back"] or 0)) for r in DISTANCE_OBS_2020]
    assert totals == [6, 8, 4, 6, 2, 1]


def test_ranging_hand_values():
    r = ranging_check(side())
    c = r["checks"]
    assert r["forward_m"] == pytest.approx(1000.004375, abs=1e-9) and r["back_m"] == pytest.approx(1000.002, abs=1e-9)
    assert c["reading_diff"]["value"] == pytest.approx(7.0, abs=1e-6) and c["reading_diff"]["limit"] == 10.0
    assert c["reading_diff"]["n_sets_judged"] == 6
    assert c["set_diff_forward"]["value"] == pytest.approx(2.5, abs=1e-6)
    assert c["set_diff_back"]["value"] == pytest.approx(2.0, abs=1e-6)
    rt = c["round_trip"]
    assert rt["value"] == pytest.approx(2.375, abs=1e-6)
    assert rt["d_km"] == pytest.approx(1.0000031875, abs=1e-12)
    assert rt["limit"] == pytest.approx(8.00001275, abs=1e-8)
    assert r["ok"] is True and r["failed"] == []
    assert r["hints"] == ["返测 3 测回，表 3.3.16 要求 4 测回"]  # 只作提示


def test_ranging_failures_and_grades():
    bad_rt = ranging_check(side(back_sets=[[999.9890, 999.9890]]))  # 返测短 ≈ 15 mm
    assert bad_rt["failed"] == ["round_trip"] and bad_rt["ok"] is False
    over_reading = ranging_check(side(forward_sets=[[1000.0000, 1000.0110]]))  # 读数较差 11 mm > 10
    assert "reading_diff" in over_reading["failed"]
    five = ranging_check(side(instrument_mm=5, forward_sets=[[1000.0000, 1000.0060]]))  # 6 mm > 5 mm 级的 5
    assert "reading_diff" in five["failed"] and five["checks"]["reading_diff"]["limit"] == 5.0
    sets = ranging_check(side(grade="四等", forward_sets=[1000.000, 1000.016], back_sets=None, back_m=None))
    assert sets["checks"]["set_diff_forward"]["value"] == pytest.approx(16.0, abs=1e-6)  # 15 mm 限差
    assert "set_diff_forward" in sets["failed"] and sets["checks"]["round_trip"]["ok"] is None
    assert "缺返测" in sets["checks"]["round_trip"]["note"]
    one = ranging_check({"name": "L1", "grade": "一级", "instrument_mm": 5, "forward_sets": [[100.0000, 100.0090], [100.0020, 100.0020]]})
    assert one["checks"]["round_trip"]["required"] is False and one["ok"] is True
    assert one["instrument_note"] and one["checks"]["reading_diff"]["limit"] == 10.0
    assert one["hints"] == []  # 一级 2 测回，已满足
    short = ranging_check({"name": "L2", "grade": "二级", "forward_m": 250.123})
    assert "只给了平均值" in short["hints"][0] and short["ok"] is None
    for bad in ({"grade": "九级", "forward_m": 1}, {"grade": "三等", "instrument_mm": 7, "forward_m": 1},
                {"grade": "三等"}, {"grade": "三等", "forward_sets": []}, {"grade": "三等", "forward_m": 1, "a_mm": -1, "b_mm_per_km": 1, "back_m": 1}):
        with pytest.raises(ClosureError):
            ranging_check(bad)
    assert ranging_row("3", "5mm 级")["sets_forward"] == 3


def test_ranging_edge_exactly_at_limit_passes():
    # 往返较差正好等于 2(a+bD)：a = 3, b = 0 → 6.000 mm
    r = ranging_check({"name": "E", "grade": "四等", "instrument_mm": 10, "a_mm": 3, "b_mm_per_km": 0,
                       "forward_m": 500.0000, "back_m": 499.9940})
    assert r["checks"]["round_trip"]["value"] == pytest.approx(6.0, abs=1e-6)
    assert r["checks"]["round_trip"]["limit"] == 6.0 and r["ok"] is True


def known_route(c_height=100.34):
    return {"grade": "四等", "known": {"A": 100.0, "C": c_height}, "sides": [
        {"from": "A", "to": "B", "d_km": 0.8, "dh_forward_m": 1.2005, "dh_back_m": -1.2015},
        {"from": "B", "to": "C", "d_km": 0.6, "dh_forward_m": -0.8500, "dh_back_m": 0.8520}]}


def test_trig_route_hand_values():
    net = trig_height_closure(known_route())
    s1, s2 = net["sides"]
    assert s1["checks"]["reciprocal"]["value"] == pytest.approx(1.0, abs=1e-9)
    assert s1["checks"]["reciprocal"]["limit"] == pytest.approx(40 * sqrt(0.8))
    assert s2["checks"]["reciprocal"]["value"] == pytest.approx(2.0, abs=1e-9)
    assert s1["dh_mean_m"] == pytest.approx(1.2010) and s2["dh_mean_m"] == pytest.approx(-0.8510)
    (lp,) = net["loops"]
    assert lp["kind"] == "route" and lp["length_km"] == pytest.approx(1.4) and lp["w_mm"] == pytest.approx(10.0, abs=1e-6)
    assert lp["limit_mm"] == pytest.approx(20 * sqrt(1.4)) and lp["ok"] and lp["length_limit_km"] == 16.0 and lp["length_ok"]
    assert net["mw"]["value"] == pytest.approx(sqrt(100.0 / 1.4), abs=1e-9) and net["mw"]["ok"] is True
    assert net["n_failed"] == 0
    five = trig_height_closure(dict(known_route(), grade="五等"))
    assert five["loops"][0]["limit_mm"] == pytest.approx(30 * sqrt(1.4)) and five["loops"][0]["length_limit_km"] is None
    assert five["mw"]["limit"] == 15.0


def test_trig_failures():
    net = trig_height_closure(known_route(100.32))  # W = +30 mm > 23.66；M_W = 25.35 > 10
    assert net["loops"][0]["w_mm"] == pytest.approx(30.0, abs=1e-6) and net["loops"][0]["ok"] is False
    assert net["mw"]["value"] == pytest.approx(sqrt(900 / 1.4), abs=1e-9) and net["mw"]["ok"] is False
    assert net["n_failed"] == 2
    spec = known_route()
    spec["sides"][0]["dh_back_m"] = -1.2505  # 对向较差 50 mm > 40√0.8 = 35.78
    spec["sides"][1]["d_km"] = 1.2  # 边长 > 1 km
    net = trig_height_closure(spec)
    assert net["sides"][0]["failed"] == ["reciprocal"] and net["sides"][1]["failed"] == ["length"]
    # 五等 60√0.8 = 53.67 mm：50 mm 合格；用于修正测距边时四等网也按五等的 2 倍 120√D 判定
    assert trig_height_closure(dict(spec, grade="五等"))["sides"][0]["ok"] is True
    spec["sides"][1]["d_km"] = 0.6
    red = trig_height_closure(dict(spec, for_distance_reduction=True))
    assert red["sides"][0]["ok"] is True and red["sides"][0]["checks"]["reciprocal"]["limit"] == pytest.approx(120 * sqrt(0.8))
    assert red["limits"]["reciprocal_k"] == 120.0
    one_way = known_route()
    del one_way["sides"][0]["dh_back_m"]
    net = trig_height_closure(one_way)
    assert net["sides"][0]["failed"] == ["mode"] and net["sides"][0]["checks"]["reciprocal"]["ok"] is None
    assert net["sides"][0]["dh_mean_m"] == pytest.approx(1.2005)


def test_trig_closed_loop_and_vertical_angles():
    spec = {"grade": "四等", "sides": [
        {"from": "A", "to": "B", "d_km": 0.5, "dh_forward_m": 1.0003, "dh_back_m": -0.9997,
         "vertical": {"sets": 2, "index_spread_arcsec": 6.0, "set_spread_arcsec": 8.0}},
        {"from": "B", "to": "C", "d_km": 0.4, "dh_forward_m": 0.5, "dh_back_m": -0.5},
        {"from": "C", "to": "A", "d_km": 0.6, "dh_forward_m": -1.504, "dh_back_m": 1.504}]}
    net = trig_height_closure(spec)
    (lp,) = net["loops"]
    assert lp["kind"] == "loop" and lp["length_km"] == pytest.approx(1.5)
    assert abs(lp["w_mm"]) == pytest.approx(4.0, abs=1e-6)
    assert lp["limit_mm"] == pytest.approx(20 * sqrt(1.5))
    a = net["sides"][0]
    assert a["checks"]["index_spread"]["limit"] == 7.0 and a["checks"]["index_spread"]["ok"] is True
    assert a["checks"]["set_spread"]["ok"] is False and a["failed"] == ["set_spread"]  # 8″ > 7″
    assert any("垂直角 2 测回，表 4.3.3 要求 3 测回" in h for h in a["hints"])
    red = trig_height_closure(dict(spec, for_distance_reduction=True))
    assert red["sides"][0]["checks"]["set_spread"]["limit"] == 20.0 and red["sides"][0]["ok"] is True
    with pytest.raises(ClosureError):  # 同一对点重复
        trig_height_closure(dict(spec, sides=spec["sides"] + [{"from": "B", "to": "A", "d_km": 0.5, "dh_forward_m": 1.0}]))
    for bad in ({"grade": "三等", "sides": spec["sides"]}, {"grade": "四等", "sides": []},
                {"grade": "四等", "sides": [{"from": "A", "to": "A", "d_km": 1, "dh_forward_m": 0}]},
                {"grade": "四等", "sides": [{"from": "A", "to": "B", "dh_forward_m": 0}]}):
        with pytest.raises(ClosureError):
            trig_height_closure(bad)


def test_gb50026_mw_counts_routes_but_default_does_not():
    pts = [{"name": "A", "H": 100.0, "fixed": True}, {"name": "B", "fixed": False}, {"name": "C", "H": 100.0, "fixed": True}]
    obs = [{"id": "1", "from": "A", "to": "B", "dh": 0.5, "length_km": 2.0},
           {"id": "2", "from": "B", "to": "C", "dh": -0.49, "length_km": 2.0}]
    new = leveling_closures(pts, obs, grade="4", leveling_standard="gb50026-2020")
    old = leveling_closures(pts, obs, grade="4")
    assert new["mw_loops"] == 1 and new["mw_mm"] == pytest.approx(sqrt(100 / 4.0)) and new["mw_includes_routes"] is True
    assert old["mw_loops"] == 0 and old["mw_mm"] is None  # GB/T 12898 默认路径只用环（与原来相同）


def test_networks_markdown_and_validation():
    nets = edm_networks({"ranging": [side(), side(name="S2", back_sets=[[999.9890, 999.9890]])], "trig_height": known_route()})
    assert [n["network"] for n in nets] == ["ranging", "trig_height"]
    assert nets[0]["n_failed"] == 1 and nets[0]["n_checked"] == 2 and nets[1]["n_failed"] == 0
    md = closures_markdown({"networks": nets})
    assert "测距（GB 50026-2020 表 3.3.16）" in md and "电磁波测距三角高程（GB 50026-2020 表 4.3.2、4.3.3，四等）" in md
    assert "**超限**" in md and "起讫点精度等级" in md and "M_W = 8.45 mm" in md
    assert "\n".join(edm_markdown(nets[0])).count("提示") >= 1
    with pytest.raises(ClosureError):
        edm_networks({})
    with pytest.raises(ClosureError):
        edm_networks([])
    assert validate_specs({"ranging": [side()], "trig_height": known_route()}).keys() == {"ranging", "trig_height"}
    assert validate_specs({}) == {}
    for bad in ([], {"ranging": {}}, {"ranging": [{"grade": "九"}]}, {"trig_height": {"grade": "三等", "sides": []}},
                {"trig_height": {"grade": "四等", "sides": [{"from": "A"}]}}):
        with pytest.raises(ClosureError):
            validate_specs(bad)
    assert ranging_closures([side()])["n_failed"] == 0


def _project(tmp_path):
    from ctrlnet.fieldio import create_project
    pts = "name,e,n,fixed\nA,0,0,1\nB,100,0,1\nC,50,80,0\n"
    obs = "id,type,from,to,backsight,value,unit\nd1,distance,A,C,,94.34,m\nd2,distance,B,C,,94.34,m\n"
    db = tmp_path / "e.sqlite"
    create_project(db, pts, observations_text=obs, name="edm", crs="LOCAL")
    return db


def test_off_by_default_and_cli_api_report(tmp_path):
    specs = {"ranging": [side()], "trig_height": known_route()}
    db = _project(tmp_path)
    assert project_specs(db) == {}
    default = closures_from_payload({"observations": []})
    assert default["networks"] == []  # 默认不出任何测距 / 三角高程结果
    saved = save_project_specs(db, specs)
    assert project_specs(db) == saved and saved["ranging"][0]["name"] == "S1"
    env = {"PYTHONPATH": str(ROOT / "src"), "PATH": "/usr/bin:/bin"}
    raw = tmp_path / "e.json"
    raw.write_text(json.dumps(dict(specs, ranging=[side(back_sets=[[999.9890, 999.9890]])])))
    out = subprocess.run([sys.executable, "-m", "ctrlnet.cli", "closures", "--edm-specs", str(raw), "--format", "json", "--strict"],
                         capture_output=True, text=True, env=env, cwd=ROOT)
    assert out.returncode == 1, out.stderr
    nets = json.loads(out.stdout)["networks"]
    assert [n["network"] for n in nets] == ["ranging", "trig_height"] and nets[0]["sides"][0]["failed"] == ["round_trip"]
    plain = subprocess.run([sys.executable, "-m", "ctrlnet.cli", "closures", "--project", str(db), "--format", "json"],
                           capture_output=True, text=True, env=env, cwd=ROOT)
    assert plain.returncode == 0 and "ranging" not in plain.stdout and "trig_height" not in plain.stdout
    c = subprocess.run([sys.executable, "-m", "ctrlnet.cli", "closures", "--project", str(db), "--edm-check", "--format", "json"],
                       capture_output=True, text=True, env=env, cwd=ROOT)
    assert c.returncode == 0, c.stderr
    assert [n["network"] for n in json.loads(c.stdout)["networks"]] == ["ranging", "trig_height"]
    from ctrlnet.reportgen import build_report
    base = build_report(db, out_dir=tmp_path / "o0")["markdown"]
    assert "表 3.3.16" not in base and "--edm-check" not in base
    rep = build_report(db, out_dir=tmp_path / "o", closure_options={"edm_check": True})["markdown"]
    assert "测距（GB 50026-2020 表 3.3.16）" in rep and "--edm-check" in rep
    from ctrlnet.webmap.app import create_app
    with TestClient(create_app(db)) as client:
        assert client.get("/api/edm-checks").json()["edm_checks"]["trig_height"]["grade"] == "四等"
        assert "ranging" not in client.get("/api/closures").text
        j = client.get("/api/closures?edm_check=true").json()["networks"]
        assert [n["network"] for n in j] == ["ranging", "trig_height"]
        assert "表 4.3.2" in client.get("/api/closures?edm_check=true&format=md").text
        r = client.get("/api/report?format=md&edm_check=true")
        assert r.status_code == 200 and "表 3.3.16" in r.text
        assert client.put("/api/edm-checks", json={"edm_checks": {"ranging": [{"grade": "九级"}]}}).status_code == 422
        assert client.put("/api/edm-checks", json={"edm_checks": {}}).json()["edm_checks"] == {}
        assert client.get("/api/closures?edm_check=true").status_code == 422  # 没有定义
