"""从工程已有观测自动配对取数：导线、测距往返、三角高程对向观测（产品模式可选，默认关闭）。

配对规则（全部列在结果的 ``pairing.rules`` 里，无法配对的逐条列在 ``unpaired``）：

**测距往返（表 3.3.16）**
* 只看已启用的距离观测。同一对点（不分方向）的观测放在一起；第一条观测的方向为「往」，反方向为「返」，
  同方向的多条观测当作该方向的多个测回，每条取一个测回平均值，用来判单程各测回较差。
* 距离取归算前的原值（已做归算时取 ``metadata.reduction.raw_value_m``），往返都是斜距或都是平距才配对；
  类型不同的列为无法配对。
* 往返较差只对三、四等判定（表 3.3.16）。一级及以下没有返测要求，只有单向观测也不算缺项，只判测回较差。
* 仪器标称精度 a、b：先取设置里的 ``a_mm``、``b_mm_per_km``，没有则取观测行的先验 ``a_m``（×1000）、
  ``b_ppm``，两者可能与仪器标称不同，不同时请在设置里填写，或用手填 ``ranging`` 覆盖。
* 观测行没有每测回的读数，所以一测回读数较差无法判定（结果里为空）。

**三角高程对向观测（表 4.3.2、4.3.3）**
* 只看带天顶距 ``zenith_deg`` 的距离观测（斜距）。必须有仪器高 ``hi_m`` 和觇标高 ``ht_m``，缺哪个就列为无法配对，
  不当作 0 处理。
* 单向高差 = 精确球面三角形（含大气折光系数 k，默认 0.13，同 :mod:`ctrlnet.reduction`）算出的轴线高差，再换算到点位：
  ``Δh = Δh轴线 − ht + hi``，球半径取 6371 km（对 1 km 内的边，半径差 0.5% 引起的差不到 0.5 mm，对向平均时更小）。
  这一步同时完成地球曲率和折光差的改正（§4.3.4(1)）。
* 同一对点的反方向观测为「返觇」；同方向多条取平均，天顶距之差（″）当作测回较差。指标差较差需要盘左盘右读数，
  观测行里没有，所以不判定。
* 已知高程 = 固定点（``fixed``）里有 ``elevation_m`` 的点。D 取各条斜距的平均值。
* 只有单向高差的边照样放进网里并按「观测方式」不合格，同时列在 ``unpaired``。

**导线（表 3.3.1）**
* 一个测站只有一组角度（同后视、同前视的重复角取平均不做，直接作为「重复角，无法自动识别」列出）。
* 两个测站互为对方的后视或前视、且之间有边长观测，则连成一条链；整环都连通为闭合导线（至少 3 点）；
  链两端的测站须是固定点，其另一侧的后视 / 前视点也须是固定点，作为附合导线。
* 每个测站的角度就是导线左角（站点处后视→前视的顺时针角）；等级取设置 ``traverse_grade``。

**手填覆盖**：手填 ``traverses`` 里与自动导线共用任何一个测站的，自动导线让位；手填 ``ranging`` 里 ``pair`` 或
``name`` 对上同一对点的，自动测距让位；手填 ``trig_height.sides`` 里同一对点的边，自动边让位（已知高程、等级以手填为准，
没有手填才用自动值）。让位的条目列在 ``overridden``。
"""

from __future__ import annotations

from math import sqrt
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

DEFAULT_REFRACTION_K = 0.13  # 与 ctrlnet.reduction.ReductionOptions 默认相同
EARTH_RADIUS_M = 6371000.0


def _error():
    from .closures import ClosureError
    return ClosureError


def _stored_rows(project_path: Any, scenario_id: Optional[str]) -> Tuple[List[Dict[str, Any]], Dict[str, Dict[str, Any]], Dict[str, Any]]:
    from .store import get_scenario, load_project, snapshot
    snap = snapshot(project_path, scenario_id)
    sid = snap.get("scenario_id") or scenario_id
    rows = [dict(r) for r in get_scenario(project_path, sid)["observations"] if r.get("enabled", True)]
    pts = {str(p["name"]): p for p in load_project(project_path)["points"]}
    return rows, pts, snap["payload"]


def _kind(row: Mapping[str, Any]) -> str:
    from .store import _observation_kind
    return _observation_kind(row)


def _raw_distance(row: Mapping[str, Any]) -> Optional[float]:
    red = ((row.get("metadata") or {}).get("reduction") or {})
    v = red.get("raw_value_m", row.get("value_m"))
    return None if v is None else float(v)


def _ids(rows: Sequence[Mapping[str, Any]]) -> List[str]:
    return [str(r.get("id")) for r in rows]


def _pair_key(row: Mapping[str, Any]) -> Tuple[str, str]:
    return str(row.get("from", row.get("frm"))), str(row.get("to"))


def _norm_pair(a: str, b: str) -> frozenset:
    return frozenset((a, b))


def _manual_ranging_pairs(manual: Sequence[Mapping[str, Any]]) -> set:
    out = set()
    for s in manual or []:
        pair = s.get("pair")
        if isinstance(pair, (list, tuple)) and len(pair) == 2:
            out.add(_norm_pair(str(pair[0]), str(pair[1])))
        name = str(s.get("name") or "")
        for sep in ("–", "-", "—", "~"):
            if sep in name:
                a, _, b = name.partition(sep)
                out.add(_norm_pair(a.strip(), b.strip()))
                break
    return out


# ---- 测距往返 -----------------------------------------------------------------------------------
def pair_ranging(rows: Sequence[Mapping[str, Any]], settings: Mapping[str, Any], manual: Sequence[Mapping[str, Any]]) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    out: Dict[str, Any] = {"pairs": [], "unpaired": [], "overridden": [], "settings": dict(settings or {})}
    grade = (settings or {}).get("grade")
    if not grade:
        out["note"] = "没有设置测距等级（自动配对设置 ranging.grade），未自动配对测距"
        return [], out
    from .edm import ranging_row
    row_t = ranging_row(grade, settings.get("instrument_mm"))
    need_round = row_t["round_trip"] is not None
    groups: Dict[frozenset, List[Mapping[str, Any]]] = {}
    for r in rows:
        if _kind(r) == "distance" and r.get("value_m") is not None and r.get("zenith_deg") is None:
            groups.setdefault(_norm_pair(*_pair_key(r)), []).append(r)
    covered = _manual_ranging_pairs(manual)
    specs: List[Dict[str, Any]] = []
    for key in sorted(groups, key=lambda k: sorted(k)):
        grp = groups[key]
        a0, b0 = _pair_key(grp[0])
        fwd = [r for r in grp if _pair_key(r) == (a0, b0)]
        back = [r for r in grp if _pair_key(r) == (b0, a0)]
        label = f"{a0}–{b0}"
        if key in covered:
            out["overridden"].append({"pair": [a0, b0], "rows": _ids(grp), "reason": "手填 ranging 已覆盖"})
            continue
        types = {str(r.get("distance_type") or "unspecified") for r in grp}
        if len(types) > 1:
            out["unpaired"].append({"pair": [a0, b0], "rows": _ids(grp), "reason": "往返距离类型不一致（" + "、".join(sorted(types)) + "）"})
            continue
        if not back and need_round:
            out["unpaired"].append({"pair": [a0, b0], "rows": _ids(grp), "reason": "只有单向观测，无法判往返较差"})
            continue
        if not back and len(fwd) < 2:
            out["unpaired"].append({"pair": [a0, b0], "rows": _ids(grp), "reason": "只有 1 条单向观测，没有可判定的项"})
            continue
        a_mm = settings.get("a_mm")
        b = settings.get("b_mm_per_km")
        src = "设置"
        if a_mm is None or b is None:
            a_mm = float(fwd[0].get("a", fwd[0].get("a_m", fwd[0].get("sigma_a_m", 0.002)))) * 1000.0
            b = float(fwd[0].get("b_ppm", fwd[0].get("sigma_b_ppm", 2.0)))
            src = "观测行先验 a_m、b_ppm"
        spec = {"name": label, "pair": [a0, b0], "grade": grade, "instrument_mm": settings.get("instrument_mm", 10),
                "a_mm": float(a_mm), "b_mm_per_km": float(b),
                "forward_sets": [_raw_distance(r) for r in fwd],
                "source": {"forward_rows": _ids(fwd), "back_rows": _ids(back), "ab_from": src, "auto": True}}
        if back:
            spec["back_sets"] = [_raw_distance(r) for r in back]
        specs.append(spec)
        out["pairs"].append({"pair": [a0, b0], "forward_rows": _ids(fwd), "back_rows": _ids(back), "ab_from": src})
    return specs, out


# ---- 三角高程 -----------------------------------------------------------------------------------
def _dh_ground(row: Mapping[str, Any], h_from: float, k: float) -> float:
    from .reduction import slope_to_arc
    S = _raw_distance(row)
    red = slope_to_arc(S, radius_m=EARTH_RADIUS_M, h_inst_m=h_from + float(row["hi_m"]), zenith_deg=float(row["zenith_deg"]),
                       refraction_k=k)
    return red["dh_m"] - float(row["ht_m"]) + float(row["hi_m"])


def pair_trig(rows: Sequence[Mapping[str, Any]], points: Mapping[str, Mapping[str, Any]], settings: Mapping[str, Any],
              manual: Optional[Mapping[str, Any]]) -> Tuple[Optional[Dict[str, Any]], Dict[str, Any]]:
    out: Dict[str, Any] = {"sides": [], "unpaired": [], "overridden": [], "settings": dict(settings or {})}
    grade = (settings or {}).get("grade")
    zrows = [r for r in rows if _kind(r) == "distance" and r.get("zenith_deg") is not None and r.get("value_m") is not None]
    if not zrows:
        out["note"] = "没有带天顶距的距离观测，未自动配对三角高程"
        return None, out
    if not grade:
        out["note"] = "没有设置三角高程等级（自动配对设置 trig.grade），未自动配对三角高程"
        return None, out
    from .edm import trig_row
    trig_row(grade)
    k = float(settings.get("refraction_k", DEFAULT_REFRACTION_K))
    if not (0.0 <= k < 1.0):
        raise _error()("大气折光系数 refraction_k 应在 [0, 1)")
    manual_pairs = {_norm_pair(str(s.get("from")), str(s.get("to"))) for s in ((manual or {}).get("sides") or [])}
    groups: Dict[frozenset, List[Mapping[str, Any]]] = {}
    for r in zrows:
        groups.setdefault(_norm_pair(*_pair_key(r)), []).append(r)
    sides: List[Dict[str, Any]] = []
    for key in sorted(groups, key=lambda kk: sorted(kk)):
        grp = groups[key]
        a0, b0 = _pair_key(grp[0])
        if key in manual_pairs:
            out["overridden"].append({"pair": [a0, b0], "rows": _ids(grp), "reason": "手填 trig_height.sides 已覆盖"})
            continue
        missing = [str(r.get("id")) for r in grp if r.get("hi_m") is None or r.get("ht_m") is None]
        if missing:
            out["unpaired"].append({"pair": [a0, b0], "rows": _ids(grp), "reason": "缺仪器高 hi_m 或觇标高 ht_m：" + "、".join(missing)})
            continue
        def h_of(name: str) -> float:
            p = points.get(name) or {}
            v = p.get("elevation_m")
            return float(v) if v is not None else 0.0
        fwd = [r for r in grp if _pair_key(r) == (a0, b0)]
        back = [r for r in grp if _pair_key(r) == (b0, a0)]
        try:
            dh_f = [_dh_ground(r, h_of(a0), k) for r in fwd]
            dh_b = [_dh_ground(r, h_of(b0), k) for r in back]
        except Exception as exc:  # ReductionError 等：如实列出
            out["unpaired"].append({"pair": [a0, b0], "rows": _ids(grp), "reason": f"归算失败：{exc}"})
            continue
        spreads = []
        for side_rows in (fwd, back):
            if len(side_rows) >= 2:
                zs = [float(r["zenith_deg"]) for r in side_rows]
                spreads.append((max(zs) - min(zs)) * 3600.0)
        side = {"from": a0, "to": b0, "d_km": sum(_raw_distance(r) for r in grp) / len(grp) / 1000.0,
                "dh_forward_m": sum(dh_f) / len(dh_f),
                "source": {"forward_rows": _ids(fwd), "back_rows": _ids(back), "auto": True, "refraction_k": k}}
        if dh_b:
            side["dh_back_m"] = sum(dh_b) / len(dh_b)
        else:
            out["unpaired"].append({"pair": [a0, b0], "rows": _ids(grp), "reason": "只有单向天顶距，无返觇（仍放入网中，按观测方式不合格）"})
        vertical: Dict[str, Any] = {}
        if dh_b:
            vertical["sets"] = min(len(fwd), len(back))
        else:
            vertical["sets"] = len(fwd)
        if spreads:
            vertical["set_spread_arcsec"] = max(spreads)
        side["vertical"] = vertical
        sides.append(side)
        out["sides"].append({"pair": [a0, b0], "forward_rows": _ids(fwd), "back_rows": _ids(back)})
    known = {n: float(p["elevation_m"]) for n, p in points.items() if p.get("fixed") and p.get("elevation_m") is not None}
    out["known"] = dict(known)
    man_known = dict((manual or {}).get("known") or {})
    spec_known = dict(known)
    spec_known.update(man_known)
    spec: Dict[str, Any] = {"grade": (manual or {}).get("grade") or grade, "known": spec_known,
                            "sides": list((manual or {}).get("sides") or []) + sides}
    if (manual or {}).get("for_distance_reduction") or settings.get("for_distance_reduction"):
        spec["for_distance_reduction"] = True
    if not spec["sides"]:
        return None, out
    return spec, out


# ---- 导线 ----------------------------------------------------------------------------------------
def pair_traverses(payload: Mapping[str, Any], settings: Mapping[str, Any], manual: Sequence[Mapping[str, Any]]) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    out: Dict[str, Any] = {"routes": [], "unpaired": [], "overridden": [], "settings": {"grade": settings.get("traverse_grade")}}
    grade = settings.get("traverse_grade")
    if not grade:
        out["note"] = "没有设置导线等级（自动配对设置 traverse_grade），未自动识别导线"
        return [], out
    from .traverse import _fixed_xy, grade_row
    grade_row(grade)
    xy = _fixed_xy(payload)
    fixed = {n for n, v in xy.items() if v[2]}
    rows = [r for r in payload.get("observations") or [] if r.get("enabled", True)]
    angles: Dict[str, List[Tuple[str, str]]] = {}
    dist = set()
    for r in rows:
        kd = str(r.get("type") or r.get("kind") or "").lower()
        if kd == "angle" and r.get("value_deg") is not None:
            angles.setdefault(str(r["station"]), []).append((str(r["rear"]), str(r["front"])))
        elif kd == "distance" and r.get("value_m") is not None:
            dist.add(frozenset((str(r["from"]), str(r["to"]))))
    nb: Dict[str, frozenset] = {}
    for st, lst in sorted(angles.items()):
        uniq = {frozenset(x) for x in lst}
        if len(lst) > 1 and len(uniq) == 1 and len(set(lst)) == 1:
            out["unpaired"].append({"station": st, "reason": f"同一站有 {len(lst)} 条相同的角度观测（重复角），不自动识别"})
            continue
        if len(uniq) > 1 or len(lst) > 1:
            out["unpaired"].append({"station": st, "reason": "同一站有多组后视 / 前视，不是单线导线（可能是结点或测站网）"})
            continue
        nb[st] = next(iter(uniq))
    adj: Dict[str, List[str]] = {s: [] for s in nb}
    for s, n in nb.items():
        for t in sorted(n):
            if t in nb and s in nb[t] and frozenset((s, t)) in dist:
                adj[s].append(t)
    seen = set()
    manual_pts = [set(str(p) for p in (m.get("points") or [])) for m in manual or []]
    n_route = 0
    specs: List[Dict[str, Any]] = []
    for start in sorted(adj):
        if start in seen:
            continue
        comp, stack = [], [start]
        while stack:
            u = stack.pop()
            if u in seen:
                continue
            seen.add(u)
            comp.append(u)
            stack.extend(adj[u])
        if len(comp) < 2:
            out["unpaired"].append({"station": comp[0], "reason": "没有与相邻测站互为后视 / 前视并且有边长的测站，连不成导线"})
            continue
        if any(set(comp) & mp for mp in manual_pts):
            out["overridden"].append({"points": sorted(comp), "reason": "手填 traverses 已含其中的测站"})
            continue
        ends = [u for u in comp if len(adj[u]) < 2]
        if len(ends) == 0 and all(len(adj[u]) == 2 for u in comp):
            if len(comp) < 3:
                out["unpaired"].append({"points": sorted(comp), "reason": "闭合环少于 3 个点"})
                continue
            order, prev, cur = [comp[0]], None, comp[0]
            while True:
                nxt = [v for v in adj[cur] if v != prev]
                if not nxt or nxt[0] == order[0]:
                    break
                order.append(nxt[0])
                prev, cur = cur, nxt[0]
            if len(order) != len(comp):
                out["unpaired"].append({"points": sorted(comp), "reason": "闭合环顺序无法确定"})
                continue
            n_route += 1
            spec = {"name": f"自动{n_route}（闭合 {order[0]}…）", "grade": grade, "kind": "closed", "points": order, "auto": True}
            out["routes"].append({"name": spec["name"], "kind": "closed", "points": order})
        elif len(ends) == 2:
            s0 = min(ends)
            order, prev, cur = [s0], None, s0
            while True:
                nxt = [v for v in adj[cur] if v != prev]
                if not nxt:
                    break
                order.append(nxt[0])
                prev, cur = cur, nxt[0]
            if len(order) != len(comp):
                out["unpaired"].append({"points": sorted(comp), "reason": "链顺序无法确定"})
                continue
            q0 = next(iter(nb[order[0]] - {order[1]}), None)
            q1 = next(iter(nb[order[-1]] - {order[-2]}), None)
            bad = [n for n, why in ((order[0], "起点"), (order[-1], "终点"), (q0, "后视点 rear"), (q1, "前视点 front")) if n not in fixed]
            if q0 is None or q1 is None or bad or q0 in order or q1 in order:
                out["unpaired"].append({"points": order, "reason": "不是可识别的附合导线：端点测站、后视点和前视点都须是固定点且不在链内"
                                        + (f"（不是固定点：{'、'.join(str(b) for b in bad)}）" if bad else "")})
                continue
            n_route += 1
            spec = {"name": f"自动{n_route}（附合 {order[0]}→{order[-1]}）", "grade": grade, "kind": "attached",
                    "points": order, "rear": q0, "front": q1, "auto": True}
            out["routes"].append({"name": spec["name"], "kind": "attached", "points": order, "rear": q0, "front": q1})
        else:
            out["unpaired"].append({"points": sorted(comp), "reason": "测站分支或端点数不对，不是单线导线"})
            continue
        specs.append(spec)
    return specs, out


RULES = [
    "测距：同一对点的观测放在一起，第一条的方向为往，反方向为返，同方向多条视作多个测回；距离取归算前的原值；往返类型须一致；带天顶距的距离行留给三角高程，不进测距；往返较差只对三、四等判定。",
    "测距的 a、b：设置里没填就取观测行的先验 a_m、b_ppm，可能与仪器标称不同，请在设置里填写。观测行没有读数，一测回读数较差不判定。",
    "三角高程：只看带天顶距的斜距观测，须有 hi_m、ht_m；Δh 由球面三角形含折光系数 k 算出并换算到点位，同方向取平均，反方向为返觇；测站高程未知时按 0 m 代入大气折光项（影响远小于 0.1 mm）。",
    "三角高程的已知高程：固定点中有 elevation_m 的；天顶距的差作测回较差；指标差较差无读数，不判定。",
    "导线：测站两两互为后视 / 前视且有边长则连成链，整环连通为闭合导线，链端须是固定点并且后视 / 前视点也是固定点才作附合导线。",
    "手填的 traverses、ranging、trig_height 优先：自动条目与手填共用测站 / 点对时让位，并列在 overridden。",
]


def resolve_specs(project_path: Any, scenario_id: Optional[str], *, traverse_check: bool, edm_check: bool,
                  manual_traverses: Optional[Sequence[Mapping[str, Any]]] = None,
                  manual_edm: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    """手填 + 自动配对 → ``{"traverse_specs", "edm_specs", "pairing"}``。设置取自手填 edm_checks 的 ``auto``。"""
    manual_edm = dict(manual_edm or {})
    settings = dict(manual_edm.get("auto") or {})
    rows, points, payload = _stored_rows(project_path, scenario_id)
    pairing: Dict[str, Any] = {"rules": list(RULES), "settings": settings}
    tspecs = list(manual_traverses or [])
    edm_specs: Dict[str, Any] = {k: manual_edm[k] for k in ("ranging", "trig_height", "gnss_height") if manual_edm.get(k)}
    if traverse_check:
        auto_t, rep = pair_traverses(payload, settings, tspecs)
        pairing["traverse"] = rep
        tspecs = tspecs + auto_t
    if edm_check:
        rspecs, rrep = pair_ranging(rows, settings.get("ranging") or {}, manual_edm.get("ranging") or [])
        pairing["ranging"] = rrep
        if rspecs or manual_edm.get("ranging"):
            edm_specs["ranging"] = list(manual_edm.get("ranging") or []) + rspecs
        tspec, trep = pair_trig(rows, points, settings.get("trig") or {}, manual_edm.get("trig_height"))
        pairing["trig"] = trep
        if tspec:
            edm_specs["trig_height"] = tspec
    return {"traverse_specs": tspecs, "edm_specs": edm_specs, "pairing": pairing}


def pairing_markdown(pairing: Mapping[str, Any], heading: str = "###", limit: int = 20) -> List[str]:
    lines = [f"{heading} 自动配对说明", "", "规则："]
    lines += [f"- {r}" for r in pairing.get("rules", [])]
    names = {"traverse": "导线", "ranging": "测距往返", "trig": "三角高程"}
    for key in ("traverse", "ranging", "trig"):
        rep = pairing.get(key)
        if rep is None:
            continue
        lines += ["", f"**{names[key]}**"]
        if rep.get("note"):
            lines.append(f"- {rep['note']}")
        items = rep.get("routes") or rep.get("pairs") or rep.get("sides") or []
        for it in items[:limit]:
            if key == "traverse":
                lines.append(f"- 识别：{it['name']}，{'→'.join(it['points'])}" + (f"（后视 {it['rear']}，前视 {it['front']}）" if it.get("rear") else ""))
            else:
                a, b = it["pair"]
                lines.append(f"- 配对：{a}–{b}，往 {','.join(it['forward_rows'])}；返 {','.join(it['back_rows']) or '—'}")
        if len(items) > limit:
            lines.append(f"- …另有 {len(items) - limit} 项（见 JSON）")
        if key == "trig" and rep.get("known"):
            lines.append("- 已知高程：" + "、".join(f"{n} = {h:.4f}" for n, h in rep["known"].items()))
        for it in rep.get("overridden", []):
            lines.append(f"- 让位于手填：{it.get('pair') or it.get('points')}（{it['reason']}）")
        un = rep.get("unpaired", [])
        for it in un[:limit]:
            lines.append(f"- 无法配对：{it.get('pair') or it.get('points') or it.get('station')}：{it['reason']}")
        if len(un) > limit:
            lines.append(f"- …另有 {len(un) - limit} 项无法配对（见 JSON）")
        if not items and not un and not rep.get("note") and not rep.get("overridden"):
            lines.append("- 没有可配对的观测")
    lines.append("")
    return lines


def closure_inputs(project_path: Any, scenario_id: Optional[str], *, traverse_check: bool, edm_check: bool,
                   auto_pair: bool = False, manual_traverses: Optional[Sequence[Mapping[str, Any]]] = None,
                   manual_edm: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    """给 :func:`ctrlnet.closures.closures_from_payload` 的 ``traverse_specs`` / ``edm_specs`` / ``pairing`` 参数。

    ``manual_*`` 为 None 时读工程元数据里手填的定义。没开 ``auto_pair`` 时只返回手填定义。
    """
    from . import edm, traverse
    if manual_traverses is None and traverse_check:
        manual_traverses = traverse.project_specs(project_path)
    if manual_edm is None and (edm_check or auto_pair):
        manual_edm = edm.project_specs(project_path)
    if auto_pair and (traverse_check or edm_check):
        return resolve_specs(project_path, scenario_id, traverse_check=traverse_check, edm_check=edm_check,
                             manual_traverses=manual_traverses, manual_edm=manual_edm)
    return {"traverse_specs": manual_traverses if traverse_check else None,
            "edm_specs": manual_edm if edm_check else None}
