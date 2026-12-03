"""CTRLNET 本地离线网页地图（FastAPI）。

只读工程 + 离线 Leaflet 静态页。默认只由 :mod:`ctrlnet.webmap.__main__`
绑定 ``127.0.0.1:8765``；本模块本身不做公网暴露，也没有账号体系。
"""

from __future__ import annotations

import os
import re
import sqlite3
from math import isfinite
from pathlib import Path
from typing import Any, Dict, Optional

import numpy as np
from fastapi import Body, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from ..terrain import line_of_sight_height
from .state import NoDEMError, NoRegistrationDemoError, ProjectStore, UnsolvedScenarioError, default_project_path

STATIC_DIR = Path(__file__).resolve().parent / "static"


def _repeats_query(text: Optional[str]) -> Optional[Dict[str, Any]]:
    """The ``repeats`` query value as settings; a malformed value is a 422 (validation happens in the engine)."""
    from ..repeats import RepeatsError, settings_from_query
    try:
        return settings_from_query(text)
    except RepeatsError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _vce_params(reference: Optional[str], min_redundancy: Optional[float]) -> Optional[Dict[str, Any]]:
    """Query values of the variance-component options as the ``vce_params`` mapping (None when unset)."""
    out = {k: v for k, v in (("reference", reference), ("min_redundancy", min_redundancy)) if v is not None}
    return out or None


def _clean(value: Any, digits: int = 3) -> Optional[float]:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not isfinite(number):
        return None
    return round(number, digits)


def _clean_array(values: Any, digits: int = 3) -> list[Optional[float]]:
    return [_clean(v, digits) for v in np.asarray(values, dtype=float).ravel().tolist()]


def _point_lookup(store: ProjectStore, reference: str) -> Optional[dict]:
    ref = reference.strip()
    points = store.project.get("points", [])
    for point in points:
        if str(point.get("name")) == ref:
            return point
    upper = ref.upper()
    for point in points:
        if str(point.get("name")).upper() == upper:
            return point
    return None


def parse_endpoint(store: ProjectStore, reference: str) -> dict:
    """解析 ``P1`` 或 ``E,N`` 形式的端点。"""
    if not reference or not reference.strip():
        raise HTTPException(status_code=400, detail="端点不能为空")
    point = _point_lookup(store, reference)
    if point is not None:
        return {
            "label": str(point["name"]),
            "E": float(point["E"]),
            "N": float(point["N"]),
            "elevation_m": _clean(point.get("elevation_m")),
            "fixed": bool(point.get("fixed", False)),
            "source": "point",
        }

    text = reference.replace(";", ",").replace(" ", ",")
    parts = [part for part in text.split(",") if part != ""]
    if len(parts) == 2:
        try:
            E, N = float(parts[0]), float(parts[1])
        except ValueError:
            E = N = float("nan")
        if isfinite(E) and isfinite(N):
            return {
                "label": f"E={E:.0f},N={N:.0f}",
                "E": E,
                "N": N,
                "elevation_m": _clean(store.dem.elevation(E, N)) if store.has_dem else None,
                "fixed": False,
                "source": "coordinate",
            }
    if point is None and len(parts) != 2:
        raise HTTPException(
            status_code=404,
            detail=f"未知控制点 {reference!r}；可用点名或 'E,N' 坐标",
        )
    raise HTTPException(
        status_code=400,
        detail="端点格式应为点名（如 P1）或 'E,N'（如 415358.4,4421306.6）",
    )


def build_profile(store: ProjectStore, from_ref: str, to_ref: str) -> dict:
    start = parse_endpoint(store, from_ref)
    end = parse_endpoint(store, to_ref)
    if start["E"] == end["E"] and start["N"] == end["N"]:
        raise HTTPException(status_code=400, detail="剖面起点与终点重合")

    dem = store.dem
    analysis = store.project.get("analysis", {})
    inst_h = float(analysis.get("instrument_height_m", 1.5))
    target_h = float(analysis.get("target_height_m", 1.5))
    k = float(analysis.get("k", 0.13))
    radius = float(analysis.get("R_m", 6_371_000.0))
    clearance = float(analysis.get("clearance_threshold_m", 0.0))

    try:
        result = dem.intervisibility(
            (start["E"], start["N"]),
            (end["E"], end["N"]),
            inst_h=inst_h,
            target_h=target_h,
            k=k,
            R=radius,
            clearance=clearance,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    distance = result.profile.distance
    terrain = result.profile.elevation
    chord = result.h1 + (result.h2 - result.h1) * distance / result.distance
    obstruction = None
    if result.obstruction_position is not None:
        obstruction = {
            "E": _clean(result.obstruction_position[0]),
            "N": _clean(result.obstruction_position[1]),
            "elevation_m": _clean(result.min_terrain_elevation),
            "distance_m": _clean(result.min_distance),
        }

    return {
        "from": start,
        "to": end,
        "crs": store.project.get("dem", {}).get("crs", "EPSG:32650"),
        "distance_m": _clean(result.distance, 3),
        "status": result.status,
        "visible": bool(result.visible),
        "min_clearance_m": _clean(result.min_clearance, 3),
        "min_distance_m": _clean(result.min_distance, 3),
        "obstruction": obstruction,
        "nodata_count": int(result.nodata_count),
        "samples": int(result.profile.sample_count),
        "analysis": {
            "instrument_height_m": inst_h,
            "target_height_m": target_h,
            "k": k,
            "R_m": radius,
            "clearance_threshold_m": clearance,
        },
        "profile": {
            "distance_m": _clean_array(distance),
            "elevation_m": _clean_array(terrain),
            "los_m": _clean_array(result.line_height),
            "chord_m": _clean_array(chord),
            "clearance_m": _clean_array(result.clearance),
            "nodata": [bool(v) for v in result.profile.nodata.tolist()],
        },
    }


def create_app(
    project_path: Optional[Path | str] = None,
    *,
    thesis_db: Optional[Path | str] = None,
    tiles_dir: Optional[Path | str] = None,
    thesis: Optional[bool] = None,
    editor_db: Optional[Path | str] = None,
    library: Optional[Path | str] = None,
) -> FastAPI:
    """构建应用。

    ``thesis``：是否挂载 ``/thesis`` 论文模式（默认 True，可用环境变量 ``CTRLNET_THESIS=0`` 关闭）。
    关闭后主应用不加载任何论文专用模块、不创建论文 SQLite，``/api/features`` 报告 ``thesis=false``。

    中性编辑器 ``/editor``（API ``/api/editor/*``、共享工程 ``/api/editor/engineering/*``）始终可用，
    且不依赖论文服务；其 SQLite 由 ``editor_db``（或 ``CTRLNET_EDITOR_DB``）指定，首次使用时才创建。
    """
    if thesis is None:
        thesis = os.environ.get("CTRLNET_THESIS", "1").strip().lower() not in ("0", "false", "no", "off")
    store = ProjectStore(project_path)
    app = FastAPI(
        title="CTRLNET 本地网页地图",
        description="SQLite 工程方案切换、DEM 晕渲/等高线、控制点/观测线/误差椭圆、报告下载与影像配准演示",
        version="0.2.0",
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
    )
    @app.exception_handler(NoDEMError)
    async def _no_dem(_request, exc):  # terrain endpoints on a project without a DEM
        return JSONResponse({"detail": str(exc)}, status_code=409)

    @app.exception_handler(NoRegistrationDemoError)
    async def _no_registration(_request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=404)

    from ..tiles import MBTiles, render_native_overlay, raster_tile_format
    def _tile_root() -> Path:  # follows the project being served (library "open" switches it)
        return Path(tiles_dir).resolve() if tiles_dir else store.project_path.parent.resolve()

    def tile_path(name):
        tile_root = _tile_root()
        if not name or any(c not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-" for c in name):
            raise HTTPException(404, "未知瓦片资源")
        path = (tile_root / (name + ".mbtiles")).resolve()
        if path.parent != tile_root or not path.is_file():
            raise HTTPException(404, "未知瓦片资源")
        return path

    @app.get("/api/basemaps")
    def basemaps():
        # No server-side network calls, proxy, credentials or tile prefetch.
        from .basemaps import basemap_catalog
        return basemap_catalog()

    from .basemap_sources import ProjectBackend, create_sources_router
    app.include_router(create_sources_router(ProjectBackend(store, _tile_root), prefix="/api/project/basemap"))

    @app.get("/api/tiles")
    def tile_resources():
        resources = []
        for path in sorted(_tile_root().glob("*.mbtiles")):
            try:
                tile_path(path.stem)
                with MBTiles(path, readonly=True) as db:
                    resources.append({"name": path.stem, "metadata": db.metadata})
            except (HTTPException, OSError, sqlite3.Error):
                continue
        west, south, east, north = store.native_bounds()
        return {"resources": resources, "bounds": [[south, west], [north, east]]}

    @app.get("/tiles/{name}/{z}/{x}/{y}.png")
    def tile_png(name: str, z: int, x: int, y: int):
        path = tile_path(name)
        try:
            with MBTiles(path, readonly=True) as db:
                data = db.get_tile(z, x, y)
        except ValueError:
            raise HTTPException(404, "非法瓦片坐标")
        if data is None:
            raise HTTPException(404, "瓦片不存在")
        try:
            tile_format = raster_tile_format(data)
        except (ValueError, OSError):
            raise HTTPException(422, "不支持或损坏的栅格瓦片（需要 PNG/JPEG）")
        return Response(data, media_type="image/jpeg" if tile_format == "jpg" else "image/png")

    @app.get("/api/tiles/{name}/overlay.png")
    def tile_overlay(name: str):
        path = tile_path(name)
        data = render_native_overlay(path, store.native_bounds(), store.project.get("crs") or "EPSG:32650")
        return Response(data, media_type="image/png")

    app.state.store = store
    app.state.thesis = None
    app.state.features = {
        "thesis": bool(thesis),
        "editor": True,
        "editor_url": "/editor",
        "engineering_base": "/api/engineering" if thesis else "/api/editor/engineering",
    }

    @app.get("/api/features")
    def features():
        return dict(app.state.features)

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html", media_type="text/html; charset=utf-8")

    @app.get("/dashboard", include_in_schema=False)
    def dashboard() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html", media_type="text/html; charset=utf-8")

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon() -> Response:
        return Response(status_code=204)

    def _scenario_or_404(scenario: Optional[str]) -> str:
        try:
            return store.resolve_scenario_id(scenario)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/health", summary="健康检查")
    def health() -> dict:
        return {
            "status": "ok",
            "project": store.project_path.name,
            "n_scenarios": len(store.scenario_records()),
            "selected_scenario": store.default_scenario_id(),
        }

    def _confidence_or_422(value: Optional[str]) -> Optional[float]:
        if value is None or str(value).strip() == "":
            return None
        from ..ellipses import parse_confidence
        try:
            return parse_confidence(value)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.get("/api/scenarios", summary="方案列表")
    def scenarios() -> JSONResponse:
        return JSONResponse(
            {
                "project_id": store.project.get("id"),
                "default_scenario": store.default_scenario_id(),
                "scenarios": store.scenario_records(),
            }
        )

    @app.get("/api/scenario/{scenario_id}", summary="方案详情（点/观测/椭圆/统计）")
    def scenario(scenario_id: str, confidence: Optional[str] = Query(None, max_length=8, description="设计误差椭圆置信水平：90 / 95 / 99，默认方案设定或 95")) -> JSONResponse:
        sid = _scenario_or_404(scenario_id)
        conf = _confidence_or_422(confidence)
        try:
            return JSONResponse(store.scenario_payload(sid, conf))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @app.get("/api/project", summary="工程详情（可指定方案）")
    def project(scenario: Optional[str] = Query(None, description="方案 id 或名称"),
                confidence: Optional[str] = Query(None, max_length=8, description="设计误差椭圆置信水平：90 / 95 / 99，默认方案设定或 95")) -> JSONResponse:
        sid = _scenario_or_404(scenario)
        conf = _confidence_or_422(confidence)
        try:
            return JSONResponse(store.project_payload(sid, conf))
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @app.get("/api/layers", summary="图层清单与 GeoJSON（可指定方案）")
    def layers(scenario: Optional[str] = Query(None, description="方案 id 或名称"), terrain: bool = True,
               confidence: Optional[str] = Query(None, max_length=8, description="设计误差椭圆置信水平：90 / 95 / 99，默认方案设定或 95")) -> JSONResponse:
        sid = _scenario_or_404(scenario)
        conf = _confidence_or_422(confidence)
        try:
            payload = store.layers(sid, include_contours=terrain, confidence=conf)
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        return JSONResponse(payload)

    from threading import Lock
    from .warp import warp_png
    warp_cache = {}
    warp_lock = Lock()

    def warped(kind):
        with warp_lock:
            hit = kind in warp_cache
            if not hit:
                if kind == "hillshade":
                    content, bounds = store.hillshade_png(), store.dem.bounds
                    source_crs = store.dem.crs or store.project.get("crs", "EPSG:32650")
                elif kind == "scan":
                    demo = store.registration_demo
                    b = demo["overlay_bounds"]
                    bounds = (b[0][1], b[0][0], b[1][1], b[1][0])
                    content = store.registration_overlay_png()
                    source_crs = demo.get("crs") or store.project.get("crs", "EPSG:32650")
                else:
                    raise HTTPException(404, "未知栅格")
                warp_cache[kind] = warp_png(content, bounds, source_crs)
            return warp_cache[kind], hit

    @app.get("/api/warp/{kind}.png")
    def warped_image(kind: str):
        (content, _), hit = warped(kind)
        return Response(content, media_type="image/png", headers={"X-Warp-Cache": "HIT" if hit else "MISS"})

    @app.get("/api/profile/geographic")
    def geographic_profile(start: str, end: str):
        from ..tmcrs import tm_forward, tm_params
        refs = []
        try:
            p = tm_params(store.project.get("crs") or "EPSG:32650")
            if p is None:
                raise ValueError(f"工程 CRS {store.project.get('crs')!r} 不是支持的横轴墨卡托投影，无法把经纬度转到平面")
            for text in (start, end):
                lon, lat = map(float, text.split(","))
                if not isfinite(lon) or not isfinite(lat) or not -180 <= lon <= 180 or not -85 < lat < 85:
                    raise ValueError("无效经纬度")
                x, y = tm_forward(lat, lon, p)
                refs.append(f"{x},{y}")
        except (ValueError, TypeError) as exc:
            raise HTTPException(400, "剖面坐标须为有效 lon,lat" if "无效" in str(exc) or "lon,lat" in str(exc) else str(exc)) from exc
        return build_profile(store, *refs)

    @app.get("/api/layers/geographic")
    def geographic_layers(scenario: Optional[str] = None, confidence: Optional[str] = None):
        """工程平面坐标转经纬度（任意 tm_params 支持的 CRS，含自定义 TM）；复用 Krüger 正反算，不依赖 pyproj。"""
        import copy
        from ..tmcrs import tm_inverse, tm_params
        crs = str(store.project.get("crs") or "EPSG:32650")
        try:
            p = tm_params(crs)
            if p is None:
                raise ValueError(f"工程 CRS {crs} 不是支持的横轴墨卡托投影，无法转到经纬度显示")
            payload = copy.deepcopy(store.layers(_scenario_or_404(scenario), include_contours=True,
                                                 confidence=_confidence_or_422(confidence)))
            def convert(coords):
                if isinstance(coords[0], (int, float)):
                    lat, lon = tm_inverse(float(coords[0]), float(coords[1]), p)
                    return [lon, lat]
                return [convert(c) for c in coords]
            for layer in payload["layers"]:
                if layer["kind"] == "geojson":
                    for feature in layer["geojson"]["features"]:
                        feature["geometry"]["coordinates"] = convert(feature["geometry"]["coordinates"])
            payload["warps"] = []
            kinds = (["hillshade"] if store.has_dem else []) + (["scan"] if store.registration_demo_path.exists() else [])
            for kind in kinds:
                (_, bounds), hit = warped(kind)
                payload["warps"].append({"id": kind, "bounds": bounds, "url": f"/api/warp/{kind}.png", "cache": "HIT" if hit else "MISS"})
            payload["crs"] = "WGS84 / EPSG:3857"
            return payload
        except (ValueError, TypeError) as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.get("/api/scenarios/compare")
    def compare_versions(base: str, candidate: str):
        from ..compare import compare
        from ..reportgen import _snapshot_network
        bid, cid = _scenario_or_404(base), _scenario_or_404(candidate)
        bs, bn = _snapshot_network(store.project_path, bid, {})
        cs, cn = _snapshot_network(store.project_path, cid, {})
        result = compare(bn, cn, base_name=store.scenario(bid)["name"], candidate_name=store.scenario(cid)["name"])
        return {"base": bid, "candidate": cid, "base_hash": bs["input_hash"],
                "candidate_hash": cs["input_hash"], "summary": result.to_text()}

    from .viewport import ViewportTerrain
    from threading import Lock
    viewport = None
    viewport_lock = Lock()

    @app.get("/api/terrain/{kind}")
    def terrain_view(kind: str, request: Request, bbox: str, zoom: float):
        nonlocal viewport
        if kind not in ("contours", "hillshade"):
            raise HTTPException(404, "Unknown terrain layer")
        with viewport_lock:
            if viewport is None:
                viewport = ViewportTerrain(store.dem)
        try:
            body, etag, hit = viewport.render(bbox, zoom, kind)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        headers = {"ETag": etag, "Cache-Control": "private, max-age=0, must-revalidate",
                   "X-Terrain-Cache": "hit" if hit else "miss"}
        if request.headers.get("if-none-match") == etag:
            return Response(status_code=304, headers=headers)
        return Response(body, media_type="application/json" if kind == "contours" else "image/png", headers=headers)

    @app.get(
        "/api/overlay/hillshade.png",
        summary="DEM 晕渲 + 分层设色 PNG",
        response_class=Response,
    )
    def hillshade_png() -> Response:
        return Response(
            content=store.hillshade_png(),
            media_type="image/png",
            headers={"Cache-Control": "public, max-age=3600"},
        )

    @app.get("/api/profile", summary="DEM 剖面与通视")
    def profile(
        from_: str = Query(..., alias="from", description="起点点名或 E,N"),
        to_: str = Query(..., alias="to", description="终点点名或 E,N"),
    ) -> JSONResponse:
        return JSONResponse(build_profile(store, from_, to_))

    @app.get("/api/report", summary="下载设计报告（HTML/Markdown/DOCX/PDF）")
    def report(
        scenario: Optional[str] = Query(None, description="方案 id 或名称"),
        max_remove: Optional[int] = Query(None, ge=0, description="实测节数据探测剔除上限；0 只标记"),
        global_alpha: float = Query(0.05, gt=2**-53, lt=0.5, description="实测节整体 χ² 检验显著性（独立于粗差探测）"),
        format: str = Query("html", description="html、md、docx 或 pdf（pdf 需要 Chrome/Chromium）"),
        measured_model: str = Query("separate", pattern="^(separate|hybrid)$", description="实测平差节的模型"),
        measured_zeta: str = Query("none", pattern="^(none|given|constant|plane|grid|grid_offset)$", description="联合平差高程异常模型"),
        leveling_datum: Optional[str] = Query(None, max_length=40, description="水准基准：auto / fixed / weighted / free / quasi"),
        quasi_stable: Optional[str] = Query(None, max_length=200, description="拟稳点名，逗号分隔，如 A,B"),
        vce: str = Query("none", pattern="^(none|helmert|forstner)$", description="方差分量估计（仅联合平差）：helmert 严密公式 / forstner 迭代式"),
        vce_reference: Optional[str] = Query(None, pattern="^(distance|angle|leveling|gnss3d)$", description="方差分量基准组（因子固定为 1）"),
        vce_min_redundancy: Optional[float] = Query(None, ge=0.0, le=1e6, description="组多余度小于此值则不估计（默认 2）"),
        tolerance: Optional[str] = Query(None, max_length=40, description="误差椭圆节的相对精度限差，如 20mm+50ppm"),
        confidence: Optional[str] = Query(None, max_length=8, description="误差椭圆置信水平：90 / 95 / 99（或 0.9 / 0.95 / 0.99），默认 95"),
        closure_grade: str = Query("3", max_length=12, description="闭合差检核节的水准等级 2 / 3 / 4 或系数 k"),
        gnss_a: float = Query(10.0, ge=0.0, le=1000.0, description="闭合差检核节的 GNSS 标称固定误差 a（mm）"),
        gnss_b: float = Query(5.0, ge=0.0, le=1000.0, description="闭合差检核节的 GNSS 标称比例误差 b（ppm）"),
        gnss_rule: str = Query("gb18314", pattern="^(gb18314|gb50026)$", description="异步环限差：gb18314 = 3√n·σ，gb50026 = 2√n·σ"),
        terrain: str = Query("plain", pattern="^(plain|mountain)$", description="水准地形：mountain = 山区限差（默认 GB/T 12898 三 / 四等 ±15√L / ±25√L）"),
        leveling_standard: str = Query("gb12898", pattern="^(gb12898|gb50026-2020)$",
                                       description="水准限差规范：gb12898 默认；gb50026-2020 用已核对的表 4.2.1 山地 4√n/6√n"),
        ring_sides: str = Query("off", pattern="^(off|gb50026-2020)$",
                                description="GNSS 闭合环 / 附合路线边数不宜多于 6 条（GB 50026-2020 §3.2.4(4)），只作提醒"),
        traverse_check: bool = Query(False, description="按 GB 50026-2020 表 3.3.1 检核工程元数据 traverses 里的导线（产品模式）"),
        edm_check: bool = Query(False, description="按 GB 50026-2020 表 3.3.16、4.3.2、4.3.3 检核工程元数据 edm_checks 里的测距 / 三角高程（产品模式）"),
        auto_pair: bool = Query(False, description="从方案已有观测自动配对导线 / 测距往返 / 三角高程对向观测取数（手填定义优先；配对规则见结果 pairing）"),
        gnss_grade: Optional[str] = Query(None, max_length=8, description="GNSS 级别 B/C/D/E，表 3 边数上限与表 2 平均边长"),
        edition: str = Query("2024", pattern="^(2009|2024)$", description="GB/T 18314 版本，默认 2024"),
        max_async_n: Optional[int] = Query(None, ge=3, le=1000, description="自定义边数上限，覆盖表 3"),
        mean_length_km: Optional[float] = Query(None, gt=0, le=1e6, description="自定义平均边长上限 km，覆盖表 2"),
        min_indep_per_point: Optional[int] = Query(None, ge=1, le=20, description="每点独立基线下限（默认只列出；非 GB/T 18314 条文）"),
        min_indep_ratio: Optional[float] = Query(None, ge=0, le=20, description="独立基线/必要基线倍数，默认 1.5（GB 50026，不宜）；0 不检核"),
        min_sessions: Optional[float] = Query(None, ge=0, le=100, description="每点观测时段数下限（默认 2009 表 5；2024 表 5 未核对）"),
        min_session_hours: Optional[float] = Query(None, ge=0, le=1000, description="时段长度下限（小时，默认 2009 表 5）"),
        reliability_alpha: Optional[float] = Query(None, description="实测可靠性 α0（双侧，默认 0.001，Baarda 1968）"),
        reliability_power: Optional[float] = Query(None, description="实测可靠性检验功效（默认 0.80，Baarda 1968）"),
        joint_snooping: str = Query("none", pattern="^(none|chi2|f)$",
                                    description="实测节的 GNSS 三维基线用整条基线联合探测（仅分网平差，默认关）"),
        repeats: Optional[str] = Query(None, max_length=4000,
                                       description="实测节的往返 / 对向 / 重复观测处理：individual | mean 或 JSON 设置（默认不处理）"),
        basemap: Optional[str] = Query(None, max_length=40, pattern="^[A-Za-z0-9][A-Za-z0-9_-]*$",
                                       description="报告影像底图：工程里的 XYZ/WMTS 来源 id，或内置 satellite / road（少量瓦片，带版权署名，不缓存、不含密钥）"),
    ) -> Response:
        sid = _scenario_or_404(scenario)
        try:
            content, media, filename = store.report_content(sid, format, measured_model, measured_zeta, tolerance,
                                                            confidence, {"grade": closure_grade, "a_mm": gnss_a,
                                                                         "b_ppm": gnss_b, "gnss_rule": gnss_rule,
                                                                         "terrain": terrain, "leveling_standard": leveling_standard,
                                                                         "ring_sides": ring_sides, "traverse_check": traverse_check, "edm_check": edm_check, "auto_pair": auto_pair, "gnss_grade": gnss_grade,
                                                                         "edition": edition, "max_async_n": max_async_n,
                                                                         "mean_length_km": mean_length_km,
                                                                         "min_indep_per_point": min_indep_per_point,
                                                                         "min_indep_ratio": min_indep_ratio,
                                                                         "min_sessions": min_sessions,
                                                                         "min_session_hours": min_session_hours},
                                                            leveling_datum, quasi_stable, vce,
                                                            _vce_params(vce_reference, vce_min_redundancy),
                                                            reliability_alpha, reliability_power,
                                                            None if joint_snooping == "none" else joint_snooping,
                                                            _repeats_query(repeats), max_remove=max_remove, basemap=basemap, global_alpha=global_alpha)
        except UnsolvedScenarioError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"报告生成失败：{exc}") from exc
        return Response(
            content=content,
            media_type=media,
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                "Cache-Control": "no-store",
            },
        )

    @app.get("/api/design/hybrid", summary="联合设计精度：平面 + 水准 + GNSS 三维同一法方程的先验 σ、r_i、MDB")
    def design_hybrid_api(
        scenario: Optional[str] = Query(None, description="方案 id 或名称"),
        zeta: str = Query("none", pattern="^(none|given|constant|plane|grid|grid_offset)$", description="高程异常模型"),
        format: str = Query("json", pattern="^(json|md)$"),
    ) -> Response:
        from ..hybrid import hybrid_design_markdown
        from ..measured import MeasuredDataError, run_hybrid_design
        sid = _scenario_or_404(scenario)
        try:
            result = run_hybrid_design(store.project_path, sid, zeta=zeta)
        except MeasuredDataError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if format == "md":
            text = "\n".join(["# 联合设计精度（平面 + 水准 + GNSS 三维）", ""] + hybrid_design_markdown(result)) + "\n"
            return Response(text, media_type="text/markdown; charset=utf-8", headers={"Cache-Control": "no-store"})
        return JSONResponse(result, headers={"Cache-Control": "no-store"})

    @app.get("/api/design/ellipses", summary="先验（设计）误差椭圆：σ0 = 1、χ² 置信系数，平面 / GNSS / 联合设计，可按限差检核")
    def design_ellipses_api(
        scenario: Optional[str] = Query(None, description="方案 id 或名称"),
        model: str = Query("separate", pattern="^(separate|hybrid)$", description="separate（各网型设计）| hybrid（联合设计）"),
        zeta: str = Query("none", pattern="^(none|given|constant|plane|grid|grid_offset)$", description="联合设计高程异常模型"),
        format: str = Query("json", pattern="^(json|ellipse-csv|geojson|dxf)$"),
        tolerance: Optional[str] = Query(None, max_length=40, description="相对精度限差，如 20mm+50ppm（先验置信长半轴 ≤ c + ppm·D）"),
        confidence: Optional[str] = Query(None, max_length=8, description="误差椭圆置信水平：90 / 95 / 99（或 0.9 / 0.95 / 0.99），默认 95"),
    ) -> Response:
        from ..ellipse_report import design_ellipses
        from ..ellipses import parse_confidence, parse_tolerance
        from ..measured import MeasuredDataError
        from ..exceptions import AdjustmentError
        sid = _scenario_or_404(scenario)
        try:
            parse_tolerance(tolerance)
            parse_confidence(confidence)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        try:
            out = design_ellipses(store.project_path, sid, model=model, zeta=zeta, tolerance=tolerance,
                                  confidence=parse_confidence(confidence))
        except (MeasuredDataError, AdjustmentError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if format != "json":
            from ..fieldio import export_design_ellipses
            from ..store import snapshot
            content, media, suffix = export_design_ellipses(out, snapshot(store.project_path, sid)["payload"], format,
                                                            crs=store.project.get("crs"))
            safe = re.sub(r"[^A-Za-z0-9_.-]", "_", sid)
            return Response(content, media_type=media, headers={
                "Content-Disposition": 'attachment; filename="design_ellipses_%s.%s"' % (safe, suffix),
                "Cache-Control": "no-store"})
        return JSONResponse(out, headers={"Cache-Control": "no-store"})

    @app.get("/api/repeats", summary="往返 / 对向 / 重复观测：配对识别、较差统计、超限标记（只统计，不改动观测）")
    def repeats_api(
        scenario: Optional[str] = Query(None, description="方案 id 或名称"),
        repeats: Optional[str] = Query(None, max_length=4000,
                                       description="设置：JSON（families、tolerance、trig…）；省略 = 距离 + 水准、不判定限差"),
    ) -> JSONResponse:
        from ..repeats import RepeatsError, identify, load_context, normalize_settings
        from ..store import snapshot
        sid = _scenario_or_404(scenario)
        raw = _repeats_query(repeats) or {}
        raw.setdefault("mode", "individual")
        try:
            settings = normalize_settings(raw)
            ctx = load_context(store.project_path, sid) if "trig" in settings["families"] else None
            report = identify(snapshot(store.project_path, sid)["payload"], settings, context=ctx)
        except RepeatsError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return JSONResponse(report, headers={"Cache-Control": "no-store"})

    @app.get("/api/adjust/measured", summary="实测平差：最小二乘 + χ² 整体检验 + 数据探测（可选稳健估计）")
    def adjust_measured(
        scenario: Optional[str] = Query(None, description="方案 id 或名称"),
        test: str = Query("w", pattern="^(w|tau)$", description="w（Baarda）或 tau（Pope）"),
        robust: str = Query("none", pattern="^(none|huber|igg3)$"),
        robust_k0: Optional[float] = Query(None, gt=0.0, le=20.0, description="IGG-III k0（默认 1.5）"),
        robust_k1: Optional[float] = Query(None, gt=0.0, le=50.0, description="IGG-III k1（默认 3.0）"),
        robust_c: Optional[float] = Query(None, gt=0.0, le=20.0, description="Huber c（默认 1.345）"),
        robust_scale: Optional[str] = Query(None, pattern="^(prior|mad)$", description="稳健尺度：prior | mad"),
        robust_engine: Optional[str] = Query(None, pattern="^(irls|legacy)$", description="平面网稳健引擎：irls（默认）或 legacy"),
        max_remove: Optional[int] = Query(None, ge=0, description="每个分网的数据探测剔除上限；0 只标记不自动剔除；省略用引擎默认。稳健估计独立降权/淘汰。"),
        alpha: float = Query(0.001, gt=0.0, lt=0.5, description="数据探测显著性"),
        global_alpha: float = Query(0.05, gt=0.0, lt=0.5, description="整体 χ² 检验显著性（独立于 alpha；须大于 1.11e-16）"),
        reliability_alpha: Optional[float] = Query(None, description="实测可靠性 α0（双侧，默认 0.001，Baarda 1968）"),
        reliability_power: Optional[float] = Query(None, description="实测可靠性检验功效（默认 0.80，Baarda 1968）"),
        joint_snooping: str = Query("none", pattern="^(none|chi2|f)$",
                                    description="整条基线联合探测（仅分网、仅 GNSS 三维，默认关）：chi2（T_q，σ0 已知）| f（Studentized F，σ0 未知，Kok 1984）"),
        repeats: Optional[str] = Query(None, max_length=4000,
                                       description="往返 / 对向 / 重复观测处理：individual（逐条入平差）| mean（取均值后入平差）或 JSON 设置（观测族、相关系数、限差、三角高程精度）；默认不处理"),
        format: str = Query("json", pattern="^(json|md|csv|obs-csv|ellipse-csv|geojson|dxf)$"),
        model: str = Query("separate", pattern="^(separate|hybrid)$",
                           description="separate（各网型分别平差）| hybrid（平面+水准+GNSS 三维联合）"),
        zeta: str = Query("none", pattern="^(none|given|constant|plane|grid|grid_offset)$", description="联合平差的高程异常模型"),
        leveling_datum: Optional[str] = Query(None, max_length=40, description="水准基准：auto / fixed / weighted / free / quasi"),
        quasi_stable: Optional[str] = Query(None, max_length=200, description="拟稳点名，逗号分隔"),
        vce: str = Query("none", pattern="^(none|helmert|forstner)$", description="方差分量估计（仅联合平差）：helmert 严密公式 / forstner 迭代式"),
        vce_reference: Optional[str] = Query(None, pattern="^(distance|angle|leveling|gnss3d)$", description="方差分量基准组（因子固定为 1）"),
        vce_min_redundancy: Optional[float] = Query(None, ge=0.0, le=1e6, description="组多余度小于此值则不估计（默认 2）"),
        tolerance: Optional[str] = Query(None, max_length=40,
                                         description="相对误差椭圆限差，如 20mm+50ppm（置信长半轴 ≤ c + ppm·D）"),
        confidence: Optional[str] = Query(None, max_length=8, description="误差椭圆置信水平：90 / 95 / 99（或 0.9 / 0.95 / 0.99），默认 95；验后按 F(α; k, dof)"),
    ) -> Response:
        from ..measured import MeasuredDataError, measured_report_markdown, run_measured_adjustment
        from ..ellipses import apply_result_ellipse_options, parse_confidence, parse_tolerance
        from ..exceptions import AdjustmentError
        sid = _scenario_or_404(scenario)
        try:
            parse_tolerance(tolerance)
            parse_confidence(confidence)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        try:
            rp = {k: v for k, v in (("k0", robust_k0), ("k1", robust_k1), ("c", robust_c),
                                    ("scale", robust_scale), ("engine", robust_engine)) if v is not None}
            qs = [x.strip() for x in (quasi_stable or "").split(",") if x.strip()] or None
            result = run_measured_adjustment(store.project_path, sid, test=test, alpha=alpha, global_alpha=global_alpha, robust=robust,
                                             model=model, zeta=zeta, robust_params=rp or None, max_remove=max_remove,
                                             leveling_datum=leveling_datum, quasi_stable=qs,
                                             vce=vce, vce_params=_vce_params(vce_reference, vce_min_redundancy),
                                             reliability_alpha=reliability_alpha, reliability_power=reliability_power,
                                             joint_snooping=None if joint_snooping == "none" else joint_snooping,
                                             repeats=_repeats_query(repeats))
        except MeasuredDataError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except AdjustmentError as exc:
            raise HTTPException(status_code=422, detail=f"平差失败：{exc}") from exc
        result = apply_result_ellipse_options(result, confidence, tolerance)
        safe = re.sub(r"[^A-Za-z0-9_.-]", "_", sid)
        if format == "md":
            return Response(measured_report_markdown(result), media_type="text/markdown; charset=utf-8",
                            headers={"Content-Disposition": 'attachment; filename="measured_%s.md"' % safe, "Cache-Control": "no-store"})
        if format != "json":
            from ..fieldio import export_measured
            from ..store import snapshot
            content, media, suffix = export_measured(result, snapshot(store.project_path, sid)["payload"], format,
                                                     crs=store.project.get("crs"))
            stem = {"obs-csv": "measured_obs", "ellipse-csv": "measured_ellipses"}.get(format, "measured")
            return Response(content, media_type=media, headers={
                "Content-Disposition": 'attachment; filename="%s_%s.%s"' % (stem, safe, suffix), "Cache-Control": "no-store"})
        return JSONResponse(result, headers={"Cache-Control": "no-store"})

    @app.get("/api/closures", summary="平差前闭合差检核：水准环 / 附合路线 / 往返（k√L），GNSS 独立环 / 附合路线 / 重复基线（GB/T 18314）")
    def closures(
        scenario: Optional[str] = Query(None, description="方案 id 或名称"),
        grade: str = Query("3", max_length=12, description="水准等级 2 / 3 / 4 或系数 k（mm/√km）"),
        gnss_a: float = Query(10.0, ge=0.0, le=1000.0, description="GNSS 标称固定误差 a（mm）"),
        gnss_b: float = Query(5.0, ge=0.0, le=1000.0, description="GNSS 标称比例误差 b（ppm）"),
        gnss_rule: str = Query("gb18314", pattern="^(gb18314|gb50026)$", description="异步环限差：gb18314 = 3√n·σ，gb50026 = 2√n·σ"),
        terrain: str = Query("plain", pattern="^(plain|mountain)$", description="水准地形：mountain = 山区限差（默认 GB/T 12898 三 / 四等 ±15√L / ±25√L）"),
        leveling_standard: str = Query("gb12898", pattern="^(gb12898|gb50026-2020)$",
                                       description="水准限差规范：gb12898 默认；gb50026-2020 用已核对的表 4.2.1 山地 4√n/6√n"),
        ring_sides: str = Query("off", pattern="^(off|gb50026-2020)$",
                                description="GNSS 闭合环 / 附合路线边数不宜多于 6 条（GB 50026-2020 §3.2.4(4)），只作提醒"),
        traverse_check: bool = Query(False, description="按 GB 50026-2020 表 3.3.1 检核工程元数据 traverses 里的导线（产品模式）"),
        edm_check: bool = Query(False, description="按 GB 50026-2020 表 3.3.16、4.3.2、4.3.3 检核工程元数据 edm_checks 里的测距 / 三角高程（产品模式）"),
        auto_pair: bool = Query(False, description="从方案已有观测自动配对导线 / 测距往返 / 三角高程对向观测取数（手填定义优先；配对规则见结果 pairing）"),
        gnss_grade: Optional[str] = Query(None, max_length=8, description="GNSS 级别 B/C/D/E，表 3 边数上限与表 2 平均边长"),
        edition: str = Query("2024", pattern="^(2009|2024)$", description="GB/T 18314 版本，默认 2024"),
        max_async_n: Optional[int] = Query(None, ge=3, le=1000, description="自定义边数上限，覆盖表 3"),
        mean_length_km: Optional[float] = Query(None, gt=0, le=1e6, description="自定义平均边长上限 km，覆盖表 2"),
        infer_session: bool = Query(True, description="有观测起止时间且无 session 时，按时间重叠推断时段"),
        min_indep_per_point: Optional[int] = Query(None, ge=1, le=20, description="每点独立基线下限（默认只列出；非 GB/T 18314 条文）"),
        min_indep_ratio: Optional[float] = Query(None, ge=0, le=20, description="独立基线/必要基线倍数，默认 1.5（GB 50026，不宜）；0 不检核"),
        min_sessions: Optional[float] = Query(None, ge=0, le=100, description="每点观测时段数下限（默认 2009 表 5；2024 表 5 未核对）"),
        min_session_hours: Optional[float] = Query(None, ge=0, le=1000, description="时段长度下限（小时，默认 2009 表 5）"),

        format: str = Query("json", pattern="^(json|md)$"),
    ) -> Response:
        from ..closures import ClosureError, closures_from_payload, closures_markdown
        from ..store import snapshot
        sid = _scenario_or_404(scenario)
        try:
            from ..edm_pair import closure_inputs
            result = closures_from_payload(snapshot(store.project_path, sid)["payload"], grade=grade,
                                           ring_sides=ring_sides, traverse_check=traverse_check, edm_check=edm_check,
                                           **closure_inputs(store.project_path, sid, traverse_check=traverse_check,
                                                            edm_check=edm_check, auto_pair=auto_pair),
                                           a_mm=gnss_a, b_ppm=gnss_b,
                                           gnss_rule=gnss_rule, terrain=terrain,
                                           leveling_standard=leveling_standard,
                                           gnss_grade=gnss_grade, edition=edition,
                                           max_async_n=max_async_n, mean_length_km=mean_length_km,
                                           infer_session=infer_session,
                                           min_indep_per_point=min_indep_per_point, min_indep_ratio=min_indep_ratio,
                                           min_sessions=min_sessions, min_session_hours=min_session_hours)
        except ClosureError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if format == "md":
            safe = re.sub(r"[^A-Za-z0-9_.-]", "_", sid)
            return Response(closures_markdown(result), media_type="text/markdown; charset=utf-8", headers={
                "Content-Disposition": 'attachment; filename="closures_%s.md"' % safe, "Cache-Control": "no-store"})
        return JSONResponse(result, headers={"Cache-Control": "no-store"})

    @app.get("/api/traverses", summary="工程里保存的导线定义（GB 50026-2020 表 3.3.1 检核用）")
    def traverses_get() -> JSONResponse:
        from ..traverse import project_specs
        return JSONResponse({"traverses": project_specs(store.project_path)}, headers={"Cache-Control": "no-store"})

    @app.put("/api/traverses", summary="保存导线定义（数组；空数组清除）")
    def traverses_put(body: Dict[str, Any] = Body(...)) -> JSONResponse:
        from ..closures import ClosureError
        from ..traverse import save_project_specs
        try:
            saved = save_project_specs(store.project_path, body.get("traverses"))
        except ClosureError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return JSONResponse({"traverses": saved}, headers={"Cache-Control": "no-store"})

    @app.get("/api/edm-checks", summary="工程里保存的测距 / 电磁波测距三角高程定义（GB 50026-2020 表 3.3.16、4.3.2、4.3.3 检核用）")
    def edm_checks_get() -> JSONResponse:
        from ..edm import project_specs
        return JSONResponse({"edm_checks": project_specs(store.project_path)}, headers={"Cache-Control": "no-store"})

    @app.put("/api/edm-checks", summary="保存测距 / 三角高程定义（对象含 ranging 数组和 / 或 trig_height 对象；空对象清除）")
    def edm_checks_put(body: Dict[str, Any] = Body(...)) -> JSONResponse:
        from ..closures import ClosureError
        from ..edm import save_project_specs
        try:
            saved = save_project_specs(store.project_path, body.get("edm_checks") or {})
        except ClosureError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return JSONResponse({"edm_checks": saved}, headers={"Cache-Control": "no-store"})

    @app.get("/api/crs/china", summary="中国常用坐标系（CGCS2000 / Xian 1980 / Beijing 1954 的 6° 与 3° 高斯-克吕格，EPSG Dataset）")
    def china_crs_list(
        datum: Optional[str] = Query(None, max_length=20, description="cgcs2000 | xian1980 | beijing1954"),
        width: Optional[int] = Query(None, description="分带宽度 3 或 6", ge=3, le=6),
    ) -> JSONResponse:
        from .. import china_crs
        if width not in (None, 3, 6) or (datum and china_crs.datum_key(datum) not in ("cgcs2000", "xian1980", "beijing1954")):
            raise HTTPException(status_code=422, detail="datum 须为 cgcs2000 / xian1980 / beijing1954，width 须为 3 或 6")
        return JSONResponse({"provenance": china_crs.provenance(), "crs": china_crs.list_projected(datum, width)},
                            headers={"Cache-Control": "no-store"})

    @app.get("/api/crs/china/{code}", summary="一个中国坐标系的 EPSG 参数；给 lat/lon 或 east/north 时同时做同基准内投影正反算")
    def china_crs_info(
        code: str,
        lat: Optional[float] = Query(None, ge=-90.0, le=90.0), lon: Optional[float] = Query(None, ge=-180.0, le=360.0),
        east: Optional[float] = Query(None), north: Optional[float] = Query(None),
    ) -> JSONResponse:
        from .. import china_crs
        from ..tmcrs import tm_forward, tm_inverse, tm_params
        rec = china_crs.projected_crs(code)
        if rec is None:
            geo = china_crs.geographic_crs(code)
            if geo is None:
                raise HTTPException(status_code=404, detail=f"EPSG:{code} 不在中国坐标系表里")
            return JSONResponse(geo, headers={"Cache-Control": "no-store"})
        out = {"crs": rec, "provenance": china_crs.provenance()}
        p = tm_params(rec["epsg"])
        if lat is not None and lon is not None:
            e, n = tm_forward(lat, lon, p)
            out["forward"] = {"lat": lat, "lon": lon, "E": e, "N": n}
        if east is not None and north is not None:
            la, lo = tm_inverse(east, north, p)
            out["inverse"] = {"E": east, "N": north, "lat": la, "lon": lo}
        return JSONResponse(out, headers={"Cache-Control": "no-store"})

    @app.get("/api/crs/transformation", summary="两个基准（cgcs2000 / xian1980 / beijing1954 / wgs84）之间 EPSG 有没有公布转换参数")
    def china_crs_transformation(source: str = Query(..., max_length=20), target: str = Query(..., max_length=20)) -> JSONResponse:
        from .. import china_crs
        try:
            res = china_crs.transformation_status(source, target)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return JSONResponse(res, headers={"Cache-Control": "no-store"})

    @app.get("/api/crs/catalog", summary="搜索中国坐标系表与已有 EPSG 横轴墨卡托（椭球 / 中央经线 / 适用范围）")
    def crs_catalog(q: str = Query("", max_length=80), lon: Optional[float] = Query(None, ge=-180.0, le=360.0),
                    lat: Optional[float] = Query(None, ge=-90.0, le=90.0),
                    limit: int = Query(30, ge=1, le=200)) -> JSONResponse:
        from ..tmcrs import search_crs
        return JSONResponse({"crs": search_crs(q, lon=lon, lat=lat, limit=limit)}, headers={"Cache-Control": "no-store"})

    @app.get("/api/crs/describe", summary="一个 EPSG 或自定义 TM 坐标系的椭球、中央经线、加常数、投影高程面与适用范围")
    def crs_describe(crs: str = Query(..., max_length=240, description="EPSG:… 或 TM:ell=…,cm=…")) -> JSONResponse:
        from ..tmcrs import describe_crs
        rec = describe_crs(crs)
        if rec is None:
            raise HTTPException(status_code=404, detail=f"不支持的 CRS：{crs}")
        return JSONResponse(rec, headers={"Cache-Control": "no-store"})

    @app.post("/api/crs/define", summary="生成地方独立坐标系（任意中央经线、加常数、投影高程面；椭球放大法）")
    def crs_define(payload: Dict[str, Any] = Body(...)) -> JSONResponse:
        from ..tmcrs import define_tm, describe_crs, tm_forward, tm_inverse
        try:
            p = define_tm(payload.get("ellipsoid") or payload.get("ell") or "CGCS2000",
                          payload.get("cm", payload.get("central_meridian")),
                          fe=payload.get("fe", payload.get("false_easting", 500000.0)),
                          fn=payload.get("fn", payload.get("false_northing", 0.0)),
                          k0=payload.get("k0", payload.get("scale_factor", 1.0)),
                          h0=payload.get("h0", 0.0), lat0=payload.get("lat0"),
                          zone_width=payload.get("zone_width", payload.get("width", 6.0)),
                          name=payload.get("name") or "")
        except (TypeError, ValueError, KeyError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        out = {"crs": p["crs"], "info": describe_crs(p["crs"]), "params": {k: p[k] for k in p if k != "name" or p[k]}}
        if payload.get("lat") is not None and payload.get("lon") is not None:
            e, n = tm_forward(float(payload["lat"]), float(payload["lon"]), p)
            out["forward"] = {"lat": float(payload["lat"]), "lon": float(payload["lon"]), "E": e, "N": n}
            la, lo = tm_inverse(e, n, p)
            out["roundtrip"] = {"lat": la, "lon": lo}
        return JSONResponse(out, headers={"Cache-Control": "no-store"})

    @app.put("/api/project/crs", summary="把选中的 EPSG 或自定义 TM 写入工程；默认同椭球重算平面坐标")
    def project_set_crs(payload: Dict[str, Any] = Body(...)) -> JSONResponse:
        from ..store import set_project_crs
        crs = payload.get("crs")
        if not crs:
            raise HTTPException(status_code=422, detail="需要 crs（EPSG:… 或 TM:…）")
        reproject = bool(payload.get("reproject", True))
        try:
            result = set_project_crs(store.project_path, crs, reproject=reproject)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        store.reload()
        return JSONResponse(result, headers={"Cache-Control": "no-store"})

    @app.get("/api/plan", summary="外业观测计划 / 极坐标放样表（网格 → 全站仪读数：水平角、平距、斜距、天顶距）")
    def field_plan(
        scenario: Optional[str] = Query(None, description="方案 id 或名称"),
        station: Optional[str] = Query(None, max_length=80, description="放样测站（不给则生成方案观测计划）"),
        backsight: Optional[str] = Query(None, max_length=80, description="放样后视点"),
        targets: Optional[str] = Query(None, max_length=4000, description="目标点，逗号分隔（默认全部其它点）"),
        hi: float = Query(0.0, ge=-10.0, le=100.0, description="仪器高 m"),
        ht: float = Query(0.0, ge=-10.0, le=100.0, description="目标高 m"),
        k: float = Query(0.13, gt=-1.0, lt=1.0, description="折光系数"),
        surface: str = Query("auto", pattern="^(auto|ellipsoid|sealevel)$"),
        geoid_n: Optional[float] = Query(None, ge=-200.0, le=200.0, description="统一高程异常 m"),
        format: str = Query("json", pattern="^(json|csv|md)$"),
    ) -> Response:
        from ..fieldplan import PlanError, plan_csv, plan_markdown, project_plan
        sid = _scenario_or_404(scenario)
        dem = {}
        try:
            for p in store.scenario_payload(sid).get("points") or []:
                if p.get("elevation_m") is not None:
                    dem[str(p.get("name"))] = float(p["elevation_m"])
        except Exception:  # noqa: BLE001 - heights are optional; the sheet says when they are missing
            dem = {}
        try:
            plan = project_plan(store.project_path, sid, station=station or None, backsight=backsight or None,
                                targets=[t.strip() for t in targets.split(",") if t.strip()] if targets else None,
                                hi=hi, ht=ht, refraction_k=k, surface=surface, geoid_n_m=geoid_n, fallback_heights=dem)
        except PlanError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        safe = re.sub(r"[^A-Za-z0-9_.-]", "_", sid)
        stem = "stakeout" if station else "obs_plan"
        if format == "csv":
            return Response("\ufeff" + plan_csv(plan), media_type="text/csv; charset=utf-8", headers={
                "Content-Disposition": 'attachment; filename="%s_%s.csv"' % (stem, safe), "Cache-Control": "no-store"})
        if format == "md":
            return Response(plan_markdown(plan), media_type="text/markdown; charset=utf-8", headers={
                "Content-Disposition": 'attachment; filename="%s_%s.md"' % (stem, safe), "Cache-Control": "no-store"})
        return JSONResponse(plan, headers={"Cache-Control": "no-store"})

    @app.put("/api/project/basemap", summary="把底图选择保存到工程文件（projects.metadata.basemap）")
    def save_basemap_preference(payload: Dict[str, Any] = Body(...)) -> JSONResponse:
        from ..store import update_project_metadata
        from .basemaps import normalize_basemap_preference
        try:
            pref = normalize_basemap_preference(payload)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        current = dict((store.project.get("metadata") or {}).get("basemap") or {})
        current.update(pref)
        metadata = update_project_metadata(store.project_path, {"basemap": current})
        with store._lock:
            store.project["metadata"] = metadata
        return JSONResponse({"basemap": current}, headers={"Cache-Control": "no-store"})

    def _geoid_state() -> Dict[str, Any]:
        from ..geoidgrid import GeoidGridError, project_geoid, project_point_latlon
        from ..store import load_project
        grid = project_geoid(store.project_path)
        if grid is None:
            return {"grid": None, "points": []}
        pts = []
        for name, lat, lon in project_point_latlon(load_project(store.project_path)):
            try:
                pts.append({"name": name, "lat": lat, "lon": lon, "zeta_m": grid.undulation(lat, lon)})
            except GeoidGridError as exc:
                pts.append({"name": name, "lat": lat, "lon": lon, "zeta_m": None, "error": str(exc)})
        rec = (load_project(store.project_path).get("metadata") or {}).get("geoid") or {}
        return {"grid": grid.describe(), "imported_from": rec.get("imported_from"), "points": pts}

    @app.get("/api/geoid", summary="工程中导入的高程异常格网及各点内插值")
    def geoid_info() -> JSONResponse:
        return JSONResponse(_geoid_state(), headers={"Cache-Control": "no-store"})

    @app.post("/api/geoid", summary="导入高程异常格网（GTX / ISG 2.0 / ESRI ASCII / GeoTIFF），裁剪到工程范围后保存")
    def geoid_import(payload: Dict[str, Any] = Body(...)) -> JSONResponse:
        import base64
        import binascii
        import tempfile
        from ..geoidgrid import FORMATS, GeoidGridError, import_project_geoid
        data = payload.get("data_b64")
        if not isinstance(data, str) or not data:
            raise HTTPException(status_code=422, detail="缺少格网文件内容 data_b64")
        if len(data) > 90_000_000:
            raise HTTPException(status_code=413, detail="格网文件过大（上限约 64 MB），请先裁剪")
        fmt = str(payload.get("format") or "auto").lower()
        if fmt != "auto" and fmt not in FORMATS:
            raise HTTPException(status_code=422, detail=f"未知格网格式 {fmt!r}")
        name = Path(str(payload.get("filename") or "grid")).name or "grid"
        try:
            raw = base64.b64decode(data, validate=True)
            margin = float(payload.get("margin_deg", 0.1))
        except (binascii.Error, ValueError) as exc:
            raise HTTPException(status_code=422, detail=f"参数无法解析：{exc}") from exc
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / name
            path.write_bytes(raw)
            try:
                import_project_geoid(store.project_path, path, fmt=fmt, margin_deg=margin)
            except GeoidGridError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
        store.reload()
        return JSONResponse(_geoid_state(), headers={"Cache-Control": "no-store"})

    def _gridshift_state() -> Dict[str, Any]:
        from ..gridshift import GridShiftError, _point_latlon, project_grid
        from ..store import load_project
        from ..tmcrs import tm_params
        project = load_project(store.project_path)
        grid = project_grid(store.project_path)
        if grid is None:
            return {"grid": None, "points": []}
        tm = tm_params(project.get("crs"))
        pts = []
        for p in project.get("points") or []:
            ll = _point_latlon(p, tm)
            if ll is None:
                continue
            try:
                d = grid.apply_detail(ll[0], ll[1])
                pts.append({"name": str(p["name"]), "lat": ll[0], "lon": ll[1], "subgrid": d["subgrid"],
                            "dlat_arcsec": d["dlat_arcsec"], "dlon_arcsec": d["dlon_arcsec"]})
            except GridShiftError as exc:
                pts.append({"name": str(p["name"]), "lat": ll[0], "lon": ll[1], "error": str(exc)})
        rec = (project.get("metadata") or {}).get("horizontal_grid") or {}
        return {"grid": grid.describe(), "imported_from": rec.get("imported_from"), "points": pts}

    @app.get("/api/gridshift", summary="工程中导入的水平格网（NTv2 / GeoTIFF）及各点改正量")
    def gridshift_info() -> JSONResponse:
        return JSONResponse(_gridshift_state(), headers={"Cache-Control": "no-store"})

    @app.post("/api/gridshift", summary="导入水平格网（NTv2 .gsb / GeoTIFF 水平偏移，含子格网），裁剪到工程范围后保存")
    def gridshift_import(payload: Dict[str, Any] = Body(...)) -> JSONResponse:
        import base64
        import binascii
        import tempfile
        from ..gridshift import FORMATS, GridShiftError, import_project_grid
        data = payload.get("data_b64")
        if not isinstance(data, str) or not data:
            raise HTTPException(status_code=422, detail="缺少格网文件内容 data_b64")
        if len(data) > 90_000_000:
            raise HTTPException(status_code=413, detail="格网文件过大（上限约 64 MB）")
        fmt = str(payload.get("format") or "auto").lower()
        if fmt != "auto" and fmt not in FORMATS:
            raise HTTPException(status_code=422, detail=f"未知格网格式 {fmt!r}")
        name = Path(str(payload.get("filename") or "grid")).name or "grid"
        try:
            raw = base64.b64decode(data, validate=True)
            margin = float(payload.get("margin_deg", 0.1))
        except (binascii.Error, ValueError) as exc:
            raise HTTPException(status_code=422, detail=f"参数无法解析：{exc}") from exc
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / name
            path.write_bytes(raw)
            try:
                import_project_grid(store.project_path, path, fmt=fmt, margin_deg=margin)
            except GridShiftError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
        store.reload()
        return JSONResponse(_gridshift_state(), headers={"Cache-Control": "no-store"})

    @app.delete("/api/gridshift", summary="清除工程中的水平格网")
    def gridshift_clear() -> JSONResponse:
        from ..gridshift import clear_project_grid
        clear_project_grid(store.project_path)
        store.reload()
        return JSONResponse({"grid": None, "points": []}, headers={"Cache-Control": "no-store"})

    @app.post("/api/gridshift/preview", summary="用工程中的水平格网转换本工程（只预览，不写入）")
    def gridshift_preview(payload: Dict[str, Any] = Body(...)) -> JSONResponse:
        from ..gridshift import GridShiftError, transform_project_grid
        try:
            summary = transform_project_grid(store.project_path, inverse=bool(payload.get("inverse", False)),
                                             target_crs=payload.get("target_crs") or None, dry_run=True)
        except GridShiftError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return JSONResponse(summary, headers={"Cache-Control": "no-store"})

    @app.delete("/api/geoid", summary="清除工程中的高程异常格网")
    def geoid_clear() -> JSONResponse:
        from ..geoidgrid import clear_project_geoid
        clear_project_geoid(store.project_path)
        store.reload()
        return JSONResponse({"grid": None, "points": []}, headers={"Cache-Control": "no-store"})

    @app.post("/api/observations/import", summary="导入外业观测（CSV / JSON / Leica GSI）到方案")
    def import_field_observations(payload: Dict[str, Any] = Body(...)) -> JSONResponse:
        from ..fieldio import FORMATS_IN, FieldImportError, guess_format, import_observations
        from ..store import VersionConflictError
        sid = _scenario_or_404(payload.get("scenario"))
        text = payload.get("text")
        if not isinstance(text, str) or not text.strip():
            raise HTTPException(status_code=422, detail="缺少观测文件内容 text")
        if len(text) > 5_000_000:
            raise HTTPException(status_code=413, detail="观测文件过大（上限 5 MB）")
        fmt = str(payload.get("format") or "auto").lower()
        if fmt == "auto":
            fmt = guess_format(str(payload.get("filename") or "obs.csv"))
        if fmt not in FORMATS_IN:
            raise HTTPException(status_code=422, detail=f"未知格式 {fmt!r}")
        mode = str(payload.get("mode") or "merge")
        reduce = payload.get("reduce")
        if reduce is not None and not isinstance(reduce, dict):
            raise HTTPException(status_code=422, detail="reduce 须为对象（surface / refraction_k / geoid_n_m …）或省略")
        try:
            summary = import_observations(store.project_path, sid, text, fmt, mode=mode, reduce=reduce)
        except FieldImportError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except VersionConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:  # e.g. scenario not in draft state
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        store.reload()
        return JSONResponse(summary, headers={"Cache-Control": "no-store"})

    @app.post("/api/observations/session-covariance", summary="导入同一时段 GNSS 基线的全协方差（跨基线相关）到方案")
    def import_session_cov(payload: Dict[str, Any] = Body(...)) -> JSONResponse:
        from ..fieldio import FieldImportError, import_session_covariance
        from ..store import VersionConflictError
        sid = _scenario_or_404(payload.get("scenario"))
        text = payload.get("text")
        if not isinstance(text, str) or not text.strip():
            raise HTTPException(status_code=422, detail="缺少协方差文件内容 text")
        if len(text) > 5_000_000:
            raise HTTPException(status_code=413, detail="文件过大（上限 5 MB）")
        fmt = str(payload.get("format") or "auto").lower()
        if fmt not in ("auto", "json", "csv"):
            raise HTTPException(status_code=422, detail=f"未知格式 {fmt!r}（json / csv）")
        try:
            summary = import_session_covariance(store.project_path, sid, text, fmt)
        except FieldImportError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except VersionConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        store.reload()
        return JSONResponse(summary, headers={"Cache-Control": "no-store"})

    def _opt_float(value: Any) -> Optional[float]:
        if value in (None, ""):
            return None
        return float(value)

    @app.post("/api/helmert/estimate", summary="由公共点估计七参数 / 三参数（PV/CF，小角/严密，残差与精度；可选对称平差与粗差剔除）")
    def helmert_estimate(payload: Dict[str, Any] = Body(...)) -> JSONResponse:
        from ..datum_transform import DatumTransformError, estimate_from_text
        text = payload.get("text")
        if not isinstance(text, str) or not text.strip():
            raise HTTPException(status_code=422, detail="缺少公共点 CSV 内容 text")
        if len(text) > 2_000_000:
            raise HTTPException(status_code=413, detail="公共点文件过大（上限 2 MB）")
        try:
            result = estimate_from_text(
                text, model=str(payload.get("model") or "7p"), convention=str(payload.get("convention") or "position_vector"),
                exact=bool(payload.get("exact", False)), pivot="centroid" if payload.get("pivot") == "centroid" else None,
                src_ellipsoid=str(payload.get("src_ellipsoid") or "WGS84"), dst_ellipsoid=str(payload.get("dst_ellipsoid") or "WGS84"),
                symmetric=bool(payload.get("symmetric", False)), snoop=bool(payload.get("snoop", False)),
                src_sigma_mm=_opt_float(payload.get("src_sigma_mm")), dst_sigma_mm=_opt_float(payload.get("dst_sigma_mm")),
                alpha=float(payload.get("alpha") or 0.001),
                sigma_known=None if payload.get("sigma_known") in (None, "", "auto") else bool(payload.get("sigma_known")))
        except (DatumTransformError, ValueError, TypeError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return JSONResponse(result, headers={"Cache-Control": "no-store"})

    @app.get("/api/helmert/library", summary="内置转换参数库（EPSG 数据集，含代码与来源）")
    def helmert_library(q: str = Query("", description="名称 / CRS / 区域关键词"),
                        lat: Optional[float] = Query(None), lon: Optional[float] = Query(None)) -> JSONResponse:
        from ..helmert_library import provenance, search_transformations
        items = [e.summary() for e in search_transformations(q, lat, lon)]
        for item in items:
            item.pop("provenance", None)
        return JSONResponse({"provenance": provenance(), "transformations": items})

    @app.post("/api/helmert/preview", summary="把转换参数应用到本工程点位（只预览，不写入）")
    def helmert_preview(payload: Dict[str, Any] = Body(...)) -> JSONResponse:
        from ..datum_transform import DatumTransformError, transform_project
        from ..helmert import Helmert, HelmertError
        params = payload.get("helmert")
        epsg = payload.get("epsg")
        if not isinstance(params, dict) and epsg in (None, ""):
            raise HTTPException(status_code=422, detail="缺少转换参数 helmert（tx…ds、convention …）或内置参数库 epsg")
        if isinstance(params, dict) and epsg not in (None, ""):
            raise HTTPException(status_code=422, detail="helmert 与 epsg 只能给一个")
        try:
            h = None if epsg not in (None, "") else Helmert.from_mapping(params)
            epoch = payload.get("epoch")
            summary = transform_project(store.project_path, h, epsg=epsg or None, reverse=bool(payload.get("reverse", False)),
                                        method=str(payload.get("method") or "exact"), exact=bool(payload.get("exact", False)),
                                        epoch=None if epoch in (None, "") else float(epoch),
                                        target_crs=payload.get("target_crs") or None, dry_run=True)
        except (DatumTransformError, HelmertError, ValueError, TypeError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return JSONResponse(summary, headers={"Cache-Control": "no-store"})

    @app.post("/api/observations/reduce", summary="把方案中尚未归算的外业观测归算至投影面（dry_run 只预览）")
    def reduce_scenario_observations(payload: Dict[str, Any] = Body(...)) -> JSONResponse:
        from ..reduction import ReductionError, ReductionOptions, reduce_project_observations
        from ..store import VersionConflictError
        sid = _scenario_or_404(payload.get("scenario"))
        try:
            options = ReductionOptions.from_mapping(payload.get("options") if isinstance(payload.get("options"), dict) else {})
        except (ReductionError, TypeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=f"归算选项无效：{exc}") from exc
        try:
            summary = reduce_project_observations(store.project_path, sid, options=options,
                                                  dry_run=bool(payload.get("dry_run", False)))
        except ReductionError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except VersionConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if not payload.get("dry_run"):
            store.reload()
        return JSONResponse(summary, headers={"Cache-Control": "no-store"})

    @app.get("/api/report.md", summary="下载 Markdown 设计报告")
    def report_md(scenario: Optional[str] = Query(None)) -> Response:
        sid = _scenario_or_404(scenario)
        try:
            content, media, filename = store.report_content(sid, "md")
        except UnsolvedScenarioError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        return Response(
            content=content,
            media_type=media,
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    @app.get("/api/report.docx", summary="下载 DOCX 设计报告（python-docx，不依赖 pandoc）")
    def report_docx(scenario: Optional[str] = Query(None)) -> Response:
        sid = _scenario_or_404(scenario)
        try:
            content, media, filename = store.report_content(sid, "docx")
        except UnsolvedScenarioError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        return Response(
            content=content,
            media_type=media,
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    @app.get("/api/registration/demo", summary="示例扫描图配准结果")
    def registration_demo() -> JSONResponse:
        return JSONResponse(store.registration_demo)

    @app.get(
        "/api/registration/demo/image.png",
        summary="示例扫描图原始影像",
        response_class=FileResponse,
    )
    def registration_image() -> FileResponse:
        demo = store.registration_demo
        image_path = store.resolve_data_path(str(demo["image_name"]))
        return FileResponse(image_path, media_type="image/png")

    @app.get(
        "/api/registration/demo/overlay.png",
        summary="按 4 个控制点配准后的半透明叠加影像",
        response_class=Response,
    )
    def registration_overlay() -> Response:
        return Response(
            content=store.registration_overlay_png(),
            media_type="image/png",
            headers={"Cache-Control": "public, max-age=3600"},
        )

    from .library_routes import mount_library
    mount_library(app, store, library)

    from .editor_mount import mount_editor
    mount_editor(app, editor_db, store.project_path)
    if thesis:
        from .thesis_mount import mount_thesis
        mount_thesis(app, thesis_db)

    return app


_default_app: Optional[FastAPI] = None


def __getattr__(name: str):
    """``app`` (for ``uvicorn ctrlnet.webmap.app:app``) is built on first access, not at import.

    Building it opens the default project (``CTRLNET_DB`` or ``data/sample/demo_project.sqlite``),
    which runs schema migrations; importing ``create_app`` must not touch any project file.
    """
    global _default_app
    if name == "app":
        if _default_app is None:
            _default_app = create_app()
        return _default_app
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

# "app" is deliberately not in __all__: a star-import must not build it (see __getattr__).
__all__ = ["build_profile", "create_app", "parse_endpoint"]
