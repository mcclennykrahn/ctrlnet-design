"""P3b：独立中性编辑页 /editor、中性草稿提供者、中性等级表与局部坐标注记。"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ctrlnet.webmap.app import create_app

ROOT = Path(__file__).resolve().parents[1]
DEMO_DB = ROOT / "data" / "sample" / "demo_project.sqlite"
STATIC = ROOT / "src" / "ctrlnet" / "webmap" / "static"

# 南京一带：不在任何内置样例范围内，且不在 117°E 带内
NANJING = [(118.776, 32.052), (118.784, 32.052), (118.784, 32.047), (118.776, 32.047)]


@pytest.fixture()
def product(tmp_path):
    project = tmp_path / "demo.sqlite"
    shutil.copy(DEMO_DB, project)
    app = create_app(project, thesis=False, thesis_db=tmp_path / "no_thesis.sqlite", editor_db=tmp_path / "editor.sqlite")
    with TestClient(app) as client:
        client.tmp = tmp_path
        yield client


def build_square(client, prefix="/api/editor"):
    for lon, lat in NANJING:
        assert client.post(f"{prefix}/points", json={"lon": lon, "lat": lat}).status_code == 200
    for a, b in [("1", "2"), ("2", "3"), ("3", "4"), ("4", "1"), ("1", "3")]:
        assert client.post(f"{prefix}/lines", json={"from": a, "to": b}).status_code == 200
    for back, station, fore in [("2", "1", "4"), ("1", "2", "3"), ("2", "3", "4"), ("3", "4", "1")]:
        assert client.post(f"{prefix}/angles", json={"backsight": back, "station": station, "foresight": fore}).status_code == 200
    for pid in ("p1", "p2"):
        assert client.patch(f"{prefix}/points/{pid}", json={"fixed": True}).status_code == 200
    state = client.get(f"{prefix}/state").json()
    network = {"grade": "二级", "tolerance_mm": 20.0,
               "observed_edges": [line["id"] for line in state["lines"]],
               "observed_angles": [angle["id"] for angle in state["angles"]]}
    assert client.post(f"{prefix}/network", json=network).status_code == 200


def test_editor_page_is_neutral_and_offline(product):
    page = product.get("/editor")
    assert page.status_code == 200
    html = page.text
    assert 'id="map"' in html and "/static/leaflet/leaflet.js" in html
    for word in ("论文", "徐州", "算例", "Copernicus"):
        assert word not in html, word
    assert "neutral: true" in html and "/api/editor" in html
    for forbidden in ("unpkg.com", "cdn.", "openstreetmap.org", "googleapis.com"):
        assert forbidden not in html
    assert 'id="stage-select"' not in html and "btn-example" not in html
    assert product.get("/thesis").status_code == 404


def test_editor_starts_empty_and_has_no_thesis_data(product):
    state = product.get("/api/editor/state").json()
    assert state["points"] == [] and state["lines"] == [] and state["angles"] == []
    assert state["name"] == "未命名工程"
    assert state["basemap"] == {"bounds": [73.0, 18.0, 135.0, 54.0], "png_exists": False}
    for path in ("/api/editor/examples", "/api/editor/basemap.png", "/api/editor/examples/1", "/api/thesis/state"):
        assert product.get(path).status_code in (404, 405), path


def test_editor_edit_adjust_export_and_history(product):
    build_square(product)
    state = product.get("/api/editor/state").json()
    # 空工程首点自动选 3° 带：118.78°E → 120°E
    assert state["projection"]["central_meridian"] == 120.0 and state["projection"]["zone_width"] == 3.0
    assert state["summary"]["n_points"] == 4 and state["summary"]["n_known"] == 2
    result = product.post("/api/editor/calculate")
    assert result.status_code == 200, result.text
    body = result.json()
    assert body["n_observations"] == 9 and body["rank"] == 4
    assert "论文" not in body["q_unit"] and "论文" not in body["note"]
    assert body["mp_mm"] > 0 and body["satisfied"] in (True, False)
    coords = product.get("/api/editor/export/coordinates").json()
    assert "论文" not in coords["format"] and coords["n_points"] == 4
    angles = product.get("/api/editor/export/angles").json()
    assert "论文" not in angles["format"] and angles["n_angles"] == 4
    undone = product.post("/api/editor/history/undo")
    assert undone.status_code == 200
    assert product.post("/api/editor/history/redo").status_code == 200
    # 草稿持久化到编辑器 SQLite，而非论文库
    assert (product.tmp / "editor.sqlite").exists() and not (product.tmp / "no_thesis.sqlite").exists()


def test_editor_named_projects_and_engineering_bridge_without_thesis(product):
    build_square(product)
    saved = product.post("/api/editor/projects/save", json={"name": "方案甲"})
    assert saved.status_code == 200 and saved.json()["name"] == "方案甲"
    assert [p["name"] for p in product.get("/api/editor/projects").json()["projects"]] == ["方案甲"]
    product.post("/api/editor/new", json={"name": "空白"})
    assert product.get("/api/editor/state").json()["points"] == []
    loaded = product.post("/api/editor/projects/load", json={"name": "方案甲"})
    assert loaded.status_code == 200 and len(loaded.json()["points"]) == 4
    assert product.post("/api/editor/projects/load", json={"name": "不存在"}).status_code == 404

    base = "/api/editor/engineering"
    first = product.post(f"{base}/save", json={"name": "工程A"}).json()
    projects = product.get(f"{base}/projects").json()
    assert first["scenario_id"] in json.dumps(projects)
    calc = product.post(f"{base}/calculate/{first['scenario_id']}", json={})
    assert calc.status_code == 200 and calc.json()["network"]["n_observations"] == 9
    opened = product.post(f"{base}/open/{first['scenario_id']}")
    assert opened.status_code == 200 and opened.json()["summary"]["n_points"] == 4
    # 论文桥接路径不存在
    assert product.get("/api/engineering/projects").status_code == 404
    # 错误措辞中性
    missing = product.post("/api/editor/projects/load", json={"name": "无"}).json()["detail"]
    assert "论文" not in missing


def test_editor_service_is_lazy_and_default_db_is_outside_the_repo(tmp_path, monkeypatch):
    from ctrlnet.webmap.editor_mount import LazyEditorService, default_editor_db
    lazy = LazyEditorService(tmp_path / "later.sqlite")
    assert not lazy.created and not (tmp_path / "later.sqlite").exists()
    assert lazy.snapshot()["points"] == [] and lazy.created and (tmp_path / "later.sqlite").exists()

    monkeypatch.delenv("CTRLNET_EDITOR_DB", raising=False)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    first = default_editor_db(tmp_path / "a" / "proj.sqlite")
    second = default_editor_db(tmp_path / "b" / "proj.sqlite")
    assert first != second and first.parent == tmp_path / "xdg" / "ctrlnet" and first.name.startswith("editor-proj-")
    monkeypatch.setenv("CTRLNET_EDITOR_DB", str(tmp_path / "explicit.sqlite"))
    assert default_editor_db(tmp_path / "a" / "proj.sqlite") == (tmp_path / "explicit.sqlite").resolve()


def test_starting_the_app_creates_no_editor_file(tmp_path):
    editor_db = tmp_path / "never.sqlite"
    with TestClient(create_app(DEMO_DB, thesis=False, editor_db=editor_db)) as client:
        assert client.get("/").status_code == 200 and client.get("/dashboard").status_code == 200
        assert client.get("/api/features").json()["engineering_base"] == "/api/editor/engineering"
    assert not editor_db.exists()


def test_editor_is_also_available_alongside_thesis_and_keeps_separate_drafts(tmp_path):
    with TestClient(create_app(DEMO_DB, thesis_db=tmp_path / "t.sqlite", editor_db=tmp_path / "e.sqlite")) as client:
        assert client.get("/editor").status_code == 200 and client.get("/thesis").status_code == 200
        assert client.get("/api/features").json()["engineering_base"] == "/api/engineering"
        client.post("/api/thesis/examples/1")
        assert client.get("/api/editor/state").json()["points"] == []
        assert len(client.get("/api/thesis/state").json()["points"]) == 9


def test_neutral_and_thesis_services_use_different_cores_with_consistent_numbers(tmp_path):
    """中性服务走新平差引擎（严格单位），论文服务仍是旧核（论文数值口径）；同一拓扑换算后一致（详见 tests/test_editor_engine.py）。"""
    with TestClient(create_app(DEMO_DB, thesis_db=tmp_path / "t.sqlite", editor_db=tmp_path / "e.sqlite")) as client:
        build_square(client)
        state = client.get("/api/editor/state").json()
        assert client.post("/api/thesis/import/json", json=state).status_code == 200
        neutral = client.post("/api/editor/calculate").json()
        thesis = client.post("/api/thesis/calculate").json()
    assert neutral["engine"] == "adjustment" and neutral["units"] == "strict" and "engine" not in thesis
    assert neutral["mp_mm"] == pytest.approx(thesis["mp_mm"], rel=2e-6) and neutral["mp_mm"] == pytest.approx(thesis["mp_paper_mm"] * 10.0, rel=1e-5)
    assert neutral["qxx"] == pytest.approx(thesis["qxx_mm2"], rel=3e-6)
    assert "mp_paper_mm" not in neutral and thesis["q_unit"].startswith("论文数值口径") and "论文" not in neutral["q_unit"]


def test_thesis_wording_and_fixed_zone_are_unchanged(tmp_path):
    with TestClient(create_app(DEMO_DB, thesis_db=tmp_path / "t.sqlite", editor_db=tmp_path / "e.sqlite")) as client:
        # 论文模式不自动选带：南京点仍被 117°E 带拒绝（与改前相同）
        rejected = client.post("/api/thesis/points", json={"lon": 118.78, "lat": 32.05})
        assert rejected.status_code == 400 and "跨带" in rejected.json()["detail"]
        client.post("/api/thesis/examples/1")
        assert "论文" in client.get("/api/thesis/export/coordinates").json()["format"]
        assert client.get("/api/thesis/state").json()["name"]
        client.post("/api/thesis/new", json={})
        assert client.get("/api/thesis/state").json()["name"] == "未命名论文工程"
        missing = client.post("/api/thesis/projects/load", json={"name": "无"})
        assert missing.status_code == 404 and "论文工程" in missing.json()["detail"]


def test_local_coordinate_note_is_neutral_but_thesis_keeps_legacy_text(tmp_path):
    with TestClient(create_app(DEMO_DB, thesis_db=tmp_path / "t.sqlite", editor_db=tmp_path / "e.sqlite")) as client:
        example = client.post("/api/thesis/examples/2").json()
        assert example["projection"]["local"] is True
        assert example["projection"]["note"] == "局部平面锚定徐州原点"  # 论文模式保持原样
        assert client.post("/api/editor/import/json", json=example).status_code == 200
        note = client.get("/api/editor/state").json()["projection"]["note"]
    assert "徐州" not in note and "局部平面坐标" in note


def test_local_origin_is_configurable_in_the_neutral_state():
    from ctrlnet.webmap import editor_core
    state = editor_core._empty_state()
    assert editor_core._local_origin(state) == (editor_core.ORIGIN_LAT, editor_core.ORIGIN_LON)  # 旧工程兼容
    state["local_origin"] = {"lat": 32.05, "lon": 118.78}
    assert editor_core._local_origin(state) == (32.05, 118.78)
    state["projection"] = {"central_meridian": 120.0}
    ox, oy = editor_core._origin_xy(state)
    assert 3.5e6 < ox < 3.6e6 and 3.5e5 < oy < 4.0e5
    state["local_origin"] = {"lat": 95, "lon": 0}
    with pytest.raises(editor_core.EditorError):
        editor_core._local_origin(state)


def test_grade_table_lives_in_the_neutral_module_and_old_imports_still_work():
    import ctrlnet.thesis as thesis
    from ctrlnet import netgrades
    for name in ("ControlGrade", "GRADES", "GRADE_TABLE", "get_grade", "suggest_grade", "grade_from_mean_side",
                 "distance_sigma_mm", "distance_sigma_m", "distance_weight", "grade_distance_sigma_mm"):
        assert getattr(thesis, name) is getattr(netgrades, name), name
    assert [(g.name, g.mean_side_km, g.angle_sigma_arcsec, g.a_mm, g.b_ppm, g.max_relative_denominator)
            for g in netgrades.GRADES] == [
        ("二等", 9.0, 1.0, 10.0, 2.0, 120000), ("三等", 5.0, 1.8, 10.0, 5.0, 80000),
        ("四等", 2.0, 2.5, 10.0, 10.0, 45000), ("一级", 1.0, 5.0, 10.0, 10.0, 20000),
        ("二级", None, 10.0, 15.0, 20.0, 10000)]
    assert netgrades.suggest_grade(1500).name == "一级" and netgrades.get_grade("2").name == "二等"
    assert "论文表 3-1" in netgrades.__doc__ and "国家标准" in netgrades.__doc__  # 来源与未核对状态写明
    import ast
    tree = ast.parse((ROOT / "src" / "ctrlnet" / "netgrades.py").read_text(encoding="utf-8"))
    imported = {(n.module or "") for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)} | \
               {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    assert not any("thesis" in m for m in imported), imported


def test_neutral_services_are_the_base_of_the_thesis_ones():
    from ctrlnet.webmap import editor_service, thesis_web
    assert issubclass(thesis_web.ThesisService, editor_service.EditorService)
    assert issubclass(thesis_web.ThesisRepository, editor_service.EditorRepository)
    assert editor_service.EditorService.AUTO_ZONE is True and thesis_web.ThesisService.AUTO_ZONE is False
    assert editor_service.EditorService.DEFAULT_NAME == "未命名工程"
    assert thesis_web.ThesisService.DEFAULT_NAME == "未命名论文工程"
    with pytest.raises(editor_service.EditorError):
        editor_service.EditorRepository(None)  # 中性仓库不带论文默认路径


def test_static_editor_assets_are_consistent():
    html = (STATIC / "editor.html").read_text(encoding="utf-8")
    js = (STATIC / "thesis.js").read_text(encoding="utf-8")
    assert "/api/thesis/" not in js.replace('"/api/thesis/basemap.png"', "").replace('api: "/api/thesis"', "")
    assert "window.CTRLNET_EDITOR" in js and "window.CTRLNET_EDITOR" in html
    eng = (STATIC / "engineering.js").read_text(encoding="utf-8")
    assert "/api/editor/engineering" in eng and "base + '/' + path" in eng


def test_editor_has_no_preset_point_tolerance_and_does_not_judge(product):
    """中性编辑页不预设 20 mm：未填写时只给数值，状态为「未设限差，不判定」。等级表没有点位限差字段，不编造。"""
    from ctrlnet import netgrades
    assert "tolerance" not in netgrades.ControlGrade.__dataclass_fields__
    state = product.get("/api/editor/state").json()
    assert state["network"].get("tolerance_mm") is None
    build_square(product)
    # build_square 为了其它用例显式写了 20，这里清掉
    cleared = product.post("/api/editor/network", json={"tolerance_mm": None})
    assert cleared.status_code == 200 and cleared.json()["network"]["tolerance_mm"] is None
    result = product.post("/api/editor/calculate")
    assert result.status_code == 200, result.text
    body = result.json()
    assert body["satisfied"] is None and body["tolerance_mm"] is None and body["tolerance_source"] is None
    assert body["tolerance_text"] == "未设限差，不判定"
    assert "未设限差，不判定" in body["message"] and body["mp_mm"] > 0


def test_editor_tolerance_is_validated_saved_and_round_tripped(product):
    build_square(product)
    bad = product.post("/api/editor/network", json={"tolerance_mm": 0})
    assert bad.status_code == 400 and "正" in bad.json()["detail"]
    bad = product.post("/api/editor/network", json={"tolerance_mm": -5})
    assert bad.status_code == 400
    bad = product.post("/api/editor/network", json={"tolerance_mm": "x"})
    assert bad.status_code == 400
    too_big = product.post("/api/editor/network", json={"tolerance_mm": 1_000_001})
    assert too_big.status_code == 400 and "1" in too_big.json()["detail"]
    ok = product.post("/api/editor/network", json={"tolerance_mm": 30})
    assert ok.status_code == 200 and ok.json()["network"]["tolerance_mm"] == 30.0
    result = product.post("/api/editor/calculate").json()
    assert result["tolerance_mm"] == 30.0
    assert result["tolerance_source"] == "工程设定的点位限差（严格 mm）"
    assert result["satisfied"] in (True, False)
    assert "依据：工程设定的点位限差" in result["message"]
    # 保存 / 新建 / 载入
    saved = product.post("/api/editor/projects/save", json={"name": "带限差"})
    assert saved.status_code == 200
    product.post("/api/editor/new", json={})
    assert product.get("/api/editor/state").json()["network"]["tolerance_mm"] is None
    loaded = product.post("/api/editor/projects/load", json={"name": "带限差"}).json()
    assert loaded["network"]["tolerance_mm"] == 30.0
    # 导出再导入
    exported = product.get("/api/editor/state").json()
    product.post("/api/editor/new", json={})
    imported = product.post("/api/editor/import/json", json=exported)
    assert imported.status_code == 200 and imported.json()["network"]["tolerance_mm"] == 30.0
    # 没有限差字段的旧状态导入后仍不判定（不补 20）
    exported.pop("summary", None)
    exported["network"] = dict(exported["network"])
    exported["network"].pop("tolerance_mm", None)
    product.post("/api/editor/new", json={})
    again = product.post("/api/editor/import/json", json=exported)
    assert again.status_code == 200 and again.json()["network"]["tolerance_mm"] is None


def test_thesis_mode_keeps_the_20mm_default_and_wording(tmp_path):
    with TestClient(create_app(DEMO_DB, thesis_db=tmp_path / "t.sqlite", editor_db=tmp_path / "e.sqlite")) as client:
        empty = client.get("/api/thesis/state").json()
        assert empty["network"]["tolerance_mm"] == 20.0
        client.post("/api/thesis/examples/1")
        assert client.get("/api/thesis/state").json()["network"]["tolerance_mm"] == 20.0
        result = client.post("/api/thesis/calculate").json()
        assert result["tolerance_mm"] == 20.0
        assert result["satisfied"] is True
        assert result["mp_paper_mm"] == pytest.approx(9.768, abs=0.01)
        assert "依据" not in result["message"]
        assert "tolerance_source" not in result
        assert "（限差 20.0 mm）" in result["message"]
        # 论文模式清空限差会回到 20，不能变成「不判定」
        reset = client.post("/api/thesis/network", json={"tolerance_mm": None})
        assert reset.status_code == 200 and reset.json()["network"]["tolerance_mm"] == 20.0
