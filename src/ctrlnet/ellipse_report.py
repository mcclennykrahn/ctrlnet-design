"""Error-ellipse section of the design / measured report: point and relative ellipse tables, the relative
tolerance verdict and an SVG network plot with exaggerated ellipses (planar, 3-D GNSS and hybrid results)."""
from __future__ import annotations

import html
import math
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from .ellipses import outline

LABELS = {"planar": "平面网", "gnss3d": "GNSS 三维网", "hybrid": "联合平差"}
MAX_ROWS = 40  # longer tables are truncated (the full list is the ellipse-csv export)
AXES = {"planar": "工程平面 E/N", "gnss3d": "各点本地 ENU（东/北/天）", "hybrid": "投影网格 E/N + 椭球高 h"}


def result_ellipse_sets(result: Optional[Mapping[str, Any]]) -> List[Tuple[str, Mapping[str, Any]]]:
    """(network, ellipses) of a measured result; the top level mirrors components[0] when there is no planar part."""
    if not result:
        return []
    if result.get("network_type") == "hybrid":
        return [("hybrid", result["ellipses"])] if result.get("ellipses") else []
    sets: List[Tuple[str, Mapping[str, Any]]] = []
    if "planar" in (result.get("network_types") or ["planar"]) and result.get("ellipses"):
        sets.append(("planar", result["ellipses"]))
    sets += [(str(c.get("network_type")), c["ellipses"]) for c in result.get("components") or [] if c.get("ellipses")]
    return [(n, e) for n, e in sets if e.get("points") or e.get("relative")]


def design_ellipses(path: Any, scenario_id: Optional[str] = None, *, model: str = "separate", zeta: str = "none",
                    confidence: float = 0.95, tolerance: Any = None, force: bool = False) -> Dict[str, Any]:
    """A-priori (design, σ0 = 1, χ² factors) ellipses of a scenario in the shape of a measured result
    (``network_types`` / ``ellipses`` / ``components`` list, or ``network_type = hybrid``), plus ``points`` for plotting."""
    from .ellipses import apply_result_ellipse_options, parse_confidence

    confidence = parse_confidence(confidence)
    if model == "hybrid":
        from .measured import run_hybrid_design
        res = run_hybrid_design(path, scenario_id, zeta=zeta, confidence=confidence, force=force)
        out: Dict[str, Any] = {"mode": "design", "network_type": "hybrid", "ellipses": res.get("ellipses"),
                               "points": [{"name": p["name"], "E": p["E"], "N": p["N"]} for p in res.get("points") or []
                                          if p.get("E") is not None]}
    else:
        from .store import get_or_compute_result
        res = get_or_compute_result(path, scenario_id, options={"confidence": float(confidence)}, force=force)
        comps = res.get("components") or {}
        comps = list(comps.values()) if isinstance(comps, dict) else list(comps)
        planar = bool(res.get("ellipses"))
        out = {"mode": "design", "network_types": (["planar"] if planar else []) + [
                   str(c.get("network_type")) for c in comps if c.get("ellipses")],
               "ellipses": res.get("ellipses") if planar else None,
               "components": [{"network_type": c.get("network_type"), "ellipses": c["ellipses"]}
                              for c in comps if c.get("ellipses")],
               "points": [{"name": p["name"], "E": p["E"], "N": p["N"]} for p in res.get("points") or []]}
    return apply_result_ellipse_options(out, confidence, tolerance)


def design_sets(design: Optional[Mapping[str, Any]], hybrid_design: Optional[Mapping[str, Any]] = None,
                tolerance: Any = None, confidence: Any = None) -> List[Tuple[str, Mapping[str, Any]]]:
    """(network, a-priori ellipses) of a stored design result (planar + GNSS components) and an optional hybrid
    design, with the relative tolerance applied (copies)."""
    import copy
    from .ellipses import apply_tolerance, parse_confidence, parse_tolerance, rescale_confidence

    out: List[Tuple[str, Mapping[str, Any]]] = []
    if design:
        if design.get("ellipses"):
            out.append(("planar", design["ellipses"]))
        comps = design.get("components") or {}
        for c in (comps.values() if isinstance(comps, dict) else comps):
            if isinstance(c, dict) and c.get("ellipses"):
                out.append((str(c.get("network_type") or "gnss3d"), c["ellipses"]))
    if hybrid_design and hybrid_design.get("ellipses"):
        out.append(("hybrid", hybrid_design["ellipses"]))
    out = [(n, copy.deepcopy(e)) for n, e in out if e.get("points") or e.get("relative")]
    conf = parse_confidence(confidence)
    tol = parse_tolerance(tolerance)
    for _n, e in out:
        if abs(float(e.get("confidence", 0.95)) - conf) > 1e-12:
            rescale_confidence(e, conf)
        if tol is not None:
            apply_tolerance(e, tol)
    return out


def report_coords(result: Mapping[str, Any], payload: Mapping[str, Any]) -> Dict[str, Tuple[float, float]]:
    """Plot positions (planar E/N of the project; GNSS stations through their stored e/n)."""
    coords: Dict[str, Tuple[float, float]] = {}
    for p in payload.get("points") or []:
        if p.get("E") is not None and p.get("N") is not None:
            coords[str(p.get("name"))] = (float(p["E"]), float(p["N"]))
    for section in ("heights", "ecef"):
        for r in payload.get(section) or []:
            if r.get("e") is not None and r.get("n") is not None:
                coords.setdefault(str(r["id"]), (float(r["e"]), float(r["n"])))
    for p in result.get("points") or []:  # adjusted planar / hybrid coordinates
        if p.get("E") is not None and p.get("N") is not None:
            coords[str(p["name"])] = (float(p["E"]), float(p["N"]))
    return coords


def plot_scale(sets: Sequence[Tuple[str, Mapping[str, Any]]], coords: Mapping[str, Tuple[float, float]]) -> float:
    """Power of ten making the largest confidence semi-axis (point or relative) 2–20 % of the network extent."""
    a = max([e["a_conf_mm"] for _n, s in sets for e in list(s.get("points") or []) + list(s.get("relative") or [])]
            or [0.0]) / 1000.0
    used = [coords[n] for n in _names(sets) if n in coords]
    if a <= 0 or len(used) < 2:
        return 1.0
    extent = max(max(c[0] for c in used) - min(c[0] for c in used), max(c[1] for c in used) - min(c[1] for c in used), 1.0)
    return float(10 ** math.floor(math.log10(0.2 * extent / a)))


def _names(sets) -> List[str]:
    out: List[str] = []
    for _n, s in sets:
        for e in s.get("points") or []:
            out.append(e["name"])
        for r in s.get("relative") or []:
            out += [r["from"], r["to"]]
    return list(dict.fromkeys(out))


def ellipse_svg(sets: Sequence[Tuple[str, Mapping[str, Any]]], coords: Mapping[str, Tuple[float, float]],
                width: int = 720) -> Tuple[Optional[str], float]:
    """SVG of the stations, connected pairs, confidence-level point ellipses and relative ellipses (at line midpoints;
    red = over the tolerance, green = within it) at one stated exaggeration. ``(None, 1)`` without positions."""
    names = [n for n in _names(sets) if n in coords]
    if len(names) < 2:
        return None, 1.0
    scale = plot_scale(sets, coords)
    adjusted = {e["name"] for _n, s in sets for e in s.get("points") or []}
    xs = [coords[n][0] for n in names]
    ys = [coords[n][1] for n in names]
    ext = max(max(xs) - min(xs), max(ys) - min(ys), 1.0)
    pad = 0.12 * ext
    x0, x1, y0, y1 = min(xs) - pad, max(xs) + pad, min(ys) - pad, max(ys) + pad
    k = (width - 20) / (x1 - x0)
    height = int(round((y1 - y0) * k)) + 60

    def P(E: float, N: float) -> Tuple[float, float]:
        return 10 + (E - x0) * k, 10 + (y1 - N) * k

    def poly(ring, **attrs) -> str:
        pts = " ".join(f"{x:.2f},{y:.2f}" for x, y in (P(E, N) for E, N in ring[:-1]))
        extra = " ".join(f'{key.replace("_", "-")}="{val}"' for key, val in attrs.items())
        return f'<polygon points="{pts}" {extra}/>'

    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" '
           'font-family="sans-serif" font-size="12">', f'<rect width="{width}" height="{height}" fill="white"/>']
    seen = set()
    for _n, s in sets:
        for r in s.get("relative") or []:
            key = tuple(sorted((r["from"], r["to"])))
            if key in seen or r["from"] not in coords or r["to"] not in coords:
                continue
            seen.add(key)
            (xa, ya), (xb, yb) = P(*coords[r["from"]]), P(*coords[r["to"]])
            out.append(f'<line x1="{xa:.2f}" y1="{ya:.2f}" x2="{xb:.2f}" y2="{yb:.2f}" stroke="#94a3b8" stroke-width="1"/>')
    for _n, s in sets:
        for r in s.get("relative") or []:
            if r["from"] not in coords or r["to"] not in coords:
                continue
            (ea, na), (eb, nb) = coords[r["from"]], coords[r["to"]]
            color = "#2563eb" if r.get("passed") is None else ("#16a34a" if r["passed"] else "#dc2626")
            ring = outline((ea + eb) / 2, (na + nb) / 2, r["a_conf_mm"] / 1000, r["b_conf_mm"] / 1000, r["t_deg"], scale)
            out.append(poly(ring, fill="none", stroke=color, stroke_width="1.2", stroke_dasharray="4 3"))
        for e in s.get("points") or []:
            if e["name"] not in coords:
                continue
            E, N = coords[e["name"]]
            ring = outline(E, N, e["a_conf_mm"] / 1000, e["b_conf_mm"] / 1000, e["t_deg"], scale)
            out.append(poly(ring, fill="#db2777", fill_opacity="0.10", stroke="#db2777", stroke_width="1.4"))
    for n in names:
        x, y = P(*coords[n])
        if n in adjusted:
            out.append(f'<circle cx="{x:.2f}" cy="{y:.2f}" r="3.5" fill="#0f172a"/>')
        else:
            out.append(f'<polygon points="{x:.2f},{y - 5:.2f} {x - 4.5:.2f},{y + 3.5:.2f} {x + 4.5:.2f},{y + 3.5:.2f}" '
                       'fill="#0369a1"/>')
        out.append(f'<text x="{x + 6:.2f}" y="{y - 6:.2f}" fill="#0f172a">{html.escape(n)}</text>')
    from .ellipses import conf_pct
    pc = conf_pct(sets[0][1].get("confidence", 0.95))
    bar_m = 10 ** math.floor(math.log10(ext / 4))
    bx, by = 14, height - 22
    out.append(f'<line x1="{bx}" y1="{by}" x2="{bx + bar_m * k:.2f}" y2="{by}" stroke="#0f172a" stroke-width="2"/>')
    out.append(f'<text x="{bx}" y="{by + 15}" fill="#0f172a">{bar_m:g} m（坐标）；椭圆放大 {scale:g}×：'
               f'实线 = 点位 {pc}%，虚线 = 相对 {pc}%（绿 通过 / 红 超限 / 蓝 未检核）</text>')
    out.append("</svg>")
    return "\n".join(out) + "\n", scale


def _f(v: Any, d: int = 2) -> str:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return "—"
    return f"{x:.{d}f}" if math.isfinite(x) else "—"


def ellipse_markdown(sets: Sequence[Tuple[str, Mapping[str, Any]]], heading: str, figure: Optional[str],
                     scale: float, *, a_priori: bool = False) -> List[str]:
    """Markdown lines of the ellipse section (``heading`` e.g. ``### 12.4 误差椭圆``); ``a_priori``: design ellipses."""
    if not sets:
        return []
    from .ellipses import conf_pct
    conf = conf_pct(sets[0][1].get("confidence", 0.95))
    cmd = "ctrlnet adjust --format ellipse-csv" if a_priori else "ctrlnet adjust --measured --format ellipse-csv"
    factor_text = ("先验 σ0 = 1（设计阶段，不依赖观测值），取 χ² 系数 c = √χ²(α;2)，竖向 √χ²(α;1)，三维椭球 √χ²(α;3)。"
                   if a_priori else
                   "按验后 σ̂0 取 c = √(2F(α;2,dof))，竖向取 √F(α;1,dof)，三维椭球取 √(3F(α;3,dof))（无多余观测时用 χ²）。")
    lines = [heading, "",
             f"标准椭圆半轴 Su/Sv 为 2×2 协方差块特征值的平方根，t 为长轴方位角（自北顺时针，0–180°）；{conf}% 置信椭圆"
             + factor_text + "相对椭圆为两端点坐标差的协方差 C_ii + C_jj − C_ij − C_ji。", ""]
    for net, s in sets:
        label = LABELS.get(net, net)
        method = s.get("method", "")
        lines += [f"**{label}**（坐标轴：{AXES.get(net, '—')}；c = {_f(s.get('factor'), 3)}，{method}"
                  + (f"；竖向 c₁ = {_f(s.get('factor_1d'), 3)}，三维 c₃ = {_f(s.get('factor_3d'), 3)}" if s.get("factor_3d")
                     else "") + "）", ""]
        pts = list(s.get("points") or [])
        if len(pts) > MAX_ROWS:
            lines += [f"点位椭圆共 {len(pts)} 个，仅列出 {conf}% 长半轴最大的 {MAX_ROWS} 个；完整表见 "
                      f"`{cmd}`。", ""]
            pts = sorted(pts, key=lambda e: -e["a_conf_mm"])[:MAX_ROWS]
        if pts:
            three = any("sigma_U_mm" in e for e in pts)
            head = ["点", "Su / Sv mm", "t °", f"a{conf} / b{conf} mm"] + (
                [f"σU / U{conf} mm", f"三维 {conf}% 轴 mm"] if three else [])
            lines.append("| " + " | ".join(head) + " |")
            lines.append("|" + "---|" * len(head))
            for e in pts:
                row = [e["name"], f"{_f(e['a_mm'])} / {_f(e['b_mm'])}", _f(e["t_deg"], 1),
                       f"{_f(e['a_conf_mm'])} / {_f(e['b_conf_mm'])}"]
                if three:
                    row += [f"{_f(e.get('sigma_U_mm'))} / {_f(e.get('U_conf_mm'))}",
                            " / ".join(_f(v) for v in e.get("axes3d_conf_mm") or []) or "—"]
                lines.append("| " + " | ".join(row) + " |")
            lines.append("")
        rel_all = list(s.get("relative") or [])
        rel = rel_all
        tol = s.get("tolerance")
        if len(rel) > MAX_ROWS:
            lines += [f"相对椭圆共 {len(rel)} 条，仅列出" + ("超限及" if tol else "") + f" {conf}% 长半轴最大的 {MAX_ROWS} 条；"
                      f"完整表见 `{cmd}`。", ""]
            rel = sorted(rel, key=lambda r: (r.get("passed") is not False, -r["a_conf_mm"]))[:MAX_ROWS]
        if rel:
            head = ["边", "D m", f"a{conf} / b{conf} mm", "t °", "ppm"] + (["允许 mm", "结论"] if tol else [])
            lines.append("| " + " | ".join(head) + " |")
            lines.append("|" + "---|" * len(head))
            for r in rel:
                row = [f"{r['from']}–{r['to']}", _f(r["distance_m"], 1), f"{_f(r['a_conf_mm'])} / {_f(r['b_conf_mm'])}",
                       _f(r["t_deg"], 1), _f(r.get("ppm"), 1)]
                if tol:
                    row += [_f(r.get("allowable_mm")), "通过" if r.get("passed") else "**超限**"]
                lines.append("| " + " | ".join(row) + " |")
            lines.append("")
        if tol:
            failed = tol.get("failed") or []
            lines += [f"相对精度限差 {tol['c_mm']:g} mm + {tol['ppm']:g} ppm（{conf}% 长半轴 ≤ c + ppm·D）：检核 {len(rel_all)} 条，"
                      + ("**全部通过**。" if not failed else f"**超限 {len(failed)} 条**：{'、'.join(failed)}。"), ""]
    if figure:
        kind = "先验误差椭圆网图" if a_priori else "误差椭圆网图"
        lines += [f"![{kind}（{conf}% 椭圆放大 {scale:g}×）]({figure})", "",
                  f"*图：{kind}（{conf}% 椭圆放大 {scale:g}×；相对椭圆画在边的中点）*", ""]
    return lines


__all__ = ["design_ellipses", "design_sets", "result_ellipse_sets", "report_coords", "plot_scale", "ellipse_svg", "ellipse_markdown"]
