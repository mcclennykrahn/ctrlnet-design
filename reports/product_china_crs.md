# 中国常用坐标系与 EPSG 转换覆盖

## 做了什么
- `scripts/china_crs_build.py` 从 PROJ 9.8.1（pyproj 3.8.0）的 `proj.db`（EPSG Dataset v12.029，2025-10-02）读出：6 个地理 CRS、
  192 个投影 CRS（CGCS2000、Xian 1980、Beijing 1954 各 22 个 6° 带 + 42 个 3° 带）、EPSG 对这些基准的全部坐标操作，写入
  `src/ctrlnet/china_crs.json`。参数全部来自 proj.db，没有手抄；已弃用的 21473–21483 不收录。
- `src/ctrlnet/china_crs.py` + `tmcrs.py` 回退：工程 CRS 写任一代码，投影 / 归算 / 基准转换 / 底图自动取到椭球（CGCS2000、IAG 1975、
  Krassowsky 1940）与中央经线。命令 `ctrlnet crs list|info|project|status`，API `/api/crs/china[/{code}]`、`/api/crs/transformation`。
- 内置 Helmert 库从 17 条增到 22 条：补入 EPSG 对 Beijing 1954 的另外 5 条 → WGS 84 转换（15919、15920、15921、15935、15936）。
- 说明了 EPSG 没有公开参数的转换，只给公共点解算流程，不编造参数。

## EPSG 有没有参数（proj.db 的操作列表为证）
| 转换 | 结果 |
|---|---|
| Beijing 1954 → WGS 84 | 6 条区域参数：鄂尔多斯盆地 15918 / 15936（1 m）、黄海 15919（15 m）、珠江口盆地 15920（15 m）、塔里木 15921（1 m）、北部湾 15935（10 m） |
| Xian 1980 ↔ CGCS2000、Beijing 1954 ↔ CGCS2000、CGCS2000 ↔ WGS 84、Xian 1980 ↔ WGS 84 | EPSG 没有操作；PROJ 只给精度未知（−1）的零平移 ballpark。`ctrlnet crs status` 打印公共点解算流程，不提供参数 |
| CGCS2000、Xian 1980、New Beijing 作为转换源 / 目标 | 0 条 |

## 核对依据
- PROJ 9.8.1 对 192 个 CRS × 3 个点的正反算（基准的地理 CRS ↔ 投影 CRS，纯投影不做基准转换，`tests/data/china_crs_proj_reference.json`）：
  ctrlnet 的 Krüger n⁶ 级数正算最大差 2.8×10⁻⁹ m，反算最大差 3.2×10⁻⁹ m；测试容差 1 μm。
- CM 上子午线弧长的独立闭式公式（IAG 1975，EPSG:2370，36.2°N）：差 0.08 mm。
- 手写的 CGCS2000 3°（4513–4554）和 Beijing 1954 3°（2401–2442）分支与表逐项一致。
- 新增的 5 条 Beijing 1954 转换用 PROJ 对 5 个点的结果比较（`library_proj_reference.json`，库测试覆盖），适用区域用 EPSG 多边形判定。
- 公共点流程用合成"真值"（仅存在于测试内，不是真实参数）：16 个含 3 mm 噪声的 Xian 1980 公共点 → `estimate_transformation`（7 参数、质心）→
  `transform_project` 到 EPSG:4548，独立检核点最大 2.4 mm，工程 E/N 与真值相差 < 15 mm，无椭球警告。
- e2e：网页服务上 7 个 CRS × 3 点经 `/api/crs/china/{code}` 与 PROJ 相差 ≤ 2.8×10⁻⁹ m；状态与区域转换数量正确；Helmert 库面板为 22 条。

## 测试
- `tests/test_china_crs.py` 9 项；全量 pytest 1723 passed, 3 skipped, 2 xfailed；`tests/test_helmert_library.py` 的 17 → 22 条与多边形计数（20 个区域、242803 个顶点）已更新。
- 审查：执行者自审加复审，没有独立的 AI 审查者。

## 遗留缺口
- Xian 1980 ↔ CGCS2000 等没有官方公开参数；只能由用户公共点解算，参数只在公共点范围内有效。
- Beijing 1954 → WGS 84 的 6 条都是区域性（油气盆地 / 近海）、精度 1–15 m，不是全国统一参数；没有 Beijing 1954 → CGCS2000。
- 不含垂直基准（1985 国家高程基准、1956 黄海）与格网改正（NTv2 / 平面格网需用户自备，已有 `gridshift`）；New Beijing（4555）仅作信息。
- 只收录 EPSG 里的 3° / 6° 高斯-克吕格分带；任意中央经线的地方独立坐标系（自定义 TM 参数）没有入口，目前不支持。
- 网页没有 CRS 选择器界面，只有 API / CLI 与已有的工程 CRS 字段。
