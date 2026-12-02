"""往返 / 对向 / 重复观测：配对识别、较差统计、超限标记，以及“取均值入平差”与“逐条入平差”两种处理。

适用的观测族（``families``）：

* ``distance``：平面距离（同一对点，不分方向）。往 = 第一条的方向，返 = 反方向；同方向多条是重复测量。
* ``leveling``：水准高差。同一对点，反向观测的高差取负号后与正向同号（``signed``），往返不符值 = dh往 + dh返。
* ``trig``：对向三角高程。由带天顶距 ``zenith_deg``、仪器高 ``hi_m``、觇标高 ``ht_m`` 的斜距行算出高差
  （与 :mod:`ctrlnet.edm_pair` 同一个精确球面公式，含折光系数 k）。它们按高差观测进入水准分量。

**不预设限差**：``tolerance`` 没有给就只统计较差，不标记超限。给了才判：``{"leveling": {"grade": "4"}}``（k·√L，
:data:`ctrlnet.closures.LEVELING_GRADES`）、``{"trig": {"grade": "四等"}}``（表 4.3.2 对向较差 40√D / 60√D，
:func:`ctrlnet.edm.trig_row`）、``{"distance": {"grade": "三等", "instrument_mm": 10}}``（表 3.3.16 往返 2(a+b·D) 与单程测回较差，
:func:`ctrlnet.edm.ranging_check`），或手填 ``{"mm_per_sqrt_km": x}`` / ``{"fixed_mm": x}`` / ``{"a_mm": a, "b_mm_per_km": b, "factor": 2}``。

**两种平差方式**

* ``individual``（默认）逐条入平差：每个观测是独立观测，权由自己的先验精度决定。距离、水准行不改动（结果与不用本功能完全一样）；
  ``trig`` 族每条单向观测生成一条高差观测。
* ``mean`` 取均值后入平差：同一组观测替换为一条等权平均观测。

**随机模型**。设一组 n 个（同号化后的）观测，各自先验标准差 σ_i，平均值 m = (Σ v_i)/n 的方差

    Var(m) = [ Σ σ_i² + Σ_{i≠j} c_ij ] / n²

* 独立（默认，``correlation = 0``）：c_ij = 0，σ_i 都相同时 Var(m) = σ²/n（均值方差减半 ⇔ n = 2）。
* ``correlation = ρ``（0 ≤ ρ < 1）：c_ij = ρ·σ_i·σ_j。重复观测共有的误差（同一标尺零点、同一仪器常数）不会被平均掉，
  n 很大时方差只降到 ρσ²。
* 距离的 ``correlation = "scale"``：只有比例项 b·D 完全相关，固定项 a 独立：c_ij = (b_i·D_i)(b_j·D_j)。
* 对向三角高程：距离、天顶距、仪器高、觇标高独立；折光系数的误差 σ_k 在对向观测之间的相关系数 ``k_correlation``（γ）。
  往、返两个方向对 dh_AB 的 k 项符号相反，所以 γ = 1 时对向平均抵消折光误差，γ = 0 时按独立处理。

``individual`` 方式里每条观测按独立处理（平差引擎的权阵是对角阵）：``correlation``、``k_correlation`` 在这个方式下不起作用，
结果里 ``notes`` 会明说。若重复观测确有相关，请用 ``mean`` 并设置相应相关系数。

两种方式的 σ̂0² 都应在模型正确时接近 1；``mean`` 不含组内冗余（重复观测间的较差只出现在统计里，不进 σ̂0²）。
"""
from __future__ import annotations

import copy
import hashlib
import json
from math import sqrt
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

REPEATS_VERSION = 1
MODES = ("individual", "mean")
FAMILIES = ("distance", "leveling", "trig")
DEFAULT_FAMILIES = ("distance", "leveling")
EPS = 1e-9
DEFAULT_REFRACTION_K = 0.13
EARTH_RADIUS_M = 6371000.0
ARCSEC = 4.84813681109536e-06


class RepeatsError(ValueError):
    """Bad repeats settings or data (messages are Chinese, shown to the user)."""


def _num(v: Any, label: str, *, lo: Optional[float] = None, hi: Optional[float] = None, hi_open: bool = False) -> float:
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise RepeatsError(f"{label} 须为数值") from None
    if x != x or x in (float("inf"), float("-inf")):
        raise RepeatsError(f"{label} 须为有限数")
    if lo is not None and x < lo:
        raise RepeatsError(f"{label} 不能小于 {lo:g}")
    if hi is not None and (x >= hi if hi_open else x > hi):
        raise RepeatsError(f"{label} 须{'小于' if hi_open else '不大于'} {hi:g}")
    return x


def _pairs(raw: Any, label: str) -> Optional[List[List[str]]]:
    if raw in (None, "", []):
        return None
    out = []
    for p in raw:
        if not isinstance(p, (list, tuple)) or len(p) != 2:
            raise RepeatsError(f"{label} 每项须是 [点A, 点B]")
        out.append(sorted([str(p[0]), str(p[1])]))
    return out


def normalize_settings(raw: Optional[Mapping[str, Any]]) -> Optional[Dict[str, Any]]:
    """Validated canonical settings (also the cache key); ``None`` when no repeats handling is requested."""
    if raw in (None, "", {}):
        return None
    if not isinstance(raw, Mapping):
        raise RepeatsError("repeats 设置须是对象")
    unknown = sorted(set(raw) - {"version", "mode", "families", "correlation", "merge_same_direction", "merge_opposite", "include_pairs",
                                 "exclude_pairs", "exclude_rows", "tolerance", "trig"})
    if unknown:
        raise RepeatsError("repeats 里有不认识的设置：" + "、".join(unknown))
    mode = str(raw.get("mode") or "individual").strip().lower()
    if mode not in MODES:
        raise RepeatsError("repeats.mode 只能是 individual（逐条入平差）或 mean（取均值入平差）")
    fam_raw = raw.get("families")
    fams = list(DEFAULT_FAMILIES) if fam_raw in (None, "") else [str(f).strip().lower() for f in (fam_raw if isinstance(fam_raw, (list, tuple)) else [fam_raw])]
    bad = [f for f in fams if f not in FAMILIES]
    if bad or not fams:
        raise RepeatsError("families 只能取 " + "、".join(FAMILIES))
    fams = [f for f in FAMILIES if f in fams]
    corr = raw.get("correlation", 0.0)
    if isinstance(corr, str) and corr.strip().lower() == "scale":
        corr = "scale"
    else:
        corr = _num(0.0 if corr in (None, "") else corr, "correlation", lo=0.0, hi=1.0, hi_open=True)
    trig_raw = dict(raw.get("trig") or {})
    t_unknown = sorted(set(trig_raw) - {"refraction_k", "sigma_zenith_arcsec", "sigma_instrument_mm", "sigma_target_mm", "sigma_k",
                                       "k_correlation", "radius_m"})
    if t_unknown:
        raise RepeatsError("trig 里有不认识的设置：" + "、".join(t_unknown))
    trig: Dict[str, Any] = {}
    if "trig" in fams:
        if trig_raw.get("sigma_zenith_arcsec") in (None, ""):
            raise RepeatsError("对向三角高程需要天顶距先验精度 trig.sigma_zenith_arcsec（″）；不预设")
        trig = {"refraction_k": _num(trig_raw.get("refraction_k", DEFAULT_REFRACTION_K), "trig.refraction_k", lo=0.0, hi=1.0, hi_open=True),
                "sigma_zenith_arcsec": _num(trig_raw["sigma_zenith_arcsec"], "trig.sigma_zenith_arcsec", lo=0.0),
                "sigma_instrument_mm": _num(trig_raw.get("sigma_instrument_mm", 0.0), "trig.sigma_instrument_mm", lo=0.0),
                "sigma_target_mm": _num(trig_raw.get("sigma_target_mm", 0.0), "trig.sigma_target_mm", lo=0.0),
                "sigma_k": _num(trig_raw.get("sigma_k", 0.0), "trig.sigma_k", lo=0.0),
                "k_correlation": _num(trig_raw.get("k_correlation", 0.0), "trig.k_correlation", lo=0.0, hi=1.0),
                "radius_m": _num(trig_raw.get("radius_m", EARTH_RADIUS_M), "trig.radius_m", lo=1.0)}
    tol_raw = dict(raw.get("tolerance") or {})
    bad_t = sorted(set(tol_raw) - set(FAMILIES))
    if bad_t:
        raise RepeatsError("tolerance 只能给 " + "、".join(FAMILIES) + "，收到：" + "、".join(bad_t))
    tol: Dict[str, Any] = {}
    for fam, spec in tol_raw.items():
        if spec in (None, {}):
            continue
        if not isinstance(spec, Mapping):
            raise RepeatsError(f"tolerance.{fam} 须是对象")
        tol[fam] = _check_tolerance(fam, dict(spec))
    return {
        "version": REPEATS_VERSION, "mode": mode, "families": fams, "correlation": corr,
        "merge_same_direction": bool(raw.get("merge_same_direction", True)),
        "merge_opposite": bool(raw.get("merge_opposite", True)),
        "include_pairs": _pairs(raw.get("include_pairs"), "include_pairs"),
        "exclude_pairs": _pairs(raw.get("exclude_pairs"), "exclude_pairs") or [],
        "exclude_rows": sorted(str(x) for x in (raw.get("exclude_rows") or [])),
        "tolerance": tol, "trig": trig,
    }


def _check_tolerance(fam: str, spec: Dict[str, Any]) -> Dict[str, Any]:
    from .closures import LEVELING_GRADES
    from .edm import RANGING_GRADES, TRIG_GRADES
    keys = set(spec)
    if "mm_per_sqrt_km" in keys and fam in ("leveling", "trig"):
        return {"mm_per_sqrt_km": _num(spec["mm_per_sqrt_km"], f"tolerance.{fam}.mm_per_sqrt_km", lo=1e-12)}
    if fam == "leveling" and "grade" in keys:
        g = str(spec["grade"]).strip()
        g = {"二等": "2", "三等": "3", "四等": "4"}.get(g, g)
        if g not in LEVELING_GRADES:
            raise RepeatsError(f"水准等级 {spec['grade']!r} 无法识别（二 / 三 / 四等，或 2 / 3 / 4）")
        return {"grade": g}
    if fam == "trig" and "grade" in keys:
        if str(spec["grade"]).strip() not in TRIG_GRADES:
            raise RepeatsError(f"三角高程等级 {spec['grade']!r} 无法识别（四等 / 五等）")
        return {"grade": TRIG_GRADES[str(spec["grade"]).strip()]}
    if fam == "distance":
        if "grade" in keys:
            g = RANGING_GRADES.get(str(spec["grade"]).strip())
            if g is None:
                raise RepeatsError(f"测距等级 {spec['grade']!r} 无法识别（三等 / 四等 / 一级 / 二级 / 三级）")
            out: Dict[str, Any] = {"grade": g, "instrument_mm": spec.get("instrument_mm", 10)}
            _ranging = __import__("ctrlnet.edm", fromlist=["ranging_row"]).ranging_row
            try:
                _ranging(g, out["instrument_mm"])
            except Exception as exc:
                raise RepeatsError(str(exc)) from exc
            return out
        if "fixed_mm" in keys:
            return {"fixed_mm": _num(spec["fixed_mm"], "tolerance.distance.fixed_mm", lo=1e-12)}
        if "a_mm" in keys and "b_mm_per_km" in keys:
            return {"a_mm": _num(spec["a_mm"], "tolerance.distance.a_mm", lo=0.0),
                    "b_mm_per_km": _num(spec["b_mm_per_km"], "tolerance.distance.b_mm_per_km", lo=0.0),
                    "factor": _num(spec.get("factor", 2.0), "tolerance.distance.factor", lo=1e-12)}
    raise RepeatsError(f"tolerance.{fam} 须给 grade，或手填限差（水准/三角高程 mm_per_sqrt_km；距离 fixed_mm 或 a_mm+b_mm_per_km）")


def settings_key(settings: Optional[Mapping[str, Any]]) -> Optional[str]:
    return None if settings is None else json.dumps(settings, sort_keys=True, ensure_ascii=False)


# ---- 观测抽取 -----------------------------------------------------------------------------------
def _kind(row: Mapping[str, Any]) -> str:
    from .store import _observation_kind
    return _observation_kind(row)


def _ends(row: Mapping[str, Any]) -> Tuple[str, str]:
    return str(row.get("from", row.get("frm"))), str(row.get("to"))


def _distance_sigma(row: Mapping[str, Any], value: float) -> float:
    from .model import Distance
    d = Distance("a", "b", a=float(row.get("a_m", row.get("a", 0.002))), b_ppm=float(row.get("b_ppm", 2.0)),
                 sigma_model=str(row.get("sigma_model") or "quadrature"))
    return float(d.sigma(value))


def _leveling_sigma(row: Mapping[str, Any]) -> float:
    from .leveling import HeightDifference
    kw: Dict[str, Any] = {}
    if row.get("sigma_mm") is not None:
        kw["sigma_mm"] = float(row["sigma_mm"])
    if row.get("length_km") is not None:
        kw["length_km"] = float(row["length_km"])
        kw["sigma_per_km_mm"] = float(row.get("sigma_per_km_mm") or 1.0)
    if row.get("n_stations") is not None:
        kw["n_stations"] = int(row["n_stations"])
        kw["sigma_per_station_mm"] = float(row.get("sigma_per_station_mm") or 1.0)
    return float(HeightDifference("a", "b", float(row.get("value_m", 0.0)), **kw).sigma)


class _Item:
    """One observation expressed on the A→B orientation of its group."""
    __slots__ = ("id", "row", "sign", "value", "sigma", "extra")

    def __init__(self, id_: str, row: Mapping[str, Any], sign: int, value: float, sigma: float, extra: Optional[Dict[str, Any]] = None):
        self.id, self.row, self.sign, self.value, self.sigma, self.extra = id_, row, sign, value, sigma, extra or {}


def _skip_pair(settings: Mapping[str, Any], a: str, b: str) -> bool:
    pair = sorted([a, b])
    inc = settings.get("include_pairs")
    return (inc is not None and pair not in inc) or pair in settings.get("exclude_pairs", [])


def _group_rows(rows: Sequence[Mapping[str, Any]], settings: Mapping[str, Any], fam: str, unpaired: List[Dict[str, Any]],
                make_item) -> List[Dict[str, Any]]:
    """Group observations by unordered point pair; groups of one are not repeats."""
    groups: Dict[frozenset, Dict[str, Any]] = {}
    order: List[frozenset] = []
    excluded = set(settings.get("exclude_rows") or [])
    for r in rows:
        rid = str(r.get("id"))
        a, b = _ends(r)
        if rid in excluded or _skip_pair(settings, a, b):
            continue
        key = frozenset((a, b))
        if key not in groups:
            groups[key] = {"family": fam, "A": a, "B": b, "items": []}
            order.append(key)
        g = groups[key]
        sign = 1 if (a, b) == (g["A"], g["B"]) else -1
        try:
            item = make_item(r, sign, g)
        except RepeatsError as exc:
            unpaired.append({"family": fam, "rows": [rid], "pair": [a, b], "reason": str(exc)})
            continue
        g["items"].append(item)
    out = []
    for key in order:
        g = groups[key]
        items: List[_Item] = g["items"]
        if not settings.get("merge_same_direction", True) and not settings.get("merge_opposite", True):
            continue
        fwd = [i for i in items if i.sign > 0]
        back = [i for i in items if i.sign < 0]
        if not settings.get("merge_opposite", True) and fwd and back:
            items = fwd if len(fwd) >= len(back) else back
            fwd, back = ([i for i in items if i.sign > 0], [i for i in items if i.sign < 0])
        if not settings.get("merge_same_direction", True) and (len(fwd) > 1 or len(back) > 1):
            items = ([fwd[0]] if fwd else []) + ([back[0]] if back else [])
            fwd, back = ([i for i in items if i.sign > 0], [i for i in items if i.sign < 0])
        if len(items) < 2:
            continue
        g["items"], g["fwd"], g["back"] = items, fwd, back
        out.append(g)
    return out


def _mean_var(items: Sequence[_Item], settings: Mapping[str, Any], fam: str, mean_len_m: Optional[float] = None,
              k_cov: Optional[Sequence[float]] = None) -> Tuple[float, float]:
    """(mean, variance of the mean) of equally weighted signed values, see the module docstring."""
    n = len(items)
    mean = sum(i.value * 1.0 for i in items) / n
    var = sum(i.sigma ** 2 for i in items)
    corr = settings.get("correlation", 0.0)
    if fam == "distance" and corr == "scale":
        s = [float(i.extra.get("scale_part", 0.0)) for i in items]
        var += sum(s[a] * s[b] for a in range(n) for b in range(n) if a != b)
    elif corr != "scale" and corr:
        var += sum(corr * items[a].sigma * items[b].sigma for a in range(n) for b in range(n) if a != b)
    if k_cov is not None:  # signed k contributions (m): fully/partially common refraction term
        g = float(settings["trig"]["k_correlation"])
        var += sum(k * k for k in k_cov) + sum(g * k_cov[a] * k_cov[b] for a in range(n) for b in range(n) if a != b)
    return mean, var / (n * n)


# ---- 三角高程 -----------------------------------------------------------------------------------
def _trig_dh(row: Mapping[str, Any], h_from: float, k: float, radius: float) -> float:
    from .reduction import slope_to_arc
    S = row.get("_raw_m")
    red = slope_to_arc(S, radius_m=radius, h_inst_m=h_from + float(row["hi_m"]), zenith_deg=float(row["zenith_deg"]), refraction_k=k)
    return red["dh_m"] - float(row["ht_m"]) + float(row["hi_m"])


def _raw_distance(row: Mapping[str, Any]) -> Optional[float]:
    red = ((row.get("metadata") or {}).get("reduction") or {})
    v = red.get("raw_value_m", row.get("value_m"))
    return None if v is None else float(v)


def _trig_sigma_parts(row: Mapping[str, Any], dh_row: Mapping[str, Any], t: Mapping[str, Any]) -> Tuple[float, float]:
    """(σ without the refraction term [m], signed refraction-term std [m]) of one one-way trig height difference."""
    from .leveling import TrigHeight
    S = float(dh_row["_raw_m"])
    th = TrigHeight(
        "a", "b", slope_distance=S, zenith_deg=float(row["zenith_deg"]), instrument_height=float(row["hi_m"]),
        target_height=float(row["ht_m"]), k=float(t["refraction_k"]), R=float(t["radius_m"]),
        sigma_zenith_arcsec=float(row.get("sigma_zenith_arcsec", t["sigma_zenith_arcsec"])),
        sigma_slope_mm=_distance_sigma(row, S) * 1000.0,
        sigma_instrument_mm=float(row.get("sigma_instrument_mm", t["sigma_instrument_mm"])),
        sigma_target_mm=float(row.get("sigma_target_mm", t["sigma_target_mm"])),
        sigma_k=float(t["sigma_k"]) or None)
    comp = th.sigma_components()
    k_part = comp.get("k", 0.0)
    return sqrt(sum(v * v for n_, v in comp.items() if n_ != "k")), k_part


# ---- 统计与限差 -----------------------------------------------------------------------------------
def _tol_leveling(spec: Mapping[str, Any]) -> Tuple[float, str]:
    from .closures import LEVELING_GRADES, GRADE_NAMES
    if "grade" in spec:
        return LEVELING_GRADES[spec["grade"]], f"{GRADE_NAMES[spec['grade']]}水准 {LEVELING_GRADES[spec['grade']]:g}√L mm（平原，往返较差 / 附合 / 环线同栏）"
    return float(spec["mm_per_sqrt_km"]), f"手填 {spec['mm_per_sqrt_km']:g}√L mm"


def _judge(value: float, limit: Optional[float], source: str, **extra: Any) -> Dict[str, Any]:
    ok = None if limit is None else abs(value) <= limit + EPS
    return dict({"value_mm": value, "limit_mm": limit, "ok": ok, "source": source}, **extra)


def _stats_group(g: Dict[str, Any], settings: Mapping[str, Any]) -> Dict[str, Any]:
    fam = g["family"]
    items: List[_Item] = g["items"]
    fwd, back = g["fwd"], g["back"]
    tol = (settings.get("tolerance") or {}).get(fam)
    vals = [i.value for i in items]
    st: Dict[str, Any] = {"n": len(items), "n_forward": len(fwd), "n_back": len(back),
                          "spread_mm": (max(vals) - min(vals)) * 1000.0 if fam != "distance" else (max(vals) - min(vals)) * 1000.0}
    mf = sum(i.value for i in fwd) / len(fwd) if fwd else None
    mb = sum(i.value for i in back) / len(back) if back else None
    if mf is not None and mb is not None:
        st["opposite_diff_mm"] = (mf - mb) * 1000.0   # distance: 往 − 返；高差：dh往 + dh返（返已取负号）
    checks: Dict[str, Any] = {}
    if fam == "distance":
        D_km = sum(vals) / len(vals) / 1000.0
        st["length_km"] = D_km
        if tol is not None:
            if "grade" in tol:
                from .edm import ranging_check
                a_mm = sum(float(i.row.get("a_m", i.row.get("a", 0.002))) for i in items) / len(items) * 1000.0
                b = sum(float(i.row.get("b_ppm", 2.0)) for i in items) / len(items)
                spec = {"name": f"{g['A']}–{g['B']}", "grade": tol["grade"], "instrument_mm": tol.get("instrument_mm", 10),
                        "a_mm": a_mm, "b_mm_per_km": b, "forward_sets": [i.value for i in fwd]}
                if back:
                    spec["back_sets"] = [i.value for i in back]
                try:
                    res = ranging_check(spec)
                except Exception as exc:
                    raise RepeatsError(str(exc)) from exc
                for name in ("set_diff_forward", "set_diff_back", "round_trip"):
                    c = res["checks"].get(name)
                    if c is not None and (c.get("ok") is not None or c.get("limit") is not None):
                        checks[name] = _judge(c["value"] if c.get("value") is not None else 0.0, c.get("limit"),
                                              f"GB 50026-2020 表 3.3.16 {res['grade']}{res['instrument']}", note=c.get("note"))
                        if c.get("value") is None:
                            checks[name].update(value_mm=None, ok=None)
                st["a_mm"], st["b_mm_per_km"] = a_mm, b
            elif "fixed_mm" in tol:
                checks["spread"] = _judge(st["spread_mm"], tol["fixed_mm"], f"手填 {tol['fixed_mm']:g} mm")
            else:
                lim = tol["factor"] * (tol["a_mm"] + tol["b_mm_per_km"] * D_km)
                value = st.get("opposite_diff_mm")
                checks["round_trip"] = _judge(value if value is not None else 0.0, lim,
                                              f"手填 {tol['factor']:g}(a+b·D)，a={tol['a_mm']:g} mm，b={tol['b_mm_per_km']:g} mm/km")
                if value is None:
                    checks["round_trip"].update(value_mm=None, ok=None, note="只有单向观测，无法判往返较差")
    elif fam == "leveling":
        lens = [float(i.row["length_km"]) for i in items if i.row.get("length_km") is not None]
        L = sum(lens) / len(lens) if lens else None
        st["length_km"] = L
        if tol is not None:
            k, src = _tol_leveling(tol)
            if L is None:
                checks["opposite" if back else "spread"] = _judge(0.0, None, src, note="观测行没有 length_km，无法算 k√L")
                checks["opposite" if back else "spread"].update(value_mm=None)
            else:
                lim = k * sqrt(L)
                if back and "opposite_diff_mm" in st:
                    checks["opposite"] = _judge(st["opposite_diff_mm"], lim, src)
                if len(fwd) > 1 or len(back) > 1 or not back:
                    checks["spread"] = _judge(st["spread_mm"], lim, src)
    else:  # trig
        D_km = sum(i.extra["raw_m"] for i in items) / len(items) / 1000.0
        st["length_km"] = D_km
        if tol is not None:
            if "grade" in tol:
                from .edm import trig_row
                k = trig_row(tol["grade"])["reciprocal_k"]
                src = f"GB 50026-2020 表 4.3.2 {tol['grade']}对向较差 {k:g}√D mm"
            else:
                k, src = float(tol["mm_per_sqrt_km"]), f"手填 {tol['mm_per_sqrt_km']:g}√D mm"
            lim = k * sqrt(D_km)
            if back and "opposite_diff_mm" in st:
                checks["opposite"] = _judge(st["opposite_diff_mm"], lim, src)
            else:
                checks["opposite"] = _judge(0.0, lim, src, note="只有单向观测，无法判对向较差（表 4.3.2 观测方式要求对向）")
                checks["opposite"].update(value_mm=None, ok=None)
    st["checks"] = checks
    judged = [c for c in checks.values() if c.get("ok") is not None]
    st["flagged"] = None if not judged else any(c["ok"] is False for c in judged)
    st["tolerance_enabled"] = tol is not None
    return st


# ---- 主入口 ---------------------------------------------------------------------------------------
def load_context(project_path: Any, scenario_id: Optional[str]) -> Tuple[List[Dict[str, Any]], Dict[str, Dict[str, Any]]]:
    from .store import _resolve_project_id, _resolve_scenario_id, connect, get_scenario, load_project
    sid = scenario_id
    if sid is None:
        conn = connect(project_path)
        try:
            conn.execute("BEGIN")
            sid = _resolve_scenario_id(conn, None, _resolve_project_id(conn, None))
        finally:
            conn.close()
    rows = [dict(r) for r in get_scenario(project_path, sid)["observations"] if r.get("enabled", True)]
    proj = load_project(project_path)
    pts = {str(p["name"]): p for p in proj["points"]}
    return rows, pts


def trig_fingerprint(context: Tuple[List[Dict[str, Any]], Dict[str, Dict[str, Any]]]) -> str:
    """Hash of everything a trig height difference depends on that the snapshot payload does not carry."""
    rows, pts = context
    keep = []
    for r in rows:
        if _kind(r) == "distance" and r.get("zenith_deg") is not None:
            keep.append([r.get("id"), _ends(r), r.get("value_m"), r.get("zenith_deg"), r.get("hi_m"), r.get("ht_m"), _raw_distance(r),
                         r.get("a_m", r.get("a")), r.get("b_ppm"), r.get("sigma_zenith_arcsec"), r.get("sigma_instrument_mm"),
                         r.get("sigma_target_mm")])
    heights = {n: [p.get("elevation_m"), p.get("fixed"), (p.get("metadata") or {}).get("fixed_h"), (p.get("metadata") or {}).get("sigma_h_m")]
               for n, p in sorted(pts.items())}
    return hashlib.sha256(json.dumps([keep, heights], sort_keys=True, default=str).encode("utf-8")).hexdigest()[:16]


def analyze(payload: Mapping[str, Any], settings: Mapping[str, Any], *, context: Any = None) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], Dict[str, Any]]:
    """(groups, unpaired, context): groups carry items (internal) plus the public ``stats``."""
    unpaired: List[Dict[str, Any]] = []
    groups: List[Dict[str, Any]] = []
    obs = [r for r in payload["observations"] if r.get("enabled", True)]
    fams = settings["families"]
    ctx: Dict[str, Any] = {}
    if "distance" in fams:
        rows = [r for r in obs if _kind(r) == "distance" and r.get("value_m") is not None]

        def mk(r, sign, g):
            v = float(r["value_m"])
            s = _distance_sigma(r, v)
            scale = 0.0
            if settings.get("correlation") == "scale":
                scale = _distance_sigma(dict(r, a_m=0.0, a=0.0), v)  # the proportional part alone
            return _Item(str(r.get("id")), r, sign, v, s, {"scale_part": scale})
        groups += _group_rows(rows, settings, "distance", unpaired, mk)
    if "leveling" in fams:
        rows = [r for r in obs if _kind(r) == "leveling" and r.get("value_m") is not None]

        def ml(r, sign, g):
            try:
                s = _leveling_sigma(r)
            except Exception as exc:
                raise RepeatsError(f"水准行精度不完整：{exc}") from exc
            return _Item(str(r.get("id")), r, sign, sign * float(r["value_m"]), s)
        groups += _group_rows(rows, settings, "leveling", unpaired, ml)
    if "trig" in fams:
        if context is None:
            raise RepeatsError("对向三角高程需要工程文件的原始观测行（天顶距、仪器高、觇标高不在快照里）：调用方须先 load_context")
        srows, spts = context
        ctx["points"], ctx["stored_rows"] = spts, srows
        t = settings["trig"]
        rows = [r for r in srows if _kind(r) == "distance" and r.get("zenith_deg") is not None and r.get("value_m") is not None]

        def mt(r, sign, g):
            miss = [k for k in ("hi_m", "ht_m") if r.get(k) is None]
            if miss:
                raise RepeatsError("缺" + "、".join(miss) + "（不当作 0 处理）")
            S = _raw_distance(r)
            a, b = _ends(r)
            h = float((spts.get(a) or {}).get("elevation_m") or 0.0)
            rr = dict(r, _raw_m=S)
            try:
                dh = _trig_dh(rr, h, t["refraction_k"], t["radius_m"])
                sig, kpart = _trig_sigma_parts(r, rr, t)
            except Exception as exc:
                raise RepeatsError(f"归算失败：{exc}") from exc
            # one-way observation measured from `a` to `b`; signed onto the group's A->B orientation
            return _Item(str(r.get("id")), r, sign, sign * dh, sig, {"raw_m": S, "dh_oneway": dh, "k_part": sign * kpart})
        tgroups = _group_rows(rows, dict(settings, merge_opposite=True, merge_same_direction=True), "trig", unpaired, mt)
        # singles of the trig family still become height differences (see apply), so keep them in ctx
        ctx["trig_all"] = rows
        groups += tgroups
    for g in groups:
        g["stats"] = _stats_group(g, settings)
    return groups, unpaired, ctx


def _public_group(g: Mapping[str, Any], settings: Mapping[str, Any], gid: str, merged: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    items: List[_Item] = g["items"]
    out = {"id": gid, "family": g["family"], "pair": [g["A"], g["B"]], "rows": [i.id for i in items],
           "forward_rows": [i.id for i in g["fwd"]], "back_rows": [i.id for i in g["back"]], "stats": g["stats"]}
    if merged is not None:
        out["merged"] = dict(merged)
    return out


def apply(payload: Mapping[str, Any], settings: Mapping[str, Any], *, context: Any = None) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Return ``(new_payload, report)``. ``settings`` come from :func:`normalize_settings`."""
    groups, unpaired, ctx = analyze(payload, settings, context=context)
    mode = settings["mode"]
    new = copy.deepcopy(dict(payload))
    obs: List[Dict[str, Any]] = [dict(o) for o in new["observations"]]
    by_id = {str(o.get("id")): idx for idx, o in enumerate(obs)}
    drop: set = set()
    replace: Dict[str, Dict[str, Any]] = {}
    extra_lv: List[Dict[str, Any]] = []
    notes: List[str] = []
    pub: List[Dict[str, Any]] = []
    t = settings.get("trig") or {}
    corr = settings["correlation"]
    if mode == "individual" and (corr not in (0, 0.0)):
        notes.append("individual 方式把每条观测当作独立观测（平差引擎的权阵是对角阵），correlation 在这个方式下不起作用；"
                     "重复观测确有相关时请用 mean")
    if mode == "individual" and t and t.get("k_correlation"):
        notes.append("individual 方式不使用 trig.k_correlation（每条单向观测独立）")
    if t and not (t["sigma_instrument_mm"] or t["sigma_target_mm"] or t["sigma_k"]):
        notes.append("三角高程精度只含距离（观测行 a_m、b_ppm）与天顶距（trig.sigma_zenith_arcsec）；仪器高、觇标高、折光系数的标准差未给，按 0 计")
    for n, g in enumerate(groups, 1):
        gid = f"G{n}"
        items: List[_Item] = g["items"]
        merged = None
        if mode == "mean":
            fam = g["family"]
            k_cov = [i.extra["k_part"] for i in items] if fam == "trig" and t.get("sigma_k") else None
            mean, var = _mean_var(items, settings, fam, k_cov=k_cov)
            sig1 = sum(i.sigma for i in items) / len(items)
            first = items[0]
            sigma_mean = sqrt(var)
            if fam == "distance":
                r0 = dict(first.row)
                s_at = _distance_sigma(r0, mean)
                lam = sigma_mean / s_at if s_at > 0 else 1.0
                r0.update(id=f"{first.id}~mean{len(items)}", value_m=mean,
                          a_m=float(r0.get("a_m", r0.get("a", 0.002))) * lam, b_ppm=float(r0.get("b_ppm", 2.0)) * lam)
                r0.pop("a", None)
                r0["repeat_of"] = [i.id for i in items]
                replace[first.id] = r0
                drop |= {i.id for i in items[1:]}
                merged = {"id": r0["id"], "value": mean, "sigma_mm": sigma_mean * 1000.0, "factor": (sigma_mean / sig1) if sig1 else None}
            elif fam == "leveling":
                r0 = dict(first.row)
                a, b = _ends(r0)
                orient = 1 if (a, b) == (g["A"], g["B"]) else -1
                r0.update(id=f"{first.id}~mean{len(items)}", value_m=orient * mean, sigma_mm=sigma_mean * 1000.0)
                r0["repeat_of"] = [i.id for i in items]
                replace[first.id] = r0
                drop |= {i.id for i in items[1:]}
                merged = {"id": r0["id"], "value": mean, "sigma_mm": sigma_mean * 1000.0, "factor": (sigma_mean / sig1) if sig1 else None}
            else:
                r0 = {"type": "leveling", "id": f"{g['A']}-{g['B']}~trig{len(items)}", "from": g["A"], "to": g["B"],
                      "value_m": mean, "sigma_mm": sigma_mean * 1000.0, "enabled": True, "source": "trig",
                      "repeat_of": [i.id for i in items]}
                extra_lv.append(r0)
                merged = {"id": r0["id"], "value": mean, "sigma_mm": sigma_mean * 1000.0, "factor": (sigma_mean / sig1) if sig1 else None}
        pub.append(_public_group(g, settings, gid, merged))
    # trig family: every one-way observation that is not part of a merged group (single, or individual mode) becomes a row
    if "trig" in settings["families"]:
        merged_ids = {i.id for g in groups if g["family"] == "trig" for i in g["items"]} if mode == "mean" else set()
        t_unpaired = {u["rows"][0] for u in unpaired if u["family"] == "trig"}
        for r in ctx.get("trig_all", []):
            rid = str(r.get("id"))
            if rid in merged_ids or rid in t_unpaired or rid in set(settings.get("exclude_rows") or []):
                continue
            a, b = _ends(r)
            if _skip_pair(settings, a, b):
                continue
            it = _trig_single(r, ctx, t)
            extra_lv.append({"type": "leveling", "id": f"{rid}~dh", "from": a, "to": b, "value_m": it[0], "sigma_mm": it[1] * 1000.0,
                             "enabled": True, "source": "trig"})
    new_obs: List[Dict[str, Any]] = []
    for o in obs:
        oid = str(o.get("id"))
        if oid in drop:
            continue
        new_obs.append(replace.get(oid, o))
    new_obs += extra_lv
    if extra_lv:
        _ensure_heights(new, extra_lv, ctx.get("points") or {})
    new["observations"] = new_obs
    singles = {f: 0 for f in settings["families"]}
    n_rows = {f: 0 for f in settings["families"]}
    grouped_ids = {i.id for g in groups for i in g["items"]}
    for o in obs:
        k = _kind(o)
        if k in singles and k != "trig":
            n_rows[k] += 1
            if str(o.get("id")) not in grouped_ids:
                singles[k] += 1
    flagged = [g for g in pub if g["stats"]["flagged"]]
    report = {
        "version": REPEATS_VERSION, "mode": mode,
        "settings": {k: v for k, v in settings.items() if k != "version"},
        "groups": pub, "unpaired": unpaired, "notes": notes,
        "n_groups": len(pub), "n_flagged": len(flagged),
        "n_rows_before": len(obs), "n_rows_after": len(new_obs),
        "tolerance_enabled": bool(settings.get("tolerance")),
        "rules": rules_text(settings),
    }
    return new, report


def _trig_single(r: Mapping[str, Any], ctx: Mapping[str, Any], t: Mapping[str, Any]) -> Tuple[float, float]:
    spts = ctx.get("points") or {}
    a, b = _ends(r)
    if r.get("hi_m") is None or r.get("ht_m") is None:
        raise RepeatsError(f"三角高程观测 {r.get('id')} 缺 hi_m 或 ht_m")
    S = _raw_distance(r)
    rr = dict(r, _raw_m=S)
    dh = _trig_dh(rr, float((spts.get(a) or {}).get("elevation_m") or 0.0), t["refraction_k"], t["radius_m"])
    sig, kpart = _trig_sigma_parts(r, rr, t)
    return dh, sqrt(sig * sig + kpart * kpart)


def _ensure_heights(payload: Dict[str, Any], rows: Sequence[Mapping[str, Any]], pts: Mapping[str, Mapping[str, Any]]) -> None:
    heights = [dict(h) for h in (payload.get("heights") or [])]
    have = {str(h["id"]) for h in heights}
    for r in rows:
        for n in (str(r["from"]), str(r["to"])):
            if n in have:
                continue
            p = pts.get(n) or {}
            meta = dict(p.get("metadata") or {})
            elev = p.get("elevation_m")
            heights.append({"id": n, "H": elev, "fixed": bool(meta.get("fixed_h")),
                            "e": float(p.get("E", 0.0)), "n": float(p.get("N", 0.0)),
                            **({"sigma_H": float(meta["sigma_h_m"])} if meta.get("sigma_h_m") is not None else {})})
            have.add(n)
    payload["heights"] = heights


def rules_text(settings: Mapping[str, Any]) -> List[str]:
    out = ["同一对点（不分方向）的同族观测为一组；第一条的方向为正向，反向观测的高差取负号后与正向同号。",
           "组内只有 1 条观测的不算重复观测，原样入平差。"]
    rho = str(settings["correlation"]) if settings["correlation"] != "scale" else "比例项完全相关、固定项独立"
    if settings["mode"] == "mean":
        out.append(f"取均值入平差：等权平均，均值方差 [Σσ_i² + Σ_(i≠j)c_ij]/n²；组内相关系数 ρ = {rho}")
    else:
        out.append("逐条入平差：各条观测独立处理，不合并（组内相关只在取均值时才计入）")
    out.append("限差：" + ("未设置，只统计较差，不标记超限" if not settings.get("tolerance") else "按 tolerance 设置判定（见各组的来源）"))
    return out


def identify(payload: Mapping[str, Any], settings: Optional[Mapping[str, Any]] = None, *, context: Any = None) -> Dict[str, Any]:
    """Pairing + difference statistics + flags only (no change to anything adjusted)."""
    s = normalize_settings(settings or {"mode": "individual"}) or normalize_settings({"mode": "individual"})
    _, report = apply(payload, dict(s, mode="individual"), context=context)
    report["mode"] = "identify"
    report["rules"] = [r for r in report.get("rules", []) if not r.startswith("逐条入平差")]
    return report


# ---- 报告 -----------------------------------------------------------------------------------------
def _f(v: Any, d: int = 2) -> str:
    return "—" if v is None else f"{v:.{d}f}"


def repeats_markdown(rep: Mapping[str, Any], heading: str = "###") -> List[str]:
    s = rep.get("settings") or {}
    mode_txt = {"individual": "逐条入平差", "mean": "取均值后入平差", "identify": "仅识别统计"}.get(rep.get("mode"), str(rep.get("mode")))
    lines = [f"{heading} 往返 / 对向 / 重复观测", "",
             f"处理方式：**{mode_txt}**；观测族：{'、'.join(s.get('families', []))}；"
             f"{rep['n_groups']} 组重复观测，{rep['n_flagged']} 组超限；观测行 {rep['n_rows_before']} → {rep['n_rows_after']}。"]
    lines += ["", *(f"- {r}" for r in rep.get("rules", []))]
    for n in rep.get("notes", []):
        lines.append(f"- 注意：{n}")
    if rep["groups"]:
        lines += ["", "| 组 | 族 | 点对 | 观测 | 往/返 | 较差 mm | 限差 mm | 判定 | 来源 | 均值方差 σ mm |",
                  "|---|---|---|---|---|---|---|---|---|---|"]
        for g in rep["groups"]:
            st = g["stats"]
            checks = {k: c for k, c in (st.get("checks") or {}).items() if c.get("value_mm") is not None}
            if checks:
                for name, c in checks.items():
                    ok = "—" if c.get("ok") is None else ("合格" if c["ok"] else "**超限**")
                    lines.append(f"| {g['id']} | {g['family']} | {g['pair'][0]}–{g['pair'][1]} | {', '.join(g['rows'])} | "
                                 f"{st['n_forward']}/{st['n_back']} | {_f(c.get('value_mm'))} | {_f(c.get('limit_mm'))} | {ok} | "
                                 f"{name}：{c.get('source')} | {_f((g.get('merged') or {}).get('sigma_mm'), 3)} |")
            else:
                diff = st.get("opposite_diff_mm", st["spread_mm"])
                lines.append(f"| {g['id']} | {g['family']} | {g['pair'][0]}–{g['pair'][1]} | {', '.join(g['rows'])} | "
                             f"{st['n_forward']}/{st['n_back']} | {_f(diff)} | — | 未设限差 | — | {_f((g.get('merged') or {}).get('sigma_mm'), 3)} |")
    if rep.get("unpaired"):
        lines += ["", "无法配对 / 无法处理的观测："]
        for u in rep["unpaired"]:
            lines.append(f"- {u['family']} {', '.join(u['rows'])}：{u['reason']}")
    return lines


def settings_from_cli(mode: Optional[str], config: Optional[str]) -> Optional[Dict[str, Any]]:
    """``--repeats MODE`` / ``--repeats-config JSON|FILE`` -> raw settings (``None`` when neither was given)."""
    if not mode and not config:
        return None
    raw: Dict[str, Any] = {}
    if config:
        text = config.strip()
        try:
            if text.startswith("{"):
                raw = json.loads(text)
            else:
                from pathlib import Path
                raw = json.loads(Path(config).expanduser().read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise RepeatsError(f"repeats 设置读取失败：{exc}") from exc
        if not isinstance(raw, dict):
            raise RepeatsError("repeats 设置须是 JSON 对象")
    if mode:
        raw["mode"] = mode
    return raw


def settings_from_query(text: Optional[str]) -> Optional[Dict[str, Any]]:
    """API ``repeats`` query value: ``individual`` / ``mean`` or a JSON object of settings (``None`` / empty = off)."""
    t = (text or "").strip()
    if not t or t.lower() in ("none", "off"):
        return None
    if t.lower() in ("individual", "mean"):
        return {"mode": t.lower()}
    try:
        raw = json.loads(t)
    except ValueError as exc:
        raise RepeatsError(f"repeats 须为 individual / mean 或 JSON 设置：{exc}") from exc
    if not isinstance(raw, dict):
        raise RepeatsError("repeats 设置须是 JSON 对象")
    return raw


def mean_factor(n: int, correlation: float) -> float:
    """σ(mean of n equally precise observations with common correlation ρ) / σ(one observation) = √((1 + (n−1)ρ)/n)."""
    if int(n) < 1:
        raise RepeatsError("重复次数 n 须 ≥ 1")
    rho = _num(correlation, "correlation", lo=0.0, hi=1.0, hi_open=True)
    return sqrt((1.0 + (int(n) - 1) * rho) / int(n))


def normalize_line_repeats(raw: Any, known_lines: Sequence[str]) -> Dict[str, Dict[str, Any]]:
    """Editor design level: ``{line_id: {"n": 2.., "correlation": 0..<1}}`` (a line observed n times, averaged)."""
    if raw in (None, "", {}):
        return {}
    if not isinstance(raw, Mapping):
        raise RepeatsError("repeats 须是 {线 id: {n, correlation}} 对象")
    known = {str(k) for k in known_lines}
    out: Dict[str, Dict[str, Any]] = {}
    for lid, spec in raw.items():
        lid = str(lid)
        if lid not in known:
            raise RepeatsError(f"repeats 里的线 {lid} 不存在")
        if not isinstance(spec, Mapping):
            raise RepeatsError(f"repeats.{lid} 须是对象 {{n, correlation}}")
        try:
            n = int(spec.get("n", 1))
        except (TypeError, ValueError):
            raise RepeatsError(f"repeats.{lid}.n 须为整数") from None
        if not 1 <= n <= 100:
            raise RepeatsError(f"repeats.{lid}.n 须在 1–100")
        rho = _num(spec.get("correlation", 0.0), f"repeats.{lid}.correlation", lo=0.0, hi=1.0, hi_open=True)
        if n > 1:
            out[lid] = {"n": n, "correlation": rho}
    return out
