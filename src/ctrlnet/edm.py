"""测距与电磁波测距三角高程检核（GB 50026-2020 表 3.3.16、表 4.3.2、表 4.3.3、§3.3.17(4)）——产品模式可选。

**测距（表 3.3.16）** 对每条边判定：

* 一测回读数较差（5 mm 级 ≤ 5 mm，10 mm 级 ≤ 10 mm）；
* 单程各测回较差（5 mm 级 ≤ 7 mm，10 mm 级 ≤ 15 mm），往、返分别判定；
* 往返测距较差 ≤ 2(a + b·D) mm（仅三、四等；a、b 为仪器标称的固定误差 mm 与比例误差系数 mm/km，
  D 为测距长度 km，取往、返平均值；§3.3.14）。一级及以下不要求往返，不判定；
* 每边测回数（往 / 返）只作记录与提示，不计入不合格：表给的是作业要求，实测数据里测回数少于要求时给出提示。
  表注 2：困难时可用不同时段测量代替往返；填入时请在 ``different_periods`` 里标明，报告会记录。

**电磁波测距三角高程（表 4.3.2、4.3.3）**，四等 / 五等：

* 边长 ≤ 1 km；观测方式须为对向观测（只有单向高差的边按「观测方式」不合格）；
* 对向观测高差较差 |h_往 + h_返| ≤ 40√D（四等）/ 60√D（五等），mm，D 为测距边长 km；
  h_往、h_返 是各自测站出发的高差（方向相反、符号相反），应已按 §4.3.4(1) 作地球曲率和折光差改正；
* 附合路线或环线闭合差 W ≤ 20√ΣD（四等）/ 30√ΣD（五等），mm，ΣD 为路线上测距边长度之和 km；
* 路线长度不超过相应等级水准路线的长度限值（表 4.2.1 注，四等 16 km；五等没有限值，不判定）；
* 每千米高差全中误差 M_W = √([WW/ΣD]/N) 不大于 10 mm（四等）/ 15 mm（五等），N 为附合路线和闭合环个数
  （§4.3.4(2) 引公式 4.2.9-2；公式里的 N 包含附合路线）；
* 垂直角观测（表 4.3.3，仅在给出实测值时判定）：指标差较差四等 ≤ 7″、五等 ≤ 10″，测回较差同；
  测回数（四等 3、五等 2）只作提示；
* ``for_distance_reduction``：这些高差用于修正测距边时，按 §3.3.17(4) 对向观测高差较差与垂直角限差放宽到
  五等值的 2 倍（120√D mm、20″），2007 版同条写作「放宽 1 倍」。

起讫点的精度等级（四等应起讫于不低于三等水准的高程点，五等不低于四等）软件无从判断，只在报告中提示。

数值来自 GB 50026-2020 扫描页（表 3.3.16：PDF 第 36 页，印刷页 22；表 4.3.2：第 52 页，印刷页 38；
表 4.3.3：第 53 页，印刷页 39），人工读取后与 2007 公开文本层（表 3.3.18、表 4.3.2、表 4.3.3）交叉核对，见
:mod:`ctrlnet.gb50026_limits`。
"""

from __future__ import annotations

from math import sqrt
from typing import Any, Dict, List, Mapping, Optional, Sequence

from .gb50026_limits import (DISTANCE_OBS_2020, GNSS_HEIGHT_2020, TRIG_FOR_DISTANCE_FACTOR, TRIG_HEIGHT_2020,
                             TRIG_VERTICAL_2020)

EPS = 1e-9
RANGING_GRADES = {"3": "三等", "三": "三等", "三等": "三等", "4": "四等", "四": "四等", "四等": "四等",
                  "1": "一级", "一级": "一级", "2": "二、三级", "二级": "二、三级", "三级": "二、三级",
                  "二、三级": "二、三级"}
TRIG_GRADES = {"4": "四等", "四": "四等", "四等": "四等", "5": "五等", "五": "五等", "五等": "五等"}
ROUTE_LENGTH_KM = {"四等": 16.0, "五等": None}  # 表 4.3.2 注 3 → 表 4.2.1 水准路线长度（四等 16 km；五等无限值）


def _error():
    from .closures import ClosureError
    return ClosureError


def _num(v: Any, label: str, *, positive: bool = False) -> float:
    try:
        x = float(v)
    except (TypeError, ValueError) as exc:
        raise _error()(f"{label}须为数字") from exc
    if x != x or abs(x) == float("inf"):
        raise _error()(f"{label}须为有限数")
    if positive and x <= 0:
        raise _error()(f"{label}必须大于 0")
    return x


def _opt(spec: Mapping[str, Any], key: str, label: str, *, positive: bool = False) -> Optional[float]:
    v = spec.get(key)
    return None if v in (None, "") else _num(v, label, positive=positive)


# ==== 测距 =======================================================================================
def ranging_row(grade: Any, instrument_mm: Any = None) -> Dict[str, Any]:
    key = RANGING_GRADES.get(str(grade if grade is not None else "").strip())
    if key is None:
        raise _error()(f"测距等级 {grade!r} 无法识别（三等 / 四等 / 一级 / 二级 / 三级）")
    text = str(instrument_mm if instrument_mm not in (None, "") else "10").lower().replace("mm", "").replace("级", "").strip()
    try:
        inst = float(text)
    except ValueError as exc:
        raise _error()(f"仪器精度等级 {instrument_mm!r} 须为 5 或 10（mm 级）") from exc
    if inst not in (5.0, 10.0):
        raise _error()("仪器精度等级须为 5 或 10（mm 级仪器，表 3.3.16）")
    wanted = f"{inst:g}mm 级"
    for row in DISTANCE_OBS_2020:
        if row["grade"] == key and (row["instrument"] == wanted):
            return dict(row, used_instrument=wanted, note=None)
    # 一级及以下表里只列 10 mm 级仪器；用 5 mm 级仪器时按该行（10 mm 级）要求判定。
    for row in DISTANCE_OBS_2020:
        if row["grade"] == key:
            return dict(row, used_instrument=row["instrument"],
                        note=f"表 3.3.16 对{key}只列 {row['instrument']}仪器，用 {wanted}仪器时仍按该行判定")
    raise _error()(f"表 3.3.16 没有 {key} 的行")  # pragma: no cover


def _sets(spec: Mapping[str, Any], key: str, mean_key: str, label: str) -> List[Dict[str, Any]]:
    raw = spec.get(key)
    out: List[Dict[str, Any]] = []
    if raw in (None, ""):
        m = _opt(spec, mean_key, f"{label}平均值（{mean_key}）", positive=True)
        return [] if m is None else [{"mean_m": m, "n_readings": None, "spread_mm": None}]
    if not isinstance(raw, (list, tuple)) or not raw:
        raise _error()(f"{label}（{key}）须为非空数组：每项是一测回读数数组（m）或该测回的平均值（m）")
    for i, item in enumerate(raw, 1):
        if isinstance(item, (list, tuple)):
            vals = [_num(x, f"{label}第 {i} 测回读数", positive=True) for x in item]
            if not vals:
                raise _error()(f"{label}第 {i} 测回没有读数")
            out.append({"mean_m": sum(vals) / len(vals), "n_readings": len(vals),
                        "spread_mm": (max(vals) - min(vals)) * 1000.0 if len(vals) >= 2 else None})
        else:
            out.append({"mean_m": _num(item, f"{label}第 {i} 测回", positive=True), "n_readings": None, "spread_mm": None})
    return out


def _check(value: Optional[float], limit: Optional[float], **extra: Any) -> Dict[str, Any]:
    ok = None if value is None or limit is None else abs(value) <= limit + EPS
    return dict({"value": value, "limit": limit, "ok": ok}, **extra)


def ranging_check(spec: Mapping[str, Any]) -> Dict[str, Any]:
    """一条边的表 3.3.16 检核；字段见模块文档。"""
    name = str(spec.get("name") or "边")
    row = ranging_row(spec.get("grade"), spec.get("instrument_mm"))
    fwd = _sets(spec, "forward_sets", "forward_m", "往测")
    back = _sets(spec, "back_sets", "back_m", "返测")
    if not fwd:
        raise _error()(f"边 {name} 没有往测观测（forward_sets 或 forward_m）")
    checks: Dict[str, Any] = {}
    spreads = [s["spread_mm"] for s in fwd + back if s["spread_mm"] is not None]
    checks["reading_diff"] = _check(max(spreads) if spreads else None, row["reading_diff_mm"],
                                    n_sets_judged=len(spreads))

    def set_diff(sets):
        if len(sets) < 2:
            return None
        means = [s["mean_m"] for s in sets]
        return (max(means) - min(means)) * 1000.0

    checks["set_diff_forward"] = _check(set_diff(fwd), row["set_diff_mm"])
    checks["set_diff_back"] = _check(set_diff(back), row["set_diff_mm"])
    m_f = sum(s["mean_m"] for s in fwd) / len(fwd)
    m_b = sum(s["mean_m"] for s in back) / len(back) if back else None
    a, b = _opt(spec, "a_mm", "仪器标称固定误差 a_mm"), _opt(spec, "b_mm_per_km", "仪器标称比例误差系数 b_mm_per_km")
    for v, lab in ((a, "a_mm"), (b, "b_mm_per_km")):
        if v is not None and v < 0:
            raise _error()(f"{lab} 不能为负")
    rt: Dict[str, Any] = {"required": row["round_trip"] is not None, "value": None, "limit": None, "ok": None,
                          "note": None, "d_km": None}
    if row["round_trip"] is None:
        rt["note"] = "一级及以下表 3.3.16 不要求往返测"
    elif m_b is None:
        rt["note"] = "缺返测；困难时可用不同时段测量代替往返（表注 2），请把代替观测填为返测并设 different_periods"
    elif a is None or b is None:
        rt["note"] = "缺仪器标称精度 a_mm / b_mm_per_km，无法判定 2(a+b·D)"
    else:
        d_km = (m_f + m_b) / 2.0 / 1000.0
        rt.update(value=(m_f - m_b) * 1000.0, limit=2.0 * (a + b * d_km), ok=None, d_km=d_km)
        rt["ok"] = abs(rt["value"]) <= rt["limit"] + EPS
        if spec.get("different_periods"):
            rt["note"] = "返测以不同时段测量代替（表注 2）"
    checks["round_trip"] = rt
    hints = []
    need_f, need_b = row["sets_forward"], row["sets_back"]
    if spec.get("forward_sets") not in (None, "") and len(fwd) < need_f:
        hints.append(f"往测 {len(fwd)} 测回，表 3.3.16 要求 {need_f} 测回")
    if need_b and spec.get("back_sets") not in (None, "") and len(back) < need_b:
        hints.append(f"返测 {len(back)} 测回，表 3.3.16 要求 {need_b} 测回")
    if spec.get("forward_sets") in (None, ""):
        hints.append(f"只给了平均值，往测测回数无法核对（表 3.3.16 要求 {need_f} 测回，一测回 = 盘左盘右各测 1 次）")
    failed = [k for k, v in checks.items() if v["ok"] is False]
    judged = [k for k, v in checks.items() if v["ok"] is not None]
    return {"name": name, "pair": spec.get("pair"), "source": spec.get("source"),
            "grade": row["grade"], "instrument": row["used_instrument"], "instrument_note": row["note"],
            "forward_m": m_f, "back_m": m_b, "n_forward_sets": len(fwd), "n_back_sets": len(back),
            "required_sets": {"forward": need_f, "back": need_b}, "checks": checks, "hints": hints,
            "ok": None if not judged else not failed, "failed": failed}


def ranging_closures(specs: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    if not isinstance(specs, (list, tuple)) or not specs:
        raise _error()("没有测距边定义（ranging 为空）")
    sides = [ranging_check(s) for s in specs]
    judged = [s for s in sides if s["ok"] is not None]
    return {"network": "ranging", "sides": sides, "n_sides": len(sides), "n_checked": len(judged),
            "n_failed": sum(1 for s in judged if not s["ok"]), "n_unchecked": len(sides) - len(judged)}


# ==== 电磁波测距三角高程 ===========================================================================
def trig_row(grade: Any) -> Dict[str, Any]:
    key = TRIG_GRADES.get(str(grade if grade is not None else "").strip())
    if key is None:
        raise _error()(f"三角高程等级 {grade!r} 无法识别（四等 / 五等；表 4.3.2）")
    row = next(r for r in TRIG_HEIGHT_2020 if r["name"] == key)
    vert = next(r for r in TRIG_VERTICAL_2020 if r["name"] == key)
    return dict(row, vertical=vert)


def trig_side_check(side: Mapping[str, Any], row: Mapping[str, Any], *, for_distance_reduction: bool = False) -> Dict[str, Any]:
    frm, to = str(side.get("from") or ""), str(side.get("to") or "")
    if not frm or not to or frm == to:
        raise _error()("三角高程边需要不同的 from / to 点名")
    name = f"{frm}–{to}"
    if side.get("d_km") not in (None, ""):
        d_km = _num(side["d_km"], f"边 {name} 的 d_km", positive=True)
    elif side.get("d_m") not in (None, ""):
        d_km = _num(side["d_m"], f"边 {name} 的 d_m", positive=True) / 1000.0
    else:
        raise _error()(f"边 {name} 缺 d_km 或 d_m（测距边长）")
    h_f = _opt(side, "dh_forward_m", f"边 {name} 的往测高差")
    h_b = _opt(side, "dh_back_m", f"边 {name} 的返测高差")
    if h_f is None:
        raise _error()(f"边 {name} 缺 dh_forward_m（从 from 点观测的高差，m）")
    five = next(r for r in TRIG_HEIGHT_2020 if r["name"] == "五等")
    five_v = next(r for r in TRIG_VERTICAL_2020 if r["name"] == "五等")
    # §3.3.17(4)：用于修正测距边时，不宜超过五等值的 2 倍（与本网自身等级无关）
    k_recip = TRIG_FOR_DISTANCE_FACTOR * five["reciprocal_k"] if for_distance_reduction else row["reciprocal_k"]
    checks: Dict[str, Any] = {"length": _check(d_km, row["side_km_max"])}
    recip = {"value": None, "limit": k_recip * sqrt(d_km), "k": k_recip, "ok": None, "note": None}
    if h_b is None:
        mode = {"required": "对向观测", "ok": False, "note": "只有单向高差，表 4.3.2 观测方式要求对向观测"}
        recip["note"] = "没有返觇高差，无法判定对向较差"
        mean_dh = h_f
    else:
        recip["value"] = abs(h_f + h_b) * 1000.0
        recip["ok"] = recip["value"] <= recip["limit"] + EPS
        mode = {"required": "对向观测", "ok": True, "note": None}
        mean_dh = (h_f - h_b) / 2.0
    checks["reciprocal"] = recip
    checks["mode"] = mode
    vert = side.get("vertical") or {}
    if not isinstance(vert, Mapping):
        raise _error()(f"边 {name} 的 vertical 须为对象")
    vr = row["vertical"]
    if for_distance_reduction:
        lim_idx = TRIG_FOR_DISTANCE_FACTOR * five_v["index_spread_arcsec"]
        lim_set = TRIG_FOR_DISTANCE_FACTOR * five_v["set_spread_arcsec"]
    else:
        lim_idx, lim_set = vr["index_spread_arcsec"], vr["set_spread_arcsec"]
    checks["index_spread"] = _check(_opt(vert, "index_spread_arcsec", "指标差较差"), lim_idx)
    checks["set_spread"] = _check(_opt(vert, "set_spread_arcsec", "测回较差"), lim_set)
    hints: List[str] = []
    sets = vert.get("sets")
    if sets not in (None, ""):
        n = int(_num(sets, f"边 {name} 的垂直角测回数"))
        if n < vr["sets"]:
            hints.append(f"垂直角 {n} 测回，表 4.3.3 要求 {vr['sets']} 测回（{vr['instrument']}）")
    hints.append(f"表 4.3.3 边长测量：{vr['edm_instrument']}，{vr['edm_times']}")
    failed = [k for k, v in checks.items() if v["ok"] is False]
    judged = [k for k, v in checks.items() if v["ok"] is not None]
    return {"name": name, "from": frm, "to": to, "source": side.get("source"), "d_km": d_km, "dh_forward_m": h_f, "dh_back_m": h_b,
            "dh_mean_m": mean_dh, "checks": checks, "hints": hints, "ok": None if not judged else not failed,
            "failed": failed}


_TRIG_LABEL = {"length": "边长", "reciprocal": "对向较差", "mode": "观测方式", "index_spread": "指标差较差",
               "set_spread": "测回较差"}


def trig_height_closure(spec: Mapping[str, Any]) -> Dict[str, Any]:
    """一个电磁波测距三角高程网的表 4.3.2 / 4.3.3 检核。

    ``spec``：``grade``（四等 / 五等）、``known``（已知点高程 {点名: H m}）、``sides``（见 :func:`trig_side_check`）、
    可选 ``for_distance_reduction``。
    """
    from .closures import leveling_closures
    if not isinstance(spec, Mapping):
        raise _error()("三角高程定义须为对象")
    row = trig_row(spec.get("grade"))
    reduction = bool(spec.get("for_distance_reduction"))
    sides_in = spec.get("sides")
    if not isinstance(sides_in, (list, tuple)) or not sides_in:
        raise _error()("三角高程定义没有 sides（测距边）")
    known = spec.get("known") or {}
    if not isinstance(known, Mapping):
        raise _error()("known 须为 {点名: 高程 m}")
    sides = [trig_side_check(s, row, for_distance_reduction=reduction) for s in sides_in]
    seen = set()
    for s in sides:
        key = frozenset((s["from"], s["to"]))
        if key in seen:
            raise _error()(f"边 {s['name']} 重复；同一对点请合并为对向观测（dh_forward_m + dh_back_m）")
        seen.add(key)
    names = sorted({n for s in sides for n in (s["from"], s["to"])} | {str(k) for k in known})
    pts = [{"name": n, "H": (_num(known[n], f"已知点 {n} 的高程") if n in known else None), "fixed": n in known}
           for n in names]
    obs = [{"id": s["name"], "from": s["from"], "to": s["to"], "dh": s["dh_mean_m"], "length_km": s["d_km"]} for s in sides]
    lev = leveling_closures(pts, obs, grade=f"{row['loop_k']:g}")
    loops = []
    cap = ROUTE_LENGTH_KM.get(row["name"])
    for lp in lev["loops"]:
        item = {"kind": lp["kind"], "route": lp["route"], "n": lp["n"], "length_km": lp["length_km"],
                "w_mm": lp["w_mm"], "limit_mm": lp["limit_mm"], "ok": lp["ok"],
                "length_limit_km": cap,
                "length_ok": None if cap is None or lp["length_km"] is None else lp["length_km"] <= cap + EPS}
        loops.append(item)
    judged = [lp for lp in loops if lp["length_km"]]
    mw = sqrt(sum(lp["w_mm"] ** 2 / lp["length_km"] for lp in judged) / len(judged)) if judged else None
    mw_item = {"value": mw, "limit": row["sigma_km_mm"], "n": len(judged),
               "ok": None if mw is None else mw <= row["sigma_km_mm"] + EPS,
               "note": "M_W = √([WW/ΣD]/N)，N 为附合路线和闭合环个数（§4.3.4(2)，公式 4.2.9-2）"}
    n_failed = (sum(1 for s in sides if s["ok"] is False)
                + sum(1 for lp in loops if lp["ok"] is False or lp["length_ok"] is False)
                + (1 if mw_item["ok"] is False else 0))
    notes = [f"起讫点精度等级：{row['name']}应起讫于不低于{'三等水准' if row['name'] == '四等' else '四等'}的高程点上（表 4.3.2 注 2，软件无从判断，请自行确认）"]
    if reduction:
        notes.append("用于修正测距边：对向观测高差较差与垂直角限差按五等的 2 倍（§3.3.17(4)）")
    return {"network": "trig_height", "grade": row["name"], "for_distance_reduction": reduction,
            "limits": {"sigma_km_mm": row["sigma_km_mm"], "side_km_max": row["side_km_max"],
                       "reciprocal_k": TRIG_FOR_DISTANCE_FACTOR * 60.0 if reduction else row["reciprocal_k"], "loop_k": row["loop_k"]},
            "sides": sides, "loops": loops, "n_sides": len(sides), "n_loops": len(loops), "mw": mw_item,
            "notes": notes, "n_failed": n_failed,
            "n_checked": sum(1 for s in sides if s["ok"] is not None) + sum(1 for lp in loops if lp["ok"] is not None)}


# ==== 卫星定位高程检验（§4.4.5） ====================================================================
def gnss_height_check(spec: Mapping[str, Any]) -> Dict[str, Any]:
    """卫星定位高程成果检验（GB 50026-2020 §4.4.5）：检查路线高差较差 Δh ≤ 30√D mm；检测点数不少于全部高程点的 5%
    且不少于 3 个。

    ``spec``：``checks`` 数组，每项 ``from``、``to``（检测点点名）、``dh_gnss_m``（卫星定位高程之差，to − from）、
    ``dh_ref_m``（水准或三角高程测得的同一高差）、``d_km``（检查路线长度）；可选 ``n_height_points``
    （全部高程点数）。检测点数按 checks 里出现的不同点名计。
    """
    if not isinstance(spec, Mapping) or not isinstance(spec.get("checks"), (list, tuple)) or not spec["checks"]:
        raise _error()("gnss_height 需要 checks 数组")
    k = GNSS_HEIGHT_2020["k"]
    items, names = [], set()
    for i, c in enumerate(spec["checks"], 1):
        frm, to = str(c.get("from") or ""), str(c.get("to") or "")
        if not frm or not to or frm == to:
            raise _error()(f"gnss_height 第 {i} 项需要不同的 from / to")
        d_km = _num(c.get("d_km"), f"{frm}–{to} 的检查路线长度 d_km", positive=True)
        diff = (_num(c.get("dh_gnss_m"), f"{frm}–{to} 的 dh_gnss_m") - _num(c.get("dh_ref_m"), f"{frm}–{to} 的 dh_ref_m")) * 1000.0
        lim = k * sqrt(d_km)
        names.update((frm, to))
        items.append({"from": frm, "to": to, "d_km": d_km, "diff_mm": diff, "limit_mm": lim, "ok": abs(diff) <= lim + EPS})
    total = _opt(spec, "n_height_points", "全部高程点数 n_height_points", positive=True)
    need = GNSS_HEIGHT_2020["min_points"]
    if total:
        import math
        need = max(GNSS_HEIGHT_2020["min_points"], math.ceil(total * GNSS_HEIGHT_2020["min_fraction"] - 1e-9))
    count = {"value": len(names), "required": need, "n_height_points": total,
             "ok": len(names) >= need,
             "note": "检测点数 = checks 里出现的不同点名；" + ("按全部高程点数 5% 与 3 个取大者" if total else "没有给全部高程点数，只按不少于 3 个点判定")}
    n_failed = sum(1 for it in items if not it["ok"]) + (0 if count["ok"] else 1)
    return {"network": "gnss_height", "checks": items, "count": count, "n_checks": len(items),
            "n_checked": len(items) + 1, "n_failed": n_failed}


# ==== 输出、存取 ===================================================================================
def edm_networks(specs: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """``{"ranging": [...], "trig_height": {...}}`` → 网络结果列表（缺哪个就不出哪个）。"""
    if not isinstance(specs, Mapping):
        raise _error()("测距 / 三角高程定义须为对象，含 ranging 数组和 / 或 trig_height 对象")
    nets: List[Dict[str, Any]] = []
    if specs.get("ranging"):
        nets.append(ranging_closures(specs["ranging"]))
    if specs.get("trig_height"):
        nets.append(trig_height_closure(specs["trig_height"]))
    if specs.get("gnss_height"):
        nets.append(gnss_height_check(specs["gnss_height"]))
    if not nets:
        raise _error()("没有测距 / 三角高程定义（工程元数据 edm_checks 为空）")
    return nets


def _fmt(v: Optional[float], d: int = 2) -> str:
    return "—" if v is None else f"{v:.{d}f}"


def _ok(v: Optional[bool]) -> str:
    return "—" if v is None else ("合格" if v else "**超限**")


def edm_markdown(net: Mapping[str, Any], heading: str = "###") -> List[str]:
    if net["network"] == "ranging":
        lines = [f"{heading} 测距（GB 50026-2020 表 3.3.16）", "",
                 f"{net['n_sides']} 条边，已判定 {net['n_checked']} 条；" + ("没有超限" if net["n_failed"] == 0 else f"{net['n_failed']} 条超限") + "。", "",
                 "| 边 | 等级 / 仪器 | 往 / 返测回 | 读数较差 mm（限） | 单程测回较差 往 / 返 mm（限） | 往返较差 mm（限 2(a+bD)） | 结论 |",
                 "|---|---|---|---|---|---|---|"]
        for s in net["sides"]:
            c = s["checks"]
            rt = c["round_trip"]
            lines.append(f"| {s['name']} | {s['grade']} / {s['instrument']} | {s['n_forward_sets']} / {s['n_back_sets']}"
                         f"（要求 {s['required_sets']['forward']} / {s['required_sets']['back'] or '—'}） | "
                         f"{_fmt(c['reading_diff']['value'])}（{c['reading_diff']['limit']:g}） | "
                         f"{_fmt(c['set_diff_forward']['value'])} / {_fmt(c['set_diff_back']['value'])}（{c['set_diff_forward']['limit']:g}） | "
                         + (f"{rt['value']:+.2f}（{rt['limit']:.2f}）" if rt["value"] is not None else "—") + f" | {_ok(s['ok'])} |")
        lines.append("")
        for s in net["sides"]:
            for h in s["hints"] + ([s["instrument_note"]] if s["instrument_note"] else []):
                lines.append(f"- {s['name']}：提示：{h}")
            note = s["checks"]["round_trip"]["note"]
            if note:
                lines.append(f"- {s['name']}：{note}")
        lines += ["", "往返较差 D 取往返平均长度（km）；测回数只作提示，不计入不合格。一测回是全站仪盘左、盘右各测 1 次（表 3.3.16 注 1）。", ""]
        return lines
    if net["network"] == "gnss_height":
        c = net["count"]
        lines = [f"{heading} 卫星定位高程检验（GB 50026-2020 §4.4.5）", "",
                 f"{net['n_checks']} 条检查路线；检测点数 {c['value']}（要求不少于 {c['required']}，{_ok(c['ok'])}）；"
                 + ("没有超限" if net["n_failed"] == 0 else f"{net['n_failed']} 项超限") + "。", "",
                 "| 检查路线 | D (km) | Δh = dh_GNSS − dh_参考 (mm) | 限差 30√D (mm) | 结论 |", "|---|---|---|---|---|"]
        for it in net["checks"]:
            lines.append(f"| {it['from']}–{it['to']} | {it['d_km']:.3f} | {it['diff_mm']:+.1f} | {it['limit_mm']:.1f} | {_ok(it['ok'])} |")
        lines += ["", c["note"] + "。", ""]
        return lines
    lim = net["limits"]
    lines = [f"{heading} 电磁波测距三角高程（GB 50026-2020 表 4.3.2、4.3.3，{net['grade']}）", "",
             f"{net['n_sides']} 条边、{net['n_loops']} 个环 / 附合路线；" + ("没有超限" if net["n_failed"] == 0 else f"{net['n_failed']} 项超限") + "。", "",
             f"| 边 | D (km，≤ {lim['side_km_max']:g}) | 往测 dh (m) | 返测 dh (m) | 对向较差 mm（限 {lim['reciprocal_k']:g}√D） | 结论 |",
             "|---|---|---|---|---|---|"]
    for s in net["sides"]:
        r = s["checks"]["reciprocal"]
        lines.append(f"| {s['name']} | {s['d_km']:.3f} | {s['dh_forward_m']:+.4f} | "
                     + (f"{s['dh_back_m']:+.4f}" if s["dh_back_m"] is not None else "—") + " | "
                     + (f"{r['value']:.1f}（{r['limit']:.1f}）" if r["value"] is not None else "—")
                     + " | " + ("合格" if s["ok"] else "**超限**（" + "、".join(_TRIG_LABEL[k] for k in s["failed"]) + "）" if s["ok"] is False else "—") + " |")
    if net["loops"]:
        lines += ["", f"| 类型 | 路线 | ΣD (km) | W (mm) | 限差 {lim['loop_k']:g}√ΣD (mm) | 路线长度限值 | 结论 |", "|---|---|---|---|---|---|---|"]
        for lp in net["loops"]:
            cap = lp["length_limit_km"]
            lines.append(f"| {'环' if lp['kind'] == 'loop' else '附合'} | {lp['route']} | {_fmt(lp['length_km'], 3)} | {lp['w_mm']:+.1f} | "
                         f"{_fmt(lp['limit_mm'], 1)} | " + (f"{cap:g} km" if cap else "—") + " | "
                         + _ok(None if lp["ok"] is None and lp["length_ok"] is None else (lp["ok"] is not False and lp["length_ok"] is not False)) + " |")
    mw = net["mw"]
    if mw["value"] is not None:
        lines += ["", f"每千米高差全中误差 M_W = {mw['value']:.2f} mm（N = {mw['n']}，限 {mw['limit']:g} mm，{_ok(mw['ok'])}）。{mw['note']}。"]
    for s in net["sides"]:
        for h in s["hints"][:-1]:
            lines.append(f"- {s['name']}：提示：{h}")
    if net["sides"]:
        lines.append(f"- {net['sides'][0]['hints'][-1]}")
    lines += [f"- {n}" for n in net["notes"]]
    lines += ["", "对向较差 = |h往 + h返|（h往、h返为各测站出发的高差，应已改正地球曲率和折光差，§4.3.4(1)）；D 为测距边长 km。", ""]
    return lines


def validate_specs(specs: Any) -> Dict[str, Any]:
    """保存前的结构检查（不要求数据完整，计算时再报错）。"""
    if not isinstance(specs, Mapping):
        raise _error()("测距 / 三角高程定义须为对象，含 ranging 数组和 / 或 trig_height 对象")
    out: Dict[str, Any] = {}
    rng = specs.get("ranging")
    if rng not in (None, [], ""):
        if not isinstance(rng, list):
            raise _error()("ranging 须为数组")
        for i, s in enumerate(rng, 1):
            if not isinstance(s, dict):
                raise _error()(f"ranging 第 {i} 项须为对象")
            ranging_row(s.get("grade"), s.get("instrument_mm"))
        out["ranging"] = [dict(s) for s in rng]
    th = specs.get("trig_height")
    if th not in (None, {}, ""):
        if not isinstance(th, dict):
            raise _error()("trig_height 须为对象")
        trig_row(th.get("grade"))
        if not isinstance(th.get("sides"), list) or not th["sides"]:
            raise _error()("trig_height 需要 sides 数组")
        for i, s in enumerate(th["sides"], 1):
            if not isinstance(s, dict) or not s.get("from") or not s.get("to"):
                raise _error()(f"trig_height.sides 第 {i} 项需要 from / to")
        out["trig_height"] = dict(th)
    gh = specs.get("gnss_height")
    if gh not in (None, {}, ""):
        if not isinstance(gh, dict) or not isinstance(gh.get("checks"), list) or not gh["checks"]:
            raise _error()("gnss_height 需要 checks 数组")
        out["gnss_height"] = dict(gh)
    auto = specs.get("auto")
    if auto not in (None, {}, ""):
        if not isinstance(auto, dict):
            raise _error()("auto 须为对象（traverse_grade、ranging、trig）")
        if auto.get("traverse_grade"):
            from .traverse import grade_row
            grade_row(auto["traverse_grade"])
        if auto.get("ranging"):
            ranging_row(auto["ranging"].get("grade"), auto["ranging"].get("instrument_mm"))
        if auto.get("trig") and auto["trig"].get("grade"):
            trig_row(auto["trig"]["grade"])
        out["auto"] = dict(auto)
    return out


def project_specs(project_path: Any) -> Dict[str, Any]:
    from .store import load_project
    meta = (load_project(project_path).get("metadata") or {})
    return dict(meta.get("edm_checks") or {})


def save_project_specs(project_path: Any, specs: Any) -> Dict[str, Any]:
    from .store import update_project_metadata
    clean = validate_specs(specs)
    update_project_metadata(project_path, {"edm_checks": clean or None})
    return clean
