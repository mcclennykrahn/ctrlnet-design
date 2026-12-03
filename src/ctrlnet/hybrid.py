"""Combined planar + levelling + 3-D GNSS ("hybrid") measured adjustment on a transverse-Mercator grid.

Unknowns per point: grid ``E``, ``N`` (only for points in planar or GNSS observations) and ellipsoidal
height ``h`` (only for points in levelling or GNSS observations), plus an optional height-anomaly model
``zeta`` so that the levelled (normal) height is ``H = h - zeta(E, N)``:

* ``none``     – zeta = 0 (H and h are the same height; use when heights are ellipsoidal or for tests);
* ``given``    – zeta per point from ``zeta_m`` (no unknowns);
* ``constant`` – one unknown zeta0;
* ``plane``    – zeta0 + a*(E-E0)/km + b*(N-N0)/km (three unknowns);
* ``grid``     – zeta from an imported geoid / height-anomaly grid (:mod:`ctrlnet.geoidgrid`, bilinear) at
  the point's current lat/lon (TM inverse of E/N; TM CRS required), no unknowns;
* ``grid_offset`` – grid value + one unknown constant zeta0 (absorbs a datum offset between the grid and
  the local levelling datum).

Observation equations:

* distance / azimuth / angle / direction – grid quantities of (E, N) exactly as in the planar engine
  (observations must already be reduced to the grid);
* levelling dh – ``(h_to - zeta_to) - (h_from - zeta_from)``;
* GNSS baseline – ``X(to) - X(from)`` with ``X = ecef(TM^-1(E, N), h)`` (WGS84 normal; CGCS2000 differs by
  < 0.1 mm at the surface), full 3x3 covariance.

Datum: planar ``fixed`` removes E/N, ``fixed_3d`` removes E/N/h (values from the point's ECEF), ``fixed_h``
adds the pseudo-observation ``h - zeta = H_known`` with sigma 1e-6 m (equivalent to elimination for
the solution and the degrees of freedom; pseudo-observations are excluded from tests and tables).
Estimation is Gauss-Newton; chi-square global test (upper tail) and iterative Baarda w data snooping
(sigma0 known, w_i = (Pv)_i / sqrt((P Qv P)_ii); a GNSS baseline is removed as a whole). Residual =
observed - adjusted; a-posteriori sigmas are multiplied by sigma0_hat.
"""
from __future__ import annotations

from math import atan2, cos, degrees, hypot, pi, radians, sin, sqrt
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np

from .gnss import ecef_to_geodetic, geodetic_to_ecef
from .varcomp import GROUP_LABEL, KIND_GROUP
from .tmcrs import tm_forward, tm_inverse, tm_params

ARCSEC = pi / (180.0 * 3600.0)
FIX_SIGMA_M = 1e-6
ZETA_MODELS = ("none", "given", "constant", "plane", "grid", "grid_offset")
GRID_MODELS = ("grid", "grid_offset")
PLANAR = ("distance", "angle", "azimuth", "direction")
TWO_PI = 2.0 * pi


class HybridError(ValueError):
    """Input or model problem (message is user-facing, Chinese like the rest of the package)."""


def _wrap(a: float) -> float:
    """Angle residual to (-pi, pi]."""
    a = (a + pi) % TWO_PI - pi
    return pi if a == -pi else a


def _az(e1: float, n1: float, e2: float, n2: float) -> float:
    return atan2(e2 - e1, n2 - n1) % TWO_PI


def _angle_value(row: Mapping[str, Any]) -> Optional[float]:
    if row.get("value_rad") is not None:
        return float(row["value_rad"])
    if row.get("value_deg") is not None:
        return radians(float(row["value_deg"]))
    return None


def observation_inputs(r: Mapping[str, Any]) -> Dict[str, Any]:
    """Observed value(s) and a-priori sigma(s) of one stored observation row, for ``obs-csv``.

    Units follow the separate-model export: value in m (lengths, height differences, GNSS dX/dY/dZ) or
    deg (azimuth / direction / angle); sigma in mm or arcsec. GNSS baselines return three-element lists.
    """
    kind = r["kind"]
    if kind == "distance":
        obs = float(r["value_m"])
        am, bp = float(r.get("a_m", 0.002)), float(r.get("b_ppm", 2.0))
        sig = (am + bp * 1e-6 * obs) if r.get("sigma_model") == "linear" else hypot(am, bp * 1e-6 * obs)
        return {"value": obs, "value_unit": "m", "sigma": sig * 1000.0, "sigma_unit": "mm"}
    if kind in ("azimuth", "direction", "angle"):
        rad = _angle_value(r)
        return {"value": None if rad is None else degrees(rad), "value_unit": "deg",
                "sigma": float(r.get("sigma_arcsec", 1.0)), "sigma_unit": "arcsec"}
    if kind == "leveling":
        return {"value": float(r["value_m"]), "value_unit": "m",
                "sigma": _Model.leveling_sigma(r) * 1000.0, "sigma_unit": "mm"}
    if kind == "gnss3d":
        c = [float(v) for v in r["cov"]]
        return {"value": [float(r["dX"]), float(r["dY"]), float(r["dZ"])], "value_unit": "m",
                "sigma": [sqrt(max(c[0], 0.0)) * 1000.0, sqrt(max(c[3], 0.0)) * 1000.0, sqrt(max(c[5], 0.0)) * 1000.0],
                "sigma_unit": "mm"}
    return {}


def _joint_groups(model: "_Model", owner: Sequence[int]) -> Dict[str, Any]:
    """``joint_groups`` argument of ``reliability_of_system`` for the correlated GNSS baselines still in the system."""
    if not model.cross:
        return {}
    from .gnss_corr import groups_from_blocks
    live = sorted({int(k) for k in owner if k >= 0})
    ids = {k: str(model.rows[k].get("id")) for k in live}
    sess = {k: (str(model.rows[k].get("session")).strip() or None) if model.rows[k].get("session") else None for k in live}
    gl = groups_from_blocks(model.cross, ids, sess, live)
    return {"joint_groups": gl} if gl else {}


def _cov3(c: Any) -> np.ndarray:
    a = [float(v) for v in c]
    return np.array([[a[0], a[1], a[2]], [a[1], a[3], a[4]], [a[2], a[4], a[5]]])


class _Model:
    """Parameter bookkeeping and observation functions for one hybrid system."""

    def __init__(self, points: Sequence[Mapping[str, Any]], rows: Sequence[Mapping[str, Any]],
                 crs: Optional[str], zeta: str, geoid: Any = None):
        if zeta not in ZETA_MODELS:
            raise HybridError(f"zeta 只能是 {'/'.join(ZETA_MODELS)}")
        self.zeta_model = zeta
        self.geoid = geoid
        self.rows = list(rows)
        self.pts = {str(p["name"]): dict(p) for p in points}
        kinds = {r["kind"] for r in self.rows}
        self.tm = tm_params(crs)
        if zeta in GRID_MODELS:
            if geoid is None:
                raise HybridError(f"zeta={zeta} 需要先为项目导入大地水准面/高程异常格网（ctrlnet geoid import）")
            if self.tm is None:
                raise HybridError(f"zeta={zeta} 需要横轴墨卡托 CRS 以由 E/N 反算经纬度，当前 CRS = {crs!r}")
        if "gnss3d" in kinds and self.tm is None:
            raise HybridError(f"联合平差含 GNSS 三维基线时需要横轴墨卡托 CRS（UTM EPSG:326xx/327xx 或 CGCS2000 3° 带），"
                              f"当前 CRS = {crs!r}")
        # cross-baseline covariance of 3-D GNSS baselines of one session (ctrlnet.gnss_corr); empty = independent baselines
        self.cross: Dict[Tuple[int, int], np.ndarray] = {}
        gidx = [k for k, r in enumerate(self.rows) if r["kind"] == "gnss3d"]
        if any(self.rows[k].get("cross_cov") for k in gidx):
            from .gnss_corr import CorrelationError, check_session_psd, cross_blocks_from_rows
            gids = [str(self.rows[k].get("id")) for k in gidx]
            try:
                blocks = cross_blocks_from_rows([self.rows[k] for k in gidx], gids)
                if blocks:
                    covs = [_cov3(self.rows[k]["cov"]) for k in gidx]
                    check_session_psd(covs, blocks, gids)
            except CorrelationError as exc:
                raise HybridError(str(exc)) from exc
            self.cross = {(gidx[i], gidx[j]): m for (i, j), m in blocks.items()}
        missing = sorted({n for r in self.rows for n in self.endpoints(r) if n not in self.pts})
        if missing:
            raise HybridError("观测引用了不存在的点：" + ", ".join(missing))
        need_en = {n for r in self.rows if r["kind"] in PLANAR + ("gnss3d",) for n in self.endpoints(r)}
        need_h = {n for r in self.rows if r["kind"] in ("leveling", "gnss3d") for n in self.endpoints(r)}
        # fixed 3-D points: E/N/h from their ECEF
        for name, p in self.pts.items():
            if p.get("fixed_3d"):
                xyz = p.get("ecef")
                if xyz is None:
                    raise HybridError(f"三维固定点 {name} 缺少 ECEF 坐标")
                lat, lon, h = ecef_to_geodetic(xyz)
                if self.tm is not None:
                    p["E"], p["N"] = tm_forward(lat, lon, self.tm)
                p["h"] = float(h)
        self.names: List[str] = []
        self.index: Dict[Tuple[str, str], int] = {}
        for name in self.pts:
            p = self.pts[name]
            if name in need_en and not (p.get("fixed") or p.get("fixed_3d")):
                self._add(("E", name)), self._add(("N", name))
            if name in need_h and not p.get("fixed_3d"):
                self._add(("h", name))
        self.stations = sorted({str(r["station"]) for r in self.rows if r["kind"] == "direction"})
        for st in self.stations:
            self._add(("w", st))
        zeta_pts = [n for n in need_h]
        self.E0 = float(np.mean([self.pts[n]["E"] for n in zeta_pts])) if zeta_pts else 0.0
        self.N0 = float(np.mean([self.pts[n]["N"] for n in zeta_pts])) if zeta_pts else 0.0
        if zeta in ("constant", "plane", "grid_offset"):
            self._add(("z", "0"))
        if zeta == "plane":
            self._add(("z", "E")), self._add(("z", "N"))
        if zeta in GRID_MODELS:  # every height point must lie inside the grid (clear message instead of a NaN)
            for n in sorted(need_h | {n for n, p in self.pts.items() if p.get("fixed_h")}):
                self.grid_zeta(float(self.pts[n]["E"]), float(self.pts[n]["N"]), n)
        if zeta == "given":
            lacking = sorted(n for n in need_h | {n for n, p in self.pts.items() if p.get("fixed_h")}
                             if self.pts[n].get("zeta_m") is None)
            if lacking:
                raise HybridError("zeta=given 需要每个高程点的 zeta_m：" + ", ".join(lacking))
        self.x0 = self._initial()

    def _add(self, key: Tuple[str, str]) -> None:
        self.index[key] = len(self.names)
        self.names.append(f"{key[0]}_{key[1]}")

    @staticmethod
    def endpoints(r: Mapping[str, Any]) -> List[str]:
        k = r["kind"]
        if k == "angle":
            return [str(r["rear"]), str(r["station"]), str(r["front"])]
        if k == "direction":
            return [str(r["station"]), str(r["target"])]
        return [str(r["from"]), str(r["to"])]

    # --- state access ------------------------------------------------------------------------
    def _initial(self) -> np.ndarray:
        x = np.zeros(len(self.names))
        for (t, name), i in self.index.items():
            p = self.pts.get(name, {})
            if t in ("E", "N"):
                x[i] = float(p[t])
            elif t == "h":
                if p.get("ecef") is not None:
                    x[i] = ecef_to_geodetic(p["ecef"])[2]
                elif p.get("h") is not None:
                    x[i] = float(p["h"])
                elif self.zeta_model in GRID_MODELS:
                    x[i] = float(p.get("H") or 0.0) + self.grid_zeta(float(p["E"]), float(p["N"]), name)
                else:
                    x[i] = float(p.get("H") or 0.0) + float(p.get("zeta_m") or 0.0)
        for st in self.stations:
            first = next(r for r in self.rows if r["kind"] == "direction" and str(r["station"]) == st
                         and _angle_value(r) is not None)
            e1, n1 = self.coord(x, st)
            e2, n2 = self.coord(x, str(first["target"]))
            x[self.index[("w", st)]] = (_az(e1, n1, e2, n2) - _angle_value(first)) % TWO_PI
        return x

    def coord(self, x: np.ndarray, name: str) -> Tuple[float, float]:
        p = self.pts[name]
        e = x[self.index[("E", name)]] if ("E", name) in self.index else float(p["E"])
        n = x[self.index[("N", name)]] if ("N", name) in self.index else float(p["N"])
        return float(e), float(n)

    def height(self, x: np.ndarray, name: str) -> float:
        if ("h", name) in self.index:
            return float(x[self.index[("h", name)]])
        p = self.pts[name]
        if p.get("h") is not None:
            return float(p["h"])
        raise HybridError(f"点 {name} 没有椭球高参数")

    def grid_zeta(self, e: float, n: float, name: str) -> float:
        lat, lon = tm_inverse(e, n, self.tm)
        try:
            return float(self.geoid.undulation(lat, lon))
        except ValueError as exc:  # GeoidGridError: outside the grid or next to a nodata node
            raise HybridError(f"点 {name}（{lat:.5f}°, {lon:.5f}°）无法从格网内插高程异常：{exc}") from exc

    def zeta(self, x: np.ndarray, name: str) -> Tuple[float, Dict[int, float]]:
        """zeta at a point and its partials w.r.t. zeta parameters (E/N dependence of the plane ignored
        in the partials: |a|,|b| ~ 1e-5 m per m make that term < 1e-5 of the coordinate update)."""
        m = self.zeta_model
        if m == "none":
            return 0.0, {}
        if m == "given":
            return float(self.pts[name]["zeta_m"]), {}
        e, n = self.coord(x, name)
        if m in GRID_MODELS:
            # grid partials w.r.t. E/N ignored (geoid slopes ~1e-4 m/m: < 1e-4 of the coordinate update,
            # removed by the iteration); the value follows the current E/N
            z = self.grid_zeta(e, n, name)
            if m == "grid":
                return z, {}
            j = self.index[("z", "0")]
            return z + float(x[j]), {j: 1.0}
        z = x[self.index[("z", "0")]]
        d = {self.index[("z", "0")]: 1.0}
        if m == "plane":
            de, dn = (e - self.E0) / 1000.0, (n - self.N0) / 1000.0
            z += x[self.index[("z", "E")]] * de + x[self.index[("z", "N")]] * dn
            d[self.index[("z", "E")]] = de
            d[self.index[("z", "N")]] = dn
        return float(z), d

    def ecef(self, x: np.ndarray, name: str) -> np.ndarray:
        e, n = self.coord(x, name)
        lat, lon = tm_inverse(e, n, self.tm)
        return geodetic_to_ecef(lat, lon, self.height(x, name))

    def ecef_jac(self, x: np.ndarray, name: str) -> Dict[int, np.ndarray]:
        out: Dict[int, np.ndarray] = {}
        e, n = self.coord(x, name)
        h = self.height(x, name)
        step = 0.05
        for t, val in (("E", e), ("N", n)):
            if (t, name) in self.index:
                args_p = (val + step, n) if t == "E" else (e, val + step)
                args_m = (val - step, n) if t == "E" else (e, val - step)
                xp = geodetic_to_ecef(*tm_inverse(*args_p, self.tm), h)
                xm = geodetic_to_ecef(*tm_inverse(*args_m, self.tm), h)
                out[self.index[(t, name)]] = (xp - xm) / (2.0 * step)
        if ("h", name) in self.index:
            lat, lon = tm_inverse(e, n, self.tm)
            la, lo = radians(lat), radians(lon)
            out[self.index[("h", name)]] = np.array([cos(la) * cos(lo), cos(la) * sin(lo), sin(la)])
        return out

    # --- linearisation -----------------------------------------------------------------------
    def linearise(self, x: np.ndarray, active: Sequence[int]):
        """Rows of A, misclosure l = obs - f(x), covariance blocks; row labels and owners."""
        A_rows, l_rows, blocks, owner, comp = [], [], [], [], []
        u = len(self.names)

        def row() -> np.ndarray:
            return np.zeros(u)

        for k in active:
            r = self.rows[k]
            kind = r["kind"]
            if kind == "distance":
                (e1, n1), (e2, n2) = self.coord(x, r["from"]), self.coord(x, r["to"])
                s = hypot(e2 - e1, n2 - n1)
                a = row()
                for name, sgn in ((r["from"], -1.0), (r["to"], 1.0)):
                    if ("E", name) in self.index:
                        a[self.index[("E", name)]] += sgn * (e2 - e1) / s
                    if ("N", name) in self.index:
                        a[self.index[("N", name)]] += sgn * (n2 - n1) / s
                obs = float(r["value_m"])
                am, bp = float(r.get("a_m", 0.002)), float(r.get("b_ppm", 2.0))
                sig = (am + bp * 1e-6 * obs) if r.get("sigma_model") == "linear" else hypot(am, bp * 1e-6 * obs)
                A_rows.append(a), l_rows.append(obs - s), blocks.append(np.array([[sig * sig]]))
                owner.append(k), comp.append(0)
            elif kind in ("azimuth", "direction", "angle"):
                a = row()

                def add_az(p_from: str, p_to: str, sign: float) -> float:
                    (e1, n1), (e2, n2) = self.coord(x, p_from), self.coord(x, p_to)
                    d2 = (e2 - e1) ** 2 + (n2 - n1) ** 2
                    # d az / d(E2, N2) = (dN, -dE) / d2
                    for name, sg in ((p_from, -1.0), (p_to, 1.0)):
                        if ("E", name) in self.index:
                            a[self.index[("E", name)]] += sign * sg * (n2 - n1) / d2
                        if ("N", name) in self.index:
                            a[self.index[("N", name)]] += sign * sg * (-(e2 - e1)) / d2
                    return _az(e1, n1, e2, n2)

                if kind == "azimuth":
                    pred = add_az(r["from"], r["to"], 1.0)
                elif kind == "direction":
                    pred = add_az(r["station"], r["target"], 1.0) - x[self.index[("w", r["station"])]]
                    a[self.index[("w", r["station"])]] = -1.0
                else:
                    pred = add_az(r["station"], r["front"], 1.0) - add_az(r["station"], r["rear"], -1.0)
                obs = _angle_value(r)
                sig = float(r.get("sigma_arcsec", 1.0)) * ARCSEC
                A_rows.append(a), l_rows.append(_wrap(obs - pred)), blocks.append(np.array([[sig * sig]]))
                owner.append(k), comp.append(0)
            elif kind == "leveling":
                a = row()
                pred = 0.0
                for name, sgn in ((r["from"], -1.0), (r["to"], 1.0)):
                    z, dz = self.zeta(x, name)
                    pred += sgn * (self.height(x, name) - z)
                    if ("h", name) in self.index:
                        a[self.index[("h", name)]] += sgn
                    for j, v in dz.items():
                        a[j] -= sgn * v
                sig = self.leveling_sigma(r)
                A_rows.append(a), l_rows.append(float(r["value_m"]) - pred), blocks.append(np.array([[sig * sig]]))
                owner.append(k), comp.append(0)
            elif kind == "gnss3d":
                a3 = np.zeros((3, u))
                for name, sgn in ((r["from"], -1.0), (r["to"], 1.0)):
                    for j, col in self.ecef_jac(x, name).items():
                        a3[:, j] += sgn * col
                pred = self.ecef(x, r["to"]) - self.ecef(x, r["from"])
                obs = np.array([float(r["dX"]), float(r["dY"]), float(r["dZ"])])
                c = [float(v) for v in r["cov"]]
                cov = np.array([[c[0], c[1], c[2]], [c[1], c[3], c[4]], [c[2], c[4], c[5]]])
                for i in range(3):
                    A_rows.append(a3[i]), l_rows.append(obs[i] - pred[i]), owner.append(k), comp.append(i)
                blocks.append(cov)
            else:
                raise HybridError(f"联合平差不支持观测类型 {kind!r}")
        # height datum pseudo-observations (hard fixed_h and/or weighted sigma_H)
        mode = getattr(self, "leveling_mode", "fixed") or "fixed"
        for name, p in self.pts.items():
            if p.get("fixed_3d") or ("h", name) not in self.index:
                continue
            if mode in ("minimal", "quasi"):
                continue
            sigma = None
            if p.get("fixed_h"):
                sigma = FIX_SIGMA_M
            elif mode == "weighted" and p.get("sigma_H") is not None:
                sigma = float(p["sigma_H"])
            if sigma is None:
                continue
            if p.get("H") is None:
                raise HybridError(f"高程基准点 {name} 缺少已知高程 H")
            a = row()
            a[self.index[("h", name)]] = 1.0
            z, dz = self.zeta(x, name)
            for j, v in dz.items():
                a[j] -= v
            A_rows.append(a), l_rows.append(float(p["H"]) - (self.height(x, name) - z))
            blocks.append(np.array([[sigma ** 2]])), owner.append(-1), comp.append(name)
        A = np.vstack(A_rows) if A_rows else np.zeros((0, u))
        size = sum(b.shape[0] for b in blocks)
        Q = np.zeros((size, size))
        i = 0
        gs = getattr(self, "group_scale", None) or {}
        start: Dict[int, int] = {}
        for b in blocks:
            m = b.shape[0]
            fac = 1.0
            if gs and owner[i] >= 0:
                fac = float(gs.get(KIND_GROUP.get(self.rows[owner[i]]["kind"]), 1.0))
            if owner[i] >= 0:
                start[owner[i]] = i
            Q[i:i + m, i:i + m] = b * fac
            i += m
        for (ka, kb), blk in self.cross.items():
            if ka in start and kb in start:
                fa = float(gs.get(KIND_GROUP.get(self.rows[ka]["kind"]), 1.0)) if gs else 1.0
                fb = float(gs.get(KIND_GROUP.get(self.rows[kb]["kind"]), 1.0)) if gs else 1.0
                a, b_ = start[ka], start[kb]
                Q[a:a + 3, b_:b_ + 3] = blk * sqrt(fa * fb)
                Q[b_:b_ + 3, a:a + 3] = blk.T * sqrt(fa * fb)
        return A, np.array(l_rows), Q, owner, comp

    @staticmethod
    def leveling_sigma(r: Mapping[str, Any]) -> float:
        if r.get("sigma_mm") is not None:
            return float(r["sigma_mm"]) / 1000.0
        if r.get("n_stations") is not None:
            return float(r.get("sigma_per_station_mm", 1.0)) * sqrt(float(r["n_stations"])) / 1000.0
        return float(r.get("sigma_per_km_mm", 1.0)) * sqrt(float(r["length_km"])) / 1000.0


def _resolve_leveling_datum(points: Sequence[Mapping[str, Any]], datum: Any = None,
                            quasi_stable: Optional[Sequence[str]] = None) -> Tuple[str, List[str], str]:
    """Resolve auto/fixed/weighted/free/quasi like the stand-alone levelling adjustment.

    Returns ``(mode, stable_names, label)`` with mode in fixed / weighted / minimal / quasi.
    """
    from .robust import _leveling_datum_mode, _leveling_stable_names

    names = [str(n).strip() for n in (quasi_stable or []) if str(n).strip()]
    key = "" if datum is None else str(datum).strip()
    low = key.lower()
    if names:
        if low not in ("", "auto", "quasi", "quasi-stable", "quasistable", "拟稳") and not low.startswith("quasi") and not key.startswith("拟稳"):
            raise HybridError("拟稳点只能与 datum=quasi 一起使用")
        key = "quasi:" + ",".join(names)
    try:
        mode = _leveling_datum_mode(key or None)
    except (TypeError, ValueError) as exc:
        raise HybridError(str(exc)) from exc
    has_fixed = any(bool(p.get("fixed_h") or p.get("fixed_3d")) for p in points)
    has_weight = any(p.get("sigma_H") is not None for p in points)
    if mode == "auto":
        if has_weight:
            mode = "weighted"
        elif has_fixed:
            mode = "fixed"
        else:
            raise HybridError("未指定高程基准：请设置固定高程点（fixed_h / fixed_3d）或加权高程（sigma_H），"
                              "或显式选择自由网（leveling_datum=free）/ 拟稳（leveling_datum=quasi:A,B）")
    stable = _leveling_stable_names(key) if mode == "quasi" else []
    if names and not stable:
        stable = names
    if mode in ("minimal", "quasi"):
        if has_fixed:
            raise HybridError("自由网/拟稳基准不能同时使用固定点；请移除 fixed_h / fixed_3d，或改用 fixed / weighted")
        if mode == "minimal" and has_weight:
            raise HybridError("自由网最小约束不能同时使用加权高程；请移除 sigma_H 或改用加权 / 拟稳基准")
        if mode == "quasi" and not stable:
            raise HybridError("拟稳基准须指定稳定点，如 leveling_datum='quasi:A,B' 或 --quasi-stable A,B")
        known = {str(p["name"]) for p in points}
        missing = [n for n in stable if n not in known]
        if missing:
            raise HybridError("拟稳稳定点不在网中：" + ", ".join(missing))
    elif mode == "weighted":
        if not has_weight:
            raise HybridError("加权高程基准未找到任何 sigma_H；请设置加权点或改用 fixed")
    label = {"fixed": "fixed", "weighted": "weighted", "minimal": "free", "quasi": "quasi:" + ",".join(stable)}[mode]
    return mode, stable, label


def _apply_leveling_datum(model: "_Model", mode: str, stable: Sequence[str], label: str) -> None:
    model.leveling_mode = mode
    model.leveling_stable = list(stable)
    model.leveling_datum_label = label


def _height_inner(model: "_Model", x: np.ndarray) -> Optional[np.ndarray]:
    mode = getattr(model, "leveling_mode", "fixed")
    if mode not in ("minimal", "quasi"):
        return None
    names = list(getattr(model, "leveling_stable", None) or [])
    if mode == "minimal":
        names = [n for n in model.pts if ("h", n) in model.index]
    G = np.zeros((len(model.names), 1))
    used = 0
    for name in names:
        if ("h", name) not in model.index:
            continue
        G[model.index[("h", name)], 0] += 1.0
        _z, dz = model.zeta(x, name)
        for j, val in dz.items():
            G[j, 0] -= val
        used += 1
    if used < 1:
        raise HybridError("自由网/拟稳内约束没有可用的高程未知数")
    return G


def _factor_normal(N: np.ndarray, rhs: np.ndarray, inner: Optional[np.ndarray]):
    """Qx, dx, rank of N x = rhs, with an optional inner-constraint matrix G."""
    if inner is None or (hasattr(inner, "size") and inner.size == 0):
        _check_rank(N)
        Qx = np.linalg.inv(N)
        return Qx, Qx @ rhs, N.shape[0]
    from .exceptions import InvalidPrecisionError, RankDeficientError
    from .robust import _solve_normal
    try:
        return _solve_normal(N, rhs, inner)
    except (InvalidPrecisionError, RankDeficientError, np.linalg.LinAlgError, ValueError) as exc:
        raise HybridError(str(exc) or "联合平差自由网/拟稳法方程奇异：检查网形与内约束") from exc


def _solve(model: _Model, active: Sequence[int], max_iter: int):
    x = model.x0.copy()
    converged, it = False, 0
    for it in range(1, max_iter + 1):
        A, l, Q, owner, comp = model.linearise(x, active)
        P = np.linalg.inv(Q)
        N = A.T @ P @ A
        Qx, dx, rank = _factor_normal(N, A.T @ P @ l, _height_inner(model, x))
        x = x + dx
        lin = [abs(dx[i]) for i, nm in enumerate(model.names) if not nm.startswith("w_")]
        if (max(lin) if lin else 0.0) < 1e-7:
            converged = True
            break
    A, l, Q, owner, comp = model.linearise(x, active)
    P = np.linalg.inv(Q)
    N = A.T @ P @ A
    Qx, dx, rank = _factor_normal(N, A.T @ P @ l, _height_inner(model, x))
    v = l - A @ dx  # ~= l at convergence
    return x, A, v, Q, P, Qx, owner, comp, converged, it, rank


def _check_rank(N: np.ndarray) -> None:
    """Rank test of the normal matrix after diagonal scaling (metre and radian unknowns differ by many orders)."""
    d = np.diag(N)
    if np.any(d <= 0.0) or np.linalg.matrix_rank(N / np.sqrt(np.outer(d, d)), tol=1e-11) < N.shape[0]:
        raise HybridError("联合平差法方程秩亏：检查基准（平面固定点、fixed_h / fixed_3d）及 zeta 模型是否可估")


def _solve_weighted(model: _Model, rows_idx: Sequence[int], gamma: np.ndarray, max_iter: int) -> Dict[str, Any]:
    """Gauss-Newton with equivalent weights: observation ``k`` has covariance Q_k / gamma[k] (robust IRLS step).

    Returns the converged x, the final linearisation (A, v = observed − adjusted, nominal covariance Q0 of the rows)
    and the observation index of every row (−1: height-datum pseudo-observation)."""
    from .robust_irls import equivalent_cov

    x = model.x0.copy()
    converged = False
    for _it in range(1, max_iter + 1):
        A, l, Q0, owner, comp = model.linearise(x, rows_idx)
        own = np.asarray(owner, dtype=int)
        g_rows = np.where(own >= 0, gamma[np.clip(own, 0, None)], 1.0)
        P = np.linalg.inv(equivalent_cov(Q0, g_rows))
        N = A.T @ P @ A
        Qx, dx, rank = _factor_normal(N, A.T @ P @ l, _height_inner(model, x))
        x = x + dx
        lin = [abs(dx[i]) for i, nm in enumerate(model.names) if not nm.startswith("w_")]
        if (max(lin) if lin else 0.0) < 1e-7:
            converged = True
            break
    A, l, Q0, owner, comp = model.linearise(x, rows_idx)
    own = np.asarray(owner, dtype=int)
    g_rows = np.where(own >= 0, gamma[np.clip(own, 0, None)], 1.0)
    P = np.linalg.inv(equivalent_cov(Q0, g_rows))
    N = A.T @ P @ A
    Qx, dx, rank = _factor_normal(N, A.T @ P @ l, _height_inner(model, x))
    v = l - A @ dx
    return {"x": x, "A": A, "v": v, "Q0": Q0, "owner": own, "comp": comp, "Qx": Qx, "converged": converged, "rank": rank}


def _robust_block(model: _Model, rows: Sequence[Mapping[str, Any]], *, method: str, k0: float, k1: float, c: float,
                  scale: str, max_iter: int, x_ls: np.ndarray, x_baarda: np.ndarray, removed: Sequence[int]) -> Dict[str, Any]:
    """Huber / IGG-III iteratively reweighted solution of the combined system, compared with LS and Baarda."""
    from .robust_irls import REJECT_BELOW, irls

    idx = list(range(len(rows)))
    labels = [str(r.get("id")) for r in rows]
    res = irls(lambda g: _solve_weighted(model, idx, g, max_iter), len(rows), labels,
               method=method, k0=k0, k1=k1, c=c, scale=scale)
    sol = res["solution"]
    x = sol["x"]
    gamma = res["gamma"]
    obs_out = []
    for k, r in enumerate(rows):
        obs_out.append({"id": labels[k], "kind": r["kind"], "weight": float(0.0 if gamma[k] <= REJECT_BELOW else gamma[k]),
                        "status": res["status"][k], "z_initial": float(res["z_initial"][k]),
                        "z_final": float(res["z_final"][k]), "redundancy": float(res["redundancy"][k])})

    def coords(xv: np.ndarray) -> Dict[str, Dict[str, float]]:
        out: Dict[str, Dict[str, float]] = {}
        for name in model.pts:
            item: Dict[str, float] = {}
            if ("E", name) in model.index:
                e, n = model.coord(xv, name)
                item.update(E=float(e), N=float(n))
            if ("h", name) in model.index:
                try:
                    h = model.height(xv, name)
                    z, _dz = model.zeta(xv, name)
                    item.update(h=float(h), H=float(h - z))
                except HybridError:
                    pass
            if item:
                out[name] = item
        return out

    c_rob, c_ls, c_bd = coords(x), coords(x_ls), coords(x_baarda)

    def diff(a: Dict[str, Dict[str, float]], b: Dict[str, Dict[str, float]]) -> Dict[str, Any]:
        worst, worst_name, per = 0.0, None, {}
        for name, item in a.items():
            o = b.get(name, {})
            d = {key: (item[key] - o[key]) * 1000.0 for key in ("E", "N", "h") if key in item and key in o}
            if d:
                per[name] = d
                m = max(abs(v) for v in d.values())
                if m > worst:
                    worst, worst_name = m, name
        return {"max_mm": worst, "at": worst_name, "per_point_mm": per}

    baarda_removed = [str(rows[k].get("id")) for k in removed]
    rej = list(res["rejected"])
    return {
        "method": method, "k0": res["k0"], "k1": res["k1"], "c": res["c"], "scale_mode": scale,
        "converged": bool(res["converged"] and sol["converged"]), "n_iterations": res["n_iterations"],
        "warm_start": res["warm_start"], "fallback": res["fallback"], "rank_protected": res["rank_protected"],
        "iterations": res["iterations"], "observations": obs_out,
        "rejected": rej, "downweighted": list(res["downweighted"]),
        "outliers": rej,  # same name as the planar robust block
        "points": [dict(name=n, **v) for n, v in c_rob.items()],
        "weights": {labels[k]: o["weight"] for k, o in enumerate(obs_out) if o["weight"] < 1.0},
        "comparison": {
            "baarda_removed": baarda_removed, "robust_rejected": rej,
            "only_baarda": sorted(set(baarda_removed) - set(rej)), "only_robust": sorted(set(rej) - set(baarda_removed)),
            "robust_downweighted_not_baarda": sorted(set(res["downweighted"]) - set(baarda_removed)),
            "agree": set(baarda_removed) == set(rej),
            "robust_vs_ls": diff(c_rob, c_ls), "robust_vs_baarda": diff(c_rob, c_bd),
            "baarda_vs_ls": diff(c_bd, c_ls),
        },
    }


def _adjust_hybrid_core(points: Sequence[Mapping[str, Any]], observations: Sequence[Mapping[str, Any]], *,
                        crs: Optional[str] = None, zeta: str = "none", test: str = "w", alpha: float = 0.001,
                        global_alpha: float = 0.05, max_remove: Optional[int] = None, max_iter: int = 30,
                        geoid: Any = None, robust: Optional[str] = None, robust_k0: float = 1.5,
                        robust_k1: float = 3.0, robust_c: float = 1.345, robust_scale: str = "prior",
                        group_scale: Optional[Mapping[str, float]] = None,
                        leveling_datum: Any = None, quasi_stable: Optional[Sequence[str]] = None,
                        reliability_alpha: Optional[float] = None,
                        reliability_power: Optional[float] = None) -> Dict[str, Any]:
    """Combined measured adjustment; see the module docstring for the model.

    ``leveling_datum``: auto / fixed / weighted / free / quasi (same options and error rules as the stand-alone
    levelling adjustment). ``quasi_stable``: names of the stable points for a quasi-stable inner constraint.

    ``group_scale`` multiplies the nominal covariance of the observation groups (:data:`ctrlnet.varcomp.KIND_GROUP`)
    by the given variance factors (used by the variance-component rounds of :func:`adjust_hybrid`).

    ``robust`` = ``igg3`` | ``huber`` additionally runs the equivalent-weight IRLS of :mod:`ctrlnet.robust_irls` on
    all observations and reports it under ``result["robust"]`` (per-iteration factors, down-weighted / rejected
    observations, coordinates, comparison with the least-squares and Baarda results); the LS + Baarda results stay.

    ``points``: name, E, N, fixed (planar), H (levelled height, for ``fixed_h``), fixed_h, fixed_3d, ecef
    [X, Y, Z], h (ellipsoidal, optional approximation), zeta_m (for ``zeta='given'``).
    ``geoid``: a :class:`ctrlnet.geoidgrid.GeoidGrid` for ``zeta='grid'`` / ``'grid_offset'``.
    ``observations``: rows as stored (kind, from/to/station..., value_m / value_deg / dX..., sigmas).
    """
    from scipy.stats import chi2, norm

    if test != "w":
        raise HybridError("联合平差目前只提供 Baarda w 检验（σ0 已知）")
    rows = [dict(r) for r in observations if r.get("enabled", True)]
    problems = []
    for r in rows:
        k = r["kind"]
        ident = r.get("id", "?")
        if k == "distance" and r.get("value_m") is None or k == "leveling" and r.get("value_m") is None:
            problems.append(f"{ident}: 缺少观测值")
        if k in ("angle", "azimuth", "direction") and _angle_value(r) is None:
            problems.append(f"{ident}: 缺少角度观测值")
        if k == "gnss3d" and any(r.get(c) is None for c in ("dX", "dY", "dZ")):
            problems.append(f"{ident}: 缺少基线分量")
    if problems:
        raise HybridError("联合平差输入不完整：\n" + "\n".join(problems))
    mode, stable, datum_label = _resolve_leveling_datum(points, leveling_datum, quasi_stable)
    model = _Model(points, rows, crs, zeta, geoid)
    _apply_leveling_datum(model, mode, stable, datum_label)
    model.group_scale = dict(group_scale or {})
    active = list(range(len(rows)))
    crit = float(norm.ppf(1.0 - alpha / 2.0))
    history: List[Dict[str, Any]] = []
    removed: List[int] = []
    first_stats: Dict[int, Any] = {}
    removal_stat: Dict[int, float] = {}
    g0 = None
    x_ls = None
    limit = len(rows) if max_remove is None else int(max_remove)
    while True:
        x, A, v, Q, P, Qx, owner, comp, converged, iters, rank = _solve(model, active, max_iter)
        if x_ls is None:
            x_ls = x.copy()
        n, u = A.shape
        dof = n - rank
        vtpv = float(v @ P @ v)
        Qv = Q - A @ Qx @ A.T
        PQvP = P @ Qv @ P
        Pv = P @ v
        w = np.full(n, np.nan)
        for i in range(n):
            if owner[i] >= 0 and PQvP[i, i] > 1e-12 * max(1.0, P[i, i]):
                w[i] = Pv[i] / sqrt(PQvP[i, i])
        gt = _global(vtpv, dof, global_alpha, chi2)
        if g0 is None:
            g0 = gt
            for i in range(n):
                if owner[i] >= 0:
                    first_stats.setdefault(owner[i], []).append(float(w[i]))
        cand = [(abs(w[i]), i) for i in range(n) if owner[i] >= 0 and np.isfinite(w[i])]
        worst = max(cand) if cand else (0.0, -1)
        if worst[0] > crit and len(removed) < limit and dof > 1:
            k = owner[worst[1]]
            # observations whose |w| equals the maximum (e.g. two levelling runs in series) cannot be
            # told apart; the removal among them is arbitrary, so report them
            tied = sorted({str(rows[owner[i]].get("id")) for a_, i in cand
                           if owner[i] != k and abs(a_ - worst[0]) <= 1e-6 * max(1.0, worst[0])})
            history.append({"round": len(history) + 1, "removed": str(rows[k].get("id")), "statistic": float(w[worst[1]]),
                            "component": "XYZ"[comp[worst[1]]] if rows[k]["kind"] == "gnss3d" else None,
                            "tied_with": tied})
            removal_stat[k] = float(w[worst[1]])
            removed.append(k)
            active.remove(k)
            continue
        break
    s0 = sqrt(vtpv / dof) if dof > 0 else 1.0
    red = np.clip(np.diag(Qv @ P), 0.0, 1.0)
    result = _assemble(model, rows, x, v, Qx, w, red, owner, comp, removed, removal_stat, first_stats, s0, crit)
    from .reliability import measured_reliability_levels, merge_reliability, reliability_of_system
    try:
        ra, rp = measured_reliability_levels(reliability_alpha, reliability_power)
    except ValueError as exc:
        raise HybridError(str(exc)) from exc
    kinds = []
    labels = []
    for i in range(len(owner)):
        if owner[i] < 0:
            labels.append(f"datum-{i}")
            kinds.append("constraint")
        else:
            r = rows[int(owner[i])]
            labels.append(str(r.get("id")))
            kinds.append(str(r["kind"]))
    rel = reliability_of_system(A, Q, Qx, labels=labels, kinds=kinds, owner=owner,
                                param_names=list(model.names), alpha=ra, power=rp,
                                residuals=v, vtpv=vtpv, dof=int(dof), **_joint_groups(model, owner))
    merge_reliability(result["observations"], rel)
    result["ellipses"] = _hybrid_ellipses(model, rows, active, x, Qx * s0 ** 2, int(dof), dof > 0, result["points"])
    result.update({
        "engine": "ctrlnet.hybrid gauss-newton LS", "mode": "measured", "network_type": "hybrid",
        "network_types": sorted({r["kind"] for r in rows}, key=lambda k: (k not in PLANAR, k)),
        "zeta_grid": geoid.describe() if zeta in GRID_MODELS else None,
        "zeta_model": zeta, "crs": (model.tm or {}).get("crs", crs), "converged": converged, "iterations": iters,
        "n_observations": len(rows), "n_active": len(active), "n_rows": int(n), "n_unknowns": int(u), "dof": int(dof),
        "sigma0_prior": 1.0, "sigma0_hat": s0, "vtpv": vtpv, "global_test_initial": g0, "global_test": gt,
        "snooping": {"test": "w", "alpha": alpha, "critical_value": crit,
                     "removed": [str(rows[k].get("id")) for k in removed], "removed_index": list(removed),
                     "history": history,
                     "stopped_by_limit": bool(len(removed) >= limit and worst[0] > crit)},
        "datum": datum_label, "leveling_datum": datum_label,
        "reliability": rel,
    })
    if robust not in (None, "none"):
        from .robust_irls import RobustError
        try:
            result["robust"] = _robust_block(model, rows, method=robust, k0=robust_k0, k1=robust_k1, c=robust_c,
                                             scale=robust_scale, max_iter=max_iter, x_ls=x_ls, x_baarda=x,
                                             removed=removed)
        except RobustError as exc:
            raise HybridError(str(exc)) from exc
    return result

VCE_ROUNDS = 4

VCE_ORDER_NOTE = ("① 先验随机模型下做 Baarda 数据探测，得到初始剔除集；② 在保留的观测上做方差分量估计"
                  "（此时不带稳健权，避免粗差抬高某一组的方差因子）；③ 用估计出的因子缩放各组协方差，再做 Baarda，"
                  "剔除集有变化则回到②（最多 {n} 轮）；④ 最后才做稳健估计（IGG-III / Huber），稳健权作用在已按方差因子缩放的"
                  "协方差上。粗差在方差分量估计之前先剔除，方差分量又反过来决定下一轮 Baarda 的判据，所以两者交替而不是同时估计。")


def adjust_hybrid(points: Sequence[Mapping[str, Any]], observations: Sequence[Mapping[str, Any]], *,
                  crs: Optional[str] = None, zeta: str = "none", test: str = "w", alpha: float = 0.001,
                  global_alpha: float = 0.05, max_remove: Optional[int] = None, max_iter: int = 30,
                  geoid: Any = None, robust: Optional[str] = None, robust_k0: float = 1.5,
                  robust_k1: float = 3.0, robust_c: float = 1.345, robust_scale: str = "prior",
                  vce: Optional[str] = None, vce_params: Optional[Mapping[str, Any]] = None,
                  leveling_datum: Any = None, quasi_stable: Optional[Sequence[str]] = None,
                  reliability_alpha: Optional[float] = None,
                  reliability_power: Optional[float] = None) -> Dict[str, Any]:
    """Combined measured adjustment (:func:`_adjust_hybrid_core`), optionally with variance component estimation.

    ``vce`` = ``helmert`` | ``forstner`` estimates one variance factor per observation group (distance, angle /
    direction / azimuth, levelling, GNSS baseline; :mod:`ctrlnet.varcomp`) and reports it under ``result["vce"]``.
    ``vce_params``: ``reference`` (group held at factor 1), ``min_redundancy``, ``tol``, ``max_iter``, ``floor``,
    ``cap``.  Order with outlier handling: Baarda (a priori model) -> VCE on the kept rows -> Baarda with the scaled
    covariance (repeat while the removed set changes, at most 4 rounds) -> robust IGG-III / Huber last.
    ``leveling_datum`` / ``quasi_stable`` are the levelling-datum options of the stand-alone levelling adjustment
    (auto / fixed / weighted / free / quasi). Everything else is described at :func:`_adjust_hybrid_core`."""
    from .varcomp import VarCompError, estimate_variance_components, vce_kwargs

    try:
        spec = vce_kwargs(vce, vce_params)
    except VarCompError as exc:
        raise HybridError(str(exc)) from exc
    base = dict(crs=crs, zeta=zeta, test=test, alpha=alpha, global_alpha=global_alpha, max_remove=max_remove,
                max_iter=max_iter, geoid=geoid, leveling_datum=leveling_datum, quasi_stable=quasi_stable,
                reliability_alpha=reliability_alpha, reliability_power=reliability_power)
    robust_kw = dict(robust=robust, robust_k0=robust_k0, robust_k1=robust_k1, robust_c=robust_c,
                     robust_scale=robust_scale)
    if spec["method"] is None:
        return _adjust_hybrid_core(points, observations, **base, **robust_kw)
    res = _adjust_hybrid_core(points, observations, **base)  # (1) a priori model + Baarda
    rows = [dict(r) for r in observations if r.get("enabled", True)]
    model = _Model(points, rows, crs, zeta, geoid)
    _apply_leveling_datum(model, *_resolve_leveling_datum(points, leveling_datum, quasi_stable))
    ids = [str(r.get("id")) for r in rows]
    prior = {"sigma0_hat": res["sigma0_hat"], "statistic": res["global_test"]["statistic"],
             "critical_value": res["global_test"]["critical_value"], "passed": res["global_test"]["passed"],
             "dof": res["dof"], "removed": list(res["snooping"]["removed"])}
    removed = list(res["snooping"]["removed_index"])
    rounds: List[Dict[str, Any]] = []
    block: Dict[str, Any] = {}
    f: Dict[str, float] = {}
    stable = False
    for rnd in range(1, VCE_ROUNDS + 1):
        active = [k for k in range(len(rows)) if k not in removed]
        groups = [g for g in GROUP_LABEL if any(KIND_GROUP[rows[k]["kind"]] == g for k in active)]

        def solve(fac: Mapping[str, float], active=active):
            model.group_scale = dict(fac)
            _, A, v, Q, _, _, owner, _, _, _, _ = _solve(model, active, max_iter)
            own = np.array([KIND_GROUP[rows[k]["kind"]] if k >= 0 else "" for k in owner])
            scale = np.array([float(fac.get(g, 1.0)) if g else 1.0 for g in own])
            return {"A": A, "v": v, "Q0": Q / scale[:, None], "masks": {g: own == g for g in groups}}

        try:
            block = estimate_variance_components(
                solve, groups, method=spec["method"], reference=spec["reference"],
                min_redundancy=spec["min_redundancy"], tol=spec["tol"], max_iter=spec["max_iter"],
                floor=spec["floor"], cap=spec["cap"], alpha=global_alpha)
        except VarCompError as exc:
            raise HybridError(str(exc)) from exc
        f = dict(block["factors"])
        res = _adjust_hybrid_core(points, observations, **base, group_scale=f)  # (3) Baarda with scaled covariance
        new_removed = list(res["snooping"]["removed_index"])
        rounds.append({"round": rnd, "removed_before": [ids[k] for k in removed], "removed_after": [ids[k] for k in new_removed],
                       "factors": dict(f)})
        if set(new_removed) == set(removed):
            stable = True
            break
        removed = new_removed
    model.group_scale = {}
    if robust not in (None, "none"):
        res = _adjust_hybrid_core(points, observations, **base, **robust_kw, group_scale=f)  # (4) robust last
    notes = []
    if not stable:
        notes.append(f"{VCE_ROUNDS} 轮后 Baarda 剔除集仍在变化：因子取自最后一轮估计所用的保留观测集，请检查粗差与分组。")
    if any(g["status"] == "low_redundancy" for g in block["groups"]):
        notes.append("多余度过小的组没有估计（因子保持 1）：该组观测几乎无多余观测，其精度只能由先验给出。")
    if any(g["status"] in ("negative", "floor") for g in block["groups"]):
        notes.append("出现非正的 Helmert 估计，该组因子取下限并冻结（常见原因：该组先验精度过保守、多余观测过少或模型不适合）。")
    block.update(order=VCE_ORDER_NOTE.format(n=VCE_ROUNDS), rounds=rounds, stable=stable, prior=prior, notes=notes,
                 min_redundancy=spec["min_redundancy"])
    res["vce"] = block
    res["sigma0_prior"] = 1.0
    return res


def _global(vtpv: float, dof: int, alpha: float, chi2) -> Dict[str, Any]:
    if dof <= 0:
        return {"statistic": None, "dof": 0, "critical_value": None, "p_value": 1.0, "alpha": alpha, "passed": True}
    crit = float(chi2.isf(alpha, dof))
    return {"statistic": vtpv, "dof": int(dof), "critical_value": crit, "p_value": float(chi2.sf(vtpv, dof)),
            "alpha": alpha, "passed": bool(vtpv <= crit)}


def _hybrid_ellipses(model: _Model, rows, active, x, cov, dof: int, posterior: bool, pts_out) -> Dict[str, Any]:
    """Grid (E, N) ellipses plus ellipsoidal-height σ / 3-D ellipsoid from the (E, N, h) covariance block; relative
    ellipses for every active observation's end points. Grid E/N axes (no meridian-convergence rotation)."""
    from .ellipses import enu_ellipses

    def ids(name: str) -> List[Optional[int]]:
        return [model.index.get((c, name)) for c in ("E", "N", "h")]

    def block(a: str, b: str, dim: int) -> np.ndarray:
        ia, ib = ids(a)[:dim], ids(b)[:dim]
        out = np.zeros((dim, dim))
        for r, i in enumerate(ia):
            for c, j in enumerate(ib):
                if i is not None and j is not None:
                    out[r, c] = cov[i, j]
        return out

    def has_h(n: str) -> bool:  # adjusted height, or a known (fixed) one
        p = model.pts.get(n) or {}
        return ids(n)[2] is not None or bool(p.get("fixed_h") or p.get("fixed_3d"))

    def dim_of(*names: str) -> int:
        return 3 if all(has_h(n) for n in names) else 2

    items = [(n, block(n, n, 3 if ids(n)[2] is not None else 2)) for n in model.pts if ids(n)[0] is not None]
    rel, seen = [], set()
    for k in active:
        ends = model.endpoints(rows[k])
        for a, b in zip(ends[:-1], ends[1:]):
            key = tuple(sorted((a, b)))
            if a == b or key in seen or (ids(a)[0] is None and ids(b)[0] is None):
                continue
            seen.add(key)
            p, q = key
            d = dim_of(p, q)
            C = block(p, p, d) + block(q, q, d) - block(p, q, d) - block(q, p, d)
            (e1, n1), (e2, n2) = model.coord(x, p), model.coord(x, q)
            rel.append((p, q, C, float(np.hypot(e2 - e1, n2 - n1))))
    ell = enu_ellipses(items, rel, dof=dof, posterior=posterior)
    ell["axes"] = "grid E/N + ellipsoidal height h"
    by_name = {e["name"]: e for e in ell["points"]}
    for item in pts_out:
        e = by_name.get(item["name"])
        if e:
            item.update(ellipse_a_mm=e["a_mm"], ellipse_b_mm=e["b_mm"], ellipse_t_deg=e["t_deg"],
                        ellipse95_a_mm=e["a_conf_mm"], ellipse95_b_mm=e["b_conf_mm"])
            if "sigma_U_mm" in e:
                item.update(h95_mm=e["U_conf_mm"], ellipsoid_axes_mm=e["axes3d_mm"],
                            ellipsoid95_axes_mm=e["axes3d_conf_mm"])
    return ell


def _assemble(model: _Model, rows, x, v, Qx, w, red, owner, comp, removed, removal_stat, first_stats, s0, crit):
    s = s0
    pts_out = []
    for name, p in model.pts.items():
        has_en = ("E", name) in model.index
        has_h = ("h", name) in model.index
        used = has_en or has_h or p.get("fixed_3d") or any(name in model.endpoints(r) for r in rows)
        if not used:
            continue
        e, n = model.coord(x, name)
        item: Dict[str, Any] = {"name": name, "E": e, "N": n, "fixed": bool(p.get("fixed")),
                                "fixed_h": bool(p.get("fixed_h")), "fixed_3d": bool(p.get("fixed_3d"))}
        if has_en:
            ie, i_n = model.index[("E", name)], model.index[("N", name)]
            item.update(dE_mm=(e - float(p["E"])) * 1000.0, dN_mm=(n - float(p["N"])) * 1000.0,
                        sigma_E_mm=sqrt(Qx[ie, ie]) * s * 1000.0, sigma_N_mm=sqrt(Qx[i_n, i_n]) * s * 1000.0,
                        sigma_E_mm_prior=sqrt(Qx[ie, ie]) * 1000.0, sigma_N_mm_prior=sqrt(Qx[i_n, i_n]) * 1000.0)
        try:
            h = model.height(x, name)
        except HybridError:
            h = None
        if h is not None:
            z, dz = model.zeta(x, name)
            item.update(h=h, zeta_m=z, H=h - z)
            if has_h:
                ih = model.index[("h", name)]
                g = np.zeros(len(model.names))
                g[ih] = 1.0
                for j, val in dz.items():
                    g[j] -= val
                item["sigma_h_mm"] = sqrt(Qx[ih, ih]) * s * 1000.0
                item["sigma_H_mm"] = sqrt(float(g @ Qx @ g)) * s * 1000.0
                item["sigma_H_mm_prior"] = sqrt(float(g @ Qx @ g)) * 1000.0
            if model.tm is not None:
                X = model.ecef(x, name)
                item.update(X=float(X[0]), Y=float(X[1]), Z=float(X[2]))
        pts_out.append(item)
    zeta_out = []
    for key, label in ((("z", "0"), "zeta0_m"), (("z", "E"), "zeta_slope_E_m_per_km"), (("z", "N"), "zeta_slope_N_m_per_km")):
        if key in model.index:
            j = model.index[key]
            zeta_out.append({"name": label, "value": float(x[j]), "sigma": sqrt(Qx[j, j]) * s})
    by_owner: Dict[int, List[int]] = {}
    for i, k in enumerate(owner):
        if k >= 0:
            by_owner.setdefault(k, []).append(i)
    obs_out = []
    for k, r in enumerate(rows):
        kind = r["kind"]
        ends = model.endpoints(r)
        item = {"id": str(r.get("id")), "kind": kind, "label": "-".join(ends), "ends": ends, "status": "ok"}
        fs = first_stats.get(k)
        item["initial_statistic"] = (fs if kind == "gnss3d" else fs[0]) if fs else None
        if k in removed:
            item.update(status="removed", statistic_at_removal=removal_stat.get(k))
        else:
            idx = by_owner[k]
            unit = 1000.0 if kind in ("distance", "leveling", "gnss3d") else 1.0 / ARCSEC
            res = [float(v[i]) * unit for i in idx]
            st = [float(w[i]) for i in idx]
            rr = [float(red[i]) for i in idx]
            if kind == "gnss3d":
                item.update(residual_mm=res, statistic=st, redundancy=rr)
            else:
                item.update(residual=res[0], residual_unit="mm" if unit == 1000.0 else "arcsec",
                            statistic=st[0], redundancy=rr[0])
            if any(np.isfinite(t) and abs(t) > crit for t in st):
                item["status"] = "flagged"
        item.update(observation_inputs(r))
        obs_out.append(item)
    out = {"points": pts_out, "zeta": zeta_out, "observations": obs_out}
    if zeta_out:
        out["zeta_origin"] = {"E0": model.E0, "N0": model.N0}
    return out


def hybrid_inputs_from_payload(payload: Mapping[str, Any]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], Optional[str]]:
    """Points / observations / CRS for :func:`adjust_hybrid` from a store snapshot payload."""
    from .store import _observation_kind

    pts: Dict[str, Dict[str, Any]] = {}
    for p in payload.get("points") or []:
        pts[str(p["id"])] = {"name": str(p["id"]), "E": float(p["e"]), "N": float(p["n"]),
                             "fixed": p.get("role") == "fixed"}
    for h in payload.get("heights") or []:
        d = pts.setdefault(str(h["id"]), {"name": str(h["id"]), "E": float(h["e"]), "N": float(h["n"]), "fixed": False})
        d.update(H=h.get("H"), fixed_h=bool(h.get("fixed")))
        if h.get("sigma_H") is not None:
            d["sigma_H"] = float(h["sigma_H"])
        elif h.get("sigma_h_m") is not None:
            d["sigma_H"] = float(h["sigma_h_m"])
        elif h.get("sigma_h_mm") is not None:
            d["sigma_H"] = float(h["sigma_h_mm"]) / 1000.0
        if h.get("zeta_m") is not None:
            d["zeta_m"] = float(h["zeta_m"])
    for g in payload.get("ecef") or []:
        d = pts.setdefault(str(g["id"]), {"name": str(g["id"]), "E": float(g["e"]), "N": float(g["n"]), "fixed": False})
        if g.get("X") is not None:
            d["ecef"] = [float(g["X"]), float(g["Y"]), float(g["Z"])]
        elif g.get("lat") is not None:
            d["ecef"] = list(geodetic_to_ecef(g["lat"], g["lon"], g.get("h", 0.0)))
        d["fixed_3d"] = bool(g.get("fixed"))
    rows = []
    for r in payload.get("observations") or []:
        if not r.get("enabled", True):
            continue
        row = dict(r, kind=_observation_kind(r))
        rows.append(row)
    crs = (payload.get("project") or {}).get("crs")
    return list(pts.values()), rows, crs


def _grid_line(g: Optional[Mapping[str, Any]]) -> List[str]:
    """One Markdown bullet naming the zeta grid (provenance for the report)."""
    if not g:
        return []
    src = g.get("source_file") or g.get("name") or "—"
    sha = str(g.get("source_sha256") or "")[:12]
    return [f"- ζ 格网：{g.get('name') or '—'}（{g.get('format')}，{g['nrows']}×{g['ncols']} 节点，间距 "
            f"{g['dlat_deg'] * 60:.2f}′×{g['dlon_deg'] * 60:.2f}′，{g['lat_min']:.3f}…{g['lat_max']:.3f}°N "
            f"{g['lon_min']:.3f}…{g['lon_max']:.3f}°E；双线性内插；来源 {src}" + (f"，sha256 {sha}…" if sha else "") + "）"]


def hybrid_report_markdown(result: Mapping[str, Any], title: str = "联合平差报告（平面 + 水准 + GNSS 三维）") -> str:
    def f(v: Any, d: int = 2) -> str:
        return "—" if v is None else (f"{v:.{d}f}" if isinstance(v, (int, float)) else str(v))

    g0, g = result["global_test_initial"], result["global_test"]
    sn = result["snooping"]
    lines = [f"# {title}", "",
             f"- 引擎：{result['engine']}；CRS：{result.get('crs')}；zeta 模型：{result['zeta_model']}；"
             f"高程基准：{result.get('leveling_datum') or result.get('datum') or 'fixed'}；"
             f"收敛：{'是' if result['converged'] else '否'}（{result['iterations']} 次迭代）",
             f"- 观测 {result['n_observations']}（参与 {result['n_active']}，{result['n_rows']} 行），未知数 {result['n_unknowns']}，"
             f"多余观测 {result['dof']}；验后 σ̂0 = {f(result['sigma0_hat'], 3)}（先验 1）",
             f"- χ²（α = {g['alpha']}）剔除前 {f(g0['statistic'])} / 临界 {f(g0['critical_value'])}（{'通过' if g0['passed'] else '拒绝'}）；"
             f"最终 {f(g['statistic'])} / 临界 {f(g['critical_value'])}（{'通过' if g['passed'] else '拒绝'}）",
             f"- Baarda w 数据探测（临界 {f(sn['critical_value'])}）剔除：{', '.join(sn['removed']) or '无'}"]
    if sn.get("stopped_by_limit"):
        lines.append("- 达到剔除上限；仍有超限观测，请检查残差与检验结果")
    for h in sn.get("history") or []:
        if h.get("tied_with"):
            lines.append(f"- 第 {h['round']} 轮：{h['removed']} 与 {', '.join(h['tied_with'])} 的 |w| 相同（{f(h['statistic'])}），"
                         "粗差无法区分在哪一条观测上（如串联水准路线），剔除对象为任选")
    lines.append("")
    if result.get("zeta_grid"):
        lines += ["## 高程异常格网", ""] + _grid_line(result["zeta_grid"]) + [""]
    if result.get("zeta"):
        lines += ["## 高程异常模型", "", "| 参数 | 值 | σ |", "|---|---:|---:|"]
        lines += [f"| {z['name']} | {z['value']:.4f} | {z['sigma']:.4f} |" for z in result["zeta"]]
        lines.append("")
    lines += ["## 点位", "", "| 点 | E | N | σE/σN mm | H | σH mm | h |", "|---|---:|---:|---:|---:|---:|---:|"]
    for p in result["points"]:
        lines.append(f"| {p['name']} | {f(p['E'], 4)} | {f(p['N'], 4)} | {f(p.get('sigma_E_mm'))}/{f(p.get('sigma_N_mm'))} | "
                     f"{f(p.get('H'), 4)} | {f(p.get('sigma_H_mm'))} | {f(p.get('h'), 4)} |")
    lines += ["", "## 观测", "", "| 观测 | 类型 | 残差 | 统计量 | r | 状态 |", "|---|---|---:|---:|---:|---|"]
    for o in result["observations"]:
        if o["kind"] == "gnss3d":
            res = "/".join(f(v, 1) for v in o.get("residual_mm") or []) + " mm" if o.get("residual_mm") else "—"
            st = f(max(o["statistic"], key=abs)) if o.get("statistic") else f(o.get("statistic_at_removal"))
            rr = f(min(o["redundancy"]), 3) if o.get("redundancy") else "—"
        else:
            res = f"{f(o.get('residual'))} {o.get('residual_unit', '')}" if o.get("residual") is not None else "—"
            st = f(o.get("statistic", o.get("statistic_at_removal")))
            rr = f(o.get("redundancy"), 3)
        lines.append(f"| {o['id']} {o['label']} | {o['kind']} | {res} | {st} | {rr} | {o['status']} |")
    if result.get("reliability"):
        from .reliability import reliability_markdown
        lines.append("")
        lines += reliability_markdown(result["reliability"], "##")
    if result.get("vce"):
        from .varcomp import vce_markdown
        lines.append("")
        lines += vce_markdown(result["vce"], "##")
    if result.get("robust"):
        from .robust_irls import robust_markdown
        lines.append("")
        lines += robust_markdown(result["robust"], "##")
    return "\n".join(lines) + "\n"


__all__ = ["HybridError", "ZETA_MODELS", "adjust_hybrid", "hybrid_inputs_from_payload", "hybrid_report_markdown"]


# ---------------------------------------------------------------------------------------------------------
# design (pre-analysis) of the combined system
# ---------------------------------------------------------------------------------------------------------
def _synthesise_values(points, rows, crs, zeta, geoid=None):
    """Observation values computed from the approximate coordinates (misclosures zero), so that a design
    needs no field values. Two passes: distance sigmas depend on the observed length."""
    filled = []
    for r in rows:
        d = dict(r)
        k = d["kind"]
        if k in ("distance", "leveling") and d.get("value_m") is None:
            d["value_m"] = 1.0 if k == "distance" else 0.0
        if k in PLANAR[1:] and _angle_value(d) is None:
            d["value_rad"] = 0.0
        if k == "gnss3d" and any(d.get(c) is None for c in ("dX", "dY", "dZ")):
            d.update(dX=0.0, dY=0.0, dZ=0.0)
        filled.append(d)
    for _ in range(2):
        model = _Model(points, filled, crs, zeta, geoid)
        A, l, Q, owner, comp = model.linearise(model.x0, list(range(len(filled))))
        out = [dict(r) for r in filled]
        for i, k in enumerate(owner):
            if k < 0:
                continue
            r, kind = out[k], out[k]["kind"]
            if kind in ("distance", "leveling"):
                r["value_m"] = float(r["value_m"]) - float(l[i])
            elif kind in PLANAR[1:]:
                r["value_rad"] = (_angle_value(r) - float(l[i])) % TWO_PI
                r.pop("value_deg", None)
            elif kind == "gnss3d":
                key = ("dX", "dY", "dZ")[comp[i]]
                r[key] = float(r[key]) - float(l[i])
        filled = out
    return filled


def design_hybrid(points: Sequence[Mapping[str, Any]], observations: Sequence[Mapping[str, Any]], *,
                  crs: Optional[str] = None, zeta: str = "none", confidence: float = 0.95,
                  geoid: Any = None, leveling_datum: Any = None,
                  quasi_stable: Optional[Sequence[str]] = None) -> Dict[str, Any]:
    """A-priori precision and reliability of the combined planar + levelling + 3-D GNSS system.

    Same model, datum and stochastic model as :func:`adjust_hybrid`; observed values are not needed (they
    are synthesised from the approximate coordinates). Output per point: σE/σN/mp, ``confidence`` error
    ellipse, σh/σH (and ζ parameter σ); per observation: r_i and MDB = sqrt(λ0) / sqrt((P Qv P)_ii) with
    λ0 = 7.849 (α 0.05 two-sided, power 0.80, the package convention), per X/Y/Z component for baselines.
    """
    from scipy.stats import chi2 as chi2_dist

    from .reliability import LAMBDA0_DEFAULT

    rows = [dict(r) for r in observations if r.get("enabled", True)]
    if not rows:
        raise HybridError("没有可用于联合设计的观测")
    rows = _synthesise_values(points, rows, crs, zeta, geoid)
    mode, stable, datum_label = _resolve_leveling_datum(points, leveling_datum, quasi_stable)
    model = _Model(points, rows, crs, zeta, geoid)
    _apply_leveling_datum(model, mode, stable, datum_label)
    A, _l, Q, owner, comp = model.linearise(model.x0, list(range(len(rows))))
    P = np.linalg.inv(Q)
    N = A.T @ P @ A
    Qx, _dx, rank = _factor_normal(N, np.zeros(N.shape[0]), _height_inner(model, model.x0))
    Qv = Q - A @ Qx @ A.T
    red = np.clip(np.diag(Qv @ P), 0.0, 1.0)
    pqp = np.clip(np.diag(P @ Qv @ P), 0.0, None)
    delta0 = sqrt(LAMBDA0_DEFAULT)
    k2 = sqrt(float(chi2_dist.ppf(confidence, 2)))
    x = model.x0
    pts_out = []
    for name, p in model.pts.items():
        has_en, has_h = ("E", name) in model.index, ("h", name) in model.index
        if not (has_en or has_h or p.get("fixed_3d") or any(name in model.endpoints(r) for r in rows)):
            continue
        e, n = model.coord(x, name)
        item: Dict[str, Any] = {"name": name, "E": e, "N": n, "fixed": bool(p.get("fixed")),
                                "fixed_h": bool(p.get("fixed_h")), "fixed_3d": bool(p.get("fixed_3d"))}
        if has_en:
            ie, i_n = model.index[("E", name)], model.index[("N", name)]
            C = Qx[np.ix_([ie, i_n], [ie, i_n])]
            se, sn = sqrt(C[0, 0]) * 1000.0, sqrt(C[1, 1]) * 1000.0
            ev, vec = np.linalg.eigh(C)
            a, b = sqrt(max(ev[1], 0.0)), sqrt(max(ev[0], 0.0))
            az = (np.degrees(np.arctan2(vec[0, 1], vec[1, 1])) % 180.0)
            item.update(sigma_E_mm=se, sigma_N_mm=sn, mp_mm=hypot(se, sn),
                        ellipse={"a_mm": a * k2 * 1000.0, "b_mm": b * k2 * 1000.0, "azimuth_deg": float(az),
                                 "confidence": confidence})
        if has_h:
            ih = model.index[("h", name)]
            g = np.zeros(len(model.names))
            g[ih] = 1.0
            z, dz = model.zeta(x, name)
            for j, val in dz.items():
                g[j] -= val
            item.update(sigma_h_mm=sqrt(Qx[ih, ih]) * 1000.0, sigma_H_mm=sqrt(float(g @ Qx @ g)) * 1000.0)
        pts_out.append(item)
    zeta_out = [{"name": label, "sigma": sqrt(Qx[model.index[key], model.index[key]])}
                for key, label in ((("z", "0"), "zeta0_m"), (("z", "E"), "zeta_slope_E_m_per_km"),
                                   (("z", "N"), "zeta_slope_N_m_per_km")) if key in model.index]
    by_owner: Dict[int, List[int]] = {}
    for i, k in enumerate(owner):
        if k >= 0:
            by_owner.setdefault(k, []).append(i)
    obs_out = []
    for k, r in enumerate(rows):
        kind, ends = r["kind"], model.endpoints(r)
        idx = by_owner[k]
        unit = 1000.0 if kind in ("distance", "leveling", "gnss3d") else 1.0 / ARCSEC
        mdb = [float(delta0 / sqrt(pqp[i]) * unit) if red[i] > 1e-10 and pqp[i] > 0 else None for i in idx]
        sig = [float(sqrt(Q[i, i]) * unit) for i in idx]
        item = {"id": str(r.get("id")), "kind": kind, "label": "-".join(ends), "ends": ends,
                "unit": "mm" if unit == 1000.0 else "arcsec"}
        if kind == "gnss3d":
            item.update(sigma_xyz=sig, r_xyz=[float(red[i]) for i in idx], mdb_xyz=mdb,
                        r_i=float(min(red[i] for i in idx)),
                        mdb=max((m for m in mdb if m is not None), default=None))
        else:
            item.update(sigma=sig[0], r_i=float(red[idx[0]]), mdb=mdb[0])
        obs_out.append(item)
    n, u = A.shape
    from .reliability import merge_reliability, reliability_of_system
    kinds_d, labels_d = [], []
    for i in range(len(owner)):
        if owner[i] < 0:
            labels_d.append(f"datum-{i}"); kinds_d.append("constraint")
        else:
            r = rows[int(owner[i])]
            labels_d.append(str(r.get("id"))); kinds_d.append(str(r["kind"]))
    rel = reliability_of_system(A, Q, Qx, labels=labels_d, kinds=kinds_d, owner=owner,
                                param_names=list(model.names), alpha=0.05, power=0.80, **_joint_groups(model, owner))
    merge_reliability(obs_out, rel)
    free_en = [p for p in pts_out if "sigma_E_mm" in p]
    free_h = [p for p in pts_out if "sigma_H_mm" in p and not p["fixed_h"]]
    real = [i for i in range(n) if owner[i] >= 0]
    summary = {"n_points": len(pts_out), "n_observations": len(rows), "n_rows": int(len(real)),
               "n_unknowns": int(u), "dof": int(n - rank), "leveling_datum": datum_label, "datum": datum_label,
               "max_sigma_E_mm": max((p["sigma_E_mm"] for p in free_en), default=None),
               "max_sigma_N_mm": max((p["sigma_N_mm"] for p in free_en), default=None),
               "max_mp_mm": max((p["mp_mm"] for p in free_en), default=None),
               "max_sigma_H_mm": max((p["sigma_H_mm"] for p in free_h), default=None),
               "min_r_i": float(min(red[i] for i in real)) if real else None,
               "trace_r": float(sum(red[i] for i in real))}
    by_kind: Dict[str, Optional[float]] = {}
    for o in obs_out:
        if o["mdb"] is not None:
            by_kind[o["kind"]] = max(by_kind.get(o["kind"]) or 0.0, o["mdb"])
    summary["max_mdb_by_kind"] = by_kind
    summary["delta0"] = rel["delta0"]
    summary["alpha"] = rel["alpha"]
    summary["power"] = rel["power"]
    summary["max_external_mm"] = rel["max_external_mm"]
    ellipses = _hybrid_ellipses(model, rows, list(range(len(rows))), model.x0, Qx, int(n - rank), False, [])
    ellipses["a_priori"] = True
    return {"engine": "ctrlnet.hybrid design", "mode": "design", "network_type": "hybrid", "ellipses": ellipses,
            "network_types": sorted({r["kind"] for r in rows}, key=lambda k: (k not in PLANAR, k)),
            "zeta_grid": geoid.describe() if zeta in GRID_MODELS else None,
            "zeta_model": zeta, "crs": (model.tm or {}).get("crs", crs), "lambda0": LAMBDA0_DEFAULT,
            "delta0": rel["delta0"], "reliability": rel,
            "confidence": confidence, "summary": summary, "points": pts_out, "zeta": zeta_out,
            "observations": obs_out}


def hybrid_design_markdown(result: Mapping[str, Any], heading: str = "##") -> List[str]:
    """Markdown lines for a :func:`design_hybrid` result (headings at level ``heading``)."""
    def f(v: Any, d: int = 2) -> str:
        return "—" if v is None else f"{float(v):.{d}f}"

    s = result["summary"]
    lines = [f"- 联合设计：平面 + 水准 + GNSS 三维同一法方程；CRS {result.get('crs')}，ζ 模型 {result.get('zeta_model')}；"
             f"观测 {s['n_observations']}（{s['n_rows']} 行），未知数 {s['n_unknowns']}，多余观测 {s['dof']}；"
             f"λ0 = {f(result['lambda0'], 3)}",
             f"- 最大 σE / σN / mp：{f(s['max_sigma_E_mm'])} / {f(s['max_sigma_N_mm'])} / {f(s['max_mp_mm'])} mm；"
             f"最大 σH：{f(s['max_sigma_H_mm'])} mm；最小 r_i：{f(s['min_r_i'], 3)}"] + _grid_line(result.get("zeta_grid")) + [""]
    if result.get("zeta"):
        lines += [" · ".join(f"σ({z['name']}) = {f(z['sigma'], 4)}" for z in result["zeta"]), ""]
    lines += [f"{heading} 联合设计：点位先验精度", "",
              f"| 点 | σE mm | σN mm | mp mm | 椭圆 a/b mm（{int(round(result['confidence'] * 100))}%） | σH mm |",
              "|---|---:|---:|---:|---:|---:|"]
    for p in result["points"]:
        el = p.get("ellipse")
        lines.append(f"| {p['name']}{'（固定）' if p['fixed'] or p['fixed_3d'] else ''} | {f(p.get('sigma_E_mm'))} | "
                     f"{f(p.get('sigma_N_mm'))} | {f(p.get('mp_mm'))} | "
                     f"{(f(el['a_mm']) + ' / ' + f(el['b_mm'])) if el else '—'} | {'固定' if p.get('fixed_h') else f(p.get('sigma_H_mm'))} |")
    lines += ["", f"{heading} 联合设计：观测可靠性", "",
              f"- α0={f(result.get('reliability', {}).get('alpha', 0.05), 3)}，功效 {f(result.get('reliability', {}).get('power', 0.80), 2)}；"
              f"δ0={f(result.get('delta0') or result.get('reliability', {}).get('delta0'), 3)}，λ0={f(result.get('lambda0'), 3)}（设计默认 α=0.05）",
              "",
              "| 观测 | 类型 | σ | r_i | MDB | 外部最大影响/mm | 影响点 |", "|---|---|---:|---:|---:|---:|---|"]
    for o in result["observations"]:
        u = "″" if o["unit"] == "arcsec" else " mm"
        if o["kind"] == "gnss3d":
            sig = "/".join(f(v, 1) for v in o["sigma_xyz"]) + u
            rr = "/".join(f(v, 3) for v in o["r_xyz"])
            mdb = "/".join(f(v, 1) for v in o["mdb_xyz"]) + u
        else:
            sig, rr, mdb = f(o["sigma"]) + u, f(o["r_i"], 3), (f(o["mdb"], 1) + u) if o["mdb"] is not None else "—"
        ext = f(o.get("external_max_norm_mm") if o.get("external_max_norm_mm") is not None else o.get("external_max_mm"))
        lines.append(f"| {o['id']} {o['label']} | {o['kind']} | {sig} | {rr} | {mdb} | {ext} | {o.get('external_point') or '—'} |")
    from .reliability import joint_markdown
    lines += joint_markdown(result.get("reliability") or {}, "##")
    return lines + [""]
