"""Cross-baseline covariance of 3-D GNSS baselines observed in the same session.

Baselines that share a receiver in one session (a hub observing with two rovers at the same time) are correlated:
``Cov(Δ_AB, Δ_AC) = Σ_A``.  Most receiver software exports only the 3×3 covariance of each baseline, so by default every
baseline is independent (block-diagonal observation covariance).  When the full ``3n×3n`` covariance of a session is
known it is stored on the baseline rows as ``cross_cov`` and used by the adjustment, the reliability numbers and the
whole-baseline / whole-session tests.

Row format.  A baseline row may carry ``cross_cov = {other_baseline_id: [9 numbers, row-major 3×3]}``: the matrix
``Cov(Δ_this, Δ_other) = E[(this)(other)ᵀ]`` in m² (rows: ΔX ΔY ΔZ of this baseline, columns: of the other one).  It is
enough to give each pair once (on either row); a pair given on both rows must agree.  Without any ``cross_cov`` the model
is exactly the old block-diagonal one.

Import formats (:func:`parse_session_covariance`):

* JSON ``{"sessions": [{"id": "S1", "baselines": ["B1", "B2"], "covariance": [[…6×6…]]}]}`` – the full covariance of the
  listed baselines in that order (ΔX ΔY ΔZ of each), m²; flat 36-number rows are accepted too.
* CSV, one entry per line, columns ``session, baseline_a, comp_a, baseline_b, comp_b, value`` (``comp`` X/Y/Z, m²);
  only one triangle is needed, the other is filled by symmetry; entries with ``baseline_a == baseline_b`` are the
  baseline's own 3×3 block.

These two layouts are this software's own generic formats; they are not a vendor export format.
"""
from __future__ import annotations

import csv
import io
import json
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np

__all__ = ["CorrelationError", "normalize_cross_cov", "cross_blocks_from_rows", "assemble_covariance",
           "check_session_psd", "groups_from_blocks", "parse_session_covariance", "attach_session_covariance", "session_groups"]

_COMP = {"X": 0, "Y": 1, "Z": 2, "DX": 0, "DY": 1, "DZ": 2}
SYM_TOL = 1e-6


class CorrelationError(ValueError):
    pass


def _mat3(value: Any, what: str) -> np.ndarray:
    arr = np.asarray(value, dtype=float)
    if arr.size != 9 or not np.all(np.isfinite(arr)):
        raise CorrelationError(f"{what}: 交叉协方差须为 3×3（9 个有限数）")
    return arr.reshape(3, 3)


def normalize_cross_cov(value: Any, ident: str = "?") -> Dict[str, List[float]]:
    """``{other_id: 3×3 or 9 numbers}`` → ``{other_id: [9 floats row-major]}`` (sorted by id)."""
    if not isinstance(value, Mapping):
        raise CorrelationError(f"基线 {ident}: cross_cov 须为 {{基线 id: 3×3 矩阵}}")
    out: Dict[str, List[float]] = {}
    for k in sorted(value, key=str):
        if str(k) == str(ident):
            raise CorrelationError(f"基线 {ident}: cross_cov 不能含自身（自身协方差是 cov）")
        out[str(k)] = [float(v) for v in _mat3(value[k], f"基线 {ident} 与 {k}").reshape(-1)]
    return out


def cross_blocks_from_rows(rows: Sequence[Mapping[str, Any]], ids: Sequence[str]) -> Dict[Tuple[int, int], np.ndarray]:
    """Cross blocks ``{(i, j): Cov(Δ_i, Δ_j)}`` for ``i < j`` (indices into ``ids``) from the rows' ``cross_cov``."""
    pos = {str(b): i for i, b in enumerate(ids)}
    blocks: Dict[Tuple[int, int], np.ndarray] = {}
    for r in rows:
        cc = r.get("cross_cov")
        if not cc:
            continue
        me = str(r.get("id"))
        if me not in pos:
            continue
        for other, vals in normalize_cross_cov(cc, me).items():
            if other not in pos:
                raise CorrelationError(f"基线 {me}: cross_cov 引用了不存在（或未启用）的基线 {other}")
            i, j = pos[me], pos[other]
            m = np.asarray(vals).reshape(3, 3)
            if i > j:  # Cov(me, other) with me later → store as Cov(other, me) = mᵀ
                i, j, m = j, i, m.T
            if (i, j) in blocks and not np.allclose(blocks[(i, j)], m, rtol=SYM_TOL, atol=1e-18 + SYM_TOL * np.abs(m).max()):
                raise CorrelationError(f"基线 {ids[i]} 与 {ids[j]} 的交叉协方差在两行中不一致")
            blocks[(i, j)] = m
    return blocks


def assemble_covariance(covs: Sequence[np.ndarray], blocks: Mapping[Tuple[int, int], np.ndarray],
                        active: Sequence[int]) -> np.ndarray:
    """Observation covariance of the ``active`` baselines (3|active| square): own blocks plus the cross blocks."""
    n = len(active)
    Q = np.zeros((3 * n, 3 * n))
    where = {k: r for r, k in enumerate(active)}
    for r, k in enumerate(active):
        Q[3 * r:3 * r + 3, 3 * r:3 * r + 3] = covs[k]
    for (i, j), m in blocks.items():
        if i in where and j in where:
            a, b = where[i], where[j]
            Q[3 * a:3 * a + 3, 3 * b:3 * b + 3] = m
            Q[3 * b:3 * b + 3, 3 * a:3 * a + 3] = m.T
    return 0.5 * (Q + Q.T)


def session_groups(covs: Sequence[np.ndarray], blocks: Mapping[Tuple[int, int], np.ndarray]) -> List[List[int]]:
    """Connected groups (≥ 2 baselines) of baselines linked by a cross block, each sorted."""
    parent = list(range(len(covs)))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for (i, j) in blocks:
        parent[find(i)] = find(j)
    groups: Dict[int, List[int]] = {}
    for k in range(len(covs)):
        groups.setdefault(find(k), []).append(k)
    linked = {i for ij in blocks for i in ij}
    return [sorted(g) for g in groups.values() if len(g) > 1 and any(k in linked for k in g)]


def groups_from_blocks(blocks: Mapping[Tuple[int, int], np.ndarray], ids: Mapping[int, str],
                       sessions: Mapping[int, Optional[str]], live: Sequence[int]) -> Dict[str, List[str]]:
    """Named groups of correlated *live* baselines (≥ 2): ``{session label or G<n>: [baseline ids]}``.

    ``ids`` / ``sessions`` map a baseline index to its id / session label; ``live`` are the indices still in the
    adjustment (a removed baseline drops out of its group)."""
    live_set = set(live)
    parent = {k: k for k in live_set}

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for (i, j) in blocks:
        if i in live_set and j in live_set:
            parent[find(i)] = find(j)
    members: Dict[int, List[int]] = {}
    for k in sorted(live_set):
        members.setdefault(find(k), []).append(k)
    out: Dict[str, List[str]] = {}
    linked = {i for (i, j) in blocks if i in live_set and j in live_set} | {j for (i, j) in blocks if i in live_set and j in live_set}
    for g in sorted((m for m in members.values() if len(m) > 1 and any(k in linked for k in m)), key=lambda m: m[0]):
        sess = sessions.get(g[0])
        name = sess if sess and sess not in out else f"G{len(out) + 1}"
        out[name] = [ids[k] for k in g]
    return out


def check_session_psd(covs: Sequence[np.ndarray], blocks: Mapping[Tuple[int, int], np.ndarray],
                      ids: Sequence[str]) -> None:
    """Every correlated group must have a positive-definite joint covariance (else the adjustment is not defined)."""
    for g in session_groups(covs, blocks):
        Q = assemble_covariance(covs, blocks, g)
        ev = np.linalg.eigvalsh(Q)
        if ev.min() <= 1e-12 * max(1.0, ev.max()):
            raise CorrelationError("基线 " + ", ".join(str(ids[k]) for k in g) +
                                   " 的联合协方差不是正定矩阵（含冗余基线或相关系数超出可能范围？同一时段只应包含独立基线）")


# --------------------------------------------------------------------------------------------- import
def _from_json(text: str) -> List[Dict[str, Any]]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise CorrelationError(f"JSON 无法解析：{exc}") from exc
    sessions = data.get("sessions") if isinstance(data, Mapping) else data
    if not isinstance(sessions, list) or not sessions:
        raise CorrelationError('JSON 需为 {"sessions": [{"id", "baselines", "covariance"}, …]}')
    out = []
    for n, s in enumerate(sessions, start=1):
        if not isinstance(s, Mapping):
            raise CorrelationError(f"第 {n} 个 session 不是对象")
        sid = str(s.get("id") or s.get("session") or "").strip()
        bl = [str(b) for b in (s.get("baselines") or [])]
        if not sid or len(bl) < 1 or len(set(bl)) != len(bl):
            raise CorrelationError(f"第 {n} 个 session 需要 id 和不重复的 baselines 列表")
        arr = np.asarray(s.get("covariance"), dtype=float)
        k = 3 * len(bl)
        if arr.size != k * k or not np.all(np.isfinite(arr)):
            raise CorrelationError(f"session {sid}: covariance 须为 {k}×{k}（{len(bl)} 条基线 × ΔX ΔY ΔZ，m²）")
        arr = arr.reshape(k, k)
        if not np.allclose(arr, arr.T, rtol=SYM_TOL, atol=1e-18 + SYM_TOL * np.abs(arr).max()):
            raise CorrelationError(f"session {sid}: covariance 不对称")
        out.append({"session": sid, "baselines": bl, "matrix": 0.5 * (arr + arr.T)})
    return out


def _from_csv(text: str) -> List[Dict[str, Any]]:
    rows = list(csv.DictReader(io.StringIO(text.lstrip("\ufeff"))))
    if not rows:
        raise CorrelationError("CSV 没有数据行")
    need = {"session", "baseline_a", "comp_a", "baseline_b", "comp_b", "value"}
    got = {(k or "").strip().lower() for k in rows[0]}
    if not need <= got:
        raise CorrelationError("CSV 需要列：session, baseline_a, comp_a, baseline_b, comp_b, value（缺 " +
                               ", ".join(sorted(need - got)) + "）")
    per: Dict[str, Dict[Tuple[str, int, str, int], float]] = {}
    order: Dict[str, List[str]] = {}
    for n, raw in enumerate(rows, start=2):
        r = {(k or "").strip().lower(): (v or "").strip() for k, v in raw.items()}
        try:
            ca, cb = _COMP[r["comp_a"].upper()], _COMP[r["comp_b"].upper()]
            val = float(r["value"])
        except (KeyError, ValueError) as exc:
            raise CorrelationError(f"第 {n} 行：分量须为 X/Y/Z，value 须为数") from exc
        sid, a, b = r["session"], r["baseline_a"], r["baseline_b"]
        if not sid or not a or not b or not np.isfinite(val):
            raise CorrelationError(f"第 {n} 行：session / baseline 不能为空，value 须为有限数")
        lst = order.setdefault(sid, [])
        for x in (a, b):
            if x not in lst:
                lst.append(x)
        d = per.setdefault(sid, {})
        for key, v in (((a, ca, b, cb), val), ((b, cb, a, ca), val)):
            if key in d and abs(d[key] - v) > 1e-9 * max(abs(v), abs(d[key]), 1e-12) + 1e-24:
                raise CorrelationError(f"第 {n} 行：{a}.{r['comp_a']}–{b}.{r['comp_b']} 重复且数值不一致")
            d[key] = v
    out = []
    for sid, bl in order.items():
        k = 3 * len(bl)
        M = np.full((k, k), np.nan)
        for (a, ca, b, cb), v in per[sid].items():
            M[3 * bl.index(a) + ca, 3 * bl.index(b) + cb] = v
        # an unspecified off-block entry means zero covariance; a missing entry inside a baseline's own block is an error
        for i, a in enumerate(bl):
            blk = M[3 * i:3 * i + 3, 3 * i:3 * i + 3]
            if np.isnan(blk).any():
                if not np.isnan(blk).all():
                    raise CorrelationError(f"session {sid}: 基线 {a} 的自身 3×3 块不完整")
        out.append({"session": sid, "baselines": bl, "matrix": M, "csv": True})
    return out


def parse_session_covariance(text: str, fmt: str = "auto") -> List[Dict[str, Any]]:
    """Parse a session-covariance file → ``[{session, baselines, matrix}]`` (``matrix`` may hold NaN = not given)."""
    fmt = (fmt or "auto").lower()
    if fmt == "auto":
        fmt = "json" if text.lstrip("\ufeff").lstrip().startswith(("{", "[")) else "csv"
    if fmt == "json":
        return _from_json(text)
    if fmt == "csv":
        return _from_csv(text)
    raise CorrelationError(f"未知格式 {fmt!r}（json / csv）")


def attach_session_covariance(rows: Sequence[Mapping[str, Any]], sessions: Sequence[Mapping[str, Any]]
                              ) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Write the session covariances onto GNSS baseline rows (``session``, ``cross_cov``, missing ``cov``).

    Own blocks given in the file must agree with the rows' ``cov``; a baseline without ``cov`` takes it from the file.
    Returns the new rows and a summary.  A session with one baseline only sets that baseline's covariance.
    """
    out = [dict(r) for r in rows]
    by_id = {str(r.get("id")): i for i, r in enumerate(out) if str(r.get("kind") or r.get("type") or "") == "gnss3d"}
    n_pairs = 0
    names: List[str] = []
    for s in sessions:
        bl = list(s["baselines"])
        miss = [b for b in bl if b not in by_id]
        if miss:
            raise CorrelationError(f"session {s['session']}: 工程中没有基线 " + ", ".join(miss))
        M = np.asarray(s["matrix"], dtype=float)
        covs: List[np.ndarray] = []
        for i, b in enumerate(bl):
            blk = M[3 * i:3 * i + 3, 3 * i:3 * i + 3]
            row = out[by_id[b]]
            own = row.get("cov")
            if np.isnan(blk).any():
                if own is None:
                    raise CorrelationError(f"基线 {b}: 文件没有自身 3×3 块，工程里也没有 cov")
                c = _cov_from_flat(own)
            else:
                c = blk
                if own is not None and not np.allclose(_cov_from_flat(own), c, rtol=1e-4, atol=1e-18 + 1e-4 * np.abs(c).max()):
                    raise CorrelationError(f"基线 {b}: 文件中的自身协方差与工程 cov 不一致（先核对来源，不静默覆盖）")
                row["cov"] = [float(c[0, 0]), float(c[0, 1]), float(c[0, 2]), float(c[1, 1]), float(c[1, 2]), float(c[2, 2])]
            covs.append(c)
        for i in range(len(bl)):
            out[by_id[bl[i]]]["session"] = str(s["session"])
        # clear previous cross blocks of the listed baselines inside this session, then write the new ones
        for i in range(len(bl)):
            row = out[by_id[bl[i]]]
            row["cross_cov"] = {k: v for k, v in (row.get("cross_cov") or {}).items() if k not in bl}
        for i in range(len(bl)):
            for j in range(i):
                blk = M[3 * i:3 * i + 3, 3 * j:3 * j + 3]
                if np.isnan(blk).all() or not np.any(blk):
                    continue
                if np.isnan(blk).any():
                    blk = np.where(np.isnan(blk), M[3 * j:3 * j + 3, 3 * i:3 * i + 3].T, blk)
                if np.isnan(blk).any():
                    raise CorrelationError(f"session {s['session']}: {bl[i]}–{bl[j]} 的交叉块不完整")
                out[by_id[bl[i]]].setdefault("cross_cov", {})[bl[j]] = [float(v) for v in blk.reshape(-1)]
                n_pairs += 1
        names.append(str(s["session"]))
    for r in out:
        if not r.get("cross_cov"):
            r.pop("cross_cov", None)
    # joint positive-definiteness of every correlated group
    gl = [r for r in out if str(r.get("kind") or r.get("type") or "") == "gnss3d"]
    ids = [str(r.get("id")) for r in gl]
    covs_all = [_cov_from_flat(r["cov"]) for r in gl]
    blocks = cross_blocks_from_rows(gl, ids)
    check_session_psd(covs_all, blocks, ids)
    return out, {"sessions": names, "n_sessions": len(names), "n_cross_blocks": n_pairs}


def _cov_from_flat(c: Any) -> np.ndarray:
    a = np.asarray(c, dtype=float).reshape(-1)
    if a.size == 6:
        return np.array([[a[0], a[1], a[2]], [a[1], a[3], a[4]], [a[2], a[4], a[5]]])
    return a.reshape(3, 3)
