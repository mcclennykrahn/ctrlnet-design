"""控制网等级表与测距先验中误差/定权（中性规范模块）。

默认等级表（二等～二级）取自论文表 3-1，**不是**已核对过的国家标准条文；系数只作默认值使用，
结果里不应据此声称符合某项规范。需要其它规范时，请在调用处自行给出 ``a_mm`` / ``b_ppm`` /
测角中误差，而不要改动这张表。

本模块不依赖论文专用代码；:mod:`ctrlnet.thesis` 为兼容旧导入而重新导出同名对象。
"""

from __future__ import annotations

from dataclasses import dataclass
from math import hypot, isfinite
from typing import Dict, Optional, Tuple, Union

# ---------------------------------------------------------------------------
# 表 3-1：控制网等级
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ControlGrade:
    """等级表的一行（默认取值来自论文表 3-1，未与国家标准核对）。"""

    name: str
    mean_side_km: Optional[float]
    angle_sigma_arcsec: float
    a_mm: float
    b_ppm: float
    max_relative_denominator: int

    @property
    def label(self) -> str:
        return self.name

    @property
    def max_relative(self) -> float:
        return 1.0 / self.max_relative_denominator


GRADES: Tuple[ControlGrade, ...] = (
    ControlGrade("二等", 9.0, 1.0, 10.0, 2.0, 120000),
    ControlGrade("三等", 5.0, 1.8, 10.0, 5.0, 80000),
    ControlGrade("四等", 2.0, 2.5, 10.0, 10.0, 45000),
    ControlGrade("一级", 1.0, 5.0, 10.0, 10.0, 20000),
    ControlGrade("二级", None, 10.0, 15.0, 20.0, 10000),
)
GRADE_TABLE: Dict[str, ControlGrade] = {g.name: g for g in GRADES}


def get_grade(name: Union[str, ControlGrade]) -> ControlGrade:
    """按名称取等级参数。"""
    if isinstance(name, ControlGrade):
        return name
    key = str(name).strip()
    aliases = {"2": "二等", "3": "三等", "4": "四等", "1": "一级", "二": "二级"}
    if key in GRADE_TABLE:
        return GRADE_TABLE[key]
    if key in aliases:
        return GRADE_TABLE[aliases[key]]
    raise ValueError(f"未知控制网等级 {name!r}，可选：{', '.join(GRADE_TABLE)}")


def suggest_grade(mean_side_m: float) -> ControlGrade:
    """按平均边长建议等级（表 3-1）。

    等级区间：≥9 km 二等；[5, 9) km 三等；[2, 5) km 四等；
    [1, 2) km 一级；<1 km 二级。``二级`` 的平均边长为“<1 km”。
    """
    mean_km = float(mean_side_m) / 1000.0
    if not isfinite(mean_km) or mean_km <= 0.0:
        raise ValueError("平均边长必须为正的有限值")
    if mean_km >= 9.0:
        return GRADE_TABLE["二等"]
    if mean_km >= 5.0:
        return GRADE_TABLE["三等"]
    if mean_km >= 2.0:
        return GRADE_TABLE["四等"]
    if mean_km >= 1.0:
        return GRADE_TABLE["一级"]
    return GRADE_TABLE["二级"]


def grade_from_mean_side(mean_side_m: float) -> ControlGrade:
    """``suggest_grade`` 的别名。"""
    return suggest_grade(mean_side_m)


# ---------------------------------------------------------------------------
# 测距先验中误差与定权
# ---------------------------------------------------------------------------


def distance_sigma_mm(
    s_m: float,
    *,
    a_mm: float,
    b_ppm: float,
    model: str = "quadrature",
) -> float:
    """测距先验中误差（mm）。

    ``model="linear"``：``a + b·S``（S 以 km 计，论文式 3-37）；
    ``model="quadrature"``：``sqrt(a² + (b·S)²)``。
    """
    s_km = abs(float(s_m)) / 1000.0
    a = float(a_mm)
    b = float(b_ppm)
    choice = str(model).strip().lower()
    if choice == "linear":
        return a + b * s_km
    if choice in ("quadrature", "sqrt", "rss"):
        return hypot(a, b * s_km)
    raise ValueError("model 只能是 'linear' 或 'quadrature'")


def distance_sigma_m(
    s_m: float,
    *,
    a_mm: float,
    b_ppm: float,
    model: str = "quadrature",
) -> float:
    """与 :func:`distance_sigma_mm` 相同，返回米。"""
    return distance_sigma_mm(s_m, a_mm=a_mm, b_ppm=b_ppm, model=model) / 1000.0


def distance_weight(
    s_m: float,
    *,
    a_mm: float,
    b_ppm: float,
    model: str = "linear",
    sigma0: float = 1.0,
) -> float:
    """论文式 3-36 的权 ``P = σ0² / σS²``（σS 以 mm 计）。"""
    sigma_mm = distance_sigma_mm(s_m, a_mm=a_mm, b_ppm=b_ppm, model=model)
    return float(sigma0) ** 2 / (sigma_mm * sigma_mm)


def grade_distance_sigma_mm(
    s_m: float,
    grade: Union[str, ControlGrade],
    *,
    model: str = "linear",
) -> float:
    """按等级表参数计算测距先验中误差。"""
    g = get_grade(grade)
    return distance_sigma_mm(s_m, a_mm=g.a_mm, b_ppm=g.b_ppm, model=model)


