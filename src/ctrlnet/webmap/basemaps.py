"""Basemap catalogue for the web map (online imagery / road map + optional user XYZ sources).

The server never fetches, proxies or caches remote tiles: it only tells the browser which
tile URL templates exist, with the attribution and licence notes that must be displayed.
Offline sources (local MBTiles, DEM) are listed separately by ``/api/tiles`` and the DEM
endpoints.  Extra XYZ sources (for example Tianditu with a personal key) can be supplied
through a JSON file referenced by ``CTRLNET_BASEMAP_SOURCES`` that lives outside the repo.
"""
from __future__ import annotations

import html
import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

ENV_SOURCES = "CTRLNET_BASEMAP_SOURCES"

# Attribution text as published by the service itself:
# https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer?f=json (copyrightText)
ESRI_IMAGERY_ATTRIBUTION = (
    'Powered by <a href="https://www.esri.com/">Esri</a> · '
    "Source: Esri, Vantor, Earthstar Geographics, and the GIS User Community"
)
OSM_ATTRIBUTION = '© <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'

BUILTIN_SOURCES: List[Dict[str, Any]] = [
    {
        "id": "satellite",
        "kind": "imagery",
        "label": "实景影像 · Esri World Imagery（在线）",
        "short_label": "实景影像",
        "url": "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
        "maxNativeZoom": 19,
        "attribution": ESRI_IMAGERY_ATTRIBUTION,
        "terms_url": "https://www.esri.com/en-us/legal/terms/full-master-agreement",
        "licence_note": "Esri World Imagery 按 Esri 使用条款在线浏览（商业/生产部署需自备 ArcGIS 许可）；不得批量下载或离线缓存，必须保留署名。",
    },
    {
        "id": "road",
        "kind": "road",
        "label": "道路地图 · OpenStreetMap（在线）",
        "short_label": "道路地图",
        "url": "https://tile.openstreetmap.org/{z}/{x}/{y}.png",
        "maxNativeZoom": 19,
        "attribution": OSM_ATTRIBUTION,
        "terms_url": "https://operations.osmfoundation.org/policies/tiles/",
        "licence_note": "OSM 数据 ODbL；tile.openstreetmap.org 仅限交互浏览，遵守 OSMF 瓦片使用政策，禁止批量抓取。",
    },
]

_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
_URL_RE = re.compile(r"^https://[A-Za-z0-9.-]+(:[0-9]{1,5})?/[^\s\"'<>]*$")
_RESERVED = {"offline", "warped-dem"} | {s["id"] for s in BUILTIN_SOURCES}


def _clean_custom(item: Any) -> Optional[Dict[str, Any]]:
    """Validate one user source; return None if it is unusable (never raise on bad config)."""
    if not isinstance(item, dict):
        return None
    sid, url, label = item.get("id"), item.get("url"), item.get("label")
    if not isinstance(sid, str) or not _ID_RE.match(sid) or sid in _RESERVED or sid.startswith("mbtiles"):
        return None
    # "{s}" (Leaflet subdomain placeholder) is the only template allowed in the host part.
    if not isinstance(url, str) or not _URL_RE.match(url.replace("{s}", "s", 1)):
        return None
    if not all(token in url for token in ("{z}", "{x}", "{y}")):
        return None
    if not isinstance(label, str) or not label.strip():
        return None
    attribution = item.get("attribution")
    if not isinstance(attribution, str) or not attribution.strip():
        return None  # attribution is mandatory for any third-party imagery
    kind = item.get("kind") if item.get("kind") in ("imagery", "road", "other") else "other"
    try:
        max_zoom = int(item.get("maxNativeZoom", 18))
    except (TypeError, ValueError):
        max_zoom = 18
    subdomains = item.get("subdomains")
    out: Dict[str, Any] = {
        "id": sid,
        "kind": kind,
        "label": label.strip()[:80],  # rendered as text (Option/textContent)
        "short_label": str(item.get("short_label") or label).strip()[:16],
        "url": url,
        "maxNativeZoom": max(0, min(max_zoom, 22)),
        # Leaflet renders attribution as HTML; user-supplied text is escaped to plain text.
        "attribution": html.escape(attribution.strip()[:300]),
        "terms_url": item.get("terms_url") if isinstance(item.get("terms_url"), str) and _URL_RE.match(item["terms_url"]) else "",
        "licence_note": str(item.get("licence_note") or "用户配置的在线瓦片；使用者自行确认许可。")[:200],
        "custom": True,
    }
    if isinstance(subdomains, str) and re.fullmatch(r"[A-Za-z0-9]{1,10}", subdomains):
        out["subdomains"] = subdomains
    return out


def load_custom_sources(path: Optional[str | Path] = None) -> List[Dict[str, Any]]:
    """Read extra XYZ sources from ``CTRLNET_BASEMAP_SOURCES`` (a JSON list or {"sources": [...]})."""
    path = path or os.environ.get(ENV_SOURCES)
    if not path:
        return []
    try:
        data = json.loads(Path(path).expanduser().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    items = data.get("sources") if isinstance(data, dict) else data
    if not isinstance(items, list):
        return []
    seen, out = set(), []
    for item in items[:20]:
        cleaned = _clean_custom(item)
        if cleaned and cleaned["id"] not in seen:
            seen.add(cleaned["id"])
            out.append(cleaned)
    return out


def basemap_catalog() -> Dict[str, Any]:
    sources = [dict(s) for s in BUILTIN_SOURCES] + load_custom_sources()
    return {
        "default": "offline",
        "map_crs": "EPSG:3857",
        "coordinate_system": "WGS84",
        "fallback_order": ["mbtiles", "offline"],
        "server_fetches_tiles": False,
        "sources": sources,
    }


_PREF_ID = re.compile(r"^(offline|warped-dem|mbtiles:[^/\\<>\"]{1,120}|[A-Za-z0-9][A-Za-z0-9_.-]{0,63})$")


def normalize_basemap_preference(raw: Any) -> Dict[str, Any]:
    """Validate a basemap preference stored in a project file.

    Keys: ``basemap`` (``offline``, ``warped-dem``, ``mbtiles:<name>`` or a catalogue id),
    ``demOpacity`` (0–100, percent) and ``demOverlay`` (bool, editor). Unknown keys are dropped.
    """
    if not isinstance(raw, Mapping):
        raise ValueError("底图偏好必须是对象")
    out: Dict[str, Any] = {}
    if raw.get("basemap") is not None:
        ident = str(raw["basemap"])
        if not _PREF_ID.match(ident):
            raise ValueError(f"底图 id 无效：{ident[:80]!r}")
        out["basemap"] = ident
    if raw.get("demOpacity") is not None:
        try:
            value = float(raw["demOpacity"])
        except (TypeError, ValueError) as exc:
            raise ValueError("demOpacity 必须是 0–100 的数") from exc
        if not (0.0 <= value <= 100.0):
            raise ValueError("demOpacity 必须是 0–100 的数")
        out["demOpacity"] = value
    if raw.get("demOverlay") is not None:
        if not isinstance(raw["demOverlay"], bool):
            raise ValueError("demOverlay 必须是布尔值")
        out["demOverlay"] = raw["demOverlay"]
    if not out:
        raise ValueError("底图偏好为空（basemap / demOpacity / demOverlay）")
    return out

