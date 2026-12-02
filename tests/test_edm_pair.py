"""从工程已有观测自动配对取数（导线、测距往返、三角高程对向观测）与 §4.4.5 卫星定位高程检验：手算验证。

测距（三等 10 mm 级，a = 2、b = 2）：A→B 1000.0040、B→A 1000.0015、A→B 再测 1000.0060；
  往 2 个测回平均 1000.0050，测回较差 2.0 mm；返 1000.0015；往返较差 3.5 mm；
  D = (1000.0050 + 1000.0015)/2 = 1000.00325 m，限差 2(2 + 2·1.00000325) = 8.000013 mm。

三角高程：用教科书公式 Δh = S·cos Z + (1−k)S²sin²Z/(2R) + i − v（k = 0.13，R = 6371 km）在测试里独立算出期望值，
  再与自动配对用的精确球面三角形结果比较（差别 < 0.1 mm）。

§4.4.5：D = 4 km 限差 30√4 = 60 mm；全部高程点 40 个时检测点数不少于 max(3, 0.05×40) = 3；60 个时 max(3, 3) = 3；
  81 个时 ⌈4.05⌉ = 5。

导线：沿用 tests/test_traverse.py 的共线附合导线（P1 角 +10″）和 120 m 正方形闭合导线。
"""

from __future__ import annotations

import json
import subprocess
import sys
from math import cos, radians, sin, sqrt
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ctrlnet.closures import ClosureError, closures_from_payload, closures_markdown
from ctrlnet.edm import edm_networks, gnss_height_check, save_project_specs, validate_specs
from ctrlnet.edm_pair import closure_inputs, pair_ranging, resolve_specs
from ctrlnet.fieldio import create_project

ROOT = Path(__file__).resolve().parents[1]
R = 6371000.0


def make(tmp_path, pts, obs, name="p.sqlite"):
    db = tmp_path / name
    create_project(db, pts, observations_text=obs, name="pair", crs="LOCAL")
    return db


def textbook_dh(S, z_deg, i, v, k=0.13):
    z = radians(z_deg)
    return S * cos(z) + (1 - k) * S * S * sin(z) ** 2 / (2 * R) + i - v


# ---- 测距往返 -----------------------------------------------------------------------------------
def ranging_project(tmp_path):
    pts = "name,e,n,fixed\nA,0,0,1\nB,1000,0,1\nC,1000,500,0\nD,0,500,0\n"
    obs = ("id,type,from,to,value,unit,a_mm,b_ppm\n"
           "d1,distance,A,B,1000.0040,m,2,2\nd2,distance,B,A,1000.0015,m,2,2\nd3,distance,A,B,1000.0060,m,2,2\n"
           "d4,distance,B,C,500.0000,m,2,2\nd5,distance,C,D,1000.0,m,2,2\nd6,distance,D,C,1000.0,m,2,2\n")
    return make(tmp_path, pts, obs)


def test_ranging_autopair_hand_values(tmp_path):
    db = ranging_project(tmp_path)
    auto = {"ranging": {"grade": "三等", "instrument_mm": 10, "a_mm": 2, "b_mm_per_km": 2}}
    r = resolve_specs(db, None, traverse_check=False, edm_check=True, manual_edm={"auto": auto})
    rep = r["pairing"]["ranging"]
    pairs = {tuple(p["pair"]): p for p in rep["pairs"]}
    assert pairs[("A", "B")]["forward_rows"] == ["d1", "d3"] and pairs[("A", "B")]["back_rows"] == ["d2"]
    assert pairs[("C", "D")]["back_rows"] == ["d6"]
    assert [u["pair"] for u in rep["unpaired"]] == [["B", "C"]] and "只有单向观测" in rep["unpaired"][0]["reason"]
    net = edm_networks(r["edm_specs"])[0]
    s = next(x for x in net["sides"] if x["name"] == "A–B")
    c = s["checks"]
    assert c["set_diff_forward"]["value"] == pytest.approx(2.0, abs=1e-6)
    assert c["round_trip"]["value"] == pytest.approx(3.5, abs=1e-6)
    assert c["round_trip"]["limit"] == pytest.approx(2 * (2 + 2 * 1.00000325), abs=1e-9)
    assert s["ok"] is True and c["reading_diff"]["value"] is None
    assert s["source"]["forward_rows"] == ["d1", "d3"]
    assert r["pairing"]["rules"] and "ab_from" in rep["pairs"][0]


def test_ranging_row_ab_fallback_manual_override_and_type_mismatch(tmp_path):
    db = ranging_project(tmp_path)
    auto = {"ranging": {"grade": "四等", "instrument_mm": 10}}
    specs, rep = pair_ranging([], auto["ranging"], [])
    assert specs == []
    from ctrlnet.store import get_scenario, snapshot
    sid = snapshot(db, None)["scenario_id"]
    rows = get_scenario(db, sid)["observations"]
    specs, rep = pair_ranging(rows, auto["ranging"], [])
    ab = next(s for s in specs if s["name"] == "A–B")
    assert ab["a_mm"] == pytest.approx(2.0) and ab["b_mm_per_km"] == pytest.approx(2.0) and "观测行先验" in ab["source"]["ab_from"]
    # 手填 ranging 对上同一对点（pair 或 name）则让位
    specs2, rep2 = pair_ranging(rows, auto["ranging"], [{"name": "AB", "pair": ["B", "A"], "grade": "四等"}, {"name": "C–D"}])
    assert [s["name"] for s in specs2] == []
    assert {tuple(o["pair"]) for o in rep2["overridden"]} == {("A", "B"), ("C", "D")}
    # 斜距与平距混在一对点上：无法配对
    mixed = [dict(rows[0]), dict(rows[1], distance_type="slope")]
    _s, rep3 = pair_ranging(mixed, auto["ranging"], [])
    assert rep3["unpaired"][0]["reason"].startswith("往返距离类型不一致")
    # 一级及以下：只有单向观测不算缺项，但没有可判定的项就如实列出
    _s, rep4 = pair_ranging(rows, {"grade": "一级"}, [])
    assert [u["pair"] for u in rep4["unpaired"]] == [["B", "C"]] and "没有可判定的项" in rep4["unpaired"][0]["reason"]
    # 没设置等级：不配对，说明原因
    _s, rep5 = pair_ranging(rows, {}, [])
    assert "没有设置测距等级" in rep5["note"]


def test_reduced_distances_use_raw_value():
    row = {"id": "x", "kind": "distance", "from": "A", "to": "B", "value_m": 999.9, "enabled": True,
           "metadata": {"reduction": {"raw_value_m": 1000.0}}}
    back = dict(row, id="y", **{"from": "B", "to": "A"}, value_m=999.9, metadata={"reduction": {"raw_value_m": 1000.002}})
    specs, _ = pair_ranging([row, back], {"grade": "三等", "a_mm": 2, "b_mm_per_km": 2}, [])
    assert specs[0]["forward_sets"] == [1000.0] and specs[0]["back_sets"] == [1000.002]


# ---- 三角高程 -----------------------------------------------------------------------------------
def trig_project(tmp_path, hi_missing=False, one_way=False, name="trig.sqlite"):
    pts = "name,e,n,H,fixed\nA,0,0,100.000,1\nB,800,100,101.200,0\nC,1400,0,100.340,1\n"
    rows = ["id,type,from,to,value,unit,zenith,zenith_unit,hi,ht",
            "t1,distance,A,B,800.700,m,89.91,deg,1.5,1.6",
            "t2,distance,B,A,800.700,m,90.074722,deg,1.4,1.6",
            "t3,distance,B,C,600.300,m,90.084444,deg,1.5,1.5",
            "t4,distance,C,B,600.300,m,89.920278,deg,1.5,1.5"]
    if one_way:
        rows = rows[:4]
    if hi_missing:
        rows[1] = "t1,distance,A,B,800.700,m,89.91,deg,,1.6"
    return make(tmp_path, pts, "\n".join(rows) + "\n", name)


def test_trig_autopair_matches_textbook_formula(tmp_path):
    db = trig_project(tmp_path)
    r = resolve_specs(db, None, traverse_check=False, edm_check=True, manual_edm={"auto": {"trig": {"grade": "四等"}}})
    spec = r["edm_specs"]["trig_height"]
    sides = {(s["from"], s["to"]): s for s in spec["sides"]}
    ab = sides[("A", "B")]
    assert ab["dh_forward_m"] == pytest.approx(textbook_dh(800.700, 89.91, 1.5, 1.6), abs=1e-4)
    assert ab["dh_back_m"] == pytest.approx(textbook_dh(800.700, 90.074722, 1.4, 1.6), abs=1e-4)
    # 天顶距是按真实高差 +1.200 m / −1.200 m 反解后凑整到 1″ 的，所以单向高差应落在真值 2 mm 内（凑整 ±0.5″ ≈ ±1.9 mm）
    assert ab["dh_forward_m"] == pytest.approx(1.2, abs=2.5e-3) and ab["dh_back_m"] == pytest.approx(-1.2, abs=2.5e-3)
    assert ab["d_km"] == pytest.approx(0.8007) and spec["known"] == {"A": 100.0, "C": 100.34}
    net = edm_networks({"trig_height": spec})[0]
    side = next(s for s in net["sides"] if s["name"] == "A–B")
    assert side["checks"]["reciprocal"]["value"] == pytest.approx(
        abs(textbook_dh(800.700, 89.91, 1.5, 1.6) + textbook_dh(800.700, 90.074722, 1.4, 1.6)) * 1000.0, abs=0.1)
    # 路线 A→B→C：W = Σ平均高差 − (H_C − H_A)
    mean = lambda f, b: (f - b) / 2.0
    s_ab = mean(textbook_dh(800.700, 89.91, 1.5, 1.6), textbook_dh(800.700, 90.074722, 1.4, 1.6))
    s_bc = mean(textbook_dh(600.300, 90.084444, 1.5, 1.5), textbook_dh(600.300, 89.920278, 1.5, 1.5))
    (lp,) = net["loops"]
    assert lp["kind"] == "route" and lp["w_mm"] == pytest.approx((s_ab + s_bc - 0.340) * 1000.0, abs=0.1)
    assert abs(lp["w_mm"]) < 4.0 and lp["ok"] is True  # 真值闭合（H_C − H_A = +0.340 m），只剩凑整误差
    assert lp["length_km"] == pytest.approx(0.8007 + 0.6003)
    assert r["pairing"]["trig"]["unpaired"] == []


def test_trig_unpaired_one_way_and_missing_heights(tmp_path):
    r = resolve_specs(trig_project(tmp_path, one_way=True, name="one.sqlite"), None, traverse_check=False, edm_check=True,
                      manual_edm={"auto": {"trig": {"grade": "五等"}}})
    rep = r["pairing"]["trig"]
    assert any(u["pair"] == ["B", "C"] and "只有单向" in u["reason"] for u in rep["unpaired"])
    net = edm_networks({"trig_height": r["edm_specs"]["trig_height"]})[0]
    assert next(s for s in net["sides"] if s["name"] == "B–C")["failed"] == ["mode"]
    r2 = resolve_specs(trig_project(tmp_path, hi_missing=True, name="miss.sqlite"), None, traverse_check=False, edm_check=True,
                       manual_edm={"auto": {"trig": {"grade": "四等"}}})
    miss = r2["pairing"]["trig"]["unpaired"]
    assert miss[0]["pair"] == ["A", "B"] and "缺仪器高" in miss[0]["reason"] and "t1" in miss[0]["reason"]
    assert [tuple(s["pair"]) for s in r2["pairing"]["trig"]["sides"]] == [("B", "C")]
    # 没设置等级
    r3 = resolve_specs(trig_project(tmp_path, name="nog.sqlite"), None, traverse_check=False, edm_check=True, manual_edm={"auto": {}})
    assert "trig_height" not in r3["edm_specs"] and "没有设置三角高程等级" in r3["pairing"]["trig"]["note"]


def test_trig_manual_override_and_repeat_zenith_spread(tmp_path):
    pts = "name,e,n,H,fixed\nA,0,0,100.000,1\nB,800,0,101.200,0\n"
    obs = ("id,type,from,to,value,unit,zenith,zenith_unit,hi,ht\n"
           "t1,distance,A,B,800.700,m,89.91,deg,1.5,1.6\nt1b,distance,A,B,800.700,m,89.9114,deg,1.5,1.6\n"
           "t2,distance,B,A,800.700,m,90.074722,deg,1.4,1.6\n")
    db = make(tmp_path, pts, obs, "rep.sqlite")
    r = resolve_specs(db, None, traverse_check=False, edm_check=True, manual_edm={"auto": {"trig": {"grade": "四等"}}})
    side = r["edm_specs"]["trig_height"]["sides"][0]
    assert side["vertical"]["set_spread_arcsec"] == pytest.approx(0.0014 * 3600.0, abs=1e-6)  # 5.04″
    assert side["vertical"]["sets"] == 1 and side["source"]["forward_rows"] == ["t1", "t1b"]
    man = {"grade": "五等", "known": {"A": 100.0}, "sides": [{"from": "B", "to": "A", "d_km": 0.8, "dh_forward_m": -1.2, "dh_back_m": 1.2}]}
    r2 = resolve_specs(db, None, traverse_check=False, edm_check=True, manual_edm={"auto": {"trig": {"grade": "四等"}}, "trig_height": man})
    assert r2["pairing"]["trig"]["overridden"][0]["pair"] == ["A", "B"]
    spec = r2["edm_specs"]["trig_height"]
    assert spec["grade"] == "五等" and [s["from"] for s in spec["sides"]] == ["B"]


# ---- 导线 ----------------------------------------------------------------------------------------
def test_traverse_autodetect_line_and_square(tmp_path):
    sys.path.insert(0, str(ROOT / "tests"))
    from test_traverse import _project
    db = _project(tmp_path)  # 共线附合导线，P1 角 +10″
    r = resolve_specs(db, None, traverse_check=True, edm_check=False, manual_traverses=[],
                      manual_edm={"auto": {"traverse_grade": "一级"}})
    rep = r["pairing"]["traverse"]
    (route,) = rep["routes"]
    assert route["kind"] == "attached" and route["points"] == ["P0", "P1", "P2", "P3"] and route["rear"] == "Q0" and route["front"] == "Q1"
    from ctrlnet.store import snapshot
    res = closures_from_payload(snapshot(db, None)["payload"], traverse_check=True, **{k: r[k] for k in ("traverse_specs", "pairing")})
    t = res["networks"][0]["traverses"][0]
    assert t["f_beta_arcsec"] == pytest.approx(10.0, abs=1e-5) and t["ok"] and "pairing" in res
    # 正方形闭合导线（四个 90°，120 m）
    pts = "name,e,n,fixed\nA,0,0,0\nB,120,0,0\nC,120,120,0\nD,0,120,0\n"
    obs = ["id,type,from,to,backsight,value,unit"]
    for st, rear, front in (("A", "D", "B"), ("B", "A", "C"), ("C", "B", "D"), ("D", "C", "A")):
        obs.append(f"a{st},angle,{st},{front},{rear},90,deg")
    for a, b in (("A", "B"), ("B", "C"), ("C", "D"), ("D", "A")):
        obs.append(f"d{a},distance,{a},{b},,120,m")
    sq = make(tmp_path, pts, "\n".join(obs) + "\n", "sq.sqlite")
    r2 = resolve_specs(sq, None, traverse_check=True, edm_check=False, manual_traverses=[],
                       manual_edm={"auto": {"traverse_grade": "三级"}})
    (route2,) = r2["pairing"]["traverse"]["routes"]
    assert route2["kind"] == "closed" and route2["points"] == ["A", "B", "C", "D"]
    res2 = closures_from_payload(snapshot(sq, None)["payload"], traverse_check=True, **{k: r2[k] for k in ("traverse_specs", "pairing")})
    t2 = res2["networks"][0]["traverses"][0]
    assert t2["f_beta_arcsec"] == pytest.approx(0.0, abs=1e-6) and t2["checks"]["closure"]["f_m"] == pytest.approx(0.0, abs=1e-9) and t2["ok"]


def test_traverse_unpaired_override_and_no_grade(tmp_path):
    sys.path.insert(0, str(ROOT / "tests"))
    from test_traverse import _project
    db = _project(tmp_path)
    # 手填导线含 P1 → 自动让位
    man = [{"name": "手填", "grade": "一级", "kind": "attached", "points": ["P0", "P1", "P2", "P3"], "rear": "Q0", "front": "Q1"}]
    r = resolve_specs(db, None, traverse_check=True, edm_check=False, manual_traverses=man, manual_edm={"auto": {"traverse_grade": "三等"}})
    assert r["pairing"]["traverse"]["routes"] == [] and r["pairing"]["traverse"]["overridden"][0]["points"] == ["P0", "P1", "P2", "P3"]
    assert [t["name"] for t in r["traverse_specs"]] == ["手填"]
    # 没设置等级：说明原因，不报错
    r2 = resolve_specs(db, None, traverse_check=True, edm_check=False, manual_traverses=[], manual_edm={})
    assert "没有设置导线等级" in r2["pairing"]["traverse"]["note"] and r2["traverse_specs"] == []
    # 端点不是固定点：列为无法配对
    pts = "name,e,n,fixed\nQ0,-100,0,1\nP0,0,0,0\nP1,100,0,0\nP2,200,0,0\nQ1,300,0,1\n"
    obs = ["id,type,from,to,backsight,value,unit"]
    seq = ["Q0", "P0", "P1", "P2", "Q1"]
    for i in (1, 2, 3):
        obs.append(f"a{i},angle,{seq[i]},{seq[i + 1]},{seq[i - 1]},180,deg")
    for a, b in (("P0", "P1"), ("P1", "P2")):
        obs.append(f"d{a},distance,{a},{b},,100,m")
    db2 = make(tmp_path, pts, "\n".join(obs) + "\n", "open.sqlite")
    r3 = resolve_specs(db2, None, traverse_check=True, edm_check=False, manual_traverses=[], manual_edm={"auto": {"traverse_grade": "一级"}})
    assert r3["pairing"]["traverse"]["routes"] == []
    assert "不是固定点" in r3["pairing"]["traverse"]["unpaired"][0]["reason"] and "P0" in r3["pairing"]["traverse"]["unpaired"][0]["reason"]
    # 结果不报错：自动配对没找到导线时跳过导线网络，说明留在 pairing 里
    from ctrlnet.store import snapshot
    res = closures_from_payload(snapshot(db2, None)["payload"], traverse_check=True, **{k: r3[k] for k in ("traverse_specs", "pairing")})
    assert res["networks"] == [] and res["pairing"]["traverse"]["unpaired"]
    assert "无法配对" in closures_markdown(res)


# ---- §4.4.5 --------------------------------------------------------------------------------------
def test_gnss_height_check_hand_values():
    spec = {"n_height_points": 40, "checks": [
        {"from": "G1", "to": "G2", "d_km": 4.0, "dh_gnss_m": 1.0450, "dh_ref_m": 1.0000},   # 45 mm ≤ 60
        {"from": "G2", "to": "G3", "d_km": 4.0, "dh_gnss_m": -0.5700, "dh_ref_m": -0.5000}]}  # −70 mm > 60
    net = gnss_height_check(spec)
    a, b = net["checks"]
    assert a["limit_mm"] == pytest.approx(60.0) and a["diff_mm"] == pytest.approx(45.0) and a["ok"] is True
    assert b["diff_mm"] == pytest.approx(-70.0) and b["ok"] is False
    assert net["count"]["value"] == 3 and net["count"]["required"] == 3 and net["count"]["ok"] is True and net["n_failed"] == 1
    for total, need in ((60, 3), (61, 4), (81, 5), (None, 3)):
        got = gnss_height_check(dict(spec, n_height_points=total))["count"]["required"]
        assert got == need, (total, got)
    few = gnss_height_check({"checks": [spec["checks"][0]]})
    assert few["count"]["ok"] is False and few["n_failed"] == 1
    md = closures_markdown({"networks": edm_networks({"gnss_height": spec})})
    assert "卫星定位高程检验（GB 50026-2020 §4.4.5）" in md and "30√D" in md
    for bad in ({}, {"checks": []}, {"checks": [{"from": "A", "to": "A", "d_km": 1, "dh_gnss_m": 0, "dh_ref_m": 0}]},
                {"checks": [{"from": "A", "to": "B", "d_km": 0, "dh_gnss_m": 0, "dh_ref_m": 0}]}):
        with pytest.raises(ClosureError):
            gnss_height_check(bad)
    assert validate_specs({"gnss_height": spec})["gnss_height"]["n_height_points"] == 40
    with pytest.raises(ClosureError):
        validate_specs({"gnss_height": {"checks": []}})


# ---- CLI / API / report -------------------------------------------------------------------------
def test_off_by_default_and_cli_api_report(tmp_path):
    db = trig_project(tmp_path)
    save_project_specs(db, {"auto": {"trig": {"grade": "四等"}, "ranging": {"grade": "三等", "a_mm": 2, "b_mm_per_km": 2}}})
    env = {"PYTHONPATH": str(ROOT / "src"), "PATH": "/usr/bin:/bin"}
    base = [sys.executable, "-m", "ctrlnet.cli", "closures", "--project", str(db), "--format", "json"]
    # --edm-check 不带 --auto-pair：只用手填定义，此处没有，所以报错
    plain = subprocess.run(base + ["--edm-check"], capture_output=True, text=True, env=env, cwd=ROOT)
    assert plain.returncode == 2 and "没有测距 / 三角高程定义" in plain.stderr
    out = subprocess.run(base + ["--edm-check", "--auto-pair"], capture_output=True, text=True, env=env, cwd=ROOT)
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout)
    assert [n["network"] for n in got["networks"]] == ["trig_height"] and got["pairing"]["trig"]["sides"]
    md = subprocess.run(base[:-2] + ["--edm-check", "--auto-pair"], capture_output=True, text=True, env=env, cwd=ROOT).stdout
    assert "自动配对说明" in md and "配对：A–B" in md
    bad = subprocess.run([sys.executable, "-m", "ctrlnet.cli", "closures", "--auto-pair", "--traverses", str(tmp_path / "x.json")], capture_output=True, text=True, env=env, cwd=ROOT)
    assert bad.returncode != 0
    from ctrlnet.reportgen import build_report
    rep = build_report(db, out_dir=tmp_path / "o", closure_options={"edm_check": True, "auto_pair": True})["markdown"]
    assert "自动配对说明" in rep and "--auto-pair" in rep and "--edm-check" in rep
    from ctrlnet.webmap.app import create_app
    with TestClient(create_app(db)) as client:
        j = client.get("/api/closures?edm_check=true&auto_pair=true").json()
        assert j["networks"][0]["network"] == "trig_height" and j["pairing"]["rules"]
        assert client.get("/api/closures?edm_check=true").status_code == 422
        assert "自动配对说明" in client.get("/api/closures?edm_check=true&auto_pair=true&format=md").text
        r = client.get("/api/report?format=md&edm_check=true&auto_pair=true")
        assert r.status_code == 200 and "自动配对说明" in r.text
        assert client.put("/api/edm-checks", json={"edm_checks": {"auto": {"trig": {"grade": "三等"}}}}).status_code == 422
        assert client.put("/api/edm-checks", json={"edm_checks": {"auto": {"trig": {"grade": "五等"}}}}).status_code == 200
