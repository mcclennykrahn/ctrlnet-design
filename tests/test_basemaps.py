"""Imagery basemap catalogue, user XYZ sources and the switcher markup on both map pages."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ctrlnet.webmap.app import create_app
from ctrlnet.webmap.basemaps import ENV_SOURCES, basemap_catalog, load_custom_sources

ROOT = Path(__file__).resolve().parents[1]
DEMO_DB = ROOT / "data" / "sample" / "demo_project.sqlite"
STATIC = ROOT / "src" / "ctrlnet" / "webmap" / "static"


@pytest.fixture()
def client(tmp_path: Path, monkeypatch):
    monkeypatch.delenv(ENV_SOURCES, raising=False)
    app = create_app(DEMO_DB, thesis_db=tmp_path / "thesis_web.sqlite")
    with TestClient(app) as test_client:
        yield test_client


def test_catalog_lists_imagery_first_with_attribution_and_terms(client):
    config = client.get("/api/basemaps").json()
    assert config["default"] == "offline"  # offline DEM stays the no-network default
    assert config["server_fetches_tiles"] is False
    assert config["fallback_order"] == ["mbtiles", "offline"]
    imagery, road = config["sources"]
    assert imagery["id"] == "satellite" and imagery["kind"] == "imagery"
    assert "World_Imagery" in imagery["url"] and imagery["url"].startswith("https://")
    # Esri's own copyrightText plus the "Powered by Esri" credit.
    assert "Esri, Vantor, Earthstar Geographics, and the GIS User Community" in imagery["attribution"]
    assert "Powered by" in imagery["attribution"]
    assert imagery["terms_url"].startswith("https://www.esri.com/")
    assert "不得批量下载" in imagery["licence_note"]
    assert road["id"] == "road" and road["kind"] == "road"
    assert "openstreetmap.org/copyright" in road["attribution"]
    assert road["terms_url"] == "https://operations.osmfoundation.org/policies/tiles/"
    for source in config["sources"]:
        assert {"{z}", "{x}", "{y}"} <= set(re.findall(r"\{[xyz]\}", source["url"]))
        assert "token" not in source["url"] and "key" not in source["url"].lower()


def _write(tmp_path: Path, payload) -> Path:
    path = tmp_path / "sources.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_custom_sources_are_validated_and_escaped(tmp_path: Path):
    good = {"id": "tdt-img", "kind": "imagery", "label": "天地图影像", "short_label": "天地图",
            "url": "https://t{s}.tianditu.gov.cn/img_w/wmts?tk=USERKEY&x={x}&y={y}&l={z}", "subdomains": "01234567",
            "maxNativeZoom": 18, "attribution": "© 天地图 <script>alert(1)</script>",
            "terms_url": "https://www.tianditu.gov.cn/"}
    bad = [
        {"id": "plain-http", "label": "x", "url": "http://example.com/{z}/{x}/{y}.png", "attribution": "x"},
        {"id": "js", "label": "x", "url": "javascript:alert(1)//{z}/{x}/{y}", "attribution": "x"},
        {"id": "no-attr", "label": "x", "url": "https://example.com/{z}/{x}/{y}.png"},
        {"id": "no-xyz", "label": "x", "url": "https://example.com/tile.png", "attribution": "x"},
        {"id": "satellite", "label": "x", "url": "https://example.com/{z}/{x}/{y}.png", "attribution": "x"},
        {"id": "offline", "label": "x", "url": "https://example.com/{z}/{x}/{y}.png", "attribution": "x"},
        {"id": "mbtiles-x", "label": "x", "url": "https://example.com/{z}/{x}/{y}.png", "attribution": "x"},
        {"id": "Bad ID", "label": "x", "url": "https://example.com/{z}/{x}/{y}.png", "attribution": "x"},
        {"id": "quote", "label": "x", "url": "https://example.com/{z}/{x}/{y}.png\"onerror=1", "attribution": "x"},
        "not-a-dict",
    ]
    sources = load_custom_sources(_write(tmp_path, {"sources": [good, *bad, dict(good)]}))
    assert [s["id"] for s in sources] == ["tdt-img"]  # duplicates and invalid entries dropped
    tdt = sources[0]
    assert tdt["custom"] is True and tdt["subdomains"] == "01234567" and tdt["maxNativeZoom"] == 18
    assert "<script>" not in tdt["attribution"] and "&lt;script&gt;" in tdt["attribution"]
    assert tdt["terms_url"] == "https://www.tianditu.gov.cn/"


def test_custom_sources_tolerate_missing_or_broken_files(tmp_path: Path):
    assert load_custom_sources(tmp_path / "missing.json") == []
    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    assert load_custom_sources(broken) == []
    assert load_custom_sources(_write(tmp_path, {"sources": "nope"})) == []
    assert load_custom_sources(_write(tmp_path, [{"id": "a", "label": "A", "attribution": "A",
                                                  "url": "https://a.example/{z}/{x}/{y}.png"}]))[0]["id"] == "a"


def test_env_configured_source_reaches_api(tmp_path: Path, monkeypatch, client):
    monkeypatch.setenv(ENV_SOURCES, str(_write(tmp_path, [{"id": "orth", "label": "单位正射影像", "kind": "imagery",
        "attribution": "© 单位测绘院", "url": "https://tiles.example.org/{z}/{x}/{y}.jpg"}])))
    ids = [s["id"] for s in client.get("/api/basemaps").json()["sources"]]
    assert ids == ["satellite", "road", "orth"]
    monkeypatch.delenv(ENV_SOURCES)
    assert [s["id"] for s in basemap_catalog()["sources"]] == ["satellite", "road"]


def test_dashboard_has_quick_switch_overlay_and_licence(client):
    html = client.get("/").text
    for value in ("offline", "satellite", "road"):
        assert f'data-basemap="{value}"' in html
    assert 'id="dem-overlay-opacity"' in html and 'id="dashboard-basemap-licence"' in html
    assert html.index("/static/basemaps.js") < html.index("/static/app.js")
    assert client.get("/static/basemaps.js").status_code == 200


def test_editor_has_imagery_overlay_and_licence(client):
    html = client.get("/thesis").text
    assert 'id="basemap-select"' in html and 'id="basemap-dem-overlay"' in html
    assert 'id="basemap-dem-opacity"' in html and 'id="basemap-licence"' in html
    assert html.index("/static/basemaps.js") < html.index("/static/thesis.js")


def test_frontend_reports_tiles_honestly_and_persists_per_project():
    helper = (STATIC / "basemaps.js").read_text(encoding="utf-8")
    # A cycle with zero loaded tiles is a failure, never "loaded".
    assert "stats.loaded === 0" in helper and "onFail" in helper
    assert "localStorage" in helper and "ctrlnet:basemap:" in helper
    assert "layer.off(handlers)" in helper  # cancelled watchers detach their listeners
    assert "textContent" in helper and "innerHTML" not in helper
    app_js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert 'B.scopeFor("project", state.project)' in app_js
    assert "pickOfflineFallback" in app_js and "watchTiles" in app_js
    thesis_js = (STATIC / "thesis.js").read_text(encoding="utf-8")
    assert "pickOfflineFallback" in thesis_js and "watchTiles" in thesis_js
    # The old optimistic status ("load" without counting tiles) is gone from the editor.
    assert 'layer.on("load", () => { if (active === source.id)' not in thesis_js


def test_package_data_ships_basemap_helper():
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert '"static/*.js"' in text
