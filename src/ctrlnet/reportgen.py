"""设计报告生成：Markdown / 自包含 HTML / 可选 DOCX。

报告内容对应重设计方案 §8.2“报告预览”与 §7.2 的报告资源：

- 工程概况与数据版本（快照哈希、引擎版本）；
- 点与观测清单、先验精度模型、基准；
- 点位精度/误差椭圆表、边相对精度表；
- 可靠性（``r_i`` / MDB / 外部可靠性）；
- 多方案对比与优化建议；
- DEM 通视结果（若方案带 ``visibility`` 元数据）；
- 网图、可靠性图、方案对比图和通视净空图。

HTML 中的 PNG 以 base64 内嵌，单文件即可离线打开；Markdown 使用
``assets/`` 相对路径，DOCX（python-docx）和 HTML 都从这里取图。
"""

from __future__ import annotations

import base64
import html
import json
import math
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

os.environ.setdefault(
    "MPLCONFIGDIR", str(Path(os.environ.get("TMPDIR", "/tmp")) / "ctrlnet-mplconfig")
)
Path(os.environ["MPLCONFIGDIR"]).mkdir(parents=True, exist_ok=True)

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib import font_manager

from . import __version__
from .model import Network, Point
from .store import (
    ENGINE_VERSION,
    get_or_compute_result,
    load_project,
    observation_to_model,
    snapshot,
)

_CJK_CANDIDATES = (
    "Noto Sans CJK SC",
    "Noto Sans CJK JP",
    "WenQuanYi Zen Hei",
    "Droid Sans Fallback",
    "Source Han Sans SC",
)
_AVAILABLE_FONTS = {f.name for f in font_manager.fontManager.ttflist}
_CJK_FONT = next((name for name in _CJK_CANDIDATES if name in _AVAILABLE_FONTS), None)
if _CJK_FONT:
    plt.rcParams["font.family"] = "sans-serif"
    plt.rcParams["font.sans-serif"] = [_CJK_FONT, "DejaVu Sans"]
plt.rcParams["axes.unicode_minus"] = False

COLOR_VISIBLE = "#1a9850"
COLOR_BLOCKED = "#d73027"
COLOR_ACCENT = "#2563eb"

KIND_LABELS = {
    "distance": "距离",
    "angle": "水平角",
    "direction": "方向",
    "azimuth": "方位角",
    "gnss": "GNSS 基线",
    "leveling": "水准高差",
    "gnss3d": "GNSS 三维基线",
}

ROLE_LABELS = {
    "fixed": "固定",
    "constrained": "加权",
    "unknown": "待定",
}


# ---------------------------------------------------------------------------
# 数据整理
# ---------------------------------------------------------------------------
def _fmt(value: Any, digits: int = 3, dash: str = "—") -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return dash
    if not math.isfinite(number):
        return dash
    return f"{number:.{digits}f}"


def _ratio_text(value: Any) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "—"
    if not math.isfinite(number) or number <= 0.0:
        return "1:∞"
    return f"1:{int(round(1.0 / number))}"


def _role(point: Mapping[str, Any]) -> str:
    if point.get("fixed"):
        return "fixed"
    if point.get("sigma_E") is not None or point.get("sigma_N") is not None:
        return "constrained"
    return "unknown"


_KIND_LABELS = {"planar": "平面", "leveling": "水准", "gnss3d": "GNSS 三维"}


def default_report_title(network_kind: Optional[str]) -> str:
    """Report title by network kind: planar keeps 平面控制网设计报告; others name their network types."""
    kinds = [k for k in str(network_kind or "planar").split("+") if k]
    if kinds == ["planar"]:
        return "平面控制网设计报告"
    if kinds == ["leveling"]:
        return "水准网设计报告"
    if kinds == ["gnss3d"]:
        return "GNSS 三维控制网设计报告"
    return "控制网设计报告（" + " + ".join(_KIND_LABELS.get(k, k) for k in kinds) + "）"


def _select_scenario(
    project: Mapping[str, Any], scenario: Optional[str] = None
) -> Dict[str, Any]:
    scenarios = list(project.get("scenarios") or [])
    if not scenarios:
        raise ValueError("工程没有方案")
    if scenario is None:
        default = str(project.get("metadata", {}).get("default_scenario") or "")
        for item in scenarios:
            if item["id"] == default:
                return item
        return scenarios[0]
    text = str(scenario)
    for item in scenarios:
        if item["id"] == text or item["name"] == text:
            return item
    raise KeyError(f"工程中不存在方案 {scenario!r}")


def _scenario_points(
    project: Mapping[str, Any], scenario: Mapping[str, Any]
) -> List[Dict[str, Any]]:
    by_name = {str(item["name"]): item for item in project.get("points") or []}
    names = scenario.get("metadata", {}).get("points") or scenario.get(
        "metadata", {}
    ).get("point_names")
    if names:
        return [by_name[str(name)] for name in names if str(name) in by_name]
    return list(project.get("points") or [])


def _kind(row: Mapping[str, Any]) -> str:
    return str(row.get("kind") or row.get("type") or "")


def _observation_text(row: Mapping[str, Any]) -> str:
    kind = _kind(row)
    if kind == "distance":
        return f"{row.get('from', row.get('frm'))} – {row.get('to')}"
    if kind == "angle":
        rear = row.get("backsight", row.get("rear"))
        front = row.get("foresight", row.get("front"))
        return f"∠{rear}-{row.get('station')}-{front}"
    if kind == "direction":
        return f"{row.get('station')} → {row.get('target')}"
    if kind == "azimuth":
        return f"α {row.get('from', row.get('frm'))} → {row.get('to')}"
    if kind in ("gnss", "gnss3d", "leveling"):
        return f"{row.get('from', row.get('frm'))} – {row.get('to')}"
    return str(row.get("id") or kind)


def _observation_prior(row: Mapping[str, Any]) -> str:
    kind = _kind(row)
    if kind == "distance":
        a_m = float(row.get("a_m", row.get("a", 0.002)) or 0.002)
        return f"a={_fmt(a_m * 1000.0, 3)} mm, b={_fmt(row.get('b_ppm'), 2)} ppm"
    if kind in ("angle", "direction", "azimuth"):
        sigma = row.get('sigma_arcsec', row.get('sigma'))
        small = sigma is not None and 0 < abs(float(sigma)) < 0.1
        return f"σ={_fmt(sigma, 4 if small else 2)}″"
    if kind == "gnss":
        return f"σE={_fmt(row.get('sigma_E'), 3)} m, σN={_fmt(row.get('sigma_N'), 3)} m"
    if kind == "gnss3d":
        cov = row.get("cov")
        try:  # upper-triangular 3×3 covariance of (ΔX, ΔY, ΔZ), m²
            sig = [math.sqrt(float(cov[i])) * 1000.0 for i in (0, 3, 5)]
            return f"σX/σY/σZ = {_fmt(sig[0], 2)} / {_fmt(sig[1], 2)} / {_fmt(sig[2], 2)} mm"
        except (TypeError, ValueError, IndexError):
            return "—"
    if kind == "leveling":
        if row.get("sigma_per_km_mm") is not None:
            length = row.get("length_km")
            return (f"σ={_fmt(row.get('sigma_per_km_mm'), 2)} mm/√km"
                    + (f"（L={_fmt(length, 2)} km）" if length is not None else ""))
        if row.get("sigma_mm") is not None:
            return f"σ={_fmt(row.get('sigma_mm'), 2)} mm"
    return "—"


def _observation_value(row: Mapping[str, Any]) -> str:
    if all(row.get(k) is not None for k in ("dX", "dY", "dZ")):
        return f"ΔX {_fmt(row['dX'], 4)}；ΔY {_fmt(row['dY'], 4)}；ΔZ {_fmt(row['dZ'], 4)} m"
    if row.get("value_m") is not None:
        return f"{_fmt(row.get('value_m'), 4)} m"
    if row.get("value_deg") is not None:
        return f"{_fmt(row.get('value_deg'), 6)}°"
    if row.get("value_rad") is not None:
        return f"{_fmt(float(row.get('value_rad')) * 180.0 / math.pi, 6)}°"
    return "—"


def _reliability_by_id(result: Mapping[str, Any]) -> Dict[str, Mapping[str, Any]]:
    return {
        str(row.get("id")): row for row in result.get("observations") or [] if row.get("id")
    }


def closure_inputs(*a, **kw):
    from .edm_pair import closure_inputs as _ci
    return _ci(*a, **kw)


def _traverse_specs(project_path):
    from .traverse import project_specs
    return project_specs(project_path)


def _snapshot_network(project_path: Path | str, scenario_id: str, options: Mapping[str, Any]):
    snap = snapshot(project_path, scenario_id, options=options)
    payload = snap["payload"]
    points = [
        Point(
            item["id"],
            float(item["e"]),
            float(item["n"]),
            fixed=item.get("role") == "fixed",
            sigma_E=item.get("sigma_e"),
            sigma_N=item.get("sigma_n"),
        )
        for item in payload["points"]
    ]
    from .store import NON_PLANAR_KINDS, _observation_kind

    observations = []
    for row in payload["observations"]:
        if not row.get("enabled", True) or _observation_kind(row) in NON_PLANAR_KINDS:
            continue  # levelling / 3-D GNSS are reported in their own sections
        observations.append(observation_to_model(row))
    network = Network(points, observations, name=str(payload["network"].get("name") or scenario_id))
    return snap, network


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


# ---------------------------------------------------------------------------
# 图件
# ---------------------------------------------------------------------------
def _figure_network(
    project_path: Path | str,
    scenario_id: str,
    result: Mapping[str, Any],
    options: Mapping[str, Any],
    path: Path,
) -> None:
    from .plot import plot_network

    snap, network = _snapshot_network(project_path, scenario_id, options)
    extent = max(
        max((p.E for p in network.points), default=1.0)
        - min((p.E for p in network.points), default=0.0),
        max((p.N for p in network.points), default=1.0)
        - min((p.N for p in network.points), default=0.0),
        1.0,
    )
    max_major = max(
        (
            row["ellipse"]["a_m"]
            for row in result.get("points") or []
            if not row.get("fixed")
        ),
        default=0.0,
    )
    scale = _nice_scale(max_major, extent)
    fig, ax = plt.subplots(figsize=(8.2, 6.8))
    try:
        plot_network(
            network,
            ax=ax,
            scale=scale,
            confidence=result.get("options", {}).get("confidence", 0.95),
            title=(
                f"{result.get('summary', {}).get('scenario_name', scenario_id)}"
                f" — ellipses ×{scale:g}"
            ),
            legend_outside=True,
        )
        fig.tight_layout()
        fig.savefig(path, dpi=170, bbox_inches="tight", facecolor="white")
    finally:
        plt.close(fig)


def _plain_attribution(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", str(text))).strip()


def _basemap_figure(project: Mapping[str, Any], ident: str, path: Path, cache: Any = None) -> Dict[str, Any]:
    """Imagery figure of the project's points on the chosen basemap (a few tiles only; never aborts the report).

    Returns the note that goes into the report; the key of a keyed source is never part of it.
    """
    from . import tilesource as ts
    from .geoidgrid import project_point_latlon
    note: Dict[str, Any] = {"id": ident, "ok": False}
    try:
        src = ts.resolve_source(project, ident)
        note.update({"label": src["label"], "attribution": _plain_attribution(src["attribution"]),
                     "terms_url": src.get("terms_url", ""), "builtin": bool(src.get("builtin"))})
        if not src.get("allow_report", True):
            raise ts.TileSourceError("not_allowed", "该来源未允许用于报告底图（allow_report=false）")
        pts = project_point_latlon(project)
        if not pts:
            raise ts.TileSourceError("invalid_config", "工程没有可换算为经纬度的点（需要横轴墨卡托 CRS 或点的经纬度），无法放置底图")
        lats, lons = [p[1] for p in pts], [p[2] for p in pts]
        pad_lat, pad_lon = max((max(lats) - min(lats)) * 0.2, 0.0015), max((max(lons) - min(lons)) * 0.2, 0.0015)
        bounds = [min(lons) - pad_lon, min(lats) - pad_lat, max(lons) + pad_lon, max(lats) + pad_lat]
        mosaic = ts.mosaic_for_bounds(src, bounds, max_tiles=12, cache=cache if src.get("allow_cache") else None)
        left, right, bottom, top = mosaic["extent_m"]
        fig, ax = plt.subplots(figsize=(8.2, 6.8))
        try:
            ax.imshow(np.asarray(mosaic["image"]), extent=(left, right, bottom, top), origin="upper", interpolation="bilinear")
            xs, ys = [], []
            for name, lat, lon in pts:
                x, y = ts.lonlat_to_mercator(lon, lat)
                xs.append(x)
                ys.append(y)
                ax.annotate(name, (x, y), xytext=(4, 4), textcoords="offset points", fontsize=7, color="white",
                            bbox={"boxstyle": "round,pad=0.15", "fc": "black", "alpha": 0.55, "lw": 0})
            ax.scatter(xs, ys, s=22, c="#facc15", edgecolors="black", linewidths=0.6, zorder=3)
            x0, y0 = ts.lonlat_to_mercator(bounds[0], bounds[1])
            x1, y1 = ts.lonlat_to_mercator(bounds[2], bounds[3])
            ax.set_xlim(max(left, x0), min(right, x1))  # the points with their margin; the mosaic is cut at tile edges
            ax.set_ylim(max(bottom, y0), min(top, y1))
            ax.set_aspect("equal")
            ax.set_xlabel("Web Mercator X / m (EPSG:3857)")
            ax.set_ylabel("Web Mercator Y / m")
            ascii_ok = all(ord(c) < 128 or c in "©·–—" for c in note["attribution"]) or _CJK_FONT is not None
            ax.text(0.995, 0.005, ("© " if not note["attribution"].startswith("©") else "") + note["attribution"][:150] if ascii_ok
                    else "imagery attribution: see report text", transform=ax.transAxes, ha="right", va="bottom", fontsize=6.5,
                    color="black", bbox={"boxstyle": "square,pad=0.2", "fc": "white", "alpha": 0.75, "lw": 0}, zorder=5)
            ax.set_title(f"Basemap: {src['id']} — zoom {mosaic['zoom']}, {mosaic['loaded']}/{mosaic['tiles']} tiles", fontsize=10)
            fig.tight_layout()
            fig.savefig(path, dpi=170, bbox_inches="tight", facecolor="white")
        finally:
            plt.close(fig)
        note.update({"ok": True, "zoom": mosaic["zoom"], "tiles": mosaic["tiles"], "loaded": mosaic["loaded"],
                     "failures": mosaic["failures"]})
    except ts.TileSourceError as exc:
        note["error"] = f"{exc.label}：{exc.message}" if exc.message != exc.label else exc.label
        note["code"] = exc.code
    except Exception as exc:  # noqa: BLE001 - a basemap problem must never stop the report
        from . import tilesource as _ts
        note["error"] = _ts.redact(f"底图生成失败：{exc}")[:200]
        note["code"] = "internal"
    return note


def _figure_reliability(result: Mapping[str, Any], path: Path) -> None:
    rows = list(result.get("observations") or [])
    if not rows:
        return
    values = [float(row.get("r_i", 0.0)) for row in rows]
    order = np.argsort(values)
    sorted_values = [values[i] for i in order]
    labels = [str(rows[i].get("label", i + 1)) for i in order]
    fig, ax = plt.subplots(figsize=(8.4, 4.6))
    try:
        x = np.arange(len(sorted_values))
        ax.bar(x, sorted_values, color=COLOR_ACCENT, alpha=0.82, width=0.78)
        ax.axhline(0.1, color="#d97706", lw=1.0, ls="--", label="r=0.1")
        ax.axhline(0.3, color="#16a34a", lw=1.0, ls=":", label="r=0.3")
        ax.set_ylim(0.0, max(1.0, max(sorted_values) * 1.08))
        ax.set_ylabel("redundancy number r_i")
        ax.set_xlabel("observations (sorted by r_i)")
        ax.set_title(f"Reliability: r_i (n={len(rows)}, min={min(values):.4f})")
        if len(rows) <= 12:
            ax.set_xticks(x)
            ax.set_xticklabels(labels, rotation=35, ha="right", fontsize=8)
        else:
            ax.set_xticks([])
        ax.grid(axis="y", alpha=0.18, lw=0.5)
        ax.legend(fontsize=8)
        fig.tight_layout()
        fig.savefig(path, dpi=170, bbox_inches="tight", facecolor="white")
    finally:
        plt.close(fig)


def _figure_measured(result: Mapping[str, Any], path: Path) -> None:
    """Bar chart of |test statistic| per observation with the snooping critical value."""
    from .measured_networks import scalar_statistic

    hybrid = result.get("network_type") == "hybrid"  # one solution: all rows at the top level
    sources = [result] if hybrid or "planar" in (result.get("network_types") or ["planar"]) else []
    sources += list(result.get("components") or [])  # top level mirrors components[0] when not planar
    rows = [dict(o, statistic=scalar_statistic(o), statistic_at_removal=None)
            for src in sources for o in src.get("observations") or []]
    rows = [o for o in rows if o["statistic"] is not None]
    if not rows:
        return
    values = [abs(float(o["statistic"] if o.get("statistic") is not None else o["statistic_at_removal"])) for o in rows]
    colors = ["#dc2626" if o["status"] == "removed" else ("#d97706" if o["status"] == "flagged" else COLOR_ACCENT)
              for o in rows]
    critical = (result.get("snooping") or {}).get("critical_value")
    fig, ax = plt.subplots(figsize=(8.4, 4.2))
    try:
        x = np.arange(len(values))
        ax.bar(x, values, color=colors, alpha=0.85, width=0.78)
        if critical is not None and math.isfinite(float(critical)):
            ax.axhline(float(critical), color="#dc2626", lw=1.0, ls="--", label=f"critical {float(critical):.2f}")
            ax.legend(fontsize=8)
        test = (result.get("snooping") or {}).get("test", "w")
        ax.set_ylabel("|w|" if test == "w" else "|tau|")
        ax.set_xlabel("observations (red = removed; removed bars show the value at removal)")
        ax.set_title(f"Measured adjustment: test statistics (n={len(values)})")
        if len(values) <= 24:
            ax.set_xticks(x)
            ax.set_xticklabels([str(o["id"]) for o in rows], rotation=45, ha="right", fontsize=7)
        else:
            ax.set_xticks([])
        ax.grid(axis="y", alpha=0.18, lw=0.5)
        fig.tight_layout()
        fig.savefig(path, dpi=170, bbox_inches="tight", facecolor="white")
    finally:
        plt.close(fig)


def _reliability_arg(measured: Optional[Mapping[str, Any]]) -> str:
    """Report CLI options that reproduce a non-default measured reliability α0 / power."""
    rel = (measured or {}).get("reliability") or {}
    from .reliability import BAARDA_ALPHA0, BAARDA_POWER
    out = ""
    a, p = rel.get("alpha"), rel.get("power")
    if a is not None and abs(float(a) - BAARDA_ALPHA0) > 1e-15:
        out += f" --measured-reliability-alpha {float(a):g}"
    if p is not None and abs(float(p) - BAARDA_POWER) > 1e-15:
        out += f" --measured-reliability-power {float(p):g}"
    ga = ((measured or {}).get("global_test") or {}).get("alpha")
    if ga is not None and float(ga) != 0.05:
        out += f" --measured-global-alpha {float(ga)!r}"
    rep = (measured or {}).get("repeats")
    if rep and rep.get("mode") in ("individual", "mean"):
        import json as _json
        import shlex
        out += f" --measured-repeats {rep['mode']} --measured-repeats-config {shlex.quote(_json.dumps(rep['settings'], ensure_ascii=False, sort_keys=True))}"
    for comp in [measured or {}] + list((measured or {}).get("components") or []):
        js = (comp.get("snooping") or {}).get("joint_snooping")
        if js:
            out += f" --measured-joint-snooping {js}"
            break
    return out


def _vce_arg(measured: Optional[Mapping[str, Any]]) -> str:
    """Report CLI options that reproduce the variance-component run of a hybrid measured result."""
    v = (measured or {}).get("vce")
    if not v:
        return ""
    out = f" --vce {v['method']}"
    if v.get("reference"):
        out += f" --vce-reference {v['reference']}"
    if v.get("min_redundancy") is not None and abs(float(v["min_redundancy"]) - 2.0) > 1e-12:
        out += f" --vce-min-redundancy {v['min_redundancy']:g}"
    return out


def _measured_for_report(project_path: Path | str, scenario_id: str, mode: str, test: str,
                         model: str = "separate", zeta: str = "none",
                         leveling_datum: Any = None, quasi_stable: Optional[Sequence[str]] = None,
                         vce: Optional[str] = None, vce_params: Optional[Mapping[str, Any]] = None,
                         reliability_alpha: Optional[float] = None,
                         reliability_power: Optional[float] = None,
                         joint_snooping: Optional[str] = None,
                         repeats: Optional[Mapping[str, Any]] = None, max_remove: Optional[int] = None,
                         global_alpha: float = 0.05
                         ) -> Tuple[Optional[Dict[str, Any]], str]:
    """Measured adjustment for the report: ``(result, note)``; result None when skipped."""
    if mode == "off":
        return None, "未启用（--measured off）。"
    from .exceptions import CtrlnetError
    from .measured import MeasuredDataError, run_measured_adjustment
    hint = ""
    if model == "separate":
        hint = ("若平面部分只靠 GNSS 定向或各网共点，可改用联合平差（`--measured-model hybrid`，"
                "网页面板「模型 → 联合」后再下载报告）。")
    try:
        return run_measured_adjustment(project_path, scenario_id, test=test, model=model, zeta=zeta,
                                       leveling_datum=leveling_datum, quasi_stable=quasi_stable,
                                       vce=vce, vce_params=vce_params,
                                       reliability_alpha=reliability_alpha,
                                       reliability_power=reliability_power, max_remove=max_remove,
                                       joint_snooping=joint_snooping, repeats=repeats, global_alpha=global_alpha), ""
    except MeasuredDataError as exc:
        if mode == "on" or joint_snooping or repeats or (model == "hybrid" and test != "w"):  # an explicitly requested option must not vanish into the "no values" note
            raise
        first = str(exc).splitlines()
        detail = first[1] if len(first) > 1 else first[0]
        return None, f"方案观测缺少实测值或含不支持的类型，未做实测平差（例如：{detail}）。可用 `ctrlnet import` 导入外业观测。"
    except CtrlnetError as exc:
        if mode == "on":
            raise
        return None, f"实测平差失败：{exc}" + (f" {hint}" if hint else "")


def _figure_comparison(summaries: Sequence[Mapping[str, Any]], path: Path) -> None:
    labels = [str(item.get("scenario_id")) for item in summaries]
    values = [float(item.get("max_mp_mm") or 0.0) for item in summaries]
    fig, ax = plt.subplots(figsize=(7.6, 3.9))
    try:
        colors = [COLOR_ACCENT if i == 0 else "#64748b" for i in range(len(values))]
        bars = ax.bar(labels, values, color=colors, alpha=0.86, width=0.62)
        for bar, value in zip(bars, values):
            ax.text(
                bar.get_x() + bar.get_width() / 2.0,
                bar.get_height() + max(values) * 0.02,
                f"{value:.3f}",
                ha="center",
                va="bottom",
                fontsize=8,
            )
        ax.set_ylabel("max mp / mm")
        ax.set_title("Scenario comparison: maximum point error")
        ax.grid(axis="y", alpha=0.18, lw=0.5)
        fig.tight_layout()
        fig.savefig(path, dpi=170, bbox_inches="tight", facecolor="white")
    finally:
        plt.close(fig)


def _figure_visibility(visibility: Sequence[Mapping[str, Any]], path: Path) -> None:
    rows = list(visibility)
    if not rows:
        return
    labels = [f"{row.get('from')}-{row.get('to')}" for row in rows]
    clearance = [float(row.get("min_clearance_m", 0.0)) for row in rows]
    colors = [COLOR_VISIBLE if row.get("visible") else COLOR_BLOCKED for row in rows]
    fig, ax = plt.subplots(figsize=(8.6, 4.4))
    try:
        x = np.arange(len(rows))
        ax.bar(x, clearance, color=colors, alpha=0.86, width=0.7)
        ax.axhline(0.0, color="#334155", lw=0.8)
        ax.set_xticks(x)
        ax.set_xticklabels(labels, rotation=70, ha="right", fontsize=6.5)
        ax.set_ylabel("min clearance / m")
        ax.set_title("DEM intervisibility: minimum clearance")
        ax.grid(axis="y", alpha=0.18, lw=0.5)
        fig.tight_layout()
        fig.savefig(path, dpi=170, bbox_inches="tight", facecolor="white")
    finally:
        plt.close(fig)


# ---------------------------------------------------------------------------
# Markdown 组装
# ---------------------------------------------------------------------------
def _md_table(headers: Sequence[str], rows: Iterable[Sequence[Any]], align: Optional[Sequence[str]] = None) -> str:
    align = list(align or ["---"] * len(headers))
    lines = ["| " + " | ".join(str(h) for h in headers) + " |"]
    lines.append("|" + "|".join(align) + "|")
    for row in rows:
        cells = [str(value).replace("|", "\\|") for value in row]
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def _comparison_line(base: Mapping[str, Any], candidate: Mapping[str, Any]) -> str:
    parts = []
    base_mp = float(base.get("max_mp_mm") or 0.0)
    cand_mp = float(candidate.get("max_mp_mm") or 0.0)
    parts.append(f"最大 mp {base_mp:.3f} → {cand_mp:.3f} mm（{cand_mp - base_mp:+.3f}）")
    parts.append(
        f"观测数 {int(base.get('n_observations') or 0)} → "
        f"{int(candidate.get('n_observations') or 0)}"
    )
    if base.get("min_r") is not None and candidate.get("min_r") is not None:
        parts.append(
            f"min r_i {float(base['min_r']):.4f} → {float(candidate['min_r']):.4f}"
        )
    if base.get("max_mdb_arcsec") is not None and candidate.get("max_mdb_arcsec") is not None:
        parts.append(
            f"max MDB {float(base['max_mdb_arcsec']):.2f}″ → "
            f"{float(candidate['max_mdb_arcsec']):.2f}″"
        )
    return "；".join(parts)


def _build_suggestions(
    selected: Mapping[str, Any],
    scenario: Mapping[str, Any],
    summaries: Mapping[str, Mapping[str, Any]],
    comparison_rows: Sequence[Mapping[str, Any]],
) -> List[str]:
    summary = selected.get("summary") or {}
    suggestions: List[str] = []
    weak_points = summary.get("weakest_points") or []
    if weak_points:
        suggestions.append(
            "最弱点为 " + "、".join(weak_points) + "，建议优先在该点周围增加距离/角度检核，"
            "或提高其连接边数量。"
        )
    weak_edges = summary.get("weakest_edges") or []
    if weak_edges:
        suggestions.append(
            "最弱边为 " + "、".join(weak_edges) + "，可增加一条跨越该边的距离观测，"
            "或改用更高精度测距设备。"
        )
    min_r = summary.get("min_r")
    if min_r is not None and float(min_r) < 0.1:
        suggestions.append(
            f"最小多余观测分量 r_i={float(min_r):.4f} < 0.1，该观测对粗差较敏感；"
            "建议增加独立检核观测或改善网形，使 r_i 不低于 0.1。"
        )
    max_mdb = summary.get("max_mdb_arcsec")
    if max_mdb is not None and float(max_mdb) > 5.0:
        suggestions.append(
            f"最大角度 MDB={float(max_mdb):.2f}″，内部可靠性偏弱；"
            "可提高角度观测精度（如增加测回数）或增加方向/角度多余观测。"
        )
    max_ext = summary.get("max_external_mm")
    if max_ext is not None and float(max_ext) > 5.0:
        suggestions.append(
            f"外部可靠性最大影响 {float(max_ext):.2f} mm，未检出粗差可能显著影响点位；"
            "建议对该观测实施重复观测或独立检核。"
        )
    optimization = scenario.get("metadata", {}).get("optimization")
    if optimization:
        labels = optimization.get("selected_labels") or []
        suggestions.append(
            "本方案来自观测优化："
            f"准则 {optimization.get('criterion', 'max_mp')}，"
            f"预算 {optimization.get('budget', '—')}，"
            f"选中 {len(labels)} 个候选观测。"
            + ("选中：" + "；".join(labels) if labels else "")
        )
    for row in comparison_rows:
        if row.get("relation") == "parent":
            suggestions.append(
                f"与父方案相比，{row.get('candidate')}：{row.get('text')}。"
            )
    if not suggestions and not summary.get("n_points") and summary.get("min_r") is None:
        suggestions.append("本方案没有可单独求解的平面设计，设计态指标不足以给出平面网形建议；"
                           "水准 / GNSS / 联合设计的薄弱点请看 §5 各分量与 §12 实测结果。")
    elif not suggestions:
        suggestions.append("当前方案精度与可靠性指标均较均衡，未发现需要强制调整的薄弱环节。")
    suggestions.append(
        "以上为设计态先验建议；施工前应结合控制点稳定性、仪器检校与现场通视条件复核。"
    )
    return suggestions


def _confidence_arg(value: str) -> float:
    import argparse
    from .ellipses import parse_confidence
    try:
        return parse_confidence(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def _design_k_text(confidence: Any) -> str:
    """Design (a-priori) 2-D ellipse factor sentence at the report's confidence level."""
    from .ellipses import conf_pct
    c = float(confidence) if confidence else 0.95
    a = 1.0 - c
    return f"{conf_pct(c)}% 二维椭圆系数 `k=sqrt(-2ln{a:g})={math.sqrt(-2.0 * math.log(a)):.6f}`。"


def _collect(
    project_path: Path | str,
    scenario: Optional[str],
    *,
    confidence: float,
    title: Optional[str],
    out_dir: Path,
    measured: str = "auto",
    measured_test: str = "w",
    measured_model: str = "separate",
    measured_zeta: str = "none",
    measured_tolerance: Optional[str] = None,
    closure_options: Optional[Mapping[str, Any]] = None,
    leveling_datum: Any = None,
    quasi_stable: Optional[Sequence[str]] = None,
    vce: Optional[str] = None,
    vce_params: Optional[Mapping[str, Any]] = None,
    reliability_alpha: Optional[float] = None,
    reliability_power: Optional[float] = None,
    joint_snooping: Optional[str] = None,
    repeats: Optional[Mapping[str, Any]] = None,
    max_remove: Optional[int] = None,
    basemap: Optional[str] = None,
    global_alpha: float = 0.05,
) -> Dict[str, Any]:
    from .measured import MeasuredDataError
    import math
    if not math.isfinite(global_alpha) or not (2**-53 < global_alpha < 0.5):
        raise MeasuredDataError("global_alpha 必须大于 1.11e-16 且小于 0.5")
    if max_remove is not None and (isinstance(max_remove, bool) or not isinstance(max_remove, int) or max_remove < 0):
        raise ValueError("max_remove 必须是非负整数或 None")
    project = load_project(project_path)
    selected_scenario = _select_scenario(project, scenario)
    options = {"confidence": float(confidence)}
    scenarios = list(project.get("scenarios") or [])

    results: Dict[str, Mapping[str, Any]] = {}
    errors: Dict[str, str] = {}
    for item in scenarios:
        sid = str(item["id"])
        try:
            results[sid] = get_or_compute_result(
                project_path, sid, options=options
            )
        except Exception as exc:  # 报告应容忍单个方案失败
            errors[sid] = str(exc)
    selected_id = str(selected_scenario["id"])
    if selected_id not in results:
        raise RuntimeError(f"方案 {selected_id!r} 计算结果失败：{errors.get(selected_id)}")
    selected = results[selected_id]
    selected_points = _scenario_points(project, selected_scenario)

    # 方案摘要（用于对比图/表）。
    summaries: Dict[str, Dict[str, Any]] = {}
    for item in scenarios:
        sid = str(item["id"])
        if sid in results:
            summaries[sid] = dict(results[sid].get("summary") or {})
        else:
            summaries[sid] = {
                "scenario_id": sid,
                "scenario_name": item.get("name"),
                "error": errors.get(sid, "计算失败"),
            }

    # 父子方案差异。
    comparison_rows: List[Dict[str, Any]] = []
    by_id = {str(item["id"]): item for item in scenarios}
    for item in scenarios:
        parent_id = item.get("parent_id")
        if not parent_id or parent_id not in results or str(item["id"]) not in results:
            continue
        parent = results[str(parent_id)]
        candidate = results[str(item["id"])]
        comparison_rows.append(
            {
                "relation": "parent",
                "parent": str(parent_id),
                "candidate": str(item["id"]),
                "text": _comparison_line(parent["summary"], candidate["summary"]),
            }
        )

    # 图件。
    assets_dir = out_dir / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)
    figures: List[Tuple[str, Path]] = []
    network_path = assets_dir / "design_network.png"
    if not ((selected.get("summary") or {}).get("component_errors") or {}).get("planar"):
        # (a planar part without its own datum, e.g. oriented only through GNSS, has no design ellipses)
        _figure_network(project_path, selected_id, selected, options, network_path)
        from .ellipses import conf_pct
        figures.append((f"网图与 {conf_pct(confidence)}% 误差椭圆", network_path))

    basemap_note = None
    if basemap:
        basemap_path = assets_dir / "design_basemap.png"
        basemap_note = _basemap_figure(project, str(basemap), basemap_path)
        if basemap_note.get("ok"):
            figures.append((f"影像底图（{basemap_note['label']}）", basemap_path))

    reliability_path = assets_dir / "design_reliability.png"
    try:
        _figure_reliability(selected, reliability_path)
        if reliability_path.exists():
            figures.append(("可靠性 r_i", reliability_path))
    except Exception:
        pass

    comparison_path = assets_dir / "design_scenario_comparison.png"
    try:
        _figure_comparison(list(summaries.values()), comparison_path)
        if comparison_path.exists():
            figures.append(("方案对比（最大点位中误差）", comparison_path))
    except Exception:
        pass

    visibility = list(selected_scenario.get("metadata", {}).get("visibility") or [])
    point_names = {str(item["name"]) for item in selected_points}
    visibility = [
        row
        for row in visibility
        if str(row.get("from")) in point_names and str(row.get("to")) in point_names
    ]
    visibility_path = assets_dir / "design_visibility.png"
    if visibility:
        try:
            _figure_visibility(visibility, visibility_path)
            if visibility_path.exists():
                figures.append(("通视最小净空", visibility_path))
        except Exception:
            pass

    hybrid_design, hybrid_design_note = None, None
    if measured_model == "hybrid":
        from .measured import MeasuredDataError, run_hybrid_design
        try:
            hybrid_design = run_hybrid_design(project_path, selected_id, zeta=measured_zeta, confidence=confidence)
        except MeasuredDataError as exc:
            hybrid_design_note = str(exc)
    measured_result, measured_note = _measured_for_report(project_path, selected_id, measured, measured_test,
                                                          measured_model, measured_zeta,
                                                          leveling_datum, quasi_stable, vce, vce_params,
                                                          reliability_alpha, reliability_power, joint_snooping, repeats, max_remove, global_alpha)
    if measured_result is not None:  # ellipses at the report's confidence level, tolerance checked at that level
        from .ellipses import apply_result_ellipse_options
        measured_result = apply_result_ellipse_options(measured_result, confidence, measured_tolerance)
    if measured_result is not None:
        measured_path = assets_dir / "measured_statistics.png"
        try:
            _figure_measured(measured_result, measured_path)
            if measured_path.exists():
                figures.append(("实测平差检验统计量", measured_path))
        except Exception:
            pass

    # 观测清单与可靠性行。
    reliability_map = _reliability_by_id(selected)
    observations = []
    for row in selected.get("observations") or []:
        enabled = True
        observations.append(row)
    # 采用快照中的完整观测清单（包含先验信息/观测值）。
    snap, _network = _snapshot_network(project_path, selected_id, options)
    obs_rows = []
    for row in snap["payload"].get("observations") or []:
        if not row.get("enabled", True):
            continue
        obs_rows.append(row)

    # 当前方案观测的可靠性信息按 id 对齐。
    obs_table_rows = []
    for index, row in enumerate(obs_rows, start=1):
        rel = reliability_map.get(str(row.get("id"))) or {}
        obs_table_rows.append(
            [
                index,
                KIND_LABELS.get(_kind(row), _kind(row)),
                _observation_text(row),
                _observation_prior(row),
                _observation_value(row),
                _fmt(rel.get("r_i"), 4),
            ]
        )

    # 点表。
    point_rows = []
    for row in selected.get("points") or []:
        metadata = next(
            (p for p in selected_points if str(p.get("name")) == str(row.get("name"))),
            {},
        )
        point_rows.append(
            [
                row.get("name"),
                ROLE_LABELS.get(str(row.get("role")), str(row.get("role"))),
                _fmt(row.get("E"), 3),
                _fmt(row.get("N"), 3),
                _fmt(metadata.get("elevation_m"), 2),
                _fmt(row.get("sigma_E_mm"), 3),
                _fmt(row.get("sigma_N_mm"), 3),
                _fmt(row.get("mp_mm"), 3),
                _fmt(row.get("ellipse", {}).get("a_m", 0.0) * 1000.0, 3),
                _fmt(row.get("ellipse", {}).get("b_m", 0.0) * 1000.0, 3),
                _fmt(row.get("ellipse", {}).get("azimuth_deg"), 2),
            ]
        )

    if not point_rows:  # no planar design (levelling / GNSS-only or hybrid design): list the scenario's points as given
        for p in selected_points:
            meta = p.get("metadata") or {}
            role = ("固定" if p.get("fixed") else "三维固定" if meta.get("fixed_3d") else
                    "高程固定" if meta.get("fixed_h") else "待定")
            point_rows.append([p.get("name"), role, _fmt(p.get("E"), 3), _fmt(p.get("N"), 3),
                               _fmt(p.get("elevation_m"), 2), "—", "—", "—", "—", "—", "—"])

    # 边表。
    edge_rows = []
    for row in selected.get("edges") or []:
        edge_rows.append(
            [
                row.get("label"),
                _fmt(row.get("length_m"), 3),
                _fmt(row.get("sigma_s_mm"), 3),
                row.get("ratio_text") or "—",
            ]
        )

    # 可靠性表。
    reliability_rows = []
    for row in selected.get("observations") or []:
        mdb_unit = row.get("mdb_unit")
        mdb = row.get("mdb")
        mdb_text = "∞" if mdb is None else (
            f"{float(mdb):.3f} mm" if mdb_unit == "mm" else f"{float(mdb):.3f}″"
        )
        reliability_rows.append(
            [
                row.get("label"),
                KIND_LABELS.get(_kind(row), _kind(row)),
                _fmt(row.get("r_i"), 4),
                mdb_text,
                _fmt(row.get("external_max_mm"), 3),
                row.get("external_point") or "—",
            ]
        )

    # 方案对比表。
    scenario_rows = []
    baseline_mp = float(
        next(
            (
                item.get("max_mp_mm")
                for item in summaries.values()
                if item.get("max_mp_mm") is not None
            ),
            0.0,
        )
    )
    for item in scenarios:
        sid = str(item["id"])
        summary = summaries.get(sid, {})
        scenario_rows.append(
            [
                sid,
                item.get("name"),
                f"v{item.get('version')}",
                item.get("parent_id") or "—",
                summary.get("n_observations", "—") if summary.get("n_points") else item.get("n_observations", "—"),
                _fmt(summary.get("max_mp_mm") if summary.get("n_points") else None, 3),
                _fmt(summary.get("min_r"), 4),
                _fmt(summary.get("max_mdb_arcsec"), 2),
                _ratio_text(summary.get("worst_relative")),
            ]
        )

    # 通视表。
    visibility_rows = []
    for row in visibility:
        status = "通视" if row.get("visible") else (
            "临界" if row.get("status") == "marginal" else "遮挡"
        )
        visibility_rows.append(
            [
                f"{row.get('from')}–{row.get('to')}",
                status,
                _fmt(row.get("distance_m"), 1),
                _fmt(row.get("min_clearance_m"), 2),
                _fmt(row.get("min_distance_m"), 1),
                str(row.get("samples", "—")),
            ]
        )

    suggestions = _build_suggestions(selected, selected_scenario, summaries, comparison_rows)
    title_text = title or default_report_title((selected.get("summary") or {}).get("network_kind"))
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    ellipse_figure, ellipse_scale = None, 1.0
    if measured_result is not None:
        from .ellipse_report import ellipse_svg, report_coords, result_ellipse_sets
        try:
            svg, ellipse_scale = ellipse_svg(result_ellipse_sets(measured_result),
                                             report_coords(measured_result, snap["payload"]))
            if svg:
                ellipse_figure = assets_dir / "measured_ellipses.svg"
                ellipse_figure.write_text(svg, encoding="utf-8")
        except Exception:  # the figure is optional; the tables are still written
            ellipse_figure = None
    from .ellipse_report import design_sets as _design_sets, ellipse_svg as _ellipse_svg, report_coords as _report_coords
    design_ellipse_sets = _design_sets(selected, hybrid_design, measured_tolerance, confidence)
    # pre-adjustment closure checks (levelling loops / routes, GNSS independent loops) of the stored values
    from .closures import ClosureError, closures_from_payload, normalize_closure_options
    copts = normalize_closure_options(closure_options)
    closures, closure_note = None, None
    try:
        closures = closures_from_payload(snap["payload"], grade=copts["grade"], a_mm=copts["a_mm"], b_ppm=copts["b_ppm"],
                                        gnss_rule=copts["gnss_rule"], terrain=copts["terrain"],
                                        leveling_standard=copts.get("leveling_standard", "gb12898"),
                                        gnss_grade=copts.get("gnss_grade"), edition=copts.get("edition") or "2024",
                                        max_async_n=copts.get("max_async_n"),
                                        mean_length_km=copts.get("mean_length_km"),
                                        infer_session=copts.get("infer_session", True),
                                        ring_sides=copts.get("ring_sides", "off"),
                                        traverse_check=bool(copts.get("traverse_check")),
                                        edm_check=bool(copts.get("edm_check")),
                                        **closure_inputs(project_path, selected_id, traverse_check=bool(copts.get("traverse_check")),
                                                         edm_check=bool(copts.get("edm_check")),
                                                         auto_pair=bool(copts.get("auto_pair"))))
    except (ClosureError, KeyError, TypeError, ValueError) as exc:  # never sink the whole report
        closure_note = f"闭合差无法检核：{exc}"
    design_figure, design_scale = None, 1.0
    if design_ellipse_sets:
        try:
            pts = list(selected.get("points") or []) + list((hybrid_design or {}).get("points") or [])
            svg, design_scale = _ellipse_svg(design_ellipse_sets, _report_coords({"points": pts}, snap["payload"]))
            if svg:
                design_figure = assets_dir / "design_ellipses.svg"
                design_figure.write_text(svg, encoding="utf-8")
        except Exception:  # optional figure
            design_figure = None
    return {
        "confidence": float(confidence),
        "design_ellipse_sets": design_ellipse_sets,
        "design_ellipse_figure": design_figure,
        "design_ellipse_scale": design_scale,
        "project": project,
        "project_path": str(project_path),
        "scenario": selected_scenario,
        "scenario_id": selected_id,
        "results": results,
        "selected": selected,
        "summaries": summaries,
        "errors": errors,
        "comparison_rows": comparison_rows,
        "figures": figures,
        "basemap": basemap_note,
        "measured": measured_result,
        "measured_note": measured_note,
        "ellipse_figure": ellipse_figure,
        "ellipse_scale": ellipse_scale,
        "hybrid_design": hybrid_design,
        "hybrid_design_note": hybrid_design_note,
        "observation_rows": obs_table_rows,
        "reduction_rows": _reduction_rows(project_path, selected_id),
        "closures": closures,
        "closure_note": closure_note,
        "closure_options": copts,
        "point_rows": point_rows,
        "edge_rows": edge_rows,
        "reliability_rows": reliability_rows,
        "scenario_rows": scenario_rows,
        "visibility_rows": visibility_rows,
        "visibility": visibility,
        "suggestions": suggestions,
        "snapshot": snap,
        "title": title_text,
        "generated_at": now,
        # options that change the report content but are not visible in the measured result (for §13)
        "repro_options": {"title": title, "measured_model": measured_model, "measured_zeta": measured_zeta,
                          "measured": measured, "measured_test": measured_test, "max_remove": max_remove,
                          "leveling_datum": leveling_datum,
                          "quasi_stable": [str(x) for x in quasi_stable or []],
                          "basemap": str(basemap) if basemap else None},
    }


def _reduction_rows(project_path: Any, scenario_id: str) -> List[List[Any]]:
    """Rows for observations carrying a ``metadata.reduction`` record (ctrlnet.reduction)."""
    from .store import get_scenario
    try:
        observations = get_scenario(project_path, scenario_id).get("observations") or []
    except Exception:
        return []
    rows: List[List[Any]] = []
    for o in observations:
        rec = (o.get("metadata") or {}).get("reduction")
        if not rec:
            continue
        kind = str(o.get("kind"))
        if kind == "distance":
            line = f"{o.get('from')}→{o.get('to')}"
            raw, new = rec.get("raw_value_m"), o.get("value_m")
            source = {"slope_zenith": "斜距+天顶距", "slope_heights": "斜距+高程", "horizontal": "平距"}.get(
                str(rec.get("input")), str(rec.get("input") or "—"))
            detail = (f"{source}；"
                      f"Δh {_fmt(rec.get('dh_m'), 3)} m；R {_fmt(rec.get('radius_m'), 0)} m；"
                      f"椭球/水准面弧长 {_fmt(rec.get('arc_m'), 4)} m；K {_fmt(rec.get('line_scale'), 9)}")
            rows.append([o.get("id"), "距离", line, _fmt(raw, 4) + " m", _fmt(new, 4) + " m",
                         _fmt(None if raw is None or new is None else (new - raw) * 1000.0, 1) + " mm", detail])
        else:
            key = "value_rad" if "raw_value_rad" in rec else "value_deg"
            raw, new = rec.get("raw_" + key), o.get(key)
            if kind == "angle":
                line = f"{o.get('backsight', o.get('rear'))}–{o.get('station')}–{o.get('foresight', o.get('front'))}"
            elif kind == "direction":
                line = f"{o.get('station')}→{o.get('target')}"
            else:
                line = f"{o.get('from')}→{o.get('to')}"
            unit = " rad" if key == "value_rad" else "°"
            rows.append([o.get("id"), KIND_LABELS.get(kind, kind), line, _fmt(raw, 8) + unit, _fmt(new, 8) + unit,
                         _fmt(rec.get("correction_arcsec"), 3) + "″", "t−T 弧弦改正" + ("（含 −γ）" if kind == "azimuth" else "")])
        surface = {"ellipsoid": "椭球面", "sealevel": "大地水准面（海平面）"}.get(str(rec.get("surface")), "—")
        rows[-1].append(f"{rec.get('crs') or '—'} / {surface}")
    return rows


def render_markdown(data: Mapping[str, Any]) -> str:
    project = data["project"]
    scenario = data["scenario"]
    selected = data["selected"]
    summary = selected.get("summary") or {}
    metadata = project.get("metadata") or {}
    terrain = metadata.get("terrain") or {}
    lines: List[str] = []
    lines.append(f"# {data['title']}")
    lines.append("")
    lines.append(
        f"> 工程：**{project.get('name')}**（`{project.get('id')}`）  "
    )
    lines.append(
        f"> 方案：**{scenario.get('name')}**（`{scenario.get('id')}`，v{scenario.get('version')}）  "
    )
    lines.append(
        f"> 快照：`{data['snapshot'].get('input_hash')}`  "
    )
    lines.append(
        f"> 引擎：ctrlnet {ENGINE_VERSION}；生成时间：{data['generated_at']}  "
    )
    if data.get("measured"):
        lines.append("> 第 1–10 节为设计态/先验精度；第 12 节为观测值的实测平差（残差、单位权方差与粗差探测）。")
    else:
        lines.append("> 本报告为设计态/先验精度，不含实测残差与单位权方差估计。")
    lines.append("")

    # 1. 工程概况
    lines.append("## 1. 工程概况")
    lines.append("")
    lines.append(
        f"- 工程名称：{project.get('name')}；CRS：{project.get('crs') or '未指定'}；"
        f"方案版本：v{scenario.get('version')}；父方案：{scenario.get('parent_id') or '无'}。"
    )
    n_obs_rows = len(data["observation_rows"])
    kinds: Dict[str, int] = {}
    for row in data["observation_rows"]:
        kinds[str(row[1])] = kinds.get(str(row[1]), 0) + 1
    kinds_text = "、".join(f"{k} {v}" for k, v in kinds.items())
    if summary.get("n_points"):
        lines.append(
            f"- 方案点数 {summary.get('n_points', 0)}（固定 {summary.get('n_fixed', 0)}），"
            f"观测数 {summary.get('n_observations', 0)}，参数数 {summary.get('n_params', 0)}，"
            f"秩 {summary.get('rank', 0)}，冗余数 {summary.get('redundancy', 0)}，"
            f"条件数 {_fmt(summary.get('condition_number'), 3)}。"
        )
        if n_obs_rows != summary.get("n_observations"):
            lines.append(f"- 方案共 {n_obs_rows} 条观测（{kinds_text}）；上行为其中平面部分的设计统计。")
    else:  # no planar design solution: count from the scenario itself
        n_fixed = sum(1 for r in data["point_rows"] if "固定" in str(r[1]))
        lines.append(
            f"- 方案点数 {len(data['point_rows'])}（含固定/约束 {n_fixed}），"
            f"观测数 {n_obs_rows}" + (f"（{kinds_text}）" if kinds_text else "") +
            "；无平面设计解，参数数/秩/冗余数见 §5 各分量与联合设计。"
        )
    if terrain:
        dem = terrain.get("dem") or {}
        analysis = terrain.get("analysis") or {}
        lines.append(
            f"- DEM：{dem.get('path', '—')}，{dem.get('crs', '—')}，"
            f"{dem.get('resolution_m') or '—'} m，来源 {dem.get('source') or '—'}，"
            f"垂直基准 {dem.get('vertical_datum') or '—'}。"
        )
        lines.append(
            f"- 通视参数：k={_fmt(analysis.get('k'), 3)}，R={_fmt(analysis.get('R_m'), 0)} m，"
            f"仪器高/目标高 {_fmt(analysis.get('instrument_height_m'), 2)}/"
            f"{_fmt(analysis.get('target_height_m'), 2)} m。"
        )
    lines.append(
        f"- 方案说明：{scenario.get('description') or '—'}"
    )
    lines.append("")
    transforms = list(((project.get("metadata") or {}).get("datum_transformations")) or [])
    if transforms:
        lines.append("### 1.1 坐标基准转换记录")
        lines.append("")
        lines.append("本工程坐标经坐标基准转换得到（Helmert 参数按 EPSG/IOGP GN7-2 定义；格网改正按 PROJ hgridshift 算法）：")
        lines.append("")
        rows = []
        for rec in transforms:
            if rec.get("kind") == "grid_shift":
                g = rec.get("grid") or {}
                used = "、".join(f"{k} {v} 点" for k, v in (g.get("subgrids_used") or {}).items()) or "—"
                systems = f"{g.get('system_from') or '?'} → {g.get('system_to') or '?'}" if (g.get("system_from") or g.get("system_to")) else ""
                rows.append([str(rec.get("at") or "—"),
                             f"水平格网改正 {g.get('name') or '—'}（{'NTv2' if g.get('format') == 'ntv2' else 'GeoTIFF'}，"
                             f"文件 {g.get('file') or '—'}，SHA-256 {str(g.get('sha256') or '')[:12]}…）",
                             f"所用子格网：{used}" + (f"；{systems}" if systems else "") + "；高程不变",
                             "正算" if rec.get("direction") == "forward" else "反算（迭代）",
                             f"{rec.get('source_crs') or '—'} → {rec.get('target_crs') or '—'}",
                             f"{rec.get('points')} 点 / {rec.get('gnss3d_baselines')} 条 GNSS 基线"])
                continue
            h = rec.get("helmert") or {}
            par = (f"tX {_fmt(h.get('tx'), 4)} / tY {_fmt(h.get('ty'), 4)} / tZ {_fmt(h.get('tz'), 4)} m；"
                   f"rX {_fmt(h.get('rx'), 5)} / rY {_fmt(h.get('ry'), 5)} / rZ {_fmt(h.get('rz'), 5)}″；dS {_fmt(h.get('ds'), 5)} ppm")
            direction = "正算" if rec.get("direction") == "forward" else f"反算（{rec.get('reverse_method')}）"
            lib = rec.get("library") or {}
            method = str(h.get("method") or "—")
            if lib:
                method = (f"{lib.get('epsg')} {lib.get('name')}（内置参数库；{(lib.get('provenance') or {}).get('source', '')}，"
                          f"精度 {lib.get('accuracy_m')} m）；{method}")
            rows.append([str(rec.get("at") or "—"), method, par,
                         direction + ("，严密旋转" if rec.get("exact_rotation") else "，小角旋转"),
                         f"{rec.get('source_crs') or '—'} → {rec.get('target_crs') or '—'}",
                         f"{rec.get('points')} 点 / {rec.get('gnss3d_baselines')} 条 GNSS 基线"])
        lines.append(_md_table(["时间（UTC）", "方法", "参数", "方向", "CRS", "对象"], rows,
                               ["---", "---", "---", "---", "---", "---"]))
        lines.append("")

    # 2. 点与观测清单
    lines.append("## 2. 点与观测清单")
    lines.append("")
    lines.append("### 2.1 控制点")
    lines.append("")
    if data["point_rows"]:
        lines.append(
            _md_table(
                ["点", "角色", "E/m", "N/m", "高程/m", "σE/mm", "σN/mm", "mp/mm", "a/mm", "b/mm", "方位/°"],
                data["point_rows"],
                ["---", "---", "---:", "---:", "---:", "---:", "---:", "---:", "---:", "---:", "---:"],
            )
        )
    else:
        lines.append("方案没有点。")
    lines.append("")
    lines.append("### 2.2 观测清单")
    lines.append("")
    if data["observation_rows"]:
        lines.append(
            _md_table(
                ["#", "类型", "观测", "先验精度", "观测值", "r_i"],
                data["observation_rows"],
                ["---:", "---", "---", "---", "---:", "---:"],
            )
        )
    else:
        lines.append("方案没有启用的观测。")
    lines.append("")
    if data.get("reduction_rows"):
        lines.append("### 2.3 观测归算至投影面")
        lines.append("")
        lines.append("外业原始观测已按 `ctrlnet.reduction` 归算：斜距 →（天顶距 + 折光 k 或两端高程）→ 椭球面/大地水准面弧长 "
                     "→ 乘线尺度比 K（投影弦长/大地线长）；方向/角度加弧弦改正 δ = T − t。平差使用归算后的值。")
        lines.append("")
        lines.append(_md_table(["id", "类型", "观测", "原始值", "归算值", "改正", "说明", "CRS / 基准面"],
                               data["reduction_rows"], ["---", "---", "---", "---:", "---:", "---:", "---", "---"]))
        lines.append("")

    # 3. 先验精度模型
    lines.append("## 3. 先验精度模型")
    lines.append("")
    lines.append(
        "- 距离：`σ_s = sqrt(a² + (b·10⁻⁶·s)²)`，单位 m；默认 a=2 mm、b=2 ppm。"
    )
    lines.append("- 角度/方向：按角秒输入，内部转为弧度；默认 1.0″。")
    kinds_present = {str(r[1]) for r in data["observation_rows"]}
    if "水准高差" in kinds_present:
        lines.append("- 水准高差：`σ = c·√L`（c 为每千米中误差 mm/√km，L 为路线长 km），或直接给定 σ（mm）；"
                     "观测清单列出每条观测实际采用的先验。")
    if "GNSS 三维基线" in kinds_present:
        lines.append("- GNSS 三维基线：以基线向量 (ΔX, ΔY, ΔZ) 的 3×3 协方差为先验（可含站间/基线间相关，"
                     "见 §12 的相关性说明）；观测清单列出 σX/σY/σZ。")
    lines.append(
        "- 随机模型：对角权阵，设计态 `σ0=1`；`Cx=(AᵀQl⁻¹A)⁺`，"
        "固定点协方差为 0。"
    )
    lines.append(
        f"- 置信水平：{_fmt(data.get('confidence') or summary.get('confidence'), 3)}；"
        + _design_k_text(data.get("confidence") or summary.get("confidence"))
    )
    lines.append("")

    # 4. 基准
    datum = selected.get("datum") or {}
    lines.append("## 4. 基准")
    lines.append("")
    if datum.get("kind") in (None, "none") and not summary.get("n_points"):
        lines.append("- 平面设计基准：无（本方案没有可单独求解的平面设计）；联合/分网平差的基准见 §5 与 §12。")
    else:
        lines.append(f"- 基准类型：{datum.get('kind')}（{datum.get('summary')}）。")
    if summary.get("n_points"):
        lines.append(
            "- 固定点：" + ("、".join(datum.get("fixed_points") or []) or "无（自由网/加权基准）") + "。"
        )
        lines.append(
            f"- 参数顺序：{'、'.join(selected.get('network', {}).get('parameter_order') or []) or '—'}。"
        )
    lines.append("")

    # 5. 点位精度
    lines.append("## 5. 点位精度与误差椭圆")
    lines.append("")
    if summary.get("n_points"):
        lines.append(
            _md_table(
                ["点", "角色", "E/m", "N/m", "高程/m", "σE/mm", "σN/mm", "mp/mm", "a/mm", "b/mm", "方位/°"],
                data["point_rows"],
                ["---", "---", "---:", "---:", "---:", "---:", "---:", "---:", "---:", "---:", "---:"],
            )
        )
        lines.append("")
        lines.append(
            f"最弱点：{'、'.join(summary.get('weakest_points') or []) or '—'}；"
            f"最大点位中误差 {_fmt(summary.get('max_mp_mm'), 3)} mm。"
        )
        lines.append("")
    else:
        lines += ["本方案没有可单独求解的平面设计，点位精度见下面的分量设计 / 联合设计精度（点的坐标与角色见 §2.1）。", ""]
    planar_error = (summary.get("component_errors") or {}).get("planar")
    if planar_error:
        lines += [f"平面部分无法单独计算设计精度：{planar_error}"
                  + ("。" if data.get("hybrid_design") else "（平面观测仅通过 GNSS 定向时请用联合平差 `--model hybrid`）。"), ""]
    lines.extend(_component_design_lines(selected.get("components") or {}))
    if data.get("hybrid_design") or data.get("hybrid_design_note"):
        from .hybrid import hybrid_design_markdown
        start = max(i for i, line in enumerate(lines) if line.startswith("## 5."))
        k = sum(1 for line in lines[start:] if line.startswith("### 5.")) + 1
        lines += [f"### 5.{k} 联合设计精度（平面 + 水准 + GNSS 三维同一法方程）", ""]
        if data.get("hybrid_design"):
            lines += hybrid_design_markdown(data["hybrid_design"], heading="####")
        else:
            lines += [f"无法计算：{data['hybrid_design_note']}", ""]
    if data.get("design_ellipse_sets"):
        from .ellipse_report import ellipse_markdown
        start = max(i for i, line in enumerate(lines) if line.startswith("## 5."))
        k = sum(1 for line in lines[start:] if line.startswith("### 5.")) + 1
        figure = None
        if data.get("design_ellipse_figure"):
            figure = os.path.relpath(data["design_ellipse_figure"],
                                     data.get("out_dir") or Path(data["design_ellipse_figure"]).parent.parent).replace(os.sep, "/")
        while lines and lines[-1] == "":
            lines.pop()
        lines += [""] + ellipse_markdown(data["design_ellipse_sets"], f"### 5.{k} 先验误差椭圆与相对精度（设计，σ0 = 1）",
                                         figure, float(data.get("design_ellipse_scale") or 1.0), a_priori=True)

    # 6. 边相对精度
    lines.append("## 6. 边相对精度")
    lines.append("")
    if data["edge_rows"]:
        lines.append(
            _md_table(
                ["边", "边长/m", "σs/mm", "相对精度"],
                data["edge_rows"],
                ["---", "---:", "---:", "---:"],
            )
        )
        lines.append("")
        lines.append(
            f"最弱边：{'、'.join(summary.get('weakest_edges') or []) or '—'}；"
            f"最弱相对精度 {_ratio_text(summary.get('worst_relative'))}。"
        )
    else:
        lines.append("本方案没有可单独求解的平面设计，无边相对精度；联合设计的相对精度见 §5 的联合设计精度（如有）与 §12 的误差椭圆与相对精度（如已做实测平差）。")
    lines.append("")

    # 7. 可靠性
    lines.append("## 7. 可靠性（r_i / MDB / 外部）")
    lines.append("")
    rel = selected.get("reliability") or {}
    import math
    lam = rel.get("lambda0")
    try:
        d0 = math.sqrt(float(lam)) if lam is not None else None
    except (TypeError, ValueError):
        d0 = None
    if not data["reliability_rows"]:
        lines.append("方案没有观测，无可靠性指标。" if not data["observation_rows"] else
                     "本方案没有可单独求解的平面设计，无平面可靠性；水准 / GNSS 观测的 r_i 见 §2.2，"
                     "联合设计的可靠性见 §5 联合设计精度，实测的可靠性（MDB、外部可靠性）见 §12。")
        lines.append("")
    else:
        if lam is not None:
            lines.append(
                f"- λ0={_fmt(lam, 6)}，δ0={_fmt(d0, 3)}，α={_fmt(rel.get('alpha'), 3)}，"
                f"power={_fmt(rel.get('power'), 2)}；Σr_i={_fmt(rel.get('trace_r'), 6)}，"
                f"期望冗余数={rel.get('expected_redundancy', '—')}。"
                " 设计默认 α=0.05、功效 0.80（λ0=7.849）。Baarda 1968 数据探测常用 α0=0.001、功效 0.80"
                "（圆整值 δ0=4.13，λ0=17.075）；实测平差的可靠性采用后者。"
            )
            lines.append(
                f"- min r_i={_fmt(rel.get('min_r'), 4)}；max MDB={_fmt(rel.get('max_mdb_arcsec'), 3)}″；"
                f"外部可靠性最大分量={_fmt(rel.get('max_external_mm'), 3)} mm。"
            )
        else:
            lines.append("- 本方案没有可单独求解的平面设计，下表为水准 / GNSS 分量观测的设计态可靠性"
                         "（设计默认 α=0.05、功效 0.80；MDB 的单位见各行）。")
        lines.append("")
        lines.append(
            _md_table(
                ["观测", "类型", "r_i", "MDB", "外部最大影响/mm", "影响点"],
                data["reliability_rows"],
                ["---", "---", "---:", "---:", "---:", "---"],
            )
        )
        lines.append("")

    # 8. 方案对比
    lines.append("## 8. 方案对比")
    lines.append("")
    lines.append(
        _md_table(
            ["方案", "名称", "版本", "父方案", "观测数", "max mp/mm", "min r_i", "max MDB/″", "最弱边相对精度"],
            data["scenario_rows"],
            ["---", "---", "---", "---", "---:", "---:", "---:", "---:", "---:"],
        )
    )
    lines.append("")
    if data["comparison_rows"]:
        for row in data["comparison_rows"]:
            lines.append(f"- {row['parent']} → {row['candidate']}：{row['text']}。")
    else:
        lines.append("- 本工程没有通过 `parent_id` 关联的可比方案对。")
    if data["errors"]:
        lines.append("")
        lines.append("计算失败/跳过的方案：")
        for sid, message in data["errors"].items():
            lines.append(f"- `{sid}`：{message}")
    lines.append("")
    lines.append(
        "> 注意：不同点集/基准的方案之间只做指标展示，不应当直接比较绝对精度；"
        "父子方案对才具有可比性。"
    )
    lines.append("")

    # 9. 优化建议
    lines.append("## 9. 优化建议")
    lines.append("")
    for suggestion in data["suggestions"]:
        lines.append(f"- {suggestion}")
    lines.append("")

    # 10. 通视结果
    lines.append("## 10. 通视结果")
    lines.append("")
    if data["visibility_rows"]:
        visible = sum(1 for row in data["visibility"] if row.get("visible"))
        lines.append(
            f"本方案共 {len(data['visibility'])} 对点，通视 {visible} 对，"
            f"遮挡/临界 {len(data['visibility']) - visible} 对。"
        )
        lines.append("")
        lines.append(
            _md_table(
                ["点对", "状态", "平距/m", "最小净空/m", "最小位置/m", "采样点"],
                data["visibility_rows"],
                ["---", "---", "---:", "---:", "---:", "---:"],
            )
        )
    else:
        lines.append("本方案未配置 DEM 通视元数据（或点集与通视结果不匹配）。")
    lines.append("")

    # 11. 图表
    lines.append("## 11. 图表")
    lines.append("")
    for caption, path in data["figures"]:
        rel_path = os.path.relpath(path, data.get("out_dir") or path.parent.parent)
        rel_path = rel_path.replace(os.sep, "/")
        lines.append(f"![{caption}]({rel_path})")
        lines.append("")
        lines.append(f"*图：{caption}*")
        lines.append("")
    lines.extend(_basemap_markdown(data.get("basemap")))

    # 12. 实测平差
    lines.extend(_measured_markdown(data))

    # 13. 复现
    while lines and lines[-1] != "":
        lines.append("")
    lines.append("## 13. 复现与数据版本")
    lines.append("")
    lines.append("```bash")
    lines.append(
        f".venv/bin/python -m ctrlnet.report --project {data['project_path']} "
        f"--scenario {data['scenario_id']} --out outputs/report"
        + _repro_basic_args(data)
        + _repro_hybrid_args(data)
        + _reliability_arg(data.get("measured"))
        + _vce_arg(data.get("measured"))
        + _tolerance_arg(data.get("measured"))
        + _closure_args(data)
        + _repro_confidence(data)
    )
    lines.append("```")
    lines.append("")
    lines.append(
        f"- 快照哈希：`{data['snapshot'].get('input_hash')}`；"
        f"快照 ID：`{data['snapshot'].get('id')}`。"
    )
    lines.append(
        f"- 引擎版本：ctrlnet {ENGINE_VERSION}；schema {data['snapshot'].get('schema_version')}。"
    )
    lines.append(f"- 结果按 `input_hash` 缓存在工程文件 `{data['project_path']}` 的 `results` 表。")
    lines.append("")
    return "\n".join(_normalize_negative_zero(lines))


_NEG_ZERO = re.compile(r"(?<![\d.\w])-(0\.0+)(?![\d.])")


def _normalize_negative_zero(lines: Sequence[str]) -> List[str]:
    """A value that rounds to zero is printed without a sign ("-0.00" → "0.00"); code blocks are left alone."""
    out: List[str] = []
    in_code = False
    for line in lines:
        if line.startswith("```"):
            in_code = not in_code
        out.append(line if in_code else _NEG_ZERO.sub(r"\1", line))
    return out


MEASURED_TABLE_LIMIT = 40


def _component_design_lines(components: Mapping[str, Any]) -> List[str]:
    """Design (a-priori) precision of levelling / 3-D GNSS sub-networks stored in the design result."""
    lines: List[str] = []
    k = 1
    for kind, comp in components.items():
        if comp.get("error"):
            label = "水准网高程精度" if kind == "leveling" else "GNSS 三维点位精度"
            lines += [f"### 5.{k} {label}（设计）", "", f"无法计算：{comp['error']}", ""]
            k += 1
    components = {kind: comp for kind, comp in components.items() if not comp.get("error")}
    lev = components.get("leveling")
    if lev:
        rows = [[p["name"], "固定" if p["fixed"] else "待定", _fmt(p.get("sigma_H_mm"), 3)] for p in lev["points"]]
        lines += [f"### 5.{k} 水准网高程精度（设计，先验 σ0 = 1）", "",
                  f"多余观测 {lev['dof']}；最大高程中误差 {_fmt(lev.get('max_sigma_H_mm'), 3)} mm。", "",
                  _md_table(["点", "角色", "σH/mm"], rows, ["---", "---", "---:"]), ""]
        k += 1
    gps = components.get("gnss3d")
    if gps:
        rows = [[p["name"], "固定" if p["fixed"] else "待定",
                 "/".join(_fmt(v, 2) for v in p.get("sigma_XYZ_mm") or []) or "—",
                 "/".join(_fmt(v, 2) for v in p.get("sigma_ENU_mm") or []) or "—"] for p in gps["points"]]
        lines += [f"### 5.{k} GNSS 三维点位精度（设计，先验 σ0 = 1）", "",
                  f"多余观测 {gps['dof']}；最大三维中误差 {_fmt(gps.get('max_sigma_3d_mm'), 3)} mm。", "",
                  _md_table(["点", "角色", "σX/σY/σZ (mm)", "σE/σN/σU (mm)"], rows, ["---", "---", "---:", "---:"]), ""]
    return lines


def _basemap_markdown(note: Optional[Mapping[str, Any]]) -> List[str]:
    """§11 text for the report basemap: the source's attribution (required by its terms) or why it is missing."""
    if not note:
        return []
    if not note.get("ok"):
        return [f"> 底图 `{note.get('id')}` 未能加入本报告：{note.get('error', '未知原因')}。其余内容不受影响。", ""]
    lines = [f"**底图来源与署名**：{note.get('label')}；署名：{note.get('attribution')}"
             + (f"；条款：<{note['terms_url']}>" if note.get("terms_url") else "") + "。",
             f"底图为 Web 墨卡托 (EPSG:3857) 第 {note.get('zoom')} 级共 {note.get('tiles')} 块瓦片"
             f"（成功 {note.get('loaded')} 块），仅用于本报告图件，没有批量下载或另存离线副本。"]
    if note.get("failures"):
        lines.append("部分瓦片失败（" + "、".join(f"{k}×{v}" for k, v in sorted(note["failures"].items())) + "），底图上对应位置为空白。")
    if note.get("builtin"):
        lines.append("该来源是公共在线服务，其使用条款由使用者自行确认。")
    return [" ".join(lines[:1]), "", *lines[1:], ""]


def _repro_basic_args(data: Mapping[str, Any]) -> str:
    """CLI options that change what the report contains but leave no trace in the result itself."""
    import shlex
    o = data.get("repro_options") or {}
    out = ""
    if o.get("title"):
        out += f" --title {shlex.quote(str(o['title']))}"
    if o.get("measured") in ("on", "off"):
        out += f" --measured {o['measured']}"
    if o.get("measured_test") not in (None, "w"):
        out += f" --measured-test {o['measured_test']}"
    if o.get("max_remove") is not None:
        out += f" --measured-max-remove {o['max_remove']}"
    if o.get("leveling_datum"):
        out += f" --leveling-datum {shlex.quote(str(o['leveling_datum']))}"
    if o.get("quasi_stable"):
        out += f" --quasi-stable {shlex.quote(','.join(o['quasi_stable']))}"
    if o.get("basemap"):
        out += f" --basemap {shlex.quote(str(o['basemap']))}"
    return out


def _repro_hybrid_args(data: Mapping[str, Any]) -> str:
    o = data.get("repro_options") or {}
    if o.get("measured_model") == "hybrid" or (data.get("measured") or {}).get("network_type") == "hybrid":
        zeta = (data.get("measured") or {}).get("zeta_model") or o.get("measured_zeta") or "none"
        return f" --measured-model hybrid --measured-zeta {zeta}"
    return ""


def _repro_confidence(data: Mapping[str, Any]) -> str:
    from .ellipses import conf_pct
    c = data.get("confidence") or ((data.get("selected") or {}).get("summary") or {}).get("confidence")
    return f" --confidence {conf_pct(c)}" if c and abs(float(c) - 0.95) > 1e-12 else ""


def _tolerance_arg(result: Optional[Mapping[str, Any]]) -> str:
    from .ellipse_report import result_ellipse_sets
    tol = next((e["tolerance"] for _n, e in result_ellipse_sets(result) if e.get("tolerance")), None)
    return f" --measured-tolerance {tol['c_mm']:g}mm+{tol['ppm']:g}ppm" if tol else ""


def _closure_args(data: Mapping[str, Any]) -> str:
    o = data.get("closure_options") or {}
    out = ""
    if (data.get("closures") or {}).get("networks"):
        nets = {n["network"] for n in data["closures"]["networks"]}
        if "leveling" in nets and str(o.get("grade", "3")) != "3":
            out += f" --closure-grade {o['grade']}"
        if "gnss3d" in nets and (o.get("a_mm", 10.0) != 10.0 or o.get("b_ppm", 5.0) != 5.0):
            out += f" --gnss-a {o['a_mm']:g} --gnss-b {o['b_ppm']:g}"
        if "gnss3d" in nets and o.get("gnss_rule", "gb18314") != "gb18314":
            out += f" --gnss-rule {o['gnss_rule']}"
        if "leveling" in nets and o.get("terrain", "plain") != "plain":
            out += f" --terrain {o['terrain']}"
        if "leveling" in nets and o.get("leveling_standard", "gb12898") not in ("gb12898", "", None):
            out += f" --leveling-standard {o['leveling_standard']}"
        if "gnss3d" in nets and o.get("ring_sides", "off") not in ("off", "", None):
            out += f" --gnss-ring-sides {o['ring_sides']}"
        if "traverse" in nets:
            out += " --traverse-check"
        if nets & {"ranging", "trig_height", "gnss_height"} or o.get("edm_check"):
            out += " --edm-check"
        if o.get("auto_pair"):
            out += " --auto-pair"
        if "gnss3d" in nets and o.get("gnss_grade"):
            out += f" --gnss-grade {o['gnss_grade']}"
        if "gnss3d" in nets and o.get("edition") and o.get("edition") != "2024":
            out += f" --edition {o['edition']}"
        if "gnss3d" in nets and o.get("max_async_n"):
            out += f" --max-async-n {o['max_async_n']}"
        if "gnss3d" in nets and o.get("mean_length_km"):
            out += f" --mean-length-km {o['mean_length_km']:g}"
    return out


def _measured_markdown(data: Mapping[str, Any]) -> List[str]:
    lines = _measured_markdown_with_ellipses(data)
    return _append_closures(lines, data)


def _section_numbers(lines: Sequence[str]) -> List[int]:
    return [int(m.group(1)) for line in lines for m in [re.match(r"### 12\.(\d+) ", line)] if m]


def _append_closures(lines: List[str], data: Mapping[str, Any]) -> List[str]:
    """§12.n 闭合差检核（平差前）: only when the scenario has levelling or 3-D GNSS observations."""
    res, note = data.get("closures"), data.get("closure_note")
    if not note and not (res and res.get("networks")):
        return lines
    while lines and lines[-1] == "":
        lines.pop()
    head = f"### 12.{max(_section_numbers(lines), default=0) + 1} 闭合差检核（平差前）"
    if note:
        return lines + ["", head, "", note, ""]
    from .closures import closures_markdown
    body = closures_markdown(res, heading="###").splitlines()
    body = [line.replace("### 水准网", "#### 水准网").replace("### GNSS", "#### GNSS") if line.startswith("### ") else line
            for line in body[1:]]  # drop the generic title, demote the network headings
    intro = ("外业观测值在平差前的闭合差：水准环 / 附合路线 / 往返测段按 ±k√L，GNSS 独立环 / 附合路线 / 重复基线按"
             " GB/T 18314（见 docs/field_io.md）。闭合差只用观测值和已知点，与平差模型无关。")
    return lines + ["", head, "", intro] + body


def _append_repeats(lines: List[str], data: Mapping[str, Any]) -> List[str]:
    """§12.n 往返 / 对向 / 重复观测: only when the measured run was asked to handle repeats."""
    rep = (data.get("measured") or {}).get("repeats")
    if not rep:
        return lines
    from .repeats import repeats_markdown
    while lines and lines[-1] == "":
        lines.pop()
    head = f"### 12.{max(_section_numbers(lines), default=0) + 1} 往返 / 对向 / 重复观测"
    return lines + [""] + [head] + repeats_markdown(rep, "####")[1:] + [""]


def _measured_markdown_with_ellipses(data: Mapping[str, Any]) -> List[str]:
    return _append_repeats(_measured_markdown_with_ellipses_base(data), data)


def _measured_markdown_with_ellipses_base(data: Mapping[str, Any]) -> List[str]:
    lines = _measured_markdown_body(data)
    from .ellipse_report import ellipse_markdown, result_ellipse_sets
    sets = result_ellipse_sets(data.get("measured"))
    if not sets:
        return lines
    nums = _section_numbers(lines)
    figure = None
    if data.get("ellipse_figure"):
        figure = os.path.relpath(data["ellipse_figure"], data.get("out_dir") or Path(data["ellipse_figure"]).parent.parent)
        figure = figure.replace(os.sep, "/")
    while lines and lines[-1] == "":
        lines.pop()
    return lines + [""] + ellipse_markdown(sets, f"### 12.{max(nums, default=0) + 1} 误差椭圆与相对精度", figure,
                                           float(data.get("ellipse_scale") or 1.0))


def _measured_markdown_body(data: Mapping[str, Any]) -> List[str]:
    lines = ["## 12. 实测平差与粗差探测", ""]
    result = data.get("measured")
    if not result:
        lines += [str(data.get("measured_note") or "未做实测平差。"), ""]
        return lines
    if result.get("network_type") == "hybrid":
        from .hybrid import hybrid_report_markdown
        body = hybrid_report_markdown(result).splitlines()
        lines += ["平面、水准与 GNSS 三维观测在同一最小二乘解中联合平差（共同未知数 E/N/h 与高程异常 ζ）。", ""]
        n = 0
        for line in body[1:]:  # drop the standalone title
            if line.startswith("## "):
                n += 1
                line = f"### 12.{n} {line[3:]}"
            lines.append(line)
        return lines + [""]
    types = result.get("network_types") or ["planar"]
    if "planar" not in types:
        lines += [f"方案只含{'、'.join(COMPONENT_LABELS.get(t, t) for t in types)}观测，各网分别平差（无共同未知数）。", ""]
        return lines + _component_sections(result, 1)
    lines += _planar_measured_lines(result)
    if result.get("components"):
        lines += _component_sections(result, 3)
    return lines


COMPONENT_LABELS = {"planar": "平面", "leveling": "水准", "gnss3d": "GNSS 三维基线"}


def _component_sections(result: Mapping[str, Any], first: int) -> List[str]:
    from .measured_networks import component_markdown

    lines: List[str] = []
    for k, comp in enumerate(result.get("components") or []):
        label = COMPONENT_LABELS.get(comp.get("network_type"), comp.get("network_type"))
        lines += [f"### 12.{first + k} {label}网", ""] + component_markdown(comp, "####")
    return lines


def _planar_measured_lines(result: Mapping[str, Any]) -> List[str]:
    lines: List[str] = []
    g0, g = result["global_test_initial"], result["global_test"]
    sn = result["snooping"]
    test_name = "Baarda w" if sn["test"] == "w" else "Pope τ"
    lines.append(
        f"- 引擎：{result['engine']}；基准：{result['datum']}；"
        f"{'收敛' if result['converged'] else '未收敛'}（{result['iterations']} 次迭代）。"
    )
    lines.append(
        f"- 观测 {result['n_observations']}（参与 {result['n_active']}），未知数 {result['n_unknowns']}，"
        f"多余观测 {result['dof']}；先验 σ0 = 1，验后 σ̂0 = {_fmt(result['sigma0_hat'], 3)}"
        f"（单位权方差 {_fmt((result['sigma0_hat'] or 0.0) ** 2, 4)}）。"
    )
    def verdict(gt: Mapping[str, Any]) -> str:
        return "通过" if gt["passed"] else "拒绝"
    lines.append(
        f"- χ² 整体检验（α = {g['alpha']}，单侧上限）：剔除前 {_fmt(g0['statistic'], 2)} / 临界 {_fmt(g0['critical_value'], 2)}"
        f"（{verdict(g0)}）；最终 {_fmt(g['statistic'], 2)} / 临界 {_fmt(g['critical_value'], 2)}（{verdict(g)}）。"
    )
    removed = ", ".join(sn["removed"]) if sn["removed"] else "无"
    lines.append(
        f"- 数据探测：{test_name}，α = {sn['alpha']}，临界值 {_fmt(sn['critical_value'], 2)}；剔除：{removed}"
        + ("（探测因剔除上限或可解性保护停止）" if sn.get("stopped_by_limit") else "") + "。"
    )
    if result.get("robust"):
        rb = result["robust"]
        par = (f"k0 = {rb['k0']:g}, k1 = {rb['k1']:g}" if rb.get("k0") is not None
               else (f"c = {rb['c']:g}" if rb.get("c") is not None else ""))
        cmp_ = rb.get("comparison") or {}
        lines.append(f"- 稳健估计 {rb['method']}（{par}）：迭代 {rb.get('n_iterations', '—')} 次，淘汰 {', '.join(rb['outliers']) or '无'}；"
                     f"降权 {', '.join(rb.get('downweighted') or rb.get('suspected') or []) or '无'}；σ̂0 = {_fmt(rb['sigma0_hat'], 3)}"
                     + (f"；与 Baarda 剔除{'一致' if cmp_.get('agree') else '不一致'}" if cmp_ else "") + "。")
    if result["dof"] > 0 and (result["sigma0_hat"] or 0.0) < 1e-6:
        lines.append("")
        lines.append("> 注意：残差≈0，观测值与工程坐标完全一致，可能是由坐标反算的设计值而非外业实测值；以下统计无检验意义。")
    lines.append("")
    lines.append("### 12.1 平差坐标")
    lines.append("")
    point_rows = []
    for p in result["points"]:
        point_rows.append([p["name"], "是" if p["fixed"] else "", f"{p['E']:.4f}", f"{p['N']:.4f}",
                           _fmt(p.get("dE_mm"), 2), _fmt(p.get("dN_mm"), 2), _fmt(p.get("sigma_E_mm"), 2),
                           _fmt(p.get("sigma_N_mm"), 2)])
    lines.append(_md_table(["点", "固定", "E (m)", "N (m)", "ΔE (mm)", "ΔN (mm)", "σE (mm)", "σN (mm)"], point_rows,
                           ["---", "---", "---:", "---:", "---:", "---:", "---:", "---:"]))
    lines.append("")
    lines.append("ΔE/ΔN = 平差坐标 − 工程中存储的近似坐标；σ 为验后（乘 σ̂0）。")
    lines.append("")
    lines.append("### 12.2 观测残差与检验")
    lines.append("")
    obs = list(result["observations"])
    def stat_of(o: Mapping[str, Any]) -> float:
        v = o.get("statistic") if o.get("statistic") is not None else o.get("statistic_at_removal")
        return abs(float(v)) if v is not None else -1.0
    shown = obs
    if len(obs) > MEASURED_TABLE_LIMIT:
        priority = sorted(obs, key=lambda o: (o["status"] == "ok", -stat_of(o)))
        keep = {id(o) for o in priority[:MEASURED_TABLE_LIMIT]}
        shown = [o for o in obs if id(o) in keep]
        lines.append(f"共 {len(obs)} 条，仅列出剔除/超限及统计量最大的 {len(shown)} 条；完整表见 `ctrlnet adjust --measured --format obs-csv`。")
        lines.append("")
    status_text = {"ok": "正常", "removed": "已剔除", "flagged": "超限"}
    obs_rows = []
    for o in shown:
        stat = o.get("statistic") if o.get("statistic") is not None else o.get("statistic_at_removal")
        residual = "—" if o.get("residual") is None else f"{_fmt(o['residual'], 2)} {'mm' if o['unit'] == 'mm' else '″'}"
        obs_rows.append([o["id"], KIND_LABELS.get(o["kind"], o["kind"]), o["label"],
                         f"{_fmt(o['sigma'], 4 if 0 < abs(o['sigma'] or 0) < 0.1 else 2)} {'mm' if o['unit'] == 'mm' else '″'}",
                         residual, _fmt(stat, 2),
                         _fmt(o.get("redundancy"), 3), status_text.get(o["status"], o["status"])])
    lines.append(_md_table(["观测", "类型", "说明", "σ", "残差", "统计量", "r", "状态"], obs_rows,
                           ["---", "---", "---", "---:", "---:", "---:", "---:", "---"]))
    lines.append("")
    lines.append("残差 = 观测值 − 平差值；剔除观测的统计量为剔除时的值。")
    lines.append("")
    return lines


# ---------------------------------------------------------------------------
# HTML
# ---------------------------------------------------------------------------
_CSS = """
:root { --fg:#1f2937; --muted:#64748b; --line:#d8dee9; --bg:#ffffff; --accent:#1d4ed8; }
* { box-sizing: border-box; }
body { margin:0; background:#f1f5f9; color:var(--fg);
  font-family: "Inter","Noto Sans CJK SC","Source Han Sans SC","Microsoft YaHei",system-ui,sans-serif;
  font-size:14px; line-height:1.65; }
main { max-width: 1080px; margin: 24px auto 60px; background:var(--bg);
  padding: 38px 48px 54px; border:1px solid var(--line); border-radius:14px;
  box-shadow: 0 18px 50px rgba(15,23,42,.08); }
h1 { font-size: 26px; margin: 0 0 12px; color:#0f172a; letter-spacing:.2px; }
h2 { font-size: 19px; margin: 34px 0 10px; padding-bottom:6px; border-bottom:2px solid #e2e8f0; color:#0f172a; }
h3 { font-size: 15.5px; margin: 20px 0 8px; color:#334155; }
p { margin: 8px 0; }
blockquote { margin: 14px 0 20px; padding: 12px 16px; background:#f8fafc;
  border-left:4px solid var(--accent); color:#475569; border-radius:0 8px 8px 0; }
blockquote p { margin: 2px 0; }
table { border-collapse: collapse; width: 100%; margin: 12px 0 18px;
  font-size: 12px; font-variant-numeric: tabular-nums; }
th, td { border:1px solid var(--line); padding:5px 7px; text-align:left; }
th { background:#eef2f7; font-weight:650; color:#334155; }
tr:nth-child(even) td { background:#fafbfd; }
code { background:#eef2f7; border-radius:4px; padding:1px 5px;
  font-family: "JetBrains Mono","SFMono-Regular",Consolas,monospace; font-size:12px; }
pre { background:#0f172a; color:#e2e8f0; padding:12px 15px; border-radius:9px; overflow:auto; }
pre code { background:transparent; color:inherit; padding:0; }
img { max-width: 100%; display:block; margin: 10px auto 4px; border:1px solid var(--line);
  border-radius:9px; background:#fff; }
em { color: var(--muted); font-size: 12px; }
ul, ol { margin: 8px 0 12px; padding-left: 26px; }
li { margin: 4px 0; }
hr { border:0; border-top:1px solid var(--line); margin:26px 0; }
.footer { margin-top: 38px; color:#94a3b8; font-size:11.5px; text-align:center; }
@media print { body { background:#fff; } main { box-shadow:none; border:0; margin:0; padding:0; } }
"""


def _inline(text: str) -> str:
    text = html.escape(text)
    text = re.sub(r"`([^`]+)`", r"<code>\1</code>", text)
    text = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", text)
    text = re.sub(
        r"\[([^\]]+)\]\(([^)]+)\)",
        lambda m: f'<a href="{html.escape(m.group(2), quote=True)}">{m.group(1)}</a>',
        text,
    )
    return text


def _image_tag(alt: str, src: str, assets: Mapping[str, bytes], embed: bool) -> str:
    name = Path(src).name
    data = assets.get(name)
    if embed and data is not None:
        encoded = base64.b64encode(data).decode("ascii")
        mime = "image/svg+xml" if name.lower().endswith(".svg") else "image/png"
        src = f"data:{mime};base64,{encoded}"
    return f'<img alt="{html.escape(alt)}" src="{html.escape(src, quote=True)}">'


def markdown_to_html(
    markdown: str, assets: Optional[Mapping[str, bytes]] = None, *, embed: bool = True
) -> str:
    """把本模块生成的 Markdown 子集转为 HTML（标题/表格/列表/图片/引用）。"""
    assets = assets or {}
    lines = markdown.splitlines()
    out: List[str] = []
    i = 0
    paragraph: List[str] = []
    in_list = False
    in_code = False
    code_lines: List[str] = []

    def flush_paragraph() -> None:
        nonlocal paragraph
        if paragraph:
            out.append("<p>" + _inline(" ".join(paragraph)) + "</p>")
            paragraph = []

    def close_list() -> None:
        nonlocal in_list
        if in_list:
            out.append("</ul>")
            in_list = False

    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if in_code:
            if stripped.startswith("```"):
                out.append("<pre><code>" + html.escape("\n".join(code_lines)) + "</code></pre>")
                code_lines = []
                in_code = False
            else:
                code_lines.append(line)
            i += 1
            continue
        if stripped.startswith("```"):
            flush_paragraph()
            close_list()
            in_code = True
            i += 1
            continue
        if not stripped:
            flush_paragraph()
            close_list()
            i += 1
            continue
        if stripped.startswith("|"):
            flush_paragraph()
            close_list()
            table_lines = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                table_lines.append(lines[i].strip())
                i += 1
            out.append(_render_table(table_lines))
            continue
        if stripped.startswith("#"):
            flush_paragraph()
            close_list()
            level = len(stripped) - len(stripped.lstrip("#"))
            text = stripped[level:].strip()
            out.append(f"<h{level}>{_inline(text)}</h{level}>")
            i += 1
            continue
        if stripped.startswith(">"):
            flush_paragraph()
            close_list()
            quote = []
            while i < len(lines) and lines[i].strip().startswith(">"):
                content = lines[i].strip()[1:].strip()
                if content:
                    quote.append(content)
                i += 1
            out.append("<blockquote><p>" + _inline(" ".join(quote)) + "</p></blockquote>")
            continue
        image_match = re.match(r"!\[([^\]]*)\]\(([^)]+)\)", stripped)
        if image_match:
            flush_paragraph()
            close_list()
            out.append(_image_tag(image_match.group(1), image_match.group(2), assets, embed))
            i += 1
            continue
        if stripped.startswith("- "):
            flush_paragraph()
            if not in_list:
                out.append("<ul>")
                in_list = True
            out.append("<li>" + _inline(stripped[2:]) + "</li>")
            i += 1
            continue
        if stripped == "---":
            flush_paragraph()
            close_list()
            out.append("<hr>")
            i += 1
            continue
        paragraph.append(stripped)
        i += 1

    flush_paragraph()
    close_list()
    if in_code:
        out.append("<pre><code>" + html.escape("\n".join(code_lines)) + "</code></pre>")
    return "\n".join(out)


def _render_table(lines: Sequence[str]) -> str:
    rows = []
    for line in lines:
        text = line.strip().strip("|")
        cells = [cell.strip() for cell in text.split("|")]
        rows.append(cells)
    if len(rows) < 2:
        return ""
    header = rows[0]
    separator = rows[1]
    aligns = []
    for cell in separator:
        cell = cell.strip()
        if cell.endswith(":") and cell.startswith(":"):
            aligns.append("center")
        elif cell.endswith(":"):
            aligns.append("right")
        else:
            aligns.append("left")
    html_rows = ["<table>", "<thead><tr>"]
    for index, cell in enumerate(header):
        align = aligns[index] if index < len(aligns) else "left"
        html_rows.append(f'<th style="text-align:{align}">{_inline(cell)}</th>')
    html_rows.append("</tr></thead><tbody>")
    for row in rows[2:]:
        html_rows.append("<tr>")
        for index, cell in enumerate(row):
            align = aligns[index] if index < len(aligns) else "left"
            html_rows.append(f'<td style="text-align:{align}">{_inline(cell)}</td>')
        html_rows.append("</tr>")
    html_rows.append("</tbody></table>")
    return "\n".join(html_rows)


def render_html(data: Mapping[str, Any], markdown: str) -> str:
    assets: Dict[str, bytes] = {}
    for path in [p for _caption, p in data["figures"]] + [data[k] for k in ("ellipse_figure", "design_ellipse_figure")
                                                          if data.get(k)]:
        try:
            assets[Path(path).name] = Path(path).read_bytes()
        except OSError:
            continue
    body = markdown_to_html(markdown, assets, embed=True)
    title = html.escape(str(data["title"]))
    return (
        "<!doctype html>\n<html lang=\"zh-CN\">\n<head>\n<meta charset=\"utf-8\">\n"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
        f"<title>{title}</title>\n<style>{_CSS}</style>\n</head>\n<body>\n<main>\n"
        f"{body}\n"
        "<div class=\"footer\">CTRLNET 设计报告 · 由 ctrlnet.report 自动生成 · "
        "设计态精度，施工前请复核</div>\n"
        "</main>\n</body>\n</html>\n"
    )


# ---------------------------------------------------------------------------
# 对外接口
# ---------------------------------------------------------------------------
def build_report(
    project_path: Path | str,
    *,
    scenario: Optional[str] = None,
    title: Optional[str] = None,
    confidence: float = 0.95,
    out_dir: Path | str = "outputs/report",
    measured: str = "auto",
    measured_test: str = "w",
    measured_model: str = "separate",
    measured_zeta: str = "none",
    measured_tolerance: Optional[str] = None,
    closure_options: Optional[Mapping[str, Any]] = None,
    leveling_datum: Any = None,
    quasi_stable: Optional[Sequence[str]] = None,
    vce: Optional[str] = None,
    vce_params: Optional[Mapping[str, Any]] = None,
    reliability_alpha: Optional[float] = None,
    reliability_power: Optional[float] = None,
    joint_snooping: Optional[str] = None,
    repeats: Optional[Mapping[str, Any]] = None,
    max_remove: Optional[int] = None,
    basemap: Optional[str] = None,
    global_alpha: float = 0.05,
) -> Dict[str, Any]:
    """收集数据、生成图件与 Markdown/HTML，返回报告数据字典。

    ``measured``：auto（观测值齐全时加入实测平差节）| on（必须成功）| off。
    """
    if measured not in ("auto", "on", "off"):
        raise ValueError("measured 只能是 auto/on/off")
    out = Path(out_dir).expanduser().resolve()
    out.mkdir(parents=True, exist_ok=True)
    data = _collect(
        Path(project_path).expanduser().resolve(),
        scenario,
        confidence=confidence,
        title=title,
        out_dir=out,
        measured=measured,
        measured_test=measured_test,
        measured_model=measured_model,
        measured_zeta=measured_zeta,
        measured_tolerance=measured_tolerance,
        closure_options=closure_options,
        leveling_datum=leveling_datum,
        quasi_stable=quasi_stable,
        vce=vce,
        vce_params=vce_params,
        reliability_alpha=reliability_alpha,
        reliability_power=reliability_power, max_remove=max_remove,
        joint_snooping=joint_snooping,
        repeats=repeats,
        basemap=basemap,
        global_alpha=global_alpha,
    )
    data["out_dir"] = str(out)
    markdown = render_markdown(data)
    html_text = render_html(data, markdown)
    data["markdown"] = markdown
    data["html"] = html_text
    return data


def write_report(
    project_path: Path | str,
    out_dir: Path | str = "outputs/report",
    *,
    scenario: Optional[str] = None,
    title: Optional[str] = None,
    confidence: float = 0.95,
    docx: bool = True,
    basename: str = "design_report",
    measured: str = "auto",
    measured_test: str = "w",
    measured_model: str = "separate",
    measured_zeta: str = "none",
    pdf: bool = False,
    measured_tolerance: Optional[str] = None,
    closure_options: Optional[Mapping[str, Any]] = None,
    leveling_datum: Any = None,
    quasi_stable: Optional[Sequence[str]] = None,
    vce: Optional[str] = None,
    vce_params: Optional[Mapping[str, Any]] = None,
    reliability_alpha: Optional[float] = None,
    reliability_power: Optional[float] = None,
    joint_snooping: Optional[str] = None,
    repeats: Optional[Mapping[str, Any]] = None,
    max_remove: Optional[int] = None,
    basemap: Optional[str] = None,
    global_alpha: float = 0.05,
) -> Dict[str, Any]:
    """写出 ``design_report.md``/``.html``，并用 python-docx 生成 ``.docx``（不依赖 pandoc）；``pdf=True`` 时用 Chromium 生成 ``.pdf``。"""
    data = build_report(
        project_path,
        scenario=scenario,
        title=title,
        confidence=confidence,
        out_dir=out_dir,
        measured=measured,
        measured_test=measured_test,
        measured_model=measured_model,
        measured_zeta=measured_zeta,
        measured_tolerance=measured_tolerance,
        closure_options=closure_options,
        leveling_datum=leveling_datum,
        quasi_stable=quasi_stable,
        vce=vce,
        vce_params=vce_params,
        reliability_alpha=reliability_alpha,
        reliability_power=reliability_power, max_remove=max_remove,
        joint_snooping=joint_snooping,
        repeats=repeats,
        basemap=basemap,
        global_alpha=global_alpha,
    )
    out = Path(data["out_dir"])
    md_path = out / f"{basename}.md"
    html_path = out / f"{basename}.html"
    md_path.write_text(data["markdown"], encoding="utf-8")
    html_path.write_text(data["html"], encoding="utf-8")
    data["markdown_path"] = md_path
    data["html_path"] = html_path
    data["docx_path"] = None
    if docx:
        docx_path = out / f"{basename}.docx"
        try:
            if docx_path.exists():
                docx_path.unlink()
            from .docxreport import write_docx
            data["docx_path"] = write_docx(data, docx_path)
        except Exception as exc:
            data["docx_error"] = str(exc)
    data["pdf_path"] = None
    if pdf:
        from .pdfreport import write_pdf
        pdf_path = out / f"{basename}.pdf"
        try:
            data["pdf_path"], data["pdf_renderer"] = write_pdf(data, pdf_path)
        except RuntimeError as exc:
            data["pdf_error"] = str(exc)
    return data


def render_html_report(
    project_path: Path | str,
    *,
    scenario: Optional[str] = None,
    title: Optional[str] = None,
    confidence: float = 0.95,
    measured_model: str = "separate",
    measured_zeta: str = "none",
    measured_tolerance: Optional[str] = None,
    closure_options: Optional[Mapping[str, Any]] = None,
    leveling_datum: Any = None,
    quasi_stable: Optional[Sequence[str]] = None,
    vce: Optional[str] = None,
    vce_params: Optional[Mapping[str, Any]] = None,
    reliability_alpha: Optional[float] = None,
    reliability_power: Optional[float] = None,
    joint_snooping: Optional[str] = None,
    repeats: Optional[Mapping[str, Any]] = None,
    max_remove: Optional[int] = None,
    basemap: Optional[str] = None,
    global_alpha: float = 0.05,
) -> str:
    """生成自包含 HTML（图片 base64），用于网页“下载报告”。"""
    with tempfile.TemporaryDirectory(prefix="ctrlnet-report-") as tmp:
        data = build_report(
            project_path,
            scenario=scenario,
            title=title,
            confidence=confidence,
            out_dir=tmp,
            measured_model=measured_model,
            measured_zeta=measured_zeta,
            measured_tolerance=measured_tolerance,
            closure_options=closure_options,
            leveling_datum=leveling_datum,
            quasi_stable=quasi_stable,
            vce=vce,
            vce_params=vce_params,
            reliability_alpha=reliability_alpha,
            reliability_power=reliability_power, max_remove=max_remove,
            joint_snooping=joint_snooping,
            repeats=repeats,
            basemap=basemap,
            global_alpha=global_alpha,
        )
        return str(data["html"])


def _repeats_from_args(mode: Optional[str], config: Optional[str]) -> Optional[Dict[str, Any]]:
    from .repeats import settings_from_cli
    return settings_from_cli(mode, config)


def main(argv: Optional[Sequence[str]] = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(
        prog="python -m ctrlnet.report",
        description="生成 CTRLNET 控制网报告（Markdown/HTML/DOCX/PDF）",
    )
    parser.add_argument(
        "--project",
        type=Path,
        default=None,
        help="SQLite 工程路径（默认 data/sample/demo_project.sqlite）",
    )
    parser.add_argument("--out", type=Path, default=Path("outputs/report"), help="输出目录")
    parser.add_argument("--scenario", default=None, help="方案 id 或名称（默认工程默认方案）")
    parser.add_argument("--title", default=None, help="报告标题")
    parser.add_argument("--confidence", type=_confidence_arg, default=0.95,
                        help="设计精度与误差椭圆（设计先验 / 实测）的置信水平：90 / 95 / 99（或 0.9 / 0.95 / 0.99），默认 95")
    parser.add_argument("--no-docx", action="store_true", help="不生成 DOCX")
    parser.add_argument("--pdf", action="store_true", help="同时生成 PDF（封面、目录、页码；需要 Chrome/Chromium）")
    parser.add_argument("--basename", default="design_report", help="输出文件基名")
    parser.add_argument("--measured", choices=("auto", "on", "off"), default="auto",
                        help="实测平差节：auto（观测值齐全时加入，默认）/ on（失败即报错）/ off")
    parser.add_argument("--measured-global-alpha", type=float, default=0.05,
                        help="实测整体 χ² 检验显著性（默认 0.05，独立于探测检验）")
    parser.add_argument("--measured-max-remove", type=int, default=None, help="实测探测剔除上限；0 只标记")
    parser.add_argument("--measured-test", choices=("w", "tau"), default="w", help="实测平差数据探测统计量")
    parser.add_argument("--measured-model", choices=("separate", "hybrid"), default="separate",
                        help="实测平差模型：separate（各网型分别，默认）/ hybrid（平面+水准+GNSS 联合）")
    parser.add_argument("--measured-tolerance", default=None,
                        help="误差椭圆节的相对精度限差，如 20mm+50ppm（置信长半轴 ≤ c + ppm·D，置信水平见 --confidence）")
    parser.add_argument("--measured-zeta", choices=("none", "given", "constant", "plane", "grid", "grid_offset"), default="none",
                        help="联合平差高程异常模型")
    parser.add_argument("--measured-reliability-alpha", type=float, default=None, metavar="A0",
                        help="实测可靠性 α0（双侧，默认 0.001，Baarda 1968）")
    parser.add_argument("--measured-reliability-power", type=float, default=None, metavar="P",
                        help="实测可靠性检验功效（默认 0.80，Baarda 1968）；设计阶段不受影响")
    parser.add_argument("--measured-joint-snooping", choices=("chi2", "f"), default=None,
                        help="实测节的 GNSS 三维基线用整条基线联合探测（默认关＝分量 w；仅分网平差）")
    parser.add_argument("--basemap", default=None, metavar="ID",
                        help="报告加一张影像底图（工程里的 XYZ/WMTS 来源 id，或内置 satellite/road；只取少量瓦片，必带版权署名；密钥只经环境变量 / 来源里的 key.env，不写入报告）")
    parser.add_argument("--measured-repeats", choices=("individual", "mean"), default=None,
                        help="实测节处理往返 / 对向 / 重复观测：individual 逐条入平差、mean 取均值后入平差（默认不处理）；细节用 --measured-repeats-config")
    parser.add_argument("--measured-repeats-config", default=None, metavar="JSON|FILE",
                        help="repeats 设置（JSON 文本或文件）：families、correlation、tolerance、trig 等，见 docs/repeated_observations.md")
    parser.add_argument("--leveling-datum", default=None, metavar="DATUM",
                        help="水准网基准：auto（默认：有 sigma_H 则加权，否则固定）/ fixed / weighted / free / quasi（与 ctrlnet adjust 相同）")
    parser.add_argument("--quasi-stable", default=None, metavar="NAMES",
                        help="拟稳点名，逗号分隔（与 --leveling-datum quasi 一起使用）")
    parser.add_argument("--vce", choices=("none", "helmert", "forstner"), default="none",
                        help="联合平差的方差分量估计（需 --measured-model hybrid）")
    parser.add_argument("--vce-reference", choices=("distance", "angle", "leveling", "gnss3d"), default=None,
                        help="方差分量基准组（因子固定为 1）")
    parser.add_argument("--vce-min-redundancy", type=float, default=None, help="组多余度小于该值不估计（默认 2）")
    parser.add_argument("--closure-grade", default="3", help="闭合差检核节的水准等级 2 / 3 / 4 或系数 k（mm/√km），默认 3")
    parser.add_argument("--gnss-a", type=float, default=10.0, help="闭合差检核节的 GNSS 接收机标称固定误差 a（mm），默认 10")
    parser.add_argument("--gnss-b", type=float, default=5.0, help="闭合差检核节的 GNSS 接收机标称比例误差 b（ppm），默认 5")
    parser.add_argument("--gnss-rule", choices=("gb18314", "gb50026"), default="gb18314",
                        help="异步环限差：gb18314 = 3√n·σ（默认），gb50026 = 2√n·σ（工程测量规范）")
    parser.add_argument("--terrain", choices=("plain", "mountain"), default="plain",
                        help="水准地形：mountain 时三 / 四等环线与附合路线用山区限差 ±15√L / ±25√L（GB/T 12898 表 9）")
    parser.add_argument("--leveling-standard", choices=("gb12898", "gb50026-2020"), default="gb12898",
                        help="水准限差规范，默认 GB/T 12898；gb50026-2020 采用已核对的表 4.2.1 山地 4√n/6√n")
    parser.add_argument("--gnss-ring-sides", choices=("off", "gb50026-2020"), default="off",
                        help="GNSS 闭合环 / 附合路线边数不宜多于 6 条（GB 50026-2020 §3.2.4(4)），只作提醒")
    parser.add_argument("--traverse-check", action="store_true",
                        help="按 GB 50026-2020 表 3.3.1 检核工程元数据 traverses 里的导线（产品模式，可选）")
    parser.add_argument("--auto-pair", action="store_true",
                        help="导线 / 测距 / 三角高程检核从方案已有观测自动配对取数（手填定义优先），配对规则写入报告")
    parser.add_argument("--edm-check", action="store_true",
                        help="按 GB 50026-2020 表 3.3.16、4.3.2、4.3.3 检核工程元数据 edm_checks 里的测距 / 三角高程（产品模式，可选）")
    parser.add_argument("--gnss-grade", default="", help="GNSS 级别 B/C/D/E（表 3 / 表 2），留空不按级别判定边数")
    parser.add_argument("--edition", choices=("2009", "2024"), default="2024", help="GB/T 18314 版本，默认 2024")
    parser.add_argument("--max-async-n", type=int, default=None, help="自定义边数上限")
    parser.add_argument("--mean-length-km", type=float, default=None, help="自定义平均边长上限 km")
    args = parser.parse_args(argv)
    if args.vce != "none" and args.measured_model != "hybrid":
        parser.error("--vce 需要 --measured-model hybrid（联合平差）")
    from .closures import ClosureError, normalize_closure_options
    try:
        closure_options = normalize_closure_options({"grade": args.closure_grade, "a_mm": args.gnss_a, "b_ppm": args.gnss_b,
                                                     "gnss_rule": args.gnss_rule, "terrain": args.terrain, "leveling_standard": args.leveling_standard, "ring_sides": args.gnss_ring_sides, "traverse_check": args.traverse_check, "edm_check": args.edm_check, "auto_pair": args.auto_pair,
                                                     "gnss_grade": args.gnss_grade or None, "edition": args.edition,
                                                     "max_async_n": args.max_async_n,
                                                     "mean_length_km": args.mean_length_km})
    except ClosureError as exc:
        parser.error(str(exc))
    if args.measured_tolerance:
        from .ellipses import parse_tolerance
        try:
            parse_tolerance(args.measured_tolerance)
        except ValueError as exc:
            parser.error(str(exc))

    project = args.project
    if project is None:
        default = Path(__file__).resolve().parents[2] / "data" / "sample" / "demo_project.sqlite"
        project = default if default.exists() else Path("data/sample/demo_project.sqlite")
    if not Path(project).exists():
        print(f"[error] 工程文件不存在：{project}")
        return 2
    try:
        data = write_report(
            project,
            args.out,
            scenario=args.scenario,
            title=args.title,
            confidence=args.confidence,
            docx=not args.no_docx,
            basename=args.basename,
            measured=args.measured,
            measured_test=args.measured_test,
            measured_model=args.measured_model,
            measured_zeta=args.measured_zeta,
            measured_tolerance=args.measured_tolerance,
            closure_options=closure_options,
            leveling_datum=args.leveling_datum,
            quasi_stable=[x.strip() for x in (args.quasi_stable or "").split(",") if x.strip()] or None,
            pdf=args.pdf,
            vce=args.vce,
            vce_params={k: v for k, v in (("reference", args.vce_reference),
                                          ("min_redundancy", args.vce_min_redundancy)) if v is not None} or None,
            reliability_alpha=args.measured_reliability_alpha,
            reliability_power=args.measured_reliability_power, max_remove=args.measured_max_remove,
            joint_snooping=args.measured_joint_snooping,
            repeats=_repeats_from_args(args.measured_repeats, args.measured_repeats_config),
            basemap=args.basemap,
            global_alpha=args.measured_global_alpha,
        )
    except Exception as exc:
        print(f"[error] 报告生成失败：{exc}")
        return 1
    print(f"[ok] 方案：{data['scenario_id']}；快照：{data['snapshot'].get('input_hash')}")
    print(f"[ok] Markdown: {data['markdown_path']}")
    print(f"[ok] HTML:     {data['html_path']}")
    if data.get("docx_path"):
        print(f"[ok] DOCX:     {data['docx_path']}")
    else:
        print(f"[skip] DOCX:  {data.get('docx_error', '未生成')}")
    if data.get("pdf_path"):
        print(f"[ok] PDF:      {data['pdf_path']}（{data.get('pdf_renderer')}）")
    elif args.pdf:
        print(f"[error] PDF:   {data.get('pdf_error')}")
        return 3
    return 0


__all__ = [
    "build_report",
    "write_report",
    "render_html_report",
    "render_markdown",
    "default_report_title",
    "render_html",
    "markdown_to_html",
    "main",
]
