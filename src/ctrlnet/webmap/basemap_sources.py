"""HTTP API for project tile sources (user XYZ / WMTS imagery), shared by the dashboard and the neutral editor.

Sources live in the project (``projects.metadata.tile_sources`` for a project file, ``tile_sources`` in the
editor draft).  They never contain a key value: the key stays in an environment variable or in server memory
(``PUT .../sources/{id}/key``) and the browser only ever sees ``/<prefix>/tile/{id}/{z}/{x}/{y}`` URLs, so the
upstream address and key do not reach the page, the project file, reports or exports.
"""
from __future__ import annotations

import logging
import re
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from fastapi import APIRouter, Body, HTTPException
from fastapi.responses import JSONResponse, Response

from .. import tilesource as ts

log = logging.getLogger("ctrlnet.basemap_sources")
NO_STORE = {"Cache-Control": "no-store"}


class SourceBackend:
    """Where a surface keeps its sources. ``load``/``save`` are the only required methods."""

    project_id = "default"
    export_dir: Optional[Path] = None

    def load(self) -> List[Dict[str, Any]]:  # pragma: no cover - interface
        raise NotImplementedError

    def save(self, sources: List[Dict[str, Any]]) -> None:  # pragma: no cover - interface
        raise NotImplementedError


def _fail(exc: ts.TileSourceError) -> HTTPException:
    return HTTPException(status_code=exc.http_status, detail=str(exc), headers={"X-Ctrlnet-Failure": exc.code})


def _reserved_ids() -> set:
    from .basemaps import load_custom_sources
    return {s["id"] for s in load_custom_sources()}


def create_sources_router(backend: SourceBackend, *, prefix: str) -> APIRouter:
    """``prefix`` is the URL prefix the router is served under (also used in the tile URLs it hands out)."""
    router = APIRouter()
    cache_holder: Dict[str, ts.TileCache] = {}

    def cache() -> ts.TileCache:
        if "c" not in cache_holder:
            cache_holder["c"] = ts.TileCache(ts.default_cache_path(backend.project_id))
        return cache_holder["c"]

    def get(sid: str) -> Dict[str, Any]:
        for s in backend.load():
            if s.get("id") == sid:
                return s
        raise HTTPException(404, "未知的底图来源")

    def entry(s: Dict[str, Any]) -> Dict[str, Any]:
        out = ts.public_entry(s, prefix)
        w = s.get("wmts")
        detail = f"WMTS · {w['layer']} · {w['tile_matrix_set']} · {str(w['mode']).upper()}" if w else "XYZ 模板"
        out.update({"probe_url": f"{prefix}/sources/{s['id']}/probe", "timeout_s": s.get("timeout_s"), "type_detail": detail,
                    "allow_report": bool(s.get("allow_report", True)), "allow_private_network": bool(s.get("allow_private_network"))})
        return out

    def store_source(raw: Dict[str, Any], secret: Optional[str], replace: bool) -> Dict[str, Any]:
        try:
            clean, literal = ts.normalize_source(raw)
        except ts.TileSourceError as exc:
            raise _fail(exc) from exc
        if clean["id"] in _reserved_ids():
            raise HTTPException(422, "id 与 CTRLNET_BASEMAP_SOURCES 中的来源重名")
        sources = backend.load()
        idx = next((i for i, s in enumerate(sources) if s["id"] == clean["id"]), None)
        if idx is None and len(sources) >= ts.MAX_SOURCES:
            raise HTTPException(422, f"每个工程最多 {ts.MAX_SOURCES} 个自定义来源")
        if idx is not None and not replace:
            raise HTTPException(409, "已有同名来源（replace=true 才会覆盖）")
        if idx is None:
            sources.append(clean)
        else:
            sources[idx] = clean
        backend.save(sources)
        value = secret or literal
        if value:
            ts.set_session_key(clean["id"], value)
        return clean

    @router.get(prefix + "/sources", summary="本工程的自定义影像来源（不含上游地址与密钥）")
    def list_sources() -> JSONResponse:
        sources = backend.load()
        return JSONResponse({"sources": [entry(s) for s in sources], "limit": ts.MAX_SOURCES, "tile_prefix": prefix,
                             "exportable": backend.export_dir is not None,
                             "hard_max_export_tiles": ts.HARD_MAX_EXPORT_TILES}, headers=NO_STORE)

    @router.post(prefix + "/sources", summary="添加/覆盖 XYZ 或 WMTS 来源")
    def add_source(payload: Dict[str, Any] = Body(...)) -> JSONResponse:
        raw = dict(payload)
        replace = bool(raw.pop("replace", False))
        secret = raw.pop("key_value", None)
        clean = store_source(raw, secret if isinstance(secret, str) and secret else None, replace)
        return JSONResponse({"source": entry(clean)}, headers=NO_STORE)

    @router.delete(prefix + "/sources/{sid}", summary="删除来源（同时忘掉内存里的密钥）")
    def delete_source(sid: str) -> JSONResponse:
        sources = backend.load()
        kept = [s for s in sources if s.get("id") != sid]
        if len(kept) == len(sources):
            raise HTTPException(404, "未知的底图来源")
        backend.save(kept)
        ts.set_session_key(sid, "")
        return JSONResponse({"ok": True, "removed": sid}, headers=NO_STORE)

    @router.put(prefix + "/sources/{sid}/key", summary="把密钥放进服务端内存（不落盘；空值清除）")
    def set_key(sid: str, payload: Dict[str, Any] = Body(...)) -> JSONResponse:
        src = get(sid)
        value = payload.get("key")
        if value is not None and not isinstance(value, str):
            raise HTTPException(422, "key 必须是字符串")
        if value and len(value) > 512:
            raise HTTPException(422, "key 过长")
        if value and not ts.needs_key(src):
            raise HTTPException(422, "这个来源没有声明密钥参数（key.param 或 URL 里的 {key}）")
        ts.set_session_key(sid, value or "")
        return JSONResponse({"id": sid, "key_state": ts.key_state(src)}, headers=NO_STORE)

    @router.post(prefix + "/wmts/capabilities", summary="读取 WMTS GetCapabilities：图层/样式/矩阵集/格式")
    def wmts_capabilities(payload: Dict[str, Any] = Body(...)) -> JSONResponse:
        try:
            caps = _fetch_caps(payload)
        except ts.TileSourceError as exc:
            raise _fail(exc) from exc
        return JSONResponse(ts.capabilities_summary(caps), headers=NO_STORE)

    @router.post(prefix + "/wmts/source", summary="按 GetCapabilities 中选定的图层/样式/矩阵集生成 WMTS 来源")
    def wmts_source(payload: Dict[str, Any] = Body(...)) -> JSONResponse:
        try:
            caps = _fetch_caps(payload)
            flags = {k: payload[k] for k in ("allow_cache", "allow_offline_export", "allow_report", "allow_private_network",
                                              "timeout_s", "terms_url", "licence_note", "max_age_s", "kind", "short_label", "minZoom", "maxZoom")
                     if k in payload}
            raw_key = payload.get("key") if isinstance(payload.get("key"), str) else None
            clean, secret = ts.source_from_capabilities(
                caps, layer=str(payload.get("layer") or ""), id=str(payload.get("id") or ""), label=str(payload.get("label") or ""),
                attribution=payload.get("attribution"), style=payload.get("style"), tile_matrix_set=payload.get("tile_matrix_set"),
                format=payload.get("format"), mode=payload.get("mode"), key_param=payload.get("key_param") or None,
                key_env=payload.get("key_env") or None, endpoint=payload.get("endpoint") or None, **flags)
        except ts.TileSourceError as exc:
            raise _fail(exc) from exc
        stored = store_source(clean, raw_key or secret, bool(payload.get("replace")))
        return JSONResponse({"source": entry(stored)}, headers=NO_STORE)

    def _fetch_caps(payload: Dict[str, Any]) -> Dict[str, Any]:
        url = payload.get("url")
        if not isinstance(url, str) or not url:
            raise ts.TileSourceError("invalid_config", "缺少 Capabilities 地址 url")
        value = payload.get("key") if isinstance(payload.get("key"), str) and payload.get("key") else None
        param = payload.get("key_param") or None
        if value and not param:
            raise ts.TileSourceError("invalid_config", "提供了密钥但没有 key_param（密钥参数名）")
        if not value and param and payload.get("key_env"):
            import os
            value = os.environ.get(str(payload["key_env"])) or None
        return ts.fetch_capabilities(url, key_param=param, key_value=value, allow_private=bool(payload.get("allow_private_network")),
                                     timeout=float(payload.get("timeout_s") or 15.0))

    @router.get(prefix + "/tile/{sid}/{z}/{x}/{y}", summary="经服务端取一块 256 px Web 墨卡托瓦片（上游地址/密钥不外泄）")
    def tile(sid: str, z: int, x: int, y: int) -> Response:
        src = get(sid)
        try:
            data, ctype = ts.fetch_tile_3857(src, z, x, y, cache() if src.get("allow_cache") else None)
        except ts.TileSourceError as exc:
            return JSONResponse({"detail": str(exc), "failure": exc.code}, status_code=exc.http_status,
                                headers={"X-Ctrlnet-Failure": exc.code, "Cache-Control": "no-store"})
        return Response(data, media_type=ctype, headers={"Cache-Control": "private, max-age=300"})

    @router.post(prefix + "/sources/{sid}/probe", summary="取一块试验瓦片并归因失败原因")
    def probe(sid: str, payload: Dict[str, Any] = Body(default_factory=dict)) -> JSONResponse:
        src = get(sid)
        try:
            lon, lat = float(payload.get("lon", 117.2)), float(payload.get("lat", 34.2))
            z = int(payload["z"]) if payload.get("z") is not None else None
        except (TypeError, ValueError) as exc:
            raise HTTPException(422, "lon / lat / z 必须是数字") from exc
        return JSONResponse(ts.probe(src, lon=lon, lat=lat, z=z, cache=cache() if src.get("allow_cache") else None), headers=NO_STORE)

    @router.post(prefix + "/sources/{sid}/export", summary="导出一小块离线 MBTiles（须来源已授权，硬上限 10000 块）")
    def export(sid: str, payload: Dict[str, Any] = Body(...)) -> JSONResponse:
        src = get(sid)
        if backend.export_dir is None:
            raise HTTPException(404, "此处不提供导出（请用仪表盘或 `ctrlnet basemap export-mbtiles`）")
        try:
            bounds = [float(v) for v in payload["bounds"]]
            zooms = sorted({int(v) for v in payload["zooms"]})
            max_tiles = int(payload.get("max_tiles", 500))
            if len(bounds) != 4 or not zooms:
                raise ValueError
        except (KeyError, TypeError, ValueError) as exc:
            raise HTTPException(422, "需要 bounds=[西,南,东,北] 与 zooms=[...]") from exc
        name = str(payload.get("name") or f"{sid}_z{zooms[0]}-{zooms[-1]}")
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,60}", name):
            raise HTTPException(422, "name 只能是字母/数字/-/_")
        out = Path(backend.export_dir) / (name + ".mbtiles")
        try:
            stats = ts.export_mbtiles(src, bounds, zooms, out, max_tiles=max_tiles, cache=cache() if src.get("allow_cache") else None)
        except ts.TileSourceError as exc:
            raise _fail(exc) from exc
        return JSONResponse({"ok": True, "name": name, **{k: v for k, v in stats.items() if k != "path"}}, headers=NO_STORE)

    @router.get(prefix + "/cache", summary="磁盘缓存统计（仅已授权缓存的来源会写入）")
    def cache_stats() -> JSONResponse:
        return JSONResponse(cache().stats() if ts.default_cache_path(backend.project_id).exists() else {"tiles": 0, "bytes": 0}, headers=NO_STORE)

    @router.delete(prefix + "/cache", summary="清空本工程的瓦片磁盘缓存")
    def cache_clear() -> JSONResponse:
        if not ts.default_cache_path(backend.project_id).exists():
            return JSONResponse({"cleared": 0}, headers=NO_STORE)
        return JSONResponse({"cleared": cache().clear()}, headers=NO_STORE)

    return router


class EditorBackend(SourceBackend):
    """Sources of the neutral editor's draft (saved with named projects and JSON export)."""
    project_id = "editor"
    export_dir = None

    def __init__(self, service) -> None:
        self.service = service

    def load(self) -> List[Dict[str, Any]]:
        return self.service.tile_sources()

    def save(self, sources: List[Dict[str, Any]]) -> None:
        self.service.set_tile_sources(sources)


class ProjectBackend(SourceBackend):
    """Sources of the project file the dashboard serves (``projects.metadata.tile_sources``)."""

    def __init__(self, store, tile_root: Callable[[], Path]) -> None:
        self.store, self._tile_root = store, tile_root

    @property
    def project_id(self) -> str:  # type: ignore[override]
        return f"{Path(self.store.project_path).stem}-{self.store.project.get('id') or 'p'}"

    @property
    def export_dir(self) -> Optional[Path]:  # type: ignore[override]
        return self._tile_root()

    def load(self) -> List[Dict[str, Any]]:
        return list((self.store.project.get("metadata") or {}).get("tile_sources") or [])

    def save(self, sources: List[Dict[str, Any]]) -> None:
        from ..store import update_project_metadata
        metadata = update_project_metadata(self.store.project_path, {"tile_sources": sources or None})
        with self.store._lock:
            self.store.project["metadata"] = metadata
