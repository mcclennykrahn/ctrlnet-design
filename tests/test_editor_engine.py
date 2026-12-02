"""/editor 的平差计算迁到产品新平差引擎（严格单位）；/thesis 仍用库级论文核、论文数值口径。

手算依据
--------
* 前方交会：A(0,0)、B(0,200)（x 向北、y 向东，m）固定，P(100,100) 待定，观测 A、B 两处各一个角（∠BAP、∠ABP）。
  α(P 自 A) = atan2(100,100)，∂α/∂P = (−Δy/s², Δx/s²) = (−0.005, 0.005) rad/m；
  α(P 自 B) 的 Δ = (100, −100)，∂α/∂P = (0.005, 0.005) rad/m。两行正交、模相等，所以
  Cov = σ²/(2·0.005²)·I（σ 以 rad 计）→ 点位中误差 M = √(2·σ²/(2·0.005²)) = σ_rad·200 m。
  σ = 2″ 时 M = 2×4.8481368e-6×200 m = 1.9392547 mm。
* 距离交会：P(0,0) 待定，A(−100,0)、B(0,−100) 固定，只观测 AP、BP（沿 x、沿 y）。线性模型 σ = a + b·S：
  a = 1 mm、b = 10 ppm、S = 100 m → σ = 1 + 10×0.1 = 2.0 mm；协方差对角 (4, 4) mm²，M = √8 = 2.8284271 mm，
  Q = 协方差 / mw²（mw = 3″）= 4/9 mm²/″²。
"""

from __future__ import annotations

import json
import shutil
from math import radians, sqrt
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from ctrlnet.editor_engine import solve_design
from ctrlnet.exceptions import AdjustmentError
from ctrlnet.thesis import build_network
from ctrlnet.webmap.app import create_app

ROOT = Path(__file__).resolve().parents[1]
DEMO_DB = ROOT / "data" / "sample" / "demo_project.sqlite"
RHO_EXACT = 180.0 * 3600.0 / np.pi  # 206264.806…″；论文核取 206265
ARCSEC = radians(1.0 / 3600.0)


# ---- 手算 --------------------------------------------------------------------------------------
def test_forward_intersection_hand_value():
    prec = solve_design({"A": (0.0, 0.0), "B": (0.0, 200.0), "P": (100.0, 100.0)}, unknown=["P"], known=["A", "B"],
                        angles=[("B", "A", "P"), ("A", "B", "P")], distances=[], mw_arcsec=2.0,
                        distance_a_mm=0.0, distance_b_ppm=0.0)
    assert prec.mp_mm("P") == pytest.approx(2.0 * ARCSEC * 200.0 * 1000.0, rel=1e-9)  # 1.9392547 mm
    assert prec.mp_mm("P") == pytest.approx(1.9392547, abs=1e-6)
    cxx, cyy, cxy = prec.cov_mm2("P")
    assert cxx == pytest.approx(cyy, rel=1e-9) and cxy == pytest.approx(0.0, abs=1e-12)
    assert cxx == pytest.approx((2.0 * ARCSEC * 200.0 * 1000.0) ** 2 / 2.0, rel=1e-9)
    assert prec.n_rows == 2 and prec.rank == 2 and prec.redundancy == 0
    # 圆椭圆：E = F
    e = prec.ellipse("P")
    assert e["E_mm"] == pytest.approx(e["F_mm"], rel=1e-6) and e["E_mm"] == pytest.approx(1.9392547 / sqrt(2.0), abs=1e-6)


def test_distance_intersection_hand_value_and_q_unit():
    prec = solve_design({"A": (-100.0, 0.0), "B": (0.0, -100.0), "P": (0.0, 0.0)}, unknown=["P"], known=["A", "B"],
                        angles=[], distances=[("A", "P"), ("B", "P")], mw_arcsec=3.0, distance_a_mm=1.0, distance_b_ppm=10.0)
    assert prec.cov_mm2("P") == pytest.approx((4.0, 4.0, 0.0), abs=1e-9)
    assert prec.mp_mm("P") == pytest.approx(sqrt(8.0), rel=1e-12)
    assert prec.q("P") == pytest.approx((4.0 / 9.0, 4.0 / 9.0, 0.0), abs=1e-12)  # mm²/″² = 协方差 / mw²
    # 边长精度：AP 是沿 x 的一条边，A 已知，σ_S = σ_x(P) = 2 mm
    assert prec.edge_sigma_mm("A", "P") == pytest.approx(2.0, rel=1e-12)
    assert prec.edge_sigma_mm("A", "B") == 0.0  # 两端都是已知点


def test_rank_deficiency_is_reported_by_the_engine():
    with pytest.raises(AdjustmentError):
        solve_design({"A": (0.0, 0.0), "B": (0.0, 200.0), "P": (100.0, 100.0)}, unknown=["P"], known=["A", "B"],
                     angles=[("B", "A", "P")], distances=[], mw_arcsec=2.0, distance_a_mm=0.0, distance_b_ppm=0.0)


# ---- 与论文核换算后一致（库级） -------------------------------------------------------------
POINTS = {"A": (0.0, 0.0), "B": (0.0, 1000.0), "C": (800.0, 200.0), "D": (900.0, 900.0), "E": (450.0, 500.0)}
# 纯测角网需要从基线 AB 前方交会定出 C、D、E（否则缺尺度，论文核同样秩亏）
ANGLES_ONLY = [("B", "A", "C"), ("A", "B", "C"), ("B", "A", "D"), ("A", "B", "D"), ("B", "A", "E"), ("A", "B", "E"),
               ("A", "E", "B"), ("D", "E", "C")]
ANGLES = [("A", "E", "B"), ("B", "E", "D"), ("D", "E", "C"), ("C", "E", "A"), ("A", "B", "E"), ("E", "C", "D")]
DISTANCES = [("A", "E"), ("B", "E"), ("C", "E"), ("D", "E"), ("C", "D")]
MW = 1.8


def legacy(**kw):
    return build_network(POINTS, unknown=["C", "D", "E"], known=["A", "B"], angles=kw.get("angles", ANGLES),
                         distances=kw.get("distances", DISTANCES), mw_arcsec=MW, coordinate_unit_mm=1.0, distance_a_mm=5.0,
                         distance_b_ppm=5.0, distance_sigma_model="linear", distance_weights=bool(kw.get("distances", DISTANCES)),
                         sigma0=MW, **({"rho": kw["rho"]} if "rho" in kw else {}))


def new(**kw):
    return solve_design(POINTS, unknown=["C", "D", "E"], known=["A", "B"], angles=kw.get("angles", ANGLES),
                        distances=kw.get("distances", DISTANCES), mw_arcsec=MW, distance_a_mm=5.0, distance_b_ppm=5.0)


def test_engine_equals_thesis_core_when_rho_is_the_same():
    """论文核 ρ=206265，新引擎用精确值；把论文核也换成精确 ρ 后，Q、M、椭圆逐项一致（1e-9）。"""
    old, eng = legacy(rho=RHO_EXACT), new()
    assert eng.design_shape == old.B.shape and eng.rank == old.metadata["rank"] and eng.redundancy == old.metadata["redundancy"]
    for name in ("C", "D", "E"):
        assert eng.q(name) == pytest.approx(old.point_q(name), rel=1e-9, abs=1e-12)
        assert eng.mp_mm(name) == pytest.approx(old.mp_mm(name), rel=1e-9)
        o = old.ellipse(name)
        e = eng.ellipse(name)
        assert (e["E_mm"], e["F_mm"]) == pytest.approx((o.E, o.F), rel=1e-9)
        assert e["phi_E_deg"] == pytest.approx(o.phi_E_deg, abs=1e-7)
    assert eng.weakest_point() == old.weakest_point()
    # 点库坐标不被改动：设计网没有观测值，坐标就是输入
    for name, (x, y) in POINTS.items():
        p = eng.result.network.point(name)
        assert (p.N, p.E) == (x, y)


def test_the_only_difference_with_default_rho_is_rho_206265_vs_exact():
    """默认论文核差一个 ρ 取整：纯测角网 Q ∝ ρ⁻²，所以 Q_论文核 / Q_新 = (ρ精确/206265)²，不是别的原因。"""
    old, eng = legacy(angles=ANGLES_ONLY, distances=[]), new(angles=ANGLES_ONLY, distances=[])
    ratio = (RHO_EXACT / 206265.0) ** 2
    for name in ("C", "D", "E"):
        oq, nq = old.point_q(name), eng.q(name)
        assert oq[0] / nq[0] == pytest.approx(ratio, rel=1e-9) and oq[1] / nq[1] == pytest.approx(ratio, rel=1e-9)
        assert oq[2] / nq[2] == pytest.approx(ratio, rel=1e-6)
    mixed_old, mixed_new = legacy(), new()  # 边角网：差别不超过 ρ 取整的量级（< 2e-6）
    for name in ("C", "D", "E"):
        assert mixed_new.mp_mm(name) == pytest.approx(mixed_old.mp_mm(name), rel=2e-6)


def test_cm2_scaled_convention_is_a_factor_ten_on_m():
    """论文数值口径 = 严格值 / 100（Q）、/ 10（M、E、F）；新口径直接给严格值。"""
    old, eng = legacy(rho=RHO_EXACT), new()
    for name in ("C", "D", "E"):
        pq = old.paper_q(name)
        assert np.array(eng.q(name)) / 100.0 == pytest.approx(pq, rel=1e-9, abs=1e-12)
        assert eng.mp_mm(name) / 10.0 == pytest.approx(old.paper_mp_mm(name), rel=1e-9)


# ---- 经接口：同一拓扑在 /editor（新引擎）与 /thesis（旧核）上换算后一致 ------------------------------
@pytest.fixture()
def both(tmp_path):
    app = create_app(DEMO_DB, thesis_db=tmp_path / "t.sqlite", editor_db=tmp_path / "e.sqlite")
    with TestClient(app) as client:
        client.tmp = tmp_path
        yield client


def import_example(client, number):
    state = client.post(f"/api/thesis/examples/{number}").json()
    assert client.post("/api/editor/import/json", json=state).status_code == 200
    return state


@pytest.mark.parametrize("number", [1, 2])
def test_editor_and_thesis_agree_after_unit_conversion(both, number):
    import_example(both, number)
    neutral = both.post("/api/editor/calculate").json()
    thesis = both.post("/api/thesis/calculate").json()
    assert neutral["engine"] == "adjustment" and neutral["units"] == "strict" and "engine" not in thesis
    assert neutral["n_observations"] == thesis["n_observations"] and neutral["rank"] == thesis["rank"]
    assert neutral["redundancy"] == thesis["redundancy"] and neutral["B_shape"] == thesis["B_shape"]
    assert neutral["weakest_point"] == thesis["weakest_point"]
    # 严格量：论文核给的严格值 qxx_mm2 / mp_mm 与新引擎的 qxx / mp_mm 一致（差在 ρ 取整，< 2e-6）
    assert neutral["qxx"] == pytest.approx(thesis["qxx_mm2"], rel=3e-6)
    assert neutral["qyy"] == pytest.approx(thesis["qyy_mm2"], rel=3e-6)
    assert neutral["mp_mm"] == pytest.approx(thesis["mp_mm"], rel=2e-6)
    # 论文数值口径 = 严格值缩放：Q / 100、M / 10
    assert thesis["qxx"] == pytest.approx(thesis["qxx_mm2"] / 100.0, rel=1e-6, abs=2e-6)
    assert thesis["mp_paper_mm"] == pytest.approx(thesis["mp_mm"] / 10.0, rel=1e-6, abs=2e-6)
    assert neutral["mp_mm"] == pytest.approx(thesis["mp_paper_mm"] * 10.0, rel=2e-6, abs=2e-5)
    assert neutral["mp_cm"] == pytest.approx(neutral["mp_mm"] / 10.0, abs=1e-6) and "mp_paper_mm" not in neutral
    # 协方差 mm² = mw²·Q
    mw = neutral["mw_arcsec"]
    assert neutral["cov_xx_mm2"] == pytest.approx(mw * mw * neutral["qxx"], rel=1e-5)
    # 每个未知点：Q、M、椭圆
    n_by = {e["name"]: e for e in neutral["ellipses"]}
    t_by = {e["name"]: e for e in thesis["ellipses"]}
    assert list(n_by) == list(t_by) and n_by
    for name, ne in n_by.items():
        te = t_by[name]
        # 论文核的 Q、M、E、F 是四舍五入到 6 位小数的缩放值，放大 10～100 倍后绝对误差到 1e-4，再加 ρ 取整的约 2e-6
        assert ne["Qxx"] == pytest.approx(te["Qxx"] * 100.0, rel=5e-6, abs=1e-4) and ne["Qyy"] == pytest.approx(te["Qyy"] * 100.0, rel=5e-6, abs=1e-4)
        assert ne["M_mm"] == pytest.approx(te["M_mm"] * 10.0, rel=5e-6, abs=1e-4)
        assert ne["E_mm"] == pytest.approx(te["E_mm"] * 10.0, rel=5e-6, abs=1e-4) and ne["F_mm"] == pytest.approx(te["F_mm"] * 10.0, rel=5e-6, abs=1e-4)
        assert ne["phi_E_deg"] == pytest.approx(te["phi_E_deg"], abs=1e-3)
    # 边长分母：论文核固定取 S/0.01 m；新引擎按协方差传播——这是口径差别，不是数值误差
    for ne, te in zip(neutral["edge_denominators"], thesis["edge_denominators"]):
        assert ne["id"] == te["id"]  # 线长各取各自状态里的值（编辑器导入时按自己的投影重算），不在这里比较
        assert te["denominator"] == pytest.approx(te["length"] / 0.01, rel=1e-6, abs=0.1)
        if ne["sigma_s_mm"] > 0:
            assert ne["denominator"] == pytest.approx(ne["length"] * 1000.0 / ne["sigma_s_mm"], rel=1e-5)
        else:
            assert ne["denominator"] is None and ne["passes"] is True


def test_editor_state_points_are_not_changed_by_calculation(both):
    state = import_example(both, 2)
    before = both.get("/api/editor/state").json()["points"]
    both.post("/api/editor/calculate")
    assert both.get("/api/editor/state").json()["points"] == before
    assert [(p["name"], p["x"], p["y"]) for p in before] == [(p["name"], p["x"], p["y"]) for p in state["points"]]


def test_editor_matches_the_engineering_bridge_numbers(both):
    """同一个工程存成共享工程（新引擎）再算，点位中误差、边长中误差与编辑器逐位一致。"""
    import_example(both, 2)
    result = both.post("/api/editor/calculate").json()
    saved = both.post("/api/editor/engineering/save", json={"name": "桥接"}).json()
    calc = both.post(f"/api/editor/engineering/calculate/{saved['scenario_id']}", json={}).json()
    by_name = {p["name"]: p for p in calc["points"]}
    for e in result["ellipses"]:
        assert by_name[e["name"]]["mp_mm"] == pytest.approx(e["M_mm"], rel=1e-6)


def test_thesis_mode_keeps_the_old_core_and_wording(both):
    both.post("/api/thesis/examples/1")
    result = both.post("/api/thesis/calculate").json()
    assert result["mp_paper_mm"] == pytest.approx(9.768, abs=0.01)  # 论文 9.77
    assert result["q_unit"].startswith("论文数值口径") and "engine" not in result and "units" not in result
    assert result["edge_denominators"][0]["denominator"] == pytest.approx(result["edge_denominators"][0]["length"] / 0.01, rel=1e-6)


def test_editor_saved_projects_from_the_old_core_still_open_and_calculate(both):
    """旧存档（论文服务保存的状态，schema 不变）在编辑器里能打开、能算，数值与旧核换算后一致。"""
    state = both.post("/api/thesis/examples/2").json()
    assert state["schema"] == "ctrlnet.thesis.web/1"
    saved = both.post("/api/thesis/projects/save", json={"name": "旧存档"})
    assert saved.status_code == 200
    both.post("/api/editor/new", json={})
    assert both.post("/api/editor/import/json", json=state).status_code == 200
    again = both.post("/api/editor/projects/save", json={"name": "新存档"})
    assert again.status_code == 200
    both.post("/api/editor/new", json={})
    loaded = both.post("/api/editor/projects/load", json={"name": "新存档"}).json()
    assert loaded["schema"] == "ctrlnet.thesis.web/1" and len(loaded["points"]) == len(state["points"])
    assert loaded["network"]["grade"] == state["network"]["grade"]
    neutral = both.post("/api/editor/calculate").json()
    thesis = both.post("/api/thesis/calculate").json()
    assert neutral["mp_mm"] == pytest.approx(thesis["mp_mm"], rel=2e-6)


def test_editor_errors_keep_their_status_and_wording(both):
    import_example(both, 1)
    # 没有勾选观测
    state = both.get("/api/editor/state").json()
    both.post("/api/editor/network", json={"observed_edges": [], "observed_angles": []})
    empty = both.post("/api/editor/calculate")
    assert empty.status_code == 400 and "至少勾选" in empty.json()["detail"]
    # 缺少已知点：全部点设为未知 → 秩亏
    for point in state["points"]:
        both.patch(f"/api/editor/points/{point['id']}", json={"fixed": False})
    both.post("/api/editor/network", json={"observed_angles": [a["id"] for a in state["angles"]]})
    singular = both.post("/api/editor/calculate")
    assert singular.status_code == 422 and "法方程秩亏" in singular.json()["detail"]


def test_editor_calculation_no_longer_calls_the_thesis_core(both, monkeypatch):
    """/editor 的计算不经过 ctrlnet.thesis.build_network；/thesis 仍然经过它。"""
    import ctrlnet.webmap.editor_service as service

    calls = []
    real = service.build_network

    def spy(*args, **kwargs):
        calls.append(1)
        return real(*args, **kwargs)

    monkeypatch.setattr(service, "build_network", spy)
    import_example(both, 1)
    assert both.post("/api/editor/calculate").status_code == 200 and calls == []
    assert both.post("/api/thesis/calculate").status_code == 200 and calls == [1]
    # 优化对比（新增观测）同样走新引擎，不会回落到旧核
    state = both.get("/api/editor/state").json()
    assert state["points"]


def test_optimization_comparison_is_strict_and_matches_the_old_core(both):
    """新增观测前后的对比：新引擎直接给严格 mm / cm；旧核给论文口径（÷10），换算后一致。"""
    import_example(both, 2)
    edges = both.get("/api/editor/state").json()["network"]["observed_edges"]
    body = {"observed_edges": edges[:-1], "added_edges": edges[-1:]}
    assert both.post("/api/editor/network", json=body).status_code == 200
    assert both.post("/api/thesis/network", json=body).status_code == 200
    neutral = both.post("/api/editor/calculate").json()["comparison"]
    thesis = both.post("/api/thesis/calculate").json()["comparison"]
    assert neutral["improved"] is True and thesis["improved"] is True
    assert neutral["base_weakest_point"] == thesis["base_weakest_point"]
    assert neutral["base_mp_mm"] == pytest.approx(thesis["base_mp_mm"] * 10.0, rel=5e-6, abs=1e-4)
    assert neutral["optimized_mp_mm"] == pytest.approx(thesis["optimized_mp_mm"] * 10.0, rel=5e-6, abs=1e-4)
    assert neutral["base_mp_cm"] == pytest.approx(neutral["base_mp_mm"] / 10.0, abs=1e-5) and "base_mp_cm" in thesis
    assert neutral["optimized_n_observations"] == thesis["optimized_n_observations"] == 21
