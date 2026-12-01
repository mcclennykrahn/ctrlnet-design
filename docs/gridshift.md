# 水平格网改正（NTv2 / GeoTIFF 水平偏移格网）

`src/ctrlnet/gridshift.py` 读取并应用水平格网改正：NTv2（`.gsb`，含子格网，两种字节序）和 PROJ 的 GeoTIFF
水平偏移格网（GTG 规范，`TYPE=HORIZONTAL_OFFSET`，含多 IFD 子格网）。算法与 PROJ `hgridshift`（`grids.cpp`）一致：

* 节点改正量换成弧度后转为 float32（与 PROJ 相同），NTv2 经度正向为西，读入时取反。
* 选格网：按文件顺序取第一个包含该点的顶层格网（容差 (resX+resY)·10⁻⁵），再递归取第一个包含它的子格网。
* 双线性插值，格网边缘按 PROJ 的方式贴边。
* 反算：迭代（最多 10 次，容差 10⁻¹²），迭代点离开当前格网时才换格网。
* 输入 |纬度| > 90° 报错；经度按 PROJ 的 adjlon 规约到 ±180°，正算输出也规约。
* GeoTIFF：读波段 DESCRIPTION（latitude_offset / longitude_offset）、`positive_value`（只在有描述时读）、
  UNITTYPE（arc-second / degree / radian）；设置在 IFD 间沿用；层级按 `grid_name` / `parent_grid_name`，
  没有名字时按范围包含；AREA_OR_POINT=Point 时原点即节点；子数据集 `GTIFF_DIR:n` 按数字排序。
  GeoTIFF 读取用 rasterio（可选依赖，只在读 `.tif` 时需要）。

## 用法

```bash
ctrlnet gridshift info BETA2007.gsb                      # 子格网层级、范围、节点数、文件头基准/椭球
ctrlnet gridshift apply BETA2007.gsb --at 50.5 8.5       # 单点；--points pts.csv（name,lat,lon）；--inverse 反算
ctrlnet gridshift import proj.sqlite BETA2007.gsb --margin 0.1   # 裁剪到工程点范围 + 边距，存入工程
ctrlnet gridshift show proj.sqlite                       # 已存格网 + 每点所用子格网
ctrlnet gridshift project proj.sqlite --target-crs EPSG:25832 --out proj_etrs.sqlite [--dry-run --rows] [--inverse]
ctrlnet gridshift clear proj.sqlite
```

示例：BETA2007 在 (50.5°, 8.5°) 正算 Δφ = −4.340″、Δλ = −3.522″（子格网 DHDN90）。

* **存入工程**：`import` 把格网按工程点的经纬度范围加边距裁剪（保留各子格网中与该范围相交的部分及层级），
  以 float32 + zlib + base64 存在 `metadata.horizontal_grid`，记录文件名和 SHA-256；节点数上限 2×10⁶。
* **转换工程**（`project`，API `POST /api/gridshift/preview` 只试算）：
  * 点：工程 CRS（横轴墨卡托）→ 经纬度 → 格网改正 → 目标 CRS（缺省为工程 CRS）。高程不变（二维格网）。
  * GNSS 基线：按 T(x_from + v) − T(x_from) 变换（T：地心 → 经纬度 → 格网 → 地心），协方差用数值雅可比传播。
  * NTv2 文件头写有源 / 目标椭球（长短半轴）。工程 CRS 或目标 CRS 的椭球与之不符时给出警告，以提示方向或 CRS 选错。
  * 转换记录 kind = `grid_shift`：格网名、格式、文件、SHA-256、文件头的源 / 目标基准、各子格网用到的点数、方向。
    报告“1.1 坐标基准转换记录”显示为“水平格网改正 NAME（NTv2，文件 F，SHA-256 …）”。
  * 输出工程不再带 `horizontal_grid`（格网属于转换前的基准）。
  * 预览的“格网位移”是改正量在地面上的长度（源椭球子午圈 / 卯酉圈曲率半径），不是 E/N 坐标差：
    更换投影带时 E/N 差里还含有带号 / 假东的变化。
* **API**：`GET/POST/DELETE /api/gridshift`（POST 传 `{"filename", "data_b64", "format", "margin_deg"}`），
  `POST /api/gridshift/preview`（`{"inverse", "target_crs"}`；工程中没有格网时返回 422）。
* **面板**：“水平格网改正（NTv2 .gsb / GeoTIFF，含子格网）”：上传格网、清除、反算勾选、目标 CRS、预览表
  （点、子格网、Δφ/Δλ、格网位移、ΔE/ΔN）。

为了 DHDN / NAD27 / ETRS89 格网的工程，`tmcrs` 新增：ETRS89 / UTM 28N–38N（EPSG:25828–25838，GRS80）、
DHDN / 3° GK 2–5 带（EPSG:31466–31469，Bessel）、NAD27 / UTM 3N–22N（EPSG:26703–26722，Clarke 1866）、
NAD83 / UTM 3N–23N（EPSG:26903–26923）。与 PROJ 比较（`tests/data/gridshift/tm_reference.json`，11 个 CRS）
最大差 2.8×10⁻⁹ m。

## 验证（与 PROJ 9.8.1 hgridshift）

`scripts/gridshift_proj_reference.py`（pyproj 3.8.0 / PROJ 9.8.1，验证环境依赖，不是工程依赖）在每个格网上取
内部随机点、四角、节点、各边、距边 10⁻⁶ / 10⁻³ 格网间距的内外点和格网外点，用
`unitconvert | hgridshift +grids=<file> | unitconvert` 正算 / 反算，写出 `tests/data/gridshift/proj_reference.json`
（种子 20261201，可复现）。

* 提交的 21 个格网（PROJ `data/tests` 的全部 `test_hgrid*` 测试格网、BETA2007、ntf_r93、ntv2_0_downsampled，
  以及 PROJ-data 的 `de_adv_BETA2007.tif`、`fr_ign_ntf_r93.tif`；来源与许可见 `tests/data/gridshift/README.md`），
  1313 点 × 正 / 反 = 2626 次：
  * 2304 次两边都有结果：正算最大差 3.16×10⁻⁹ m，反算最大差 3.16×10⁻⁹ m；
  * 320 次两边都拒绝（格网外）；
  * 2 次不同（见下）。
* 完整加拿大格网 `ca_nrc_ntv2_0.tif`（PROJ-data，114 个子格网，4 个顶层，嵌套 1 层；约 10 MB，未提交，
  脚本 `--extra-dir`）：3780 点 × 2，7538 次两边都有结果，正算最大差 1.58×10⁻⁹ m，反算 2.71×10⁻⁹ m；
  22 次两边都拒绝；0 次不同。
* NTv2 与转换得到的 GeoTIFF（BETA2007、ntf_r93）在同一点结果相同；正 / 反算往返测试；
  DHDN EPSG:31467 → ETRS89 EPSG:25832 的工程转换（点、GNSS 基线、反算、警告、报告）测试；e2e 在浏览器里完成上传、
  子格网显示、预览和反算警告。

**有意的差异**：`test_hgrid_tiled*.tif` 北边外 10⁻⁶ 格网间距的点（纬度 90.000001°），PROJ 反算仍返回结果；
ctrlnet 在正 / 反算都拒绝 |纬度| > 90° 的输入（PROJ 正算同样拒绝）。

## 限制

* 只判断点是否在格网范围内，不判断转换的 EPSG 适用区域。例如 ntf_r93 的格网范围框覆盖法兰克福，
  德国的点会得到（无意义的）改正值。
* 只支持水平偏移格网；不支持 NADCON（.las/.los）、NADCON5、OSTN15 一类的位移+高程或 3D 格网，
  也不支持速度格网（`deformation`）和垂直格网（垂直方向见 geoid 部分）。
* 忽略 NTv2 节点的精度值，不传播格网自身的不确定度。NTv2 只支持 `GS_TYPE=SECONDS`。
* 存入工程的格网按 float32 节点值保存，和 PROJ 的计算精度一致；不保存原文件（只记 SHA-256）。
