# ctrlnet — 控制网平差与设计

> **进度快照（2026-12-02，UTC-8）**：已作为专业控制网产品开发（`pyproject.toml` 版本 0.8.0），论文模式 `/thesis` 保持可用。当前做到哪一步、方法与已知不足见 [docs/STATUS.md](docs/STATUS.md)。


`ctrlnet` 是一套纯 Python 的测量控制网软件：对**实测观测值**做最小二乘平差与粗差探测，也能在施测前
做**先验精度设计**与观测方案优化；提供命令行、本地离线网页（FastAPI + Leaflet）、SQLite 工程库，以及
Markdown / HTML / DOCX / PDF 报告。

- **网型**：平面（距离、角度、方向、方位角）、水准（高差）、GNSS 三维基线（ECEF，完整 3×3 协方差），
  可分别平差，也可在同一解中**联合平差**（格网 E/N + 大地高 h + 高程异常 ζ 模型）。
- **检验**：χ² 整体检验，Baarda w / Pope τ 迭代数据探测，多余观测分量 r_i、内部可靠性 MDB、外部可靠性（未检出 MDB 对坐标的最大影响）；GNSS 三维基线另做整条基线的 q 维联合检验（T_q、χ²(q,α)、数值求解 λ0(q,α,β)、多维 MDB；σ0 未知时的 Studentized F 检验（Kok 1984）；设计阶段与联合平差同样给出；可选整条基线迭代探测 `--joint-snooping chi2|f`，默认关（报告同样支持 `--measured-joint-snooping`）；同一时段基线的跨基线相关：可导入全协方差（3n×3n JSON/CSV，`ctrlnet import --session-covariance`），平差、可靠性、时段 q 维检验和闭合环按全协方差处理，不导入时行为不变（`docs/gnss_session_covariance.md`，含合成验证）；公式与验证见 `docs/measured_adjustment.md`）；
  平面、水准、GNSS 三维和联合平差都可附加 IGG-III（杨元喜等价权）/ Huber 稳健估计，输出每次迭代的权因子、被降权 / 剔除的观测，并和 Baarda 探测结果对照。
- **方差分量估计**：联合平差可按观测类型（距离 / 角度 / 水准 / GNSS 基线）估计方差因子（Helmert 严密公式或 Förstner 迭代式），输出各组因子、多余度、迭代历史和组内 χ² 检验；与 Baarda、稳健估计的先后顺序写在报告里。
- **设计**：先验点位精度、误差椭圆、边长相对精度、可靠性；方案对比；贪心 / 分支定界 / MILP 观测优化；
  DEM 通视约束。
- **数据**：通用 CSV / JSON / Leica GSI 导入；平差成果导出为 CSV、GeoJSON、DXF；工程包（zip）导入导出。
- **网页**：DEM / 实景影像 / OSM 底图可切换，图上显示观测线、误差椭圆与剖面；仪表盘带实测平差面板，
  可导入外业观测、下载报告。

## 安装

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e ".[webmap]"          # 核心 + 网页；只做计算时可用 pip install -e .
pip install -e ".[pdf]"             # PDF 报告（Playwright + pypdf：封面、带页码的可点击目录；也可只装 Chrome/Chromium 并设 CTRLNET_CHROME，此时目录无页码）
pip install -e ".[test]"            # 运行测试
```

DOCX 报告用项目自带的 python-docx 生成，不需要 pandoc。离线环境的安装说明见 [docs/offline_install.md](docs/offline_install.md)。

## 快速开始

[`examples/hybrid_utm50/`](examples/hybrid_utm50) 是一个合成的 UTM 50N 控制网，有 6 个点，观测包括
4 条距离、4 个角度、6 段水准和 7 条 GNSS 基线。其中在水准测段 L34 上故意加了 +30 mm 的粗差：

```bash
E=examples/hybrid_utm50
ctrlnet new demo.sqlite --points $E/points.csv --observations $E/observations.json --crs EPSG:32650
ctrlnet adjust  --project demo.sqlite --measured --model hybrid --zeta plane --format md --out hybrid.md
ctrlnet adjust  --project demo.sqlite --measured --model hybrid --zeta plane --format dxf --out hybrid.dxf
ctrlnet report  --project demo.sqlite --out report --measured-model hybrid --measured-zeta plane --pdf
ctrlnet serve   --project demo.sqlite          # http://127.0.0.1:8765 （只绑定本机地址）
ctrlnet serve   --project demo.sqlite --no-thesis  # 产品模式：不挂载 /thesis 论文模式、不创建论文 SQLite（也可设 CTRLNET_THESIS=0）；中性编辑页 /editor 始终可用
# 中性编辑页 /editor：控制网等级默认用内置默认表（未与国标核对）；可选已核对的 GB 50026-2020 表，或自定义等级，并可设置局部坐标原点（详见 reports/product_netgrades_verification.md）
# 中性编辑页 /editor 的平差计算走产品的新平差引擎，精度全部是严格单位：Qxx/Qyy 为 mm²/″²（点位协方差 mm² = mw²·Q），M、E、F 为 mm，限差判定也用严格 M，不再做 cm² 缩放；点库没有观测值，所以只给协方差、不改坐标。中性编辑页不预设 20 mm 点位限差：未填写时只显示数值、状态为「未设限差，不判定」；在工程里填写（严格 mm，随工程保存）后才判定并写明依据。等级表没有点位限差字段，不会按等级编造。论文模式 /thesis 仍用原 20 mm 和原口径。论文模式 /thesis 仍用库级论文核和论文数值口径（Q÷100、M÷10，边长分母 S/0.01 m）。同一拓扑两核换算后一致（差别只在论文核取 ρ=206265，约 1e-6），见 tests/test_editor_engine.py。坐标与角度拓扑文本的解析/导出在 ctrlnet.editor_text（ctrlnet.thesis 仍重新导出同名函数，旧导入可用）。
```

联合平差的结果：剔除粗差前 χ² = 61.23，超过临界值 30.14，整体检验拒绝；数据探测剔除 L34 后
χ² = 11.71，低于临界值 28.87，检验通过。σ̂0 = 0.807，ζ0 = −7.9981 ± 0.0023 m。

其他常用命令：

```bash
ctrlnet import field.csv --project demo.sqlite            # 把外业观测导入已有工程（CSV / JSON / GSI）
ctrlnet adjust --project plan.sqlite --measured --test tau --robust igg3   # τ 检验 + 稳健估计（默认平面引擎 irls；--robust-engine legacy 可复现旧结果）
ctrlnet network data/reference/ghilani_section_17_8_gps.json --format md   # 独立文件的水准网 / GNSS 网
ctrlnet adjust --project demo.sqlite                       # 先验精度设计（不需要观测值）
ctrlnet package --help                                     # 工程包导出 / 检查 / 导入
```

也可以用 `python -m ctrlnet …` 代替 `ctrlnet …`。网页 API 有 `/api/adjust/measured?model=hybrid&zeta=plane&format=json|md|csv|geojson|dxf`
和 `/api/report?format=html|md|docx|pdf`，完整列表见 `http://127.0.0.1:8765/api/docs`。

实测 API 支持 `global_alpha=0.1` 配置整体 χ² 检验显著性（默认 0.05，1.11e-16 < 值 < 0.5），独立于数据探测 `alpha`；JSON 和 `format=md` 返回实际采用的水平。此参数暂未接入仪表盘控件及 `/api/report` 完整报告。

## 验证

以下结果都由测试套件自动复现（`tests/`）：

| 算例 | 结果 |
|---|---|
| Ghilani & Wolf《Adjustment Computations》第 4 版例 16.2（平面网，含粗差） | 剔除 QTR；参考方差 2.1959（书中 2.20）→ 0.1243，自由度 12；残差、坐标与 r_i 在书中舍入范围内一致 |
| 同书例 12.1（水准网） | 高程差 ≤ 0.03 mm；vᵀPv 1.27212（书中 1.26976），书中 S0 与其数据不自洽 |
| 同书 §17.8（GPS 网） | 参考方差 0.6135，自由度 27；12 个坐标与 39 个残差分量差 ≤ 0.005 mm |
| §17.8 投影到 UTM 16N 后用联合平差引擎重算 | 与 ECEF 引擎相差 ≤ 1.9e-9 m |
| 联合平差合成网，300 次蒙特卡洛 | σ̂0² 均值 0.982（期望 1 ± 0.019），χ² 拒绝 14/300（期望约 15），P6 的 σH 实测 2.585 mm、先验 2.650 mm |
| 平差前闭合差检核：水准环 / 路线、GNSS 同步环 / 异步环（按基线 `session` 或起止时间推断）、表 3 边数上限、表 2 平均边长、布网（独立基线 / 多余度 / 时段数）、山区限差 | 手算算例：同步三边环限差 1.7321 / 3.0 mm（附录 F），含 AB 的两个三角形 W_X = 1.5 mm 合格、2.0 mm 超限；异步 6 边环 3√6σ = 36.742 mm（GB 50026 为 24.495 mm）；7 边环 B/C 级超限、D/E 级合格；C 级平均边长 17 km 在 2009（20 km）合格、2024（15 km）超限；三时段×三接收机 4 点 J独=6、J必=3、J多=3；树状网比值 1.0 按 GB 50026 1.5 倍记提醒且不算超限；山区 W = +28 mm 的环，三等平原 24 mm 超限、山区 30 mm 合格 |
| 分网水准基准：固定、加权（sigma_h_mm）、自由网（最小范数 ΣδH=0）、拟稳 | Ghilani 例 12.1：固定与以 A 为拟稳点的解与书中高程差 ≤ 0.05 mm；自由网相对高程与固定 A 一致，Cx·1 = 0 且 Σ(H−H0)=0；三点加权网与独立法方程一致 |
| 联合平差水准基准与分网水准相同：固定 / 加权 / 自由网 / 拟稳（内约束作用在 δH = δh − ∂ζ，可与平面固定点并存；fixed_3d 视为高程固定） | 只用高差重算例 12.1：固定与拟稳 A 的高程与书中差 ≤ 0.05 mm，并与分网引擎在 1e-10 m 内一致；自由网相对高程与固定 A 一致且 Σ(H−H0)=0；三点加权网与独立法方程一致；自由网 + 固定高程 / 加权、拟稳未指定点等与分网相同报错 |
| 稳健估计 IGG-III（k0 1.5 / k1 3.0）与 Huber（c 1.345），标准化残差含多余观测分量 r_i；联合平差合成网 +30 mm 水准 L34、+60 mm GNSS G45-Z、+15″ 角度；Ghilani 例 12.1 水准与 §17.8 GNSS 加粗差 | IGG-III 三个联合算例都只剔除所加粗差，与 Baarda 一致；L34 解与无粗差解差 0.36 mm（含粗差最小二乘 6.1 mm）；Huber 降权不剔除（L34 权 < 0.6，距无粗差解 2.8 mm）；教材水准 DA +30 mm / AC +60 mm、GNSS FC / AE / BD 同样定位；三点共同决定一点的距离粗差（D46）无法区分时回退 Huber 并提示 |
| 平面网抗差并入同一 IRLS 引擎（精确残差协方差 Qv，尺度 prior/MAD）；库函数默认仍为旧引擎（先验 Qv + 始终 MAD），产品路径（CLI / API / 网页）默认 irls，可用 `--robust-engine legacy` 复现已有工程 | Ghilani 例 16.2：两引擎都剔除 QTR；irls（prior）与 Baarda 剔除后的坐标差 4e-9 毫英尺，与书中读数最大差 5.7 毫英尺（书中舍入 0.01 英尺）；旧引擎与书中差 15.4 毫英尺。再在 QR 上加 0.5 英尺，两引擎都检出 QR（并仍检出书中的 QTR）。合成网 80 mm 粗差 d3：irls 因 IGG-III 在相邻边之间振荡而回退 Huber（d3 权最小，约 0.11），legacy 硬剔除 d3（并误伤 d1） |
| 联合平差方差分量估计：距离 / 角度 / 水准 / GNSS 基线各一组，Helmert 严密公式（Teunissen & Amiri-Simkooei 2008；块对角时即 Şahin 1992 / Yavuz 2011 的教科书方程）与 Förstner 迭代式；负方差取下限并冻结，多余度过小的组不估计，可设基准组 | 随机线性系统上与逐字写出的教科书 Helmert 方程一致（≤ 1e-10）；两组直接观测与手算一致；严密式单步无偏（1500 次模拟）；Förstner 不动点与数值 REML 最大化一致（相对差 < 1e-4）；合成 4×4 网（先验精度故意给错：距离 4、角度 0.25、水准 2.25、GNSS 1），每种 100 个种子：Helmert 均值 3.97 / 0.240 / 2.02 / 0.992，无粗差剔除时水准 2.25（±0.09）；**未复现**崔希璋《广义测量平差》或 Yavuz 算例（数据不可得） |
| 中国坐标系：CGCS2000 / Xian 1980 / Beijing 1954 的 192 个 6° / 3° 高斯-克吕格 EPSG（EPSG Dataset v12.029，proj.db 读出） | 对照 PROJ 9.8.1 的正反算（192 CRS × 3 点）最大差 2.8e-9 m / 3.2e-9 m；EPSG 对这些基准只有 6 条 Beijing 1954→WGS 84 区域参数，Xian 1980 ↔ CGCS2000 等没有公开参数，只提供公共点解算流程 |
| 可靠性：多余观测分量 r_i、内部可靠性 MDB、外部可靠性（MDB 引起的最大点位位移）；设计阶段 α=0.05、λ0=7.849；实测阶段默认 Baarda 1968 α0=0.001、功效 80%，可在 CLI / API / 网页改 | 精确 δ0≈4.13215、λ0≈17.07465，圆整表值 δ0=4.13、λ0=17.075；同一网形两种约定的 MDB 之比等于 √(λ0 之比)。 Ghilani 例 16.2 剔除 QTR 后，不相关观测上 MDB = σ·δ0/√r_i 成立（显示「mm」实为毫英尺）。 联合 / 分网 / 设计阶段的报告和网页都输出，含外部影响点 |
| 平差报告 DOCX（python-docx，不依赖 pandoc） | 回读含目录、第 1–13 节、闭合差、复现命令与 Markdown 相同的关键数值；目录为 Word TOC 域（`TOC \o "2-2" \h \z \u`）加 PAGEREF 书签列表作后备，打开时更新页码；LibreOffice 转 PDF 后，目录中「1. 工程概况」的页码与该节实际所在页一致 |
| 地方独立坐标系（任意中央经线、加常数、投影高程面）与网页 CRS 选择器 | 对照 PROJ 9.8.1（同椭球纯投影，6 组 × 5 点，含椭球放大 a′=a(1+h0/R)）最大差约 7e-9 m；写入工程后按经纬度重算平面坐标 |

## 文档

| 主题 | 文件 |
|---|---|
| 实测平差（平面）、Pope τ、报告第 12 节 | [docs/measured_adjustment.md](docs/measured_adjustment.md) |
| 联合平差（平面 + 水准 + GNSS，ζ 模型） | [docs/hybrid_adjustment.md](docs/hybrid_adjustment.md) |
| 导入导出格式（CSV / JSON / GSI / GeoJSON / DXF），水准与 GNSS 行 | [docs/field_io.md](docs/field_io.md) |
| 对向 / 往返 / 重复观测：配对识别、较差统计、限差（不预设）、取均值或逐条入平差、随机模型与模拟验证 | [docs/repeated_observations.md](docs/repeated_observations.md) |
| 中国坐标系、EPSG 有无公布转换参数、公共点解算流程（`ctrlnet crs`） | [docs/helmert.md](docs/helmert.md#中国常用坐标系cgcs2000--xian-1980--beijing-1954) |
| 底图（DEM / 影像 / OSM / MBTiles） | [docs/basemaps.md](docs/basemaps.md) |
| 方案生命周期 | [docs/scenario-lifecycle.md](docs/scenario-lifecycle.md) |
| 多工程管理（工程库：列表/搜索/新建/复制/重命名/归档/恢复/删除/最近打开，CLI + 仪表盘 + 编辑器） | [docs/project_management.md](docs/project_management.md) |
| 完整参考手册：全部模块、设计 / 优化 / DEM / 配准 / 工程包 / 论文模式 | [docs/reference.md](docs/reference.md) |

## 约定与限制

- 内部单位：长度 m，角度 rad；显示时距离和高差用 mm，角度用角秒。残差 = 观测值 − 平差值，
  验后中误差乘以 σ̂0。
- 联合平差的平面观测必须先归算到格网；ζ 模型有 none / given / constant / plane，以及导入的
  大地水准面/高程异常格网 grid / grid_offset（`ctrlnet geoid import`，GTX / ISG 2.0 / ESRI ASCII / GeoTIFF，双线性内插）；联合平差只做 Baarda w 检验（不做 τ），稳健估计为可选的 IGG-III / Huber。联合平差可选方差分量估计（`--vce helmert|forstner`，仅联合模型）；联合设计精度（先验 σ、r_i、MDB、外部可靠性）：`ctrlnet adjust --model hybrid`（不加 --measured）或面板「联合设计精度」。设计阶段默认 α=0.05、λ0=7.849，不受实测选项影响。实测平差可靠性默认用 Baarda 1968 的 α0=0.001、功效 80%，圆整值 δ0=4.13、λ0=17.075（程序内存精确值）；可用 `--reliability-alpha` / `--reliability-power`、报告的 `--measured-reliability-*`、API `reliability_alpha` / `reliability_power` 或网页面板「可靠性 α0 / 功效」改（0<α0<0.5，0.5≤功效<1），报告注明实际采用的 α0、功效、δ0 和 λ0。
- 闭合差检核：同步环 / 异步环优先用基线的 `session` 列；没有标签但有起止时间时，按时间重叠自动分时段（软件规则，不是规范算法）。没有 session 也没有成对时间时全部按异步环检核并在结果里写明。同步环限差 √3/5·σ、3/5·σ 来自 GB/T 18314-2009 附录 F，n 边同步环的一般式取自 GB 50026-2020 §3.2.12（与 2007 §3.2.11 系数相同）。表 3 边数上限 B/C/D/E = 6/6/8/10（2009 含附合路线，2024 条文只写异步环）。2009 表 2 平均边长 E = 3 km、C = 20 km 转引自教学材料，未打开官方 PDF 原页，允许自定义。产品模式可选按 GB 50026-2020 表 3.3.1 检核导线（长度、边数、方位角闭合差 k√n、全长相对闭合差，短于表长 1/3 时按 0.13 m）和 §3.2.4(4) GNSS 闭合环边数不宜多于 6 条的提醒（`--traverse-check`、`--gnss-ring-sides gb50026-2020`，默认关闭）。另可选检核测距（表 3.3.16：读数较差、测回较差、往返较差 2(a+b·D)）与电磁波测距三角高程（表 4.3.2、4.3.3：对向观测高差较差、附合或环形闭合差、每千米高差全中误差、垂直角较差；`--edm-check`，默认关闭，测回数只作提示）；`--auto-pair` 可从方案已有观测自动识别导线、配对往返距离与对向天顶距取数（规则透明、无法配对的如实列出、手填优先）；手填 `gnss_height` 可按 §4.4.5 检验卫星定位高程（Δh ≤ 30√D，检测点数 ≥ 5% 且 ≥ 3）。水准山区限差默认只实现 GB/T 12898 表 9 的三 / 四等 ±15√L / ±25√L，有测站数时用未取整的 3.75√n / 6.25√n；产品模式可选用已核对的 GB 50026-2020 表 4.2.1 山地栏 4√n / 6√n（`--leveling-standard gb50026-2020`）。布网：独立/必要比值 1.5 来自 GB 50026-2020 §3.2.4(5)（2007 为 (4)，不宜）；「每点三条独立基线」不是 GB/T 18314 条文，默认只列出，需自行设下限才判定。2009 表 5 时段数/时长转引自公开转录，未打开官方原页；2024 表 5 未核对，不套用 2009 数字，允许自定义。
- 分网水准与联合平差的水准基准都用内约束（自由网 ΣδH=0，拟稳只约束稳定点），不用微小权伪观测，自由度按 n−rank 计。自动基准不会悄悄改成自由网。联合模型中内约束作用在 δH（含 ζ 参数偏导），平面固定点不算高程固定；fixed_3d 与 fixed_h 是硬固定，与自由网 / 拟稳不能混用。
- 中国坐标系：Xian 1980 ↔ CGCS2000、Beijing 1954 ↔ CGCS2000、CGCS2000 ↔ WGS 84 在 EPSG 里没有公布参数，ctrlnet 不提供也不编造，只给公共点解算流程；Beijing 1954 → WGS 84 只有 6 条区域参数（精度 1–15 m）；已弃用的 EPSG 21473–21483 与 New Beijing（4555）不作投影；不含垂直基准和 NADCON 类格网。自定义 TM 只改投影，椭球不同时不会自动做基准转换。
- 水准测段串联时，粗差无法定位到具体是哪一段，报告会把这种情况列出来。
- 网页只服务本机，没有多用户权限。Esri 影像底图用于商业部署时，需要自己的 ArcGIS 许可。
- 原论文的复现页面（`/thesis`）作为可选模块保留，见参考手册。

## 开发

```bash
PYTHONPATH=src python -m pytest -q                    # 完整测试
python scripts/test_network_projects_e2e.py            # 浏览器端到端（Playwright + Chrome）
ruff check --select E9,F63,F7,F82 src tests
```

GitHub Actions 的配置放在 `ci/github-actions-ci.yml`，复制到 `.github/workflows/` 即可启用。
