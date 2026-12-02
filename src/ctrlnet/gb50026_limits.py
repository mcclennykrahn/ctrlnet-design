"""GB 50026-2020《工程测量标准》已核对的导线、水准、测距及其他限差（可选；默认行为不变）。

导线表 3.3.1 的检核见 :mod:`ctrlnet.traverse`（产品模式可选，``--traverse-check``）。

数值来自陕西省应急管理厅公开的 GB 50026-2020 扫描 PDF（中国计划出版社 2021 年 2 月第 1 版，
2021-06-01 施行）：表体为扫描图像，由人工逐格读取，再与 GB 50026-2007 公开文本层
（兰州交通大学 wjpt.lzjtu.edu.cn 文本）交叉比对。只收录能读到来源的数值，不编造。

本模块不改变 :mod:`ctrlnet.closures` 的默认限差（水准默认仍按 GB/T 12898-2009 表 9）。
产品模式可选用 ``leveling_standard="gb50026-2020"`` 采用表 4.2.1 的山地 4√n / 6√n。
论文模式与默认路径不受影响。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

GB50026_2020_EDITION = "GB 50026-2020《工程测量标准》（2021-06-01 施行，替代 GB 50026-2007）"
GB50026_2020_ORIGIN = (
    "陕西省应急管理厅公开页 snamr.shaanxi.gov.cn/sy/ztzl/sbgxhxfpyjhx/bzcx/gjbz/202410/t20241015_3438935.html"
    " 所附 GB 50026-2020 扫描 PDF（中国计划出版社 2021 年 2 月第 1 版）。"
    "导线表 3.3.1 位于 PDF 第 32 页（印刷页 18），测距表 3.3.16 位于第 36 页（印刷页 22），"
    "水准表 4.2.1 位于第 47–48 页（印刷页 33–34），公式 4.2.9-2 位于第 51–52 页（印刷页 37–38），"
    "同步/异步环公式位于第 26–27 页（印刷页 12–13，条号 3.2.12），独立基线 1.5 倍位于第 24 页（印刷页 10，3.2.4(5)），"
    "条文说明 4.2.1(4) 位于第 273 页（印刷页 258–259）。表体为扫描图像，数值由人工逐格读取。"
)
GB50026_2007_ORIGIN = (
    "GB 50026-2007 公开文本层（兰州交通大学 wjpt.lzjtu.edu.cn/meol/analytics/resPdfShow.do?lid=17192&resId=26580）"
)

# ---------------------------------------------------------------------------
# 表 3.3.1 导线（2020 与 2007 主数值一致；2020 增 0.5″ 仪器测回数列）
# ---------------------------------------------------------------------------

# name: 导线长度km, 平均边长km, 测角″, 测距中误差mm, 测距相对中误差分母,
#       测回数 0.5″/1″/2″/6″, 方位角闭合差系数（×√n，″）, 全长相对闭合差分母
TRAVERSE_2020: Tuple[Dict[str, Any], ...] = (
    {"name": "三等", "length_km": 14.0, "mean_side_km": 3.0, "angle_sigma_arcsec": 1.8,
     "distance_sigma_mm": 20.0, "distance_relative_denominator": 150000,
     "sets_0_5": 4, "sets_1": 6, "sets_2": 10, "sets_6": None,
     "azimuth_closure_k": 3.6, "relative_closure_denominator": 55000},
    {"name": "四等", "length_km": 9.0, "mean_side_km": 1.5, "angle_sigma_arcsec": 2.5,
     "distance_sigma_mm": 18.0, "distance_relative_denominator": 80000,
     "sets_0_5": 2, "sets_1": 4, "sets_2": 6, "sets_6": None,
     "azimuth_closure_k": 5.0, "relative_closure_denominator": 35000},
    {"name": "一级", "length_km": 4.0, "mean_side_km": 0.5, "angle_sigma_arcsec": 5.0,
     "distance_sigma_mm": 15.0, "distance_relative_denominator": 30000,
     "sets_0_5": None, "sets_1": None, "sets_2": 2, "sets_6": 4,
     "azimuth_closure_k": 10.0, "relative_closure_denominator": 15000},
    {"name": "二级", "length_km": 2.4, "mean_side_km": 0.25, "angle_sigma_arcsec": 8.0,
     "distance_sigma_mm": 15.0, "distance_relative_denominator": 14000,
     "sets_0_5": None, "sets_1": None, "sets_2": 1, "sets_6": 3,
     "azimuth_closure_k": 16.0, "relative_closure_denominator": 10000},
    {"name": "三级", "length_km": 1.2, "mean_side_km": 0.1, "angle_sigma_arcsec": 12.0,
     "distance_sigma_mm": 15.0, "distance_relative_denominator": 7000,
     "sets_0_5": None, "sets_1": None, "sets_2": 1, "sets_6": 2,
     "azimuth_closure_k": 24.0, "relative_closure_denominator": 5000},
)
TRAVERSE_ABSOLUTE_CLOSURE_M = 0.13  # 3.3.2：导线短于表列长度 1/3 时，全长绝对闭合差不应大于 0.13 m（2007 作 13 cm）

# ---------------------------------------------------------------------------
# 表 3.3.16 测距作业限差；往返较差 ≤ 2(a+b·D)，D 以 km 计
# ---------------------------------------------------------------------------

DISTANCE_OBS_2020: Tuple[Dict[str, Any], ...] = (
    {"grade": "三等", "instrument": "5mm 级", "sets_forward": 3, "sets_back": 3,
     "reading_diff_mm": 5.0, "set_diff_mm": 7.0, "round_trip": "2(a+b·D)"},
    {"grade": "三等", "instrument": "10mm 级", "sets_forward": 4, "sets_back": 4,
     "reading_diff_mm": 10.0, "set_diff_mm": 15.0, "round_trip": "2(a+b·D)"},
    {"grade": "四等", "instrument": "5mm 级", "sets_forward": 2, "sets_back": 2,
     "reading_diff_mm": 5.0, "set_diff_mm": 7.0, "round_trip": "2(a+b·D)"},
    {"grade": "四等", "instrument": "10mm 级", "sets_forward": 3, "sets_back": 3,
     "reading_diff_mm": 10.0, "set_diff_mm": 15.0, "round_trip": "2(a+b·D)"},
    {"grade": "一级", "instrument": "10mm 级", "sets_forward": 2, "sets_back": None,
     "reading_diff_mm": 10.0, "set_diff_mm": 15.0, "round_trip": None},
    {"grade": "二、三级", "instrument": "10mm 级", "sets_forward": 1, "sets_back": None,
     "reading_diff_mm": 10.0, "set_diff_mm": 15.0, "round_trip": None},
)

# ---------------------------------------------------------------------------
# 表 4.2.1 水准（平地与 2007 / GB/T 12897·12898 平原栏一致；山地栏为 4√n / 6√n）
# ---------------------------------------------------------------------------

# 平地闭合差系数（往返较差、附合或环线，mm/√km）
LEVELING_PLAIN_K = {"2": 4.0, "3": 12.0, "4": 20.0, "5": 30.0}
# 每千米高差全中误差（亦即 M_W 限值，mm）
LEVELING_MW_LIMIT = {"2": 2.0, "3": 6.0, "4": 10.0, "5": 15.0}
# 表 4.2.1 山地栏（已核实）：三等 4√n、四等 6√n；二等 / 五等无山地栏
LEVELING_MOUNTAIN_N_K = {"3": 4.0, "4": 6.0}
# 条文说明 4.2.1(4) 在取整为 4√n / 6√n 之前的式子：±15√L / ±25√L，L = n/16
LEVELING_MOUNTAIN_L_K = {"3": 15.0, "4": 25.0}
STATIONS_PER_KM = 16.0  # 条文说明式 (39)：L = n/16，「通常每千米按 16 站计算」
LEVELING_ROUTE_LENGTH_KM = {"2": None, "3": 50.0, "4": 16.0, "5": None}  # 表 4.2.1，结点间不宜大于 70%

# ---------------------------------------------------------------------------
# 表 4.3.2 电磁波测距三角高程
# ---------------------------------------------------------------------------

TRIG_HEIGHT_2020: Tuple[Dict[str, Any], ...] = (
    {"name": "四等", "sigma_km_mm": 10.0, "side_km_max": 1.0,
     "reciprocal_k": 40.0, "loop_k": 20.0},  # 对向较差 40√D，附合/环形 20√(ΣD)
    {"name": "五等", "sigma_km_mm": 15.0, "side_km_max": 1.0,
     "reciprocal_k": 60.0, "loop_k": 30.0},
)

# ---------------------------------------------------------------------------
# GNSS 已用于软件的限差（2020 条号改为 3.2.12，系数与 2007 §3.2.11 相同）
# ---------------------------------------------------------------------------

GNSS_SYNC_COMPONENT = "√n/5"  # 3.2.12-1..3
GNSS_SYNC_LENGTH = "√(3n)/5"  # 3.2.12-4
GNSS_ASYNC_COMPONENT = "2√n"  # 3.2.12-6..8，含附合线路
GNSS_ASYNC_LENGTH = "2√(3n)"  # 3.2.12-9
GNSS_REPEAT_BASELINE = "2√2"  # 3.2.12-11  Δd ≤ 2√2 σ
GNSS_INDEP_RATIO = 1.5  # 3.2.4(5)，2007 为 3.2.4(4)
GNSS_MAX_RING_SIDES = 6  # 3.2.4(4) 不宜，2020 新增独立款项（2007 同条是 1.5 倍）


def compare_software_limits() -> List[Dict[str, Any]]:
    """把软件当前采用的限差与 GB 50026-2020 逐项对照。

    ``status``：
    * ``verified`` — 软件数值与 2020 一致（或软件尚未实现该表，但标准数值已核实，标 ``not_in_software``）；
    * ``inconsistent`` — 软件采用了不同数值 / 不同规范；
    * ``rounded`` — 软件用未取整形式，标准表用取整形式（同源，见条文说明）。
    """
    rows: List[Dict[str, Any]] = []

    def add(**kw: Any) -> None:
        rows.append(kw)

    # 水准平地 / M_W：软件 二三四等与表 4.2.1 一致；五等软件未收录
    for key, name, k, mw in (("2", "二等", 4.0, 2.0), ("3", "三等", 12.0, 6.0), ("4", "四等", 20.0, 10.0)):
        add(topic="水准平地闭合差", grade=name, field="k_mm_per_sqrt_km",
            software=k, gb50026_2020=LEVELING_PLAIN_K[key], status="verified",
            source="表 4.2.1 平地栏；与 GB/T 12897/12898 平原栏及 2007 表 4.2.1 相同")
        add(topic="水准每千米高差全中误差 M_W", grade=name, field="mw_limit_mm",
            software=mw, gb50026_2020=LEVELING_MW_LIMIT[key], status="verified",
            source="表 4.2.1「每千米高差全中误差」；公式 4.2.9-2（2007 为 4.2.7-2）")
    add(topic="水准平地闭合差", grade="五等", field="k_mm_per_sqrt_km",
        software="默认不收录（grade=5 被当成自定义 k=5）；leveling_standard=gb50026-2020 时为 30√L", gb50026_2020=30.0, status="not_in_software",
        source="表 4.2.1 五等平地 30√L；默认路径不改 k=5 的旧语义")
    add(topic="水准每千米高差全中误差 M_W", grade="五等", field="mw_limit_mm",
        software="默认不收录；leveling_standard=gb50026-2020 时为 15 mm", gb50026_2020=15.0, status="not_in_software",
        source="表 4.2.1 五等 15 mm")
    add(topic="M_W 适用条件", grade="—", field="mw_applicable",
        software="仅当环数 N>20（来自 GB/T 12897/12898）",
        gb50026_2020="4.2.9(2) 写「水准测量结束后应计算」，未写 N>20",
        status="inconsistent",
        source="2020 §4.2.9(2)；软件保留 12897/12898 的 20 环门槛")

    # 山地：软件默认 GB/T 12898 的 15√L/25√L，测站数用未取整 3.75√n/6.25√n
    add(topic="水准山地附合/环线", grade="三等", field="limit",
        software="15√L，有测站数时 3.75√n（=15/√16）",
        gb50026_2020="表 4.2.1 山地栏 4√n；条文说明 (40) 由 15√L ≈ 4√n 取整",
        status="rounded",
        source="表 4.2.1 山地栏 + 条文说明 4.2.1(4) 式 (39)–(40)")
    add(topic="水准山地附合/环线", grade="四等", field="limit",
        software="25√L，有测站数时 6.25√n（=25/√16）",
        gb50026_2020="表 4.2.1 山地栏 6√n；条文说明 (41) 由 25√L ≈ 6√n 取整",
        status="rounded",
        source="表 4.2.1 山地栏 + 条文说明 4.2.1(4) 式 (39)、(41)")
    add(topic="水准山地往返较差", grade="三 / 四等", field="repeat_limit",
        software="仍按平原 12√L / 20√L（GB/T 12898 表 9 山地栏只覆盖附合/环线）",
        gb50026_2020="表 4.2.1 把「往返较差、附合或环线闭合差」列为同一栏，山地为 4√n / 6√n；条文说明 4.2.1(4) 也写往返较差一并放宽为 15√L / 25√L",
        status="inconsistent",
        source="表 4.2.1 栏名 + 条文说明 4.2.1(4)")
    add(topic="每千米测站数", grade="—", field="stations_per_km",
        software=16.0, gb50026_2020=16.0, status="verified",
        source="条文说明 4.2.1(4) 式 (39)「通常每千米按 16 站计算」")

    # GNSS
    add(topic="同步环分量 / 全长", grade="—", field="sync_limit",
        software="√n/5 σ、√(3n)/5 σ（引用 2007 §3.2.11）",
        gb50026_2020="系数相同，条号改为 2020 §3.2.12(1) 式 3.2.12-1～5",
        status="verified",
        source="2020 §3.2.12(1)；2007 §3.2.11 文本层系数相同")
    add(topic="异步环 / 附合线路", grade="—", field="async_limit",
        software="可选 2√n σ、2√(3n) σ（gnss_rule=gb50026，引用 2007 §3.2.11）",
        gb50026_2020="系数相同，条号 2020 §3.2.12(2) 式 3.2.12-6～10，条文明确含附合线路",
        status="verified",
        source="2020 §3.2.12(2)")
    add(topic="重复基线边长较差", grade="—", field="repeat_baseline",
        software="2√2 σ（引用 GB/T 18314-2001 §12.2.2）",
        gb50026_2020="Δd ≤ 2√2 σ（§3.2.12(3) 式 3.2.12-11）",
        status="verified",
        source="2020 §3.2.12(3)")
    add(topic="独立基线与必要基线比", grade="—", field="indep_ratio",
        software=1.5, gb50026_2020=1.5, status="verified",
        source="2020 §3.2.4(5)；2007 为 §3.2.4(4)，措辞相同")
    add(topic="闭合环或附合路线边数", grade="—", field="max_ring_sides",
        software="可选提醒（--gnss-ring-sides gb50026-2020）：异步环 / 附合路线边数不宜多于 6 条；另有按级别的 GB/T 18314 表 3 的 6/6/8/10",
        gb50026_2020="不宜多于 6 条（§3.2.4(4)，不分级）",
        status="verified",
        source="2020 §3.2.4(4)（PDF 第 24 页，印刷页 10）；2007 同款条目原是 1.5 倍，6 条这一款是 2020 改排后的新项")

    # 导线 / 测距 / 三角高程：软件尚无对应检核
    add(topic="导线主要技术要求", grade="三等～三级", field="table_3.3.1",
        software="可选检核（--traverse-check，ctrlnet.traverse）：长度、边数 ≤ 表长/表平均边长、方位角闭合差 k√n、全长相对闭合差；平均边长仅提醒",
        gb50026_2020="见表 TRAVERSE_2020（方位角闭合差 k√n、全长相对闭合差等）；§3.3.2、§3.3.3、表注 1、2",
        status="verified",
        source="表 3.3.1；主数值与 2007 表 3.3.1 文本层一致，2020 增 0.5″ 仪器测回数列")
    add(topic="控制网边长测距作业", grade="三等～三级", field="table_3.3.16",
        software=None, gb50026_2020="往返测距较差 ≤ 2(a+b·D)（三 / 四等）；见 DISTANCE_OBS_2020",
        status="not_in_software",
        source="表 3.3.16（2020 扫描页；2007 同名表未在本次文本层中逐格复核）")
    add(topic="电磁波测距三角高程", grade="四 / 五等", field="table_4.3.2",
        software=None, gb50026_2020="对向较差 40√D / 60√D，附合或环形 20√(ΣD) / 30√(ΣD)",
        status="not_in_software",
        source="表 4.3.2")
    return rows


def summary_counts() -> Dict[str, int]:
    rows = compare_software_limits()
    out = {"verified": 0, "inconsistent": 0, "rounded": 0, "not_in_software": 0, "total": len(rows)}
    for r in rows:
        out[r["status"]] = out.get(r["status"], 0) + 1
    return out


LEVELING_STANDARD_GB12898 = "gb12898"
LEVELING_STANDARD_GB50026 = "gb50026-2020"


def normalize_leveling_standard(value: Optional[str]) -> str:
    text = str(value or LEVELING_STANDARD_GB12898).strip().lower()
    aliases = {
        "": LEVELING_STANDARD_GB12898,
        "default": LEVELING_STANDARD_GB12898,
        "gbt12898": LEVELING_STANDARD_GB12898,
        "gb/t12898": LEVELING_STANDARD_GB12898,
        "gb12898": LEVELING_STANDARD_GB12898,
        "12898": LEVELING_STANDARD_GB12898,
        "gb50026": LEVELING_STANDARD_GB50026,
        "gb50026-2020": LEVELING_STANDARD_GB50026,
        "gb-50026-2020": LEVELING_STANDARD_GB50026,
        "2020": LEVELING_STANDARD_GB50026,
    }
    if text not in aliases:
        raise ValueError(f"未知水准限差规范 {value!r}，可选：{LEVELING_STANDARD_GB12898}, {LEVELING_STANDARD_GB50026}")
    return aliases[text]
