# 坐标基准转换：Helmert 七参数 / 三参数

模块：`src/ctrlnet/helmert.py`（模型与估计）、`src/ctrlnet/datum_transform.py`（公共点解析、工程转换）、
`src/ctrlnet/helmert_cli.py`（CLI）。依据：IOGP Geomatics Guidance Note 7-2（2019）§4.2.3–4.2.5。

## 模型

正算（GN7-2 §4.2.3）：`V_T = M·R·(V_S − V_P) + V_P + T`，其中 `M = 1 + dS·10⁻⁶`，
V_P 为旋转中心（Molodensky–Badekas 用；普通 Helmert 时 V_P = 0）。

| 约定 | EPSG 方法 | 小角旋转矩阵 R |
|---|---|---|
| Position Vector（PV） | 1033（3D 1037；MB 1061） | `[[1,−rZ,rY],[rZ,1,−rX],[−rY,rX,1]]` |
| Coordinate Frame（CF，Bursa–Wolf） | 1032（3D 1038；MB 1063） | 上式转置 |
| 三参数（地心平移） | 1031 | 单位阵 |

* PV 与 CF 互换只需旋转变号：`Helmert.to_convention()`。
* `exact=True` 使用严密复合旋转矩阵（GN 中 CF 为绕 X、Y、Z 依次旋转的乘积，PV 为其转置），
  与 PROJ `+exact` 一致；默认小角矩阵与 PROJ 默认一致。
* 时间相关参数（EPSG 1053/1056）：`p(t) = p + ṗ·(t − t0)`，`Helmert.at_epoch(t)`。
* 反算 `reverse(method=…)`：
  * `exact`（默认）：严格解正算模型。
  * `approximate`：EPSG 约定，七参数全部变号后正算（GN7-2 允许的近似）。
  * `transpose`：`Rᵀ(V − V_P − T)/M + V_P`，即 PROJ 的反算。小角矩阵下 Rᵀ ≠ R⁻¹，
    误差约为 r²·|V|：GN 例 1238 中为 2.6×10⁻⁵ m。
* 坐标协方差按 `J·C·Jᵀ` 传播（`apply_covariance`）；GNSS 基线向量只受 M·R 作用，不加平移。

## 由公共点估计

`estimate_transformation(src, dst, model="7p"|"3p", convention, exact, pivot=None|"centroid"|xyz, weights)`：

* 采用 Gauss–Newton 法，雅可比矩阵用中心差分，以 SVD 解算并做列尺度缩放。几何退化
  （少于 3 个非共线点，3p 时少于 1 个点）时抛出 `HelmertError`。
* 源坐标视为无误差，权取每点或每分量的相对逆方差，也可由 CSV 的 `sigma_mm` 列给出。
* 输出：参数（m、″、ppm）、中误差 σ = σ̂0·√diag(Q)、相关系数矩阵、σ̂0² = vᵀPv/(3n − u)、
  三维残差及其在本地 ENU 方向上的分量。
* `pivot="centroid"`（Molodensky–Badekas）使平移与旋转解相关。在单元测试用例中（12 点、5 mm 噪声），
  平移与旋转的最大相关系数从 0.92 降到 5×10⁻⁸，平移中误差从约 13 mm 降到 1.2 mm。

### 源坐标含误差：对称平差（Gauss–Helmert / 加权总体最小二乘）

`src_weights`（CLI `--symmetric [--src-sigma-mm]`；CSV 列 `ws` 或 `sigma_s_mm`；面板“源坐标含误差”）把源坐标也当作观测：

* 条件方程 T(ŝ) − t̂ = 0，在 Gauss–Helmert 模型中迭代：
  * M = J·Q_s·Jᵀ + Q_t（J = M·R，按点 3×3 分块），N = Aᵀ M⁻¹ A；
  * 改正数 v_s = Q_s Jᵀ k，v_t = −Q_t k。
* 输出源、目标坐标改正数。不给源权时，源坐标按与目标坐标同精度处理，并在结果中注明。
* 不给 `src_weights` 时，结果与源坐标无误差的 Gauss–Markov 解完全一致。
* 雅可比矩阵为解析式：平移列为 I；旋转、尺度列对 3×3 矩阵 M·R 求导，再乘 (V − V_P)。

### 粗差检验与剔除（data snooping）

* 每个坐标分量的统计量用不符值 e = t − T(s) 计算，其协因数 Q_ee = M − A N⁻¹ Aᵀ（对称平差同样适用）：
  * 权为绝对值（中误差以 mm 给出，权 = 1/σ²）时：Baarda w = e/√Q_ee，验前 σ0 = 1，临界值为 N(1 − α/2)
    （α = 0.001 时为 3.29）。同时做全局 χ² 检验（95 % 双侧）。此时 σ̂0 是无量纲的验后方差因子。
  * 权为相对值时：Pope τ = e/(σ̂0 √Q_ee)，临界值取 τ 分布（自由度 3n − u）。
* 输出每点的最大 |w| 或 |τ|、超限标记，以及多余观测分量 r_i = Q_ee,ii / M_ii。
* `snoop_transformation`（CLI `--snoop [--alpha]`；面板“粗差探测并剔除”）每轮剔除统计量最大且超过临界值的
  公共点，然后重新估计，直到不再超限为止。若再剔除会使多余观测少于 1 或点数不足，也会停止。
* 剔除的点逐一列出：轮次、分量、统计量、临界值、当轮残差，以及按最终参数计算的偏差（样本外检核）。

公共点 CSV（表头不区分大小写）：
`name,xs,ys,zs,xt,yt,zt[,w|sigma_mm][,ws|sigma_s_mm]`，或者
`name,lat_s,lon_s,h_s,lat_t,lon_t,h_t`（经纬度单位为度，需给出 `--src-ellipsoid/--dst-ellipsoid`）。

## 应用到工程

`transform_project(path, helmert, out=…, target_crs=…, reverse=False, dry_run=False)` 只写出**新的**工程文件，
不会就地修改原工程。转换步骤：

1. 点由 TM 坐标反算为经纬度：平面坐标与 h = H + ζ 转为源椭球 ECEF。
2. 用 Helmert 转换到目标 ECEF，再转为目标椭球经纬度，按 `target_crs` 正算为 TM 坐标。
3. 保留正高 H，高程异常更新为 ζ' = h' − H。
4. GNSS `gnss3d` 基线的 dX/dY/dZ 及其协方差一并旋转、缩放。
5. 转换记录写入 `metadata.datum_transformations`（参数、方法、点数、最大位移），报告“1.1 坐标基准转换记录”中列出。

预览和转换结果中的“水平位移”（逐点 `shift_m`、汇总 `max_horizontal_shift_m`）是源、目标经纬度之差在地面上的长度
（`geodesy.horizontal_shift_m`：平均纬度处的子午圈 / 卯酉圈曲率半径，目标椭球），**不是** E/N 坐标差。
`target_crs` 换了投影带或投影时，E/N 差还包含假东、中央子午线的变化（e2e：工程 EPSG:4547 → EPSG:32649，
|ΔE| 达 307,629 m，水平位移仍为 57.331 m）。与 GeographicLib（pyproj Geod）比较：位移 ≤ 0.005°（约 550 m）的
500 个随机点最大差 3.8×10⁻⁷ m，≤ 0.05° 时 0.4 mm。面板可填“目标 CRS”预览。

## 内置参数库（EPSG）

`src/ctrlnet/helmert_library.json` 收录 22 个常用的三参数 / 七参数 / 时间相关 / Molodensky–Badekas 转换。
这些参数**不是手抄的**：`scripts/helmert_library_build.py` 从 PROJ 9.8.1 自带的 `proj.db`（pyproj 3.8.0，
EPSG Dataset v12.029，2025-10-02）中直接读出，并按 `unit_of_measure.conv_factor` 换算成 m / 角秒 / ppm（速率按年）。
每条记录保存：

* EPSG 代码、名称、方法及方法代码、转换精度、operation_version；
* 源 / 目标 CRS 的代码、名称、基准与椭球（a、1/f）；
* 参考历元、速率，以及 MB 的 pivot；
* 适用区域（名称、经纬度范围框和 EPSG 区域代码）。

文件头的 `provenance` 记录数据集版本、提取工具、提取日期、单位说明和 EPSG 使用条款链接
（https://epsg.org/terms-of-use.html）。

| EPSG | 名称 | 方法 | 精度 (m) | 适用区域 |
|---|---|---|---|---|
| EPSG:1133 | ED50 to WGS 84 (1) | Geocentric translations (geog2D domain) | 10.0 | Europe - west (DMA ED50 mean) |
| EPSG:1173 | NAD27 to WGS 84 (4) | Geocentric translations (geog2D domain) | 10.0 | USA - CONUS - onshore |
| EPSG:1305 | Tokyo to WGS 84 (5) | Geocentric translations (geog2D domain) | 4.0 | South Korea - onshore |
| EPSG:15918 | Beijing 1954 to WGS 84 (1) | Geocentric translations (geog2D domain) | 1.0 | China - Ordos basin |
| EPSG:15919 | Beijing 1954 to WGS 84 (2) | Position Vector transformation (geog2D domain) | 15.0 | China - offshore - Yellow Sea |
| EPSG:15920 | Beijing 1954 to WGS 84 (3) | Position Vector transformation (geog2D domain) | 15.0 | China - offshore - Pearl River basin |
| EPSG:15921 | Beijing 1954 to WGS 84 (4) | Geocentric translations (geog2D domain) | 1.0 | China - Tarim - 77.5°E to 88°E and 37°N to 42°N |
| EPSG:15935 | Beijing 1954 to WGS 84 (5) | Position Vector transformation (geog2D domain) | 10.0 | China - offshore - Bei Bu |
| EPSG:15936 | Beijing 1954 to WGS 84 (6) | Geocentric translations (geog2D domain) | 1.0 | China - Ordos basin |
| EPSG:1311 | ED50 to WGS 84 (18) | Position Vector transformation (geog2D domain) | 1.0 | Europe - common offshore |
| EPSG:1626 | ED50 to ETRS89 (4) | Position Vector transformation (geog2D domain) | 1.0 | Denmark - onshore |
| EPSG:1314 | OSGB36 to WGS 84 (6) | Position Vector transformation (geog2D domain) | 2.0 | UK - Great Britain onshore and nearshore; Isle of Man |
| EPSG:1776 | DHDN to ETRS89 (2) | Position Vector transformation (geog2D domain) | 3.0 | Germany - West Germany all states |
| EPSG:4833 | Amersfoort to WGS 84 (4) | Coordinate Frame rotation (geog2D domain) | 1.0 | Netherlands - onshore |
| EPSG:1753 | CH1903 to WGS 84 (1) | Coordinate Frame rotation (geog2D domain) | 1.0 | Europe - Liechtenstein and Switzerland |
| EPSG:15929 | BD72 to WGS 84 (3) | Coordinate Frame rotation (geog2D domain) | 1.0 | Belgium - onshore |
| EPSG:15865 | Pulkovo 1942 to WGS 84 (16) | Coordinate Frame rotation (geog2D domain) | 4.5 | Europe - FSU onshore |
| EPSG:8048 | GDA94 to GDA2020 (1) | Coordinate Frame rotation (geog2D domain) | 0.01 | Australia - GDA |
| EPSG:6276 | ITRF2008 to GDA94 (1) | Time-dependent Coordinate Frame rotation (geocen) | 0.03 | Australia - onshore and EEZ |
| EPSG:7790 | ITRF2008 to ITRF2014 (1) | Time-dependent Position Vector tfm (geocentric) | 0.01 | World |
| EPSG:8049 | ITRF2014 to GDA2020 (1) | Time-dependent Coordinate Frame rotation (geocen) | 0.03 | Australia - GDA |
| EPSG:1771 | La Canoa to REGVEN (1) | Molodensky-Badekas (CF geog2D domain) | 15.0 | Venezuela - onshore |

使用方法：
* CLI：
  ```bash
  ctrlnet helmert library --search osgb
  ctrlnet helmert library --at 37.2 108.5
  ctrlnet helmert forward pts.json --epsg 1314 --geographic
  ctrlnet helmert project proj.sqlite --epsg 15918 --target-crs EPSG:32649 --out proj_wgs.sqlite
  ```
  `--epsg` 不能和 `--params` 同时使用。
* API：`GET /api/helmert/library?q=&lat=&lon=`；`POST /api/helmert/preview` 可以传 `{"epsg": 15918, "reverse": false, "epoch": …}`。
* 面板：“内置参数库（EPSG）”下拉框会显示方法、源 → 目标 CRS、精度、适用区域和数据来源。时间相关参数需要填写坐标历元。

用库参数转换工程时：
* 源 / 目标椭球取自该 EPSG 转换的 CRS（反向时互换）。
* 工程 CRS 或 `target_crs` 的椭球与之不一致时给出警告。
* 源坐标落在适用区域之外的点会列出，并写入转换记录的 `points_outside_area_of_use`；`area_of_use_check` 记录判断方式（`polygon` 或 `bbox`）。判断方式见下节。
* 转换记录 `library` 保存 EPSG 代码、名称、方法、精度、适用区域和 provenance。报告“1.1 坐标基准转换记录”中显示
  EPSG 代码和数据集版本。

为支持库中的转换，`tmcrs` 新增了以下 CRS：
* ED50 / UTM 28N–38N（EPSG:23028–23038，International 1924）；
* Beijing 1954 3° Gauss–Krüger：带号格式 EPSG:2401–2421，中央子午线格式 EPSG:2422–2442（Krassowsky 1940）。

**验证**：
* 对每个条目，在其适用区域内取 5 个点，与 PROJ 按同一 EPSG 代码（`urn:ogc:def:coordinateOperation:EPSG::<code>`）
  的计算结果比较，共 22 个条目 110 个点。参考数据在 `tests/data/helmert/library_proj_reference.json`。
  * 最大差 1.6×10⁻⁹ m（EPSG:1626）。
  * 地心坐标条目按历元 2026.0 比较，此时的位移分别为：6276 为 2.00 m，7790 为 5.2 mm，8049 为 0.36 m。
  * 反向转换往返误差小于 10⁻¹¹°。
* 新增 TM CRS 与 PROJ 比较（8 个点）：最大差 2.3×10⁻⁹ m。
* 单位换算抽查：CH1903 rX 2.484 厘秒（centesimal second）= 0.804816″；Amersfoort rZ 9.1019 µrad。

### 适用区域多边形

proj.db 的 extent 表只有经纬度范围框，没有区域多边形。范围框常比实际区域大很多，例如前苏联范围框
（19.57°E 向东到 168.97°W）覆盖中国北部。因此 ctrlnet 改用 EPSG 的区域多边形判断：

* `scripts/helmert_library_build.py --polygon-cache DIR` 从 EPSG 注册库 API
  （`https://apps.epsg.org/api/v1/Extent/<code>/polygon`，GeoJSON）取库中 16 个区域的多边形，
  并核对名称和范围框与 v12.029 proj.db 一致（16/16 一致；取于 2026-12-01，记录了各多边形的修订日期，
  例如 1323 修订于 2026-06-17，晚于 v12.029，但范围框不变）。
* 存为 `src/ctrlnet/epsg_extent_polygons.json`（993,653 字节，239,726 个顶点）：坐标量化到 10⁻⁵°（约 1.1 m），
  int32 增量 + zlib + base64。
* 点判断用奇偶规则（含洞和多部件），并同时试 lon ± 360°（例如区域 2423 东到 190.43°，跨 180° 经线）。
  没有多边形的条目退回范围框。
* 验证（`scripts/epsg_extent_check.py`，shapely 2.2.0 只用于验证）：每个区域在其经纬度范围外扩 0.5° 内随机取
  4000 点，共 64,000 点，与 shapely 在**未量化**的 API 多边形上的结果相比，0 个不一致
  （`tests/data/helmert/epsg_extent_check.json`）。
* 范围框内实际不在多边形内的比例（每个区域 2000 个随机点）：ED50 西欧 68.5 %、丹麦 64.9 %、韩国 63.3 %、
  英国 61.3 %、欧洲近海 61.9 %、澳大利亚 GDA 60.5 %、前苏联 54.5 %、委内瑞拉 50.3 %、比利时 48.7 %、
  荷兰 47.5 %、德国 47.3 %、瑞士/列支敦士登 47.0 %、美国 39.1 %、澳大利亚陆地及 EEZ 35.6 %、鄂尔多斯 1.3 %、世界 0 %。
* `ctrlnet helmert library --at` 与 `GET /api/helmert/library?lat=&lon=` 按多边形筛选；API 条目带 `extent_code`
  和 `area_check`（`polygon` / `bbox`）。Python 中 `LibraryEntry.area_check(lat, lon)` 返回 `inside`、`method`、
  `extent_code`。面板显示“按 EPSG 区域多边形 <代码> 判断”。

## 入口

* CLI：
  ```bash
  ctrlnet helmert estimate common.csv --convention cf --report fit.md --out fit.json
  ctrlnet helmert estimate common.csv --model 3p
  ctrlnet helmert estimate common.csv --pivot centroid          # Molodensky–Badekas
  ctrlnet helmert project proj.sqlite --params fit.json --out proj_cgcs.sqlite --target-crs EPSG:4547 --dry-run --rows
  ctrlnet helmert forward pts.json   # 旧版 JSON 格式（弧度一阶模型）仍可用；也可以写 {"epsg": {...}}
  ```
* API：`POST /api/helmert/estimate`（`text`、`model`、`convention`、`exact`、`pivot`），
  `POST /api/helmert/preview`（试算，不写入工程；参数非法时返回 422）。
* 面板：“坐标基准转换（七参数 / 三参数）”，可以粘贴或上传 CSV、估计参数、查看参数和残差表、下载 md/json、
  预览应用到本工程后的点位位移。

## 验证

| 用例（GN7-2 / EPSG） | 公布值 | ctrlnet |
|---|---|---|
| 1238 PV（tZ 4.5、rZ 0.554″、dS 0.219 ppm） | 3657660.78 / 255778.43 / 5201387.75 | 3657660.7741 / 255778.4300 / 5201387.7491（PROJ 结果相同；手算 X = .774，公布值 X 差 6 mm） |
| 同例 CF（rZ −0.554″） | 同上 | 同上 |
| 1031 三参数 | 3771878.84 / 140349.83 / 5124421.30 | 完全一致 |
| 6276 时间相关 CF（ITRF2008→GDA94） | −3789470.004 / 4841770.686 / −1690895.108 | −3789470.00416 / 4841770.68645 / −1690895.10802；反算与公布值一致 |
| 1771 MB CF（La Canoa→REGVEN）第 3 步 | 2550138.46 / −5749799.87 / 1054530.82 | 2550138.4553 / −5749799.8703 / 1054530.8150；第 4 步 h = 180.514（公布值 180.51） |

GN7-2 示例的说明：
* 时间相关例中，算例 rZ' 一行印成 δrZ = 1.5551，但参数表与最终结果使用的是 1.1551。
* 与 PROJ 9.8.1 / pyproj 3.8.0 比较（`scripts/helmert_proj_reference.py` →
  `tests/data/helmert/proj_reference.json`）：28 组参数共 224 点，覆盖常规与大参数、PV/CF、小角/严密、
  时间相关和 MB。正算最大差 1.9×10⁻⁹ m，PROJ 反算最大差 3.7×10⁻⁹ m，严格反算往返最大差 1.9×10⁻⁹ m。
* pyproj 只是验证脚本的依赖，不是工程依赖。

### 估计的验证

* **对称平差**：采用 Zeng et al. (2020) *Earth Planets Space* 72:53 Table 8–12 的数据（Grafarend & Awange 2003 的
  7 个点，其中控制点 3/4/5/7，源、目标同权）。按 CF 严密模型计算（`tests/test_helmert_robust.py`）：

  | 量 | ctrlnet | 公布值 |
  |---|---|---|
  | θx / θy / θz | −1.10952684 / 0.92033888 / 1.07987046″ | −1.109526838 / 0.920338884 / 1.079870444″ |
  | λ − 1 | 6.26038 ppm | 6.2604 ppm |
  | t | 639.36018 / 72.49207 / 412.23630 m | 639.3602 / 72.4921 / 412.2363 m |
  | σ | 0.05797055 m | 0.0579705587 m |
  | 尺度中误差 | 0.82648 ppm | 0.8265 ppm |
  | 旋转中误差 | 0.2450 / 0.2674 / 0.2140″ | 2 倍 Gibbs 矢量中误差：0.2450 / 0.2674 / 0.2140″ |
  | 平移中误差（重心处，MB pivot） | 0.0270 m | 0.0270 m |

  源、目标改正数与 Table 12 一致到 0.05 mm（符号相反：表中为误差 = 观测 − 真值）。
* **蒙特卡洛**：200 次（测试）/ 500 次（开发时），源、目标各加 10 mm 噪声：
  * 对称平差 E[σ̂0²] = 1.0035（500 次）；忽略源误差时为 2.007（理论值 2）。
  * 参数 z 值标准差 1.00–1.05。
* **粗差探测**：12 点，σ = 5 mm，α = 0.001，各 1000 次：
  * 干净数据中出现剔除的次数：w 检验 23 次，τ 检验 38 次。每次运行 36 个检验，按独立检验估计约为 3.5 %。
  * 某一坐标加 50 mm（10σ）粗差：两种检验都 1000/1000 检出；只剔除该点的次数为 976（w）和 957（τ）。
* **实测 7 点**（Grafarend–Awange，相对权）：τ 检验最大 |τ| = 2.01，临界值 2.845，未剔除任何点。

## 限制

* 内置参数库只有 22 个条目，其余参数需由用户提供或由公共点估计。NTv2 / GeoTIFF 水平格网改正见
  [gridshift.md](gridshift.md)；格网文件需由用户提供（BETA2007、ntv2_0 等），库中的七参数只能达到表中精度。
* 区域多边形量化到 10⁻⁵°，离边界约 1 m 以内的点判断可能与 EPSG 原多边形不同。多边形取自 EPSG API 的当前版本，
  不是 v12.029 发布时的快照（范围框已核对一致）。
* 库中没有 CGCS2000 / 西安 80 的转换：EPSG Dataset v12.029（proj.db）中，没有任何以这两个基准为源或目标的转换（已查 Helmert、格网、其他和串联四张表）。北京54 → WGS 84 只有鄂尔多斯盆地的石油行业参数（EPSG:15918，精度 1 m）。
* 权按点或按分量给定，不支持点间或分量间的相关权阵。粗差检验按分量做 w/τ 检验（各分量的检验互相相关，
  未做多重检验校正）；剔除以点为单位。
* 七参数之外的模型（仿射、多项式）不在本模块范围内。

## 中国常用坐标系（CGCS2000 / Xian 1980 / Beijing 1954）

`src/ctrlnet/china_crs.json` 由 `scripts/china_crs_build.py` 从 PROJ 9.8.1 的 `proj.db`（EPSG Dataset v12.029，
2025-10-02）读出，没有手抄任何参数：6 个地理 CRS（4490 / 4480 / 4479 / 4610 / 4214 / 4555）、192 个投影 CRS，以及
EPSG 对这几个基准的**全部**坐标操作。

| 基准 | 椭球 | 高斯-克吕格 6° 带 | 3° 带 |
|---|---|---|---|
| CGCS2000（EPSG:4490） | CGCS2000（a=6378137，与 GRS80 相同） | 22 个（含带号 13–23 与 CM 75E–135E） | 42 个（带号 25–45 与 CM 75E–135E） |
| Xian 1980（EPSG:4610） | IAG 1975（a=6378140，1/f=298.257） | 22 个 | 42 个 |
| Beijing 1954（EPSG:4214） | Krassowsky 1940（a=6378245，1/f=298.3） | 22 个 | 42 个 |

* 都是横轴墨卡托（EPSG 方法 9807）：k0 = 1，纬度原点 0，中央经线 6° 带 = 6z−3、3° 带 = 3z；"带号"版本 FE = z·10⁶+500000，
  "CM xxE" 版本 FE = 500000。已弃用的 21473–21483 不收录；"New Beijing"（EPSG:4555）只作为信息给出。
* 命令：`ctrlnet crs list --datum xian1980 --width 3`、`ctrlnet crs info 2384`、
  `ctrlnet crs project 4548 --lat 30.5 --lon 117.4`（同基准纯投影，加 `--east --north` 反算）、
  `ctrlnet crs status xian1980 cgcs2000`。API：`/api/crs/china`、`/api/crs/china/{code}`、`/api/crs/transformation`。
  工程 CRS 写成上面任一 EPSG 代码，`ctrlnet` 的投影、归算、基准转换和网络底图都自动取到对应椭球与中央经线。
* **投影验证**：`tests/data/china_crs_proj_reference.json` 是 PROJ 对 192 个 CRS × 3 个点的正反算（基准的地理 CRS ↔ 投影 CRS，
  同基准纯投影）。ctrlnet 的 Krüger n⁶ 级数与 PROJ 相比：正算最大差 2.8×10⁻⁹ m，反算最大差 3.2×10⁻⁹ m。
  另有 CM 上子午线弧长的独立闭式公式核对（差 0.08 mm）。

### EPSG 有没有公布转换参数

`china_crs.json` 的操作列表是证据。EPSG v12.029 中这几个基准的坐标操作只有 6 条，都是 **Beijing 1954 → WGS 84**，
且都是区域性的（鄂尔多斯盆地 15918 / 15936、黄海 15919、珠江口盆地 15920、塔里木 15921、北部湾 15935），
均在上面的内置库里（`ctrlnet helmert library --at 37 108`）。

| 转换 | EPSG 状态 | ctrlnet 的做法 |
|---|---|---|
| Xian 1980 ↔ CGCS2000 | **没有**公开参数（PROJ 只给精度未知的零平移 ballpark） | 不提供、不编造；用公共点自行解算 |
| Beijing 1954 ↔ CGCS2000 | **没有** | 同上 |
| CGCS2000 ↔ WGS 84 | **没有**（PROJ 视同一框架的零平移，精度未知） | 同上；需要时用公共点或 ITRF 站坐标 |
| Xian 1980 ↔ WGS 84 | **没有** | 同上 |
| Beijing 1954 → WGS 84 | 6 条区域参数，精度 1–15 m | `ctrlnet helmert project --epsg <代码>`，只在适用区域内 |

没有公开参数的转换，流程是：

```bash
# 公共点 CSV：两套坐标都已知的点（经纬度 + 大地高，或空间直角坐标），覆盖整个工程范围
ctrlnet helmert estimate common.csv --src-ellipsoid IAG75 --dst-ellipsoid CGCS2000 \
        --model 7p --pivot centroid --symmetric --snoop --out fit.json
ctrlnet helmert project proj.sqlite --params fit.json --target-crs EPSG:4548 --out proj_cgcs.sqlite
```

参数只在公共点覆盖的范围内有效；`ctrlnet crs status <源> <目标>` 会把这段说明直接打印出来。测试里用合成的"真值"参数
（`tests/test_china_crs.py` 里的 `TRUTH`，**不是**真实的转换参数）验证了这条流水线：16 个含 3 mm 噪声的公共点，
独立检核点上的坐标与真值相差最大 2.4 mm。

### 网页选择器与地方独立坐标系

网页左侧「工程设置 · 坐标系」可以搜索中国坐标系表和 ctrlnet 已支持的其它 EPSG 横轴墨卡托（UTM / MGA / ED50 / ETRS89 / DHDN / NAD27 / NAD83），
显示椭球、中央经线、加常数和适用范围；选中后写入工程，默认按经纬度重算平面坐标（同椭球纯投影，不做基准转换）。
命令与 API：`ctrlnet crs search`、`ctrlnet crs define`、`ctrlnet crs set 工程.sqlite <CRS>`；
`GET /api/crs/catalog`、`POST /api/crs/define`、`PUT /api/project/crs`。

地方独立坐标系写成 `TM:` 字符串，例如：

```
TM:ell=CGCS2000,cm=113.5,fe=500000,fn=0,k0=1,h0=80,lat0=30.5,name=某市独立
```

可以任意指定中央经线、东/北加常数、中央经线尺度 k0，以及投影高程面 h0。
**投影高程面用椭球放大**（扁率不变）：在参考纬度 lat0 处取平均曲率半径 `R = √(M N)`，把长半轴放到该高程面：

`a' = a (1 + h0 / R)`

正反算在放大后的椭球上进行。扁率不变时，这与把 k0 乘以 `(1 + h0/R)` 在数学上等价（线性量都随 a 成比例）；
ctrlnet 按放大公式实现，并用两种算法交叉核对。对照 PROJ 9.8.1 的纯投影管道（源为同一椭球上的经纬度，不做基准转换；
放大时 PROJ 用 `+a=a'`、`+rf=1/f`）6 组 × 5 个点，正反算最大差约 7×10⁻⁹ m。
`h0 ≠ 0` 时必须给出 lat0；自定义 TM 不做基准转换。
