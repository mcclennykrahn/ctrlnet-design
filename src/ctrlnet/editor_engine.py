"""中性编辑器用的设计态精度：走产品的新平差引擎（:mod:`ctrlnet.adjustment`），输出严格单位。

编辑器的网是「设计网」：点坐标就是点库里的坐标，没有观测值，只有观测的先验精度，所以平差只给出协方差
（不会改动坐标）。与库级论文核 :mod:`ctrlnet.thesis` 的对应关系：

* 点库的 ``x``（北）、``y``（东）对应新引擎的 ``N``、``E``；于是新引擎的方位角（从北顺时针）与论文核的
  atan2(Δy, Δx) 完全相同，角度观测行不会出现符号差异；
* 角度先验 σ = ``mw_arcsec``（″），距离先验 σ = ``a_mm + b_ppm·S``（论文式 3-37 的线性模型），都是绝对中误差；
* 新引擎协方差单位 m²，这里换成 mm²（×10⁶）。论文核的 ``Q = (BᵀPB)⁻¹`` 以单位权 σ0 = ``mw_arcsec`` 给出，
  单位 mm²/″²，所以 ``协方差 mm² = mw²·Q``，``Q = 协方差 mm² / mw²``；
* 论文核另有「论文数值口径」``Q/100``（cm² 缩放口径），这里不再使用。

两核的差别只在：论文核的边长相对中误差分母取 ``S / 0.01 m``（论文图 5-7 反推，与观测精度无关），新引擎
按协方差传播得到 ``S / σ_S``；一条两端都是已知点的边在新引擎里 σ_S = 0。
"""

from __future__ import annotations

from dataclasses import dataclass
from math import hypot
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

from .adjustment import AdjustmentResult, solve
from .model import Angle, Distance, Network, Point
from .precision import edge_gradient, ellipse_from_cov

M2_TO_MM2 = 1.0e6


@dataclass
class EnginePrecision:
    """设计态精度（严格单位）。``unknown`` 保持点库顺序。"""

    result: AdjustmentResult
    unknown: List[str]
    mw_arcsec: float

    # ---- 规模 ----------------------------------------------------------------
    @property
    def n_rows(self) -> int:
        return int(self.result.n_rows)

    @property
    def rank(self) -> int:
        return int(self.result.rank)

    @property
    def redundancy(self) -> int:
        return int(self.result.redundancy)

    @property
    def design_shape(self) -> Tuple[int, int]:
        return int(self.result.A.shape[0]), int(self.result.A.shape[1])

    # ---- 点精度（x = N，y = E） ----------------------------------------------
    def cov_mm2(self, name: str) -> Tuple[float, float, float]:
        """``(σ²_x, σ²_y, σ_xy)``，单位 mm²。"""
        c = self.result.point_covariance(name) * M2_TO_MM2  # [[EE, EN], [NE, NN]]
        return float(c[1, 1]), float(c[0, 0]), float(c[0, 1])

    def q(self, name: str) -> Tuple[float, float, float]:
        """``(Qxx, Qyy, Qxy)``，单位 mm²/″²（= 协方差 mm² / mw²）。"""
        s2 = self.mw_arcsec * self.mw_arcsec
        cxx, cyy, cxy = self.cov_mm2(name)
        return cxx / s2, cyy / s2, cxy / s2

    def mp_mm(self, name: str) -> float:
        cxx, cyy, _ = self.cov_mm2(name)
        return float(np.sqrt(max(cxx + cyy, 0.0)))

    def ellipse(self, name: str) -> Dict[str, float]:
        """标准误差椭圆：半轴 mm，长轴方位角 ``phi_E_deg``（点库 x 轴起、向 y 轴为正，与论文核同义）。"""
        cxx, cyy, cxy = self.cov_mm2(name)
        e = ellipse_from_cov(np.array([[cyy, cxy], [cxy, cxx]]), None)  # 新引擎顺序 (E, N) = (y, x)
        return {"E_mm": float(e.standard_major), "F_mm": float(e.standard_minor), "phi_E_deg": float(e.azimuth_deg)}

    def weakest_point(self) -> str:
        values = {name: self.mp_mm(name) for name in self.unknown}
        return max(values, key=values.get)

    def edge_sigma_mm(self, frm: str, to: str) -> float:
        """边长中误差（mm），按协方差传播；两端都是已知点时为 0。"""
        g = edge_gradient(self.result, frm, to)
        cols = np.flatnonzero(g)
        if cols.size == 0:
            return 0.0
        var = float(g[cols] @ self.result.Cx[np.ix_(cols, cols)] @ g[cols])
        return float(np.sqrt(max(var, 0.0)) * 1000.0)


def solve_design(
    points: Dict[str, Tuple[float, float]],
    *,
    unknown: Sequence[str],
    known: Sequence[str],
    angles: Sequence[Tuple[str, str, str]],
    distances: Sequence[Tuple[str, str]],
    mw_arcsec: float,
    distance_a_mm: float,
    distance_b_ppm: float,
    distance_factors: Optional[Sequence[float]] = None,
) -> EnginePrecision:
    """点库坐标（x 北、y 东，m）+ 观测先验 → :class:`EnginePrecision`。

    秩亏、点重合等由 :mod:`ctrlnet.exceptions` 里的异常抛出，调用方负责翻译。
    """
    known_set = {str(k) for k in known}
    pts = [Point(name, E=float(y), N=float(x), fixed=name in known_set) for name, (x, y) in points.items()]
    obs: List[Any] = []
    for back, station, fore in angles:
        obs.append(Angle(back, station, fore, sigma_arcsec=float(mw_arcsec)))
    if distance_factors is not None and len(distance_factors) != len(distances):
        raise ValueError("distance_factors 与 distances 长度不一致")
    for i, (frm, to) in enumerate(distances):
        f = 1.0 if distance_factors is None else float(distance_factors[i])  # 取均值的重复观测：σ 整体乘 f（a、b 同乘）
        obs.append(Distance(frm, to, a=f * float(distance_a_mm) / 1000.0, b_ppm=f * float(distance_b_ppm), sigma_model="linear"))
    for frm, to in distances:
        if hypot(points[to][0] - points[frm][0], points[to][1] - points[frm][1]) <= 0.0:
            raise ValueError(f"点 {frm!r} 与 {to!r} 重合")
    result = solve(Network(pts, obs, name="editor"), datum="fixed")
    return EnginePrecision(result=result, unknown=[str(n) for n in unknown], mw_arcsec=float(mw_arcsec))
