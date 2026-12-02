"""仪表盘的工程库接口 ``/api/library/*``（见 :mod:`ctrlnet.library`）。

只做目录/文件级的多工程管理；“打开”会让当前页面改用另一个工程文件（``ProjectStore.switch``），不改论文模式的任何接口。
"""
from __future__ import annotations

import sqlite3

from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import Body, FastAPI, HTTPException, Query
from fastapi.responses import JSONResponse

from ..library import SORT_KEYS, Library, LibraryError


def mount_library(app: FastAPI, store, library_root: Optional[Path | str] = None) -> Library:
    lib = Library(library_root)
    app.state.library = lib
    nocache = {"Cache-Control": "no-store"}

    def fail(exc: Exception) -> HTTPException:
        code = getattr(exc, "status_code", 400)
        return HTTPException(status_code=code, detail=str(exc))

    def _current() -> Path:
        return Path(store.project_path)

    def _listing(q, sort, order, archived) -> Dict[str, Any]:
        rows = lib.list(q=q, sort=sort, order=order, archived=archived, extra=[] if archived else [_current()])
        cur = str(_current())
        for r in rows:
            r["current"] = (r["path"] == cur)
        return {"root": str(lib.root), "sort_keys": list(SORT_KEYS), "current": cur, "projects": rows}

    @app.get("/api/library/projects", summary="工程库列表（搜索/排序/元数据）")
    def list_projects(q: Optional[str] = Query(None, max_length=200), sort: str = "updated",
                      order: Optional[str] = None, archived: bool = False) -> JSONResponse:
        try:
            return JSONResponse(_listing(q, sort, order, archived), headers=nocache)
        except LibraryError as exc:
            raise fail(exc) from exc

    @app.get("/api/library/recent", summary="最近打开的工程")
    def recent(limit: int = Query(10, ge=1, le=20)) -> JSONResponse:
        cur = str(_current())
        rows = lib.recent(limit)
        for r in rows:
            r["current"] = r["path"] == cur
        return JSONResponse({"recent": rows}, headers=nocache)

    @app.post("/api/library/projects", summary="新建空工程（可选立即打开）")
    def create(payload: Dict[str, Any] = Body(...)) -> JSONResponse:
        try:
            rec = lib.create(payload.get("name"), crs=payload.get("crs"), description=payload.get("description"))
            if payload.get("open"):
                lib.remember(_current())
                store.switch(rec["path"])
                lib.record_open(rec["path"])
        except LibraryError as exc:
            raise fail(exc) from exc
        return JSONResponse(rec, status_code=201, headers=nocache)

    @app.post("/api/library/projects/{key}/copy", summary="复制工程（在线备份，副本独立）")
    def copy(key: str, payload: Dict[str, Any] = Body(...)) -> JSONResponse:
        try:
            return JSONResponse(lib.copy(key, payload.get("name"), extra=[_current()]), status_code=201, headers=nocache)
        except LibraryError as exc:
            raise fail(exc) from exc

    @app.post("/api/library/projects/{key}/rename", summary="重命名工程（显示名；文件名和标识不变）")
    def rename(key: str, payload: Dict[str, Any] = Body(...)) -> JSONResponse:
        try:
            rec = lib.rename(key, payload.get("name"), extra=[_current()])
            if Path(rec["path"]) == _current():
                store.reload()
            return JSONResponse(rec, headers=nocache)
        except LibraryError as exc:
            raise fail(exc) from exc

    @app.post("/api/library/projects/{key}/archive", summary="归档工程（可恢复；需 confirm=true）")
    def archive(key: str, payload: Dict[str, Any] = Body(default={})) -> JSONResponse:
        try:
            return JSONResponse(lib.archive(key, confirm=(payload or {}).get("confirm") is True, in_use=[_current()]),
                                headers=nocache)
        except LibraryError as exc:
            raise fail(exc) from exc

    @app.post("/api/library/projects/{key}/restore", summary="从归档恢复工程")
    def restore(key: str) -> JSONResponse:
        try:
            return JSONResponse(lib.restore(key), headers=nocache)
        except LibraryError as exc:
            raise fail(exc) from exc

    @app.delete("/api/library/projects/{key}", summary="永久删除已归档的工程（逐字输入工程名确认）")
    def purge(key: str, confirm_name: Optional[str] = Query(None)) -> JSONResponse:
        try:
            return JSONResponse(lib.purge(key, confirm_name=confirm_name), headers=nocache)
        except LibraryError as exc:
            raise fail(exc) from exc

    @app.post("/api/library/projects/{key}/open", summary="让当前页面改用这个工程（记入最近打开）")
    def open_project(key: str) -> JSONResponse:
        try:
            path = lib.resolve(key, extra=[_current()])
            current_before = _current()
            try:
                store.switch(path)
            except (OSError, ValueError, KeyError, sqlite3.Error) as exc:
                raise HTTPException(status_code=422, detail=f"不能打开这个文件：{exc}") from exc
            lib.remember(current_before)
            lib.record_open(path)
            return JSONResponse({"opened": lib.get(key, extra=[_current()]), "project": store.project_path.name}, headers=nocache)
        except LibraryError as exc:
            raise fail(exc) from exc

    return lib
