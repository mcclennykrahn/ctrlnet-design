"""Generic tile sources (XYZ / WMTS) against local mock servers: no network."""
from __future__ import annotations

import io
import logging
import sqlite3
import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

sys.path.insert(0, str(Path(__file__).parent))
from tile_mock import GOOD_KEY, MockServer, mercator_tile  # noqa: E402

from ctrlnet import tilesource as ts  # noqa: E402


@pytest.fixture(autouse=True)
def _clean_keys():
    ts.clear_session_keys()
    ts._MEM.data.clear()
    yield
    ts.clear_session_keys()


@pytest.fixture(scope="module")
def srv():
    with MockServer() as s:
        yield s


@pytest.fixture()
def keysrv():
    with MockServer(require_key=True) as s:
        yield s


def xyz(srv, path="/xyz/{z}/{x}/{y}.png", **kw):
    raw = {"id": "x1", "type": "xyz", "label": "XYZ", "attribution": "© Test", "url": srv.base + path, "allow_private_network": True, "maxZoom": 12}
    raw.update(kw)
    return ts.normalize_source(raw)[0]


def arr(data):
    return np.asarray(Image.open(io.BytesIO(data)).convert("RGB"), dtype=float)


def caps_source(srv, layer, **kw):
    caps = ts.fetch_capabilities(srv.base + "/wmts", allow_private=True)
    return ts.source_from_capabilities(caps, layer=layer, id=kw.pop("id", "w1"), label="W", attribution="© Mock", allow_private_network=True, **kw)[0]


# ----------------------------------------------------------------- validation / secrets
def test_normalize_rejects_bad_sources():
    base = {"id": "a1", "type": "xyz", "label": "L", "attribution": "A", "url": "https://t.example/{z}/{x}/{y}.png"}
    assert ts.normalize_source(base)[0]["id"] == "a1"
    for patch, word in [({"id": "Satellite"}, "id"), ({"id": "satellite"}, "id"), ({"id": "mbtiles:x"}, "id"), ({"attribution": ""}, "署名"),
                        ({"label": " "}, "label"), ({"url": "ftp://t/{z}/{x}/{y}"}, "http"), ({"url": "https://u:p@t/{z}/{x}/{y}"}, "密码"),
                        ({"url": "https://t/{z}/{x}"}, "{y}"), ({"url": "https://t/{s}/{z}/{x}/{y}"}, "subdomains"), ({"type": "tms"}, "type"),
                        ({"url": "javascript:alert(1)"}, "http"), ({"tileSize": 300}, "tileSize")]:
        with pytest.raises(ts.TileSourceError) as e:
            ts.normalize_source({**base, **patch})
        assert e.value.code == "invalid_config" and word in str(e.value), (patch, str(e.value))


def test_literal_key_in_url_is_replaced_and_returned_not_stored():
    raw = {"id": "tdt", "type": "xyz", "label": "T", "attribution": "A", "url": "https://t0.tianditu.example/img_w/wmts?tk=SECRETVALUE&z={z}&x={x}&y={y}"}
    clean, secret = ts.normalize_source(raw)
    assert secret == "SECRETVALUE" and "SECRETVALUE" not in str(clean) and clean["url"].count("{key}") == 1
    assert clean["key"] == {"param": "tk"} and ts.key_state(clean) == "missing"
    two = dict(raw, url="https://t/{z}/{x}/{y}?key=AAA&token=BBB")
    with pytest.raises(ts.TileSourceError):
        ts.normalize_source(two)


def test_redact_removes_query_secrets_and_known_values():
    src = {"id": "s", "key": {"param": "mykey"}}
    ts.set_session_key("s", "abc-XYZ-999")
    text = "GET https://h/x?tk=aaa111&mykey=bbb222&q=1 failed; also abc-XYZ-999 and abc%2DXYZ-999"
    out = ts.redact(text, src)
    assert "aaa111" not in out and "bbb222" not in out and "abc-XYZ-999" not in out and "q=1" in out


def test_public_entry_hides_upstream_url_and_key(srv):
    s = xyz(srv, "/xyz/{z}/{x}/{y}.png?tk={key}", key={"param": "tk"})
    e = ts.public_entry(s, "/api/basemap")
    assert e["url"] == "/api/basemap/tile/x1/{z}/{x}/{y}" and "127.0.0.1" not in str(e) and e["needs_key"] and e["key_state"] == "missing"
    assert "不做磁盘缓存" in e["licence_note"] and "未授权导出" in e["licence_note"]
    assert "<" not in ts.public_entry(dict(s, attribution="<img src=x onerror=1>"), "/p")["attribution"]


# ----------------------------------------------------------------- capabilities
def test_capabilities_layers_matrix_sets_and_verdicts(srv):
    caps = ts.fetch_capabilities(srv.base + "/wmts", allow_private=True)
    assert [l["identifier"] for l in caps["layers"]] == ["img", "img512", "img_c", "gk"]
    img = caps["layers"][0]
    assert img["formats"] == ["image/png"] and img["styles"][0]["default"] and img["resource_urls"][0]["template"].count("{") == 5
    assert caps["provider"].startswith("Mock Provider") and caps["access_constraints"] == "Test data only" and caps["encodings"] == ["KVP"]
    t = caps["tile_matrix_sets"]
    assert t["w"]["supported"] and t["w"]["scheme"] == "web-mercator" and t["w512"]["supported"]
    assert t["c"]["supported"] and t["c"]["scheme"] == "geographic" and "CGCS2000" in t["c"]["reason"] and t["c"]["crs"] == "EPSG:4490"
    assert not t["gk"]["supported"] and "4528" in t["gk"]["reason"] and "高斯" in t["gk"]["reason"]
    summ = ts.capabilities_summary(caps)
    assert "'_levels'" not in str(summ)


def test_capabilities_xml_hardening():
    bomb = '<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]><Capabilities>&a;</Capabilities>'
    with pytest.raises(ts.TileSourceError) as e:
        ts.parse_capabilities(bomb)
    assert e.value.code == "bad_content"
    for bad, code in [("not xml", "bad_content"), ("<html/>", "bad_content"),
                      ('<ExceptionReport><Exception exceptionCode="x"><ExceptionText>invalid key</ExceptionText></Exception></ExceptionReport>', "auth")]:
        with pytest.raises(ts.TileSourceError) as e:
            ts.parse_capabilities(bad)
        assert e.value.code == code


def test_capabilities_request_url_and_key(srv):
    u = ts.capabilities_request_url("https://h/wmts?tk=1")
    assert "REQUEST=GetCapabilities" in u and "tk=1" in u and u.count("SERVICE") == 1
    assert ts.capabilities_request_url("https://h/WMTSCapabilities.xml") == "https://h/WMTSCapabilities.xml"
    assert "tk=abc" in ts.capabilities_request_url("https://h/wmts", ("tk", "abc"))


def test_source_from_capabilities_choices_and_errors(srv):
    caps = ts.fetch_capabilities(srv.base + "/wmts", allow_private=True)
    s = ts.source_from_capabilities(caps, layer="img", id="a", label="A", attribution="x")[0]
    assert s["wmts"]["scheme"] == "web-mercator" and s["wmts"]["mode"] == "kvp" and s["wmts"]["endpoint"].endswith("/wmts?")
    assert (s["minZoom"], s["maxZoom"]) == (0, 12)
    r = ts.source_from_capabilities(caps, layer="img", id="a", label="A", attribution="x", mode="rest")[0]
    assert r["wmts"]["mode"] == "rest" and "{TileMatrix}" in r["wmts"]["template"]
    with pytest.raises(ts.TileSourceError) as e:
        ts.source_from_capabilities(caps, layer="gk", id="a", label="A", attribution="x")
    assert e.value.code == "unsupported"
    with pytest.raises(ts.TileSourceError):
        ts.source_from_capabilities(caps, layer="nope", id="a", label="A", attribution="x")
    with pytest.raises(ts.TileSourceError):  # no attribution at all
        ts.source_from_capabilities({**caps, "provider": "", "title": ""}, layer="img", id="a", label="A")
    c = ts.source_from_capabilities(caps, layer="img_c", id="a", label="A", attribution="x")[0]
    assert c["crs"] == "EPSG:4490" and c["wmts"]["scheme"] == "geographic"


# ----------------------------------------------------------------- tiles
def test_xyz_tile_is_passed_through_unchanged(srv):
    s = xyz(srv)
    data, ctype = ts.fetch_tile_3857(s, 5, 10, 12)
    assert ctype == "image/png" and abs(arr(data) - mercator_tile(5, 10, 12)).max() <= 1


def test_xyz_tms_flip_and_subdomains(srv):
    s = xyz(srv, "/tms/{z}/{x}/{-y}.png")
    assert abs(arr(ts.fetch_tile_3857(s, 4, 3, 5)[0]) - mercator_tile(4, 3, 5)).max() <= 1
    s2 = xyz(srv, "/xyz/{z}/{x}/{y}.png", url=srv.base.replace("127.0.0.1", "127.0.0.{s}") + "/xyz/{z}/{x}/{y}.png", subdomains="1")
    assert ts.build_tile_url(s2, "3", 2, 1).startswith("http://127.0.0.1:")


def test_xyz_512_pixel_pyramid_is_split_into_256_tiles(srv):
    s = xyz(srv, "/xyz512/{z}/{x}/{y}.png", tileSize=512)
    for x, y in [(6, 6), (7, 6), (6, 7), (7, 7)]:
        got = arr(ts.fetch_tile_3857(s, 4, x, y)[0])
        assert got.shape == (256, 256, 3) and abs(got - mercator_tile(4, x, y)).mean() < 1.5
    assert len([p for p in srv.log if "/xyz512/3/3/3" in p]) >= 1


@pytest.mark.parametrize("layer,extra", [("img", {}), ("img", {"mode": "rest"}), ("img512", {})])
def test_wmts_mercator_kvp_rest_and_512(srv, layer, extra):
    s = caps_source(srv, layer, **extra)
    for z, x, y in [(5, 17, 11), (7, 100, 50)]:
        got = arr(ts.fetch_tile_3857(s, z, x, y)[0])
        assert abs(got - mercator_tile(z, x, y)).mean() < 1.5, (layer, extra, z)


def test_wmts_cgcs2000_geographic_pyramid_is_reprojected(srv):
    c = caps_source(srv, "img_c", id="c1")
    for z, x, y in [(1, 1, 0), (3, 6, 3), (6, 53, 25), (9, 420, 200)]:
        got = arr(ts.fetch_tile_3857(c, z, x, y)[0])
        want = mercator_tile(z, x, y)
        assert got.shape == (256, 256, 3) and abs(got - want).mean() < 1.0 and abs(got - want).max() <= 3, (z, x, y)


def test_geographic_xyz_template(srv):
    s = xyz(srv, "/geo/{z}/{x}/{y}.png", tiling="geographic", maxZoom=8)
    assert s["crs"] == "EPSG:4490"
    got = arr(ts.fetch_tile_3857(s, 5, 20, 12)[0])
    assert abs(got - mercator_tile(5, 20, 12)).mean() < 1.0


def test_wmts_kvp_url_keeps_foreign_params_and_adds_key(srv):
    caps = ts.fetch_capabilities(srv.base + "/wmts", allow_private=True)
    s = ts.source_from_capabilities(caps, layer="img", id="a", label="A", attribution="x", endpoint=srv.base + "/wmts?foo=bar&LAYER=old", key_param="tk")[0]
    ts.set_session_key("a", "KEYVAL")
    url = ts.build_tile_url(s, "EPSG:3857:3", 2, 1)
    assert "foo=bar" in url and url.count("LAYER=") == 1 and "LAYER=img" in url and "TILEMATRIX=EPSG:3857:3" in url
    assert "TILEROW=2" in url and "TILECOL=1" in url and "tk=KEYVAL" in url
    assert "KEYVAL" not in str(s)


def test_out_of_range_requests_do_not_hit_the_network(srv):
    s = xyz(srv, maxZoom=6)
    n = len(srv.log)
    for z, x, y in [(7, 0, 0), (3, 8, 0), (3, 0, -1)]:
        with pytest.raises(ts.TileSourceError) as e:
            ts.fetch_tile_3857(s, z, x, y)
        assert e.value.code == "out_of_range"
    assert len(srv.log) == n


# ----------------------------------------------------------------- failure attribution
@pytest.mark.parametrize("path,code,status", [("/status/404/{z}/{x}/{y}", "not_found", 404), ("/status/500/{z}/{x}/{y}", "server_error", 500),
                                              ("/status/429/{z}/{x}/{y}", "rate_limited", 429), ("/status/403/{z}/{x}/{y}", "auth", 403),
                                              ("/status/418/{z}/{x}/{y}", "http_error", 418)])
def test_http_status_classification(srv, path, code, status):
    # the mock routes /status/<code>; the rest of the template is ignored
    s = xyz(srv, path)
    with pytest.raises(ts.TileSourceError) as e:
        ts.fetch_tile_3857(s, 3, 1, 1)
    assert e.value.code == code and e.value.upstream_status == status and e.value.http_status in (404, 429, 502)


def test_content_failures(srv):
    for path, code, word in [("/xml200/{z}/{x}/{y}", "bad_content", "backend failed"), ("/text200/{z}/{x}/{y}", "bad_content", "text/html"),
                             ("/big/{z}/{x}/{y}", "too_large", "KB")]:
        with pytest.raises(ts.TileSourceError) as e:
            ts.fetch_tile_3857(xyz(srv, path), 3, 1, 1)
        assert e.value.code == code and word in str(e.value), str(e.value)


def test_timeout_is_reported_as_timeout(srv):
    s = xyz(srv, "/slow/3/{z}/{x}/{y}", timeout_s=1)
    with pytest.raises(ts.TileSourceError) as e:
        ts.fetch_tile_3857(s, 3, 1, 1)
    assert e.value.code == "timeout" and e.value.http_status == 504


def test_connect_dns_and_private_policy(srv, monkeypatch):
    with pytest.raises(ts.TileSourceError) as e:
        ts.fetch_tile_3857(xyz(srv, url="http://127.0.0.1:9/{z}/{x}/{y}"), 3, 1, 1)
    assert e.value.code == "connect"
    import socket
    real = socket.getaddrinfo

    def fake(host, *a, **k):
        if host == "no-such-host.invalid":
            raise socket.gaierror(-2, "Name or service not known")
        return real(host, *a, **k)
    monkeypatch.setattr(socket, "getaddrinfo", fake)
    with pytest.raises(ts.TileSourceError) as e:
        ts.fetch_tile_3857(xyz(srv, url="http://no-such-host.invalid/{z}/{x}/{y}"), 3, 1, 1)
    assert e.value.code == "dns"
    with pytest.raises(ts.TileSourceError) as e:  # loopback without the explicit opt-in
        ts.fetch_tile_3857(xyz(srv, allow_private_network=False), 3, 1, 1)
    assert e.value.code == "blocked" and "allow_private_network" in str(e.value)


def test_redirect_to_metadata_address_is_blocked(srv):
    with pytest.raises(ts.TileSourceError) as e:
        ts.fetch_tile_3857(xyz(srv, "/redirect/{z}/{x}/{y}"), 3, 1, 1)
    assert e.value.code == "blocked"


# ----------------------------------------------------------------- keys never leak
def test_key_is_required_used_and_never_leaks(keysrv, caplog):
    s = xyz(keysrv, "/xyz/{z}/{x}/{y}.png?tk={key}", key={"param": "tk"})
    with pytest.raises(ts.TileSourceError) as e:
        ts.fetch_tile_3857(s, 3, 1, 1)
    assert e.value.code == "key_missing"
    ts.set_session_key("x1", "WRONG-KEY-777")
    caplog.set_level(logging.DEBUG, logger="ctrlnet.tilesource")
    with pytest.raises(ts.TileSourceError) as e:
        ts.fetch_tile_3857(s, 3, 1, 1)
    assert e.value.code == "auth" and "WRONG-KEY-777" not in str(e.value) and "WRONG-KEY-777" not in caplog.text
    r = ts.probe(s, z=3)
    assert not r["ok"] and r["failure"]["code"] == "auth" and "WRONG-KEY-777" not in str(r)
    ts.set_session_key("x1", GOOD_KEY)
    assert ts.probe(s, z=3)["ok"]
    assert GOOD_KEY not in caplog.text and GOOD_KEY not in str(s) and GOOD_KEY not in str(ts.public_entry(s, "/p"))


def test_key_from_environment_variable(keysrv, monkeypatch):
    s = xyz(keysrv, "/xyz/{z}/{x}/{y}.png", key={"param": "tk", "env": "CTRLNET_TEST_TILE_KEY"})
    monkeypatch.setenv("CTRLNET_TEST_TILE_KEY", GOOD_KEY)
    assert ts.key_state(s) == "set" and ts.probe(s, z=3)["ok"]
    monkeypatch.delenv("CTRLNET_TEST_TILE_KEY")
    assert ts.key_state(s) == "missing"


def test_wmts_capabilities_with_key_error_is_attributed_and_redacted(keysrv):
    with pytest.raises(ts.TileSourceError) as e:
        ts.fetch_capabilities(keysrv.base + "/wmts", key_param="tk", key_value="bad-key-555", allow_private=True)
    assert e.value.code == "auth" and "bad-key-555" not in str(e.value)
    caps = ts.fetch_capabilities(keysrv.base + "/wmts", key_param="tk", key_value=GOOD_KEY, allow_private=True)
    assert caps["layers"] and GOOD_KEY not in caps["url"] and "_caps" not in ts._SESSION_KEYS


# ----------------------------------------------------------------- cache
def test_disk_cache_only_when_allowed(srv, tmp_path):
    cache = ts.TileCache(tmp_path / "c.sqlite")
    off = xyz(srv)
    ts.fetch_tile_3857(off, 4, 2, 3, cache)
    assert cache.stats()["tiles"] == 0
    on = xyz(srv, allow_cache=True, id="x2")
    ts._MEM.data.clear()
    n0 = len(srv.log)
    a = ts.fetch_tile_3857(on, 4, 2, 3, cache)[0]
    ts._MEM.data.clear()
    b = ts.fetch_tile_3857(on, 4, 2, 3, cache)[0]
    assert a == b and cache.stats()["tiles"] == 1 and len(srv.log) == n0 + 1
    expired = xyz(srv, allow_cache=True, id="x2", max_age_s=0)
    ts._MEM.data.clear()
    ts.fetch_tile_3857(expired, 4, 2, 3, cache)
    assert len(srv.log) == n0 + 2
    assert cache.clear() >= 1


def test_cache_size_cap_evicts_oldest(tmp_path):
    cache = ts.TileCache(tmp_path / "c.sqlite", max_bytes=5000)
    for i in range(10):
        cache.put(f"k{i}", b"x" * 1000, "image/png")
    st = cache.stats()
    assert st["bytes"] <= 5000 and st["tiles"] < 10 and cache.get("k9", 1e9) is not None


# ----------------------------------------------------------------- export / mosaic / probe
def test_export_mbtiles_gates_and_limits(srv, tmp_path):
    s = xyz(srv)  # no allow_offline_export
    with pytest.raises(ts.TileSourceError) as e:
        ts.export_mbtiles(s, [117.0, 34.0, 117.1, 34.1], [10], tmp_path / "a.mbtiles", delay_s=0)
    assert e.value.code == "not_allowed" and not (tmp_path / "a.mbtiles").exists()
    ok = xyz(srv, allow_offline_export=True, id="x3")
    with pytest.raises(ts.TileSourceError) as e:
        ts.export_mbtiles(ok, [100.0, 20.0, 130.0, 50.0], [10], tmp_path / "b.mbtiles", max_tiles=50, delay_s=0)
    assert e.value.code == "not_allowed" and "上限" in str(e.value)
    with pytest.raises(ts.TileSourceError):
        ts.export_mbtiles(dict(ok, id="satellite"), [117.0, 34.0, 117.1, 34.1], [10], tmp_path / "c.mbtiles", delay_s=0)
    with pytest.raises(ts.TileSourceError):
        ts.export_mbtiles(dict(ok, builtin=True), [117.0, 34.0, 117.1, 34.1], [10], tmp_path / "c.mbtiles", delay_s=0)
    assert ts.HARD_MAX_EXPORT_TILES == 10000


def test_export_mbtiles_writes_valid_archive_without_secrets(keysrv, tmp_path):
    s = xyz(keysrv, "/xyz/{z}/{x}/{y}.png?tk={key}", key={"param": "tk"}, allow_offline_export=True, terms_url="https://terms.example/t")
    ts.set_session_key("x1", GOOD_KEY)
    out = tmp_path / "copy.mbtiles"
    st = ts.export_mbtiles(s, [117.0, 34.0, 117.05, 34.05], [9, 10], out, delay_s=0)
    assert st["tiles"] == st["planned"] >= 2 and st["failed"] == 0
    from ctrlnet.tiles import MBTiles
    with MBTiles(out, readonly=True) as db:
        md = db.metadata
        assert md["attribution"] == "© Test" and md["terms_url"] == "https://terms.example/t" and md["minzoom"] == "9" and md["maxzoom"] == "10"
        assert db.get_tile(9, 427, 205) is not None or db.connection.execute("SELECT count(*) FROM tiles").fetchone()[0] == st["tiles"]
    raw = out.read_bytes()
    assert GOOD_KEY.encode() not in raw and b"127.0.0.1" not in raw and b"tk=" not in raw
    with pytest.raises(ts.TileSourceError):  # existing file is not overwritten
        ts.export_mbtiles(s, [117.0, 34.0, 117.05, 34.05], [9], out, delay_s=0)


def test_export_aborts_on_auth_failure_and_removes_partial_file(keysrv, tmp_path):
    s = xyz(keysrv, "/xyz/{z}/{x}/{y}.png", key={"param": "tk"}, allow_offline_export=True)
    ts.set_session_key("x1", "nope-nope")
    out = tmp_path / "bad.mbtiles"
    with pytest.raises(ts.TileSourceError) as e:
        ts.export_mbtiles(s, [117.0, 34.0, 117.05, 34.05], [9], out, delay_s=0)
    assert e.value.code == "auth" and not out.exists() and "nope-nope" not in str(e.value)


def test_mosaic_for_report_picks_highest_zoom_within_tile_budget(srv):
    s = xyz(srv, maxZoom=12)
    m = ts.mosaic_for_bounds(s, [117.10, 34.15, 117.20, 34.25], max_tiles=9)
    assert m["tiles"] <= 9 and m["zoom"] <= 12
    l, r, b, t = m["extent_m"]
    assert r > l and t > b and m["loaded"] == m["tiles"]
    big = ts.mosaic_for_bounds(s, [100, 20, 130, 50], max_tiles=4)
    assert big["tiles"] <= 4 and big["zoom"] < m["zoom"]


def test_probe_reports_success_with_timing(srv):
    r = ts.probe(xyz(srv), lon=117.2, lat=34.2, z=8)
    assert r["ok"] and r["bytes"] > 100 and r["content_type"] == "image/png" and r["ms"] >= 0


def test_host_policy_ranges(monkeypatch):
    import socket
    answers = {}
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, *a, **k: [(2, 1, 6, "", (answers[host], 0))])
    for host, ip, code in [("pub.example", "93.184.216.34", None), ("fake.example", "198.18.0.1", None), ("lan.example", "10.1.2.3", "blocked"),
                           ("lo.example", "127.0.0.1", "blocked"), ("meta.example", "169.254.169.254", "blocked"), ("zero.example", "0.0.0.0", "blocked"),
                           ("v6.example", "::1", "blocked"), ("mc.example", "224.0.0.1", "blocked")]:
        answers[host] = ip
        if code is None:
            ts._check_host(host, False)
        else:
            with pytest.raises(ts.TileSourceError) as e:
                ts._check_host(host, False)
            assert e.value.code == code
    ts._check_host("lan.example", True)  # explicit opt-in allows private / loopback
    with pytest.raises(ts.TileSourceError):  # ... but never link-local
        ts._check_host("meta.example", True)
