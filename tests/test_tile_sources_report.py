"""Report basemap from a project tile source: attribution, failure notes, no key anywhere in the output."""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent))
from tile_mock import GOOD_KEY, MockServer  # noqa: E402

from ctrlnet import tilesource as ts  # noqa: E402
from ctrlnet.reportgen import build_report, main as report_main  # noqa: E402
from ctrlnet.store import update_project_metadata  # noqa: E402
from ctrlnet.webmap.app import create_app  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DEMO_DB = ROOT / "data" / "sample" / "demo_project.sqlite"


@pytest.fixture(scope="module")
def srv():
    with MockServer() as s:
        yield s


@pytest.fixture(scope="module")
def keysrv():
    with MockServer(require_key=True) as s:
        yield s


@pytest.fixture()
def project(tmp_path):
    db = tmp_path / "demo_project.sqlite"
    shutil.copy2(DEMO_DB, db)
    for item in DEMO_DB.parent.iterdir():
        if item.suffix not in (".sqlite", ".db") and not item.name.endswith(("-wal", "-shm")):
            (tmp_path / item.name).symlink_to(item)
    ts.clear_session_keys()
    ts._MEM.data.clear()
    yield db
    ts.clear_session_keys()


def add(db, srv, **kw):
    raw = {"id": "imgx", "type": "xyz", "label": "Mock imagery", "attribution": "© Mock Mapping 2026", "maxZoom": 19,
           "url": srv.base + "/xyz/{z}/{x}/{y}.png", "allow_private_network": True}
    raw.update(kw)
    clean, secret = ts.normalize_source(raw)
    update_project_metadata(db, {"tile_sources": [clean]})
    if secret:
        ts.set_session_key(clean["id"], secret)
    return clean


def test_report_without_basemap_is_unchanged(project, tmp_path):
    d = build_report(project, out_dir=tmp_path / "o", measured="off")
    assert d["basemap"] is None and "底图" not in d["markdown"] and "--basemap" not in d["markdown"]
    assert not (tmp_path / "o" / "assets" / "design_basemap.png").exists()


def test_report_with_project_source_shows_figure_attribution_and_repro(project, tmp_path, srv):
    add(project, srv)
    d = build_report(project, out_dir=tmp_path / "o", measured="off", basemap="imgx")
    md = d["markdown"]
    assert d["basemap"]["ok"] and d["basemap"]["tiles"] <= 12 and d["basemap"]["loaded"] == d["basemap"]["tiles"]
    assert (tmp_path / "o" / "assets" / "design_basemap.png").stat().st_size > 5000
    assert "![影像底图（Mock imagery）](assets/design_basemap.png)" in md
    assert "署名：© Mock Mapping 2026" in md and "没有批量下载" in md
    assert "--basemap imgx" in md
    assert "data:image/png;base64" in d["html"] and "© Mock Mapping 2026" in d["html"]
    assert len([p for p in srv.log if p.startswith("/xyz/")]) <= 60  # a handful of tiles, no crawling


def test_report_key_never_reaches_report_files_or_logs(project, tmp_path, keysrv, caplog):
    add(project, keysrv, url=keysrv.base + f"/xyz/{{z}}/{{x}}/{{y}}.png?tk={GOOD_KEY}")
    d = build_report(project, out_dir=tmp_path / "o", measured="off", basemap="imgx")
    assert d["basemap"]["ok"]
    blob = b"".join(p.read_bytes() for p in (tmp_path / "o").rglob("*") if p.is_file()) + str(d["basemap"]).encode() + caplog.text.encode()
    assert GOOD_KEY.encode() not in blob and b"tk=" not in d["markdown"].encode()
    assert GOOD_KEY.encode() not in project.read_bytes()


def test_missing_key_or_failing_tiles_degrade_to_a_note_not_an_abort(project, tmp_path, keysrv, srv):
    add(project, keysrv, url=keysrv.base + "/xyz/{z}/{x}/{y}.png?tk={key}", key={"param": "tk"})
    ts.clear_session_keys()
    d = build_report(project, out_dir=tmp_path / "o1", measured="off", basemap="imgx")
    assert d["basemap"]["ok"] is False and d["basemap"]["code"] == "key_missing"
    assert "未能加入本报告" in d["markdown"] and "密钥" in d["markdown"] and (tmp_path / "o1" / "assets" / "design_network.png").exists()
    add(project, srv, url=srv.base + "/status/404/{z}/{x}/{y}")
    d = build_report(project, out_dir=tmp_path / "o2", measured="off", basemap="imgx")
    assert d["basemap"]["code"] == "not_found" and "未能加入本报告" in d["markdown"]
    add(project, srv, allow_report=False)
    d = build_report(project, out_dir=tmp_path / "o3", measured="off", basemap="imgx")
    assert d["basemap"]["code"] == "not_allowed" and "allow_report" in d["markdown"]
    d = build_report(project, out_dir=tmp_path / "o4", measured="off", basemap="nope")
    assert d["basemap"]["code"] == "invalid_config" and "未能加入本报告" in d["markdown"]


def test_cli_report_option(project, tmp_path, srv, capsys):
    add(project, srv)
    rc = report_main(["--project", str(project), "--out", str(tmp_path / "cli"), "--measured", "off", "--no-docx", "--basemap", "imgx"])
    assert rc == 0
    md = (tmp_path / "cli" / "design_report.md").read_text(encoding="utf-8")
    assert "署名：© Mock Mapping 2026" in md and (tmp_path / "cli" / "assets" / "design_basemap.png").exists()


def test_api_report_basemap_param(project, tmp_path, srv):
    add(project, srv)
    client = TestClient(create_app(project_path=project, thesis_db=tmp_path / "t.sqlite", editor_db=tmp_path / "e.sqlite"))
    r = client.get("/api/report", params={"format": "md", "basemap": "imgx"})
    assert r.status_code == 200 and "署名：© Mock Mapping 2026" in r.text and "--basemap imgx" in r.text
    r = client.get("/api/report", params={"format": "html", "basemap": "imgx"})
    assert r.status_code == 200 and "© Mock Mapping 2026" in r.text
    assert client.get("/api/report", params={"format": "md", "basemap": "nope"}).status_code == 400
    assert client.get("/api/report", params={"format": "md", "basemap": "../x"}).status_code == 422
    plain = client.get("/api/report", params={"format": "md"})
    assert plain.status_code == 200 and "--basemap" not in plain.text and "底图" not in plain.text


def test_builtin_sources_are_not_cacheable_or_exportable():
    for ident in ("satellite", "road"):
        s = ts.resolve_source({}, ident)
        assert s["builtin"] and not s["allow_cache"] and not s["allow_offline_export"] and "<" not in s["attribution"]
        with pytest.raises(ts.TileSourceError) as e:
            ts.export_mbtiles(dict(s, allow_offline_export=True), [117, 34, 117.1, 34.1], [10], "/tmp/never.mbtiles", delay_s=0)
        assert e.value.code == "not_allowed"
