"""Basemap choice stored in the project file (dashboard SQLite project and editor draft/projects)."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ctrlnet.store import load_project, save_project, snapshot, update_project_metadata
from ctrlnet.webmap.app import create_app
from ctrlnet.webmap.basemaps import normalize_basemap_preference

ROOT = Path(__file__).resolve().parents[1]
DEMO_DB = ROOT / "data" / "sample" / "demo_project.sqlite"
STATIC = ROOT / "src" / "ctrlnet" / "webmap" / "static"


def test_normalize_preference():
    assert normalize_basemap_preference({"basemap": "satellite", "demOpacity": 40, "junk": 1}) == \
        {"basemap": "satellite", "demOpacity": 40.0}
    assert normalize_basemap_preference({"basemap": "mbtiles:ortho 2024.mbtiles", "demOverlay": True})["demOverlay"] is True
    for bad in ({"basemap": "../etc"}, {"basemap": "mbtiles:a/b"}, {"basemap": "<x>"}, {"demOpacity": 101},
                {"demOpacity": "nan"}, {"demOverlay": "yes"}, {}, [1]):
        with pytest.raises(ValueError):
            normalize_basemap_preference(bad)


def test_update_project_metadata_keeps_hashes(tmp_path):
    path = tmp_path / "p.sqlite"
    save_project(path, {"id": "p", "name": "p", "metadata": {"keep": 1}, "points": [
        {"name": "A", "E": 0, "N": 0, "fixed": True}, {"name": "B", "E": 10, "N": 0}],
        "observations": [{"id": "d", "kind": "distance", "from": "A", "to": "B"}]})
    before = snapshot(path)["input_hash"]
    meta = update_project_metadata(path, {"basemap": {"basemap": "road"}})
    assert meta == {"keep": 1, "basemap": {"basemap": "road"}}
    assert load_project(path)["metadata"]["basemap"] == {"basemap": "road"}
    assert snapshot(path)["input_hash"] == before
    assert "basemap" not in update_project_metadata(path, {"basemap": None})
    with pytest.raises(ValueError):
        update_project_metadata(path, {"datum": {"kind": "free"}})


def _dashboard(tmp_path: Path) -> tuple[TestClient, Path]:
    db = tmp_path / "demo_project.sqlite"
    shutil.copy2(DEMO_DB, db)
    for item in DEMO_DB.parent.iterdir():
        if item.suffix not in (".sqlite", ".db") and not item.name.endswith(("-wal", "-shm")):
            (tmp_path / item.name).symlink_to(item)
    return TestClient(create_app(project_path=db, thesis_db=tmp_path / "thesis.sqlite")), db


def test_dashboard_preference_saved_in_project_file(tmp_path):
    client, db = _dashboard(tmp_path)
    assert client.get("/api/project").json()["basemap_preference"] is None
    r = client.put("/api/project/basemap", json={"basemap": "satellite"})
    assert r.status_code == 200 and r.json() == {"basemap": {"basemap": "satellite"}}
    r = client.put("/api/project/basemap", json={"demOpacity": 55})
    assert r.json()["basemap"] == {"basemap": "satellite", "demOpacity": 55.0}
    assert load_project(db)["metadata"]["basemap"] == {"basemap": "satellite", "demOpacity": 55.0}
    assert load_project(db)["metadata"].get("terrain")  # other metadata untouched
    # a fresh server process reading the same file sees the choice
    client2 = TestClient(create_app(project_path=db, thesis_db=tmp_path / "thesis2.sqlite"))
    assert client2.get("/api/project").json()["basemap_preference"] == {"basemap": "satellite", "demOpacity": 55.0}
    assert client.put("/api/project/basemap", json={"basemap": "../x"}).status_code == 422
    assert client.put("/api/project/basemap", json={}).status_code == 422


def test_editor_preference_in_draft_saved_projects_and_json(tmp_path):
    client = TestClient(create_app(DEMO_DB, thesis_db=tmp_path / "thesis.sqlite"))
    client.post("/api/thesis/examples/1")
    r = client.put("/api/thesis/basemap", json={"basemap": "road", "demOverlay": True, "demOpacity": 30})
    assert r.status_code == 200
    pref = {"basemap": "road", "demOverlay": True, "demOpacity": 30.0}
    assert client.get("/api/thesis/state").json()["basemap_preference"] == pref
    # draft survives a new service on the same DB
    again = TestClient(create_app(DEMO_DB, thesis_db=tmp_path / "thesis.sqlite"))
    assert again.get("/api/thesis/state").json()["basemap_preference"] == pref
    # saved projects carry it; a new project does not
    assert client.post("/api/thesis/projects/save", json={"name": "with-imagery"}).status_code == 200
    assert client.post("/api/thesis/new", json={}).json()["basemap_preference"] is None
    loaded = client.post("/api/thesis/projects/load", json={"name": "with-imagery"}).json()
    assert loaded["basemap_preference"] == pref
    # JSON export -> import keeps it; an invalid preference is dropped without blocking the import
    state = client.get("/api/thesis/state").json()
    client.post("/api/thesis/new", json={})
    assert client.post("/api/thesis/import/json", json=state).json()["basemap_preference"] == pref
    state["basemap_preference"] = {"basemap": "../x"}
    imported = client.post("/api/thesis/import/json", json=state)
    assert imported.status_code == 200 and imported.json()["basemap_preference"] is None
    assert client.put("/api/thesis/basemap", json={"demOpacity": 500}).status_code == 400


def test_editor_undo_keeps_current_basemap(tmp_path):
    client = TestClient(create_app(DEMO_DB, thesis_db=tmp_path / "thesis.sqlite"))
    client.post("/api/thesis/examples/1")
    client.put("/api/thesis/basemap", json={"basemap": "satellite"})
    client.post("/api/thesis/network", json={"grade": "一级"})
    client.put("/api/thesis/basemap", json={"basemap": "road"})
    undone = client.post("/api/thesis/history/undo")
    assert undone.status_code == 200 and undone.json()["basemap_preference"] == {"basemap": "road"}


def test_frontend_prefers_file_and_persists_via_put():
    helper = (STATIC / "basemaps.js").read_text(encoding="utf-8")
    assert "function mergePreference" in helper and "function makePersister" in helper and 'method: "PUT"' in helper
    app_js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert "state.project.basemap_preference" in app_js and '"/api/project/basemap"' in app_js
    thesis_js = (STATIC / "thesis.js").read_text(encoding="utf-8")
    assert "state.data.basemap_preference" in thesis_js and 'API + "/basemap"' in thesis_js and 'api: "/api/thesis"' in thesis_js  # 同一脚本：默认论文前缀，/editor 由 window.CTRLNET_EDITOR 覆盖
    assert "applyBasemapPreference" in thesis_js
