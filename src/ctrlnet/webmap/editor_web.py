"""中性编辑器的 FastAPI 路由：页面 + 点/线/角/网编辑、计算、导出、草稿持久化。

``create_editor_router`` 同时被 ``/editor``（本模块默认前缀 ``/api/editor``）和论文模式
（``/api/thesis``，由 :mod:`ctrlnet.webmap.thesis_web` 传入论文措辞并追加算例/底图路由）使用，
因此两处接口形状完全相同。本模块不依赖论文专用代码。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import APIRouter, Body, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse

from .editor_core import EditorError

STATIC_DIR = Path(__file__).resolve().parent / "static"


def create_editor_router(
    service,
    *,
    prefix: str = "/api/editor",
    page_route: Optional[str] = "/editor",
    page_file: str = "editor.html",
    new_name: Optional[str] = None,
    import_name: Optional[str] = None,
    neutral_options: bool = False,
) -> APIRouter:
    """``service`` 是 :class:`~ctrlnet.webmap.editor_service.EditorService`（或子类）；也可以是惰性代理。"""
    router = APIRouter()
    new_name = new_name if new_name is not None else "未命名工程"
    import_name = import_name if import_name is not None else "导入坐标"

    if page_route:
        @router.get(page_route, include_in_schema=False)
        def page() -> FileResponse:
            path = STATIC_DIR / page_file
            if not path.exists():
                raise HTTPException(status_code=500, detail=f"{page_file} 不存在")
            return FileResponse(path, media_type="text/html; charset=utf-8")

    @router.get(prefix + "/state")
    def state() -> JSONResponse:
        return JSONResponse(service.snapshot())

    @router.post(prefix + "/history/{direction}")
    def history(direction: str):
        if direction not in ("undo", "redo"):
            raise HTTPException(400, "无效历史操作")
        try:
            return service.restore_history(direction)
        except EditorError as exc:
            raise HTTPException(exc.status_code, str(exc)) from exc

    @router.post(prefix + "/import/coordinates")
    def import_coordinates(payload: Dict[str, Any] = Body(...)) -> JSONResponse:
        try:
            return JSONResponse(service.import_coordinates(str(payload.get("text") or ""), str(payload.get("name") or import_name)))
        except (EditorError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post(prefix + "/projection")
    def projection(payload: Dict[str, Any] = Body(...)):
        try:
            return service.set_projection(payload)
        except (EditorError, ValueError) as exc:
            raise HTTPException(400, str(exc)) from exc

    @router.post(prefix + "/import/json")
    def import_json(payload: Dict[str, Any] = Body(...)):
        try:
            return service.import_state(payload)
        except EditorError as exc:
            raise HTTPException(400, str(exc)) from exc

    @router.post(prefix + "/new")
    def new_project(payload: Optional[Dict[str, Any]] = Body(default=None)) -> JSONResponse:
        name = str((payload or {}).get("name") or new_name)
        return JSONResponse(service.reset(name))

    @router.post(prefix + "/points")
    def add_point(payload: Dict[str, Any] = Body(...)) -> JSONResponse:
        try:
            return JSONResponse(
                service.add_point(
                    payload.get("lon"), payload.get("lat"), bool(payload.get("fixed", False)), payload.get("snap_m", 0), payload.get("snap_geometry_m", 0)
                )
            )
        except EditorError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    @router.patch(prefix + "/points/{point_id}")
    def patch_point(point_id: str, payload: Dict[str, Any] = Body(...)) -> JSONResponse:
        try:
            if "lon" in payload or "lat" in payload:
                return JSONResponse(service.move_point(point_id, payload.get("lon"), payload.get("lat"), payload.get("snap_m", 0), payload.get("snap_geometry_m", 0)))
            return JSONResponse(
                service.set_point_fixed(point_id, bool(payload.get("fixed", False)))
            )
        except EditorError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    @router.delete(prefix + "/points/{point_id}")
    def delete_point(point_id: str) -> JSONResponse:
        try:
            return JSONResponse(service.delete_point(point_id))
        except EditorError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    @router.post(prefix + "/lines")
    def add_line(payload: Dict[str, Any] = Body(...)) -> JSONResponse:
        try:
            return JSONResponse(
                service.add_line(str(payload.get("from", "")), str(payload.get("to", "")))
            )
        except EditorError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    @router.delete(prefix + "/lines/{line_id}")
    def delete_line(line_id: str) -> JSONResponse:
        try:
            return JSONResponse(service.delete_line(line_id))
        except EditorError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    @router.post(prefix + "/angles")
    def add_angle(payload: Dict[str, Any] = Body(...)) -> JSONResponse:
        try:
            return JSONResponse(
                service.add_angle(
                    str(payload.get("backsight", payload.get("start", ""))),
                    str(payload.get("station", "")),
                    str(payload.get("foresight", payload.get("end", ""))),
                )
            )
        except EditorError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    @router.delete(prefix + "/angles/{angle_id}")
    def delete_angle(angle_id: str) -> JSONResponse:
        try:
            return JSONResponse(service.delete_angle(angle_id))
        except EditorError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    @router.post(prefix + "/network")
    def configure_network(payload: Dict[str, Any] = Body(...)) -> JSONResponse:
        try:
            return JSONResponse(service.configure_network(payload))
        except EditorError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    if neutral_options:  # 仅中性编辑器：局部原点设置（论文接口集合不变）
        @router.post(prefix + "/local-origin")
        def local_origin(payload: Dict[str, Any] = Body(...)) -> JSONResponse:
            try:
                return JSONResponse(service.set_local_origin(payload))
            except (EditorError, ValueError) as exc:
                raise HTTPException(status_code=getattr(exc, "status_code", 400), detail=str(exc)) from exc

    @router.post(prefix + "/calculate")
    def calculate() -> JSONResponse:
        try:
            return JSONResponse(service.calculate())
        except EditorError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    @router.get(prefix + "/export/coordinates")
    def export_coordinates() -> JSONResponse:
        try:
            return JSONResponse(service.export_coordinates())
        except EditorError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    @router.get(prefix + "/export/angles")
    def export_angles() -> JSONResponse:
        try:
            return JSONResponse(service.export_angles())
        except EditorError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    if not neutral_options:
        @router.get(prefix + "/projects")
        def projects() -> JSONResponse:
            return JSONResponse({"projects": service.repository.list()})
    else:  # 仅中性编辑器：多工程管理（搜索/排序/元数据、复制、重命名、归档/恢复/永久删除、最近打开）；论文接口集合不变
        def _fail(exc: Exception) -> HTTPException:
            return HTTPException(status_code=getattr(exc, "status_code", 400), detail=str(exc))

        @router.get(prefix + "/projects")
        def projects(q: Optional[str] = Query(None, max_length=200), sort: str = "updated",
                     order: Optional[str] = None, archived: bool = False) -> JSONResponse:
            try:
                return JSONResponse({"projects": service.repository.list_managed(q=q, sort=sort, order=order, archived=archived)},
                                    headers={"Cache-Control": "no-store"})
            except EditorError as exc:
                raise _fail(exc) from exc

        @router.get(prefix + "/projects/recent")
        def recent_projects(limit: int = Query(10, ge=1, le=20)) -> JSONResponse:
            return JSONResponse({"recent": service.repository.recent(limit)}, headers={"Cache-Control": "no-store"})

        @router.post(prefix + "/projects/rename")
        def rename_project(payload: Dict[str, Any] = Body(...)) -> JSONResponse:
            try:
                with service._lock:
                    rec = service.repository.rename(str(payload.get("name") or ""), payload.get("new_name"))
                    if service.state.get("name") == payload.get("name"):
                        service.state["name"] = rec["saved_name"]
                return JSONResponse({"ok": True, "project": rec, "projects": service.repository.list()})
            except EditorError as exc:
                raise _fail(exc) from exc

        @router.post(prefix + "/projects/copy")
        def copy_project(payload: Dict[str, Any] = Body(...)) -> JSONResponse:
            try:
                rec = service.repository.copy(str(payload.get("name") or ""), payload.get("new_name"))
                return JSONResponse({"ok": True, "project": rec, "projects": service.repository.list()}, status_code=201)
            except EditorError as exc:
                raise _fail(exc) from exc

        @router.post(prefix + "/projects/archive")
        def archive_project(payload: Dict[str, Any] = Body(...)) -> JSONResponse:
            try:
                out = service.repository.archive(str(payload.get("name") or ""), confirm=payload.get("confirm") is True)
                return JSONResponse({"ok": True, **out, "projects": service.repository.list()})
            except EditorError as exc:
                raise _fail(exc) from exc

        @router.post(prefix + "/projects/restore")
        def restore_project(payload: Dict[str, Any] = Body(...)) -> JSONResponse:
            try:
                out = service.repository.restore(str(payload.get("name") or ""))
                return JSONResponse({"ok": True, **out, "projects": service.repository.list()})
            except EditorError as exc:
                raise _fail(exc) from exc

        @router.post(prefix + "/projects/purge")
        def purge_project(payload: Dict[str, Any] = Body(...)) -> JSONResponse:
            try:
                out = service.repository.purge(str(payload.get("name") or ""), confirm_name=payload.get("confirm_name"))
                return JSONResponse({"ok": True, **out, "projects": service.repository.list()})
            except EditorError as exc:
                raise _fail(exc) from exc

    if neutral_options:  # 论文模式的路由与页面保持原样
        from .basemap_sources import EditorBackend, create_sources_router
        router.include_router(create_sources_router(EditorBackend(service), prefix=prefix + "/basemap"))

    @router.put(prefix + "/basemap")
    def save_basemap(payload: Dict[str, Any] = Body(...)) -> JSONResponse:
        try:
            return JSONResponse({"basemap_preference": service.set_basemap_preference(payload)})
        except EditorError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    @router.post(prefix + "/projects/save")
    def save_project(payload: Dict[str, Any] = Body(...)) -> JSONResponse:
        name = str(payload.get("name") or "")
        try:
            if neutral_options and service.repository.is_archived(name.strip()):
                raise EditorError("同名工程在归档里：先恢复它，或换一个名字", status_code=409)
            with service._lock:
                saved = service.save_named(name)
            return JSONResponse(
                {
                    "ok": True,
                    "name": saved["saved_name"],
                    "projects": service.repository.list(),
                    "state": service.public_state(service.state),
                }
            )
        except EditorError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    @router.post(prefix + "/projects/load")
    def load_project(payload: Dict[str, Any] = Body(...)) -> JSONResponse:
        name = str(payload.get("name") or "")
        try:
            state = service.repository.get(name)
            if neutral_options and service.repository.is_archived(name):
                raise EditorError("这个工程已归档：先恢复再读取", status_code=409)
            with service._lock:
                state.setdefault("seq", {"point": 0, "line": 0, "angle": 0})
                result = service.replace_draft(state)
            if neutral_options:
                service.repository.mark_opened(name)
            return JSONResponse(result)
        except EditorError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    return router


__all__ = ["create_editor_router", "STATIC_DIR"]
