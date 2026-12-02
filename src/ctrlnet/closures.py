"""Pre-adjustment loop / route misclosure checks (闭合差检核) for levelling and 3-D GNSS baseline networks.

Before any adjustment a field crew checks every independent closed loop and every route between known
points (附合路线), plus repeated measurements of the same segment / baseline:

* Levelling (GB/T 12897-2006 二等, GB/T 12898-2009 三、四等): loop / route misclosure
  W = Σdh − (H_end − H_start) must satisfy |W| ≤ k·√L mm, L the route length in km;
  k = 4 / 12 / 20 for 二 / 三 / 四等 (平原). Forward / back (往返) discrepancy of one segment: same k·√L
  with L the segment length. With more than 20 loops the standard also asks for the per-km total
  standard deviation M_W = √([WW/F] / N) (F loop length km, N loops; ≤ 2 / 6 / 10 mm).
* GNSS (GB/T 18314-2009 §12.2.5 / §12.2.7): independent loop or route with n baselines,
  W_X, W_Y, W_Z ≤ 3√n·σ and W_S = √(W_X² + W_Y² + W_Z²) ≤ 3√(3n)·σ, σ = √(a² + (b·d)²) from the
  receiver's nominal accuracy a [mm] + b [ppm] at the network's actual mean baseline length d.
  Repeated baselines: length difference d_s ≤ 2√2·σ (GB/T 18314-2001 §12.2.2).

* GNSS 同步环 / 异步环: when the baselines carry a ``session`` label (观测时段), baselines sharing a session are
  simultaneous (同步观测, GB/T 18314 §3.2-3.4). Inside one session only m − 1 baselines are independent, so
  (1) every triangle of the session's baselines is a 同步环 checked against the Appendix F limits
  W_X,Y,Z ≤ √3/5·σ, W_S ≤ 3/5·σ (GB/T 18314-2009 附录 F, 三边同步环; for an n-edge simultaneous loop the
  general form √n/5·σ, √(3n)/5·σ of GB 50026-2007 §3.2.11 is used, which reduces to F.1 at n = 3), and
  (2) the redundant baselines (all but a shortest-baseline spanning tree of the session) are left out of the
  asynchronous loops. Baselines with no session label are treated as a session of their own, so a project
  without any session labels behaves exactly as before (all independent loops asynchronous).
  Asynchronous limits: 3√n·σ / 3√(3n)·σ (GB/T 18314); option ``rule="gb50026"`` uses 2√n·σ / 2√(3n)·σ
  (GB 50026-2007 §3.2.11, 工程测量规范).
  When ``gnss_grade`` is B/C/D/E, each asynchronous loop's side count is checked against Table 3
  (6 / 6 / 8 / 10). Under the 2009 wording this also applies to 附合路线; the 2024 wording names
  only 异步环, so routes are listed but not failed unless the user sets a custom ``max_async_n``.
  Network-shape indicators (mean / min / max adjacent length) are always reported; mean is compared
  with Table 2 when a grade is set, max ≤ 2× the network's own mean (不宜, both editions), and
  min ≥ 2/3 of that mean only under the 2024 edition. Coefficients that could not be read from an
  official page image are annotated; the user may override ``max_async_n`` and ``mean_length_km``.
  If baselines have observation start/end times but no ``session``, overlapping intervals are grouped
  into sessions (a software rule, not an algorithm given by the standard).
  Layout checks (布网条文), reported under ``layout`` and not mixed into ``n_failed`` (those remain
  misclosures / Table 3 hard limits); "不宜" items increment ``n_warnings``:
  independent baselines (one session of m receivers yields m−1, 3.10–3.12), total / necessary (n−1) /
  redundant counts, GB 50026-2007 §3.2.4 (4) ratio 1.5 (不宜), per-point independent-baseline degrees,
  and Table 5 session counts / lengths (2009 figures only, see constants). Coefficients not read from an
  official 2024 page, and the "≥ 3 independent baselines per point" teaching rule, are annotated and
  user-overridable (``min_indep_per_point``, ``min_indep_ratio``, ``min_sessions``, ``min_session_hours``).
* Levelling in 山区 (GB/T 12898-2009 表 9): 附合路线 / 环线闭合差 三等 ±15√L, 四等 ±25√L mm (山区 = 高程超过
  1000 m 或路线最大高差超过 400 m); 往返测不符值 stay at the plain 12√K / 20√K. GB/T 12897 (二等) has no 山区
  column. When the segments carry ``n_stations`` the limit can be expressed per station count: with s stations
  per km (16 in the GB 50026 条文说明 4.2.1) ±k_L√L becomes ±(k_L/√s)·√n.

Loops are an independent set: a minimum-length cycle basis (Horton candidates + GF(2) elimination) of the
observation graph. Routes: in each connected part, the shortest path from the first known point to every
other known point (K − 1 independent routes), W = Σ − (known_end − known_start). Repeated observations of
the same point pair are compared separately and represented once in the graph.
"""

from __future__ import annotations

import heapq
import re
from datetime import datetime
from math import sqrt
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np

LEVELING_GRADES = {"2": 4.0, "3": 12.0, "4": 20.0}  # k [mm/√km], 二 / 三 / 四等 (平原) loop / route / 往返
LEVELING_MW_LIMIT = {"2": 2.0, "3": 6.0, "4": 10.0}  # per-km total standard deviation M_W [mm]
GRADE_NAMES = {"2": "二等", "3": "三等", "4": "四等"}
LEVELING_MOUNTAIN_K = {"3": 15.0, "4": 25.0}  # 附合路线 / 环线闭合差 山区 k [mm/√km], GB/T 12898-2009 表 9
# GB 50026-2020 表 4.2.1 另有五等 30√L / M_W=15，山地栏为取整后的 4√n / 6√n。默认仍用上面这组，
# 产品模式可选 leveling_standard="gb50026-2020"（见 gb50026_limits）。
GNSS_ASYNC_K = {"gb18314": 3.0, "gb50026": 2.0}  # asynchronous loop W_X,Y,Z ≤ k√n·σ, W_S ≤ k√(3n)·σ
STATIONS_PER_KM = 16.0  # GB 50026 条文说明 4.2.1 (4): "通常每千米按 16 站计算"
# GB/T 18314 表 3：最简异步环（2024 条文作“异步环”）边数上限。2009 与 2024 数字相同。
# 2009 §6.1.3：“各级 GPS 网最简异步观测环或附合路线的边数应不大于表 3”；
#   表 3 栏名“闭合环或附合路线的边数/条”，B/C/D/E = 6/6/8/10。
#   长安大学《GPS 原理及应用》第 5 章讲义按 2009 表转录同一组数。
# 2024 §6.1.3：“B、C、D、E 级 GNSS 网异步环的边数应不大于表 3”；
#   表 3 栏名“异步环的边数/条”，B/C/D/E = 6/6/8/10。2024 条文未写附合路线。
# A 级不在表 3（2024：A 级按 GB/T 28588，本模块不录入未核对的上限）。
GNSS_ASYNC_N_MAX = {"B": 6, "C": 6, "D": 8, "E": 10}
# 表 2 相邻点间平均距离（km），条文为“应不大于”。
# 2009 §5.2.2：B 50、C 20、D 5、E 3（教学讲义对 2009 表 2 的转录；未打开国家标准纸质/官方 PDF 原页，
#   允许自定义。2024 前言称修订了 C、E 级平均距离，与 C 20→15、E 3→2 相符）。
# 2024 §5.3.2：B 50、C 15、D 5、E 2（公开全文转载）。
GNSS_MEAN_LENGTH_KM = {
    "2009": {"B": 50.0, "C": 20.0, "D": 5.0, "E": 3.0},
    "2024": {"B": 50.0, "C": 15.0, "D": 5.0, "E": 2.0},
}
GNSS_MAX_TO_MEAN = 2.0  # 2009 §6.1.4、2024 §6.2.1：相邻点间距离最长不宜超过该网平均点间距的 2 倍
GNSS_MIN_TO_MEAN_2024 = 2.0 / 3.0  # 仅 2024 §6.2.1：最短不宜小于该网平均点间距的 2/3
# 2009 表 5（GB/T 18314-2009 §10.1.2）：B/C/D/E 观测时段数与时段长度。来源：公开文本转载
# （mydoc123 等对 2009 原文的 OCR/转写），未打开国家标准纸质/官方 PDF 原页，允许自定义。
# 注 3：时段数 1.6「指采用网观测模式时，每站至少观测一时段，其中二次设站点数应不少于 GPS 网总点数的 60%」。
# A 级不在 2009 表 5（按 CH/T 2008）；2024 表 5 未打开官方原页，本模块不套用 2009 数字，只列出统计，允许自定义。
GNSS_TABLE5_SESSIONS = {"2009": {"B": 3.0, "C": 2.0, "D": 1.6, "E": 1.6}}
GNSS_TABLE5_HOURS = {"2009": {"B": 23.0, "C": 4.0, "D": 1.0, "E": 40.0 / 60.0}}
GNSS_REOCCUPY_FRAC = 0.60
# GB 50026-2007 §3.2.4（4）：「各等级控制网中独立基线的观测总数，不宜少于必要观测基线数的 1.5 倍。」（不宜，作提醒）
GNSS_INDEP_RATIO = 1.5
# 「每点至少三条独立基线」不是 GB/T 18314 的条文。长安大学《GPS 原理及应用》第 5 章讲义把它列为提高可靠性的原则
# （「保证每点与三条以上的独立基线相连」）。默认只列出各点的独立基线数，不判定；用户设定 min_indep_per_point 后才检核（不宜）。


class ClosureError(ValueError):
    pass


def _f(row: Mapping[str, Any], *keys: str) -> Optional[float]:
    for k in keys:
        v = row.get(k)
        if v is None or v == "":
            continue
        try:
            return float(v)
        except (TypeError, ValueError):
            continue
    return None


def leveling_k(grade: Any, *, allow_fifth: bool = False) -> Tuple[float, str, Optional[str]]:
    """'2' / '3' / '4' (also 二等…, 'second'…) or a number k [mm/√km] → (k, label, grade key).

    五等（30√L）只在 ``allow_fifth=True``（GB 50026-2020 表 4.2.1）时按等级识别；默认路径里 ``5`` 仍是自定义系数 k=5，以免改变旧调用。
    """
    text = str(grade if grade is not None else "3").strip().lower()
    aliases = {"二等": "2", "二": "2", "second": "2", "三等": "3", "三": "3", "third": "3",
               "四等": "4", "四": "4", "fourth": "4"}
    if allow_fifth:
        aliases.update({"五等": "5", "五": "5", "fifth": "5"})
    text = aliases.get(text, text)
    grades = dict(LEVELING_GRADES)
    names = dict(GRADE_NAMES)
    if allow_fifth:
        grades["5"] = 30.0
        names["5"] = "五等"
    if text in grades:
        return grades[text], f"{names[text]} ±{grades[text]:g}√L mm", text
    try:
        k = float(text.replace("mm", "").strip())
    except ValueError as exc:
        raise ClosureError(f"水准等级 {grade!r} 无法识别（2 / 3 / 4 或系数 k，单位 mm/√km）") from exc
    if not (0 < k <= 1000):
        raise ClosureError(f"水准闭合差系数 k 应在 (0, 1000] mm/√km：{k}")
    return k, f"±{k:g}√L mm", None


# ---- graph + minimum cycle basis ---------------------------------------------------------------
def _dijkstra(adj: Dict[str, List[Tuple[str, int, float]]], src: str):
    dist = {src: 0.0}
    prev: Dict[str, Tuple[str, int]] = {}
    heap = [(0.0, src)]
    while heap:
        d, u = heapq.heappop(heap)
        if d > dist.get(u, float("inf")):
            continue
        for v, eid, w in sorted(adj[u]):
            nd = d + w
            if nd < dist.get(v, float("inf")) - 1e-15:
                dist[v], prev[v] = nd, (u, eid)
                heapq.heappush(heap, (nd, v))
    return dist, prev


def _path_edges(prev, src, dst) -> Optional[List[int]]:
    out, node = [], dst
    while node != src:
        if node not in prev:
            return None
        node, eid = prev[node]
        out.append(eid)
    return out


def minimum_cycle_basis(nodes: Sequence[str], edges: Sequence[Tuple[str, str, float]]) -> List[List[int]]:
    """Edge-index sets of a minimum-weight cycle basis (Horton 1987) of a simple undirected graph."""
    adj: Dict[str, List[Tuple[str, int, float]]] = {n: [] for n in nodes}
    for i, (u, v, w) in enumerate(edges):
        adj[u].append((v, i, w))
        adj[v].append((u, i, w))
    trees = {n: _dijkstra(adj, n) for n in nodes}
    cands: Dict[frozenset, float] = {}
    for root in nodes:
        dist, prev = trees[root]
        for i, (x, y, w) in enumerate(edges):
            if x not in dist or y not in dist:
                continue
            px, py = _path_edges(prev, root, x), _path_edges(prev, root, y)
            if px is None or py is None or i in px or i in py:
                continue
            if set(px) & set(py):  # paths must meet only at the root
                continue
            cyc = frozenset(px + py + [i])
            if len(cyc) >= 2:
                cands.setdefault(cyc, dist[x] + dist[y] + w)
    rank_needed = len(edges) - len(nodes) + _components(nodes, edges)
    basis: List[List[int]] = []
    pivots: Dict[int, int] = {}  # GF(2) elimination on edge-incidence bit vectors
    for cyc, _w in sorted(cands.items(), key=lambda kv: (kv[1], len(kv[0]), sorted(kv[0]))):
        vec = 0
        for e in cyc:
            vec |= 1 << e
        while vec:
            top = vec.bit_length() - 1
            if top not in pivots:
                pivots[top] = vec
                basis.append(sorted(cyc))
                break
            vec ^= pivots[top]
        if len(basis) == rank_needed:
            break
    return basis


def _components(nodes, edges) -> int:
    parent = {n: n for n in nodes}

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a
    for u, v, _ in edges:
        parent[find(u)] = find(v)
    return len({find(n) for n in nodes})


def _ordered_walk(edge_ids: Sequence[int], edges: Sequence[Tuple[str, str, float]]) -> List[Tuple[int, int]]:
    """Closed walk [(edge, +1 along from→to / −1 against)] from the alphabetically first node."""
    inc: Dict[str, List[int]] = {}
    for e in edge_ids:
        u, v, _ = edges[e]
        inc.setdefault(u, []).append(e)
        inc.setdefault(v, []).append(e)
    start = min(inc)
    walk, node, used = [], start, set()
    while len(walk) < len(edge_ids):
        options = sorted((e for e in inc[node] if e not in used),
                         key=lambda e: edges[e][1] if edges[e][0] == node else edges[e][0])
        e = options[0]
        used.add(e)
        u, v, _ = edges[e]
        sign = 1 if u == node else -1
        walk.append((e, sign))
        node = v if sign == 1 else u
    return walk


# ---- generic closure over value vectors --------------------------------------------------------
def _closures(names: Sequence[str], known: Mapping[str, np.ndarray], obs: Sequence[Dict[str, Any]]):
    """obs: dicts id/from/to/value(np array)/length; returns (loops, repeats) with misclosure vectors."""
    groups: Dict[frozenset, List[Dict[str, Any]]] = {}
    for o in obs:
        groups.setdefault(frozenset((o["from"], o["to"])), []).append(o)
    repeats = []
    graph_edges: List[Tuple[str, str, float]] = []
    meta: List[Dict[str, Any]] = []
    for key in sorted(groups, key=lambda k: sorted(k)):
        rows = groups[key]
        ref = rows[0]
        for other in rows[1:]:
            same = other["from"] == ref["from"]
            diff = (other["value"] - ref["value"]) if same else (other["value"] + ref["value"])
            repeats.append({"ids": [ref["id"], other["id"]], "from": ref["from"], "to": ref["to"],
                            "opposite": not same, "w": diff, "lengths": [ref.get("length"), other.get("length")]})
        graph_edges.append((ref["from"], ref["to"], float(ref.get("weight") or 1.0)))
        meta.append(ref)
    nodes = list(names)
    loops = []
    for cyc in minimum_cycle_basis(nodes, graph_edges):
        walk = _ordered_walk(cyc, graph_edges)
        path = [graph_edges[e][0] if sign == 1 else graph_edges[e][1] for e, sign in walk]
        loops.append({"kind": "loop", "path": path, "known": [],
                      "obs": [(meta[e]["id"], sign) for e, sign in walk],
                      "w": sum(sign * meta[e]["value"] for e, sign in walk),
                      "lengths": [meta[e].get("length") for e, _ in walk]})
    # routes between known points (附合路线): shortest path from the first known point of each connected
    # component to every other known point in it — (K − 1) independent routes per component
    adj: Dict[str, List[Tuple[str, int, float]]] = {n: [] for n in nodes}
    for i, (u, v, w) in enumerate(graph_edges):
        adj[u].append((v, i, w))
        adj[v].append((u, i, w))
    done: set = set()
    for root in sorted(known):
        if root in done:
            continue
        dist, prev = _dijkstra(adj, root)
        done.add(root)
        for other in sorted(k for k in known if k in dist and k not in done):
            done.add(other)
            eids = list(reversed(_path_edges(prev, root, other) or []))
            node, walk, path = root, [], [root]
            for e in eids:
                u, v, _ = graph_edges[e]
                sign = 1 if u == node else -1
                node = v if sign == 1 else u
                walk.append((e, sign))
                path.append(node)
            w = sum(sign * meta[e]["value"] for e, sign in walk) - (known[other] - known[root])
            loops.append({"kind": "route", "path": path, "known": [root, other],
                          "obs": [(meta[e]["id"], sign) for e, sign in walk], "w": w,
                          "lengths": [meta[e].get("length") for e, _ in walk]})
    return loops, repeats


def _route_text(loop) -> str:
    pts = loop["path"]
    return " → ".join(pts) if loop["kind"] == "route" else " → ".join(pts + pts[:1])


def leveling_closures(points: Sequence[Mapping[str, Any]], observations: Sequence[Mapping[str, Any]], *,
                      grade: Any = "3", terrain: str = "plain",
                      stations_per_km: float = STATIONS_PER_KM,
                      leveling_standard: str = "gb12898") -> Dict[str, Any]:
    """Loop / route / 往返 misclosures of a levelling network against k·√L (see module docstring).

    ``terrain="mountain"`` 且默认 ``leveling_standard="gb12898"``：三 / 四等环线与附合用 ±15√L / ±25√L
    （GB/T 12898-2009 表 9），有测站数时按 ±(k/√s)·√n（s 默认 16，即 3.75√n / 6.25√n）；往返测仍按平原系数。

    ``leveling_standard="gb50026-2020"``：改用已核对的 GB 50026-2020 表 4.2.1——山地栏为取整后的
    ±4√n / ±6√n（有测站数时），无测站数时退回条文说明的 ±15√L / ±25√L；往返较差与环线/附合同栏；
    并承认五等 30√L。默认路径与论文模式不要传这个参数。
    """
    from .gb50026_limits import (
        LEVELING_MOUNTAIN_L_K,
        LEVELING_MOUNTAIN_N_K,
        LEVELING_MW_LIMIT as MW_2020,
        LEVELING_STANDARD_GB50026,
        normalize_leveling_standard,
    )
    try:
        standard = normalize_leveling_standard(leveling_standard)
    except ValueError as exc:
        raise ClosureError(str(exc)) from exc
    use_2020 = standard == LEVELING_STANDARD_GB50026
    k, label, gkey = leveling_k(grade, allow_fifth=use_2020)
    terrain = str(terrain or "plain").strip().lower()
    if terrain not in ("plain", "mountain"):
        raise ClosureError("terrain 须为 plain 或 mountain")
    if not (0 < float(stations_per_km) <= 100):
        raise ClosureError("每千米测站数应在 (0, 100]")
    k_loop, terrain_note = k, None
    mountain_n_k = None  # GB 50026-2020 山地栏取整系数（4 或 6）；默认路径不用
    if terrain == "mountain":
        if use_2020 and gkey in LEVELING_MOUNTAIN_N_K:
            k_loop = LEVELING_MOUNTAIN_L_K[gkey]
            mountain_n_k = LEVELING_MOUNTAIN_N_K[gkey]
            names = dict(GRADE_NAMES, **{"5": "五等"})
            label = (f"{names[gkey]} 山区（GB 50026-2020 表 4.2.1）±{mountain_n_k:g}√n mm"
                     f"（无测站数时 ±{k_loop:g}√L；往返较差同栏）")
        elif gkey in LEVELING_MOUNTAIN_K:
            k_loop = LEVELING_MOUNTAIN_K[gkey]
            label = f"{GRADE_NAMES[gkey]} 山区 环线 / 附合 ±{k_loop:g}√L mm（往返 ±{k:g}√L）"
        else:
            terrain_note = ("二等（GB/T 12897 / GB 50026-2020 表 4.2.1）没有山区限差，仍按 ±4√L" if gkey == "2"
                            else "五等（GB 50026-2020 表 4.2.1）没有山区限差，仍按 ±30√L" if gkey == "5"
                            else "自定义系数 k 不区分山区，仍按 ±k√L")
    names = [str(p.get("name") or p.get("id") or "") for p in points]
    from .measured_networks import _truthy  # same 'fixed' parsing as the levelling adjustment
    heights = {n: _f(p, "H", "h", "height") for n, p in zip(names, points) if _truthy(p.get("fixed"))}
    missing = [n for n, h in heights.items() if h is None]
    if missing:
        raise ClosureError("已知点缺少高程：" + ", ".join(missing))
    known = {n: np.array([h]) for n, h in heights.items()}
    obs = []
    for i, r in enumerate(observations):
        if r.get("enabled") is False:
            continue
        dh = _f(r, "dh", "delta_h", "value_m", "value")
        frm, to = str(r.get("from") or r.get("frm") or ""), str(r.get("to") or "")
        if dh is None or frm not in names or to not in names or frm == to:
            raise ClosureError(f"水准观测 {r.get('id') or i + 1}: 端点或高差无效")
        length = _f(r, "length_km")
        ns = _f(r, "n_stations")
        obs.append({"id": str(r.get("id") or r.get("label") or f"L{i + 1}"), "from": frm, "to": to,
                    "value": np.array([dh]), "length": length, "weight": length if length else 1.0,
                    "stations": ns if ns and ns > 0 else None})
    if not obs:
        raise ClosureError("没有水准观测")
    loops, repeats = _closures(names, known, obs)
    stations = {o["id"]: o["stations"] for o in obs}
    out_loops = []
    for lp in loops:
        w_mm = float(lp["w"][0]) * 1000.0
        L = sum(lp["lengths"]) if lp["lengths"] and all(x for x in lp["lengths"]) else None
        st = [stations.get(i) for i, _s in lp["obs"]]
        n_st = sum(st) if st and all(st) else None
        basis, lim = "L", (k_loop * sqrt(L) if L else None)
        if terrain == "mountain" and n_st:
            if mountain_n_k is not None:
                basis, lim = "n", mountain_n_k * sqrt(n_st)  # 表 4.2.1 取整栏，不用 15/√16
            elif gkey in LEVELING_MOUNTAIN_K:
                basis, lim = "n", k_loop / sqrt(stations_per_km) * sqrt(n_st)
        out_loops.append({"kind": lp["kind"], "route": _route_text(lp), "known": lp["known"],
                          "observations": [i if s > 0 else f"−{i}" for i, s in lp["obs"]], "n": len(lp["obs"]),
                          "length_km": L, "stations": n_st, "limit_basis": basis, "w_mm": w_mm, "limit_mm": lim,
                          "ok": None if lim is None else abs(w_mm) <= lim + 1e-9,
                          "ratio": None if lim is None else abs(w_mm) / lim})
    out_rep = []
    for rp in repeats:
        w_mm = float(rp["w"][0]) * 1000.0
        ls = [x for x in rp["lengths"] if x]
        L = sum(ls) / len(ls) if len(ls) == 2 else None
        # 默认：往返测即使在山区也用平原 k（GB/T 12898 表 9）。2020 表 4.2.1 把往返较差与环线放在同一栏。
        if use_2020 and terrain == "mountain" and mountain_n_k is not None:
            st_rep = [stations.get(i) for i in rp["ids"]]
            # 往返是同一测段的两个方向，n 取两侧站数的平均（通常相同），不是相加。
            n_rep = (sum(st_rep) / len(st_rep)) if st_rep and all(st_rep) else None
            lim = mountain_n_k * sqrt(n_rep) if n_rep else (k_loop * sqrt(L) if L else None)
            basis_rep = "n" if n_rep else "L"
        else:
            lim = k * sqrt(L) if L else None
            basis_rep = "L"
        out_rep.append({"ids": rp["ids"], "from": rp["from"], "to": rp["to"], "opposite": rp["opposite"],
                        "length_km": L, "w_mm": w_mm, "limit_mm": lim, "limit_basis": basis_rep,
                        "ok": None if lim is None else abs(w_mm) <= lim + 1e-9})
    # 公式 4.2.9-2 里 N 是「附合路线和闭合环的总个数」（GB 50026-2020）；GB/T 12898 默认路径只用环。
    pure = [lp for lp in out_loops if lp["kind"] in (("loop", "route") if use_2020 else ("loop",)) and lp["length_km"]]
    mw = sqrt(sum(lp["w_mm"] ** 2 / lp["length_km"] for lp in pure) / len(pure)) if pure else None
    mw_limit = (MW_2020 if use_2020 else LEVELING_MW_LIMIT).get(gkey or "")
    return _summary({"network": "leveling", "grade": gkey, "k_mm_per_sqrt_km": k, "rule": label,
                     "terrain": terrain, "terrain_note": terrain_note,
                     "leveling_standard": standard,
                     "k_loop_mm_per_sqrt_km": k_loop, "stations_per_km": float(stations_per_km),
                     "mountain_n_k": mountain_n_k,
                     "n_station_limits": sum(1 for x in out_loops if x["limit_basis"] == "n"),
                     "loops": out_loops, "repeats": out_rep,
                     "mw_mm": mw, "mw_loops": len(pure), "mw_limit_mm": mw_limit, "mw_includes_routes": use_2020,
                     "mw_applicable": (len(pure) >= 1) if use_2020 else (len(pure) > 20)})



def gnss_grade_key(grade: Any) -> Optional[str]:
    """B / C / D / E / A (also 中文、大小写). Empty / None → None (no Table-3 verdict)."""
    if grade in (None, ""):
        return None
    text = str(grade).strip().upper().replace("级", "").replace("等", "")
    aliases = {"乙": "B", "丙": "C", "丁": "D", "戊": "E", "甲": "A"}
    text = aliases.get(text, text)
    if text in ("B", "C", "D", "E", "A"):
        return text
    raise ClosureError(f"GNSS 级别 {grade!r} 无法识别（B / C / D / E / A，或留空）")


def parse_obs_time(value: Any) -> Optional[datetime]:
    """Parse an observation start/end time. Accepts datetime or ISO / 'YYYY-MM-DD HH:MM[:SS]'.

    Unparseable non-empty values raise ClosureError so a typo is not silently dropped.
    Empty / None → None. Bare numbers are not interpreted (epoch vs GPS week would be a guess).
    """
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, (int, float)):
        raise ClosureError(f"观测时间 {value!r} 是纯数字，未按时刻解释（避免把历元或周计数当成时钟）")
    text = str(value).strip()
    if not text:
        return None
    text = text.replace("Z", "+00:00").replace("/", "-")
    text = re.sub(r"\s+", " ", text)
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        pass
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    raise ClosureError(f"观测时间无法解析：{value!r}（请用 ISO 或 YYYY-MM-DD HH:MM[:SS]）")


def _intervals_overlap(a0: datetime, a1: datetime, b0: datetime, b1: datetime) -> bool:
    if a1 < a0:
        a0, a1 = a1, a0
    if b1 < b0:
        b0, b1 = b1, b0
    # drop tz if only one side is aware, so a mixed import still compares clock times
    def naive(t):
        return t.replace(tzinfo=None) if t.tzinfo is not None and (a0.tzinfo is None or b0.tzinfo is None or
                                                                   a1.tzinfo is None or b1.tzinfo is None) else t
    a0, a1, b0, b1 = naive(a0), naive(a1), naive(b0), naive(b1)
    try:
        return a0 <= b1 and b0 <= a1
    except TypeError:
        return a0.replace(tzinfo=None) <= b1.replace(tzinfo=None) and b0.replace(tzinfo=None) <= a1.replace(tzinfo=None)


def infer_sessions(rows: Sequence[Mapping[str, Any]], *, overwrite: bool = False) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Group GNSS baselines whose [start, end] intervals overlap into the same session.

    This is a software grouping rule, not an algorithm written in GB/T 18314. The standard defines
    观测时段 as the continuous interval at a station and 同步观测 as two or more receivers observing
    at the same time; it does not prescribe how to cluster baseline records. A labelled ``session`` is
    kept unless ``overwrite`` is true. Baselines without both start and end stay unlabelled.
    Session ids are T1, T2, … in order of earliest start (or auto-T* if T* already exists).
    """
    out = [dict(r) for r in rows]
    timed = []
    skipped = 0
    for i, r in enumerate(out):
        kind = str(r.get("type") or r.get("kind") or "gnss3d").lower()
        if kind not in ("gnss3d", "gnss", "gps", ""):
            continue
        if r.get("session") and not overwrite:
            continue
        start = parse_obs_time(r.get("start") or r.get("start_time") or r.get("t_start") or r.get("obs_start"))
        end = parse_obs_time(r.get("end") or r.get("end_time") or r.get("t_end") or r.get("obs_end"))
        if start is None or end is None:
            if start is not None or end is not None:
                skipped += 1
            continue
        timed.append((i, start, end, start if start <= end else end))
    parent = list(range(len(timed)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for a in range(len(timed)):
        for b in range(a + 1, len(timed)):
            if _intervals_overlap(timed[a][1], timed[a][2], timed[b][1], timed[b][2]):
                parent[find(a)] = find(b)
    groups: Dict[int, List[int]] = {}
    for k in range(len(timed)):
        groups.setdefault(find(k), []).append(k)
    existing = {str(r.get("session")) for r in out if r.get("session")}
    ordered = sorted(groups, key=lambda g: (min(timed[k][3] for k in groups[g]), g))
    assigned = []
    for n, g in enumerate(ordered, start=1):
        sid = f"T{n}"
        if sid in existing:
            sid = f"auto-T{n}"
        assigned.append(sid)
        for k in groups[g]:
            out[timed[k][0]]["session"] = sid
            out[timed[k][0]]["session_source"] = "inferred"
    meta = {
        "inferred": bool(assigned),
        "n_inferred": sum(1 for i, *_ in timed),
        "n_sessions": len(assigned),
        "session_ids": assigned,
        "n_incomplete_times": skipped,
        "rule": ("将观测起止时间区间有重叠的基线归为同一 session（连通块）。这是本软件的分组规则，"
                 "不是 GB/T 18314 给出的算法。已有 session 标签的基线未改写。"
                 if not overwrite else
                 "将观测起止时间区间有重叠的基线归为同一 session（连通块，含改写已有标签）。"
                 "这是本软件的分组规则，不是 GB/T 18314 给出的算法。"),
    }
    if skipped:
        meta["note"] = f"{skipped} 条基线只有起或止时刻之一，未参与自动分时段（需要同时有 start 和 end）。"
    return out, meta


def network_shape(obs: Sequence[Mapping[str, Any]], *, grade: Optional[str] = None,
                  edition: str = "2024", mean_length_km: Optional[float] = None) -> Dict[str, Any]:
    """Adjacent-side length indicators of a GNSS net (unique undirected baselines)."""
    edition = str(edition or "2024").strip()
    if edition not in GNSS_MEAN_LENGTH_KM:
        raise ClosureError("规范版本须为 2009 或 2024")
    lengths: Dict[frozenset, List[float]] = {}
    for o in obs:
        key = frozenset((o["from"], o["to"]))
        if len(key) != 2:
            continue
        lengths.setdefault(key, []).append(float(o["length"]))
    sides = sorted(float(sum(v) / len(v)) for v in lengths.values())
    n_sides = len(sides)
    mean = (sum(sides) / n_sides) if n_sides else None
    mn = sides[0] if sides else None
    mx = sides[-1] if sides else None
    table = GNSS_MEAN_LENGTH_KM[edition]
    nominal = table.get(grade) if grade in table else None
    if mean_length_km is not None:
        try:
            nominal = float(mean_length_km)
        except (TypeError, ValueError) as exc:
            raise ClosureError("自定义平均边长上限须为数字（km）") from exc
        if not (0 < nominal <= 1e6):
            raise ClosureError("自定义平均边长上限应在 (0, 1e6] km")
    mean_km = None if mean is None else mean / 1000.0
    mean_ok = None if (mean_km is None or nominal is None) else (mean_km <= nominal + 1e-12)
    max_ok = None if (mean is None or mx is None or mean <= 0) else (mx <= GNSS_MAX_TO_MEAN * mean + 1e-9)
    min_ok = None
    if edition == "2024" and mean is not None and mn is not None and mean > 0:
        min_ok = mn >= GNSS_MIN_TO_MEAN_2024 * mean - 1e-9
    notes = []
    if grade == "A":
        notes.append("A 级不在 GB/T 18314 表 2 / 表 3（2024 规定 A 级按 GB/T 28588），未套用这两张表的数字。")
    if grade in table and mean_length_km is None:
        src = ("2009 表 2 数字转引自公开教学材料对原文的转录，未打开官方 PDF 原页"
               if edition == "2009" else "2024 表 2 取自公开全文转载")
        notes.append(f"{src}：{grade} 级相邻点间平均距离应不大于 {table[grade]:g} km。")
    elif mean_length_km is not None:
        notes.append(f"平均边长上限为用户自定义 {nominal:g} km。")
    notes.append("相邻点间距离最长不宜超过该网平均点间距的 2 倍"
                 + ("（2009 §6.1.4 / 2024 §6.2.1）" if edition == "2009" else "（2024 §6.2.1）")
                 + ("；最短不宜小于该网平均点间距的 2/3（仅 2024 §6.2.1；2009 没有这条）" if edition == "2024"
                    else "。2009 没有最短边相对平均边长的条文，不做该项判定"))
    return {
        "edition": edition, "grade": grade, "n_unique_sides": n_sides,
        "mean_km": mean_km,
        "min_km": None if mn is None else mn / 1000.0,
        "max_km": None if mx is None else mx / 1000.0,
        "nominal_mean_km": None if nominal is None else float(nominal),
        "mean_ok": mean_ok, "max_span_ok": max_ok, "min_span_ok": min_ok,
        "max_ratio_limit": GNSS_MAX_TO_MEAN,
        "min_ratio_limit": GNSS_MIN_TO_MEAN_2024 if edition == "2024" else None,
        "n_warnings": sum(1 for v in (mean_ok, max_ok, min_ok) if v is False),
        "notes": notes,
    }



def network_layout(obs: Sequence[Mapping[str, Any]], *, grade: Optional[str] = None,
                   edition: str = "2024", redundant: Optional[Sequence[str]] = None,
                   min_indep_per_point: Optional[int] = None, min_indep_ratio: Optional[float] = None,
                   min_sessions: Optional[float] = None, min_session_hours: Optional[float] = None,
                   reoccupy_frac: Optional[float] = None) -> Dict[str, Any]:
    """Independent baselines, redundancy and per-point / per-grade session counts of a GNSS net.

    Independent baselines: in a labelled session of m stations only m−1 are independent (GB/T 18314
    3.10–3.12, multi-baseline solution). ``redundant`` is the set already computed by
    :func:`_session_split` (everything outside a shortest-baseline spanning forest of each session).
    Without session labels every baseline is treated as independent (same rule as the closure check).
    Necessary count J必 = n−1 (n = distinct stations in the observations). Redundant count
    J多 = J独 − (n−1). These counting formulae are textbook identities, not a table in GB/T 18314.
    """
    edition = str(edition or "2024").strip()
    if edition not in GNSS_MEAN_LENGTH_KM:
        raise ClosureError("规范版本须为 2009 或 2024")
    red = set(redundant or ())
    labelled = any(o.get("session") for o in obs)
    indep = [o for o in obs if o["id"] not in red]
    points: Dict[str, Dict[str, Any]] = {}
    for o in obs:
        for name in (o["from"], o["to"]):
            points.setdefault(name, {"name": name, "n_indep": 0, "n_baselines": 0, "sessions": set(),
                                     "session_hours": []})
    for o in obs:
        points[o["from"]]["n_baselines"] += 1
        points[o["to"]]["n_baselines"] += 1
        if o.get("session"):
            points[o["from"]]["sessions"].add(o["session"])
            points[o["to"]]["sessions"].add(o["session"])
    for o in indep:
        points[o["from"]]["n_indep"] += 1
        points[o["to"]]["n_indep"] += 1
    # session length: earliest start to latest end among the session's baselines that have both times
    sess_hours: Dict[str, Optional[float]] = {}
    by_sess: Dict[str, List[Mapping[str, Any]]] = {}
    for o in obs:
        if o.get("session"):
            by_sess.setdefault(str(o["session"]), []).append(o)
    for sid, rows in by_sess.items():
        starts, ends = [], []
        for o in rows:
            a = parse_obs_time(o.get("start"))
            b = parse_obs_time(o.get("end"))
            if a is not None and b is not None:
                starts.append(min(a, b))
                ends.append(max(a, b))
        if starts and ends:
            hours = (max(ends) - min(starts)).total_seconds() / 3600.0
            sess_hours[sid] = hours
            for o in rows:
                for name in (o["from"], o["to"]):
                    points[name]["session_hours"].append(hours)
        else:
            sess_hours[sid] = None
    n_pts = len(points)
    n_indep = len(indep)
    n_nec = max(n_pts - 1, 0)
    n_red = n_indep - n_nec
    ratio = None if n_nec == 0 else n_indep / n_nec
    # ratio check (GB 50026): default 1.5; 0 disables; custom overrides
    if min_indep_ratio is None:
        ratio_lim, ratio_src = GNSS_INDEP_RATIO, "GB 50026-2007 §3.2.4（4），不宜少于 1.5 倍"
    else:
        try:
            ratio_lim = float(min_indep_ratio)
        except (TypeError, ValueError) as exc:
            raise ClosureError("自定义独立基线倍数须为数字") from exc
        if ratio_lim < 0:
            raise ClosureError("自定义独立基线倍数不能为负（0 表示不检核）")
        ratio_src = "用户自定义独立基线与必要基线的倍数"
    ratio_ok = None if (ratio is None or ratio_lim == 0) else (ratio + 1e-12 >= ratio_lim)

    if min_indep_per_point is not None:
        try:
            min_deg = int(min_indep_per_point)
        except (TypeError, ValueError) as exc:
            raise ClosureError("每点独立基线下限须为正整数") from exc
        if min_deg < 1:
            raise ClosureError("每点独立基线下限至少为 1")
        deg_src = "用户自定义每点独立基线下限（不宜）。该下限不是 GB/T 18314 条文；教材原则常取 3。"
    else:
        min_deg, deg_src = None, ("每点独立基线数只列出、不判定：GB/T 18314 没有「每点至少三条独立基线」的条文；"
                                  "长安大学《GPS 原理及应用》第 5 章讲义将其作为提高可靠性的原则。若要检核请设定下限。")
    per, n_low, n_spur = [], 0, 0
    for name in sorted(points):
        p = points[name]
        n_s = len(p["sessions"])
        item = {"name": name, "n_indep": int(p["n_indep"]), "n_baselines": int(p["n_baselines"]),
                "n_sessions": n_s, "sessions": sorted(p["sessions"]),
                "min_session_hours": (min(p["session_hours"]) if p["session_hours"] else None),
                "degree_ok": None if min_deg is None else (p["n_indep"] >= min_deg),
                "spur": p["n_indep"] <= 1}
        if item["degree_ok"] is False:
            n_low += 1
        if item["spur"]:
            n_spur += 1
        per.append(item)

    sess_lim = min_sessions
    hours_lim = min_session_hours
    sess_src = hours_src = None
    table = GNSS_TABLE5_SESSIONS.get(edition, {})
    htable = GNSS_TABLE5_HOURS.get(edition, {})
    if sess_lim is None and grade in table:
        sess_lim, sess_src = table[grade], f"GB/T 18314-2009 表 5 {grade} 级观测时段数（公开转载，未打开官方原页）"
    elif sess_lim is not None:
        try:
            sess_lim = float(sess_lim)
        except (TypeError, ValueError) as exc:
            raise ClosureError("自定义观测时段数下限须为数字") from exc
        if sess_lim < 0:
            raise ClosureError("自定义观测时段数下限不能为负")
        sess_src = "用户自定义观测时段数下限"
    elif edition == "2024" and grade in GNSS_TABLE5_SESSIONS["2009"]:
        sess_src = ("2024 表 5 未打开官方原页，不套用 2009 的观测时段数；只列出各点时段数。"
                    "若要检核请设定自定义下限，或改用 2009 版。")
    elif grade == "A":
        sess_src = "A 级不在 GB/T 18314-2009 表 5（按 CH/T 2008 / 2024 的 GB/T 28588），未检核观测时段数。"
    if hours_lim is None and grade in htable:
        hours_lim, hours_src = htable[grade], f"GB/T 18314-2009 表 5 {grade} 级时段长度（公开转载，未打开官方原页）"
    elif hours_lim is not None:
        try:
            hours_lim = float(hours_lim)
        except (TypeError, ValueError) as exc:
            raise ClosureError("自定义时段长度下限须为数字（小时）") from exc
        if hours_lim < 0:
            raise ClosureError("自定义时段长度下限不能为负")
        hours_src = "用户自定义时段长度下限（小时）"
    elif edition == "2024" and grade in GNSS_TABLE5_HOURS["2009"]:
        hours_src = "2024 表 5 未打开官方原页，不套用 2009 的时段长度；有起止时间时只列出，不判定。"

    frac = GNSS_REOCCUPY_FRAC if reoccupy_frac is None else float(reoccupy_frac)
    if reoccupy_frac is not None and not (0 <= frac <= 1):
        raise ClosureError("二次设站比例须在 [0, 1]")
    # 1.6 rule: every station ≥ 1 session, and ≥ 60% occupied twice. Integer minima: every station ≥ N.
    n_with_sess = sum(1 for p in per if p["n_sessions"] >= 1)
    n_reocc = sum(1 for p in per if p["n_sessions"] >= 2)
    mean_sess = (sum(p["n_sessions"] for p in per) / n_pts) if n_pts else None
    sessions_ok = None
    sessions_note = None
    if not labelled:
        sessions_note = "基线没有 session，无法按表 5 检核各点观测时段数。给基线加 session 列或起止时间。"
    elif sess_lim is None:
        sessions_note = sess_src
    elif sess_lim == 1.6 or abs(sess_lim - 1.6) < 1e-9:
        sessions_ok = (n_with_sess == n_pts) and (n_reocc >= frac * n_pts - 1e-12)
        sessions_note = (sess_src or "") + f"；1.6 按注 3：每站至少 1 时段，二次设站不少于总点数的 {frac:.0%}。"
    elif sess_lim > 0:
        sessions_ok = all(p["n_sessions"] + 1e-12 >= sess_lim for p in per)
        sessions_note = sess_src
    hours_ok = None
    measured_hours = [h for h in sess_hours.values() if h is not None]
    if hours_lim and measured_hours:
        hours_ok = all(h + 1e-9 >= hours_lim for h in measured_hours)
    elif hours_lim and labelled and not measured_hours:
        hours_src = (hours_src or "") + " 各时段缺少起止时间，未检核时段长度。"

    notes = []
    if not labelled:
        notes.append("未标注 session 时，每条基线都计为独立基线（与闭合差检核相同）。同一时段同步观测只有 m−1 条独立，"
                     "加 session 后独立基线数会减少。")
    else:
        notes.append("独立基线按各时段最短边生成树计（每时段 m 站 m−1 条），与同步环检核的冗余基线划分一致。")
    notes.append("必要独立基线数 J必 = n−1，多余独立基线数 J多 = J独 − (n−1)，是教材计数式，不是 GB/T 18314 的表。")
    notes.append(ratio_src + "（不宜，只作提醒，不计入闭合差不合格计数）。")
    notes.append(deg_src)
    if sessions_note:
        notes.append(sessions_note)
    if hours_src:
        notes.append(hours_src)
    if n_spur:
        notes.append(f"{n_spur} 个点的独立基线数 ≤ 1（自由基线 / 端点，教材原则要求独立基线构成闭合图形；非 GB/T 18314 条文）。")

    n_warn = sum(1 for v in (ratio_ok, sessions_ok, hours_ok) if v is False) + (1 if n_low else 0)
    return {
        "edition": edition, "grade": grade, "labelled": labelled,
        "n_points": n_pts, "n_baselines": len(obs), "n_independent": n_indep, "n_necessary": n_nec,
        "n_redundant": n_red, "ratio": ratio, "ratio_limit": None if ratio_lim == 0 else ratio_lim,
        "ratio_ok": ratio_ok, "ratio_source": ratio_src,
        "min_indep_per_point": min_deg, "n_below_degree": n_low, "n_spur": n_spur,
        "degree_source": deg_src, "min_sessions": sess_lim, "min_session_hours": hours_lim,
        "sessions_ok": sessions_ok, "session_hours_ok": hours_ok,
        "n_with_session": n_with_sess, "n_reoccupied": n_reocc, "reoccupy_frac": frac,
        "mean_sessions": mean_sess, "session_hours": {k: v for k, v in sess_hours.items()},
        "points": per, "n_warnings": n_warn, "notes": notes,
    }


def _n_limit_for(kind: str, grade: Optional[str], edition: str, custom: Optional[int]) -> Tuple[Optional[int], Optional[str]]:
    """Return (n_max, note) for a loop/route. custom overrides the table for both kinds."""
    if custom is not None:
        return custom, "用户自定义边数上限"
    if grade is None or grade == "A":
        return None, ("A 级不在表 3，未判定边数上限" if grade == "A" else None)
    n_max = GNSS_ASYNC_N_MAX[grade]
    if kind == "loop":
        return n_max, f"GB/T 18314-{edition} 表 3 {grade} 级"
    if kind == "route":
        if edition == "2009":
            return n_max, f"GB/T 18314-2009 §6.1.3 / 表 3 含附合路线，{grade} 级"
        return None, ("GB/T 18314-2024 §6.1.3 / 表 3 条文只写异步环的边数，未写附合路线；"
                      "附合路线边数只列出、不按表 3 判定。若要检核，请设自定义边数上限。")
    return None, None


def _session_split(obs: List[Dict[str, Any]]):
    """Per labelled session: all triangles / other simple cycles (同步环 candidates) and the redundant baselines.

    Returns (sync_loops, redundant_ids). Redundant = every baseline of a session outside a shortest-baseline
    spanning forest (a session of m receivers has only m − 1 independent baselines)."""
    sessions: Dict[str, List[Dict[str, Any]]] = {}
    for o in obs:
        if o.get("session"):
            sessions.setdefault(o["session"], []).append(o)
    sync, redundant = [], set()
    for sid in sorted(sessions):
        rows = sorted(sessions[sid], key=lambda o: (o["length"], o["id"]))
        parent: Dict[str, str] = {}

        def find(x):
            while parent.setdefault(x, x) != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x
        by_pair: Dict[frozenset, Dict[str, Any]] = {}
        for o in rows:
            ra, rb = find(o["from"]), find(o["to"])
            if ra == rb:
                redundant.add(o["id"])
            else:
                parent[ra] = rb
            by_pair.setdefault(frozenset((o["from"], o["to"])), o)

        def vec(a, b):  # baseline vector a → b of the session's observation of that pair
            o = by_pair[frozenset((a, b))]
            return (o["value"] if o["from"] == a else -o["value"]), (o["id"], 1 if o["from"] == a else -1)
        nodes = sorted({n for pair in by_pair for n in pair})
        adj = {n: {m for pair in by_pair if n in pair for m in pair if m != n} for n in nodes}
        seen = set()
        for a in nodes:
            for b in sorted(adj[a]):
                for c in sorted(adj[a] & adj[b]):
                    key = frozenset((a, b, c))
                    if b > a and c > b and key not in seen:
                        seen.add(key)
                        parts = [vec(a, b), vec(b, c), vec(c, a)]
                        sync.append({"kind": "sync_loop", "session": sid, "path": [a, b, c], "known": [],
                                     "obs": [p[1] for p in parts], "w": sum(p[0] for p in parts),
                                     "lengths": [by_pair[frozenset(x)]["length"] for x in ((a, b), (b, c), (c, a))]})
        pairs = sorted(by_pair, key=lambda k: sorted(k))
        edges = [(sorted(k)[0], sorted(k)[1], float(by_pair[k]["length"])) for k in pairs]
        for cyc in minimum_cycle_basis(nodes, edges):
            if len(cyc) <= 3:
                continue  # triangles are enumerated above
            walk = _ordered_walk(cyc, edges)
            path = [edges[e][0] if sg == 1 else edges[e][1] for e, sg in walk]
            parts = [vec(edges[e][0], edges[e][1]) if sg == 1 else vec(edges[e][1], edges[e][0]) for e, sg in walk]
            sync.append({"kind": "sync_loop", "session": sid, "path": path, "known": [],
                         "obs": [p[1] for p in parts], "w": sum(p[0] for p in parts),
                         "lengths": [by_pair[frozenset((edges[e][0], edges[e][1]))]["length"] for e, _ in walk]})
    return sync, redundant


def gnss_closures(points: Sequence[Mapping[str, Any]], baselines: Sequence[Mapping[str, Any]], *,
                  a_mm: float = 10.0, b_ppm: float = 5.0, rule: str = "gb18314",
                  gnss_grade: Any = None, edition: str = "2024",
                  max_async_n: Optional[int] = None, mean_length_km: Optional[float] = None,
                  infer_session: bool = True, min_indep_per_point: Optional[int] = None,
                  min_indep_ratio: Optional[float] = None, min_sessions: Optional[float] = None,
                  min_session_hours: Optional[float] = None, reoccupy_frac: Optional[float] = None,
                  ring_sides: str = "off") -> Dict[str, Any]:
    """Synchronous / independent-loop / route / repeat-baseline misclosures of a GNSS network (GB/T 18314).

    ``gnss_grade`` B/C/D/E applies Table 3 side-count caps and Table 2 mean-length limits of ``edition``
    (2009 or 2024, default 2024). ``max_async_n`` / ``mean_length_km`` override the tables when set.
    Layout (independent baselines, session counts) is ``result["layout"]``; see :func:`network_layout`.
    ``ring_sides="gb50026-2020"`` adds the §3.2.4(4) reminder (闭合环或附合路线边数不宜多于 6 条) as
    ``result["ring_sides"]``; it is a 不宜 reminder and never counted in ``n_failed``.
    """
    if not (a_mm >= 0 and b_ppm >= 0) or (a_mm == 0 and b_ppm == 0):
        raise ClosureError("接收机标称精度 a、b 不能为负，也不能同时为 0")
    rule = str(rule or "gb18314").strip().lower()
    if rule not in GNSS_ASYNC_K:
        raise ClosureError("异步环限差规则须为 gb18314（3√n·σ）或 gb50026（2√n·σ）")
    k_async = GNSS_ASYNC_K[rule]
    edition = str(edition or "2024").strip()
    if edition not in GNSS_MEAN_LENGTH_KM:
        raise ClosureError("规范版本须为 2009 或 2024")
    gkey = gnss_grade_key(gnss_grade)
    if max_async_n is not None:
        try:
            max_async_n = int(max_async_n)
        except (TypeError, ValueError) as exc:
            raise ClosureError("自定义边数上限须为正整数") from exc
        if max_async_n < 3:
            raise ClosureError("自定义边数上限至少为 3")
    names = [str(p.get("name") or p.get("id") or "") for p in points]
    known = {}
    for n, p in zip(names, points):
        from .measured_networks import _truthy, _xyz  # same point parsing as the GNSS adjustment
        if _truthy(p.get("fixed")):
            xyz = _xyz(p)
            if xyz is None:
                raise ClosureError(f"已知点 {n} 缺少坐标")
            known[n] = xyz
    obs = []
    for i, r in enumerate(baselines):
        if r.get("enabled") is False:
            continue
        d = [_f(r, "dX", "dx"), _f(r, "dY", "dy"), _f(r, "dZ", "dz")]
        frm, to = str(r.get("from") or r.get("frm") or ""), str(r.get("to") or "")
        if None in d or frm not in names or to not in names or frm == to:
            raise ClosureError(f"基线 {r.get('id') or i + 1}: 端点或分量无效")
        vec = np.array(d, dtype=float)
        sess = str(r.get("session") or r.get("sess") or "").strip()
        start = r.get("start") or r.get("start_time") or r.get("t_start") or r.get("obs_start")
        end = r.get("end") or r.get("end_time") or r.get("t_end") or r.get("obs_end")
        row = {"id": str(r.get("id") or r.get("label") or f"BL{i + 1}"), "from": frm, "to": to,
               "value": vec, "length": float(np.linalg.norm(vec)), "weight": float(np.linalg.norm(vec)),
               "session": sess or None, "start": start, "end": end}
        obs.append(row)
    if not obs:
        raise ClosureError("没有基线")
    cov_info = _loop_covariance_inputs(baselines, obs)
    infer_meta = None
    if infer_session:
        obs, infer_meta = infer_sessions(obs)
    mean_km = float(np.mean([o["length"] for o in obs])) / 1000.0
    sigma = sqrt(a_mm ** 2 + (b_ppm * mean_km) ** 2)
    labelled = [o for o in obs if o["session"]]
    shape = network_shape(obs, grade=gkey, edition=edition, mean_length_km=mean_length_km)
    sync_loops, redundant = _session_split(obs) if labelled else ([], set())
    loops, repeats = _closures(names, known, [o for o in obs if o["id"] not in redundant])
    out_loops = []
    for lp in sync_loops + loops:
        w = lp["w"] * 1000.0
        n = len(lp["obs"])
        sync = lp["kind"] == "sync_loop"
        lim_c = sqrt(n) / 5 * sigma if sync else k_async * sqrt(n) * sigma
        lim_s = sqrt(3 * n) / 5 * sigma if sync else k_async * sqrt(3 * n) * sigma
        ws = float(np.linalg.norm(w))
        w_ok = bool(np.all(np.abs(w) <= lim_c + 1e-9) and ws <= lim_s + 1e-9)
        n_lim, n_src = _n_limit_for(lp["kind"], gkey, edition, max_async_n)
        n_ok = None if n_lim is None else (n <= n_lim)
        ok = w_ok and (n_ok is not False)
        out_loops.append({"kind": lp["kind"], "route": _route_text(lp), "known": lp["known"],
                          "session": lp.get("session"),
                          "observations": [i if s > 0 else f"−{i}" for i, s in lp["obs"]], "n": n,
                          "n_limit": n_lim, "n_ok": n_ok, "n_limit_source": n_src, "w_ok": w_ok,
                          "length_km": sum(lp["lengths"]) / 1000.0,
                          "wx_mm": float(w[0]), "wy_mm": float(w[1]), "wz_mm": float(w[2]), "ws_mm": ws,
                          "limit_component_mm": lim_c, "limit_mm": lim_s, "ok": ok,
                          "ratio": max(float(np.max(np.abs(w))) / lim_c, ws / lim_s),
                          "ppm": ws / (sum(lp["lengths"]) / 1000.0) if lp["kind"] in ("loop", "sync_loop") else None})
    if cov_info is not None:  # only when cross-baseline covariances were imported: other projects' output is unchanged
        for lp, rec in zip(sync_loops + loops, out_loops):
            chk = _loop_cov_check(lp, cov_info)
            if chk is not None:
                rec["cov_check"] = chk
    out_rep = []
    for rp in repeats:
        ds_mm = abs(rp["lengths"][1] - rp["lengths"][0]) * 1000.0
        out_rep.append({"ids": rp["ids"], "from": rp["from"], "to": rp["to"], "opposite": rp["opposite"],
                        "length_km": rp["lengths"][0] / 1000.0, "ds_mm": ds_mm,
                        "w_mm": float(np.linalg.norm(rp["w"])) * 1000.0,
                        "limit_mm": 2 * sqrt(2) * sigma, "ok": ds_mm <= 2 * sqrt(2) * sigma + 1e-9})
    kk = f"{k_async:g}"
    rule_text = (f"σ = √({a_mm:g}² + ({b_ppm:g}·{mean_km:.3f})²) = {sigma:.2f} mm；异步环 / 附合路线 W_X,Y,Z ≤ {kk}√n·σ，"
                 f"W_S ≤ {kk}√(3n)·σ" + ("（GB 50026-2020 §3.2.12，与 2007 §3.2.11 系数相同）" if rule == "gb50026" else "")
                 + ("；同步环 W_X,Y,Z ≤ √n/5·σ，W_S ≤ √(3n)/5·σ（三边环 √3/5·σ、3/5·σ，附录 F）" if sync_loops else "")
                 + "；重复基线 d_s ≤ 2√2·σ")
    n_sess = len({o["session"] for o in labelled})
    sessions = {"n_sessions": n_sess, "n_labelled": len(labelled), "n_unlabelled": len(obs) - len(labelled),
                "redundant": sorted(redundant), "note": None, "inferred": infer_meta}
    if not labelled:
        sessions["note"] = ("基线没有 session（观测时段）字段，无法区分同步环与异步环：全部独立环按异步环限差检核，"
                            "没有做同步环检核。给基线加 session 列，或在有观测起止时间时由软件按时间重叠自动推断。")
    elif not sync_loops:
        sessions["note"] = "已标注 session，但没有任何时段含 3 台以上接收机同步形成的闭合环，无同步环可检核。"
    if infer_meta and infer_meta.get("inferred"):
        extra = (f"已按观测起止时间重叠推断 {infer_meta['n_sessions']} 个时段（{infer_meta['n_inferred']} 条基线）："
                 + "、".join(infer_meta["session_ids"]) + "。" + infer_meta["rule"])
        sessions["note"] = (sessions["note"] + " " + extra) if sessions.get("note") and not sync_loops else extra
        if infer_meta.get("note"):
            sessions["note"] += " " + infer_meta["note"]
    elif infer_meta and infer_meta.get("note"):
        sessions["note"] = ((sessions["note"] + " ") if sessions.get("note") else "") + infer_meta["note"]
    table3 = None
    if max_async_n is not None:
        table3 = {"n_max": max_async_n, "source": "用户自定义", "applies_to": "异步环和附合路线"}
    elif gkey in GNSS_ASYNC_N_MAX:
        table3 = {"n_max": GNSS_ASYNC_N_MAX[gkey], "source": f"GB/T 18314-{edition} 表 3 {gkey} 级",
                  "applies_to": "异步环和附合路线" if edition == "2009" else "异步环（2024 条文未写附合路线）"}
    elif gkey == "A":
        table3 = {"n_max": None, "source": "A 级不在表 3", "applies_to": None}
    layout = network_layout(obs, grade=gkey, edition=edition, redundant=sorted(redundant),
                            min_indep_per_point=min_indep_per_point, min_indep_ratio=min_indep_ratio,
                            min_sessions=min_sessions, min_session_hours=min_session_hours,
                            reoccupy_frac=reoccupy_frac)
    ring = None
    mode = str(ring_sides or "off").strip().lower()
    if mode not in ("off", "gb50026-2020"):
        raise ClosureError("ring_sides 须为 off 或 gb50026-2020")
    if mode == "gb50026-2020":
        from .gb50026_limits import GNSS_MAX_RING_SIDES
        over = [{"route": lp["route"], "kind": lp["kind"], "n": lp["n"]} for lp in out_loops
                if lp["kind"] in ("loop", "route") and lp["n"] > GNSS_MAX_RING_SIDES]
        ring = {"limit": GNSS_MAX_RING_SIDES, "source": "GB 50026-2020 §3.2.4(4)", "over": over,
                "n_checked": sum(1 for lp in out_loops if lp["kind"] in ("loop", "route")),
                "note": "不宜多于 6 条，只作提醒，不计入闭合差不合格计数；只对异步环和附合路线检查，同步环是同一时段内的观测，不适用。"}
    res = _summary({"network": "gnss3d", "a_mm": a_mm, "b_ppm": b_ppm, "mean_baseline_km": mean_km,
                     "sigma_mm": sigma, "rule": rule_text, "async_rule": rule, "sessions": sessions,
                     "gnss_grade": gkey, "edition": edition, "table3": table3, "shape": shape,
                     "layout": layout, "loops": out_loops, "repeats": out_rep})
    if ring is not None:
        res["ring_sides"] = ring
    return res


COV_CHECK_ALPHA = 0.001


def _loop_covariance_inputs(baselines: Sequence[Mapping[str, Any]], obs: Sequence[Mapping[str, Any]]):
    """``(covs by id, cross blocks by id pair)`` when the baselines carry ``cross_cov``; else ``None``."""
    if not any(r.get("cross_cov") for r in baselines if r.get("enabled") is not False):
        return None
    from .gnss_corr import CorrelationError, cross_blocks_from_rows
    ids = [o["id"] for o in obs]
    rows = []
    covs: Dict[str, np.ndarray] = {}
    k = 0
    for i, r in enumerate(baselines):
        if r.get("enabled") is False:
            continue
        ident = str(r.get("id") or r.get("label") or f"BL{i + 1}")
        c = r.get("cov") if r.get("cov") is not None else r.get("covariance")
        if c is not None:
            a = np.asarray(c, dtype=float).reshape(-1)
            covs[ident] = (np.array([[a[0], a[1], a[2]], [a[1], a[3], a[4]], [a[2], a[4], a[5]]]) if a.size == 6
                           else a.reshape(3, 3))
        rows.append({"id": ident, "cross_cov": r.get("cross_cov")})
        k += 1
    try:
        blocks = cross_blocks_from_rows(rows, [str(r["id"]) for r in rows])
    except CorrelationError as exc:
        raise ClosureError(str(exc)) from exc
    names = [str(r["id"]) for r in rows]
    cross = {(names[i], names[j]): m for (i, j), m in blocks.items()}
    return {"covs": covs, "cross": cross}


def _loop_cov_check(lp: Mapping[str, Any], info: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    """Misclosure statistic wᵀ C_w⁺ w ~ χ²(rank) with C_w from the baseline covariances *including* the cross blocks.

    ``stat_ignoring_correlation`` uses the same w and only the diagonal blocks (the independent-baseline assumption)."""
    from scipy.stats import chi2

    obs = lp["obs"]
    covs, cross = info["covs"], info["cross"]
    if any(i not in covs for i, _ in obs):
        return None
    w = np.asarray(lp["w"], dtype=float)
    Cw = np.zeros((3, 3))
    Ci = np.zeros((3, 3))
    for a, (ia, sa) in enumerate(obs):
        Cw += covs[ia]
        Ci += covs[ia]
        for ib, sb in obs[a + 1:]:
            blk = cross.get((ia, ib))
            if blk is not None:
                Cw += sa * sb * (blk + blk.T)
            else:
                blk = cross.get((ib, ia))
                if blk is not None:
                    Cw += sa * sb * (blk + blk.T)
    out: Dict[str, Any] = {"alpha": COV_CHECK_ALPHA, "correlated": any(
        ((i, j) in cross or (j, i) in cross) for ai, (i, _) in enumerate(obs) for j, _ in obs[ai + 1:])}

    def stat(C: np.ndarray):
        C = 0.5 * (C + C.T)
        ev, V = np.linalg.eigh(C)
        keep = ev > 1e-9 * max(float(ev.max()), 1e-30)
        if not keep.any():
            return None, 0
        z = V[:, keep].T @ w
        return float(np.sum(z * z / ev[keep])), int(keep.sum())

    st, df = stat(Cw)
    if st is None:
        return None
    si, dfi = stat(Ci)
    out.update(statistic=st, df=df, critical_value=float(chi2.isf(COV_CHECK_ALPHA, df)),
               p_value=float(chi2.sf(st, df)), flagged=bool(chi2.sf(st, df) < COV_CHECK_ALPHA),
               stat_ignoring_correlation=si, df_ignoring_correlation=dfi,
               p_ignoring_correlation=None if si is None else float(chi2.sf(si, dfi)))
    return out


def _summary(res: Dict[str, Any]) -> Dict[str, Any]:
    checked = [x for x in res["loops"] + res["repeats"] if x.get("ok") is not None]
    res["n_loops"] = sum(1 for x in res["loops"] if x["kind"] == "loop")
    res["n_sync_loops"] = sum(1 for x in res["loops"] if x["kind"] == "sync_loop")
    res["n_routes"] = sum(1 for x in res["loops"] if x["kind"] == "route")
    res["n_repeats"] = len(res["repeats"])
    res["n_checked"] = len(checked)
    res["n_failed"] = sum(1 for x in checked if not x["ok"])
    res["n_unchecked"] = len(res["loops"]) + len(res["repeats"]) - len(checked)
    return res


def normalize_closure_options(options: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    """{grade, a_mm, b_ppm} with defaults (三等, 10 mm + 5 ppm), validated; grade kept as given ('2' or k)."""
    o = dict(options or {})
    grade = str(o.get("grade") if o.get("grade") not in (None, "") else "3").strip()
    from .gb50026_limits import normalize_leveling_standard
    try:
        leveling_standard = normalize_leveling_standard(o.get("leveling_standard"))
    except ValueError as exc:
        raise ClosureError(str(exc)) from exc
    k, _label, gkey = leveling_k(grade, allow_fifth=leveling_standard == "gb50026-2020")
    a, b = float(o.get("a_mm", 10.0) if o.get("a_mm") is not None else 10.0), float(o.get("b_ppm", 5.0) if o.get("b_ppm") is not None else 5.0)
    if not (0 <= a <= 1000 and 0 <= b <= 1000) or (a == 0 and b == 0):
        raise ClosureError("GNSS 标称精度 a、b 应在 [0, 1000]，且不能同时为 0")
    rule = str(o.get("gnss_rule") or "gb18314").strip().lower()
    terrain = str(o.get("terrain") or "plain").strip().lower()
    if rule not in GNSS_ASYNC_K:
        raise ClosureError("异步环限差规则须为 gb18314 或 gb50026")
    if terrain not in ("plain", "mountain"):
        raise ClosureError("terrain 须为 plain 或 mountain")
    edition = str(o.get("edition") or "2024").strip()
    if edition not in GNSS_MEAN_LENGTH_KM:
        raise ClosureError("规范版本须为 2009 或 2024")
    gnss_grade = gnss_grade_key(o.get("gnss_grade"))
    max_async_n = o.get("max_async_n")
    if max_async_n not in (None, ""):
        try:
            max_async_n = int(max_async_n)
        except (TypeError, ValueError) as exc:
            raise ClosureError("自定义边数上限须为正整数") from exc
        if max_async_n < 3:
            raise ClosureError("自定义边数上限至少为 3")
    else:
        max_async_n = None
    mean_lim = o.get("mean_length_km")
    if mean_lim not in (None, ""):
        try:
            mean_lim = float(mean_lim)
        except (TypeError, ValueError) as exc:
            raise ClosureError("自定义平均边长上限须为数字（km）") from exc
        if not (0 < mean_lim <= 1e6):
            raise ClosureError("自定义平均边长上限应在 (0, 1e6] km")
    else:
        mean_lim = None
    infer = o.get("infer_session")
    infer_session = True if infer in (None, "", True, "true", "1", 1, "yes") else False

    def _opt_float(key, lo, hi, label):
        v = o.get(key)
        if v in (None, ""):
            return None
        try:
            x = float(v)
        except (TypeError, ValueError) as exc:
            raise ClosureError(f"{label}须为数字") from exc
        if not (lo <= x <= hi):
            raise ClosureError(f"{label}应在 [{lo}, {hi}]")
        return x

    def _opt_int(key, lo, hi, label):
        v = o.get(key)
        if v in (None, ""):
            return None
        try:
            x = int(v)
        except (TypeError, ValueError) as exc:
            raise ClosureError(f"{label}须为整数") from exc
        if not (lo <= x <= hi):
            raise ClosureError(f"{label}应在 [{lo}, {hi}]")
        return x

    res = {"grade": gkey or f"{k:g}", "a_mm": a, "b_ppm": b, "gnss_rule": rule, "terrain": terrain,
            "leveling_standard": leveling_standard,
            "gnss_grade": gnss_grade, "edition": edition, "max_async_n": max_async_n,
            "mean_length_km": mean_lim, "infer_session": infer_session,
            "min_indep_per_point": _opt_int("min_indep_per_point", 1, 20, "每点独立基线下限"),
            "min_indep_ratio": _opt_float("min_indep_ratio", 0.0, 20.0, "独立基线倍数"),
            "min_sessions": _opt_float("min_sessions", 0.0, 100.0, "观测时段数下限"),
            "min_session_hours": _opt_float("min_session_hours", 0.0, 1000.0, "时段长度下限（小时）"),
            "reoccupy_frac": _opt_float("reoccupy_frac", 0.0, 1.0, "二次设站比例")}
    ring = str(o.get("ring_sides") or "off").strip().lower()
    if ring not in ("off", "gb50026-2020"):
        raise ClosureError("ring_sides 须为 off 或 gb50026-2020")
    if ring != "off":
        res["ring_sides"] = ring
    if o.get("traverse_check") in (True, 1, "1", "true", "True", "yes"):
        res["traverse_check"] = True
    if o.get("edm_check") in (True, 1, "1", "true", "True", "yes"):
        res["edm_check"] = True
    if o.get("auto_pair") in (True, 1, "1", "true", "True", "yes"):
        res["auto_pair"] = True
    return res


def closures_from_payload(payload: Mapping[str, Any], *, grade: Any = "3", a_mm: float = 10.0,
                          b_ppm: float = 5.0, gnss_rule: str = "gb18314", terrain: str = "plain",
                          stations_per_km: float = STATIONS_PER_KM, gnss_grade: Any = None,
                          edition: str = "2024", max_async_n: Optional[int] = None,
                          mean_length_km: Optional[float] = None, infer_session: bool = True,
                          min_indep_per_point: Optional[int] = None, min_indep_ratio: Optional[float] = None,
                          min_sessions: Optional[float] = None, min_session_hours: Optional[float] = None,
                          reoccupy_frac: Optional[float] = None,
                          leveling_standard: str = "gb12898", ring_sides: str = "off",
                          traverse_check: bool = False,
                          traverse_specs: Optional[Sequence[Mapping[str, Any]]] = None,
                          edm_check: bool = False,
                          edm_specs: Optional[Mapping[str, Any]] = None,
                          pairing: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    """Closure checks of a project snapshot payload (levelling rows + heights, GNSS 3-D rows + ecef)."""
    from .store import _observation_kind
    rows = [r for r in payload.get("observations") or [] if r.get("enabled", True)]
    out: Dict[str, Any] = {"networks": []}
    lev = [dict(r, dh=r.get("value_m")) for r in rows if _observation_kind(r) == "leveling"]
    if lev:
        pts = [{"name": h["id"], "H": h.get("H"), "fixed": h.get("fixed", False)} for h in payload.get("heights") or []]
        out["networks"].append(leveling_closures(pts, lev, grade=grade, terrain=terrain,
                                                   stations_per_km=stations_per_km,
                                                   leveling_standard=leveling_standard))
    gn = [r for r in rows if _observation_kind(r) == "gnss3d"]
    if gn:
        pts = [dict(p, name=p["id"]) for p in payload.get("ecef") or []]
        out["networks"].append(gnss_closures(pts, gn, a_mm=a_mm, b_ppm=b_ppm, rule=gnss_rule,
                                             gnss_grade=gnss_grade, edition=edition,
                                             max_async_n=max_async_n, mean_length_km=mean_length_km,
                                             infer_session=infer_session,
                                             min_indep_per_point=min_indep_per_point, min_indep_ratio=min_indep_ratio,
                                             min_sessions=min_sessions, min_session_hours=min_session_hours,
                                             reoccupy_frac=reoccupy_frac, ring_sides=ring_sides))
    if traverse_check and (traverse_specs or pairing is None):  # 自动配对没找到导线时不报错，说明在 pairing 里
        from .traverse import traverses_from_payload
        out["networks"].append(traverses_from_payload(payload, traverse_specs or []))
    if edm_check and ({k: v for k, v in (edm_specs or {}).items() if k != "auto"} or pairing is None):
        from .edm import edm_networks
        out["networks"].extend(edm_networks(edm_specs or {}))
    if pairing is not None:
        out["pairing"] = dict(pairing)
    out["n_failed"] = sum(n["n_failed"] for n in out["networks"])
    return out


def _n(v: Any, d: int = 2) -> str:
    return "—" if v is None else f"{v:.{d}f}"


def closures_markdown(res: Mapping[str, Any], heading: str = "##") -> str:
    lines = [f"{heading} 闭合差检核（平差前）", ""]
    nets = res.get("networks") if "networks" in res else [res]
    if not nets:
        if res.get("pairing"):
            from .edm_pair import pairing_markdown
            lines += ["当前方案没有水准或 GNSS 三维观测，也没有可检核的导线 / 测距 / 三角高程。", ""] + pairing_markdown(res["pairing"], heading + "#")
            return "\n".join(lines)
        return "\n".join(lines + ["当前方案没有水准或 GNSS 三维观测，无闭合差可检核。", ""])
    for net in nets:
        if net["network"] == "traverse":
            from .traverse import traverse_markdown
            lines += traverse_markdown(net, heading + "#")
            continue
        if net["network"] in ("ranging", "trig_height", "gnss_height"):
            from .edm import edm_markdown
            lines += edm_markdown(net, heading + "#")
            continue
        verdict = "全部合格" if net["n_failed"] == 0 else f"{net['n_failed']} 项超限"
        if net["network"] == "leveling":
            lines += [f"{heading}# 水准网（{net['rule']}）", "",
                      f"独立环 {net['n_loops']}、附合路线 {net['n_routes']}、往返/重复测段 {net['n_repeats']}；"
                      f"已检核 {net['n_checked']} 项，{verdict}" + (f"；{net['n_unchecked']} 项缺 length_km 未判定" if net["n_unchecked"] else "") + "。", "",
                      "| 类型 | 路线 | 测段数 | L (km) | W (mm) | 限差 (mm) | 结论 |", "|---|---|---|---|---|---|---|"]
            for lp in net["loops"]:
                lim = _n(lp["limit_mm"], 1) + (f"（{lp['stations']:g} 站）" if lp.get("limit_basis") == "n" else "")
                lines.append(f"| {'环' if lp['kind'] == 'loop' else '附合'} | {lp['route']} | {lp['n']} | {_n(lp['length_km'], 3)} | "
                             f"{lp['w_mm']:+.1f} | {lim} | {_ok(lp['ok'])} |")
            for rp in net["repeats"]:
                lines.append(f"| {'往返' if rp['opposite'] else '重复'} | {rp['from']} – {rp['to']}（{' / '.join(rp['ids'])}） | 1 | "
                             f"{_n(rp['length_km'], 3)} | {rp['w_mm']:+.1f} | {_n(rp['limit_mm'], 1)} | {_ok(rp['ok'])} |")
            if net.get("terrain") == "mountain":
                if net.get("terrain_note"):
                    lines += ["", net["terrain_note"] + "。"]
                else:
                    if net.get("leveling_standard") == "gb50026-2020" and net.get("mountain_n_k"):
                        lines += ["", (f"山区限差（GB 50026-2020 表 4.2.1）：往返较差、附合或环线 ±{net['mountain_n_k']:g}√n mm；"
                                       f"无测站数时按条文说明 4.2.1(4) 用 ±{net['k_loop_mm_per_sqrt_km']:g}√L mm。"
                                       + (f"其中 {net['n_station_limits']} 项按测站数计。" if net.get("n_station_limits")
                                          else "各环 / 路线缺少 n_stations，按 L 计。"))]
                    else:
                        lines += ["", f"山区限差（GB/T 12898-2009 表 9）：附合路线 / 环线 ±{net['k_loop_mm_per_sqrt_km']:g}√L mm；往返测仍按平原系数。"
                                  + (f"其中 {net['n_station_limits']} 项按测站数计：±{net['k_loop_mm_per_sqrt_km']:g}/√{net['stations_per_km']:g}·√n"
                                     f" = ±{net['k_loop_mm_per_sqrt_km'] / net['stations_per_km'] ** 0.5:.2f}√n mm（每千米 {net['stations_per_km']:g} 站，"
                                     "GB 50026 条文说明 4.2.1）。" if net.get("n_station_limits") else "各环 / 路线缺少 n_stations，按 L 计。")]
            if net.get("mw_mm") is not None:
                lim = net.get("mw_limit_mm")
                lines += ["", f"每千米全中误差 M_W = √([WW/F]/N) = {net['mw_mm']:.2f} mm（N = {net['mw_loops']} 个环" + ("及附合路线" if net.get("mw_includes_routes") else "")
                          + (f"，限值 {lim:g} mm" if lim else "") + ("" if net["mw_applicable"] else "；规范要求环数超过 20 时才计算，此处仅供参考") + "）。"]
        else:
            lines += [f"{heading}# GNSS 三维网（GB/T 18314：{net['rule']}）", "",
                      (f"同步环 {net['n_sync_loops']}、" if net.get("n_sync_loops") else "")
                      + f"独立（异步）环 {net['n_loops']}、附合路线 {net['n_routes']}、重复基线 {net['n_repeats']}；{verdict}。", ""]
            sess = net.get("sessions") or {}
            if sess.get("note"):
                lines += [sess["note"], ""]
            elif sess.get("n_sessions"):
                lines += [f"观测时段 {sess['n_sessions']} 个（{sess['n_labelled']} 条基线有 session"
                          + (f"，{sess['n_unlabelled']} 条无 session 各自按独立观测处理" if sess["n_unlabelled"] else "")
                          + "）；同一时段只有 m−1 条基线独立，其余冗余基线不进异步环"
                          + (f"（{', '.join(sess['redundant'])}）" if sess["redundant"] else "") + "。", ""]
            sh = net.get("shape") or {}
            if sh:
                parts = [f"网形：独立边 {sh.get('n_unique_sides', 0)} 条"]
                if sh.get("mean_km") is not None:
                    parts.append(f"平均边长 {sh['mean_km']:.3f} km（最短 {sh['min_km']:.3f}，最长 {sh['max_km']:.3f}）")
                if sh.get("nominal_mean_km") is not None:
                    parts.append(f"表 2 / 自定义上限 {sh['nominal_mean_km']:g} km，平均边长{_ok(sh.get('mean_ok'))}")
                if sh.get("max_span_ok") is not None:
                    parts.append(f"最长相对平均边长{_ok(sh['max_span_ok'])}（不宜超过 2 倍）")
                if sh.get("min_span_ok") is not None:
                    parts.append(f"最短相对平均边长{_ok(sh['min_span_ok'])}（不宜短于 2/3，2024）")
                lines += ["；".join(parts) + "。", ""]
                for note in sh.get("notes") or []:
                    lines += [note, ""]
            t3 = net.get("table3")
            if t3 and t3.get("n_max"):
                lines += [f"边数上限：{t3['n_max']} 条（{t3['source']}，适用于{t3['applies_to']}）。", ""]
            elif t3 and t3.get("source"):
                lines += [t3["source"] + "。", ""]
            rs = net.get("ring_sides")
            if rs:
                if rs["over"]:
                    lines += [f"{rs['source']}：闭合环或附合路线的边数不宜多于 {rs['limit']} 条——提醒：" +
                              "；".join(f"{o['route']}（{o['n']} 条）" for o in rs["over"]) + "。" + rs["note"], ""]
                else:
                    lines += [f"{rs['source']}：{rs['n_checked']} 个异步环 / 附合路线的边数均不多于 {rs['limit']} 条。", ""]
            ly = net.get("layout") or {}
            if ly:
                parts = [f"布网：独立基线 {ly.get('n_independent', 0)} 条（观测 {ly.get('n_baselines', 0)}）",
                         f"必要 n−1 = {ly.get('n_necessary', 0)}",
                         f"多余 {ly.get('n_redundant', 0)}"]
                if ly.get("ratio") is not None:
                    parts.append(f"J独/J必 = {ly['ratio']:.2f}"
                                 + (f"（不宜 < {ly['ratio_limit']:g}）" if ly.get("ratio_limit") else "")
                                 + ("，" + ("合格" if ly["ratio_ok"] else "提醒") if ly.get("ratio_ok") is not None else ""))
                if ly.get("mean_sessions") is not None and ly.get("labelled"):
                    parts.append(f"各点平均时段 {ly['mean_sessions']:.2f}（有时段 {ly.get('n_with_session')}，二次设站 {ly.get('n_reoccupied')}）")
                    if ly.get("sessions_ok") is not None:
                        parts.append("时段数" + _ok(ly["sessions_ok"]))
                    if ly.get("session_hours_ok") is not None:
                        parts.append("时段长度" + _ok(ly["session_hours_ok"]))
                if ly.get("min_indep_per_point") is not None:
                    parts.append(f"每点独立基线 ≥ {ly['min_indep_per_point']}：{ly.get('n_below_degree', 0)} 点不足")
                lines += ["；".join(parts) + "。", ""]
                for note in ly.get("notes") or []:
                    lines += [note, ""]
                low = [p for p in ly.get("points") or [] if p.get("degree_ok") is False or p.get("spur")]
                if low:
                    lines += ["| 点 | 独立基线 | 时段数 | 说明 |", "|---|---:|---:|---|"]
                    for pt in low:
                        tag = []
                        if pt.get("degree_ok") is False:
                            tag.append(f"少于 {ly['min_indep_per_point']}")
                        if pt.get("spur"):
                            tag.append("自由基线端点")
                        lines.append(f"| {pt['name']} | {pt['n_indep']} | {pt['n_sessions']} | {'，'.join(tag) or '—'} |")
                    lines.append("")
            lines += ["| 类型 | 路线 | 边数 n | W_X | W_Y | W_Z | W_S (mm) | 限差 分量 / W_S (mm) | 结论 |",
                      "|---|---|---|---|---|---|---|---|---|"]
            kind_name = {"loop": "异步环", "sync_loop": "同步环", "route": "附合"}
            for lp in net["loops"]:
                ncell = str(lp['n']) + (f" / {lp['n_limit']}" if lp.get("n_limit") is not None else "")
                lines.append(f"| {kind_name[lp['kind']] if sess.get('n_sessions') else ('环' if lp['kind'] == 'loop' else '附合')}"
                             f"{'（' + lp['session'] + '）' if lp.get('session') else ''} | {lp['route']} | {ncell} | {lp['wx_mm']:+.1f} | {lp['wy_mm']:+.1f} | "
                             f"{lp['wz_mm']:+.1f} | {lp['ws_mm']:.1f} | {lp['limit_component_mm']:.1f} / {lp['limit_mm']:.1f} | {_closure_verdict(lp)} |")
            chk = [(lp, lp["cov_check"]) for lp in net["loops"] if lp.get("cov_check")]
            for rp in net["repeats"]:
                lines.append(f"| 重复 | {rp['from']} – {rp['to']}（{' / '.join(rp['ids'])}） | 1 | | | | d_s {rp['ds_mm']:.1f} | "
                             f"{rp['limit_mm']:.1f} | {_ok(rp['ok'])} |")
            if chk:
                lines += ["", f"{heading}# 闭合差的协方差检验（含跨基线协方差）", "",
                          "- 导入了同一时段基线的交叉协方差时，每个环 / 路线再按 w 的协方差 C_w（含交叉项）做 χ² 检验，"
                          "统计量 wᵀC_w⁺w，自由度 = C_w 的秩。这是统计检验，不是规范限差；同步环里相关性使 C_w 远小于独立假设下的值。", "",
                          "| 环 / 路线 | 统计量 | df | α=0.001 临界值 | 结论 | 忽略相关时的统计量 |", "|---|---:|---:|---:|---|---:|"]
                for lp, c in chk:
                    lines.append(f"| {lp['route']} | {c['statistic']:.2f} | {c['df']} | {c['critical_value']:.2f} | "
                                 f"{'超限' if c['flagged'] else '通过'} | "
                                 f"{('—' if c.get('stat_ignoring_correlation') is None else format(c['stat_ignoring_correlation'], '.2f'))} |")
        lines.append("")
    if res.get("pairing"):
        from .edm_pair import pairing_markdown
        lines += pairing_markdown(res["pairing"], heading + "#")
    return "\n".join(lines)


def _ok(v: Optional[bool]) -> str:
    return "—" if v is None else ("合格" if v else "**超限**")


def _closure_verdict(lp: Mapping[str, Any]) -> str:
    bits = []
    if lp.get("n_ok") is False:
        bits.append(f"边数 {lp['n']}＞{lp['n_limit']}")
    if lp.get("w_ok") is False or (lp.get("w_ok") is None and lp.get("ok") is False and lp.get("n_ok") is not False):
        bits.append("闭合差")
    if bits:
        return "**超限**（" + "，".join(bits) + "）"
    if lp.get("n_limit") is not None and lp.get("n_ok") is None:
        return _ok(lp.get("ok")) + "（边数未按表 3 判定）"
    return _ok(lp.get("ok"))
