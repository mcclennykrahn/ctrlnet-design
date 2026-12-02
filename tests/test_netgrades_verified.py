"""核对后的 GB 50026-2020 等级表、自定义等级与局部原点设置（中性编辑器）；论文模式保持表 3-1。"""
from __future__ import annotations

import copy
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ctrlnet import netgrades
from ctrlnet.webmap.app import create_app

ROOT = Path(__file__).resolve().parents[1]
DEMO_DB = ROOT / "data" / "sample" / "demo_project.sqlite"
STATIC = ROOT / "src" / "ctrlnet" / "webmap" / "static"
XUZHOU = [(117.250, 34.190), (117.258, 34.190), (117.258, 34.185), (117.250, 34.185)]
NANJING = [(118.776, 32.052), (118.784, 32.052), (118.784, 32.047), (118.776, 32.047)]

# GB 50026-2020 表 3.2.1 / 表 3.4.1（从扫描页人工逐格读取；与 2007 版文本层一致）
GB_2020 = {
    "二等": (9.0, 1.0, 10.0, 2.0, 120000, 250000),
    "三等": (4.5, 1.8, 10.0, 5.0, 70000, 150000),
    "四等": (2.0, 2.5, 10.0, 10.0, 40000, 100000),
    "一级": (1.0, 5.0, 10.0, 20.0, 20000, 40000),
    "二级": (0.5, 10.0, 10.0, 40.0, 10000, 20000),
}


@pytest.fixture()
def product(tmp_path):
    project = tmp_path / "demo.sqlite"
    shutil.copy(DEMO_DB, project)
    app = create_app(project, thesis=True, thesis_db=tmp_path / "thesis.sqlite", editor_db=tmp_path / "editor.sqlite")
    with TestClient(app) as client:
        yield client


def build_square(client, prefix="/api/editor", grade="二级", extra=None):
    for lon, lat in (XUZHOU if "thesis" in prefix else NANJING):
        assert client.post(f"{prefix}/points", json={"lon": lon, "lat": lat}).status_code == 200
    for a, b in [("1", "2"), ("2", "3"), ("3", "4"), ("4", "1"), ("1", "3")]:
        assert client.post(f"{prefix}/lines", json={"from": a, "to": b}).status_code == 200
    for back, station, fore in [("2", "1", "4"), ("1", "2", "3"), ("2", "3", "4"), ("3", "4", "1")]:
        assert client.post(f"{prefix}/angles", json={"backsight": back, "station": station, "foresight": fore}).status_code == 200
    for pid in ("p1", "p2"):
        assert client.patch(f"{prefix}/points/{pid}", json={"fixed": True}).status_code == 200
    state = client.get(f"{prefix}/state").json()
    network = {"grade": grade, "tolerance_mm": 20.0,
               "observed_edges": [line["id"] for line in state["lines"]],
               "observed_angles": [angle["id"] for angle in state["angles"]]}
    network.update(extra or {})
    assert client.post(f"{prefix}/network", json=network).status_code == 200


# --------------------------------------------------------------------------- 等级表本身

def test_default_table_is_unchanged_and_standard_table_is_separate():
    assert [(g.name, g.mean_side_km, g.angle_sigma_arcsec, g.a_mm, g.b_ppm, g.max_relative_denominator)
            for g in netgrades.GRADES] == [
        ("二等", 9.0, 1.0, 10.0, 2.0, 120000), ("三等", 5.0, 1.8, 10.0, 5.0, 80000),
        ("四等", 2.0, 2.5, 10.0, 10.0, 45000), ("一级", 1.0, 5.0, 10.0, 10.0, 20000),
        ("二级", None, 10.0, 15.0, 20.0, 10000)]
    assert netgrades.get_grade("一级").b_ppm == 10.0 and netgrades.get_grade("一级", None).b_ppm == 10.0
    assert netgrades.get_grade("一级", "gb50026-2020").b_ppm == 20.0
    assert netgrades.grade_table() is netgrades.GRADE_TABLE
    with pytest.raises(ValueError):
        netgrades.grade_table("gb50026-2007")


def test_gb50026_2020_values_and_comparison():
    for name, (side, sigma, a, b, den, edge) in GB_2020.items():
        g = netgrades.GB50026_2020_TABLE[name]
        assert (g.mean_side_km, g.angle_sigma_arcsec, g.a_mm, g.b_ppm, g.max_relative_denominator) == (side, sigma, a, b, den)
        assert netgrades.GB50026_2020_CONSTRAINED_EDGE_DENOMINATOR[name] == edge
    rows = netgrades.verify_thesis_table()
    assert len(rows) == 25
    bad = {(r["grade"], r["field"]): (r["thesis"], r["gb50026_2020"]) for r in rows if r["status"] == "inconsistent"}
    assert bad == {
        ("三等", "mean_side_km"): (5.0, 4.5), ("三等", "max_relative_denominator"): (80000, 70000),
        ("四等", "max_relative_denominator"): (45000, 40000), ("一级", "b_ppm"): (10.0, 20.0),
        ("二级", "mean_side_km"): (None, 0.5), ("二级", "a_mm"): (15.0, 10.0), ("二级", "b_ppm"): (20.0, 40.0)}
    assert sum(r["status"] == "verified" for r in rows) == 18
    assert "2021-06-01" in netgrades.GB50026_2020_EDITION and "表 3.2.1" in netgrades.GB50026_2020_SOURCES[0]["title"]


def test_suggest_grade_with_standard_table_is_documented_heuristic():
    assert [netgrades.suggest_grade(m, "gb50026-2020").name for m in (12000, 9000, 4500, 3000, 2000, 1500, 1000, 600, 300)] == \
        ["二等", "二等", "三等", "四等", "四等", "一级", "一级", "二级", "二级"]
    assert netgrades.suggest_grade(1500).name == "一级" and netgrades.suggest_grade(4500).name == "四等"  # 默认表不变
    assert "非标准条文" in netgrades.suggest_grade.__doc__


@pytest.mark.parametrize("raw", [
    {}, {"angle_sigma_arcsec": 0, "a_mm": 1, "b_ppm": 1, "max_relative_denominator": 1000},
    {"angle_sigma_arcsec": 2, "a_mm": 0, "b_ppm": 0, "max_relative_denominator": 1000},
    {"angle_sigma_arcsec": 2, "a_mm": -1, "b_ppm": 1, "max_relative_denominator": 1000},
    {"angle_sigma_arcsec": 61, "a_mm": 1, "b_ppm": 1, "max_relative_denominator": 1000},
    {"angle_sigma_arcsec": 2, "a_mm": 1, "b_ppm": 1, "max_relative_denominator": 0},
    {"angle_sigma_arcsec": 2, "a_mm": 1, "b_ppm": 1, "max_relative_denominator": 1000.5},
    {"angle_sigma_arcsec": float("nan"), "a_mm": 1, "b_ppm": 1, "max_relative_denominator": 1000},
    {"angle_sigma_arcsec": 2, "a_mm": 1, "b_ppm": 1, "max_relative_denominator": 1000, "mean_side_km": -3},
    {"angle_sigma_arcsec": "x", "a_mm": 1, "b_ppm": 1, "max_relative_denominator": 1000},
])
def test_custom_grade_validation_rejects_bad_values(raw):
    with pytest.raises(ValueError):
        netgrades.custom_grade(raw)


def test_custom_grade_accepts_valid_values():
    g = netgrades.custom_grade({"angle_sigma_arcsec": "3", "a_mm": 5, "b_ppm": 0, "max_relative_denominator": 30000.0, "mean_side_km": ""})
    assert (g.name, g.angle_sigma_arcsec, g.a_mm, g.b_ppm, g.max_relative_denominator, g.mean_side_km) == ("自定义", 3.0, 5.0, 0.0, 30000, None)


# --------------------------------------------------------------------------- 编辑器接口

def test_standard_table_changes_the_calculation_and_the_public_state(product):
    build_square(product, grade="一级")
    base = product.post("/api/editor/calculate").json()
    assert base["grade_params"]["b_ppm"] == 10.0 and "source" not in base["grade_params"]
    state = product.post("/api/editor/network", json={"grade_table": "gb50026-2020"}).json()
    assert state["network"]["grade_table"] == "gb50026-2020"
    assert {r["name"]: r["b_ppm"] for r in state["grade_table"]}["一级"] == 20.0
    assert state["grade_tables"][1]["verified"] is True and state["grade_tables"][0]["verified"] is False
    assert len(state["grade_verification"]["thesis_vs_standard"]) == 25
    result = product.post("/api/editor/calculate").json()
    assert result["grade_params"]["b_ppm"] == 20.0 and result["grade_params"]["source"] == "gb50026-2020"
    assert result["mp_paper_mm"] != base["mp_paper_mm"]  # 测距权不同，结果随之不同
    back = product.post("/api/editor/network", json={"grade_table": "thesis"}).json()
    assert back["network"]["grade_table"] == "thesis"
    assert product.post("/api/editor/calculate").json()["mp_paper_mm"] == base["mp_paper_mm"]


def test_unknown_table_is_rejected_and_state_is_untouched(product):
    build_square(product)
    before = product.get("/api/editor/state").json()
    response = product.post("/api/editor/network", json={"grade_table": "gb50026-2007"})
    assert response.status_code == 400 and "未知等级表" in response.json()["detail"]
    assert product.get("/api/editor/state").json() == before


def test_custom_grade_roundtrip_through_calculation_save_and_json(product):
    build_square(product)
    custom = {"angle_sigma_arcsec": 3.0, "a_mm": 4.0, "b_ppm": 3.0, "max_relative_denominator": 30000, "mean_side_km": None}
    state = product.post("/api/editor/network", json={"custom_grade": custom, "grade": "自定义"}).json()
    assert state["network"]["grade"] == "自定义" and state["network"]["custom_grade"] == custom
    result = product.post("/api/editor/calculate").json()
    assert result["grade"] == "自定义" and result["mw_arcsec"] == 3.0
    assert result["grade_params"]["a_mm"] == 4.0 and result["grade_params"]["source"] == "custom"
    assert all(row["limit"] == 30000.0 for row in result["edge_denominators"])
    # 保存 → 新建 → 读取
    assert product.post("/api/editor/projects/save", json={"name": "自定义测试"}).status_code == 200
    assert product.post("/api/editor/new", json={"name": "空"}).status_code == 200
    assert "custom_grade" not in product.get("/api/editor/state").json()["network"]
    loaded = product.post("/api/editor/projects/load", json={"name": "自定义测试"})
    assert loaded.status_code == 200 and loaded.json()["network"]["custom_grade"] == custom
    # 导出 JSON → 清空 → 导入
    exported = product.get("/api/editor/state").json()
    assert product.post("/api/editor/new", json={"name": "空"}).status_code == 200
    again = product.post("/api/editor/import/json", json=exported)
    assert again.status_code == 200 and again.json()["network"]["custom_grade"] == custom
    assert product.post("/api/editor/calculate").json()["grade_params"]["source"] == "custom"


@pytest.mark.parametrize("custom", [
    {"angle_sigma_arcsec": 0, "a_mm": 1, "b_ppm": 1, "max_relative_denominator": 1000},
    {"angle_sigma_arcsec": 2, "a_mm": 0, "b_ppm": 0, "max_relative_denominator": 1000},
    {"angle_sigma_arcsec": 2, "a_mm": 1, "b_ppm": 1, "max_relative_denominator": 1.5},
    "not-an-object",
])
def test_bad_custom_grade_is_rejected_without_changing_the_project(product, custom):
    build_square(product)
    before = product.get("/api/editor/state").json()
    response = product.post("/api/editor/network", json={"custom_grade": custom, "grade": "自定义"})
    assert response.status_code == 400
    assert product.get("/api/editor/state").json() == before


def test_selecting_custom_without_parameters_fails_and_clearing_resets_the_grade(product):
    build_square(product)
    assert product.post("/api/editor/network", json={"grade": "自定义"}).status_code == 400
    custom = {"angle_sigma_arcsec": 2.0, "a_mm": 3.0, "b_ppm": 2.0, "max_relative_denominator": 50000}
    assert product.post("/api/editor/network", json={"custom_grade": custom, "grade": "自定义"}).status_code == 200
    cleared = product.post("/api/editor/network", json={"custom_grade": None}).json()
    assert cleared["network"]["grade"] == "二级" and "custom_grade" not in cleared["network"]


def test_thesis_mode_ignores_standard_table_and_custom_grade(product):
    build_square(product, prefix="/api/thesis", grade="一级")
    before = product.get("/api/thesis/state").json()
    assert "grade_tables" not in before and "grade_verification" not in before and "local_origin" not in before
    state = product.post("/api/thesis/network", json={"grade_table": "gb50026-2020", "custom_grade": {"a_mm": 1}}).json()
    assert state["network"] == before["network"] and state["grade_table"] == before["grade_table"]
    assert product.post("/api/thesis/calculate").json()["grade_params"]["b_ppm"] == 10.0
    assert product.post("/api/thesis/local-origin", json={"lat": 30, "lon": 120}).status_code == 404
    # 导入带有标准表 / 自定义等级的 JSON 到论文模式：被丢弃
    raw = copy.deepcopy(before)
    raw["network"]["grade_table"] = "gb50026-2020"
    raw["network"]["custom_grade"] = {"angle_sigma_arcsec": 2.0, "a_mm": 1.0, "b_ppm": 1.0, "max_relative_denominator": 1000}
    imported = product.post("/api/thesis/import/json", json=raw)
    assert imported.status_code == 200 and "grade_table" not in imported.json()["network"] and "custom_grade" not in imported.json()["network"]


# --------------------------------------------------------------------------- 局部原点

def local_project(client):
    example = client.post("/api/thesis/examples/2").json()
    assert example["projection"]["local"] is True
    assert client.post("/api/editor/import/json", json=example).status_code == 200
    return client.get("/api/editor/state").json()


def test_local_origin_moves_the_map_position_but_not_the_plane_coordinates(product):
    state = local_project(product)
    assert state["local_origin"]["custom"] is False
    base = product.post("/api/editor/calculate").json()
    moved = product.post("/api/editor/local-origin", json={"lat": 32.05, "lon": 118.78, "auto_zone": True})
    assert moved.status_code == 200, moved.text
    out = moved.json()
    assert out["local_origin"]["custom"] is True and (out["local_origin"]["lat"], out["local_origin"]["lon"]) == (32.05, 118.78)
    assert out["projection"]["central_meridian"] == 120.0 and out["projection"]["zone_width"] == 3
    for before, after in zip(state["points"], out["points"]):
        assert (before["x"], before["y"]) == (after["x"], after["y"])
        assert abs(after["lat"] - 32.05) < 0.5 and abs(after["lon"] - 118.78) < 0.5
    assert out["points"][0]["lat"] != state["points"][0]["lat"]
    after = product.post("/api/editor/calculate").json()
    assert after["mp_paper_mm"] == base["mp_paper_mm"] and after["weakest_point"] == base["weakest_point"]
    # 地图点击放点仍与局部坐标一致：新点的 x/y 由新原点反算
    # 导出 → 清空 → 导入，原点随工程保存
    exported = product.get("/api/editor/state").json()
    assert product.post("/api/editor/new", json={"name": "空"}).status_code == 200
    again = product.post("/api/editor/import/json", json=exported)
    assert again.status_code == 200 and again.json()["local_origin"]["custom"] is True
    assert (again.json()["local_origin"]["lat"], again.json()["local_origin"]["lon"]) == (32.05, 118.78)
    reset = product.post("/api/editor/local-origin", json={"reset": True, "auto_zone": True}).json()
    assert reset["local_origin"]["custom"] is False
    assert [(p["x"], p["y"]) for p in reset["points"]] == [(p["x"], p["y"]) for p in state["points"]]


def test_exported_default_origin_is_not_treated_as_a_project_setting(product):
    state = local_project(product)
    assert product.post("/api/editor/new", json={"name": "空"}).status_code == 200
    again = product.post("/api/editor/import/json", json=state).json()
    assert again["local_origin"]["custom"] is False


@pytest.mark.parametrize("payload", [{"lat": 95, "lon": 0}, {"lat": 30, "lon": 181}, {"lat": "x", "lon": 120}, {"lon": 120}, {}])
def test_local_origin_rejects_invalid_values(product, payload):
    local_project(product)
    before = product.get("/api/editor/state").json()
    response = product.post("/api/editor/local-origin", json=payload)
    assert response.status_code == 400
    assert product.get("/api/editor/state").json() == before


def test_local_origin_outside_the_current_zone_is_rejected_atomically(product):
    local_project(product)
    before = product.get("/api/editor/state").json()
    response = product.post("/api/editor/local-origin", json={"lat": 40.0, "lon": 100.0})  # 117°E 带之外，且未请求自动换带
    assert response.status_code == 400 and "跨带" in response.json()["detail"]
    assert product.get("/api/editor/state").json() == before


def test_local_origin_on_empty_project_is_stored_for_later(product):
    out = product.post("/api/editor/local-origin", json={"lat": 30.0, "lon": 116.0}).json()
    assert out["local_origin"]["custom"] is True and out["points"] == []


# --------------------------------------------------------------------------- 页面与文档

def test_editor_page_has_the_new_controls_and_stays_neutral(product):
    html = product.get("/editor").text
    for element in ("grade-table-select", "cg-angle", "cg-a", "cg-b", "cg-den", "cg-save", "cg-clear",
                    "lo-lat", "lo-lon", "lo-apply", "lo-reset", 'value="自定义"'):
        assert element in html, element
    for word in ("论文", "徐州", "算例", "Copernicus"):
        assert word not in html, word
    thesis_html = (STATIC / "thesis.html").read_text(encoding="utf-8")
    assert "grade-table-select" not in thesis_html and "lo-apply" not in thesis_html
