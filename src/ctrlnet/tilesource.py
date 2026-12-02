"""General imagery tile sources: user XYZ templates and WMTS (KVP / RESTful), served as EPSG:3857 tiles.

A *source* is a plain dict stored in the project (``projects.metadata.tile_sources``) or in the editor draft.
It never contains a key value: a secret is a *parameter name* (``key.param``) plus an optional environment
variable name (``key.env``); a value typed in by the user lives in this process only (``set_session_key``).

What the server does with a source (the browser never sees the upstream URL or the key):

* ``fetch_tile_3857`` — one 256 px Web-Mercator tile, from a Web-Mercator pyramid (256/512 px tiles, split
  when 512) or from a geographic pyramid (EPSG:4326 / CGCS2000 EPSG:4490, e.g. the Tianditu ``c`` matrix set)
  which is resampled bilinearly into the Mercator tile (CGCS2000 and WGS84 differ by far less than a pixel);
* ``fetch_capabilities`` / ``parse_capabilities`` — WMTS GetCapabilities: layers, styles, formats, matrix sets
  (with a verdict on whether CtrlNet can display each), KVP and RESTful access;
* optional on-disk ``TileCache`` and ``export_mbtiles`` — only when the source says it is allowed
  (``allow_cache`` / ``allow_offline_export``), hard-capped, rate-limited and never for the built-in
  Esri / OSM services.

Failures are classified (``FAILURE_LABELS``) and every message is passed through ``redact``.
"""
from __future__ import annotations

import contextvars
import hashlib
import html
import io
import ipaddress
import json
import logging
import math
import os
import re
import socket
import sqlite3
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import OrderedDict
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple
from xml.etree import ElementTree as ET

LOG = logging.getLogger("ctrlnet.tilesource")

ORIGIN = 20037508.342789244
R_EARTH = 6378137.0
METERS_PER_DEGREE = 2 * math.pi * R_EARTH / 360.0
MAX_SOURCES = 20
HARD_MAX_EXPORT_TILES = 10000
MAX_TILE_BYTES = 6_000_000
MAX_CAPS_BYTES = 8_000_000
RESERVED_IDS = {"offline", "warped-dem", "satellite", "road"}

FAILURE_LABELS = {
    "invalid_config": "来源配置无效",
    "key_missing": "缺少密钥",
    "blocked": "地址被安全策略拒绝",
    "dns": "域名解析失败",
    "connect": "无法连接服务器",
    "timeout": "请求超时",
    "tls": "TLS/证书错误",
    "auth": "服务器拒绝访问（密钥无效或无权限）",
    "not_found": "服务器没有这块瓦片（404）",
    "rate_limited": "请求过于频繁（429）",
    "server_error": "服务器内部错误（5xx）",
    "http_error": "服务器返回了错误状态",
    "bad_content": "返回内容不是图片",
    "too_large": "返回内容过大",
    "out_of_range": "超出来源的缩放范围或矩阵范围",
    "unsupported": "来源的矩阵集 / 坐标系不受支持",
    "not_allowed": "来源条款设置不允许此操作",
}
_STATUS_FOR = {"invalid_config": 422, "key_missing": 401, "blocked": 403, "dns": 502, "connect": 502, "timeout": 504,
               "tls": 502, "auth": 502, "not_found": 404, "rate_limited": 429, "server_error": 502, "http_error": 502,
               "bad_content": 502, "too_large": 502, "out_of_range": 404, "unsupported": 422, "not_allowed": 403}


class TileSourceError(Exception):
    """A classified failure; ``str(exc)`` is already redacted."""

    def __init__(self, code: str, message: str = "", *, upstream_status: Optional[int] = None):
        self.code = code
        self.upstream_status = upstream_status
        self.label = FAILURE_LABELS.get(code, code)
        self.message = message or self.label
        super().__init__(f"{self.label}：{message}" if message and message != self.label else self.label)

    @property
    def http_status(self) -> int:
        return _STATUS_FOR.get(self.code, 502)

    def as_dict(self) -> Dict[str, Any]:
        return {"code": self.code, "label": self.label, "message": str(self), "upstream_status": self.upstream_status}


# ---------------------------------------------------------------------------
# secrets
# ---------------------------------------------------------------------------
SECRET_PARAMS = {"key", "tk", "token", "apikey", "api_key", "access_token", "accesstoken", "appkey", "app_key",
                 "secret", "signature", "sig", "auth", "authkey", "password", "pwd", "x-api-key", "client_secret"}
_SESSION_KEYS: Dict[str, str] = {}
_SECRET_QS = re.compile(r"(?i)([?&;](?:%s)=)[^&#\s\"'<>]+" % "|".join(re.escape(n) for n in sorted(SECRET_PARAMS)))


def set_session_key(source_id: str, value: str) -> None:
    """Remember a key for this process only (never written to the project, report, log or export)."""
    if value:
        _SESSION_KEYS[str(source_id)] = str(value)
    else:
        _SESSION_KEYS.pop(str(source_id), None)


def clear_session_keys() -> None:
    _SESSION_KEYS.clear()


def resolve_key(source: Mapping[str, Any]) -> Optional[str]:
    if str(source.get("id")) in _SESSION_KEYS:
        return _SESSION_KEYS[str(source["id"])]
    env = (source.get("key") or {}).get("env")
    if env and os.environ.get(str(env)):
        return os.environ[str(env)]
    return None


def needs_key(source: Mapping[str, Any]) -> bool:
    k = source.get("key") or {}
    return bool(k.get("param")) or "{key}" in json.dumps(source, ensure_ascii=False)


def key_state(source: Mapping[str, Any]) -> str:
    if not needs_key(source):
        return "none"
    return "set" if resolve_key(source) else "missing"


def redact(text: Any, source: Optional[Mapping[str, Any]] = None) -> str:
    """Remove key values from any text: secret-looking query parameters and every known key value."""
    out = _SECRET_QS.sub(r"\1***", str(text))
    values = set(_SESSION_KEYS.values())
    if source is not None:
        k = resolve_key(source)
        if k:
            values.add(k)
        param = (source.get("key") or {}).get("param")
        if param:
            out = re.sub(r"(?i)([?&;]%s=)[^&#\s\"'<>]+" % re.escape(str(param)), r"\1***", out)
    for v in values:
        if len(v) >= 3:
            for variant in {v, urllib.parse.quote(v, safe=""), urllib.parse.quote(v)}:
                out = out.replace(variant, "***")
    return out


# ---------------------------------------------------------------------------
# validation / normalisation of a stored source
# ---------------------------------------------------------------------------
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
_PLACEHOLDER = re.compile(r"\{(z|x|y|-y|s|key)\}")


def _bool(v: Any, default: bool = False) -> bool:
    return default if v is None else bool(v)


def _check_url(url: Any, what: str = "URL") -> str:
    if not isinstance(url, str) or not url.strip():
        raise TileSourceError("invalid_config", f"{what} 不能为空")
    url = url.strip()
    parts = urllib.parse.urlsplit(url.replace("{s}", "s"))
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise TileSourceError("invalid_config", f"{what} 必须是 http(s) 地址")
    if parts.username or parts.password:
        raise TileSourceError("invalid_config", f"{what} 不能内嵌用户名/密码；认证请用密钥参数")
    if re.search(r"[\s\"'<>]", url):
        raise TileSourceError("invalid_config", f"{what} 含有非法字符")
    return url


def _extract_secret(url: str, key: Dict[str, Any]) -> Tuple[str, Optional[str]]:
    """Replace a literal secret query value by ``{key}``; return (clean url, secret or None)."""
    found: List[Tuple[str, str]] = []

    def sub(m: "re.Match[str]") -> str:
        name, value = m.group(2), m.group(3)
        if value == "{key}" or not value:
            return m.group(0)
        found.append((name, urllib.parse.unquote(value)))
        return f"{m.group(1)}{name}={{key}}"
    clean = re.sub(r"(?i)([?&;])(%s)=([^&#]*)" % "|".join(re.escape(n) for n in sorted(SECRET_PARAMS)), sub, url)
    if len({n.lower() for n, _ in found}) > 1:
        raise TileSourceError("invalid_config", "URL 里有多个密钥参数；只支持一个（其余请改成不含密钥的 URL）")
    if found:
        key["param"] = key.get("param") or found[0][0]
        return clean, found[0][1]
    return clean, None


def normalize_source(raw: Any, *, allow_reserved: bool = False) -> Tuple[Dict[str, Any], Optional[str]]:
    """Validate ``raw`` and return ``(clean_source, secret)``; ``secret`` is a literal key found in a URL (to be
    kept in memory by the caller, never stored). Raises :class:`TileSourceError` (``invalid_config``)."""
    if not isinstance(raw, Mapping):
        raise TileSourceError("invalid_config", "来源必须是对象")
    sid = raw.get("id")
    if not isinstance(sid, str) or not _ID_RE.match(sid) or sid.startswith("mbtiles") or (sid in RESERVED_IDS and not allow_reserved):
        raise TileSourceError("invalid_config", "id 需为小写字母/数字/-/_（≤32），且不能与内置底图重名")
    stype = raw.get("type", "xyz")
    if stype not in ("xyz", "wmts"):
        raise TileSourceError("invalid_config", "type 只能是 xyz 或 wmts")
    label = raw.get("label")
    if not isinstance(label, str) or not label.strip():
        raise TileSourceError("invalid_config", "label 不能为空")
    attribution = raw.get("attribution")
    if not isinstance(attribution, str) or not attribution.strip():
        raise TileSourceError("invalid_config", "必须填写版权/署名（attribution）：第三方影像要求显示来源")
    key = {k: str(v) for k, v in (raw.get("key") or {}).items() if k in ("param", "env") and v}
    if key.get("param") and not re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{0,31}", key["param"]):
        raise TileSourceError("invalid_config", "key.param 不是合法的参数名")
    if key.get("env") and not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", key["env"]):
        raise TileSourceError("invalid_config", "key.env 不是合法的环境变量名")
    secret: Optional[str] = None
    out: Dict[str, Any] = {
        "id": sid, "type": stype, "label": label.strip()[:80],
        "short_label": str(raw.get("short_label") or label).strip()[:16],
        "kind": raw.get("kind") if raw.get("kind") in ("imagery", "road", "other") else "imagery",
        "attribution": attribution.strip()[:300],
        "terms_url": raw.get("terms_url") if isinstance(raw.get("terms_url"), str) and re.match(r"^https?://[^\s\"'<>]+$", raw["terms_url"]) else "",
        "licence_note": str(raw.get("licence_note") or "用户配置的在线来源；使用者自行确认许可。")[:300],
        "allow_cache": _bool(raw.get("allow_cache")), "allow_offline_export": _bool(raw.get("allow_offline_export")),
        "allow_report": _bool(raw.get("allow_report"), True), "allow_private_network": _bool(raw.get("allow_private_network")),
    }
    try:
        out["timeout_s"] = max(1.0, min(60.0, float(raw.get("timeout_s", 10.0))))
        out["minZoom"] = max(0, min(int(raw.get("minZoom", 0)), 24))
        out["maxZoom"] = max(out["minZoom"], min(int(raw.get("maxZoom", 18)), 24))
        out["max_age_s"] = max(0, min(int(raw.get("max_age_s", 7 * 86400)), 365 * 86400))
    except (TypeError, ValueError) as exc:
        raise TileSourceError("invalid_config", "timeout_s / minZoom / maxZoom / max_age_s 必须是数字") from exc
    if stype == "xyz":
        url, secret = _extract_secret(_check_url(raw.get("url"), "url"), key)
        have = set(_PLACEHOLDER.findall(url))
        if not ({"z", "x"} <= have and ({"y"} <= have or {"-y"} <= have)):
            raise TileSourceError("invalid_config", "XYZ 模板必须含 {z}、{x} 和 {y}（或 {-y}）")
        tiling = raw.get("tiling", "mercator")
        if tiling not in ("mercator", "geographic"):
            raise TileSourceError("invalid_config", "tiling 只能是 mercator 或 geographic（2:1 经纬度金字塔，CGCS2000/WGS84）")
        subs = raw.get("subdomains")
        if subs is not None and not (isinstance(subs, str) and re.fullmatch(r"[A-Za-z0-9]{1,10}", subs)):
            raise TileSourceError("invalid_config", "subdomains 只能是字母数字串")
        try:
            offset = int(raw.get("zoom_offset", 0))
        except (TypeError, ValueError) as exc:
            raise TileSourceError("invalid_config", "zoom_offset 必须是整数") from exc
        if tiling == "mercator" and raw.get("tileSize", 256) not in (256, 512):
            raise TileSourceError("invalid_config", "tileSize 只能是 256 或 512")
        out.update({"url": url, "tiling": tiling, "zoom_offset": max(-5, min(5, offset)),
                    "tileSize": int(raw.get("tileSize", 256)), "crs": "EPSG:3857" if tiling == "mercator" else "EPSG:4490"})
        if subs:
            out["subdomains"] = subs
        if "{s}" in url and not subs:
            raise TileSourceError("invalid_config", "URL 含 {s} 但没有 subdomains")
    else:
        w = raw.get("wmts")
        if not isinstance(w, Mapping):
            raise TileSourceError("invalid_config", "wmts 来源需要 wmts 配置（由 GetCapabilities 生成）")
        mode = w.get("mode", "kvp")
        if mode not in ("kvp", "rest"):
            raise TileSourceError("invalid_config", "wmts.mode 只能是 kvp 或 rest")
        loc = _check_url(w.get("endpoint") if mode == "kvp" else w.get("template"), "wmts 端点")
        loc, secret = _extract_secret(loc, key)
        if mode == "rest" and not all(re.search(r"\{%s\}" % n, loc, re.I) for n in ("TileMatrix", "TileRow", "TileCol")):
            raise TileSourceError("invalid_config", "RESTful 模板必须含 {TileMatrix}、{TileRow}、{TileCol}")
        levels = [dict(l) for l in (w.get("levels") or [])]
        if not levels or not str(w.get("layer") or "") or not str(w.get("tile_matrix_set") or ""):
            raise TileSourceError("invalid_config", "wmts 配置缺少 layer / tile_matrix_set / levels")
        scheme = w.get("scheme")
        if scheme not in ("web-mercator", "geographic"):
            raise TileSourceError("unsupported", "wmts 矩阵集不是 EPSG:3857 或地理坐标（4326/4490）")
        clean_levels = []
        for l in levels[:40]:
            try:
                clean_levels.append({"id": str(l["id"]), "cols": int(l["cols"]), "rows": int(l["rows"]),
                                     "tile_w": int(l["tile_w"]), "tile_h": int(l["tile_h"]),
                                     "left": float(l["left"]), "top": float(l["top"]),
                                     "span_x": float(l["span_x"]), "span_y": float(l["span_y"])})
            except (KeyError, TypeError, ValueError) as exc:
                raise TileSourceError("invalid_config", "wmts.levels 的条目不完整") from exc
        out["wmts"] = {"mode": mode, ("endpoint" if mode == "kvp" else "template"): loc, "layer": str(w["layer"]),
                       "style": str(w.get("style") or "default"), "format": str(w.get("format") or "image/png"),
                       "tile_matrix_set": str(w["tile_matrix_set"]), "scheme": scheme, "levels": clean_levels,
                       "dimensions": {str(k): str(v) for k, v in (w.get("dimensions") or {}).items()},
                       "supported_crs": str(w.get("supported_crs") or "")}
        out["crs"] = {"web-mercator": "EPSG:3857"}.get(scheme, str(w.get("crs") or "EPSG:4490"))
        out["tileSize"] = 256
        if "minZoom" not in raw or "maxZoom" not in raw:
            lo, hi = zoom_range_of(out)
            out["minZoom"], out["maxZoom"] = lo, hi
    if key:
        out["key"] = key
    if needs_key(out) and "{key}" in json.dumps(out, ensure_ascii=False) and not key.get("param") and not key.get("env"):
        out["key"] = {"param": key.get("param", "key")}
    return out, secret


def zoom_range_of(source: Mapping[str, Any]) -> Tuple[int, int]:
    w = source.get("wmts") or {}
    levels = w.get("levels") or []
    if w.get("scheme") == "web-mercator":
        zs = [web_zoom_of(l) for l in levels]
        zs = [z for z in zs if z is not None]
        return (min(zs), max(zs)) if zs else (0, 18)
    finest = min(l["span_x"] / l["tile_w"] for l in levels)
    return 0, max(0, min(24, int(round(math.log2(360.0 / (256.0 * finest))))))


def web_zoom_of(level: Mapping[str, Any]) -> Optional[int]:
    """Standard web zoom z with cols·tile_w = 256·2^z (None if the level is not a power-of-two Mercator level)."""
    n = level["cols"] * level["tile_w"] / 256.0
    z = math.log2(n) if n > 0 else -1
    return int(round(z)) if abs(z - round(z)) < 1e-9 and level["cols"] == level["rows"] else None


def fingerprint(source: Mapping[str, Any]) -> str:
    keep = {k: source.get(k) for k in ("type", "url", "tiling", "zoom_offset", "wmts")}
    return hashlib.sha1(json.dumps(keep, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]


def public_entry(source: Mapping[str, Any], tile_prefix: str) -> Dict[str, Any]:
    """What the browser may know about a source: no upstream URL, no key."""
    k = key_state(source)
    notes = ["经 CtrlNet 服务端中转取图" + ("（密钥只在服务端）" if needs_key(source) else ""),
             "允许磁盘缓存" if source.get("allow_cache") else "不做磁盘缓存",
             "允许导出离线 MBTiles" if source.get("allow_offline_export") else "未授权导出离线 MBTiles"]
    return {
        "id": source["id"], "kind": source.get("kind", "imagery"), "label": source["label"],
        "short_label": source.get("short_label") or source["label"][:16],
        "url": f"{tile_prefix}/tile/{source['id']}/{{z}}/{{x}}/{{y}}",
        "minNativeZoom": source.get("minZoom", 0), "maxNativeZoom": source.get("maxZoom", 18),
        "attribution": html.escape(source["attribution"]), "terms_url": source.get("terms_url", ""),
        "licence_note": source.get("licence_note", "") + "；" + "；".join(notes),
        "custom": True, "proxied": True, "source_type": source["type"], "crs": source.get("crs"),
        "needs_key": needs_key(source), "key_state": k, "allow_cache": bool(source.get("allow_cache")),
        "allow_offline_export": bool(source.get("allow_offline_export")), "key_param": (source.get("key") or {}).get("param"),
        "key_env": (source.get("key") or {}).get("env"),
    }


# ---------------------------------------------------------------------------
# HTTP with SSRF policy, timeouts and classification
# ---------------------------------------------------------------------------
class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):  # noqa: D102
        return None


_FAKE_IP_NET = ipaddress.ip_network("198.18.0.0/15")  # RFC 2544 benchmarking range; not an internal network


def _check_host(host: str, allow_private: bool) -> None:
    try:
        infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise TileSourceError("dns", f"无法解析 {host}") from exc
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        if ip.is_link_local or ip.is_unspecified or ip.is_multicast or ip.is_reserved:
            raise TileSourceError("blocked", f"{host} 解析到保留/链路本地地址 {ip}")
        if ip in _FAKE_IP_NET:  # transparent-proxy / "fake-ip" DNS (Clash, sandboxes) answers public names from here
            continue
        if (ip.is_loopback or ip.is_private) and not allow_private:
            raise TileSourceError("blocked", f"{host} 是本机/内网地址；确需使用请在来源里开启 allow_private_network")


def http_get(url: str, *, timeout: float = 10.0, max_bytes: int = MAX_TILE_BYTES, allow_private: bool = False,
             source: Optional[Mapping[str, Any]] = None, headers: Optional[Mapping[str, str]] = None) -> Tuple[int, Dict[str, str], bytes]:
    """GET with redirects checked hop by hop (≤3), per-operation and total timeouts, size cap, classified errors."""
    from . import __version__
    # no environment proxies: the host check below must describe the host we really connect to
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    hdrs = {"User-Agent": f"CtrlNet/{__version__} (control-network tool; interactive use)", "Accept": "image/*,application/xml,*/*;q=0.5"}
    hdrs.update(headers or {})
    start = time.monotonic()
    for _hop in range(4):
        parts = urllib.parse.urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise TileSourceError("invalid_config", "只允许 http(s) 地址")
        _check_host(parts.hostname, allow_private)
        try:
            with opener.open(urllib.request.Request(url, headers=hdrs), timeout=timeout) as resp:
                chunks, size = [], 0
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > max_bytes:
                        raise TileSourceError("too_large", f"超过 {max_bytes // 1000} KB")
                    if time.monotonic() - start > timeout * 3:
                        raise TileSourceError("timeout", f"总耗时超过 {timeout * 3:g} 秒")
                    chunks.append(chunk)
                return resp.status, {k.lower(): v for k, v in resp.headers.items()}, b"".join(chunks)
        except urllib.error.HTTPError as exc:
            if exc.code in (301, 302, 303, 307, 308) and exc.headers.get("Location"):
                url = urllib.parse.urljoin(url, exc.headers["Location"])
                continue
            body = exc.read(2000) if hasattr(exc, "read") else b""
            code = ("auth" if exc.code in (401, 403) else "not_found" if exc.code in (404, 410) else
                    "rate_limited" if exc.code == 429 else "server_error" if exc.code >= 500 else "http_error")
            raise TileSourceError(code, redact(f"HTTP {exc.code}" + _exception_text(body), source), upstream_status=exc.code) from None
        except TileSourceError:
            raise
        except (socket.timeout, TimeoutError):
            raise TileSourceError("timeout", f"{timeout:g} 秒内没有响应") from None
        except ssl.SSLError as exc:
            raise TileSourceError("tls", redact(str(exc)[:160], source)) from None
        except urllib.error.URLError as exc:
            reason = exc.reason
            if isinstance(reason, (socket.timeout, TimeoutError)):
                raise TileSourceError("timeout", f"{timeout:g} 秒内没有响应") from None
            if isinstance(reason, socket.gaierror):
                raise TileSourceError("dns", "域名解析失败") from None
            if isinstance(reason, ssl.SSLError):
                raise TileSourceError("tls", redact(str(reason)[:160], source)) from None
            raise TileSourceError("connect", redact(str(reason)[:160], source)) from None
        except OSError as exc:
            raise TileSourceError("connect", redact(str(exc)[:160], source)) from None
    raise TileSourceError("http_error", "重定向次数过多")


def _exception_text(body: bytes) -> str:
    """Text of an OGC ExceptionReport (or any short error body), for failure attribution."""
    try:
        text = body.decode("utf-8", "replace")
    except Exception:  # noqa: BLE001
        return ""
    m = re.search(r"<(?:\w+:)?ExceptionText[^>]*>(.*?)</", text, re.S)
    code = re.search(r'exceptionCode="([^"]+)"', text)
    if m or code:
        return "：" + ((code.group(1) + " ") if code else "") + html.unescape((m.group(1) if m else "").strip())[:160]
    plain = re.sub(r"<[^>]+>", " ", text)
    plain = re.sub(r"\s+", " ", plain).strip()
    return ("：" + plain[:120]) if plain else ""


# ---------------------------------------------------------------------------
# WMTS capabilities
# ---------------------------------------------------------------------------
def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _kids(el: ET.Element, name: str) -> List[ET.Element]:
    return [c for c in el if _local(c.tag) == name]


def _kid(el: ET.Element, name: str) -> Optional[ET.Element]:
    k = _kids(el, name)
    return k[0] if k else None


def _txt(el: Optional[ET.Element], name: str = "") -> str:
    node = _kid(el, name) if (el is not None and name) else el
    return (node.text or "").strip() if node is not None else ""


def _crs_code(text: str) -> Optional[str]:
    t = text.strip()
    if re.search(r"(?i)crs:?:?84$|OGC:1\.3:CRS84", t):
        return "CRS:84"
    m = re.search(r"(?i)EPSG:{1,2}(?:\d+(?:\.\d+)*:)?(\d+)$", t) or re.search(r"(?i)EPSG:(\d+)", t)
    return f"EPSG:{m.group(1)}" if m else None


_MERCATOR = {"EPSG:3857", "EPSG:900913", "EPSG:102100", "EPSG:102113", "EPSG:3785"}
_GEOGRAPHIC = {"EPSG:4326", "EPSG:4490", "CRS:84"}


def classify_matrix_set(tms: Mapping[str, Any]) -> Dict[str, Any]:
    """Verdict for one TileMatrixSet: scheme ``web-mercator`` | ``geographic`` | None (+ reason) and clean levels."""
    code = _crs_code(tms.get("supported_crs", "")) or tms.get("supported_crs", "") or "未声明"
    raw_levels = tms.get("levels") or []
    if code in _MERCATOR:
        levels = []
        for l in raw_levels:
            try:
                tx, ty = l["top_left"]
                tw, th = l["tile_w"], l["tile_h"]
                if abs(tx + ORIGIN) > 2.0 or abs(ty - ORIGIN) > 2.0:
                    continue
                z = web_zoom_of({"cols": l["cols"], "rows": l["rows"], "tile_w": tw})
                if z is None or tw != th or tw not in (256, 512):
                    continue
                levels.append({"id": l["id"], "cols": l["cols"], "rows": l["rows"], "tile_w": tw, "tile_h": th,
                               "left": -ORIGIN, "top": ORIGIN, "span_x": 2 * ORIGIN / l["cols"],
                               "span_y": 2 * ORIGIN / l["rows"], "web_zoom": z})
            except (KeyError, TypeError, ValueError):
                continue
        if levels:
            return {"scheme": "web-mercator", "crs": "EPSG:3857", "levels": levels, "supported": True,
                    "reason": "标准 Web 墨卡托金字塔（256/512 px）"}
        return {"scheme": None, "crs": code, "levels": [], "supported": False,
                "reason": "EPSG:3857 矩阵集，但原点/瓦片大小/层级不是标准 Web 墨卡托金字塔（需左上角 -20037508.34, 20037508.34，2^n 个正方形瓦片）"}
    if code in _GEOGRAPHIC:
        levels = []
        for l in raw_levels:
            try:
                a, b = l["top_left"]
                lon_first = code == "CRS:84" or abs(a) > 90.0 + 1e-9 or (abs(b) <= 90.0 and abs(a) == 180.0)
                left, top = (a, b) if lon_first else (b, a)
                cols, rows, tw, th = l["cols"], l["rows"], l["tile_w"], l["tile_h"]
                spec = l["scale"] * 0.00028 * tw / METERS_PER_DEGREE
                world = 360.0 / cols
                # a full-world 2:1 pyramid is exact by its dimensions; the 0.28 mm convention is only a fallback
                span_x = world if (abs(left + 180.0) < 1e-6 and abs(top - 90.0) < 1e-6 and rows * world * th / tw <= 180.0 + 1e-6
                                   and abs(spec - world) / world < 0.15) else spec
                levels.append({"id": l["id"], "cols": cols, "rows": rows, "tile_w": tw, "tile_h": th, "left": left, "top": top,
                               "span_x": span_x, "span_y": span_x * th / tw})
            except (KeyError, TypeError, ValueError, ZeroDivisionError):
                continue
        if levels:
            name = "CGCS2000（EPSG:4490）" if code == "EPSG:4490" else "WGS 84（" + code + "）"
            return {"scheme": "geographic", "crs": code, "levels": levels, "supported": True,
                    "reason": f"地理坐标金字塔 {name}：服务端逐瓦片重采样为 Web 墨卡托（天地图 c 风格）"}
    return {"scheme": None, "crs": code, "levels": [], "supported": False,
            "reason": f"不支持的坐标系 {code}：只支持 EPSG:3857 与地理坐标 EPSG:4326/4490/CRS:84 矩阵集；"
                      "投影坐标矩阵集（高斯-克吕格、UTM 等）不能与网页墨卡托底图叠加"}


def parse_capabilities(text: str, url: str = "") -> Dict[str, Any]:
    """Parse a WMTS 1.0.0 GetCapabilities document (no external entities, DOCTYPE refused)."""
    if len(text) > MAX_CAPS_BYTES:
        raise TileSourceError("too_large", "GetCapabilities 过大")
    if re.search(r"<!(DOCTYPE|ENTITY)", text[:4000], re.I) or "<!ENTITY" in text:
        raise TileSourceError("bad_content", "GetCapabilities 含 DOCTYPE/ENTITY，已拒绝解析")
    try:
        root = ET.fromstring(text.encode("utf-8") if isinstance(text, str) else text)
    except ET.ParseError as exc:
        raise TileSourceError("bad_content", f"不是有效的 XML：{exc}") from exc
    if _local(root.tag) == "ExceptionReport":
        raise TileSourceError("auth" if re.search(r"(?i)key|token|auth|denied|forbid", text) else "http_error",
                              redact("服务返回异常报告" + _exception_text(text.encode("utf-8"))))
    if _local(root.tag) != "Capabilities":
        raise TileSourceError("bad_content", f"不是 WMTS Capabilities（根元素 {_local(root.tag)}）")
    ident, prov = _kid(root, "ServiceIdentification"), _kid(root, "ServiceProvider")
    out: Dict[str, Any] = {
        "url": url, "title": _txt(ident, "Title"), "fees": _txt(ident, "Fees"), "access_constraints": _txt(ident, "AccessConstraints"),
        "provider": _txt(prov, "ProviderName"), "version": root.get("version", ""), "layers": [], "tile_matrix_sets": {},
        "get_tile_kvp": "", "encodings": [],
    }
    ops = _kid(root, "OperationsMetadata")
    for op in (_kids(ops, "Operation") if ops is not None else []):
        if op.get("name") == "GetTile":
            for get in op.iter():
                if _local(get.tag) == "Get":
                    href = next((v for k, v in get.attrib.items() if k.endswith("href")), "")
                    if href and not out["get_tile_kvp"]:
                        out["get_tile_kvp"] = href
                    for c in get.iter():
                        if _local(c.tag) == "Value" and (c.text or "").strip():
                            out["encodings"].append(c.text.strip())
    contents = _kid(root, "Contents")
    if contents is None:
        raise TileSourceError("bad_content", "Capabilities 没有 Contents")
    for t in _kids(contents, "TileMatrixSet"):
        levels = []
        for m in _kids(t, "TileMatrix"):
            try:
                tl = [float(v) for v in _txt(m, "TopLeftCorner").split()]
                levels.append({"id": _txt(m, "Identifier"), "scale": float(_txt(m, "ScaleDenominator")), "top_left": tl,
                               "tile_w": int(_txt(m, "TileWidth")), "tile_h": int(_txt(m, "TileHeight")),
                               "cols": int(_txt(m, "MatrixWidth")), "rows": int(_txt(m, "MatrixHeight"))})
            except (ValueError, TypeError):
                continue
        tid = _txt(t, "Identifier")
        info = {"supported_crs": _txt(t, "SupportedCRS"), "levels": levels}
        verdict = classify_matrix_set(info)
        out["tile_matrix_sets"][tid] = {"crs": verdict["crs"], "supported": verdict["supported"], "scheme": verdict["scheme"],
                                        "reason": verdict["reason"], "n_levels": len(levels), "supported_crs": info["supported_crs"],
                                        "_levels": verdict["levels"], "level_ids": [l["id"] for l in levels]}
    for lay in _kids(contents, "Layer"):
        bbox = _kid(lay, "WGS84BoundingBox")
        bb = None
        if bbox is not None:
            try:
                bb = [float(v) for v in _txt(bbox, "LowerCorner").split()] + [float(v) for v in _txt(bbox, "UpperCorner").split()]
            except ValueError:
                bb = None
        styles = [{"id": _txt(s, "Identifier"), "title": _txt(s, "Title"), "default": s.get("isDefault", "").lower() == "true"}
                  for s in _kids(lay, "Style")]
        dims = []
        for d in _kids(lay, "Dimension"):
            dims.append({"id": _txt(d, "Identifier"), "default": _txt(d, "Default"), "values": [(v.text or "").strip() for v in _kids(d, "Value")][:20]})
        out["layers"].append({
            "identifier": _txt(lay, "Identifier"), "title": _txt(lay, "Title"), "abstract": _txt(lay, "Abstract"),
            "formats": [(f.text or "").strip() for f in _kids(lay, "Format")], "styles": styles, "dimensions": dims, "bbox": bb,
            "tile_matrix_sets": [_txt(l, "TileMatrixSet") for l in _kids(lay, "TileMatrixSetLink")],
            "resource_urls": [{"format": r.get("format", ""), "resource_type": r.get("resourceType", ""), "template": r.get("template", "")}
                              for r in _kids(lay, "ResourceURL") if r.get("resourceType", "tile") == "tile"],
        })
    if not out["layers"]:
        raise TileSourceError("bad_content", "Capabilities 里没有图层")
    return out


def capabilities_summary(caps: Mapping[str, Any]) -> Dict[str, Any]:
    """The part of a parsed capabilities document the UI / CLI shows (no internal level tables)."""
    tms = {k: {kk: vv for kk, vv in v.items() if not kk.startswith("_")} for k, v in caps["tile_matrix_sets"].items()}
    return {**{k: caps[k] for k in ("url", "title", "provider", "fees", "access_constraints", "version", "get_tile_kvp", "encodings")},
            "layers": caps["layers"], "tile_matrix_sets": tms}


def capabilities_request_url(url: str, key: Optional[Tuple[str, str]] = None) -> str:
    url = _check_url(url, "Capabilities 地址")
    parts = urllib.parse.urlsplit(url)
    q = urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
    low = {k.lower() for k, _ in q}
    if "request" not in low and not parts.path.lower().endswith(".xml"):
        q += [("SERVICE", "WMTS"), ("REQUEST", "GetCapabilities"), ("VERSION", "1.0.0")]
    if key and key[0].lower() not in low:
        q.append(key)
    return urllib.parse.urlunsplit(parts._replace(query=urllib.parse.urlencode(q, safe=":{}")))


def fetch_capabilities(url: str, *, key_param: Optional[str] = None, key_value: Optional[str] = None, timeout: float = 15.0,
                       allow_private: bool = False) -> Dict[str, Any]:
    """One GET of the capabilities document (the key, if any, is only used for this request)."""
    secret = key_value
    req = capabilities_request_url(url, (key_param, key_value) if key_param and key_value else None)
    probe_source = {"id": "_caps", "key": {"param": key_param} if key_param else {}}
    if secret:
        _SESSION_KEYS["_caps"] = secret
    try:
        _s, hdrs, body = http_get(req, timeout=timeout, max_bytes=MAX_CAPS_BYTES, allow_private=allow_private, source=probe_source)
    finally:
        _SESSION_KEYS.pop("_caps", None)
    text = body.decode("utf-8", "replace")
    caps = parse_capabilities(text, redact(req, probe_source))
    caps["_fetched_from"] = req.split("?")[0]
    return caps


def source_from_capabilities(caps: Mapping[str, Any], *, layer: str, id: str, label: str, attribution: Optional[str] = None,
                             style: Optional[str] = None, tile_matrix_set: Optional[str] = None, format: Optional[str] = None,
                             mode: Optional[str] = None, key_param: Optional[str] = None, key_env: Optional[str] = None,
                             endpoint: Optional[str] = None, **flags: Any) -> Tuple[Dict[str, Any], Optional[str]]:
    lay = next((l for l in caps["layers"] if l["identifier"] == layer), None)
    if lay is None:
        raise TileSourceError("invalid_config", f"图层 {layer!r} 不在 Capabilities 里；可选：" + "、".join(l["identifier"] for l in caps["layers"][:12]))
    cands = [t for t in lay["tile_matrix_sets"] if t in caps["tile_matrix_sets"]]
    if tile_matrix_set:
        if tile_matrix_set not in cands:
            raise TileSourceError("invalid_config", f"图层没有矩阵集 {tile_matrix_set!r}；可选：{'、'.join(cands)}")
        chosen = tile_matrix_set
    else:
        ok = [t for t in cands if caps["tile_matrix_sets"][t]["supported"]]
        if not ok:
            raise TileSourceError("unsupported", "；".join(f"{t}: {caps['tile_matrix_sets'][t]['reason']}" for t in cands) or "图层没有可用矩阵集")
        chosen = next((t for t in ok if caps["tile_matrix_sets"][t]["scheme"] == "web-mercator"), ok[0])
    tm = caps["tile_matrix_sets"][chosen]
    if not tm["supported"]:
        raise TileSourceError("unsupported", f"{chosen}: {tm['reason']}")
    fmt = format or (lay["formats"][0] if lay["formats"] else "image/png")
    sty = style or next((s["id"] for s in lay["styles"] if s["default"]), (lay["styles"][0]["id"] if lay["styles"] else "default"))
    rest = [r for r in lay["resource_urls"] if r["format"] == fmt or not r["format"]]
    use = mode or ("kvp" if (caps.get("get_tile_kvp") or endpoint) else "rest")
    if use == "rest" and not rest:
        raise TileSourceError("invalid_config", "该图层没有 RESTful ResourceURL；请用 mode=kvp")
    if use == "kvp" and not (endpoint or caps.get("get_tile_kvp") or caps.get("_fetched_from")):
        raise TileSourceError("invalid_config", "Capabilities 没有 KVP GetTile 地址")
    raw: Dict[str, Any] = {
        "id": id, "type": "wmts", "label": label, "kind": "imagery",
        "attribution": attribution or ((caps.get("provider") or caps.get("title") or "").strip() and
                                       f"© {caps.get('provider') or caps.get('title')}"),
        "licence_note": "；".join(x for x in (caps.get("fees") if caps.get("fees", "none").lower() != "none" else "",
                                              caps.get("access_constraints") if caps.get("access_constraints", "none").lower() != "none" else "") if x) or "",
        "wmts": {"mode": use, "layer": layer, "style": sty, "format": fmt, "tile_matrix_set": chosen, "scheme": tm["scheme"],
                 "levels": tm["_levels"], "supported_crs": tm["supported_crs"], "crs": tm["crs"],
                 "dimensions": {d["id"]: d["default"] for d in lay["dimensions"] if d["default"]}},
        "key": {k: v for k, v in (("param", key_param), ("env", key_env)) if v},
    }
    if use == "kvp":
        raw["wmts"]["endpoint"] = endpoint or caps.get("get_tile_kvp") or caps["_fetched_from"]
    else:
        raw["wmts"]["template"] = rest[0]["template"]
    raw.update(flags)
    return normalize_source(raw)


# ---------------------------------------------------------------------------
# tile URLs and raw fetching
# ---------------------------------------------------------------------------
def _levels_of(source: Mapping[str, Any]) -> List[Dict[str, Any]]:
    return list((source.get("wmts") or {}).get("levels") or [])


def _need_key(source: Mapping[str, Any]) -> Optional[str]:
    if not needs_key(source):
        return None
    k = resolve_key(source)
    if not k:
        env = (source.get("key") or {}).get("env")
        raise TileSourceError("key_missing", "该来源需要密钥：" + (f"设置环境变量 {env}，或" if env else "") + "在底图来源面板 / API 里输入（只保存在服务端内存）")
    return k


def build_tile_url(source: Mapping[str, Any], level_id: str, row: int, col: int, *, rows: Optional[int] = None) -> str:
    key = _need_key(source)
    if source["type"] == "xyz":
        url = source["url"]
        subs = source.get("subdomains")
        if subs:
            url = url.replace("{s}", subs[(row + col) % len(subs)])
        url = (url.replace("{z}", str(level_id)).replace("{x}", str(col)).replace("{y}", str(row))
               .replace("{-y}", str((rows if rows is not None else 0) - 1 - row)))
        if key is not None:
            url = url.replace("{key}", urllib.parse.quote(key, safe=""))
            param = (source.get("key") or {}).get("param")
            if param and not re.search(r"(?i)[?&]%s=" % re.escape(param), url):
                url += ("&" if "?" in url else "?") + f"{param}={urllib.parse.quote(key, safe='')}"
        return url
    w = source["wmts"]
    if w["mode"] == "rest":
        url = w["template"]
        values = {"style": w["style"], "tilematrixset": w["tile_matrix_set"], "tilematrix": level_id, "tilerow": row, "tilecol": col,
                  "layer": w["layer"]}
        values.update({k.lower(): v for k, v in (w.get("dimensions") or {}).items()})
        url = re.sub(r"\{([A-Za-z-]+)\}", lambda m: urllib.parse.quote(str(values.get(m.group(1).lower(), m.group(0))), safe=":") if m.group(1).lower() != "key" else m.group(0), url)
        if key is not None:
            url = url.replace("{key}", urllib.parse.quote(key, safe=""))
            param = (source.get("key") or {}).get("param")
            if param and not re.search(r"(?i)[?&]%s=" % re.escape(param), url):
                url += ("&" if "?" in url else "?") + f"{param}={urllib.parse.quote(key, safe='')}"
        return url
    parts = urllib.parse.urlsplit(w["endpoint"])
    ours = {"service", "request", "version", "layer", "style", "tilematrixset", "format", "tilematrix", "tilerow", "tilecol"}
    keep = [(k, v) for k, v in urllib.parse.parse_qsl(parts.query, keep_blank_values=True) if k.lower() not in ours]
    q = [("SERVICE", "WMTS"), ("REQUEST", "GetTile"), ("VERSION", "1.0.0"), ("LAYER", w["layer"]), ("STYLE", w["style"]),
         ("TILEMATRIXSET", w["tile_matrix_set"]), ("FORMAT", w["format"]), ("TILEMATRIX", level_id), ("TILEROW", row), ("TILECOL", col)]
    q += [(k, v) for k, v in (w.get("dimensions") or {}).items()]
    q += [(k, (key if v == "{key}" else v)) for k, v in keep]
    param = (source.get("key") or {}).get("param")
    if key is not None and param and not any(k.lower() == param.lower() for k, _ in q):
        q.append((param, key))
    return urllib.parse.urlunsplit(parts._replace(query=urllib.parse.urlencode(q, safe=":")))


class _Mem:
    """Tiny in-memory LRU (≤48 tiles, 60 s): lets the four quadrants of a 512 px tile share one upstream request."""

    def __init__(self, size: int = 48, ttl: float = 60.0):
        self.size, self.ttl, self.data, self.lock = size, ttl, OrderedDict(), threading.Lock()

    def get(self, k):
        with self.lock:
            v = self.data.get(k)
            if v and time.monotonic() - v[0] <= self.ttl:
                self.data.move_to_end(k)
                return v[1]
            self.data.pop(k, None)
            return None

    def put(self, k, v):
        with self.lock:
            self.data[k] = (time.monotonic(), v)
            while len(self.data) > self.size:
                self.data.popitem(last=False)


_MEM = _Mem()
_FRESH: contextvars.ContextVar[bool] = contextvars.ContextVar("ctrlnet_tile_fresh", default=False)  # probe: really ask upstream


class TileCache:
    """On-disk raw-tile cache (SQLite). Only used for sources with ``allow_cache``; TTL and size cap enforced."""

    def __init__(self, path: Path | str, max_bytes: int = 256 * 1024 * 1024):
        self.path, self.max_bytes, self.lock = Path(path), max_bytes, threading.Lock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.execute("CREATE TABLE IF NOT EXISTS t (k TEXT PRIMARY KEY, ctype TEXT, at REAL, data BLOB)")

    def _db(self):
        return sqlite3.connect(self.path, timeout=10)

    def get(self, k: str, max_age: float) -> Optional[Tuple[bytes, str]]:
        with self.lock, self._db() as db:
            row = db.execute("SELECT ctype, at, data FROM t WHERE k=?", (k,)).fetchone()
        if row and time.time() - row[1] <= max_age:
            return bytes(row[2]), row[0]
        return None

    def put(self, k: str, data: bytes, ctype: str) -> None:
        with self.lock, self._db() as db:
            db.execute("INSERT OR REPLACE INTO t VALUES (?,?,?,?)", (k, ctype, time.time(), data))
            total = db.execute("SELECT COALESCE(SUM(LENGTH(data)),0) FROM t").fetchone()[0]
            if total > self.max_bytes:
                for kk, ln in db.execute("SELECT k, LENGTH(data) FROM t ORDER BY at").fetchall():
                    db.execute("DELETE FROM t WHERE k=?", (kk,))
                    total -= ln
                    if total <= self.max_bytes * 0.8:
                        break

    def stats(self) -> Dict[str, Any]:
        with self.lock, self._db() as db:
            n, b = db.execute("SELECT COUNT(*), COALESCE(SUM(LENGTH(data)),0) FROM t").fetchone()
        return {"tiles": n, "bytes": b, "path": str(self.path)}

    def clear(self, prefix: str = "") -> int:
        with self.lock, self._db() as db:
            return db.execute("DELETE FROM t WHERE k LIKE ?", (prefix + "%",)).rowcount


def default_cache_path(project_id: str = "default") -> Path:
    root = os.environ.get("CTRLNET_TILE_CACHE") or str(Path.home() / ".cache" / "ctrlnet" / "tiles")
    return Path(root) / (re.sub(r"[^A-Za-z0-9_-]", "_", project_id)[:60] + ".sqlite")


def _decode_ok(data: bytes) -> str:
    from PIL import Image
    try:
        with Image.open(io.BytesIO(data)) as im:
            im.load()
            return (im.format or "").lower()
    except Exception as exc:  # noqa: BLE001
        raise TileSourceError("bad_content", "图片无法解码") from exc


_LOGGED: Dict[Tuple[str, str], float] = {}


def _log_failure(source: Mapping[str, Any], exc: "TileSourceError") -> None:
    """One WARNING per (source, failure) per minute (a failing layer asks for dozens of tiles); the text is redacted."""
    k, now = (str(source.get("id")), exc.code), time.monotonic()
    level = logging.WARNING if now - _LOGGED.get(k, -1e9) > 60 else logging.DEBUG
    _LOGGED[k] = now if level == logging.WARNING else _LOGGED[k]
    LOG.log(level, "tile source %s: %s (%s)", source.get("id"), exc.code, redact(exc, source))


def fetch_raw(source: Mapping[str, Any], level_id: str, row: int, col: int, rows: Optional[int] = None,
              cache: Optional[TileCache] = None) -> Tuple[bytes, str]:
    """One upstream tile (original bytes), through the 60 s memory LRU and, if allowed, the disk cache."""
    _need_key(source)  # a source that needs a key never serves tiles without one, even from memory / disk cache
    mk = (fingerprint(source), str(level_id), row, col)
    ck = "|".join(map(str, mk))
    hit = None if _FRESH.get() else _MEM.get(mk)
    if hit:
        if cache is not None and source.get("allow_cache") and cache.get(ck, float(source.get("max_age_s", 7 * 86400))) is None:
            cache.put(ck, hit[0], hit[1])  # caching was switched on after the tile was fetched
        return hit
    if cache is not None and source.get("allow_cache") and not _FRESH.get():
        got = cache.get(ck, float(source.get("max_age_s", 7 * 86400)))
        if got:
            _MEM.put(mk, got)
            return got
    url = build_tile_url(source, level_id, row, col, rows=rows)
    t0 = time.monotonic()
    try:
        _s, hdrs, body = http_get(url, timeout=float(source.get("timeout_s", 10)), allow_private=bool(source.get("allow_private_network")), source=source)
    except TileSourceError as exc:
        _log_failure(source, exc)
        raise
    ctype = hdrs.get("content-type", "").split(";")[0].strip().lower()
    if not ctype.startswith("image/") and not body[:4] in (b"\x89PNG", b"\xff\xd8\xff\xe0", b"\xff\xd8\xff\xe1", b"\xff\xd8\xff\xdb") and body[:4] != b"RIFF":
        raise TileSourceError("bad_content", redact("返回 " + (ctype or "未知类型") + _exception_text(body), source))
    fmt = _decode_ok(body)
    ctype = {"png": "image/png", "jpeg": "image/jpeg", "webp": "image/webp", "gif": "image/gif"}.get(fmt, ctype or "image/png")
    LOG.info("tile source %s ok %d bytes %.0f ms", source.get("id"), len(body), (time.monotonic() - t0) * 1000)
    _MEM.put(mk, (body, ctype))
    if cache is not None and source.get("allow_cache"):
        cache.put(ck, body, ctype)
    return body, ctype


# ---------------------------------------------------------------------------
# 3857 tiles from any supported pyramid
# ---------------------------------------------------------------------------
def _xyz_levels(source: Mapping[str, Any]) -> Sequence[Mapping[str, Any]]:
    if source.get("tiling") == "geographic":
        return [{"id": str(l + source.get("zoom_offset", 0)), "cols": 2 ** (l + 1), "rows": 2 ** l, "tile_w": 256, "tile_h": 256,
                 "left": -180.0, "top": 90.0, "span_x": 180.0 / 2 ** l, "span_y": 180.0 / 2 ** l} for l in range(0, 25)]
    return []


def _png(img) -> Tuple[bytes, str]:
    buf = io.BytesIO()
    if img.mode == "RGBA" and img.getchannel("A").getextrema()[0] == 255:
        img = img.convert("RGB")
    img.save(buf, format="PNG", optimize=False)
    return buf.getvalue(), "image/png"


def fetch_tile_3857(source: Mapping[str, Any], z: int, x: int, y: int, cache: Optional[TileCache] = None) -> Tuple[bytes, str]:
    """A 256 px EPSG:3857 tile ``z/x/y`` of ``source`` (see module docstring for how non-Mercator pyramids are handled)."""
    if not (0 <= z <= 30) or not (0 <= x < 2 ** z and 0 <= y < 2 ** z):
        raise TileSourceError("out_of_range", f"瓦片 {z}/{x}/{y} 不存在")
    if z < int(source.get("minZoom", 0)) or z > int(source.get("maxZoom", 24)):
        raise TileSourceError("out_of_range", f"缩放 {z} 不在来源范围 {source.get('minZoom', 0)}–{source.get('maxZoom', 24)}")
    scheme = (source.get("wmts") or {}).get("scheme") or ("web-mercator" if source.get("tiling", "mercator") == "mercator" else "geographic")
    if scheme == "web-mercator":
        if source["type"] == "xyz":
            level, f = {"id": str(z + int(source.get("zoom_offset", 0)))}, int(source.get("tileSize", 256)) // 256
            if f == 2:  # a 512 px XYZ pyramid addressed like Leaflet's zoomOffset=-1
                level["id"] = str(z - 1 + int(source.get("zoom_offset", 0)))
            rows = 2 ** z
            if f == 2:
                data, ctype = fetch_raw(source, level["id"], y // 2, x // 2, rows=2 ** (z - 1) if z else 1, cache=cache)
                return _quadrant(data, x % 2, y % 2)
            return fetch_raw(source, level["id"], y, x, rows=rows, cache=cache)
        levels = [l for l in _levels_of(source) if _web_zoom(l) == z]
        if not levels:
            raise TileSourceError("out_of_range", f"矩阵集没有对应缩放 {z} 的层级")
        l = levels[0]
        f = l["tile_w"] // 256
        data, ctype = fetch_raw(source, l["id"], y // f, x // f, rows=l["rows"], cache=cache)
        return (data, ctype) if f == 1 else _quadrant(data, x % f, y % f, f)
    return _reproject_geographic(source, z, x, y, cache)


def _web_zoom(l: Mapping[str, Any]) -> Optional[int]:
    return web_zoom_of(l)


def _quadrant(data: bytes, qx: int, qy: int, f: int = 2) -> Tuple[bytes, str]:
    from PIL import Image
    with Image.open(io.BytesIO(data)) as im:
        im = im.convert("RGBA")
        w, h = im.size
        sub = im.crop((qx * w // f, qy * h // f, (qx + 1) * w // f, (qy + 1) * h // f))
        if sub.size != (256, 256):
            sub = sub.resize((256, 256), Image.Resampling.BILINEAR)
        return _png(sub)


def _reproject_geographic(source: Mapping[str, Any], z: int, x: int, y: int, cache: Optional[TileCache]) -> Tuple[bytes, str]:
    import numpy as np
    from PIL import Image
    levels = list(_levels_of(source)) or list(_xyz_levels(source))
    if not levels:
        raise TileSourceError("unsupported", "来源没有地理坐标层级")
    n = 2 ** z
    span = 2 * ORIGIN / n
    xm = -ORIGIN + x * span + (np.arange(256) + 0.5) / 256.0 * span
    ym = ORIGIN - y * span - (np.arange(256) + 0.5) / 256.0 * span
    lon = np.degrees(xm / R_EARTH)
    lat = np.degrees(2.0 * np.arctan(np.exp(ym / R_EARTH)) - math.pi / 2.0)
    out_dpp = 360.0 / (256.0 * n)
    levels.sort(key=lambda l: -l["span_x"] / l["tile_w"])  # coarse -> fine
    lv = next((l for l in levels if l["span_x"] / l["tile_w"] <= out_dpp * 1.0001), levels[-1])
    c0 = int(math.floor((lon.min() - lv["left"]) / lv["span_x"]))
    c1 = int(math.floor((lon.max() - lv["left"]) / lv["span_x"]))
    r0 = int(math.floor((lv["top"] - lat.max()) / lv["span_y"]))
    r1 = int(math.floor((lv["top"] - lat.min()) / lv["span_y"]))
    c0, c1 = max(c0, 0), min(c1, lv["cols"] - 1)
    r0, r1 = max(r0, 0), min(r1, lv["rows"] - 1)
    if c1 < c0 or r1 < r0:
        return _png(Image.new("RGBA", (256, 256), (0, 0, 0, 0)))
    if (c1 - c0 + 1) * (r1 - r0 + 1) > 16:
        raise TileSourceError("unsupported", "该 Mercator 瓦片需要超过 16 块源瓦片，已拒绝")
    tw, th = lv["tile_w"], lv["tile_h"]
    mosaic = Image.new("RGBA", ((c1 - c0 + 1) * tw, (r1 - r0 + 1) * th), (0, 0, 0, 0))
    got, last_exc = 0, None
    for r in range(r0, r1 + 1):
        for c in range(c0, c1 + 1):
            try:
                data, _ct = fetch_raw(source, lv["id"], r, c, rows=lv["rows"], cache=cache)
            except TileSourceError as exc:
                if exc.code in ("not_found",):
                    last_exc = exc
                    continue
                raise
            with Image.open(io.BytesIO(data)) as im:
                mosaic.paste(im.convert("RGBA"), ((c - c0) * tw, (r - r0) * th))
            got += 1
    if got == 0:
        raise last_exc or TileSourceError("not_found", "没有源瓦片")
    arr = np.asarray(mosaic, dtype=np.float32)
    sx = (lon - (lv["left"] + c0 * lv["span_x"])) / lv["span_x"] * tw - 0.5
    sy = ((lv["top"] - r0 * lv["span_y"]) - lat) / lv["span_y"] * th - 0.5
    H, W = arr.shape[:2]
    x0 = np.clip(np.floor(sx).astype(int), 0, W - 1)
    x1 = np.clip(x0 + 1, 0, W - 1)
    y0 = np.clip(np.floor(sy).astype(int), 0, H - 1)
    y1 = np.clip(y0 + 1, 0, H - 1)
    fx = np.clip(sx - np.floor(sx), 0, 1)[None, :, None]
    fy = np.clip(sy - np.floor(sy), 0, 1)[:, None, None]
    top = arr[y0][:, x0] * (1 - fx) + arr[y0][:, x1] * fx
    bot = arr[y1][:, x0] * (1 - fx) + arr[y1][:, x1] * fx
    out = top * (1 - fy) + bot * fy
    inside_x = (lon >= lv["left"]) & (lon <= lv["left"] + lv["cols"] * lv["span_x"])
    inside_y = (lat <= lv["top"]) & (lat >= lv["top"] - lv["rows"] * lv["span_y"])
    out[~(inside_y[:, None] & inside_x[None, :])] = 0
    return _png(Image.fromarray(np.clip(out + 0.5, 0, 255).astype("uint8"), "RGBA"))


def probe(source: Mapping[str, Any], *, lon: float = 117.2, lat: float = 34.2, z: Optional[int] = None,
          cache: Optional[TileCache] = None) -> Dict[str, Any]:
    """Fetch one tile near (lon, lat) and report success or the classified failure (redacted)."""
    zz = int(z if z is not None else max(int(source.get("minZoom", 0)), min(int(source.get("maxZoom", 18)), 10)))
    n = 2 ** zz
    x = int((lon + 180.0) / 360.0 * n)
    y = int((1.0 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2.0 * n)
    t0 = time.monotonic()
    token = _FRESH.set(True)
    try:
        data, ctype = fetch_tile_3857(source, zz, max(0, min(n - 1, x)), max(0, min(n - 1, y)), cache)
        return {"ok": True, "ms": round((time.monotonic() - t0) * 1000), "bytes": len(data), "content_type": ctype, "z": zz, "x": x, "y": y}
    except TileSourceError as exc:
        return {"ok": False, "ms": round((time.monotonic() - t0) * 1000), "z": zz, "failure": exc.as_dict()}
    finally:
        _FRESH.reset(token)


# ---------------------------------------------------------------------------
# offline export / report mosaic
# ---------------------------------------------------------------------------
def tile_range(bounds: Sequence[float], z: int) -> Tuple[int, int, int, int]:
    w, s, e, n = bounds
    N = 2 ** z

    def tx(lon):
        return int(max(0, min(N - 1, math.floor((lon + 180.0) / 360.0 * N))))

    def ty(lat):
        lat = max(-85.0511, min(85.0511, lat))
        return int(max(0, min(N - 1, math.floor((1.0 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2.0 * N))))
    return tx(w), tx(e), ty(n), ty(s)


def export_mbtiles(source: Mapping[str, Any], bounds: Sequence[float], zooms: Sequence[int], out_path: Path | str, *,
                   max_tiles: int = 500, delay_s: float = 0.15, cache: Optional[TileCache] = None,
                   progress: Optional[Callable[[int, int], None]] = None) -> Dict[str, Any]:
    """Small offline copy of a user source (never Esri / OSM public services, never without ``allow_offline_export``)."""
    from PIL import Image
    from .tiles import MBTiles
    if not source.get("allow_offline_export"):
        raise TileSourceError("not_allowed", "来源未声明允许导出离线副本（allow_offline_export）：请先核对来源服务条款再开启")
    if source.get("id") in RESERVED_IDS or source.get("builtin"):
        raise TileSourceError("not_allowed", "内置的 Esri / OSM 公共服务按条款不得离线缓存")
    if not (isinstance(bounds, (list, tuple)) and len(bounds) == 4 and bounds[0] < bounds[2] and bounds[1] < bounds[3]):
        raise TileSourceError("invalid_config", "bounds 应为 [西, 南, 东, 北]（经纬度）")
    zs = sorted({int(z) for z in zooms})
    if not zs:
        raise TileSourceError("invalid_config", "至少指定一个缩放级别")
    cap = max(1, min(int(max_tiles), HARD_MAX_EXPORT_TILES))
    jobs: List[Tuple[int, int, int]] = []
    for z in zs:
        if z < int(source.get("minZoom", 0)) or z > int(source.get("maxZoom", 24)):
            raise TileSourceError("out_of_range", f"缩放 {z} 不在来源范围")
        x0, x1, y0, y1 = tile_range(bounds, z)
        jobs += [(z, x, y) for x in range(x0, x1 + 1) for y in range(y0, y1 + 1)]
        if len(jobs) > cap:
            raise TileSourceError("not_allowed", f"需要 {len(jobs)}+ 块瓦片，超过上限 {cap}（硬上限 {HARD_MAX_EXPORT_TILES}）；请缩小范围或层级，不做大范围抓取")
    out_path = Path(out_path)
    if out_path.exists():
        raise TileSourceError("invalid_config", f"{out_path.name} 已存在")
    stats = {"tiles": 0, "failed": 0, "bytes": 0, "planned": len(jobs), "errors": {}}
    consecutive = 0
    try:
        with MBTiles(out_path) as db:
            db.set_metadata({"name": out_path.stem, "description": f"Offline copy of '{source['label']}' exported by CtrlNet; observe the source's terms",
                             "attribution": source["attribution"], "minzoom": zs[0], "maxzoom": zs[-1],
                             "bounds": ",".join(f"{v:.6f}" for v in bounds), "source_label": source["label"],
                             "terms_url": source.get("terms_url", ""), "type": "baselayer"})
            for i, (z, x, y) in enumerate(jobs):
                try:
                    data, ctype = fetch_tile_3857(source, z, x, y, cache)
                    with Image.open(io.BytesIO(data)) as im:
                        if im.format not in ("PNG", "JPEG") or im.size != (256, 256):
                            data, _ = _png(im.convert("RGBA").resize((256, 256)))
                    try:
                        db.put_tile(z, x, y, data)
                    except ValueError:  # mixed PNG/JPEG: store as PNG
                        data, _ = _png(Image.open(io.BytesIO(data)).convert("RGBA"))
                        db.put_tile(z, x, y, data)
                    stats["tiles"] += 1
                    stats["bytes"] += len(data)
                    consecutive = 0
                except TileSourceError as exc:
                    stats["failed"] += 1
                    stats["errors"][exc.code] = stats["errors"].get(exc.code, 0) + 1
                    consecutive += 1
                    if exc.code in ("auth", "key_missing", "blocked", "rate_limited", "unsupported") or consecutive >= 5:
                        raise TileSourceError(exc.code, f"导出中止（已写 {stats['tiles']} 块）：{exc.message}", upstream_status=exc.upstream_status) from None
                if progress:
                    progress(i + 1, len(jobs))
                if delay_s:
                    time.sleep(delay_s)
    except Exception:
        if out_path.exists():
            out_path.unlink()
        raise
    if stats["tiles"] == 0:
        out_path.unlink(missing_ok=True)
        raise TileSourceError("not_found", "没有取到任何瓦片，未写出文件")
    return stats


def mosaic_for_bounds(source: Mapping[str, Any], bounds: Sequence[float], *, max_tiles: int = 16, min_zoom: Optional[int] = None,
                      max_zoom: Optional[int] = None, cache: Optional[TileCache] = None) -> Dict[str, Any]:
    """A small Mercator mosaic covering lon/lat ``bounds`` (≤ ``max_tiles`` tiles, highest zoom that fits)."""
    from PIL import Image
    lo = max(int(source.get("minZoom", 0)), min_zoom or 0)
    hi = min(int(source.get("maxZoom", 24)), max_zoom if max_zoom is not None else 19)
    chosen = None
    for z in range(hi, lo - 1, -1):
        x0, x1, y0, y1 = tile_range(bounds, z)
        if (x1 - x0 + 1) * (y1 - y0 + 1) <= max_tiles:
            chosen = (z, x0, x1, y0, y1)
            break
    if chosen is None:
        raise TileSourceError("out_of_range", "范围太大，在来源最低缩放也超过瓦片上限")
    z, x0, x1, y0, y1 = chosen
    img = Image.new("RGBA", ((x1 - x0 + 1) * 256, (y1 - y0 + 1) * 256), (0, 0, 0, 0))
    got, failures = 0, {}
    for x in range(x0, x1 + 1):
        for y in range(y0, y1 + 1):
            try:
                data, _ = fetch_tile_3857(source, z, x, y, cache)
                with Image.open(io.BytesIO(data)) as im:
                    img.paste(im.convert("RGBA"), ((x - x0) * 256, (y - y0) * 256))
                got += 1
            except TileSourceError as exc:
                failures[exc.code] = failures.get(exc.code, 0) + 1
                if exc.code in ("auth", "key_missing", "blocked", "timeout", "dns", "connect", "tls"):
                    raise
    if got == 0:
        raise TileSourceError("not_found", "没有取到任何瓦片")
    span = 2 * ORIGIN / 2 ** z
    extent = (-ORIGIN + x0 * span, -ORIGIN + (x1 + 1) * span, ORIGIN - (y1 + 1) * span, ORIGIN - y0 * span)  # left,right,bottom,top
    return {"image": img, "extent_m": extent, "zoom": z, "tiles": (x1 - x0 + 1) * (y1 - y0 + 1), "loaded": got, "failures": failures}


def lonlat_to_mercator(lon: float, lat: float) -> Tuple[float, float]:
    return math.radians(lon) * R_EARTH, math.log(math.tan(math.pi / 4 + math.radians(lat) / 2)) * R_EARTH


# ---------------------------------------------------------------------------
# resolving a source id (project source or built-in public service) for the CLI / report
# ---------------------------------------------------------------------------
def builtin_source(ident: str) -> Optional[Dict[str, Any]]:
    """The built-in Esri / OSM services as an XYZ source: browsing and a handful of report tiles only
    (never cached on disk, never exported)."""
    from .webmap.basemaps import BUILTIN_SOURCES
    for s in BUILTIN_SOURCES:
        if s["id"] == ident:
            plain = re.sub(r"<[^>]+>", "", s["attribution"]).replace("&amp;", "&").strip()
            clean, _ = normalize_source({"id": ident, "type": "xyz", "label": s["label"], "attribution": plain, "url": s["url"],
                                         "maxZoom": s.get("maxNativeZoom", 19), "terms_url": s.get("terms_url", ""),
                                         "licence_note": s.get("licence_note", ""), "kind": s.get("kind", "imagery"),
                                         "allow_cache": False, "allow_offline_export": False}, allow_reserved=True)
            clean["builtin"] = True
            return clean
    return None


def project_sources(project: Mapping[str, Any]) -> List[Dict[str, Any]]:
    return [dict(s) for s in ((project.get("metadata") or {}).get("tile_sources") or []) if isinstance(s, Mapping)]


def resolve_source(project: Optional[Mapping[str, Any]], ident: str) -> Dict[str, Any]:
    """Source ``ident`` from the project's own sources, else a built-in public service."""
    for s in project_sources(project or {}):
        if s.get("id") == ident:
            return s
    b = builtin_source(ident)
    if b is not None:
        return b
    raise TileSourceError("invalid_config", f"工程里没有影像来源 {ident!r}（也不是内置的 satellite / road）")
