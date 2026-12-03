# CtrlNet 进度与做法说明（STATUS）

> 快照日期：2026-12-02（UTC-8）  
> 仓库：https://github.com/mcclennykrahn/ctrlnet-design  
> 基准提交：`f5b2483`（`Preserve global significance in dashboard full reports`）  
> 本文随同一次文档提交写入 `main`，指标只来自仓库代码、已有文档、测试实际结果和内部交付记录，不编造。

## English summary

CtrlNet is a Python control-network product for least-squares adjustment of field observations, pre-survey design, reliability testing, and reporting. The thesis reproduction UI (`/thesis`) is preserved; the product UI (`/editor`, dashboard) is deliberately decoupled and does not preset a 20 mm point tolerance. Packaged version in `pyproject.toml` is **0.8.0** (accepted candidate). Post-0.8 work added multi-project libraries, reciprocal/repeat observations, cross-baseline GNSS covariance, user XYZ/WMTS imagery, configurable global χ² significance through the full-report path, and tighter GeoTIFF zoom/alpha handling.

Known gaps: no projected WMTS matrix sets or WMS; the real Tianditu service has not been contacted; DXF checks are structural only; CI is not enabled (a workflow file exists under `ci/` but is not in `.github/workflows/`); some standard-table numbers were transcribed from scans/teaching materials and still need official checking; two Playwright e2e tests fail already at an earlier baseline and are not part of the default pytest suite.

## 1. 项目定位

`ctrlnet` 是一套纯 Python 的测量控制网软件，面向**专业产品**使用，而不是只服务一篇论文：

- 对**实测观测**做最小二乘平差与粗差探测（平面距离/角度/方向/方位角、水准高差、GNSS 三维基线，以及格网 E/N + 大地高 + 高程异常 ζ 的联合平差）。
- 在施测前做**先验精度设计**与观测方案优化。
- 提供命令行、只绑定本机的离线网页（FastAPI + Leaflet）、SQLite 工程库，以及 Markdown / HTML / DOCX / PDF 报告和 CSV / GeoJSON / DXF 导出。

产品原则（与论文解耦）：**不预先替用户设定限差**。中性编辑页 `/editor` 未填写点位限差时只显示数值、状态为「未设限差，不判定」。论文复现页 `/thesis` 作为可选模块保留，仍用原论文口径（含 20 mm 点位限差和原数值缩放），必须继续可用。

当前包装版本为 **0.8.0**（`pyproject.toml`，内部交付记录记为已接受的 v0.8 候选）。之后继续按产品路线做功能，不以论文验收作为产品完成标准。

## 2. 架构与模块

核心代码在 `src/ctrlnet/`。主要分层：

| 层次 | 代表模块 | 作用 |
|---|---|---|
| 工程存储 | `store.py`、`library.py`、`package.py` | 一个工程一个 SQLite 文件；多工程库（列表/搜索/新建/复制/重命名/归档/恢复/清除、最近打开）；工程包导入导出；文件锁与在线备份 |
| 观测与归算 | `fieldio.py`、`reduction.py`、`edm.py`、`gnss.py` | CSV / JSON / Leica GSI 导入；斜距→平距→椭球面→高斯/UTM 归算 |
| 平差引擎 | `measured.py`、`adjustment.py`、`hybrid.py`、`leveling.py`、`datum.py`、`vce.py` / `varcomp.py`、`robust.py` | 分网与联合平差；固定/加权/自由/拟稳基准；Helmert / Förstner 方差分量；Huber 与 IGG-III 稳健估计 |
| 可靠性与检验 | `reliability.py`、`joint_test.py`、`closures.py`、`repeats.py`、`gb50026_limits.py` | χ² 整体检验、Baarda / Pope、q 维基线检验、闭合差、往返较差、可选国标限差 |
| 设计与优化 | `design.py`、`optimize.py`、`precision.py`、`ellipses.py` | 先验精度、误差椭圆、可靠性设计、方案优化（含 DEM 通视） |
| 坐标系 | `geodesy.py`、`projection.py`、`china_crs.py`、`helmert.py`、`gridshift.py`、`geoidgrid.py` | 中国常用 EPSG / 自定义 TM、七参数、NTv2 格网、高程异常格网；不编造 EPSG 未公布的转换参数 |
| 报告 | `report.py`、`reportgen.py`、`docxreport.py`、`pdfreport.py` | MD / HTML / DOCX / PDF；报告结构审计见 `docs/report_audit.md` |
| 底图 | `tiles.py`、`tilesource.py`、`basemap_cli.py`、`webmap/` | DEM、OSM、Esri 影像、本地正射 GeoTIFF、用户 XYZ / WMTS |
| 网页 | `webmap/`、`editor_engine.py`、`thesis.py` | 仪表盘、`/editor` 产品编辑页、可选 `/thesis` 论文模式 |
| 命令行 | `cli.py` | `ctrlnet adjust/import/report/serve/projects/repeats/basemap/...` |

网页入口：`ctrlnet serve --project demo.sqlite`（默认 http://127.0.0.1:8765，只绑定本机）。`--no-thesis` 或 `CTRLNET_THESIS=0` 时不挂载论文模式，`/editor` 始终可用。

## 3. 核心算法与方法

细节以仓库文档为准，尤其是 `docs/measured_adjustment.md`、`docs/repeated_observations.md`、`docs/gnss_session_covariance.md`、`docs/basemaps.md`、`docs/project_management.md` 和 `docs/hybrid_adjustment.md`。摘要如下。

### 3.1 平差与稳健估计

- 最小二乘平差，输出坐标、残差、参考方差、协方差与误差椭圆。
- 可选 IGG-III（杨元喜等价权）或 Huber 稳健估计，报告每次迭代的权因子和被降权/剔除的观测，并与 Baarda 探测对照。
- 联合平差可按观测类型（距离 / 角度 / 水准 / GNSS 基线）做方差分量估计（Helmert 严密公式或 Förstner 迭代），输出各组因子、多余度和组内 χ² 检验。

### 3.2 统计检验与可靠性（Baarda / Teunissen）

- **全局 χ² 检验**：显著性水平可配置（默认常见为 0.05，但是用户设定，不是写死在报告路径里）。2026-12-02 的 `266d87c`、`d200988`、`fe44641`、`ce73f45`、`f5b2483` 已把该参数从 Python API、`adjust` CLI、实测 HTTP API、仪表盘控件贯通到**全程报告下载与复现**，不再只在局部接口生效。
- **Baarda w 检验 / Pope τ 迭代数据探测**。
- 多余观测分量 \(r_i\)、内部可靠性 **MDB**、外部可靠性（未检出粗差对坐标的最大影响）。
- GNSS 三维基线另做整条基线的 **q 维联合检验**：\(T_q\)、\(\chi^2(q,\alpha)\)、数值求解 \(\lambda_0(q,\alpha,\beta)\)、多维 MDB；σ0 未知时用 Studentized F（Kok 1984）。设计阶段与联合平差同样给出。
- 可选整条基线迭代探测 `--joint-snooping chi2|f`（默认关）。
- 同一时段基线的**跨基线相关**：可导入 3n×3n 全协方差（JSON/CSV，`ctrlnet import --session-covariance`），平差、可靠性、时段 q 维检验和闭合环按全协方差处理；不导入时行为不变。

### 3.3 往返 / 对向 / 重复观测

配对识别、较差统计、超限标记（**限差不预设**，由用户给出才判定）。平差可选「逐条进入」或「取平均」：平均模式的方差为 \((\sum\sigma^2 + \sum c_{ij})/n^2\)，并可附加相关系数 ρ、尺度和折光 γ。见 `docs/repeated_observations.md`。CLI：`ctrlnet repeats`；报告与仪表盘面板均已接通。

### 3.4 限差与 GB 50026

- 产品模式可选已核对的 **GB 50026-2020** 等级表（导线表 3.3.1、水准表 4.2.1 山地栏等）或自定义等级；默认内置等级表**未与国标全文逐条核对**。
- GNSS 同步/异步环、边数上限、平均边长、布网比值等按 GB 50026 / GB/T 18314 相关条款实现，来源与适用条件写在 README 验证表和代码注释里。
- 部分 2009 表值转引自教学材料，**未打开官方 PDF 原页核对**，允许用户自定义。
- `/editor` 不会按等级表编造点位限差；`/thesis` 仍用论文原 20 mm 口径。此前曾出现论文模式忽略用户限差、一律用 20 mm 的回归（`ae44972` 之后），已在 `3384031` 修复，并由测试锁定。

### 3.5 多工程库与底图

- 工程库：`ctrlnet projects ...`，`/api/library/*`，仪表盘管理面板；论文模式不出现该面板。SQLite 使用 flock 与在线备份。见 `docs/project_management.md`。
- 底图：DEM、OSM、公共影像（如 Esri）、本地正射 GeoTIFF（导入为带属性的透明 PNG MBTiles）、用户 XYZ 与 WMTS（KVP 与 RESTful，GetCapabilities 解析）。支持 EPSG:3857 以及 CGCS2000 地理矩阵（天地图 c/w 布局，目前为模拟测试）。服务端代理，密钥不进浏览器、报告、日志和导出。见 `docs/basemaps.md`。

## 4. 当前完成度

### 4.1 已完成的主要功能

在 0.8.0 候选验收之后，产品方向上已经合入并推送的主要内容包括：

- 实测平差全流程（LS / Huber / IGG-III）、VCE、闭合差检核、可靠性与 q 维检验、报告（MD/HTML/DOCX/PDF）。
- 同一时段 GNSS 基线跨基线协方差（`f3d9b5a` 及文档 `docs/gnss_session_covariance.md`）。
- 多工程管理（`7a05a5f`）。
- 往返/对向/重复观测（`1c8cd14`）。
- 报告/导出完整性审计（`4e48eb7`；结构检查、复现命令回放、水准/GNSS/联合场景摘要等）。
- 通用影像来源 XYZ/WMTS 与密钥代理（`dae448b`）。
- 联合观测 CSV 增加 `value, value_unit, sigma, sigma_unit` 分列（`72490c7`）；HTML/MD/DOCX 转发 `joint_snooping` / `repeats`。
- 论文模式重新尊重用户点位限差（`3384031`）。
- 正射影像缩放档在瓦片预算内自动选择（`b9b263b`、`c5174e4`）；歧义 uint8 alpha 覆盖被拒绝（`a6d3aad`）；灰度/调色板以及显式范围的 uint16 灰度/RGB（含 alpha）GeoTIFF 导入已交付。
- **全局 χ² 显著性**从 API/CLI/仪表盘贯通到全程报告与复现（`266d87c` 至 `f5b2483`，2026-12-02）。此前「仪表盘或 HTTP 全程报告可能仍固定 0.05」的缺口，就这条转发路径而言已经关掉；更广的参考值与代码审计仍开放。

共享工程 GNSS 二维基线编辑、方案拓扑合并的多轮一致性规则、以及论文黄金算例（`golden_compare`）仍可用。`/thesis` 在产品改动中被要求保持工作。

### 4.2 测试

默认套件是仓库根目录下的 `PYTHONPATH=src python -m pytest -q`（`pyproject.toml` 的 `testpaths = tests`）。

本快照在云电脑上对独立 worktree（提交 `f5b2483`，`PYTHONPATH` 指向该树的 `src/`）跑默认套件，结果为：

**2299 passed, 3 skipped, 2 xfailed, 16 warnings in 442.45s（0:07:22），退出码 0。**

跳过的 3 项分别因为可选依赖缺失：`ezdxf`（与「DXF 仅结构检查」一致）、未安装 pandoc、缺少 `pyproj`。另有 2 项是已标记的 xfail（论文示例未公布的角数/优化角，无法与书中精确值同时成立）。

同提交的内部交付记录曾写 `2297 passed, 3 skipped, 2 xfailed, 16 warnings in 548.81s`。以本快照这次实测为准。

另外已核对：`ctrlnet --version` 输出 `ctrlnet 0.8.0`；`ctrlnet --help` 可用；用 `examples/hybrid_utm50` 执行 `ctrlnet new` 与 `ctrlnet adjust --measured --model hybrid`，报告中 χ² 在剔除 L34 前拒绝、剔除后通过，与文档算例一致。

**不计入默认套件、且已知失败的浏览器 e2e**（在更早的 `19a4fcc` 上同样失败，本快照未把它们当作新回归）：

- `test_document_alignment_third_e2e`
- `test_profile_mode_visual_e2e`
- `test_map_popups_visual_e2e` 需要此前阶段的视觉基线
- `golden_compare` 不变化限差

### 4.3 文档中的关键核对指标（摘自 README，由测试复现，不是新跑的手算）

- Ghilani & Wolf《Adjustment Computations》第 4 版例 16.2：剔除 QTR；参考方差 2.1959（书中 2.20）→ 0.1243，自由度 12。
- 同书例 12.1 水准网：高程差 ≤ 0.03 mm。
- 同书 §17.8 GPS 网：参考方差 0.6135，自由度 27；坐标与残差差 ≤ 0.005 mm。
- 联合平差合成网 300 次蒙特卡洛：σ̂0² 均值 0.982，χ² 拒绝 14/300。

演示视频（约 238 s，1440×900）在提交 `c5174e4` 时录制，展示工程复制、Esri 影像、往返较差、联合平差 χ²、HTML 报告、`/editor` 未设限差不判定、`/thesis` 示例。往返观测值为演示用模拟数据。视频附在 GitHub Release `status-20261202`。其后又合入了全局显著性贯通，界面与该录像可能略有差别。

## 5. 已知不足与下一步

按 2026-12-02 内部交付清单（并按当时已合入的代码做了核对）：

1. 实测平差、VCE、可配置可靠性/全局显著性、影像与剔除限次等切片已落地；全程报告转发已做。更完整的产品化仍需基于代码的审计，本切片本身不构成新的参考值验证。
2. 正射导入仍缺：带独立 nodata/mask 的 uint8/uint16 alpha（明确拒绝合并）、uint16 调色板、有符号/浮点转换、自动对比度、网页上传、极区/日界线足迹。**尚不支持投影 WMTS 矩阵集和 WMS**；**没有对真实天地图服务做过测试**（仅模拟布局）。密钥只放内存/环境变量；按设计不做批量下载。
3. `/editor` 已与可选 `/thesis` 分开；更广的解耦与数据交换仍待审计。必须继续保持 `/thesis` 可用。
4. DXF 目前主要是**结构检查**（环境中无 `ezdxf` 时不做更广验证）。Word 原生渲染、可选模板、英文文档与 CHANGELOG 完整性仍开放。
5. **仓库没有启用 CI**：`ci/github-actions-ci.yml` 需要复制到 `.github/workflows/` 后才会跑。也还没有做目标平台/离线发行校验和签名发布。
6. 跨基线协方差、往返平均、多工程、自由水准基准已落地，其余广度要先核对再实现。
7. 方案拓扑共识扩展已冻结；论文验收不是产品完成标准。
8. 部分规范数值来自扫描件或教学材料转引，需要对照官方文本核对。

## 6. 开发方式

开发和验证在**云电脑**上完成，不把工程副本放到个人电脑上。自动化驱动按阶段改两个仓库（CtrlNet 与 cc-gins），本地跑测试，再推送到 GitHub。交付会写明该次是自审还是独立审查；本文对应的文档提交为自审。指标只采用实际跑出来的测试数字和已记录的核对结果，不编造、不把计划中的能力写成已完成。密钥、令牌和账号不入库、不写进报告或日志。

## 7. 快速上手

需要 Python 3.10+（开发环境使用 3.13）。命令在本快照的 worktree 上核对过 `ctrlnet --help` / `--version` 可运行。

```bash
git clone https://github.com/mcclennykrahn/ctrlnet-design.git
cd ctrlnet-design
python -m venv .venv && . .venv/bin/activate
pip install -e ".[webmap]"          # 核心 + 网页；只要计算：pip install -e .
pip install -e ".[test]"            # 测试
# 可选：pip install -e ".[pdf]"     # PDF 报告

PYTHONPATH=src python -m pytest -q

E=examples/hybrid_utm50
ctrlnet new demo.sqlite --points $E/points.csv --observations $E/observations.json --crs EPSG:32650
ctrlnet adjust --project demo.sqlite --measured --model hybrid --zeta plane --format md --out hybrid.md
ctrlnet report --project demo.sqlite --out report --measured-model hybrid --measured-zeta plane
ctrlnet serve --project demo.sqlite            # http://127.0.0.1:8765
ctrlnet serve --project demo.sqlite --no-thesis  # 不挂载 /thesis
```

离线安装见 `docs/offline_install.md`。

## 8. 相关文档

- [README.md](../README.md) — 安装、算例、验证表、限制
- [docs/measured_adjustment.md](measured_adjustment.md) — 实测平差与检验
- [docs/hybrid_adjustment.md](hybrid_adjustment.md) — 联合平差
- [docs/repeated_observations.md](repeated_observations.md) — 往返/重复观测
- [docs/gnss_session_covariance.md](gnss_session_covariance.md) — 跨基线协方差
- [docs/project_management.md](project_management.md) — 多工程库
- [docs/basemaps.md](basemaps.md) — 影像底图与 WMTS
- [docs/report_audit.md](report_audit.md) — 报告审计
- GitHub Release：进度快照 `status-20261202`（源码包与演示视频）
