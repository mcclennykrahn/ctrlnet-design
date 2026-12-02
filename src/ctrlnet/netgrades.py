"""控制网等级表与测距先验中误差/定权（中性规范模块）。

默认等级表（二等～二级）取自论文表 3-1，**不是**已核对过的国家标准条文；系数只作默认值使用，
结果里不应据此声称符合某项规范。需要标准数值时可选 ``GB50026_2020_TABLE``（已逐格对照
GB 50026-2020 表 3.2.1 / 3.4.1，见 :func:`verify_thesis_table`），或用 :func:`custom_grade`
自定义；默认表本身不会被改动。

本模块不依赖论文专用代码；:mod:`ctrlnet.thesis` 为兼容旧导入而重新导出同名对象。
"""

from __future__ import annotations

from dataclasses import dataclass
from math import hypot, isfinite
from typing import Any, Dict, List, Mapping, Optional, Tuple, Union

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


def get_grade(name: Union[str, ControlGrade], table: Optional[str] = None) -> ControlGrade:
    """按名称取等级参数；``table`` 缺省为论文表 3-1，可选 ``"gb50026-2020"``（见 :func:`grade_table`）。"""
    if isinstance(name, ControlGrade):
        return name
    key = str(name).strip()
    aliases = {"2": "二等", "3": "三等", "4": "四等", "1": "一级", "二": "二级"}
    rows = GRADE_TABLE if table in (None, THESIS_TABLE_ID) else grade_table(table)
    if key in rows:
        return rows[key]
    if key in aliases:
        return rows[aliases[key]]
    raise ValueError(f"未知控制网等级 {name!r}，可选：{', '.join(rows)}")


def suggest_grade(mean_side_m: float, table: Optional[str] = None) -> ControlGrade:
    """按平均边长建议等级（缺省表 3-1；``table="gb50026-2020"`` 时以国标各等级平均边长 9/4.5/2/1/0.5 km 为下限，属本软件的建议规则，非标准条文）。

    等级区间：≥9 km 二等；[5, 9) km 三等；[2, 5) km 四等；
    [1, 2) km 一级；<1 km 二级。``二级`` 的平均边长为“<1 km”。
    """
    mean_km = float(mean_side_m) / 1000.0
    if not isfinite(mean_km) or mean_km <= 0.0:
        raise ValueError("平均边长必须为正的有限值")
    if table not in (None, THESIS_TABLE_ID):
        rows = grade_table(table)
        for name in ("二等", "三等", "四等", "一级"):
            if mean_km >= float(rows[name].mean_side_km):
                return rows[name]
        return rows["二级"]
    if mean_km >= 9.0:
        return GRADE_TABLE["二等"]
    if mean_km >= 5.0:
        return GRADE_TABLE["三等"]
    if mean_km >= 2.0:
        return GRADE_TABLE["四等"]
    if mean_km >= 1.0:
        return GRADE_TABLE["一级"]
    return GRADE_TABLE["二级"]


def grade_from_mean_side(mean_side_m: float, table: Optional[str] = None) -> ControlGrade:
    """``suggest_grade`` 的别名。"""
    return suggest_grade(mean_side_m, table)


# ---------------------------------------------------------------------------
# GB 50026-2020《工程测量标准》核对表（可选；默认表与论文模式不受影响）
# ---------------------------------------------------------------------------

THESIS_TABLE_ID = "thesis"
GB50026_TABLE_ID = "gb50026-2020"
CUSTOM_GRADE_NAME = "自定义"

GB50026_2020_EDITION = "GB 50026-2020《工程测量标准》（2021-06-01 施行，替代 GB 50026-2007）"
GB50026_2020_SOURCES: Tuple[Dict[str, str], ...] = (
    {
        "id": "table-3.2.1",
        "title": "表 3.2.1 各等级卫星定位测量控制网的主要技术指标",
        "gives": "基线平均长度、固定误差 A、比例误差系数 B、约束点间边长相对中误差、约束平差后最弱边相对中误差",
    },
    {
        "id": "table-3.4.1",
        "title": "表 3.4.1 各等级三角形网测量的主要技术要求",
        "gives": "平均边长、测角中误差、测边相对中误差、最弱边边长相对中误差、测回数、三角形最大闭合差",
    },
)
GB50026_2020_ORIGIN = (
    "陕西省应急管理厅公开页 snamr.shaanxi.gov.cn/sy/ztzl/sbgxhxfpyjhx/bzcx/gjbz/202410/t20241015_3438935.html"
    " 所附 GB 50026-2020 扫描 PDF（中国计划出版社 2021 年 2 月第 1 版）；表 3.2.1 位于 PDF 第 23 页，表 3.4.1 位于第 40 页，"
    "为扫描图像，数值由人工逐格读取并与 2007 版文本层（兰州交通大学公开 PDF 文本）交叉比对。"
)

# 数值：(平均边长 km, 测角中误差 ″, A mm（上限）, B mm/km（上限）, 最弱边相对中误差分母, 约束点间边长相对中误差分母)
_GB50026_2020_ROWS: Tuple[Tuple[str, float, float, float, float, int, int], ...] = (
    ("二等", 9.0, 1.0, 10.0, 2.0, 120000, 250000),
    ("三等", 4.5, 1.8, 10.0, 5.0, 70000, 150000),
    ("四等", 2.0, 2.5, 10.0, 10.0, 40000, 100000),
    ("一级", 1.0, 5.0, 10.0, 20.0, 20000, 40000),
    ("二级", 0.5, 10.0, 10.0, 40.0, 10000, 20000),
)
GB50026_2020_GRADES: Tuple[ControlGrade, ...] = tuple(
    ControlGrade(name, side, sigma, a, b, den) for name, side, sigma, a, b, den, _ in _GB50026_2020_ROWS
)
GB50026_2020_TABLE: Dict[str, ControlGrade] = {g.name: g for g in GB50026_2020_GRADES}
# 表 3.2.1 / 3.4.1 的“约束点间边长（测边）相对中误差”≤1/N；ControlGrade 没有对应字段，单列。
GB50026_2020_CONSTRAINED_EDGE_DENOMINATOR: Dict[str, int] = {row[0]: row[6] for row in _GB50026_2020_ROWS}

# 字段含义与对应关系（核对表用）
_FIELD_LABELS = {
    "mean_side_km": ("平均边长 (km)", "表 3.2.1“基线平均长度”/表 3.4.1“平均边长”"),
    "angle_sigma_arcsec": ("测角中误差 (″)", "表 3.4.1“测角中误差”"),
    "a_mm": ("固定误差 A (mm)", "表 3.2.1“固定误差 A”（≤10，为上限）"),
    "b_ppm": ("比例误差系数 B (mm/km)", "表 3.2.1“比例误差系数 B”（为上限）"),
    "max_relative_denominator": ("最弱边相对中误差 1/N", "表 3.2.1“约束平差后最弱边相对中误差”= 表 3.4.1“最弱边边长相对中误差”"),
}


def grade_table(table: Optional[str] = None) -> Dict[str, ControlGrade]:
    """按编号取等级表：``"thesis"``（缺省，论文表 3-1，未核对）或 ``"gb50026-2020"``（已核对）。"""
    if table in (None, "", THESIS_TABLE_ID):
        return GRADE_TABLE
    if table == GB50026_TABLE_ID:
        return GB50026_2020_TABLE
    raise ValueError(f"未知等级表 {table!r}，可选：{THESIS_TABLE_ID}, {GB50026_TABLE_ID}")


def grade_table_options() -> List[Dict[str, Any]]:
    """可供产品界面选择的等级表及其核对状态。"""
    return [
        {"id": THESIS_TABLE_ID, "label": "内置默认表（默认，未与国标核对）", "verified": False},
        {"id": GB50026_TABLE_ID, "label": "GB 50026-2020 表 3.2.1 / 3.4.1（已核对）", "verified": True},
    ]


def grade_row(grade: ControlGrade, *, source: Optional[str] = None) -> Dict[str, Any]:
    row: Dict[str, Any] = {
        "name": grade.name,
        "mean_side_km": grade.mean_side_km,
        "angle_sigma_arcsec": grade.angle_sigma_arcsec,
        "a_mm": grade.a_mm,
        "b_ppm": grade.b_ppm,
        "max_relative_denominator": grade.max_relative_denominator,
    }
    if source is not None:
        row["source"] = source
    return row


def verify_thesis_table() -> List[Dict[str, Any]]:
    """把论文表 3-1 的每个数值与 GB 50026-2020 逐项比对。

    ``status``：``verified`` 与国标一致；``inconsistent`` 与国标不同（给出国标值）。
    论文表没有的列（约束点间边长相对中误差）另见 :data:`GB50026_2020_CONSTRAINED_EDGE_DENOMINATOR`。
    """
    rows: List[Dict[str, Any]] = []
    for name, thesis in GRADE_TABLE.items():
        std = GB50026_2020_TABLE[name]
        for field, (label, where) in _FIELD_LABELS.items():
            t, g = getattr(thesis, field), getattr(std, field)
            rows.append(
                {
                    "grade": name,
                    "field": field,
                    "label": label,
                    "thesis": t,
                    "gb50026_2020": g,
                    "status": "verified" if t == g else "inconsistent",
                    "source": where,
                }
            )
    return rows


# ---------------------------------------------------------------------------
# 用户自定义等级（存入工程；不属于任何标准）
# ---------------------------------------------------------------------------

_CUSTOM_LIMITS = {
    "angle_sigma_arcsec": (0.0, 60.0, "测角中误差(″)"),
    "a_mm": (0.0, 1000.0, "测距固定误差 a(mm)"),
    "b_ppm": (0.0, 1000.0, "测距比例误差系数 b(mm/km)"),
}


def custom_grade(raw: Mapping[str, Any]) -> ControlGrade:
    """校验并生成自定义等级（名称固定为 ``自定义``）。

    必须给出测角中误差(>0)、a、b（≥0 且不同时为 0，保证测距权有限）与最弱边相对中误差分母（正整数）；
    平均边长可省略。数值全部由用户负责，不代表任何标准。
    """
    if not isinstance(raw, Mapping):
        raise ValueError("自定义等级必须是对象")

    def number(key: str, label: str) -> float:
        try:
            value = float(raw[key])
        except (KeyError, TypeError, ValueError):
            raise ValueError(f"自定义等级缺少有效的{label}") from None
        if not isfinite(value):
            raise ValueError(f"{label}必须是有限数")
        return value

    values: Dict[str, float] = {}
    for key, (low, high, label) in _CUSTOM_LIMITS.items():
        value = number(key, label)
        if key == "angle_sigma_arcsec":
            if not low < value <= high:
                raise ValueError(f"{label}须在 (0, {high:g}] 内")
        elif not low <= value <= high:
            raise ValueError(f"{label}须在 [0, {high:g}] 内")
        values[key] = value
    if values["a_mm"] == 0.0 and values["b_ppm"] == 0.0:
        raise ValueError("测距 a 与 b 不能同时为 0（权会无穷大）")
    den = number("max_relative_denominator", "最弱边相对中误差分母")
    if den != int(den) or not 1 <= den <= 100_000_000:
        raise ValueError("最弱边相对中误差分母须为 1～100000000 的整数")
    side_raw = raw.get("mean_side_km")
    side: Optional[float] = None
    if side_raw not in (None, ""):
        try:
            side = float(side_raw)
        except (TypeError, ValueError):
            raise ValueError("平均边长须为数字或留空") from None
        if not isfinite(side) or not 0 < side <= 1000:
            raise ValueError("平均边长须在 (0, 1000] km 内，或留空")
    return ControlGrade(CUSTOM_GRADE_NAME, side, values["angle_sigma_arcsec"], values["a_mm"], values["b_ppm"], int(den))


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


