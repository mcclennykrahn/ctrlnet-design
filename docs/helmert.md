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

* 不内置 EPSG 参数库，参数需由用户提供或由公共点估计；不处理格网改正（NTv2 等）。
* 权按点或按分量给定，不支持点间或分量间的相关权阵。粗差检验按分量做 w/τ 检验（各分量的检验互相相关，
  未做多重检验校正）；剔除以点为单位。
* 七参数之外的模型（仿射、多项式）不在本模块范围内。
