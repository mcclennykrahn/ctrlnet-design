"""Project tile sources through the dashboard and the neutral editor APIs (local mock server)."""
from __future__ import annotations

import io
import json
import shutil
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

sys.path.insert(0, str(Path(__file__).parent))
from tile_mock import GOOD_KEY, MockServer  # noqa: E402

from ctrlnet import tilesource as ts  # noqa: E402
from ctrlnet.store import load_project  # noqa: E402
from ctrlnet.webmap.app import create_app  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DEMO_DB = ROOT / "data" / "sample" / "demo_project.sqlite"
P = "/api/project/basemap"
E = "/api/editor/basemap"


@pytest.fixture(scope="module")
def srv():
    with MockServer() as s:
        yield s


@pytest.fixture(scope="module")
def keysrv():
    with MockServer(require_key=True) as s:
        yield s


@pytest.fixture(autouse=True)
def _iso(tmp_path, monkeypatch):
    monkeypatch.setenv("CTRLNET_TILE_CACHE", str(tmp_path / "cache"))
    monkeypatch.delenv("CTRLNET_BASEMAP_SOURCES", raising=False)
    ts.clear_session_keys()
    ts._MEM.data.clear()
    yield
    ts.clear_session_keys()


def dashboard(tmp_path):
    db = tmp_path / "demo_project.sqlite"
    shutil.copy2(DEMO_DB, db)
    for item in DEMO_DB.parent.iterdir():
        if item.suffix not in (".sqlite", ".db") and not item.name.endswith(("-wal", "-shm")):
            (tmp_path / item.name).symlink_to(item)
    return TestClient(create_app(project_path=db, thesis_db=tmp_path / "thesis.sqlite", editor_db=tmp_path / "editor.sqlite")), db


def xyz_body(srv, **kw):
    body = {"id": "imgx", "type": "xyz", "label": "Mock imagery", "attribution": "© Mock & Co <b>", "allow_private_network": True,
            "url": srv.base + "/xyz/{z}/{x}/{y}.png", "maxZoom": 12}
    body.update(kw)
    return body


@pytest.mark.parametrize("where,prefix", [("dashboard", P), ("editor", E)])
def test_add_list_tile_delete_on_both_surfaces(tmp_path, srv, where, prefix):
    client, db = dashboard(tmp_path)
    assert client.get(prefix + "/sources").json()["sources"] == []
    r = client.post(prefix + "/sources", json=xyz_body(srv))
    assert r.status_code == 200, r.text
    e = r.json()["source"]
    assert e["url"] == f"{prefix}/tile/imgx/{{z}}/{{x}}/{{y}}" and "127.0.0.1" not in json.dumps(e)
    assert e["attribution"] == "© Mock &amp; Co &lt;b&gt;" and e["source_type"] == "xyz" and e["proxied"]
    assert client.post(prefix + "/sources", json=xyz_body(srv)).status_code == 409
    assert client.post(prefix + "/sources", json=xyz_body(srv, replace=True, label="renamed")).json()["source"]["label"] == "renamed"
    tile = client.get(f"{prefix}/tile/imgx/5/17/11")
    assert tile.status_code == 200 and tile.headers["content-type"] == "image/png" and Image.open(io.BytesIO(tile.content)).size == (256, 256)
    assert client.get(f"{prefix}/tile/nope/5/17/11").status_code == 404
    assert client.delete(prefix + "/sources/imgx").json()["removed"] == "imgx"
    assert client.get(prefix + "/sources").json()["sources"] == []
    assert client.delete(prefix + "/sources/imgx").status_code == 404


def test_dashboard_sources_are_stored_in_project_file_without_keys(tmp_path, keysrv):
    client, db = dashboard(tmp_path)
    body = xyz_body(keysrv, url=keysrv.base + f"/xyz/{{z}}/{{x}}/{{y}}.png?tk={GOOD_KEY}")
    r = client.post(P + "/sources", json=body)
    assert r.status_code == 200 and r.json()["source"]["key_state"] == "set" and r.json()["source"]["needs_key"]
    meta = load_project(db)["metadata"]
    assert GOOD_KEY not in json.dumps(meta) and meta["tile_sources"][0]["url"].endswith("tk={key}")
    assert GOOD_KEY not in (db.read_bytes()).decode("latin-1")
    assert client.get(f"{P}/tile/imgx/3/1/1").status_code == 200
    # a fresh process has no key: failure is attributed, not a crash
    client2 = TestClient(create_app(project_path=db, thesis_db=tmp_path / "t2.sqlite"))
    ts.clear_session_keys()
    bad = client2.get(f"{P}/tile/imgx/3/1/1")
    assert bad.status_code == 401 and bad.headers["x-ctrlnet-failure"] == "key_missing"
    assert client2.put(P + "/sources/imgx/key", json={"key": GOOD_KEY}).json()["key_state"] == "set"
    assert client2.get(f"{P}/tile/imgx/3/1/1").status_code == 200
    assert client2.put(P + "/sources/imgx/key", json={"key": ""}).json()["key_state"] == "missing"
    # nothing the API returns contains the key
    for url in (P + "/sources", f"{P}/tile/imgx/3/1/1"):
        assert GOOD_KEY.encode() not in client2.get(url).content


def test_basemap_catalog_is_unchanged_and_preference_accepts_project_source(tmp_path, srv):
    client, db = dashboard(tmp_path)
    before = client.get("/api/basemaps").json()
    client.post(P + "/sources", json=xyz_body(srv))
    assert client.get("/api/basemaps").json() == before and before["server_fetches_tiles"] is False
    assert client.put("/api/project/basemap", json={"basemap": "imgx"}).status_code == 200
    assert load_project(db)["metadata"]["basemap"]["basemap"] == "imgx"


def test_validation_errors_are_422_and_reserved_ids_refused(tmp_path, srv):
    client, _ = dashboard(tmp_path)
    for patch in ({"id": "satellite"}, {"attribution": ""}, {"url": "file:///etc/passwd"}, {"url": "http://u:p@h/{z}/{x}/{y}"}, {"type": "wms"}):
        r = client.post(P + "/sources", json=xyz_body(srv, **patch))
        assert r.status_code == 422 and r.headers["x-ctrlnet-failure"] == "invalid_config", patch
    for i in range(ts.MAX_SOURCES):
        assert client.post(P + "/sources", json=xyz_body(srv, id=f"s{i}")).status_code == 200
    assert client.post(P + "/sources", json=xyz_body(srv, id="one-too-many")).status_code == 422


def test_ssrf_policy_applies_to_user_sources(tmp_path, srv):
    client, _ = dashboard(tmp_path)
    client.post(P + "/sources", json=xyz_body(srv, id="loop", allow_private_network=False))
    r = client.get(P + "/tile/loop/3/1/1")
    assert r.status_code == 403 and r.headers["x-ctrlnet-failure"] == "blocked"
    client.post(P + "/sources", json=xyz_body(srv, id="meta", url="http://169.254.169.254/{z}/{x}/{y}", allow_private_network=True))
    assert client.get(P + "/tile/meta/3/1/1").headers["x-ctrlnet-failure"] == "blocked"
    r = client.post(P + "/wmts/capabilities", json={"url": srv.base + "/wmts"})
    assert r.status_code == 403  # loopback needs the explicit opt-in


def test_wmts_capabilities_to_source_flow(tmp_path, srv):
    client, db = dashboard(tmp_path)
    r = client.post(P + "/wmts/capabilities", json={"url": srv.base + "/wmts", "allow_private_network": True})
    assert r.status_code == 200
    caps = r.json()
    assert {l["identifier"] for l in caps["layers"]} == {"img", "img512", "img_c", "gk"} and caps["tile_matrix_sets"]["c"]["supported"]
    assert '"_levels"' not in json.dumps(caps)
    body = {"url": srv.base + "/wmts", "allow_private_network": True, "layer": "img_c", "id": "tdt", "label": "c-style", "attribution": "© 地图"}
    r = client.post(P + "/wmts/source", json=body)
    assert r.status_code == 200, r.text
    assert r.json()["source"]["crs"] == "EPSG:4490" and "WMTS" in r.json()["source"]["type_detail"]
    t = client.get(P + "/tile/tdt/6/53/25")
    assert t.status_code == 200 and Image.open(io.BytesIO(t.content)).size == (256, 256)
    assert client.post(P + "/wmts/source", json={**body, "id": "gk1", "layer": "gk"}).status_code == 422
    assert client.post(P + "/wmts/source", json={**body, "id": "rest1", "layer": "img", "mode": "rest"}).status_code == 200
    assert client.get(P + "/tile/rest1/5/17/11").status_code == 200
    assert load_project(db)["metadata"]["tile_sources"][0]["wmts"]["levels"]


def test_wmts_with_key_and_failure_attribution(tmp_path, keysrv):
    client, db = dashboard(tmp_path)
    r = client.post(P + "/wmts/capabilities", json={"url": keysrv.base + "/wmts", "allow_private_network": True, "key_param": "tk", "key": "wrong-key-1"})
    assert r.status_code == 502 and r.headers["x-ctrlnet-failure"] == "auth" and "wrong-key-1" not in r.text
    body = {"url": keysrv.base + "/wmts", "allow_private_network": True, "key_param": "tk", "key": GOOD_KEY, "layer": "img", "id": "kw", "label": "K", "attribution": "A"}
    r = client.post(P + "/wmts/source", json=body)
    assert r.status_code == 200 and GOOD_KEY not in r.text
    assert GOOD_KEY not in json.dumps(load_project(db)["metadata"])
    assert client.get(P + "/tile/kw/4/3/5").status_code == 200
    pr = client.post(P + "/sources/kw/probe", json={}).json()
    assert pr["ok"] and GOOD_KEY not in json.dumps(pr)
    ts.set_session_key("kw", "broken-key-22")
    pr = client.post(P + "/sources/kw/probe", json={}).json()
    assert not pr["ok"] and pr["failure"]["code"] == "auth" and "broken-key-22" not in json.dumps(pr)


@pytest.mark.parametrize("path,code,status", [("/status/404/{z}/{x}/{y}", "not_found", 404), ("/status/429/{z}/{x}/{y}", "rate_limited", 429),
                                              ("/status/500/{z}/{x}/{y}", "server_error", 502), ("/text200/{z}/{x}/{y}", "bad_content", 502)])
def test_tile_failures_carry_header_and_reason(tmp_path, srv, path, code, status):
    client, _ = dashboard(tmp_path)
    client.post(P + "/sources", json=xyz_body(srv, url=srv.base + path))
    r = client.get(P + "/tile/imgx/3/1/1")
    assert r.headers["x-ctrlnet-failure"] == code and r.status_code == status and r.json()["detail"]
    pr = client.post(P + "/sources/imgx/probe", json={}).json()
    assert pr["failure"]["code"] == code


def test_cache_is_off_by_default_and_clearable(tmp_path, srv):
    client, _ = dashboard(tmp_path)
    client.post(P + "/sources", json=xyz_body(srv))
    client.get(P + "/tile/imgx/4/2/3")
    assert client.get(P + "/cache").json()["tiles"] == 0
    client.post(P + "/sources", json=xyz_body(srv, replace=True, allow_cache=True))
    client.get(P + "/tile/imgx/4/2/3")
    assert client.get(P + "/cache").json()["tiles"] == 1
    assert client.delete(P + "/cache").json()["cleared"] == 1


def test_export_endpoint_gates_and_writes_into_tile_directory(tmp_path, srv):
    client, db = dashboard(tmp_path)
    client.post(P + "/sources", json=xyz_body(srv))
    body = {"bounds": [117.0, 34.0, 117.03, 34.03], "zooms": [9]}
    r = client.post(P + "/sources/imgx/export", json=body)
    assert r.status_code == 403 and r.headers["x-ctrlnet-failure"] == "not_allowed"
    client.post(P + "/sources", json=xyz_body(srv, replace=True, allow_offline_export=True))
    assert client.post(P + "/sources/imgx/export", json={**body, "max_tiles": 0, "zooms": [9, 10], "bounds": [100, 20, 130, 50]}).status_code == 403
    ok = client.post(P + "/sources/imgx/export", json=body)
    assert ok.status_code == 200, ok.text
    assert (tmp_path / f"{ok.json()['name']}.mbtiles").is_file()
    names = [x["name"] for x in client.get("/api/tiles").json()["resources"]]
    assert ok.json()["name"] in names
    assert client.post(P + "/sources/imgx/export", json=body).status_code == 422  # not overwritten
    assert client.post(P + "/sources/imgx/export", json={**body, "name": "../x"}).status_code == 422


def test_editor_sources_persist_in_draft_saved_projects_json_and_undo(tmp_path, srv):
    client, _ = dashboard(tmp_path)
    assert client.post(E + "/sources", json=xyz_body(srv)).status_code == 200
    state = client.get("/api/editor/state").json()
    assert state["tile_sources"][0]["id"] == "imgx"
    # undo / redo keep the sources (they are not an undoable edit)
    assert client.post("/api/editor/points", json={"lon": 117.0, "lat": 34.0}).status_code == 200
    client.post(E + "/sources", json=xyz_body(srv, id="second"))
    undone = client.post("/api/editor/history/undo")
    assert undone.status_code == 200 and [s["id"] for s in undone.json()["tile_sources"]] == ["imgx", "second"]
    assert client.post("/api/editor/history/redo").json()["tile_sources"]
    client.delete(E + "/sources/second")
    assert client.post("/api/editor/projects/save", json={"name": "with-src"}).status_code == 200
    assert client.post("/api/editor/new", json={}).json().get("tile_sources") is None
    assert client.get(E + "/sources").json()["sources"] == []
    loaded = client.post("/api/editor/projects/load", json={"name": "with-src"}).json()
    assert loaded["tile_sources"][0]["url"].startswith("http://127.0.0.1")  # project data: key-free template
    exported = client.get("/api/editor/state").json()
    client.post("/api/editor/new", json={})
    imp = client.post("/api/editor/import/json", json=exported)
    assert imp.status_code == 200 and imp.json()["tile_sources"][0]["id"] == "imgx"
    exported["tile_sources"].append({"id": "satellite", "type": "xyz"})  # invalid entries are dropped, import still works
    client.post("/api/editor/new", json={})
    imp = client.post("/api/editor/import/json", json=exported)
    assert imp.status_code == 200 and [s["id"] for s in imp.json()["tile_sources"]] == ["imgx"]
    assert client.get(E + "/sources").json()["exportable"] is False
    assert client.post(E + "/sources/imgx/export", json={"bounds": [1, 1, 2, 2], "zooms": [3]}).status_code == 404


def test_thesis_mode_has_no_source_routes_and_unchanged_state(tmp_path):
    client = TestClient(create_app(DEMO_DB, thesis_db=tmp_path / "thesis.sqlite", editor_db=tmp_path / "e.sqlite"))
    client.post("/api/thesis/examples/1")
    assert client.get("/api/thesis/basemap/sources").status_code in (404, 405)
    assert "tile_sources" not in client.get("/api/thesis/state").json()
    html = client.get("/thesis").text
    assert "tilesources" not in html


def test_frontend_wiring_and_no_innerhtml(tmp_path):
    client, _ = dashboard(tmp_path)
    index, editor, thesis = client.get("/").text, client.get("/editor").text, client.get("/thesis").text
    for page in (index, editor):
        assert 'id="tile-sources-panel"' in page and "/static/tilesources.js" in page and "/static/tilesources.css" in page
        assert page.index("/static/basemaps.js") < page.index("/static/tilesources.js")
    assert "tile-sources" not in thesis and "tilesources" not in thesis  # thesis page untouched
    js = client.get("/static/tilesources.js")
    assert js.status_code == 200 and "innerHTML" not in js.text and client.get("/static/tilesources.css").status_code == 200
    static = ROOT / "src" / "ctrlnet" / "webmap" / "static"
    assert "CFG.neutral" in (static / "thesis.js").read_text(encoding="utf-8") and "/api/project/basemap/sources" in (static / "app.js").read_text(encoding="utf-8")
