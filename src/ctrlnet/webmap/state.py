"""网页地图的 SQLite 工程状态、方案切换、DEM 与配准演示缓存。

网页端从 ``data/sample/demo_project.sqlite`` 读取工程和方案；每个方案通过
``ctrlnet.store.get_or_compute_result`` 按 ``input_hash`` 取缓存结果。DEM、
晕渲 PNG、等高线、方案图层与报告都在进程内惰性缓存。
"""

from __future__ import annotations

import math
import os
import tempfile
import threading
from pathlib import Path
from typing import Any, Optional

from ..exceptions import AdjustmentError
from ..registration import RegistrationResult, register_affine
from ..store import get_or_compute_result, load_project
from ..terrain import DEM, WindowedDEM
from .render import (
    build_layers,
    rectify_image,
    render_hillshade_png,
)


def _repo_root() -> Path:
    # src/ctrlnet/webmap/state.py -> repo root
    return Path(__file__).resolve().parents[3]


def default_project_path() -> Path:
    """默认 SQLite 工程：环境变量 ``CTRLNET_DB`` 优先。"""
    value = os.environ.get("CTRLNET_DB") or os.environ.get("CTRLNET_PROJECT")
    if value:
        return Path(value).expanduser().resolve()
    repo = _repo_root()
    for candidate in (
        repo / "data" / "sample" / "demo_project.sqlite",
        Path.cwd() / "data" / "sample" / "demo_project.sqlite",
    ):
        if candidate.exists():
            return candidate.resolve()
    raise FileNotFoundError(
        "找不到 demo_project.sqlite；请先运行 scripts/build_demo_project.py"
    )


def _relative(path: Path, base: Path) -> str:
    try:
        return str(path.resolve().relative_to(base.resolve()))
    except ValueError:
        return str(path)


def _nice_scale(max_value: float, extent: float, target_fraction: float = 0.045) -> float:
    target = max(extent * target_fraction, 1e-9)
    if max_value <= 0.0:
        return 1.0
    raw = target / max_value
    exponent = math.floor(math.log10(raw))
    base = 10.0 ** exponent
    fraction = raw / base
    for candidate in (1.0, 2.0, 2.5, 5.0, 10.0):
        if fraction <= candidate:
            return candidate * base
    return 10.0 * base


def _unsolved_result(scenario: dict, message: str) -> dict:
    """Placeholder result for a scenario whose design cannot be solved (no observations, rank deficiency)."""
    n_obs = sum(1 for o in scenario.get("observations") or [] if o.get("enabled", True))
    if n_obs == 0:
        message = "方案还没有观测，无法计算精度；请导入外业观测或添加设计观测。（" + message + "）"
    return {
        "input_hash": None, "points": [], "observations": [], "components": {}, "edges": [],
        "network": None, "datum": {"kind": "none", "summary": "未解算", "fixed_points": []},
        "summary": {"network_kind": "planar", "n_observations": n_obs, "max_mp_mm": 0.0, "min_r": None,
                    "redundancy": None, "component_errors": {"planar": message}, "analysis_error": message},
    }


class UnsolvedScenarioError(Exception):
    """The scenario has no solvable design yet (no observations / rank deficiency)."""


class NoDEMError(FileNotFoundError):
    """The project has no DEM configured; terrain endpoints answer 409."""


class NoRegistrationDemoError(FileNotFoundError):
    """The project folder has no scan-registration demo; those endpoints answer 404."""


class ProjectStore:
    """加载 ``demo_project.sqlite`` 并暴露方案化只读视图。"""

    def __init__(self, project_path: Optional[Path | str] = None) -> None:
        self.project_path = (
            Path(project_path).expanduser().resolve()
            if project_path is not None
            else default_project_path()
        )
        if not self.project_path.exists():
            raise FileNotFoundError(f"工程文件不存在：{self.project_path}")
        if self.project_path.suffix.lower() not in (".sqlite", ".sqlite3", ".db"):
            raise ValueError(
                "网页地图需要 SQLite 工程（.sqlite/.db）；"
                "请先运行 scripts/build_demo_project.py"
            )
        self.root = _repo_root()
        self.project = load_project(self.project_path)
        self._lock = threading.RLock()
        self._dem: Optional[DEM] = None
        self._layers: dict[tuple[str, bool, Optional[float]], dict] = {}
        self._hillshade: Optional[bytes] = None
        self._registration: Optional[dict] = None
        self._registration_overlay: Optional[bytes] = None
        self._scenario_cache: dict[str, dict] = {}
        self._result_cache: dict[tuple[str, float], dict] = {}
        self._report_cache: dict[tuple[str, str], tuple[bytes, str, str]] = {}

    def switch(self, project_path: Path | str) -> None:
        """Serve another project file: validate and load it first, then replace the project and drop every cache.

        Nothing is written to either file. Requests already running keep the objects they hold; requests that start
        after the switch see the new project only (the swap happens under the store lock)."""
        path = Path(project_path).expanduser().resolve()
        if not path.is_file():
            raise FileNotFoundError(f"工程文件不存在：{path}")
        if path.suffix.lower() not in (".sqlite", ".sqlite3", ".db"):
            raise ValueError("网页地图需要 SQLite 工程（.sqlite/.db）")
        project = load_project(path)  # raises for files that are not CtrlNet projects; nothing has changed yet
        with self._lock:
            self.project_path = path
            self.project = project
            self._dem = None
            self._layers.clear()
            self._hillshade = None
            self._registration = None
            self._registration_overlay = None
            self._scenario_cache.clear()
            self._result_cache.clear()
            self._report_cache.clear()

    def reload(self) -> None:
        """Re-read the project after an external write (e.g. observation import) and drop caches."""
        with self._lock:
            self.project = load_project(self.project_path)
            self._layers.clear()
            self._scenario_cache.clear()
            self._result_cache.clear()
            self._report_cache.clear()

    # ---- 路径 -----------------------------------------------------
    @property
    def terrain_metadata(self) -> dict:
        return dict(self.project.get("metadata", {}).get("terrain") or {})

    def resolve_data_path(self, value: str) -> Path:
        path = Path(value)
        candidates = []
        if path.is_absolute():
            candidates.append(path)
        else:
            candidates.extend(
                [
                    self.project_path.parent / path,
                    self.root / path,
                    Path.cwd() / path,
                ]
            )
        for candidate in candidates:
            if candidate.exists():
                return candidate.resolve()
        raise FileNotFoundError(f"找不到数据文件 {value!r}")

    @property
    def has_dem(self) -> bool:
        """A DEM is used only when the project names one (``metadata.terrain.dem.path``).

        Projects created from generic files carry no terrain metadata; they must not inherit the
        bundled sample DEM, which covers an unrelated area.
        """
        return bool((self.terrain_metadata.get("dem") or {}).get("path"))

    @property
    def dem_path(self) -> Path:
        if not self.has_dem:
            raise NoDEMError("工程未配置 DEM（metadata.terrain.dem.path）；地形、剖面与通视分析不可用")
        return self.resolve_data_path(str(self.terrain_metadata["dem"]["path"]))

    def native_bounds(self) -> tuple[float, float, float, float]:
        """DEM bounds, or the padded extent of the project points when there is no DEM."""
        if self.has_dem:
            return tuple(self.dem.bounds)
        points = self.project.get("points") or []
        es = [float(p["E"]) for p in points] or [0.0]
        ns = [float(p["N"]) for p in points] or [0.0]
        pad = max(max(es) - min(es), max(ns) - min(ns), 100.0) * 0.1
        return (min(es) - pad, min(ns) - pad, max(es) + pad, max(ns) + pad)

    @property
    def registration_demo_path(self) -> Path:
        return self.project_path.parent / "registration_demo.json"

    # ---- 惰性对象 -------------------------------------------------
    @property
    def dem(self) -> DEM:
        with self._lock:
            if self._dem is None:
                self._dem = WindowedDEM(self.dem_path)
            return self._dem

    def hillshade_png(self) -> bytes:
        with self._lock:
            if self._hillshade is None:
                self._hillshade = render_hillshade_png(self.dem.overview())
            return self._hillshade

    # ---- 方案 -----------------------------------------------------
    def scenario_records(self) -> list[dict]:
        records = []
        for item in self.project.get("scenarios") or []:
            records.append(
                {
                    "id": str(item["id"]),
                    "name": str(item["name"]),
                    "version": int(item.get("version", 1)),
                    "parent_id": item.get("parent_id"),
                    "description": item.get("description"),
                    "n_observations": int(
                        item.get("n_observations") or len(item.get("observations") or [])
                    ),
                    "metadata": dict(item.get("metadata") or {}),
                }
            )
        return records

    def default_scenario_id(self) -> str:
        default = str(self.project.get("metadata", {}).get("default_scenario") or "")
        records = self.scenario_records()
        for item in records:
            if item["id"] == default:
                return default
        if not records:
            raise KeyError("工程没有方案")
        return str(records[0]["id"])

    def resolve_scenario_id(self, scenario: Optional[str] = None) -> str:
        if scenario is None or str(scenario).strip() == "":
            return self.default_scenario_id()
        text = str(scenario)
        for item in self.scenario_records():
            if item["id"] == text or item["name"] == text:
                return str(item["id"])
        raise KeyError(f"工程中不存在方案 {scenario!r}")

    def scenario(self, scenario_id: Optional[str] = None) -> dict:
        sid = self.resolve_scenario_id(scenario_id)
        with self._lock:
            if sid not in self._scenario_cache:
                for item in self.project.get("scenarios") or []:
                    if str(item["id"]) == sid:
                        self._scenario_cache[sid] = item
                        break
                else:  # pragma: no cover - resolve 已保证存在
                    raise KeyError(sid)
            return self._scenario_cache[sid]

    def result(self, scenario_id: Optional[str] = None, confidence: Optional[float] = None) -> dict:
        """Design result of a scenario at ``confidence`` (default: the scenario's metadata level, else 95 %);
        cached per (scenario, level) so the dashboard's confidence dropdown can switch levels."""
        sid = self.resolve_scenario_id(scenario_id)
        with self._lock:
            item = self.scenario(sid)
            if confidence is None:
                confidence = float(item.get("metadata", {}).get("confidence", 0.95))
            key = (sid, round(float(confidence), 6))
            if key not in self._result_cache:
                try:
                    self._result_cache[key] = get_or_compute_result(
                        self.project_path,
                        sid,
                        options={"confidence": key[1]},
                    )
                except AdjustmentError as exc:
                    # no / too few observations (rank deficiency): the dashboard must still load so the
                    # user can import or design observations; the reason is shown instead of precision
                    self._result_cache[key] = _unsolved_result(item, str(exc))
            return self._result_cache[key]

    def _scenario_points(self, scenario: dict) -> list[dict]:
        names = scenario.get("metadata", {}).get("points") or scenario.get(
            "metadata", {}
        ).get("point_names")
        by_name = {str(p["name"]): p for p in self.project.get("points") or []}
        if names:
            return [by_name[str(name)] for name in names if str(name) in by_name]
        return list(self.project.get("points") or [])

    def _visibility_lookup(self, scenario: dict) -> dict[tuple[str, str], dict]:
        lookup = {}
        for row in scenario.get("metadata", {}).get("visibility") or []:
            key = tuple(sorted((str(row.get("from")), str(row.get("to")))))
            lookup[key] = row
        return lookup

    def scenario_payload(self, scenario_id: Optional[str] = None, confidence: Optional[float] = None) -> dict:
        sid = self.resolve_scenario_id(scenario_id)
        scenario = self.scenario(sid)
        result = self.result(sid, confidence)
        base_points = self._scenario_points(scenario)
        result_points = {row["name"]: row for row in result.get("points") or []}
        network_kind = str((result.get("summary") or {}).get("network_kind") or "planar")
        planar_network = "planar" in network_kind.split("+")
        comp_points: dict[str, dict] = {}
        for comp in (result.get("components") or {}).values():
            for row in comp.get("points") or []:
                comp_points.setdefault(str(row["name"]), {}).update(
                    {k: row[k] for k in ("sigma_H_mm", "sigma_XYZ_mm", "sigma_ENU_mm") if k in row})
        points = []
        for base in base_points:
            name = str(base["name"])
            precision = result_points.get(name, {})
            ellipse = precision.get("ellipse") or {}
            meta = base.get("metadata") or {}
            fixed_h, fixed_3d = bool(meta.get("fixed_h")), bool(meta.get("fixed_3d"))
            extra = comp_points.get(name, {})
            # a fixed_3d point also fixes E/N (in every model); in height-only networks the
            # fixed_h datum points are the control points on the map
            datum_fixed = fixed_3d or ((not planar_network) and fixed_h)
            points.append(
                {
                    "name": name,
                    "E": float(precision.get("E", base.get("E", 0.0))),
                    "N": float(precision.get("N", base.get("N", 0.0))),
                    "fixed": bool(precision.get("fixed", base.get("fixed", False))) or datum_fixed,
                    "role": precision.get(
                        "role", "fixed" if (base.get("fixed") or datum_fixed) else "unknown"
                    ),
                    "elevation_m": base.get("elevation_m"),
                    "lon": base.get("lon"),
                    "lat": base.get("lat"),
                    "sigma_E_mm": float(precision.get("sigma_E_mm", 0.0)),
                    "sigma_N_mm": float(precision.get("sigma_N_mm", 0.0)),
                    "mp_mm": float(precision.get("mp_mm", 0.0)),
                    **({"fixed_h": fixed_h} if fixed_h else {}),
                    **({"fixed_3d": fixed_3d} if fixed_3d else {}),
                    **({"sigma_H_mm": float(extra["sigma_H_mm"])} if "sigma_H_mm" in extra else {}),
                    **({"sigma_3d_mm": float(sum(v * v for v in extra["sigma_XYZ_mm"]) ** 0.5)}
                       if "sigma_XYZ_mm" in extra else {}),
                    **({"sigma_ENU_mm": [float(v) for v in extra["sigma_ENU_mm"]]} if "sigma_ENU_mm" in extra else {}),
                    "ellipse_95": {
                        "a_m": float(ellipse.get("a_m", 0.0)),
                        "b_m": float(ellipse.get("b_m", 0.0)),
                        "azimuth_deg": float(ellipse.get("azimuth_deg", 0.0)),
                        "confidence": ellipse.get("confidence", 0.95),
                    },
                }
            )

        names = {p["name"] for p in points}
        visibility = [
            row
            for row in scenario.get("metadata", {}).get("visibility") or []
            if str(row.get("from")) in names and str(row.get("to")) in names
        ]
        lookup = self._visibility_lookup(scenario)
        result_obs = {
            str(row.get("id")): row for row in result.get("observations") or []
        }
        observations = []
        for row in scenario.get("observations") or []:
            if not row.get("enabled", True):
                continue
            kind = str(row.get("kind") or "")
            item = {
                "id": str(row.get("id") or ""),
                "kind": kind,
                "enabled": True,
            }
            if kind == "distance":
                frm, to = str(row.get("from", row.get("frm"))), str(row.get("to"))
                vis = lookup.get(tuple(sorted((frm, to))))
                item.update(
                    {
                        "from": frm,
                        "to": to,
                        "value_m": row.get("value_m"),
                        "visible": None if vis is None else bool(vis.get("visible")),
                        "status": "observed" if vis is None else vis.get("status"),
                        "distance_m": (
                            float(vis["distance_m"]) if vis else row.get("value_m")
                        ),
                        "min_clearance_m": None
                        if vis is None
                        else vis.get("min_clearance_m"),
                        "min_distance_m": None
                        if vis is None
                        else vis.get("min_distance_m"),
                        "obstruction": None if vis is None else vis.get("obstruction"),
                        "samples": 0 if vis is None else vis.get("samples", 0),
                        "nodata_count": 0
                        if vis is None
                        else vis.get("nodata_count", 0),
                    }
                )
            elif kind == "angle":
                item.update(
                    {
                        "backsight": str(row.get("backsight", row.get("rear"))),
                        "station": str(row.get("station")),
                        "foresight": str(row.get("foresight", row.get("front"))),
                        "value_deg": row.get("value_deg"),
                        "visible": None,
                        "status": "observed",
                    }
                )
            elif kind == "leveling":
                item.update({"from": str(row.get("from")), "to": str(row.get("to")), "value_m": row.get("value_m"),
                             "visible": None, "status": "observed"})
            elif kind == "gnss3d":
                item.update({"from": str(row.get("from")), "to": str(row.get("to")),
                             "dX": row.get("dX"), "dY": row.get("dY"), "dZ": row.get("dZ"),
                             "visible": None, "status": "observed"})
            else:
                item.update(
                    {key: row.get(key) for key in ("station", "target", "from", "to")}
                )
            rel = result_obs.get(item["id"]) or {}
            item.update(
                {
                    "r_i": rel.get("r_i"),
                    "mdb": rel.get("mdb"),
                    "mdb_unit": rel.get("mdb_unit"),
                    "external_max_mm": rel.get("external_max_mm"),
                    "external_point": rel.get("external_point"),
                }
            )
            observations.append(item)

        analysis = dict(self.terrain_metadata.get("analysis") or {})
        extent = max(
            max((p["E"] for p in points), default=1.0)
            - min((p["E"] for p in points), default=0.0),
            max((p["N"] for p in points), default=1.0)
            - min((p["N"] for p in points), default=0.0),
            1.0,
        )
        max_a = max(
            (
                float((p.get("ellipse_95") or {}).get("a_m", 0.0))
                for p in points
                if not p.get("fixed")
            ),
            default=0.0,
        )
        analysis["ellipse_scale"] = _nice_scale(max_a, extent)
        analysis.setdefault("confidence", 0.95)
        level = next((p["ellipse_95"]["confidence"] for p in points if p["ellipse_95"].get("a_m")), None)
        if confidence is not None or level is not None:  # the level the design ellipses were computed at
            analysis["confidence"] = float(confidence if confidence is not None else level)
        summary = dict(result.get("summary") or {})
        summary.update(
            {
                "name": self.project.get("name"),
                "scenario_id": sid,
                "scenario_name": scenario.get("name"),
                "scenario_version": scenario.get("version"),
                "n_pairs": len(visibility),
                "n_visible": sum(1 for row in visibility if row.get("visible")),
                "n_points": len(points),
                "n_fixed": sum(1 for p in points if p.get("fixed")),
                "n_observations": len(observations),
                "crs": self.project.get("crs"),
                "max_mp_mm": float(summary.get("max_mp_mm", 0.0)),
                "min_r": summary.get("min_r"),
                "snapshot_hash": result.get("input_hash"),
                "dem": {**(self.terrain_metadata.get("dem") or {}), "available": self.has_dem},
            }
        )
        return {
            "scenario": {
                "id": sid,
                "name": scenario.get("name"),
                "version": scenario.get("version"),
                "parent_id": scenario.get("parent_id"),
                "description": scenario.get("description"),
                "metadata": dict(scenario.get("metadata") or {}),
            },
            "points": points,
            "observations": observations,
            "visibility": visibility,
            "analysis": analysis,
            "network": result.get("network"),
            "datum": result.get("datum"),
            "summary": summary,
            "snapshot_hash": result.get("input_hash"),
            "dem": self.terrain_metadata.get("dem") or {},
            "crs": self.project.get("crs"),
        }

    def _render_project(self, payload: dict) -> dict:
        return {
            "dem": payload.get("dem") or {},
            "analysis": payload["analysis"],
            "points": payload["points"],
            "visibility": payload["visibility"],
            "observations": payload["observations"],
        }

    # ---- 图层 -----------------------------------------------------
    def layers(self, scenario_id: Optional[str] = None, *, include_contours: bool = True,
               confidence: Optional[float] = None) -> dict:
        sid = self.resolve_scenario_id(scenario_id)
        with self._lock:
            key = (sid, include_contours, None if confidence is None else round(float(confidence), 6))
            if key not in self._layers:
                payload = self.scenario_payload(sid, confidence)
                render_project = self._render_project(payload)
                if self.has_dem:
                    dem = self.dem.overview() if include_contours else self.dem
                    layers = build_layers(render_project, dem, include_contours=include_contours)
                else:
                    layers = build_layers(render_project, None, bounds=self.native_bounds(),
                                          crs=self.project.get("crs"))
                layers["scenario"] = payload["scenario"]
                layers["summary"] = payload["summary"]
                layers["analysis"] = payload["analysis"]
                self._layers[key] = layers
            return self._layers[key]

    # ---- 摘要 / 工程载荷 -----------------------------------------
    def summary(self, scenario_id: Optional[str] = None, confidence: Optional[float] = None) -> dict:
        payload = self.scenario_payload(scenario_id, confidence)
        summary = dict(payload["summary"])
        summary["schema"] = "ctrlnet.project/2"
        if self.has_dem:
            summary["dem"] = {
                **(self.terrain_metadata.get("dem") or {}),
                "available": True,
                "shape": list(self.dem.shape),
                "resolution_m": list(self.dem.resolution),
                "bounds_native": list(self.dem.bounds),
            }
        else:
            summary["dem"] = {"available": False, "bounds_native": list(self.native_bounds())}
        summary["analysis"] = payload["analysis"]
        summary["snapshot_hash"] = payload["snapshot_hash"]
        return summary

    def project_payload(self, scenario_id: Optional[str] = None, confidence: Optional[float] = None) -> dict:
        sid = self.resolve_scenario_id(scenario_id)
        payload = self.scenario_payload(sid, confidence)
        return {
            "schema": "ctrlnet.project/2",
            "id": self.project.get("id"),
            "name": self.project.get("name"),
            "description": self.project.get("description"),
            "crs": self.project.get("crs"),
            "project_path": _relative(self.project_path, self.root),
            "basemap_preference": (self.project.get("metadata") or {}).get("basemap"),
            "scenarios": self.scenario_records(),
            "selected_scenario": sid,
            "points": payload["points"],
            "observations": payload["observations"],
            "visibility": payload["visibility"],
            "analysis": payload["analysis"],
            "network": payload["network"],
            "datum": payload["datum"],
            "summary": payload["summary"],
            "snapshot_hash": payload["snapshot_hash"],
            "dem": payload["dem"],
            "api": {
                "scenarios": "/api/scenarios",
                "scenario": f"/api/scenario/{sid}",
                "layers": f"/api/layers?scenario={sid}",
                "hillshade": "/api/overlay/hillshade.png",
                "profile": "/api/profile?from=P1&to=P2",
                "registration_demo": "/api/registration/demo",
                "report_html": f"/api/report?scenario={sid}&format=html",
                "report_md": f"/api/report?scenario={sid}&format=md",
                "report_docx": f"/api/report?scenario={sid}&format=docx",
            },
        }

    # ---- 报告 -----------------------------------------------------
    def report_content(
        self, scenario_id: Optional[str] = None, fmt: str = "html",
        measured_model: str = "separate", measured_zeta: str = "none", tolerance: Optional[str] = None,
        confidence: Optional[str] = None, closures: Optional[dict] = None,
        leveling_datum: Optional[str] = None, quasi_stable: Optional[str] = None,
        vce: Optional[str] = None, vce_params: Optional[dict] = None,
        reliability_alpha: Optional[float] = None, reliability_power: Optional[float] = None,
        joint_snooping: Optional[str] = None,
        repeats: Optional[dict] = None,
        max_remove: Optional[int] = None,
        basemap: Optional[str] = None,
        global_alpha: float = 0.05,
    ) -> tuple[bytes, str, str]:
        sid = self.resolve_scenario_id(scenario_id)
        basemap = (basemap or "").strip() or None
        if basemap is not None:
            from ..tilesource import resolve_source, TileSourceError
            try:
                resolve_source(self.project, basemap)  # unknown id -> ValueError -> HTTP 400 (the tile fetch itself never fails the report)
            except TileSourceError as exc:
                raise ValueError(str(exc)) from exc
        fmt = str(fmt or "html").lower().lstrip(".")
        if fmt in ("htm", "html"):
            fmt = "html"
        if fmt in ("md", "markdown"):
            fmt = "md"
        if fmt not in ("html", "md", "docx", "pdf"):
            raise ValueError(f"不支持的报告格式：{fmt!r}（可选 html/md/docx/pdf）")
        unsolved = (self.result(sid).get("summary") or {}).get("analysis_error")
        if unsolved:
            raise UnsolvedScenarioError("无法生成报告：" + unsolved)
        if tolerance:
            from ..ellipses import parse_tolerance
            tolerance = "%gmm+%gppm" % parse_tolerance(tolerance)  # ValueError → HTTP 400; canonical cache key
        else:
            tolerance = None
        from ..ellipses import parse_confidence
        conf = parse_confidence(confidence)  # ValueError → HTTP 400; canonical float in the cache key
        from ..closures import normalize_closure_options
        from ..varcomp import vce_kwargs
        copts = normalize_closure_options(closures)  # ClosureError (ValueError) → HTTP 400
        ld = (leveling_datum or "").strip() or None
        qs = (quasi_stable or "").strip() or None
        vk = vce_kwargs(vce, vce_params)  # VarCompError (ValueError) -> HTTP 400; canonical cache key
        vce_key = None if vk["method"] is None else tuple(sorted(vk.items()))
        if vce_key is not None and measured_model != "hybrid":
            raise ValueError("方差分量估计只用于联合平差：请同时选择联合平差模型（measured_model=hybrid）")
        from ..reliability import reliability_cache_fields
        rel_key = tuple(sorted(reliability_cache_fields(reliability_alpha, reliability_power).items()))
        js = (joint_snooping or "").strip().lower() or None
        if js in ("none", "off"):
            js = None
        if js is not None and js not in ("chi2", "f"):
            raise ValueError("joint_snooping 只能是 chi2 / f 或不设（关）")
        if js is not None and measured_model == "hybrid":
            raise ValueError("整条基线联合探测只用于分网平差：请选择 measured_model=separate")
        if max_remove is not None and (isinstance(max_remove, bool) or not isinstance(max_remove, int) or max_remove < 0):
            raise ValueError("max_remove 必须是非负整数或 None")
        import math
        if not math.isfinite(global_alpha) or not (2**-53 < global_alpha < 0.5):
            raise ValueError("global_alpha 必须大于 1.11e-16 且小于 0.5")
        key = (global_alpha, max_remove, sid, fmt, measured_model, measured_zeta, tolerance, conf, tuple(sorted(copts.items())), ld, qs, vce_key, rel_key)
        if js is not None:  # default keys do not move
            key += (("joint_snooping", js),)
        from ..repeats import normalize_settings, settings_key
        rep = normalize_settings(repeats)  # RepeatsError (ValueError) -> HTTP 400
        if rep is not None:
            key += (("repeats", settings_key(rep)),)
        with self._lock:
            if basemap is None and key in self._report_cache:  # reports with an online basemap are never cached (tiles / failures change)
                return self._report_cache[key]

        from ..reportgen import default_report_title, render_html_report, write_report

        scenario_name = next(
            (
                str(item["name"])
                for item in self.scenario_records()
                if item["id"] == sid
            ),
            sid,
        )
        kind = (self.result(sid).get("summary") or {}).get("network_kind")
        title = f"{default_report_title(kind)} · {self.project.get('name')} · {scenario_name}"
        if fmt == "html":
            text = render_html_report(self.project_path, scenario=sid, title=title,
                                      measured_model=measured_model, measured_zeta=measured_zeta,
                                      measured_tolerance=tolerance, confidence=conf, closure_options=copts,
                                      leveling_datum=ld, quasi_stable=qs.split(",") if qs else None,
                                      vce=vce, vce_params=vce_params,
                                      reliability_alpha=reliability_alpha, max_remove=max_remove, reliability_power=reliability_power,
                                      joint_snooping=js, repeats=rep, basemap=basemap, global_alpha=global_alpha)
            content = text.encode("utf-8")
            media = "text/html; charset=utf-8"
            filename = f"design_report_{sid}.html"
        else:
            with tempfile.TemporaryDirectory(prefix="ctrlnet-web-report-") as tmp:
                data = write_report(
                    self.project_path,
                    tmp,
                    scenario=sid,
                    title=title,
                    docx=(fmt == "docx"),
                    pdf=(fmt == "pdf"),
                    measured_model=measured_model,
                    measured_zeta=measured_zeta,
                    measured_tolerance=tolerance,
                    confidence=conf,
                    closure_options=copts,
                    leveling_datum=ld,
                    quasi_stable=qs.split(",") if qs else None,
                    vce=vce,
                    vce_params=vce_params,
                    reliability_alpha=reliability_alpha,
                    max_remove=max_remove, reliability_power=reliability_power,
                    joint_snooping=js,
                    repeats=rep,
                    basemap=basemap,
                    global_alpha=global_alpha,
                )
                if fmt == "pdf":
                    if not data.get("pdf_path"):
                        raise RuntimeError(data.get("pdf_error") or "PDF 生成失败")
                    content = Path(data["pdf_path"]).read_bytes()
                    media = "application/pdf"
                    filename = f"design_report_{sid}.pdf"
                elif fmt == "md":
                    content = Path(data["markdown_path"]).read_bytes()
                    media = "text/markdown; charset=utf-8"
                    filename = f"design_report_{sid}.md"
                else:
                    docx_path = data.get("docx_path")
                    if not docx_path:
                        raise RuntimeError(
                            f"DOCX 生成失败：{data.get('docx_error', '未知原因')}"
                        )
                    content = Path(docx_path).read_bytes()
                    media = (
                        "application/vnd.openxmlformats-officedocument."
                        "wordprocessingml.document"
                    )
                    filename = f"design_report_{sid}.docx"
        result = (content, media, filename)
        if basemap is None:
            with self._lock:
                self._report_cache[key] = result
        return result

    # ---- 配准演示 -------------------------------------------------
    @property
    def registration_demo(self) -> dict:
        if not self.registration_demo_path.exists():
            raise NoRegistrationDemoError("该工程没有扫描图配准示例（registration_demo.json）")
        with self._lock:
            if self._registration is None:
                self._registration = self._build_registration_demo()
            return self._registration

    def registration_overlay_png(self) -> bytes:
        with self._lock:
            self.registration_demo  # 确保已配准
            assert self._registration_overlay is not None
            return self._registration_overlay

    def _build_registration_demo(self) -> dict:
        import json

        path = self.registration_demo_path
        if not path.exists():
            raise FileNotFoundError(f"配准演示数据不存在：{path}")
        demo = json.loads(path.read_text(encoding="utf-8"))
        image_path = self.resolve_data_path(str(demo["image"]))
        result: RegistrationResult = register_affine(
            demo.get("control_points", []),
            demo.get("check_points", []),
        )
        bounds = self._registered_bounds(result, image_path)
        overlay, overlay_bounds, overlay_size = rectify_image(
            str(image_path), result.transform
        )
        self._registration_overlay = overlay
        payload = result.as_dict()
        payload.update(
            {
                "kind": "demo-scan",
                "description": demo.get("description"),
                "image_url": "/api/registration/demo/image.png",
                "overlay_url": "/api/registration/demo/overlay.png",
                "overlay_bounds": overlay_bounds,
                "overlay_size": list(overlay_size),
                "bounds_native": bounds,
                "opacity": float(demo.get("opacity", 0.48)),
                "pixel_convention": demo.get("pixel_convention"),
                "source_affine_reference": demo.get("source_affine"),
                "crs": demo.get("crs"),
                "image_name": image_path.name,
            }
        )
        return payload

    @staticmethod
    def _registered_bounds(result: RegistrationResult, image_path: Path) -> list[float]:
        try:
            from PIL import Image

            with Image.open(image_path) as image:
                width, height = image.width, image.height
        except Exception:  # pragma: no cover - 图像尺寸未知时退回控制点包络
            width = height = 1
        corners = [
            result.transform.xy(0.0, 0.0),
            result.transform.xy(float(width), 0.0),
            result.transform.xy(float(width), float(height)),
            result.transform.xy(0.0, float(height)),
        ]
        xs = [p[0] for p in corners]
        ys = [p[1] for p in corners]
        return [min(xs), min(ys), max(xs), max(ys)]


__all__ = ["ProjectStore", "default_project_path"]
