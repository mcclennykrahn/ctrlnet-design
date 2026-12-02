"""导线检核（GB 50026-2020 表 3.3.1）手算验证。

全部算例都是可以手算的闭式几何，没有取自教科书的数字（没有打开过带完整数据的教科书算例）：
* 共线附合导线：起点 (N, E) = (0, 0) 向东，边长 100 m，所有角 180°；已知边方位角 90°。
  第 2 个角 +10″ 时 f_β = +10″，平均分配每角 −2.5″，方位角 90°−2.5″、90°+5″、90°+2.5″，
  f_N = −100·(sin(−2.5″) + sin 5″ + sin 2.5″) = −100·5″·4.8481368e-6 = −2.42407 mm。
* 末边 +0.03 m：f = 0.03 m，K = 0.03/300.03 = 1/10001。
* 闭合正方形（逆时针，4×90°）：边长 120 m 的三级，第一条边 +0.10 m 时 f = 0.10 m，ΣD = 480.10 m，
  K = 1/4801 ＜ 1/5000 超限；+0.09 m 时 1/5334 合格。
* 方位角闭合差限差 k√n：三等 n = 4 为 3.6×2 = 7.2″，一级 10×2 = 20″。
"""

from __future__ import annotations

import json
import subprocess
import sys
from math import radians, sin
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ctrlnet.closures import ClosureError, closures_from_payload, closures_markdown, gnss_closures, normalize_closure_options
from ctrlnet.gb50026_limits import TRAVERSE_2020
from ctrlnet.traverse import (
    grade_row, max_sides, project_specs, save_project_specs, spec_from_payload, traverse_closure,
    traverse_closures, traverses_from_payload, validate_specs,
)

ROOT = Path(__file__).resolve().parents[1]
SEC = 1.0 / 3600.0


def line_spec(grade="一级", f_arcsec=0.0, dists=(100.0, 100.0, 100.0), **kw):
    ang = [180.0, 180.0 + f_arcsec * SEC, 180.0, 180.0]
    return dict(name="L", grade=grade, kind="attached", angles_deg=ang, distances_m=list(dists),
                start_azimuth_deg=90.0, end_azimuth_deg=90.0, start_n=0.0, start_e=0.0, end_n=0.0, end_e=300.0, **kw)


def square(grade="三级", side=120.0, bump=0.0, **kw):
    return dict(name="S", grade=grade, kind="closed", angles_deg=[90.0] * 4,
                distances_m=[side + bump, side, side, side], **kw)


def test_table_rows_and_side_caps():
    assert [max_sides(r) for r in TRAVERSE_2020] == [4, 6, 8, 9, 12]  # 14/3, 9/1.5, 4/0.5, 2.4/0.25, 1.2/0.1
    assert grade_row("3")["name"] == "三等" and grade_row("一级")["name"] == "一级" and grade_row("三级")["name"] == "三级"
    with pytest.raises(ClosureError):
        grade_row("五等")
    for r in TRAVERSE_2020:  # k = 2 · 测角中误差
        assert r["azimuth_closure_k"] == pytest.approx(2 * r["angle_sigma_arcsec"])


def test_azimuth_closure_hand_values():
    r = traverse_closure(line_spec("一级", f_arcsec=10.0))
    assert r["f_beta_arcsec"] == pytest.approx(10.0, abs=1e-6) and r["n_angles"] == 4
    a = r["checks"]["azimuth"]
    assert a["limit_arcsec"] == pytest.approx(20.0) and a["ok"]
    assert r["angle_correction_arcsec"] == pytest.approx(-2.5, abs=1e-6)
    expect = -100.0 * 5.0 * radians(1.0 / 3600.0)  # −100·5″ in rad, metres
    assert r["checks"]["closure"]["f_n_m"] == pytest.approx(expect, rel=1e-4)
    assert abs(r["checks"]["closure"]["f_e_m"]) < 1e-6
    t = traverse_closure(line_spec("三等", f_arcsec=10.0))
    assert t["checks"]["azimuth"]["limit_arcsec"] == pytest.approx(7.2) and not t["checks"]["azimuth"]["ok"]
    assert "azimuth" in t["failed"] and not t["ok"]
    edge = traverse_closure(line_spec("一级", f_arcsec=20.0))  # |f| = limit → 合格（≤）
    assert edge["checks"]["azimuth"]["ok"]
    assert not traverse_closure(line_spec("一级", f_arcsec=21.0))["checks"]["azimuth"]["ok"]


def test_relative_and_absolute_closure():
    r = traverse_closure(line_spec("一级", dists=(100.0, 100.0, 100.03)))
    c = r["checks"]["closure"]
    assert c["f_m"] == pytest.approx(0.03, abs=1e-9) and c["relative_denominator"] == pytest.approx(300.03 / 0.03)
    assert c["short"] and c["mode"] == "absolute" and c["ok"]  # 0.3 km < 4/3 km
    long_ok = traverse_closure(square("三级", 120.0, 0.09))["checks"]["closure"]
    assert not long_ok["short"] and long_ok["relative_denominator"] == pytest.approx(480.09 / 0.09) and long_ok["ok"]
    long_bad = traverse_closure(square("三级", 120.0, 0.10))
    assert long_bad["checks"]["closure"]["relative_denominator"] == pytest.approx(4801.0, rel=1e-6)
    assert long_bad["failed"] == ["closure"] and not long_bad["ok"]
    # §3.3.2：短于表长 1/3（三级 0.4 km）时按绝对闭合差 0.13 m，相对 1/2400 本会超限
    short_ok = traverse_closure(square("三级", 60.0, 0.10))["checks"]["closure"]
    assert short_ok["short"] and short_ok["f_m"] == pytest.approx(0.10) and short_ok["ok"]
    assert not traverse_closure(square("三级", 60.0, 0.14))["checks"]["closure"]["ok"]
    exact = traverse_closure(square("四等", 100.0))
    assert exact["checks"]["closure"]["f_m"] == pytest.approx(0.0, abs=1e-9) and exact["f_beta_arcsec"] == pytest.approx(0.0, abs=1e-6)


def test_closed_orientation_clockwise_and_no_azimuth_needed():
    cw = dict(name="C", grade="一级", kind="closed", angles_deg=[270.0] * 4, distances_m=[100.0] * 4)
    r = traverse_closure(cw)
    assert r["orientation"] == "cw" and r["f_beta_arcsec"] == pytest.approx(0.0, abs=1e-6)
    ccw = traverse_closure(dict(cw, angles_deg=[90.0 + 20 * SEC, 90.0, 90.0, 90.0]))
    assert ccw["orientation"] == "ccw" and ccw["f_beta_arcsec"] == pytest.approx(20.0, abs=1e-6)
    assert ccw["f_beta_basis"] == "Σβ − (n−2)·180°"
    tri = traverse_closure(dict(name="T", grade="一级", kind="closed", angles_deg=[60.0] * 3, distances_m=[100.0] * 3))
    assert tri["f_beta_arcsec"] == pytest.approx(0.0, abs=1e-6) and tri["checks"]["closure"]["f_m"] == pytest.approx(0.0, abs=1e-9)


def test_side_count_length_flags_and_declared_accuracy():
    five = dict(name="F", grade="三等", kind="closed", angles_deg=[108.0] * 5, distances_m=[1000.0] * 5)
    r = traverse_closure(five)
    assert r["checks"]["sides"] == {"value": 5, "limit": 4, "table": "14/3 = 4.67", "ok": False}
    assert "sides" in r["failed"]
    # 一级长度 4 km：5 km 超限；1:1000 放长到 2 倍 = 8 km 合格；四等不适用放长
    long5 = dict(name="Z", grade="一级", kind="closed", angles_deg=[90.0] * 4, distances_m=[1250.0] * 4)
    assert not traverse_closure(long5)["checks"]["length"]["ok"]
    relaxed = traverse_closure(dict(long5, scale_1000=True))
    assert relaxed["checks"]["length"]["limit_km"] == pytest.approx(8.0) and relaxed["checks"]["length"]["ok"] and relaxed["scale_1000"]
    g4 = traverse_closure(dict(long5, grade="四等", distances_m=[2500.0] * 4, scale_1000=True))  # 10 km > 9 km，不放长
    assert g4["checks"]["length"]["limit_km"] == pytest.approx(9.0) and not g4["checks"]["length"]["ok"] and not g4["scale_1000"]
    # §3.3.3：结点间导线段 ≤ 表列长度的 70%（四等 9 km → 6.3 km）
    node6 = dict(name="N", grade="四等", kind="closed", angles_deg=[90.0] * 4, distances_m=[1500.0] * 4)
    assert traverse_closure(dict(node6, between_nodes=True))["checks"]["length"]["ok"]
    node7 = traverse_closure(dict(node6, distances_m=[1600.0] * 4, between_nodes=True))
    assert node7["checks"]["length"]["limit_km"] == pytest.approx(6.3) and not node7["checks"]["length"]["ok"]
    # 平均边长只作提醒
    adv = traverse_closure(square("三级", 120.0))["advisory"]["mean_side"]
    assert adv["ok"] is False and traverse_closure(square("三级", 120.0))["ok"]
    # 申报精度（输入了才判定）
    d = traverse_closure(square("三等", 100.0, angle_sigma_arcsec=2.0, distance_sigma_mm=21.0, distance_relative_denominator=150000))
    assert d["checks"]["angle_sigma"]["ok"] is False and d["checks"]["distance_sigma"]["ok"] is False
    assert d["checks"]["distance_relative"]["ok"] and set(d["failed"]) == {"angle_sigma", "distance_sigma"}
    assert traverse_closure(square("三等", 100.0))["checks"]["angle_sigma"] is None


def test_aggregate_angle_estimate_is_reference_only():
    items = [line_spec("一级", f_arcsec=10.0), line_spec("一级", f_arcsec=-10.0)]
    net = traverse_closures(items)
    est = net["angle_estimate"]
    assert est["m_beta_arcsec"] == pytest.approx((100.0 / 4) ** 0.5, abs=1e-6)  # √([f²/n]/N) = 5″
    assert est["table_arcsec"] == 5.0 and est["ok"] and net["n_failed"] == 0
    mixed = traverse_closures([line_spec("一级"), line_spec("三等")])
    assert mixed["angle_estimate"]["table_arcsec"] is None and mixed["angle_estimate"]["ok"] is None
    with pytest.raises(ClosureError):
        traverse_closures([])


def test_bad_inputs():
    with pytest.raises(ClosureError, match="应有 4 个角"):
        traverse_closure(dict(line_spec(), angles_deg=[180.0] * 3))
    with pytest.raises(ClosureError, match="大于 0"):
        traverse_closure(square("三级", 0.0))
    with pytest.raises(ClosureError, match="kind"):
        traverse_closure(dict(square(), kind="open"))
    with pytest.raises(ClosureError, match="缺少"):
        traverse_closure({"name": "x", "grade": "三级", "kind": "closed"})


# ---- from a project payload ---------------------------------------------------------------------
def payload_line(f_arcsec=0.0, bump=0.0, swap=False):
    """Q0(0,−100) P0(0,0) P1(0,100) P2(0,200) P3(0,300) Q1(0,400)，沿东（E 增大），N=0。"""
    pts = [{"id": n, "e": e, "n": 0.0, "role": "fixed" if n in ("Q0", "P0", "P3", "Q1") else "free"}
           for n, e in (("Q0", -100.0), ("P0", 0.0), ("P1", 100.0), ("P2", 200.0), ("P3", 300.0), ("Q1", 400.0))]
    obs = []
    seq = ["Q0", "P0", "P1", "P2", "P3", "Q1"]
    for i in range(1, 5):
        v = 180.0 + (f_arcsec * SEC if seq[i] == "P1" else 0.0)
        row = dict(type="angle", id=f"a{i}", station=seq[i], rear=seq[i - 1], front=seq[i + 1], value_deg=v, enabled=True)
        if swap and i == 2:
            row.update(rear=seq[i + 1], front=seq[i - 1], value_deg=360.0 - v)
        obs.append(row)
    for i, (a, b) in enumerate((("P0", "P1"), ("P1", "P2"), ("P2", "P3"))):
        obs.append(dict(type="distance", id=f"d{i}", **{"from": a, "to": b}, value_m=100.0 + (bump if i == 2 else 0.0), enabled=True))
    return {"points": pts, "observations": obs}


def test_spec_from_payload_attached_matches_raw_example():
    spec = dict(name="T", grade="一级", kind="attached", points=["P0", "P1", "P2", "P3"], rear="Q0", front="Q1")
    raw = spec_from_payload(payload_line(f_arcsec=10.0), spec)
    assert raw["start_azimuth_deg"] == pytest.approx(90.0) and raw["end_azimuth_deg"] == pytest.approx(90.0)
    assert raw["angles_deg"][1] == pytest.approx(180.0 + 10.0 * SEC) and raw["distances_m"] == [100.0, 100.0, 100.0]
    r = traverses_from_payload(payload_line(f_arcsec=10.0), [spec])["traverses"][0]
    assert r["f_beta_arcsec"] == pytest.approx(10.0, abs=1e-6) and r["ok"]
    assert r["checks"]["closure"]["f_n_m"] == pytest.approx(-100.0 * 5.0 * radians(SEC), rel=1e-4)
    swapped = spec_from_payload(payload_line(swap=True), spec)  # 反向记录的角度换算成 360°−β
    assert swapped["angles_deg"][1] == pytest.approx(180.0)
    bump = traverses_from_payload(payload_line(bump=0.03), [spec])["traverses"][0]["checks"]["closure"]
    assert bump["f_m"] == pytest.approx(0.03, abs=1e-9)


def test_spec_from_payload_errors_and_closed():
    pl = payload_line()
    with pytest.raises(ClosureError, match="不是已知点"):
        spec_from_payload(pl, dict(name="T", grade="一级", points=["P0", "P1"], rear="P2", front="Q1"))
    pl["observations"] = [o for o in pl["observations"] if o["id"] != "d1"]
    with pytest.raises(ClosureError, match="P1–P2 的边长"):
        spec_from_payload(pl, dict(name="T", grade="一级", points=["P0", "P1", "P2", "P3"], rear="Q0", front="Q1"))
    pl2 = payload_line()
    pl2["observations"] = [o for o in pl2["observations"] if o["id"] != "a2"]
    with pytest.raises(ClosureError, match="缺少 P1 点的 P0→P2 角度"):
        spec_from_payload(pl2, dict(name="T", grade="一级", points=["P0", "P1", "P2", "P3"], rear="Q0", front="Q1"))
    sq_pts = [{"id": n, "e": e, "n": nn, "role": "free"} for n, e, nn in (("A", 0, 0), ("B", 100, 0), ("C", 100, 100), ("D", 0, 100))]
    obs = []
    ring = ["A", "B", "C", "D"]
    for i, n in enumerate(ring):  # 顺时针行走 A→B→C→D：N 向上 E 向右，左角 = 外角 270°
        obs.append(dict(type="angle", id=f"a{i}", station=n, rear=ring[i - 1], front=ring[(i + 1) % 4], value_deg=270.0, enabled=True))
        obs.append(dict(type="distance", id=f"d{i}", **{"from": n, "to": ring[(i + 1) % 4]}, value_m=100.0, enabled=True))
    r = traverses_from_payload({"points": sq_pts, "observations": obs}, [dict(name="Q", grade="一级", kind="closed", points=ring)])
    assert r["traverses"][0]["orientation"] == "cw" and r["traverses"][0]["f_beta_arcsec"] == pytest.approx(0.0, abs=1e-6)


def test_closures_from_payload_and_markdown():
    spec = dict(name="T", grade="一级", kind="attached", points=["P0", "P1", "P2", "P3"], rear="Q0", front="Q1")
    res = closures_from_payload(payload_line(f_arcsec=30.0), traverse_check=True, traverse_specs=[spec])
    net = res["networks"][0]
    assert net["network"] == "traverse" and net["n_failed"] == 1 and res["n_failed"] == 1  # 30″ > 20″
    md = closures_markdown(res)
    assert "导线（GB 50026-2020 表 3.3.1）" in md and "**超限**（方位角闭合差）" in md and "参考" in md
    assert closures_from_payload(payload_line())["networks"] == []  # 默认不检核导线
    with pytest.raises(ClosureError):
        closures_from_payload(payload_line(), traverse_check=True, traverse_specs=[])
    assert normalize_closure_options({"traverse_check": True})["traverse_check"] is True
    assert "traverse_check" not in normalize_closure_options(None) and "ring_sides" not in normalize_closure_options(None)
    with pytest.raises(ClosureError):
        normalize_closure_options({"ring_sides": "x"})


def test_validate_specs():
    assert validate_specs([]) == []
    with pytest.raises(ClosureError):
        validate_specs({"a": 1})
    with pytest.raises(ClosureError, match="rear"):
        validate_specs([dict(grade="一级", kind="attached", points=["A", "B"])])
    with pytest.raises(ClosureError):
        validate_specs([dict(grade="九级", points=["A", "B"], kind="closed")])
    assert validate_specs([dict(grade="四等", kind="closed", points=["A", "B", "C"])])[0]["grade"] == "四等"


# ---- GNSS §3.2.4(4) ring-sides reminder ---------------------------------------------------------
def _ring(n):
    import math
    pts = [{"name": f"R{i}", "x": 1000.0 * math.cos(2 * math.pi * i / n), "y": 1000.0 * math.sin(2 * math.pi * i / n),
            "z": 0.0, "fixed": i == 0} for i in range(n)]
    rows = []
    for i in range(n):
        a, b = pts[i], pts[(i + 1) % n]
        rows.append({"id": f"B{i}", "from": a["name"], "to": b["name"], "dX": b["x"] - a["x"], "dY": b["y"] - a["y"], "dZ": 0.0})
    return pts, rows


def test_ring_sides_reminder_is_opt_in_and_not_a_failure():
    pts, rows = _ring(7)
    off = gnss_closures(pts, rows, a_mm=5, b_ppm=0)
    assert "ring_sides" not in off
    on = gnss_closures(pts, rows, a_mm=5, b_ppm=0, ring_sides="gb50026-2020")
    rs = on["ring_sides"]
    assert rs["limit"] == 6 and rs["n_checked"] == 1 and rs["over"][0]["n"] == 7
    assert on["n_failed"] == off["n_failed"] == 0  # 提醒，不计入不合格
    md = closures_markdown({"networks": [on]})
    assert "§3.2.4(4)" in md and "不宜多于 6 条" in md and "（7 条）" in md
    pts6, rows6 = _ring(6)
    ok = gnss_closures(pts6, rows6, a_mm=5, b_ppm=0, ring_sides="gb50026-2020")["ring_sides"]
    assert ok["over"] == [] and "均不多于 6 条" in closures_markdown({"networks": [gnss_closures(pts6, rows6, a_mm=5, b_ppm=0, ring_sides="gb50026-2020")]})
    with pytest.raises(ClosureError):
        gnss_closures(pts, rows, ring_sides="bogus")


# ---- CLI / API / report ---------------------------------------------------------------------------
def _project(tmp_path, specs=None):
    from ctrlnet.fieldio import create_project
    pl = payload_line(f_arcsec=10.0)
    pts = ["name,e,n,fixed"] + [f"{p['id']},{p['e']},{p['n']},{int(p['role'] == 'fixed')}" for p in pl["points"]]
    obs = ["id,type,from,to,backsight,value,unit"]
    for o in pl["observations"]:
        if o["type"] == "distance":
            obs.append(f"{o['id']},distance,{o['from']},{o['to']},,{o['value_m']},m")
        else:
            obs.append(f"{o['id']},angle,{o['station']},{o['front']},{o['rear']},{o['value_deg']!r},deg")
    db = tmp_path / "t.sqlite"
    create_project(db, "\n".join(pts) + "\n", observations_text="\n".join(obs) + "\n", name="trav", crs="LOCAL")
    return db


def test_cli_standalone_and_project_api_report(tmp_path):
    env = {"PYTHONPATH": str(ROOT / "src"), "PATH": "/usr/bin:/bin"}
    raw = tmp_path / "t.json"
    raw.write_text(json.dumps([line_spec("三等", f_arcsec=10.0)]))
    out = subprocess.run([sys.executable, "-m", "ctrlnet.cli", "closures", "--traverses", str(raw), "--format", "json", "--strict"],
                         capture_output=True, text=True, env=env, cwd=ROOT)
    assert out.returncode == 1, out.stderr  # 10″ > 7.2″，--strict 退出码 1
    got = json.loads(out.stdout)["networks"][0]
    assert got["network"] == "traverse" and got["traverses"][0]["failed"] == ["azimuth"]
    md = subprocess.run([sys.executable, "-m", "ctrlnet.cli", "closures", "--traverses", str(raw)], capture_output=True, text=True, env=env, cwd=ROOT)
    assert "导线（GB 50026-2020 表 3.3.1）" in md.stdout and md.returncode == 0

    db = _project(tmp_path)
    spec = dict(name="T", grade="一级", kind="attached", points=["P0", "P1", "P2", "P3"], rear="Q0", front="Q1")
    saved = save_project_specs(db, [spec])
    assert project_specs(db) == saved
    c = subprocess.run([sys.executable, "-m", "ctrlnet.cli", "closures", "--project", str(db), "--traverse-check", "--format", "json"],
                       capture_output=True, text=True, env=env, cwd=ROOT)
    assert c.returncode == 0, c.stderr
    assert json.loads(c.stdout)["networks"][0]["traverses"][0]["ok"]
    from ctrlnet.reportgen import build_report
    rep = build_report(db, out_dir=tmp_path / "o", closure_options={"traverse_check": True})["markdown"]
    assert "导线（GB 50026-2020 表 3.3.1）" in rep and "--traverse-check" in rep
    from ctrlnet.webmap.app import create_app
    with TestClient(create_app(db)) as client:
        assert client.get("/api/traverses").json()["traverses"][0]["name"] == "T"
        j = client.get("/api/closures?traverse_check=true").json()["networks"][0]
        assert j["network"] == "traverse" and j["traverses"][0]["f_beta_arcsec"] == pytest.approx(10.0, abs=1e-5)
        assert "导线（GB 50026-2020" in client.get("/api/closures?traverse_check=true&format=md").text
        r = client.get("/api/report?format=md&traverse_check=true")
        assert r.status_code == 200 and "导线（GB 50026-2020" in r.text
        assert client.put("/api/traverses", json={"traverses": [{"grade": "九级", "kind": "closed", "points": ["A", "B", "C"]}]}).status_code == 422
        assert client.put("/api/traverses", json={"traverses": []}).json()["traverses"] == []
        assert client.get("/api/traverses").json()["traverses"] == []
        assert client.get("/api/closures?traverse_check=true").status_code == 422  # 没有导线定义
        assert client.get("/api/closures").status_code in (200, 422)
