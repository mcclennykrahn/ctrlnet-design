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

Loops are an independent set: a minimum-length cycle basis (Horton candidates + GF(2) elimination) of the
observation graph. Routes: in each connected part, the shortest path from the first known point to every
other known point (K − 1 independent routes), W = Σ − (known_end − known_start). Repeated observations of
the same point pair are compared separately and represented once in the graph.
"""

from __future__ import annotations

import heapq
from math import sqrt
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np

LEVELING_GRADES = {"2": 4.0, "3": 12.0, "4": 20.0}  # k [mm/√km], 二 / 三 / 四等 (平原) loop / route / 往返
LEVELING_MW_LIMIT = {"2": 2.0, "3": 6.0, "4": 10.0}  # per-km total standard deviation M_W [mm]
GRADE_NAMES = {"2": "二等", "3": "三等", "4": "四等"}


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


def leveling_k(grade: Any) -> Tuple[float, str, Optional[str]]:
    """'2' / '3' / '4' (also 二等…, 'second'…) or a number k [mm/√km] → (k, label, grade key)."""
    text = str(grade if grade is not None else "3").strip().lower()
    aliases = {"二等": "2", "二": "2", "second": "2", "三等": "3", "三": "3", "third": "3",
               "四等": "4", "四": "4", "fourth": "4"}
    text = aliases.get(text, text)
    if text in LEVELING_GRADES:
        return LEVELING_GRADES[text], f"{GRADE_NAMES[text]} ±{LEVELING_GRADES[text]:g}√L mm", text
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
                      grade: Any = "3") -> Dict[str, Any]:
    """Loop / route / 往返 misclosures of a levelling network against k·√L (see module docstring)."""
    k, label, gkey = leveling_k(grade)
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
        obs.append({"id": str(r.get("id") or r.get("label") or f"L{i + 1}"), "from": frm, "to": to,
                    "value": np.array([dh]), "length": length, "weight": length if length else 1.0})
    if not obs:
        raise ClosureError("没有水准观测")
    loops, repeats = _closures(names, known, obs)
    out_loops = []
    for lp in loops:
        w_mm = float(lp["w"][0]) * 1000.0
        L = sum(lp["lengths"]) if lp["lengths"] and all(x for x in lp["lengths"]) else None
        lim = k * sqrt(L) if L else None
        out_loops.append({"kind": lp["kind"], "route": _route_text(lp), "known": lp["known"],
                          "observations": [i if s > 0 else f"−{i}" for i, s in lp["obs"]], "n": len(lp["obs"]),
                          "length_km": L, "w_mm": w_mm, "limit_mm": lim,
                          "ok": None if lim is None else abs(w_mm) <= lim + 1e-9,
                          "ratio": None if lim is None else abs(w_mm) / lim})
    out_rep = []
    for rp in repeats:
        w_mm = float(rp["w"][0]) * 1000.0
        ls = [x for x in rp["lengths"] if x]
        L = sum(ls) / len(ls) if len(ls) == 2 else None
        lim = k * sqrt(L) if L else None
        out_rep.append({"ids": rp["ids"], "from": rp["from"], "to": rp["to"], "opposite": rp["opposite"],
                        "length_km": L, "w_mm": w_mm, "limit_mm": lim,
                        "ok": None if lim is None else abs(w_mm) <= lim + 1e-9})
    pure = [lp for lp in out_loops if lp["kind"] == "loop" and lp["length_km"]]
    mw = sqrt(sum(lp["w_mm"] ** 2 / lp["length_km"] for lp in pure) / len(pure)) if pure else None
    return _summary({"network": "leveling", "grade": gkey, "k_mm_per_sqrt_km": k, "rule": label,
                     "loops": out_loops, "repeats": out_rep,
                     "mw_mm": mw, "mw_loops": len(pure), "mw_limit_mm": LEVELING_MW_LIMIT.get(gkey or ""),
                     "mw_applicable": len(pure) > 20})


def gnss_closures(points: Sequence[Mapping[str, Any]], baselines: Sequence[Mapping[str, Any]], *,
                  a_mm: float = 10.0, b_ppm: float = 5.0) -> Dict[str, Any]:
    """Independent loop / route / repeat-baseline misclosures of a GNSS network (GB/T 18314)."""
    if not (a_mm >= 0 and b_ppm >= 0) or (a_mm == 0 and b_ppm == 0):
        raise ClosureError("接收机标称精度 a、b 不能为负，也不能同时为 0")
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
        obs.append({"id": str(r.get("id") or r.get("label") or f"BL{i + 1}"), "from": frm, "to": to,
                    "value": vec, "length": float(np.linalg.norm(vec)), "weight": float(np.linalg.norm(vec))})
    if not obs:
        raise ClosureError("没有基线")
    mean_km = float(np.mean([o["length"] for o in obs])) / 1000.0
    sigma = sqrt(a_mm ** 2 + (b_ppm * mean_km) ** 2)
    loops, repeats = _closures(names, known, obs)
    out_loops = []
    for lp in loops:
        w = lp["w"] * 1000.0
        n = len(lp["obs"])
        lim_c, lim_s = 3 * sqrt(n) * sigma, 3 * sqrt(3 * n) * sigma
        ws = float(np.linalg.norm(w))
        ok = bool(np.all(np.abs(w) <= lim_c + 1e-9) and ws <= lim_s + 1e-9)
        out_loops.append({"kind": lp["kind"], "route": _route_text(lp), "known": lp["known"],
                          "observations": [i if s > 0 else f"−{i}" for i, s in lp["obs"]], "n": n,
                          "length_km": sum(lp["lengths"]) / 1000.0,
                          "wx_mm": float(w[0]), "wy_mm": float(w[1]), "wz_mm": float(w[2]), "ws_mm": ws,
                          "limit_component_mm": lim_c, "limit_mm": lim_s, "ok": ok,
                          "ratio": max(float(np.max(np.abs(w))) / lim_c, ws / lim_s),
                          "ppm": ws / (sum(lp["lengths"]) / 1000.0) if lp["kind"] == "loop" else None})
    out_rep = []
    for rp in repeats:
        ds_mm = abs(rp["lengths"][1] - rp["lengths"][0]) * 1000.0
        out_rep.append({"ids": rp["ids"], "from": rp["from"], "to": rp["to"], "opposite": rp["opposite"],
                        "length_km": rp["lengths"][0] / 1000.0, "ds_mm": ds_mm,
                        "w_mm": float(np.linalg.norm(rp["w"])) * 1000.0,
                        "limit_mm": 2 * sqrt(2) * sigma, "ok": ds_mm <= 2 * sqrt(2) * sigma + 1e-9})
    return _summary({"network": "gnss3d", "a_mm": a_mm, "b_ppm": b_ppm, "mean_baseline_km": mean_km,
                     "sigma_mm": sigma, "rule": f"σ = √({a_mm:g}² + ({b_ppm:g}·{mean_km:.3f})²) = {sigma:.2f} mm；"
                     "W_X,Y,Z ≤ 3√n·σ，W_S ≤ 3√(3n)·σ；重复基线 d_s ≤ 2√2·σ",
                     "loops": out_loops, "repeats": out_rep})


def _summary(res: Dict[str, Any]) -> Dict[str, Any]:
    checked = [x for x in res["loops"] + res["repeats"] if x.get("ok") is not None]
    res["n_loops"] = sum(1 for x in res["loops"] if x["kind"] == "loop")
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
    k, _label, gkey = leveling_k(grade)
    a, b = float(o.get("a_mm", 10.0) if o.get("a_mm") is not None else 10.0), float(o.get("b_ppm", 5.0) if o.get("b_ppm") is not None else 5.0)
    if not (0 <= a <= 1000 and 0 <= b <= 1000) or (a == 0 and b == 0):
        raise ClosureError("GNSS 标称精度 a、b 应在 [0, 1000]，且不能同时为 0")
    return {"grade": gkey or f"{k:g}", "a_mm": a, "b_ppm": b}


def closures_from_payload(payload: Mapping[str, Any], *, grade: Any = "3", a_mm: float = 10.0,
                          b_ppm: float = 5.0) -> Dict[str, Any]:
    """Closure checks of a project snapshot payload (levelling rows + heights, GNSS 3-D rows + ecef)."""
    from .store import _observation_kind
    rows = [r for r in payload.get("observations") or [] if r.get("enabled", True)]
    out: Dict[str, Any] = {"networks": []}
    lev = [dict(r, dh=r.get("value_m")) for r in rows if _observation_kind(r) == "leveling"]
    if lev:
        pts = [{"name": h["id"], "H": h.get("H"), "fixed": h.get("fixed", False)} for h in payload.get("heights") or []]
        out["networks"].append(leveling_closures(pts, lev, grade=grade))
    gn = [r for r in rows if _observation_kind(r) == "gnss3d"]
    if gn:
        pts = [dict(p, name=p["id"]) for p in payload.get("ecef") or []]
        out["networks"].append(gnss_closures(pts, gn, a_mm=a_mm, b_ppm=b_ppm))
    out["n_failed"] = sum(n["n_failed"] for n in out["networks"])
    return out


def _n(v: Any, d: int = 2) -> str:
    return "—" if v is None else f"{v:.{d}f}"


def closures_markdown(res: Mapping[str, Any], heading: str = "##") -> str:
    lines = [f"{heading} 闭合差检核（平差前）", ""]
    nets = res.get("networks") if "networks" in res else [res]
    if not nets:
        return "\n".join(lines + ["当前方案没有水准或 GNSS 三维观测，无闭合差可检核。", ""])
    for net in nets:
        verdict = "全部合格" if net["n_failed"] == 0 else f"{net['n_failed']} 项超限"
        if net["network"] == "leveling":
            lines += [f"{heading}# 水准网（{net['rule']}）", "",
                      f"独立环 {net['n_loops']}、附合路线 {net['n_routes']}、往返/重复测段 {net['n_repeats']}；"
                      f"已检核 {net['n_checked']} 项，{verdict}" + (f"；{net['n_unchecked']} 项缺 length_km 未判定" if net["n_unchecked"] else "") + "。", "",
                      "| 类型 | 路线 | 测段数 | L (km) | W (mm) | 限差 (mm) | 结论 |", "|---|---|---|---|---|---|---|"]
            for lp in net["loops"]:
                lines.append(f"| {'环' if lp['kind'] == 'loop' else '附合'} | {lp['route']} | {lp['n']} | {_n(lp['length_km'], 3)} | "
                             f"{lp['w_mm']:+.1f} | {_n(lp['limit_mm'], 1)} | {_ok(lp['ok'])} |")
            for rp in net["repeats"]:
                lines.append(f"| {'往返' if rp['opposite'] else '重复'} | {rp['from']} – {rp['to']}（{' / '.join(rp['ids'])}） | 1 | "
                             f"{_n(rp['length_km'], 3)} | {rp['w_mm']:+.1f} | {_n(rp['limit_mm'], 1)} | {_ok(rp['ok'])} |")
            if net.get("mw_mm") is not None:
                lim = net.get("mw_limit_mm")
                lines += ["", f"每千米全中误差 M_W = √([WW/F]/N) = {net['mw_mm']:.2f} mm（N = {net['mw_loops']} 个环"
                          + (f"，限值 {lim:g} mm" if lim else "") + ("" if net["mw_applicable"] else "；规范要求环数超过 20 时才计算，此处仅供参考") + "）。"]
        else:
            lines += [f"{heading}# GNSS 三维网（GB/T 18314：{net['rule']}）", "",
                      f"独立环 {net['n_loops']}、附合路线 {net['n_routes']}、重复基线 {net['n_repeats']}；{verdict}。", "",
                      "| 类型 | 路线 | 边数 n | W_X | W_Y | W_Z | W_S (mm) | 限差 分量 / W_S (mm) | 结论 |",
                      "|---|---|---|---|---|---|---|---|---|"]
            for lp in net["loops"]:
                lines.append(f"| {'环' if lp['kind'] == 'loop' else '附合'} | {lp['route']} | {lp['n']} | {lp['wx_mm']:+.1f} | {lp['wy_mm']:+.1f} | "
                             f"{lp['wz_mm']:+.1f} | {lp['ws_mm']:.1f} | {lp['limit_component_mm']:.1f} / {lp['limit_mm']:.1f} | {_ok(lp['ok'])} |")
            for rp in net["repeats"]:
                lines.append(f"| 重复 | {rp['from']} – {rp['to']}（{' / '.join(rp['ids'])}） | 1 | | | | d_s {rp['ds_mm']:.1f} | "
                             f"{rp['limit_mm']:.1f} | {_ok(rp['ok'])} |")
        lines.append("")
    return "\n".join(lines)


def _ok(v: Optional[bool]) -> str:
    return "—" if v is None else ("合格" if v else "**超限**")
