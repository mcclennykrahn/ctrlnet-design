# 先验（设计）误差椭圆：平面 / GNSS / 联合设计

本次只做一件事：在设计阶段（不需要观测值）用先验协因数阵 Qx（σ0 = 1）和 χ² 置信系数计算误差椭圆，并接入设计 API / CLI、导出、网页地图、报告设计章节和先验 95 % 限差检核。椭圆计算沿用已有代码 `planar_ellipses` / `enu_ellipses` / `_hybrid_ellipses`，均传入 `posterior=False`。

全量 pytest：1663 passed, 3 skipped, 2 xfailed（exit 0）；e2e：network projects e2e OK（exit 0）。

## 改动

* **计算**
  * 平面设计（`store._planar_design_ellipses`）：结果里写入 `ellipses`，即点位椭圆加上每条观测边的相对椭圆。
  * GNSS 设计（`measured_networks._gnss_design_ellipses`）：写入 `components.gnss3d.ellipses`，按各点经纬度旋到 ENU，另给 σU 和三维椭球。
  * 联合设计（`hybrid.design_hybrid`）：写入 `ellipses`，坐标为网格 E/N 加椭球高 h。
  * 系数：c = 2.4477（2 维）/ 1.96（1 维）/ 2.7955（3 维）。
* **缓存**：设计结果带 `design_revision = 2`。旧缓存中的设计结果（同时有 summary 和 points、但没有当前 revision）读取时会重算；自定义 compute 写入的结果不受影响。演示样例 `data/sample/demo_project.sqlite` 已刷新。
* **API / CLI**
  * `GET /api/design/ellipses?scenario&model=separate|hybrid&zeta&tolerance&format=json|ellipse-csv|geojson|dxf`，限差格式错误时返回 422。
  * `ctrlnet adjust --format ellipse-csv|geojson|dxf [--model hybrid] [--tolerance …]`，不加 `--measured`。
  * JSON 设计输出也接受 `--tolerance`。
  * 导出函数是 `fieldio.export_design_ellipses`，内部复用 `_ellipse_csv`、`_ellipse_features`、`_merge_ellipses`、`_dxf`。
* **网页**
  * 面板新增「设计（先验）椭圆」按钮，使用当前的模型、ζ 和相对限差。
  * 椭圆复用 `drawEllipses` / `showTolerance`，提示里标「先验」。
  * 导出链接指向设计 API；只属于实测的链接和观测表会隐藏。
  * 再运行实测平差即切回实测结果。
* **报告**
  * 第 5 章末尾新增「### 5.N 先验误差椭圆与相对精度（设计，σ0 = 1）」，包括表格、先验限差结论和 SVG 网图 `assets/design_ellipses.svg`。
  * 限差与实测节共用 `--measured-tolerance` / `?tolerance=`。
* **测试**
  * 新增 `tests/test_design_ellipses.py`，共 6 个测试。
  * `test_report_ellipses._section` 改为只在 §12 内查找。
  * `test_fieldio` 的反例改为 `--format csv`，因为不加 `--measured` 时 dxf 现在是合法的先验椭圆导出。
  * e2e 新增 `check_design_ellipses`，PDF 检查也加上了先验节。

## 验证：先验 = 实测 ÷ σ̂0（σ0 = 1）

观测取精确值，再交替加 ±0.1 mm，使 σ̂0 > 0。几何与权都相同，所以实测椭圆 ÷ σ̂0 应等于先验椭圆。

| 网 | 数据 | 结果（最大相对差） |
|---|---|---|
| 平面（Ghilani §14.5 四边形几何） | 精确 ±0.1 mm | 点位 a/b 5.4e-9，相对 a 7.8e-9 |
| GNSS（Ghilani §17.8 书中坐标） | 精确 ±0.1 mm | a/b 2.7e-13，相对 a 5.1e-13，σU 4.2e-13，三维轴 1.1e-16 |
| 联合合成网 | seed 7 带噪声 | a/b 3.6e-5，相对 a 5.8e-5，t 差 0.0012° |

联合合成网的差异来自线性化点不同：设计用近似坐标，平差用平差坐标。

其他检查：

* 平面先验 95 % 长半轴等于设计结果原有的 `points[].ellipse`：44.3399 mm，方位 150.8828°，两者完全一致。
* GNSS 设计的系数 c₁ / c₂ / c₃ = 1.96 / 2.4477 / 2.7955。

## 浏览器 e2e（`check_design_ellipses`）

| 工程 | 点位/相对椭圆 | 自动放大 | 第一点：a、a95 → 图上长半轴 | 先验限差：最大相对 a95 的一半 / 20mm+50ppm |
|---|---|---|---|---|
| GNSS | 4/11 | 10000 | C a=8.5913 mm, a95=21.0293 mm → 210.2930 m | 先验 相对限差 10.6987 mm + 0 ppm（95% 长半轴），检核 11 条：超限 9 条 / 检核 11 条：全部通过 |
| 平面+水准（mixed） | 3/6 | 1000 | R a=4.8472 mm, a95=11.8648 mm → 11.8648 m | 先验 相对限差 8.126 mm + 0 ppm（95% 长半轴），检核 6 条：超限 6 条 / 检核 6 条：全部通过 |
| 联合（hybrid） | 5/11 | 10000 | P3 a=3.1829 mm, a95=7.7908 mm → 77.9082 m | 先验 相对限差 6.6096 mm + 0 ppm（95% 长半轴），检核 11 条：超限 11 条 / 检核 11 条：全部通过 |
| 平面（归算工程） | 2/5 | 10000 | K3 a=24.7014 mm, a95=60.4628 mm → 604.6283 m | 先验 相对限差 32.3036 mm + 0 ppm（95% 长半轴），检核 5 条：超限 5 条 / 检核 5 条：全部通过 |

PDF（联合工程，限差 5mm+0ppm）：15 页，目录 13 条全部带页码；先验节 p6、先验网图 p8，位于 §5（p4）与 §6（p8）之间，结论「相对精度限差 5 mm + 0 ppm（95% 长半轴 ≤ c + ppm·D）：检核 7 条，超限 7 条」；实测椭圆节 p12、网图 p14（§12 p11–§13 p14），结论「相对精度限差 5 mm + 0 ppm（95% 长半轴 ≤ c + ppm·D）：检核 11 条，超限 11 条」。

## 限制

* 没有 pandoc，DOCX 跳过，DOCX 中的 SVG 未测试。
* 报告设计节在联合模型下同时列出分网设计和联合设计的椭圆。在本联合工程中依次是 GNSS 分量（4 点 / 7 条，5 mm 限差超限 7 条）和联合设计（5 点 / 11 条，超限 11 条）。PDF 检查只核对了第一条结论文本（检核 7 条）。
* 先验椭圆的置信水平固定为 95 %。

测试和审查都是我自己的自查与复查，没有独立的 AI 审查。
