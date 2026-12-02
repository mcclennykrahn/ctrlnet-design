"""导线检核（GB 50026-2020 表 3.3.1、§3.3.2、§3.3.3）——产品模式可选，论文模式不用。

对一条导线（附合导线或闭合导线）判定：

* 导线长度 ΣD ≤ 表列长度（§3.3.3 的 70% 用于结点间 / 结点与高级点间的导线段）；
  测图最大比例尺 1:1000 时一、二、三级导线长度可放长，但不应大于表列长度的 2 倍（表 3.3.1 注 2）；
* 边数 ≤ 表列长度 ÷ 表列平均边长（§3.3.2），三等 4（14/3=4.67）、四等 6、一级 8、二级 9（9.6）、三级 12；
* 方位角闭合差 |f_β| ≤ k√n（″），n 为测站数（表 3.3.1 注 1），即实测角个数；k = 2·测角中误差，
  三等 3.6、四等 5、一级 10、二级 16、三级 24；
* 导线全长相对闭合差 K = f/ΣD ≤ 1/N_表；导线长度小于表列长度 1/3 时，改按绝对闭合差 f ≤ 0.13 m（§3.3.2）；
* 申报的测角中误差、测距中误差、测距相对中误差不得劣于表值（输入了才判定）。

平均边长只作提醒（表 3.3.1 未写「不应大于」，本软件按设计上限理解），不计入不合格项。
由多条路线汇总的测角中误差估值 m_β = √([f_β²/n]/N) 只作参考，不计入不合格项；N 太小时没有统计意义，
标准没有给出样本量门槛，本软件不编造。

数值来自 GB 50026-2020 扫描页（PDF 第 32 页，印刷页 18）的人工读取，见 :mod:`ctrlnet.gb50026_limits`。

计算步骤是教科书的导线近似平差：左角 β，α_前 = α_后 + β − 180°；方位角闭合差 f_β 平均分配
（每角改正 −f_β/n）；ΔN = D·cos α，ΔE = D·sin α；闭合差 f_N、f_E，f = √(f_N² + f_E²)。
闭合导线 f_β = Σβ − (n−2)·180°（逆时针，内角）或 Σβ − (n+2)·180°（顺时针，左角为外角），取与实测更接近者；
f 的大小与起始方位角无关，所以闭合导线不需要已知方位角。
"""

from __future__ import annotations

from math import atan2, cos, degrees, floor, radians, sin, sqrt
from typing import Any, Dict, List, Mapping, Optional, Sequence

from .gb50026_limits import TRAVERSE_ABSOLUTE_CLOSURE_M, TRAVERSE_2020

GRADE_ALIASES = {"3": "三等", "三": "三等", "三等": "三等", "4": "四等", "四": "四等", "四等": "四等",
                 "1": "一级", "一级": "一级", "2": "二级", "二级": "二级", "三级": "三级"}
RELAXABLE = ("一级", "二级", "三级")  # 表 3.3.1 注 2：1:1000 时仅一、二、三级导线可放长
NODE_FRACTION = 0.7  # §3.3.3
RELAX_FACTOR = 2.0
ARCSEC = 3600.0


def _error():
    from .closures import ClosureError
    return ClosureError


def grade_row(grade: Any) -> Dict[str, Any]:
    text = str(grade if grade is not None else "").strip()
    text = text.replace("导线", "")
    name = GRADE_ALIASES.get(text)
    if name is None:
        raise _error()(f"导线等级 {grade!r} 无法识别（三等 / 四等 / 一级 / 二级 / 三级）")
    for row in TRAVERSE_2020:
        if row["name"] == name:
            return row
    raise _error()(f"导线等级 {grade!r} 不在表 3.3.1")  # pragma: no cover


def max_sides(row: Mapping[str, Any]) -> int:
    """§3.3.2：边数不超过 表列长度 / 表列平均边长（边数是整数，所以取整数部分）。"""
    return int(floor(row["length_km"] / row["mean_side_km"] + 1e-9))


def _wrap180(x: float) -> float:
    x = (x + 180.0) % 360.0 - 180.0
    return 180.0 if x == -180.0 else x


def _num(spec: Mapping[str, Any], key: str, label: str, required: bool = True) -> Optional[float]:
    v = spec.get(key)
    if v is None or v == "":
        if required:
            raise _error()(f"导线 {spec.get('name') or ''} 缺少 {label}")
        return None
    try:
        return float(v)
    except (TypeError, ValueError) as exc:
        raise _error()(f"导线 {spec.get('name') or ''} 的 {label} 须为数字") from exc


def _list(spec: Mapping[str, Any], key: str, label: str) -> List[float]:
    raw = spec.get(key)
    if not isinstance(raw, (list, tuple)) or not raw:
        raise _error()(f"导线 {spec.get('name') or ''} 缺少 {label}（数组）")
    try:
        return [float(x) for x in raw]
    except (TypeError, ValueError) as exc:
        raise _error()(f"导线 {spec.get('name') or ''} 的 {label} 须全为数字") from exc


def traverse_closure(spec: Mapping[str, Any]) -> Dict[str, Any]:
    """一条导线的表 3.3.1 检核。

    ``spec`` 字段：``name``，``grade``，``kind``（``attached`` 附合 / ``closed`` 闭合），``angles_deg``（左角，度，
    附合为 m+1 个、闭合为 n 个），``distances_m``（边长 m；附合 m 条、闭合 n 条），附合另需
    ``start_azimuth_deg``（已知边 Q0→P0 的方位角）、``end_azimuth_deg``（已知边 Pm→Q1 的方位角）、
    ``start_n``/``start_e``、``end_n``/``end_e``（P0、Pm 的 N、E，m）。可选：``between_nodes``（结点间导线段，
    §3.3.3 取表列长度的 70%）、``scale_1000``（测图最大比例尺 1:1000，一、二、三级放长到 2 倍）、
    ``angle_sigma_arcsec`` / ``distance_sigma_mm`` / ``distance_relative_denominator``（申报精度，输入了才判定）。
    """
    name = str(spec.get("name") or "导线")
    row = grade_row(spec.get("grade"))
    kind = str(spec.get("kind") or "attached").strip().lower()
    if kind not in ("attached", "closed"):
        raise _error()(f"导线 {name} 的 kind 须为 attached 或 closed")
    angles = _list(spec, "angles_deg", "angles_deg（左角）")
    dist = _list(spec, "distances_m", "distances_m（边长）")
    if any(d <= 0 for d in dist):
        raise _error()(f"导线 {name} 的边长必须大于 0")
    legs = len(dist)
    n_ang = len(angles)
    if kind == "attached":
        if n_ang != legs + 1:
            raise _error()(f"导线 {name}：附合导线 {legs} 条边应有 {legs + 1} 个角，实际 {n_ang} 个")
        a_in = _num(spec, "start_azimuth_deg", "start_azimuth_deg")
        a_out = _num(spec, "end_azimuth_deg", "end_azimuth_deg")
        n0, e0 = _num(spec, "start_n", "start_n"), _num(spec, "start_e", "start_e")
        n1, e1 = _num(spec, "end_n", "end_n"), _num(spec, "end_e", "end_e")
        total = sum(angles) + a_in - n_ang * 180.0
        f_beta_deg = _wrap180(total - a_out)
        sum_basis = "α_起 + Σβ − n·180° − α_终"
        orient = None
    else:
        if n_ang != legs or legs < 3:
            raise _error()(f"导线 {name}：闭合导线应至少 3 条边，且角数与边数相同（{n_ang} 个角 / {legs} 条边）")
        s = sum(angles)
        ccw, cw = (legs - 2) * 180.0, (legs + 2) * 180.0
        orient = "ccw" if abs(s - ccw) <= abs(s - cw) else "cw"
        f_beta_deg = s - (ccw if orient == "ccw" else cw)
        a_in, n0, e0, n1, e1 = 0.0, 0.0, 0.0, 0.0, 0.0
        sum_basis = "Σβ − (n−2)·180°" if orient == "ccw" else "Σβ − (n+2)·180°"
    f_beta = f_beta_deg * ARCSEC
    v_each = -f_beta_deg / n_ang  # 平均分配（度）
    # 方位角推算：α(P_i→P_{i+1}) = α(P_{i−1}→P_i) + β_i' − 180°
    az = a_in
    if kind == "attached":
        az = a_in + angles[0] + v_each - 180.0
        azs = [az]
        for i in range(1, legs):
            az = az + angles[i] + v_each - 180.0
            azs.append(az)
    else:
        # 闭合导线：设 P0→P1 为任意起始方位（0°），角 β_1..β_{n−1} 依次推算后续边；β_0 用来闭合
        azs = [0.0]
        for i in range(1, legs):
            azs.append(azs[-1] + angles[i] + v_each - 180.0)
    dn = sum(d * cos(radians(a)) for d, a in zip(dist, azs))
    de = sum(d * sin(radians(a)) for d, a in zip(dist, azs))
    if kind == "attached":
        f_n, f_e = n0 + dn - n1, e0 + de - e1
    else:
        f_n, f_e = dn, de
    f_abs = sqrt(f_n ** 2 + f_e ** 2)
    total_len_m = sum(dist)
    length_km = total_len_m / 1000.0
    mean_km = length_km / legs
    rel_den = (total_len_m / f_abs) if f_abs > 0 else float("inf")

    between = bool(spec.get("between_nodes"))
    relaxed = bool(spec.get("scale_1000")) and row["name"] in RELAXABLE
    len_lim = row["length_km"] * (RELAX_FACTOR if relaxed else 1.0)
    len_basis = "表 3.3.1 长度" + ("，1:1000 放长至 2 倍（注 2）" if relaxed else "")
    if between:
        len_lim = row["length_km"] * NODE_FRACTION
        len_basis = "§3.3.3 结点间导线段 ≤ 表列长度的 70%"
    side_cap = max_sides(row)
    k_az = row["azimuth_closure_k"]
    az_lim = k_az * sqrt(n_ang)
    short = length_km < row["length_km"] / 3.0 - 1e-12
    rel_lim_den = float(row["relative_closure_denominator"])

    angle_decl = _num(spec, "angle_sigma_arcsec", "angle_sigma_arcsec", required=False)
    dist_decl = _num(spec, "distance_sigma_mm", "distance_sigma_mm", required=False)
    rel_decl = _num(spec, "distance_relative_denominator", "distance_relative_denominator", required=False)
    if short:
        closure_ok = f_abs <= TRAVERSE_ABSOLUTE_CLOSURE_M + 1e-12
    else:
        closure_ok = rel_den >= rel_lim_den - 1e-9
    checks = {
        "length": {"value_km": length_km, "limit_km": len_lim, "basis": len_basis, "ok": length_km <= len_lim + 1e-12},
        "sides": {"value": legs, "limit": side_cap, "table": f"{row['length_km']:g}/{row['mean_side_km']:g} = {row['length_km'] / row['mean_side_km']:.2f}",
                  "ok": legs <= side_cap},
        "azimuth": {"f_beta_arcsec": f_beta, "limit_arcsec": az_lim, "k": k_az, "n": n_ang, "ok": abs(f_beta) <= az_lim + 1e-9},
        "closure": {"f_n_m": f_n, "f_e_m": f_e, "f_m": f_abs, "relative_denominator": rel_den,
                    "limit_denominator": rel_lim_den, "short": short, "absolute_limit_m": TRAVERSE_ABSOLUTE_CLOSURE_M,
                    "mode": "absolute" if short else "relative", "ok": closure_ok},
        "angle_sigma": None if angle_decl is None else {"value": angle_decl, "limit": row["angle_sigma_arcsec"],
                                                          "ok": angle_decl <= row["angle_sigma_arcsec"] + 1e-12},
        "distance_sigma": None if dist_decl is None else {"value_mm": dist_decl, "limit_mm": row["distance_sigma_mm"],
                                                            "ok": dist_decl <= row["distance_sigma_mm"] + 1e-12},
        "distance_relative": None if rel_decl is None else {"value_denominator": rel_decl,
                                                              "limit_denominator": float(row["distance_relative_denominator"]),
                                                              "ok": rel_decl >= row["distance_relative_denominator"] - 1e-9},
    }
    advisory = {"mean_side": {"value_km": mean_km, "table_km": row["mean_side_km"],
                              "ok": True if relaxed else mean_km <= row["mean_side_km"] + 1e-12,
                              "note": ("1:1000 放长，表 3.3.1 注 2 未给平均边长上限" if relaxed
                                       else "表 3.3.1 平均边长按设计上限理解，条文未写「不应大于」")}}
    hard = [k for k, v in checks.items() if v is not None]
    failed = [k for k in hard if not checks[k]["ok"]]
    return {"name": name, "grade": row["name"], "kind": kind, "orientation": orient, "n_legs": legs, "n_angles": n_ang,
            "length_km": length_km, "mean_side_km": mean_km, "f_beta_arcsec": f_beta, "f_beta_basis": sum_basis,
            "angle_correction_arcsec": v_each * ARCSEC, "checks": checks, "advisory": advisory,
            "failed": failed, "ok": not failed,
            "points": list(spec.get("points") or []), "between_nodes": between, "scale_1000": relaxed}


def traverse_closures(specs: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    """多条导线：逐条检核，并给出多条路线汇总的测角中误差参考值 m_β = √([f_β²/n]/N)。"""
    if not specs:
        raise _error()("没有导线定义")
    items = [traverse_closure(s) for s in specs]
    N = len(items)
    m_beta = sqrt(sum(it["f_beta_arcsec"] ** 2 / it["n_angles"] for it in items) / N)
    grades = {it["grade"] for it in items}
    ref = None
    if len(grades) == 1:
        row = grade_row(next(iter(grades)))
        ref = {"m_beta_arcsec": m_beta, "n_routes": N, "table_arcsec": row["angle_sigma_arcsec"],
               "ok": m_beta <= row["angle_sigma_arcsec"] + 1e-12,
               "note": "由方位角闭合差估计，仅供参考；标准没有给样本量门槛，N 小时没有统计意义，不计入不合格项"}
    else:
        ref = {"m_beta_arcsec": m_beta, "n_routes": N, "table_arcsec": None, "ok": None,
               "note": "各导线等级不同，不与单一表值比较，仅供参考"}
    return {"network": "traverse", "standard": "GB 50026-2020 表 3.3.1", "traverses": items, "n_traverses": N,
            "n_failed": sum(1 for it in items if not it["ok"]), "n_checked": N, "n_unchecked": 0,
            "n_loops": 0, "n_routes": N, "n_repeats": 0, "loops": [], "repeats": [],
            "angle_estimate": ref}


# ---- from a project payload -------------------------------------------------------------------
def _fixed_xy(payload: Mapping[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for p in payload.get("points") or []:
        name = str(p.get("id") or p.get("name") or "")
        if p.get("e") is None or p.get("n") is None:
            continue
        role = str(p.get("role") or "").lower()
        fixed = role in ("fixed", "known", "control") or p.get("fixed") is True
        out[name] = (float(p["n"]), float(p["e"]), fixed)
    return out


def _azimuth(a, b) -> float:
    return degrees(atan2(b[1] - a[1], b[0] - a[0])) % 360.0


def spec_from_payload(payload: Mapping[str, Any], spec: Mapping[str, Any]) -> Dict[str, Any]:
    """按点名从方案观测里取角度和边长，生成 :func:`traverse_closure` 的输入。

    ``spec``：``name``、``grade``、``kind``、``points``（导线点，附合为 P0…Pm，闭合为循环顺序不重复首点）、
    附合另有 ``rear``（P0 之后的已知后视点 Q0）、``front``（Pm 的已知前视点 Q1）。角度取站点处
    rear→front 的顺时针角（即行进方向左角）；边长不分方向；缺少时报错并列出缺哪一条。
    """
    name = str(spec.get("name") or "导线")
    pts = [str(x) for x in (spec.get("points") or [])]
    kind = str(spec.get("kind") or "attached").lower()
    if len(pts) < 2:
        raise _error()(f"导线 {name} 至少要有 2 个导线点")
    xy = _fixed_xy(payload)
    rows = [r for r in payload.get("observations") or [] if r.get("enabled", True)]
    angle_rows: Dict[Any, float] = {}
    dist_rows: Dict[frozenset, float] = {}
    for r in rows:
        kd = str(r.get("type") or r.get("kind") or "").lower()
        if kd == "angle" and r.get("value_deg") is not None:
            angle_rows[(str(r["station"]), str(r["rear"]), str(r["front"]))] = float(r["value_deg"])
        elif kd == "distance" and r.get("value_m") is not None:
            dist_rows.setdefault(frozenset((str(r["from"]), str(r["to"]))), float(r["value_m"]))

    def angle(st: str, rear: str, front: str) -> float:
        if (st, rear, front) in angle_rows:
            return angle_rows[(st, rear, front)]
        if (st, front, rear) in angle_rows:
            return 360.0 - angle_rows[(st, front, rear)]
        raise _error()(f"导线 {name}：缺少 {st} 点的 {rear}→{front} 角度观测")

    def dist(a: str, b: str) -> float:
        v = dist_rows.get(frozenset((a, b)))
        if v is None:
            raise _error()(f"导线 {name}：缺少 {a}–{b} 的边长观测")
        return v

    out: Dict[str, Any] = {k: spec[k] for k in ("name", "grade", "kind", "between_nodes", "scale_1000",
                                                  "angle_sigma_arcsec", "distance_sigma_mm",
                                                  "distance_relative_denominator") if k in spec}
    out["points"] = pts
    if kind == "closed":
        n = len(pts)
        if n < 3:
            raise _error()(f"导线 {name}：闭合导线至少 3 个点")
        out["angles_deg"] = [angle(pts[i], pts[i - 1], pts[(i + 1) % n]) for i in range(n)]
        out["distances_m"] = [dist(pts[i], pts[(i + 1) % n]) for i in range(n)]
        return out
    q0, q1 = str(spec.get("rear") or ""), str(spec.get("front") or "")
    for label, pt in (("rear", q0), ("front", q1), ("起点", pts[0]), ("终点", pts[-1])):
        if pt not in xy or not xy[pt][2]:
            raise _error()(f"导线 {name}：{label} {pt or '（未填）'} 不是已知点（需要固定点坐标）")
    m = len(pts) - 1
    seq = [q0] + pts + [q1]
    out["angles_deg"] = [angle(seq[i], seq[i - 1], seq[i + 1]) for i in range(1, len(seq) - 1)]
    out["distances_m"] = [dist(pts[i], pts[i + 1]) for i in range(m)]
    out["start_azimuth_deg"] = _azimuth(xy[q0], xy[pts[0]])
    out["end_azimuth_deg"] = _azimuth(xy[pts[-1]], xy[q1])
    out["start_n"], out["start_e"] = xy[pts[0]][0], xy[pts[0]][1]
    out["end_n"], out["end_e"] = xy[pts[-1]][0], xy[pts[-1]][1]
    return out


def traverses_from_payload(payload: Mapping[str, Any], specs: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    if not isinstance(specs, (list, tuple)) or not specs:
        raise _error()("没有导线定义（工程元数据 traverses 为空）")
    return traverse_closures([spec_from_payload(payload, s) if "angles_deg" not in s else s for s in specs])


def validate_specs(specs: Any) -> List[Dict[str, Any]]:
    """保存前的结构检查（不要求观测已存在）。"""
    if not isinstance(specs, list):
        raise _error()("导线定义须为数组")
    out: List[Dict[str, Any]] = []
    for i, s in enumerate(specs):
        if not isinstance(s, dict):
            raise _error()(f"第 {i + 1} 条导线定义须为对象")
        grade_row(s.get("grade"))
        kind = str(s.get("kind") or "attached").lower()
        if kind not in ("attached", "closed"):
            raise _error()(f"第 {i + 1} 条导线 kind 须为 attached 或 closed")
        pts = s.get("points")
        if "angles_deg" not in s and (not isinstance(pts, list) or len(pts) < 2):
            raise _error()(f"第 {i + 1} 条导线需要 points（导线点名数组）")
        if kind == "attached" and "angles_deg" not in s and not (s.get("rear") and s.get("front")):
            raise _error()(f"第 {i + 1} 条附合导线需要 rear 与 front（已知后视点、前视点）")
        out.append(dict(s))
    return out


def traverse_markdown(net: Mapping[str, Any], heading: str = "###") -> List[str]:
    def ok(v):
        return "—" if v is None else ("合格" if v else "**超限**")

    lines = [f"{heading} 导线（GB 50026-2020 表 3.3.1）", "",
             f"{net['n_traverses']} 条导线；" + ("全部合格" if net["n_failed"] == 0 else f"{net['n_failed']} 条超限") + "。", "",
             "| 导线 | 等级 | 类型 | 长度 km（限） | 边数（限） | 方位角闭合差 ″（限） | 全长闭合差 | 结论 |",
             "|---|---|---|---|---|---|---|---|"]
    for it in net["traverses"]:
        c = it["checks"]
        cl = c["closure"]
        clo = (f"f = {cl['f_m']:.3f} m ≤ {cl['absolute_limit_m']:g} m（短于表长 1/3）" if cl["short"]
               else f"K = 1/{cl['relative_denominator']:.0f}（≥ 1/{cl['limit_denominator']:.0f}）" if cl["relative_denominator"] != float("inf")
               else "f = 0")
        lines.append(f"| {it['name']} | {it['grade']} | {'附合' if it['kind'] == 'attached' else '闭合'} | "
                     f"{c['length']['value_km']:.3f}（{c['length']['limit_km']:g}） | {c['sides']['value']}（{c['sides']['limit']}） | "
                     f"{c['azimuth']['f_beta_arcsec']:+.1f}（±{c['azimuth']['limit_arcsec']:.1f}） | {clo} | "
                     + ("合格" if it["ok"] else "**超限**（" + "、".join(_LABEL[k] for k in it["failed"]) + "）") + " |")
    lines.append("")
    for it in net["traverses"]:
        adv = it["advisory"]["mean_side"]
        lines.append(f"- {it['name']}：平均边长 {adv['value_km']:.3f} km，表 {adv['table_km']:g} km（提醒：{ok(adv['ok'])}；{adv['note']}）。"
                     f"方位角闭合差 = {it['f_beta_basis']}；平均分配改正 {it['angle_correction_arcsec']:+.2f}″/角。")
        for key, label in (("angle_sigma", "申报测角中误差"), ("distance_sigma", "申报测距中误差"),
                           ("distance_relative", "申报测距相对中误差")):
            v = it["checks"].get(key)
            if v:
                lines.append(f"  - {label}：{v}（{ok(v['ok'])}）")
    est = net.get("angle_estimate")
    if est:
        lines += ["", f"测角中误差估值（参考）m_β = √([f_β²/n]/N) = {est['m_beta_arcsec']:.2f}″（N = {est['n_routes']} 条路线"
                  + (f"，表值 {est['table_arcsec']:g}″，{ok(est['ok'])}" if est.get("table_arcsec") is not None else "")
                  + f"）。{est['note']}。"]
    lines += ["", "导线长度小于表列长度 1/3 时按 §3.3.2 改用绝对闭合差 0.13 m 判定；结点间导线段、1:1000 放长按 §3.3.3 和表注 2。", ""]
    return lines


_LABEL = {"length": "长度", "sides": "边数", "azimuth": "方位角闭合差", "closure": "全长闭合差",
          "angle_sigma": "测角中误差", "distance_sigma": "测距中误差", "distance_relative": "测距相对中误差"}


# ---- project storage ----------------------------------------------------------------------------
def project_specs(project_path: Any) -> List[Dict[str, Any]]:
    """工程元数据 ``traverses`` 里保存的导线定义（没有则空表）。"""
    from .store import load_project
    meta = (load_project(project_path).get("metadata") or {})
    return list(meta.get("traverses") or [])


def save_project_specs(project_path: Any, specs: Any) -> List[Dict[str, Any]]:
    """校验后写入工程元数据（空数组删除该键）。不改动方案，也不影响快照哈希。"""
    from .store import update_project_metadata
    clean = validate_specs(specs)
    update_project_metadata(project_path, {"traverses": clean or None})
    return clean
