"""论文模式（D2）网页后端：在中性编辑器服务之上追加论文算例、离线底图与论文措辞。

工程状态、点线角编辑、计算、导出与 SQLite 持久化在 :mod:`ctrlnet.webmap.editor_service`
（中性，不含论文数据）；本模块的 :class:`ThesisService` 是其子类，只增加：

* 论文算例 1/2 的载入（``data/sample/thesis_example*.json``）；
* 论文离线 DEM 底图元数据（``thesis_basemap.*``）；
* 论文措辞（默认工程名、导出格式名、Qxx/Qyy 论文数值口径说明）与历史局部坐标注记。

``/thesis`` 页面与 ``/api/thesis/*`` 的响应保持不变。旧存档通过 ``thesis_projects`` JSON 表兼容读取。
共享工程桥接使用 :mod:`ctrlnet.store` 的原生 projects/scenarios/snapshots。
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, Mapping, Optional

from fastapi import APIRouter, HTTPException
from ..geodesy import gauss_forward
from fastapi.responses import FileResponse, JSONResponse

from .editor_core import (  # noqa: F401  (compat re-exports for older imports)
    DEFAULT_CENTRAL_MERIDIAN,
    DEFAULT_PROJECT_NAME,
    LEGACY_LOCAL_NOTE,
    ORIGIN_LAT,
    ORIGIN_LON,
    SCHEMA,
    EditorError,
    _empty_state as _core_empty_state,
    _public_state as _core_public_state,
    _now,
    _finite,
    _round,
    _plane_length_azimuth,
    _angle_at,
    _lonlat_from_local,
    _local_from_lonlat,
    _projection,
    _project_xy,
    _inverse_xy,
    _point_by_ref,
    _line_by_id,
    _angle_by_id,
    _ids,
    _reindex_names,
    _next_name,
    _touch,
    _ensure_geometry,
    _line_geometry,
    _angle_value,
    _refresh_derived,
    _grade_payload,
)
from .editor_service import (
    CALC_NOTE as _NEUTRAL_CALC_NOTE,  # noqa: F401
    EditorRepository,
    EditorService,
    _durable_edit,
    _calculate_impl,  # noqa: F401
    calculate_state as _calculate_state,
)
from .editor_web import create_editor_router

REPO_ROOT = Path(__file__).resolve().parents[3]
SAMPLE_DIR = REPO_ROOT / "data" / "sample"
STATIC_DIR = Path(__file__).resolve().parent / "static"
DEFAULT_DB = Path(os.environ.get("CTRLNET_THESIS_DB", str(SAMPLE_DIR / "thesis_web.sqlite")))

THESIS_Q_UNIT = "论文数值口径（cm²/″²；严格 mm² 值同时给出）"
THESIS_CALC_NOTE = (
    "Qxx/Qyy/M 显示论文截图数值口径；严格 mm² 口径见 qxx_mm2/qyy_mm2/mp_mm。"
    "边长相对中误差分母按论文图 5-7/5-12 反推为 S/0.01 m。"
)

# 兼容别名：旧代码与测试仍从本模块导入 ThesisError。
ThesisError = EditorError


def _empty_state(name: str = "未命名论文工程") -> Dict[str, Any]:
    """``/thesis`` 页面的空工程（仅默认名称带“论文”字样；不含任何点位或算例）。点位限差保持原 20 mm。"""
    return _core_empty_state(name, tolerance_mm=20.0)


def _basemap_payload() -> Dict[str, Any]:
    meta_path = SAMPLE_DIR / "thesis_basemap.json"
    png_path = SAMPLE_DIR / "thesis_basemap.png"
    if meta_path.exists():
        try:
            payload = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            payload = {}
    else:
        payload = {}
    payload.setdefault("bounds", [117.10, 34.15, 117.30, 34.25])
    payload["png_url"] = "/api/thesis/basemap.png"
    payload["png_exists"] = png_path.exists()
    payload["png_bytes"] = png_path.stat().st_size if png_path.exists() else 0
    return payload


def _public_state(state: Dict[str, Any]) -> Dict[str, Any]:
    payload = _core_public_state(state, local_note=LEGACY_LOCAL_NOTE)
    payload["basemap"] = _basemap_payload()
    if payload.get("network", {}).get("tolerance_mm") is None:
        payload["network"]["tolerance_mm"] = 20.0  # 论文模式始终带原 20 mm 限差
    return payload


def calculate_state(state: Mapping[str, Any]) -> Dict[str, Any]:
    return _calculate_state(state, q_unit=THESIS_Q_UNIT, note=THESIS_CALC_NOTE)


class ThesisRepository(EditorRepository):
    """论文工程 JSON 的 SQLite 存储（默认路径为论文示例库）。"""

    MISSING_LABEL = "论文工程"
    DEFAULT_PATH = DEFAULT_DB


class ThesisService(EditorService):
    """论文模式的进程内工程状态：中性编辑器服务 + 论文算例、离线底图与论文措辞。"""

    DEFAULT_NAME = "未命名论文工程"
    IMPORT_NAME = "导入论文坐标"
    COORD_FORMAT = "论文坐标转换文本"
    ANGLE_FORMAT = "论文角度拓扑文本（(测站,后视,前视)；已知点记 -1,-2…）"
    Q_UNIT = THESIS_Q_UNIT
    CALC_NOTE = THESIS_CALC_NOTE
    ENGINE = "legacy"  # 论文模式：旧核、旧口径不变
    DEFAULT_TOLERANCE_MM = 20.0  # 论文模式保持原 20 mm 点位限差
    REPOSITORY = ThesisRepository
    GRADE_OPTIONS = False  # 论文模式：只用表 3-1，不提供标准表 / 自定义等级 / 局部原点设置
    AUTO_ZONE = False

    def __init__(self, db_path: Optional[Path | str] = None, *, sample_dir: Optional[Path | str] = None) -> None:
        self.sample_dir = Path(sample_dir).resolve() if sample_dir else SAMPLE_DIR
        super().__init__(db_path)

    def public_state(self, state):
        return _public_state(state)

    @_durable_edit
    def load_example(self, key: str) -> Dict[str, Any]:
        name = str(key).strip().lower().replace("example", "").strip("_- ")
        if name not in ("1", "2"):
            raise ThesisError("算例只支持 1 或 2", status_code=404)
        path = self.sample_dir / f"thesis_example{name}.json"
        if not path.exists():
            raise ThesisError(f"找不到算例文件 {path.name}", status_code=404)
        data = json.loads(path.read_text(encoding="utf-8"))
        state = self._state_from_example(data, key=name)
        with self._lock:
            self.state = state
            return self.public_state(self.state)

    def _state_from_example(self, data: Mapping[str, Any], *, key: str) -> Dict[str, Any]:
        state = _empty_state(str(data.get("name") or f"论文算例 {key}"))
        state["description"] = str(data.get("description") or "")
        state["source"] = str(data.get("source") or "")
        points = list(data.get("points") or [])
        name_to_id: Dict[str, str] = {}
        for index, raw in enumerate(points, start=1):
            pid = f"p{index}"
            name = str(raw["name"])
            name_to_id[name] = pid
            lon = raw.get("lon")
            lat = raw.get("lat")
            x = raw.get("x")
            y = raw.get("y")
            if lon is None or lat is None:
                if x is None or y is None:
                    raise ThesisError(f"算例点 {name} 缺少坐标")
                lon, lat = _lonlat_from_local(float(x), float(y))
            if x is None or y is None:
                x, y = gauss_forward(
                    float(lat), float(lon), central_meridian=DEFAULT_CENTRAL_MERIDIAN
                )
            state["points"].append(
                {
                    "id": pid,
                    "name": name,
                    "lon": float(lon),
                    "lat": float(lat),
                    "x": float(x),
                    "y": float(y),
                    "fixed": bool(raw.get("fixed", name in data.get("known", []))),
                }
            )
        state["seq"]["point"] = len(points)

        for index, raw in enumerate(data.get("lines") or [], start=1):
            lid = f"l{index}"
            frm = name_to_id.get(str(raw["from"]))
            to = name_to_id.get(str(raw["to"]))
            if frm is None or to is None:
                raise ThesisError("算例线库引用了不存在的点")
            line = {
                "id": lid,
                "name": int(raw.get("number", index)),
                "from": frm,
                "to": to,
                "length": float(raw.get("length", 0.0)),
                "azimuth": float(raw.get("azimuth", 0.0)),
                "_keep_length": True,
                "_keep_azimuth": True,
            }
            if not line["length"]:
                length, azimuth = _line_geometry(state, line)
                line["length"], line["azimuth"] = length, azimuth
                line.pop("_keep_length", None)
                line.pop("_keep_azimuth", None)
            state["lines"].append(line)
        state["seq"]["line"] = len(state["lines"])

        for index, raw in enumerate(data.get("angles") or [], start=1):
            if len(raw) != 3:
                continue
            bids = [name_to_id.get(str(value)) for value in raw]
            if any(item is None for item in bids):
                raise ThesisError("算例角库引用了不存在的点")
            state["angles"].append(
                {
                    "id": f"a{index}",
                    "name": index,
                    "backsight": bids[0],
                    "station": bids[1],
                    "foresight": bids[2],
                }
            )
        state["seq"]["angle"] = len(state["angles"])

        network = state["network"]
        network["grade"] = str(data.get("grade") or "二级")
        network["observed_angles"] = [angle["id"] for angle in state["angles"]]
        selected = data.get("selected_edges")
        if selected:
            pair_to_id = {}
            for line in state["lines"]:
                key_pair = frozenset(
                    (
                        _point_by_ref(state, line["from"])["name"],
                        _point_by_ref(state, line["to"])["name"],
                    )
                )
                pair_to_id[key_pair] = line["id"]
            network["observed_edges"] = [
                pair_to_id[frozenset((str(pair[0]), str(pair[1])))]
                for pair in selected
                if frozenset((str(pair[0]), str(pair[1]))) in pair_to_id
            ]
        state["network"]["tolerance_mm"] = 20.0
        _ensure_geometry(state)
        _refresh_derived(state)
        return state


def create_thesis_router(service: ThesisService) -> APIRouter:
    router = create_editor_router(
        service,
        prefix="/api/thesis",
        page_route="/thesis",
        page_file="thesis.html",
        new_name="未命名论文工程",
        import_name="导入论文坐标",
    )

    @router.get("/api/thesis/basemap")
    def basemap_meta() -> JSONResponse:
        return JSONResponse(_basemap_payload())

    @router.get("/api/thesis/basemap.png")
    def basemap_png() -> FileResponse:
        path = service.sample_dir / "thesis_basemap.png"
        if not path.exists():
            raise HTTPException(status_code=404, detail="离线底图未生成")
        return FileResponse(
            path,
            media_type="image/png",
            headers={"Cache-Control": "public, max-age=3600"},
        )

    @router.get("/api/thesis/examples")
    def examples() -> JSONResponse:
        items = []
        for key in ("1", "2"):
            path = service.sample_dir / f"thesis_example{key}.json"
            if not path.exists():
                continue
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except ValueError:
                continue
            items.append(
                {
                    "key": key,
                    "name": data.get("name"),
                    "description": data.get("description"),
                    "n_points": len(data.get("points") or []),
                    "n_lines": len(data.get("lines") or []),
                    "n_angles": len(data.get("angles") or []),
                }
            )
        return JSONResponse({"examples": items})

    @router.post("/api/thesis/examples/{key}")
    def load_example(key: str) -> JSONResponse:
        try:
            return JSONResponse(service.load_example(key))
        except ThesisError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    return router


__all__ = [
    "DEFAULT_DB",
    "ThesisError",
    "ThesisRepository",
    "ThesisService",
    "calculate_state",
    "create_thesis_router",
]
