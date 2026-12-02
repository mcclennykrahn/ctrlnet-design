"""P3：中性编辑器与论文模式解耦的回归测试。

证明：(1) 产品主应用/桥接/方案树/编辑器核心不导入论文专用代码；(2) ``thesis=False`` 的产品应用既不加载
论文模块也不创建论文 SQLite、不预设任何论文数据；(3) 默认模式下 /thesis 页面与现有 API 行为保持可用。
"""
from __future__ import annotations

import ast
import json
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ctrlnet.webmap.app import create_app

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "src" / "ctrlnet" / "webmap"
DEMO_DB = ROOT / "data" / "sample" / "demo_project.sqlite"
NEUTRAL = ("app.py", "project_bridge.py", "scenario_tree.py", "editor_core.py", "editor_service.py", "editor_web.py",
           "editor_mount.py", "state.py", "estimation.py")
THESIS_ONLY = {"thesis_web", "thesis_mount", "ThesisService", "create_thesis_router", "ThesisRepository"}


def _imported_and_used_names(path: Path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            names.add((node.module or "").split(".")[-1])
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.Import):
            names.update(alias.name.split(".")[-1] for alias in node.names)
        elif isinstance(node, ast.Name):
            names.add(node.id)
    return names


@pytest.mark.parametrize("name", NEUTRAL)
def test_neutral_modules_do_not_import_thesis_specific_code(name):
    path = WEB / name
    if not path.exists():
        pytest.skip(f"{name} not present")
    found = _imported_and_used_names(path) & (THESIS_ONLY - ({"thesis_mount"} if name == "app.py" else set()))
    assert not found, f"{name} depends on thesis-only code: {sorted(found)}"
    if name == "app.py":
        # 唯一允许的接入点是 thesis=True 时的懒加载挂载，且不在模块顶层。
        tree = ast.parse(path.read_text(encoding="utf-8"))
        top = [n for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom))]
        assert not any("thesis" in (getattr(n, "module", "") or "") for n in top)


def test_product_app_without_thesis_loads_no_thesis_modules_and_writes_nothing(tmp_path):
    project = tmp_path / "demo.sqlite"
    shutil.copy(DEMO_DB, project)
    thesis_db = tmp_path / "must_not_exist.sqlite"
    editor_db = tmp_path / "editor_lazy.sqlite"
    script = textwrap.dedent(f"""
        import json, sys
        from fastapi.testclient import TestClient
        from ctrlnet.webmap.app import create_app
        app = create_app({str(project)!r}, thesis_db={str(thesis_db)!r}, thesis=False, editor_db={str(editor_db)!r})
        with TestClient(app) as c:
            out = dict(
                features=c.get('/api/features').json(),
                root=c.get('/').status_code,
                dashboard=c.get('/dashboard').status_code,
                editor_page=c.get('/editor').status_code,
                editor_state=c.get('/api/editor/state').status_code,
                thesis_page=c.get('/thesis').status_code,
                thesis_state=c.get('/api/thesis/state').status_code,
                thesis_examples=c.get('/api/thesis/examples').status_code,
                engineering=c.get('/api/engineering/projects').status_code,
                state_attr=app.state.thesis is None,
            )
        out['loaded'] = sorted(m for m in sys.modules if m.startswith('ctrlnet.webmap.') and
                               any(t in m for t in ('thesis_web', 'thesis_mount')))
        print(json.dumps(out))
    """)
    result = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stderr[-2000:]
    out = json.loads(result.stdout.strip().splitlines()[-1])
    assert out["features"] == {"thesis": False, "editor": True, "editor_url": "/editor",
                               "engineering_base": "/api/editor/engineering"}
    assert out["root"] == out["dashboard"] == out["editor_page"] == out["editor_state"] == 200
    assert out["thesis_page"] == out["thesis_state"] == out["thesis_examples"] == out["engineering"] == 404
    assert out["state_attr"] is True
    assert out["loaded"] == []
    assert not thesis_db.exists(), "thesis=False must not create a thesis SQLite"


def test_env_switch_disables_thesis(tmp_path, monkeypatch):
    monkeypatch.setenv("CTRLNET_THESIS", "0")
    with TestClient(create_app(DEMO_DB, thesis_db=tmp_path / "t.sqlite")) as c:
        assert c.get("/api/features").json()["thesis"] is False
        assert c.get("/thesis").status_code == 404
    assert not (tmp_path / "t.sqlite").exists()
    # explicit argument beats the environment
    with TestClient(create_app(DEMO_DB, thesis_db=tmp_path / "t2.sqlite", thesis=True)) as c:
        assert c.get("/api/features").json()["thesis"] is True
        assert c.get("/thesis").status_code == 200


def test_cli_exposes_no_thesis_flag():
    from ctrlnet.webmap.__main__ import build_parser
    assert build_parser().parse_args(["--no-thesis"]).no_thesis is True
    assert build_parser().parse_args([]).no_thesis is False


@pytest.fixture()
def client(tmp_path):
    with TestClient(create_app(DEMO_DB, thesis_db=tmp_path / "thesis_web.sqlite")) as c:
        yield c


def test_default_mode_keeps_thesis_page_and_apis_and_presets_no_data(client):
    assert client.get("/api/features").json()["thesis"] is True
    page = client.get("/thesis")
    assert page.status_code == 200 and 'id="map"' in page.text
    state = client.get("/api/thesis/state").json()
    # 默认工程为空：不预设任何点/线/角，也没有已观测边。
    assert state["points"] == [] and state["lines"] == [] and state["angles"] == []
    assert state["summary"]["n_points"] == 0
    assert state["name"] == "未命名论文工程"
    for key in ("projection", "network", "grade_table", "basemap", "summary", "seq", "offline"):
        assert key in state
    assert client.get("/api/thesis/examples").status_code == 200
    # 示例只在显式请求时载入
    loaded = client.post("/api/thesis/examples/1").json()
    assert loaded["summary"]["n_points"] > 0
    calc = client.post("/api/thesis/calculate")
    assert calc.status_code == 200
    assert client.get("/api/thesis/export/coordinates").status_code == 200


def test_engineering_bridge_roundtrip_through_neutral_core(client):
    client.post("/api/thesis/examples/1")
    saved = client.post("/api/engineering/save", json={"name": "decoupled"}).json()
    listing = client.get("/api/engineering/projects").json()
    flat = json.dumps(listing)
    assert saved["scenario_id"] in flat
    opened = client.post("/api/engineering/open/" + saved["scenario_id"])
    assert opened.status_code == 200
    body = opened.json()
    # /thesis 经桥接打开的状态仍带论文离线底图元数据（由 ThesisService.public_state 注入）
    assert "basemap" in body and body["summary"]["n_points"] > 0
    assert client.post("/api/engineering/calculate/" + saved["scenario_id"], json={}).status_code == 200
    # 持久化键名保持历史取值，旧方案依旧可读
    from ctrlnet import store
    assert store.EDITOR_STATE_KEY == "thesis_state"
    scenario = store.get_scenario(client.app.state.thesis.repository.path, saved["scenario_id"])
    assert "thesis_state" in scenario["metadata"]


def test_core_state_is_neutral_but_thesis_state_adds_basemap():
    from ctrlnet.webmap import editor_core, thesis_web
    state = editor_core._empty_state()
    assert state["name"] == "未命名工程" and state["points"] == []
    core = editor_core._public_state(state)
    assert "basemap" not in core  # 核心只有纯状态；中性服务与论文服务各自追加底图字段
    assert "basemap" in thesis_web._public_state(thesis_web._empty_state())
    assert thesis_web._empty_state()["name"] == "未命名论文工程"
    assert thesis_web.ThesisError is editor_core.EditorError
    # 旧导入路径继续可用
    for name in ("_ensure_geometry", "_refresh_derived", "_angle_value", "_line_geometry",
                 "_grade_payload", "_lonlat_from_local", "_inverse_xy"):
        assert getattr(thesis_web, name) is getattr(editor_core, name)


def test_bridge_works_with_any_draft_provider_without_thesis_service(tmp_path):
    """桥接只要求“草稿提供者”接口；不需要 ThesisService。"""
    import copy
    import threading
    from types import SimpleNamespace
    from fastapi import FastAPI
    from ctrlnet.webmap import editor_core
    from ctrlnet.webmap.project_bridge import create_bridge_router

    state = editor_core._empty_state()
    state["points"] = [
        {"id": "p1", "name": "A", "x": 1000.0, "y": 500000.0, "fixed": True, "lon": 117.0, "lat": 9.04},
        {"id": "p2", "name": "B", "x": 1100.0, "y": 500000.0, "fixed": False, "lon": 117.0, "lat": 9.05},
        {"id": "p3", "name": "C", "x": 1050.0, "y": 500087.0, "fixed": False, "lon": 117.0, "lat": 9.045},
    ]
    state["lines"] = [{"id": "l1", "from": "p1", "to": "p2"}, {"id": "l2", "from": "p2", "to": "p3"},
                      {"id": "l3", "from": "p3", "to": "p1"}]
    state["seq"] = {"point": 3, "line": 3, "angle": 0}
    state["network"]["observed_edges"] = ["l1", "l2", "l3"]
    drafts = {"state": copy.deepcopy(state)}
    provider = SimpleNamespace(
        repository=SimpleNamespace(path=tmp_path / "bridge.sqlite"),
        _lock=threading.RLock(),
        replace_draft=lambda s: drafts.update(state=s),
    )
    provider.state = state
    app = FastAPI()
    app.include_router(create_bridge_router(provider))
    with TestClient(app) as c:
        saved = c.post("/api/engineering/save", json={"name": "plain"})
        assert saved.status_code == 200, saved.text
        sid = saved.json()["scenario_id"]
        assert c.post("/api/engineering/open/" + sid).status_code == 200
        assert drafts["state"]["points"][0]["name"] == "A"


def test_coordinate_and_angle_text_live_in_the_neutral_module_and_old_imports_still_work():
    import ctrlnet.thesis as thesis
    from ctrlnet import editor_text
    from ctrlnet.webmap import editor_service
    for name in ("parse_angle_topology", "export_angle_topology", "export_coordinate_text", "parse_coordinate_text"):
        assert getattr(thesis, name) is getattr(editor_text, name), name
    assert editor_service.parse_coordinate_text is editor_text.parse_coordinate_text
    assert editor_service.export_coordinate_text is editor_text.export_coordinate_text
    text = editor_text.export_coordinate_text({"1": (100.0, 200.0)}, names=["1"], precision=3)
    assert editor_text.parse_coordinate_text(text)["1"] == (100.0, 200.0)
    angles = editor_text.parse_angle_topology("[-1,1,2]", known_names=("8", "9"))
    assert angles == [("1", "8", "2")]
    assert editor_text.export_angle_topology(angles, known_names=("8", "9")) == "[-1,1,2]"
