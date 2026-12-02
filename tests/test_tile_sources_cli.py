"""``ctrlnet basemap`` against the local mock server (key only via environment variable)."""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from tile_mock import GOOD_KEY, MockServer  # noqa: E402

from ctrlnet import tilesource as ts  # noqa: E402
from ctrlnet.cli import main as cli_main  # noqa: E402
from ctrlnet.store import load_project  # noqa: E402

DEMO_DB = Path(__file__).resolve().parents[1] / "data" / "sample" / "demo_project.sqlite"


@pytest.fixture(scope="module")
def keysrv():
    with MockServer(require_key=True) as s:
        yield s


@pytest.fixture()
def proj(tmp_path, monkeypatch):
    db = tmp_path / "p.sqlite"
    shutil.copy2(DEMO_DB, db)
    monkeypatch.setenv("CTRLNET_TILE_CACHE", str(tmp_path / "cache"))
    ts.clear_session_keys()
    return str(db)


def run(*argv):
    return cli_main(["basemap", *argv])


def test_caps_add_list_probe_export_remove(proj, tmp_path, keysrv, monkeypatch, capsys):
    monkeypatch.setenv("TDT_KEY", GOOD_KEY)
    assert run("caps", "--url", keysrv.base + "/wmts", "--allow-private-network", "--key-param", "tk", "--key-env", "TDT_KEY") == 0
    out = capsys.readouterr().out
    assert "✓ c" in out and "✗ gk" in out and "高斯-克吕格" in out and "img_c" in out and GOOD_KEY not in out
    assert run("caps", "--url", keysrv.base + "/wmts", "--allow-private-network", "--key-param", "tk", "--key-env", "TDT_KEY", "--json") == 0
    assert {l["identifier"] for l in json.loads(capsys.readouterr().out)["layers"]} == {"img", "img512", "img_c", "gk"}

    common = ["--project", proj, "--url", keysrv.base + "/wmts", "--allow-private-network", "--key-param", "tk", "--key-env", "TDT_KEY"]
    assert run("add-wmts", *common, "--layer", "img_c", "--id", "tdtc", "--label", "C style", "--attribution", "© Tianditu-like", "--allow-export") == 0
    assert run("add-wmts", *common, "--layer", "gk", "--id", "gk1", "--label", "gk", "--attribution", "x") == 1
    assert "不支持" in capsys.readouterr().err
    src = ts.project_sources(load_project(proj))
    assert [s["id"] for s in src] == ["tdtc"] and src[0]["key"] == {"param": "tk", "env": "TDT_KEY"}
    assert GOOD_KEY.encode() not in Path(proj).read_bytes()
    assert run("add-wmts", *common, "--layer", "img", "--id", "tdtc", "--label", "x", "--attribution", "x") == 1  # no silent overwrite
    assert run("list", "--project", proj) == 0
    assert "tdtc" in capsys.readouterr().out
    assert run("probe", "--project", proj, "tdtc", "--z", "8") == 0
    monkeypatch.delenv("TDT_KEY")
    assert run("probe", "--project", proj, "tdtc", "--z", "8") == 1
    assert "key_missing" in capsys.readouterr().err
    monkeypatch.setenv("TDT_KEY", GOOD_KEY)
    out_file = tmp_path / "c.mbtiles"
    assert run("export-mbtiles", "--project", proj, "tdtc", "--bounds", "117", "34", "117.04", "34.04", "--zooms", "9,10", "--out", str(out_file), "--delay", "0") == 0
    raw = out_file.read_bytes()
    assert GOOD_KEY.encode() not in raw and b"127.0.0.1" not in raw
    assert run("export-mbtiles", "--project", proj, "tdtc", "--bounds", "100", "20", "130", "50", "--zooms", "12", "--out", str(tmp_path / "big.mbtiles")) == 1
    assert not (tmp_path / "big.mbtiles").exists() and "上限" in capsys.readouterr().err
    assert run("remove", "--project", proj, "tdtc") == 0 and ts.project_sources(load_project(proj)) == []
    assert run("remove", "--project", proj, "tdtc") == 1


def test_add_xyz_refuses_literal_key_and_reserved_ids(proj, keysrv, capsys):
    base = ["--project", proj, "--label", "L", "--attribution", "© A", "--allow-private-network"]
    assert run("add-xyz", *base, "--id", "lit", "--url", keysrv.base + "/xyz/{z}/{x}/{y}?tk=LITERALSECRET") == 1
    assert "密钥不会写入工程" in capsys.readouterr().err
    assert b"LITERALSECRET" not in Path(proj).read_bytes()
    assert run("add-xyz", *base, "--id", "satellite", "--url", keysrv.base + "/xyz/{z}/{x}/{y}") == 1
    assert run("add-xyz", *base, "--id", "ok", "--url", keysrv.base + "/xyz/{z}/{x}/{y}", "--tile-size", "512") == 0
    assert ts.project_sources(load_project(proj))[0]["tileSize"] == 512


def test_cache_command_and_builtin_probe_target(proj, tmp_path, keysrv, monkeypatch, capsys):
    monkeypatch.setenv("TDT_KEY", GOOD_KEY)
    assert run("add-xyz", "--project", proj, "--id", "cc", "--label", "L", "--attribution", "A", "--allow-private-network", "--allow-cache",
               "--key-param", "tk", "--key-env", "TDT_KEY", "--url", keysrv.base + "/xyz/{z}/{x}/{y}?tk={key}") == 0
    assert run("probe", "--project", proj, "cc", "--z", "7") == 0
    capsys.readouterr()
    assert run("cache", "--project", proj, "stats") == 0
    assert json.loads(capsys.readouterr().out)["tiles"] >= 1
    assert run("cache", "--project", proj, "clear") == 0
    assert "已清除" in capsys.readouterr().out
