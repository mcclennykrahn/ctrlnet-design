# Field observation import and result export

Module `ctrlnet.fieldio`; CLI `ctrlnet import` and `ctrlnet adjust --measured --format ...`;
web `POST /api/observations/import` and `GET /api/adjust/measured?format=...`; dashboard panel
**实测平差 · 粗差探测 → 导入外业观测**.

## Import

```bash
ctrlnet import field.csv --project proj.sqlite [--scenario base] [--mode merge|replace]
ctrlnet import day1.gsi  --project proj.sqlite --a-mm 2 --b-ppm 2 --sigma 1
```

* **merge** (default): each imported observation is matched to the scenario by `id`, then by kind
  + endpoints (distances in either direction); its value (and any prior given in the file) is
  written; unmatched observations are appended. **replace**: the file becomes the scenario's
  observation list. Either way the scenario gets a new version (draft scenarios only).
* All stations must already exist in the project; unknown names are listed and nothing is written.

### Generic CSV

Header row required; comma, semicolon or tab separated; `#` comment lines ignored.

| column | aliases | meaning |
|---|---|---|
| `type` | `kind` | `distance`, `angle`, `direction`, `azimuth` |
| `id` | `name` | optional observation id |
| `from` | `station`, `at`, `occupied` | instrument station (angle: the vertex) |
| `to` | `target`, `foresight`, `sighted` | target (angle: foresight) |
| `backsight` | `rear`, `bs` | angle backsight |
| `value` | | observed value |
| `unit` | | distances `m` (default), `ft`, `usft`, `mm`; angles `dms` (default), `deg`, `gon`, `rad` |
| `sigma` | `sigma_arcsec` | angular prior σ (″) |
| `a_mm`, `b_ppm` | `sigma_mm` | distance prior a + b·ppm |
| `zenith` | `zen`, `za`, `vz`, `zenith_deg` | raw distance: zenith angle (unit `zenith_unit`, default `dms`); implies `distance_type=slope` |
| `hi`, `ht` | `ih`/`instrument_height`, `th`/`hr`/`target_height`/`prism_height` | instrument / target height above the mark (m) |
| `distance_type` | `dist_type` | `slope` (`s`, `sd`) or `horizontal` (`h`, `hd`) |

The raw-terrain columns are only used when the import asks for grid reduction (`--reduce`, panel
“归算至投影面”, API `reduce`): see [grid_reduction.md](grid_reduction.md).  Without it the value is used as a
plane distance as before and the import summary warns that zenith/slope data were not reduced.

DMS accepts `38 48 50.7`, `38-48-50.7`, `38°48'50.7"` and packed `38.48507` (ddd.mmss).
Angle value = azimuth(station→foresight) − azimuth(station→backsight).

### JSON

`[{...}]` or `{"observations": [...]}` in the project observation format (`kind`, `from`/`to`,
`station`/`target`, `backsight`/`foresight`, `value_m`, `value_deg`/`value_rad`, priors).

### Leica GSI-8 / GSI-16 (subset)

* Setup: a block with word 11 (station name) and words 84/85 (station E/N), no word 21.
* Pointing: a block with 11 (target), 21 (Hz), optionally 22 (zenith), 32 (horizontal distance) or
  31 (slope distance, reduced by sin(zenith)).
* Face-II pointings (zenith > 180°) are reduced to face I; repeated pointings to one target in a setup
  are averaged (circular mean for Hz).
* Output: `direction` observations (the adjustment solves one orientation unknown per station
  name, so re-occupying a station with a new zero shares one orientation — import such setups into
  separate scenarios or use angles) and `distance` observations.
* Units from the word-info unit digit: distances 0 / 6 / 8 = m (1 / 0.1 / 0.01 mm), 1 / 7 = int. ft
  (1/1000, 1/10000); angles 2 = gon, 3 = decimal degrees, 4 = DDDMMSSs, 5 = mil.
* With grid reduction requested (`--reduce` / panel / API `reduce`), slope distances (31) are kept raw
  with their mean zenith (22), instrument height (word 88 of the setup block) and reflector height
  (87) as `distance_type=slope`, then reduced by `ctrlnet.reduction` (refraction, heights, ellipsoid,
  line scale factor); otherwise they are levelled by sin(zenith) as above.
* Not handled: codes/attributes (41–49), atmospheric ppm (word 51),
  reflector constants, levelling records. Verify against your instrument's export settings: the
  parser was tested on GSI generated from the Leica word layout, not on files from a real instrument.

### Levelling and 3-D GNSS rows

Projects also hold levelling and 3-D GNSS baseline networks (CSV `type` / JSON `kind`):

| kind (aliases) | value columns | precision columns |
|---|---|---|
| `leveling` (levelling, height_difference) | `value` (dh, m) = H(to) − H(from) | `sigma_mm` (or `a_mm`), or `length_km` + `sigma_per_km_mm`, or `n_stations` + `sigma_per_station_mm` |
| `gnss3d` (gnss_3d, baseline3d, gnss_baseline_3d) | `dx`, `dy`, `dz` (ECEF, m) | `sxx,sxy,sxz,syy,syz,szz` (m², full 3×3 upper triangle) or `sigma_x_mm, sigma_y_mm, sigma_z_mm` (diagonal) |

JSON accepts `dh`/`value_m` and `dX`/`dY`/`dZ` with `cov` (6 upper-triangle elements or 3×3, m²).
Merge import updates these rows by `id` or endpoints like planar ones.


## New project from generic files

```bash
ctrlnet new site.sqlite --points points.csv --observations obs.csv --crs EPSG:4547
ctrlnet new ghilani.sqlite --points pts.csv --observations obs.csv --unit usft --crs LOCAL
```

Points CSV (comma, semicolon or tab; `#` comments):

| column (aliases) | meaning |
|---|---|
| `name` (point, pt, id, station, 点号, 点名) | free text, ≤ 64 characters, unique |
| `E`, `N` (east/easting/东坐标, north/northing/北坐标) | planar coordinates in `--unit` |
| `x`, `y` | used only when E/N are absent: `--xy survey` (default, x = north) or `--xy math` (x = east) |
| `H` (z, elev, elevation, height, 高程) | optional elevation, same unit |
| `fixed` (control, known, 固定, 已知) | 1/0, true/false, yes/no, 是/否; blank = free |
| `sigma_E_mm`, `sigma_N_mm` (or `sigma_E`, `sigma_N` in `--unit`) | weighted-datum prior on a free point |

| `fixed_h` (高程固定) | levelling datum: a hard-fixed height. At least one is required for `datum=fixed` (the default when no `sigma_h_mm` is present) |
| `sigma_h_mm` (加权高程) | prior σ of a weighted height (metres if you use `sigma_h` / `sigma_H`). Auto datum becomes weighted when any such column is present; fixed points stay fixed. Explicit `--leveling-datum free` (inner constraint ΣδH = 0) or `quasi` (named stable points) is also supported |
| `ecef_x`, `ecef_y`, `ecef_z` (X, Y, Z) | ECEF metres (GNSS points; never scaled by `--unit`) |
| `lat`, `lon`, `h_ell` | geodetic degrees / ellipsoidal height (alternative to ECEF) |
| `fixed_3d` | 3-D GNSS datum: fixed ECEF |

A point may omit E/N when it has ECEF or lat/lon: with a supported transverse-Mercator CRS
(every CRS `ctrlnet.tmcrs.tm_params` accepts: WGS84 UTM, CGCS2000 / Xian 1980 / Beijing 1954 3° and 6° Gauss–Krüger, MGA / ED50 / ETRS89 / DHDN / NAD27 / NAD83, and a custom `TM:` local system) E/N are projected; with `LOCAL`/no CRS and *no* point
carrying E/N, a local ENU plane tangent at the points' mean is used. The method is recorded in the
project metadata (`planar_from_geodetic`). Mixing given E/N with geodetic-only points under `LOCAL`
is refused (two frames). E/N of levelling / GNSS points are used for the map and exports only.

JSON points: `[{"name": ..., "E": ..., "N": ..., "fixed": ...}]` or `{"points": [...]}`.
Observations use any import format above; rows without `value` are kept as design-only
observations (design precision works, `--measured` reports which values are missing).
The CRS string is stored as given (EPSG codes upper-cased) and used only to derive E/N for
geodetic-only points (above); zone-prefixed eastings (e.g. 38 500 000) are fine. The command prints warnings for
no datum (no fixed or weighted points), free points without observations, and missing values.
The project stores no DEM. The dashboard then shows the network on a plain planar view: no
hillshade/contours, terrain controls disabled, profile/visibility/terrain endpoints answer 409,
the scan-registration demo answers 404 (it exists only beside the sample project). The bundled
sample DEM is used only by projects whose `metadata.terrain.dem.path` names it.

Check: Ghilani & Wolf Example 16.2 built this way (letter point names, US survey feet, `LOCAL`)
gives the same numbers as `tests/test_textbook_ghilani.py`: reference variance 2.1959 with 13 dof,
w-test removes QTR, final 0.1243 with 12 dof (`tests/test_project_import.py`).

## Export (measured adjustment)

```bash
ctrlnet adjust --project proj.sqlite --measured --format csv      --out points.csv
ctrlnet adjust --project proj.sqlite --measured --format obs-csv  --out observations.csv
ctrlnet adjust --project proj.sqlite --measured --format geojson  --out network.geojson
ctrlnet adjust --project proj.sqlite --measured --format dxf      --out network.dxf
```

* `csv`: `name, fixed, E, N, dE_mm, dN_mm, sigma_E_mm, sigma_N_mm` (a posteriori σ).
* `obs-csv`: `id, kind, label, value (m | deg), unit, sigma, residual (mm | ″), statistic,
  redundancy, status (ok | removed | flagged)`.
* `geojson`: station Points and observation LineStrings (angles as backsight–station–foresight)
  with residual/statistic/status properties. Coordinates are the project's planar E/N, **not WGS84**
  (RFC 7946 expects WGS84); the project CRS is written in a legacy `crs` member when set.
* `dxf`: AutoCAD R12 ASCII (AC1009); layers `CTRL_FIXED`, `CTRL_FREE`, `LABELS`, `OBS_DISTANCE`,
  `OBS_ANGLE`, `OBS_DIRECTION`, `OBS_AZIMUTH`, `OBS_REMOVED`; POINT + TEXT per station, LINE per
  observation leg. Non-ASCII names are written as `\U+XXXX`. Checked with ezdxf 1.x (audit: 0 errors).

### Same-session baseline covariance

`ctrlnet import sessions.json --project p.sqlite --scenario base --session-covariance` (or `POST /api/observations/session-covariance`,
or the measured panel's import with format 「同一时段基线协方差」) attaches full session covariances (3n×3n JSON, or CSV
`session,baseline_a,comp_a,baseline_b,comp_b,value`) to GNSS baselines already in the scenario. These are this software's
own generic formats, not vendor formats; see `docs/gnss_session_covariance.md`. Without it baselines are independent.

### Projects with levelling / 3-D GNSS networks

Each network type is adjusted separately (planar, levelling, 3-D GNSS) with its own χ² test and data
snooping; IGG-III/Huber robust estimation applies to the planar part only. The measured result keeps
the planar result at the top level (when planar observations exist) and lists the others in
`components`; `network_types` names the parts. Design pre-analysis gives σH (levelling), σXYZ/σENU
(GNSS), redundancy numbers and MDB per network type; the dashboard shows max σH / σ3D, draws
levelling (orange dashed) and GNSS baselines (purple) and renders one panel section per network.

* `csv` gains `H, fixed_h, sigma_H_mm, X, Y, Z, fixed_3d, sigma_X_mm, sigma_Y_mm, sigma_Z_mm, sigma_U_mm`
  (planar-only projects keep the 8-column header).
* `obs-csv`: levelling rows (`value` = dh in m, `sigma`/`residual` in mm); GNSS baselines as three
  rows `id.X`, `id.Y`, `id.Z`. The hybrid model's `obs-csv` appends the same `value` / `sigma` (units m | deg, mm | arcsec)
  as `value, value_unit, sigma, sigma_unit`, see `docs/hybrid_adjustment.md`.
* `geojson` / `dxf`: one line per levelling run / baseline (DXF layers `OBS_LEVELING`, `OBS_GNSS3D`).

Checks (`tests/test_store_leveling_gnss.py`, `scripts/test_network_projects_e2e.py`): a project built
from Ghilani & Wolf §17.8 (ECEF points, two fixed stations) reproduces reference variance 0.6135 with
27 dof and the published coordinates/σ; Example 12.1 reproduces the heights to 0.1 mm; a composite
project (Example 16.2 planar + Example 12.1 levelling relabelled onto Q/R/S/T) reproduces both books.

## 平差前闭合差检核（水准环 / 附合路线，GNSS 独立环 / 重复基线）

外业数据进平差之前，先检核每个独立闭合环、已知点之间的附合路线，以及同一测段 / 基线的重复观测。

* **水准**：W = Σdh − (H_终 − H_始)，限差 ±k√L mm（L 为路线长，km，取各测段 `length_km` 之和）。k 取 4 / 12 / 20，对应 二 / 三 / 四等（平原；GB/T 12897-2006、GB/T 12898-2009），也可以直接给 k。往返测不符值的限差也是 k√L，L 取测段长。测段缺 `length_km` 时只列出 W，不做判定。默认路径下，环数超过 20 时另给每千米全中误差 M_W = √([WW/F]/N)，限值为 2 / 6 / 10 mm；环数不足 20 时只作参考（GB/T 12897 / 12898）。选用 `--leveling-standard gb50026-2020` 时按 GB 50026-2020 §4.2.9(2) 计算 M_W，不再要求 N>20，并承认五等 30√L、M_W 限值 15 mm。
* **GNSS 三维**（GB/T 18314-2009 §12.2.5、§12.2.7）：σ = √(a² + (b·d)²)，a、b 为外业接收机的标称精度，d 为实际平均边长。独立环或附合路线（n 条边）要求 W_X、W_Y、W_Z ≤ 3√n·σ，且 W_S ≤ 3√(3n)·σ。重复基线要求长度较差 d_s ≤ 2√2·σ（GB/T 18314-2001 §12.2.2）。a、b 默认 10 mm + 5 ppm（2001 版 C 级上限），请改为所用接收机的标称值。
* **同步环与异步环**（GB/T 18314-2009 §3.2–3.4、附录 F）：基线表可以带 `session`（观测时段）列，CSV、JSON、工程导入都接受，写进工程后保留。同一时段里的基线是同步观测的，m 台接收机只有 m − 1 条基线独立。有 `session` 时：
  * 时段内每个三角形都按同步环检核（四台接收机的时段有 4 个三边环）。三边同步环的限差是附录 F 的 W_X、W_Y、W_Z ≤ √3/5·σ，W_S ≤ 3/5·σ（W_S = √(W_X²+W_Y²+W_Z²)）。边数 n > 3 的同步环按 GB 50026-2020 §3.2.12（与 2007 §3.2.11 系数相同）的一般式 √n/5·σ、√(3n)/5·σ，n = 3 时与附录 F 一致。
  * 每个时段只保留一棵最短基线生成树，其余冗余基线不进异步环，所以异步环只由不同时段的独立基线组成，限差仍是 3√n·σ、3√(3n)·σ。没标 `session` 的基线各自算一个时段。
  * 基线整体没有 `session` 列时，行为和以前完全一样：所有独立环按异步环检核，结果和报告里写明「没有 session 字段，没有做同步环检核」。网页闭合差面板和基线导入处都提示可带 `session` 列，并显示同步 / 异步判定或缺失说明。
  * 若基线有观测起止时间 `start`、`end`（别名 `start_time` / `end_time` / `obs_start` / `obs_end` 等，ISO 或 `YYYY-MM-DD HH:MM[:SS]`）而没有 `session`，导入和检核时会把时间区间重叠的基线归为同一时段（连通块，编号 T1、T2…）。这是本软件的分组规则，不是 GB/T 18314 给出的算法。已有 `session` 标签的基线不改写。可用 `--no-infer-session` 或 `infer_session=false` 关闭。只有起或止时刻之一的基线不参与自动分时段。
  * 异步环限差系数可换成 GB 50026-2020 §3.2.12（与 2007 §3.2.11 系数相同）的 2√n·σ、2√(3n)·σ：`--gnss-rule gb50026`、`/api/closures?gnss_rule=gb50026`，默认 `gb18314`（3√n）。
* **异步环 / 附合路线边数上限与网形指标**（GB/T 18314 表 3、表 2）：
  * 表 3 边数上限（2009 与 2024 数字相同）：B 级 6、C 级 6、D 级 8、E 级 10。2009 §6.1.3 原文是「最简异步观测环或附合路线的边数应不大于表 3」；2024 §6.1.3 原文是「异步环的边数应不大于表 3」，条文未写附合路线，所以 2024 模式下附合路线只列出边数、不按表 3 判定。可用 `--max-async-n` / 网页「边数上限」自定义，自定义值同时用于异步环和附合路线。A 级不在表 3（2024 规定 A 级按 GB/T 28588），不套用这两张表的数字。未指定级别时只统计边数，不判定超限。
  * 表 2 相邻点间平均距离（应不大于）：2009 为 B 50、C 20、D 5、E 3 km（数字转引自公开教学材料对 2009 表 2 的转录，未打开国家标准官方 PDF 原页，允许自定义）；2024 为 B 50、C 15、D 5、E 2 km（公开全文转载；该版修订了 C、E 级平均距离）。`--edition 2009|2024`，默认 2024。`--mean-length-km` 可覆盖。
  * 点位均匀性：相邻点间距离最长不宜超过**该网实际平均点间距**的 2 倍（2009 §6.1.4、2024 §6.2.1）。2024 §6.2.1 另规定最短不宜小于平均点间距的 2/3；2009 没有这条，2009 模式不做该项判定。「不宜」记为提醒，不计入闭合差超限项。
  * 命令行：`--gnss-grade B|C|D|E`、`--edition`、`--max-async-n`、`--mean-length-km`；API 与报告参数同名（`gnss_grade`、`edition`、`max_async_n`、`mean_length_km`）。
* **GNSS 布网条文**（独立基线数、多余度、观测时段数；结果在 `layout`，记为提醒，不计入闭合差超限项）：
  * 独立基线：同一时段 m 台接收机有 m−1 条独立基线（GB/T 18314 §3.10–3.12，多基线解）。软件用每个时段的最短生成树统计，与同步/异步环的划分一致。没有 `session`（也未按时间推断）时，每条基线都按独立计。
  * 必要基线 J必 = n−1、多余基线 J多 = J独 − (n−1)、比值 J独/J必 是教材恒等式，不是 GB/T 18314 的表。GB 50026-2020 §3.2.4(5)（2007 为 §3.2.4(4)，措辞相同）规定独立基线总数不宜少于必要基线的 1.5 倍；默认按 1.5 检核，`--min-indep-ratio 0` 关闭，也可自定义。2020 §3.2.4(4) 另规定闭合环或附合路线边数不宜多于 6 条（不分级），软件尚未按这一款检核（另有按级别的 GB/T 18314 表 3 上限 6/6/8/10）。
  * 「每点至少三条独立基线」不是 GB/T 18314 条文，而是教学可靠性原则（如长安大学《GPS 原理及应用》第 5 章）。默认只列出各点的独立基线数和时段数；只有设置 `--min-indep-per-point`（网页「每点独立基线」）才按「不宜」提醒。度为 0 或 1 的点另作教材注记，不是规范条款。
  * 观测时段数与时段长度：2009 表 5 数字 B/C/D/E 为 3 / 2 / 1.6 / 1.6 个时段、时长 23 h / 4 h / 60 min / 40 min，转引自公开 OCR/教学转录，未打开国家标准官方 PDF 原页，允许 `--min-sessions`、`--min-session-hours` 覆盖。注 3：1.6 表示每站至少 1 个时段，且不少于 60% 的点二次设站（`reoccupy_frac` 默认 0.60）。A 级不在 2009 表 5。2024 表 5 未打开官方原页，`edition=2024` 时不套用 2009 数字，只列统计，除非自行填写下限。
* **水准山区限差**（默认 GB/T 12898-2009 表 9）：附合路线和环线闭合差三等 ±15√L、四等 ±25√L mm（山区 = 高程超过 1000 m 或路线最大高差超过 400 m）。往返测不符值、二等（GB/T 12897 没有山区一栏）、自定义系数 k 不变。`--terrain mountain`、`/api/closures?terrain=mountain`、网页的「地形」下拉框。测段带 `n_stations` 时，环 / 路线整条都有测站数就按测站数判定：±(k/√s)·√n，s 默认每千米 16 站（GB 50026 条文说明 4.2.1），即三等 3.75√n、四等 6.25√n；有测站数的 L 与 n 在 s = 16 时给出同一个限差（15√L ↔ 3.75√n）。`--stations-per-km` 可改 s。
* **可选 GB 50026-2020 表 4.2.1**（产品模式，`--leveling-standard gb50026-2020`、`/api/closures?leveling_standard=gb50026-2020`、网页「水准规范」下拉框；默认 `gb12898`，论文模式不要开）：山地栏已与扫描件及条文说明 4.2.1(4) 核对，三等 4√n、四等 6√n（由 15√L / 25√L 在每千米 16 站时取整：15/√16=3.75≈4，25/√16=6.25≈6）。有测站数时用表列取整值，无测站数时退回条文说明的 ±15√L / ±25√L。表 4.2.1 把「往返较差、附合或环线闭合差」列为同一栏，所以这一选项下往返较差也用山地栏（有站数时 4√n / 6√n，否则 15√L / 25√L）。默认路径仍不采用取整值，以免改变已有结果。导线表 3.3.1、测距作业表 3.3.16、三角高程表 4.3.2 / 4.3.3 已录入 `ctrlnet.gb50026_limits` 并写入核对表，产品模式可选检核见下面两条。
* **导线检核**（GB 50026-2020 表 3.3.1，产品模式可选；论文模式不用）：判定导线长度、边数、方位角闭合差、全长相对闭合差，申报的测角 / 测距精度（输入了才判定）。表值经再次读 PDF 第 32 页（印刷页 18）确认：三等 14 km / 3 km / 1.8″ / 20 mm / 1/150000 / 方位角 3.6√n / ≤1/55000；四等 9 / 1.5 / 2.5 / 18 / 1/80000 / 5√n / 1/35000；一级 4 / 0.5 / 5 / 15 / 1/30000 / 10√n / 1/15000；二级 2.4 / 0.25 / 8 / 15 / 1/14000 / 16√n / 1/10000；三级 1.2 / 0.1 / 12 / 15 / 1/7000 / 24√n / 1/5000，n 为测站数（即实测角个数）。
  * 判定规则：长度 ΣD ≤ 表列长度；结点间导线段（`between_nodes`）按 §3.3.3 取表列长度的 70%；测图最大比例尺 1:1000（`scale_1000`）时只有一、二、三级可放长，且长度不大于表列长度的 2 倍（表注 2；平均边长没有上限，只作提醒）。边数 ≤ 表列长度 ÷ 表列平均边长（§3.3.2）：三等 4、四等 6、一级 8、二级 9、三级 12。方位角闭合差 |f_β| ≤ k√n（k 恰为 2 倍测角中误差）。全长相对闭合差 K = f/ΣD ≤ 1/N 表；ΣD 小于表列长度 1/3 时（§3.3.2）改按绝对闭合差 f ≤ 0.13 m。平均边长只作提醒，条文没有写「不应大于」，本软件按设计上限理解；多条路线汇总的测角中误差估值 m_β = √([f_β²/n]/N) 只作参考，标准没有给样本量门槛，不计入不合格项。
  * 计算：教科书的导线近似计算——左角 β，α_前 = α_后 + β − 180°；f_β 平均分配（每角 −f_β/n）；ΔN = D·cos α，ΔE = D·sin α。附合导线 f_β = α_起 + Σβ − n·180° − α_终，n = 边数 + 1；闭合导线 f_β = Σβ − (n−2)·180°（逆时针，内角）或 − (n+2)·180°（顺时针，左角为外角），取更接近的一个，f 与起始方位角无关所以不需要已知方位角。
  * 输入：工程元数据 `traverses` 数组（网页「导线定义」文本框保存，或 `PUT /api/traverses`，空数组清除），每条给 `name`、`grade`、`kind`（`attached`/`closed`）、`points`；附合另给 `rear`、`front`（已知后视点、前视点，必须是固定点）。角度和边长按点名取自方案的角度、边长观测，站点处后视→前视的顺时针角即左角，反向记录的角度换算为 360°−β，缺哪一条观测就报哪一条。也可以直接给 `angles_deg`、`distances_m`、`start_azimuth_deg`、`end_azimuth_deg`、`start_n`/`start_e`、`end_n`/`end_e`。
  * 使用：命令行 `ctrlnet closures --project 工程.sqlite --traverse-check`，或 `ctrlnet closures --traverses 导线.json`（数值形式，可单独使用）；`/api/closures?traverse_check=true`、`/api/report?traverse_check=true`；网页闭合差面板的「导线检核」复选框；报告 §13 复现命令带 `--traverse-check`。
  * 同时加了 GB 50026-2020 §3.2.4(4)「闭合环或附合路线的边数不宜多于 6 条」提醒（PDF 第 24 页，印刷页 10）：`--gnss-ring-sides gb50026-2020`、`ring_sides=gb50026-2020`、网页「GNSS 边数 ≤ 6 提醒」；默认关闭，只对异步环和附合路线检查（同步环是同一时段内的观测），是「不宜」，只作提醒，不计入超限项。
  * 验证（`tests/test_traverse.py`，手算几何）：共线附合导线第 2 个角 +10″，f_β = 10″，一级限差 10√4 = 20″ 合格、三等 3.6×2 = 7.2″ 超限；平均分配后 f_N = −100·5″·4.848e-6 = −2.424 mm；末边 +0.03 m，K = 1/10001；闭合正方形（三级，边长 120 m）一条边 +0.10 m，K = 1/4801 超限，+0.09 m 为 1/5334 合格；边长 60 m 的短导线 f = 0.10 m 按绝对闭合差 0.13 m 合格。没有使用教科书的带数据算例。
* **环的选取**：独立环取观测图的最短独立环组（Horton 候选环加 GF(2) 消元，按边长加权），环数 = 边数 − 点数 + 连通分量数。附合路线在每个连通部分里，从第一个已知点出发，取到其它每个已知点的最短路线，共 K − 1 条。同一对点的重复观测单独比较，进图时只保留一条。
* **用法**：
  * 命令行：`ctrlnet closures 网.json`（或 点.csv 观测.csv `--type leveling|gnss3d`），或 `ctrlnet closures --project 工程.sqlite --scenario base`。参数 `--grade 2|3|4|k`、`--leveling-standard gb12898|gb50026-2020`、`--gnss-a 5 --gnss-b 1`、`--gnss-grade B|C|D|E`、`--edition 2009|2024`、`--format md|json`；加 `--strict` 时，有超限项则退出码为 1。
  * API：`/api/closures?scenario=&grade=&leveling_standard=&gnss_a=&gnss_b=&gnss_grade=&edition=&format=json|md`。
  * 网页：实测面板里的「闭合差检核」，每个环 / 路线 / 重复观测各占一行，超限项标红，可下载 Markdown。
  * 同步环 / 异步环与山区限差的开关同样在报告里生效：`python -m ctrlnet.report … --gnss-rule gb50026 --terrain mountain --leveling-standard gb50026-2020`，`/api/report?…&gnss_rule=&terrain=&leveling_standard=`；网页报告下载链接沿用闭合差面板里的选择，非默认值写入 §13 复现命令。
  * 报告：Markdown / HTML / PDF 报告 §12 的最后一节「12.n 闭合差检核（平差前）」，内容与上面的表相同；只在方案含水准或三维 GNSS 观测时出现。`python -m ctrlnet.report … --closure-grade 2 --gnss-a 5 --gnss-b 1`；`/api/report?…&closure_grade=&gnss_a=&gnss_b=`；网页的报告下载链接沿用闭合差面板里的等级和 a、b。非默认值会写入 §13 的复现命令。闭合差无法计算时，该节写明原因，报告其余部分照常生成。
* **测距与电磁波测距三角高程检核**（GB 50026-2020 表 3.3.16、4.3.2、4.3.3、§3.3.17(4)，产品模式可选，默认关闭；论文模式不用）：数值经重新读 PDF 第 36、52、53 页（印刷页 22、38、39）确认，并与 2007 表 3.3.18、4.3.2、4.3.3 文本层逐格对照。
  * 测距：三等 5 mm 级仪器往 3 / 返 3 测回、一测回读数较差 ≤5 mm、单程各测回较差 ≤7 mm；10 mm 级 4 / 4、≤10、≤15；四等 5 mm 级 2 / 2、10 mm 级 3 / 3，限差同；一级 10 mm 级 2 测回、二三级 1 测回（均无返测），≤10、≤15；三、四等往返测距较差 ≤2(a+b·D)（a mm、b mm/km 为仪器标称值，D km，§3.3.14）。每边测回数只作提示，不计入不合格；没有返测又给了 `different_periods` 时，报告记下「以不同时段测量代替往返」（表注 2）。2007 表 3.3.18 写的是「总测回数」（6 / 8 / 4 / 6 / 2 / 1），即 2020 的往 + 返之和，限差一致；一测回的定义不同（2007：照准一次读数 2–4 次，2020：盘左、盘右各测 1 次）。
  * 三角高程：四等每千米高差全中误差 10 mm、五等 15 mm，边长 ≤1 km，对向观测；对向观测高差较差 |h往 + h返| ≤ 40√D（四等）/ 60√D（五等）mm；附合或环形闭合差 ≤ 20√ΣD / 30√ΣD mm；每千米高差全中误差 M_W = √([WW/ΣD]/N) 不大于 10 / 15 mm，N 为附合路线和闭合环个数；路线长度不超过相应等级水准路线限值（四等 16 km；五等没有限值，不判定）；起讫点精度等级（四等应起讫于不低于三等水准点，五等不低于四等）软件无从判断，只在结果里提示。垂直角（表 4.3.3）：指标差较差、测回较差四等 ≤7″、五等 ≤10″，给出实测值才判定，测回数（四等 3、五等 2）只作提示。只有单向高差的边按「观测方式」不合格。输入的高差应已按 §4.3.4(1) 改正地球曲率和折光差。`for_distance_reduction` 对应 §3.3.17(4)：这些高差用于修正测距边时，对向较差与垂直角限差按五等值的 2 倍（120√D、20″）判定。
  * 输入：工程元数据 `edm_checks`（对象，含 `ranging` 数组和 / 或 `trig_height` 对象；网页「测距 / 三角高程定义」文本框保存，或 `PUT /api/edm-checks`，空对象清除）。测距边：`name`、`grade`、`instrument_mm`（5 或 10）、`a_mm`、`b_mm_per_km`、`forward_sets` / `back_sets`（每测回的读数数组 m，或该测回的平均值），也可只给 `forward_m` / `back_m`。三角高程：`grade`、`known`（{点名: 高程 m}）、`sides`（`from`、`to`、`d_km` 或 `d_m`、`dh_forward_m`、`dh_back_m`，可选 `vertical`: `sets`、`index_spread_arcsec`、`set_spread_arcsec`）。
  * 使用：命令行 `ctrlnet closures --project 工程.sqlite --edm-check`，或 `ctrlnet closures --edm-specs 定义.json`（可单独使用）；`/api/closures?edm_check=true`、`/api/report?edm_check=true`；网页闭合差面板的「测距 / 三角高程检核」复选框；报告复现命令带 `--edm-check`。
  * 验证（`tests/test_edm.py`，手算）：三等 10 mm 级、a = 2、b = 2，往测 4 测回读数较差最大 7.0 mm、测回较差 2.5 mm，往测平均 1000.004375 m、返测平均 1000.002000 m，往返较差 2.375 mm，D = 1.0000031875 km，限差 2(2 + 2D) = 8.00001275 mm；四等三角高程附合路线 A→B（0.8 km，h往 +1.2005、h返 −1.2015，对向较差 1.0 mm）、B→C（0.6 km，−0.8500 / +0.8520，2.0 mm），A、C 已知 100.0000 / 100.3400，W = +10 mm、ΣD = 1.4 km、限差 20√1.4 = 23.66 mm、M_W = √(100/1.4) = 8.45 mm，C 改为 100.3200 时 W = +30 mm 与 M_W = 25.35 mm 超限。没有使用教科书的带数据算例。
* **自动配对取数与 §4.4.5 卫星定位高程检验**（产品模式可选，默认关闭；论文模式不用）：
  * 开关：`ctrlnet closures --project 工程.sqlite --auto-pair`（与 `--traverse-check` / `--edm-check` 配合；`ctrlnet report` 同名参数）、`/api/closures?auto_pair=true`、`/api/report?auto_pair=true`、网页闭合差面板的「自动配对取数（从已有观测）」复选框；报告复现命令带 `--auto-pair`。设置写在工程元数据 `edm_checks.auto`：`traverse_grade`（导线等级）、`ranging`{`grade`、`instrument_mm`、`a_mm`、`b_mm_per_km`}、`trig`{`grade`、`refraction_k`（默认 0.13）、`for_distance_reduction`}。没写等级的那一类不配对，并在结果的 `pairing` 里说明。
  * 配对规则（结果 `pairing.rules` 与报告「自动配对说明」逐条列出，每个配上的项带观测行 id，`source` 字段）：① 测距：同一对点上的平距 / 斜距观测（不含带天顶距的行），A→B 记为往、B→A 记为返，同方向多条为多个测回，用未归算的原始距离（有归算元数据时取 `raw_value_m`）；一对点上距离类型不一致或只有单向观测（三、四等要求往返）列为无法配对；a、b 缺省取观测行先验（可能不同于仪器标称，会标出）。② 三角高程：带天顶距、仪器高、觇标高的距离观测，同一对点的往 / 返配成对向观测；单向高差 = 精确球面三角形含折光 k 算出的轴线高差再换算到点位（Δh = Δh轴线 − 觇标高 + 仪器高）；缺仪器高 / 觇标高、单向观测（仍放入网中，按「观测方式」不合格）、归算失败都列出；已知高程取固定且有高程的点；同方向多条的天顶距极差作测回较差。③ 导线：每个测站只有一个角度观测、相邻站间有观测距离，沿互为邻点的链识别；成环为闭合导线（≥ 3 点），链两端站均为固定点且后视 / 前视点为固定点（不在链内）为附合导线；一个测站有多个角度、分岔、端点不是固定点等一律列为无法配对。④ 手填优先：手填导线含同一测站、手填测距（`pair` 或 `name` 同一对点）、手填 `trig_height.sides` 同一对点，对应的自动项让位，并列在 `overridden`。
  * 做不到的（如实列出，不假装）：读数级的一测回读数较差、指标差较差无法从观测行判断，只在手填 `forward_sets` / `vertical` 时判定；水准与三角高程观测行没有区别，三角高程只认带天顶距的距离行；§4.4.5 没有工程数据来源，只能手填。
  * **卫星定位高程检验**（GB 50026-2020 §4.4.5，PDF 第 54 页、印刷页 40，已读图核对）：手填 `gnss_height`：`n_height_points`（全部高程点数，可省）、`checks`[{`from`、`to`、`d_km`、`dh_gnss_m`、`dh_ref_m`}]；每条检查路线高差较差 Δh = (dh_gnss − dh_ref) 不超过 30√D mm；检测点数（`checks` 里不同点名）不少于 max(3, ⌈全部高程点数 × 5%⌉)。2007 版 §4.4.5 的比例是 10%。
  * 验证（`tests/test_edm_pair.py`，手算）：测距 A→B 1000.0040 / 1000.0060、B→A 1000.0015，往测回较差 2.0 mm、往返较差 3.5 mm、D = 1.00000325 km、限差 8.000013 mm；三角高程取真值 +1.200 / −1.200 m 反解天顶距并凑整到 1″，自动配对结果落在真值 2.5 mm 内，附合路线 W < 4 mm，另用教科书公式独立算期望值；导线用共线附合和 120 m 正方形闭合例；§4.4.5 取 D = 4 km 限差 60 mm，45 mm 合格、−70 mm 超限，检测点数 40→3、61→4、81→5。
* **验证**（`tests/test_gb50026_limits.py`）：表 3.3.1 / 3.3.16 / 4.2.1 / 4.3.2 / 4.3.3 / §4.4.5 已核对数值与对照表 25 项（18 项与软件一致、3 项不一致、2 项为取整、2 项默认路径未收录）。默认路径 W=31 mm、n=64 的三等环按 3.75√n=30 mm 超限；`--leveling-standard gb50026-2020` 按 4√n=32 mm 合格。同一测段往返较差 14 mm：默认山区仍按 12√L 超限，2020 选项按 4√16=16 mm 合格。grade=5 在默认路径仍是自定义 k=5，2020 选项为五等 30√L。M_W 在 2020 选项下 1 个环也适用，并且按公式 4.2.9-2 的 N 把附合路线和闭合环一起算入（默认 GB/T 12898 路径仍只用环）。命令行、接口和报告复现命令都带得上该选项。
* **验证**（`tests/test_closures_sessions.py`，手算闭合形式）：σ = 5 mm（a = 5，b = 0），同步三边环限差 1.7321 / 3.0000 mm；异步 6 边环 3√6σ = 36.742 mm、3√18σ = 63.640 mm（GB 50026 的 2√6σ = 24.495 mm）。四台接收机时段 AB 的 dX 加 1.5 mm：含 AB 的两个三角形 W_X = 1.5 mm，合格；加 2.0 mm：这两个超限，W_S = 2.0 mm 低于 3.0 mm，说明分量限差先超限。10 条基线 6 点的网：同步环 5 个（K4 时段 4 个、三点时段 1 个）、异步环 1 个，冗余基线 AC、AD、BD、DF；同一批数据去掉 session 后是 5 个异步环。山区：L = 4 km、W = +28 mm 的环，三等平原限差 24 mm 超限，山区 15√4 = 30 mm 合格；每段 20 站时限差 3.75√80 = 33.541 mm，接受 W = 32 mm，而 ±15√L = 30 mm 会判超限。
* **验证**（`tests/test_closures_layout.py`）：无时段时 5 条基线、4 点，J独=5、J必=3、J多=2。三时段×三接收机、4 点：J独=6、J必=3、J多=3，D 级 2009 表 5 的 1.6 + 60% 二次设站合格；把每点下限设为 3 时，只有 2 条独立基线的点记提醒。树状网比值 1.0 < 1.5，按 GB 50026 记提醒且 `n_failed` 仍为 0。五站点中只有两点二次设站时，2009 的 D 级不合格，2024 不套用表 5，除非自定义 `min_sessions`。
* **验证**（`tests/test_closures_shape.py`）：7 边异步环在 B/C 级超限（上限 6）、在 D/E 级合格（8 / 10）；6 边在 B 级合格（应不大于，含等于）。7 边附合路线在 2009 的 B 级超限，在 2024 只列出边数不判定；自定义上限 5 则两种版本都超限。C 级平均边长 17 km：2009 上限 20 km 合格，2024 上限 15 km 超限。边长 3、2、1 km 的网，2024 最短边短于平均的 2/3，记提醒；2009 不做该项。10、1、1 km 三边的网最长 10 km 超过平均 4 km 的 2 倍。三条时间重叠的基线自动分成时段 T1，形成 1 个同步环；关闭推断后仍是 1 个异步环。
* **验证**（`tests/test_closures.py`）：
  * Ghilani 例 12.1 的三个环 W = −12 / −6 / +10 mm，与按书中 dh 手算一致。
  * Ghilani §17.8：6 个独立环、1 条 A→B 附合路线、2 对重复基线，W 与手算一致。
  * 两例都满足 W = Σ符号·v（v 为最小二乘残差），这是与平差模块的独立对照。
  * 人为加入粗差后，超限的正好是经过该观测的环。

## 外业观测计划 / 极坐标放样表（网格坐标 → 全站仪读数）

给定测站、后视和目标点，按网格坐标反算全站仪应读的值。这一步是 `ctrlnet.reduction` 归算的逆过程，表里的读数再拿去归算，能回到原来的网格值：

* **水平角**：自后视方向顺时针，β = (T_目标 − δ_目标) − (T_后视 − δ_后视)。T 为网格（弦）方位角，δ 为弧弦改正。
* **距离**：
  * 测地线长 s = 网格距离 / 线尺度比 K。
  * 零高程弦长 c₀ = 2R·sin(s/2R)。
  * 平距（两轴平均高程处）D = c₀(1 + h̄/R)。
  * 斜距 S = √(c₀²(1 + h₁/R)(1 + h₂/R) + Δh²)，其中 h₁ = H_站 + hi，h₂ = H_目标 + ht。
* **天顶距**：cos Z_g = ((R+h₂)² − (R+h₁)² − S²) / (2(R+h₁)S)，读数 Z = Z_g − k·S/(2R)，k 为折光系数。
* **高程**：取法与归算相同。椭球面用 h_ell 或 H + ζ，海平面用 H。`surface=auto` 时，有大地高或高程异常就用椭球面，否则用海平面。网页 / API 在工程点没有高程时用 DEM 高程，并在表上注明，放样前请用实测高程复核。缺高程时只给方位、水平角和网格 / 椭球距离。CRS 不是受支持的横轴墨卡托投影时，按平面计算（K = 1，δ = 0），也会在表上注明。
* **两种模式**：
  * 不指定测站：按方案里的平面观测（距离、角度、方向）为每个设站点生成观测计划。后视优先取已知点，没有已知点时取目标中按名称排序的第一个。
  * 指定测站：生成放样表，默认列出其它全部点，也可以只列给定的点。
* **用法**：
  * 命令行：`ctrlnet plan --project 工程.sqlite [--station K1 --backsight K2 --targets K3,K4] --hi 1.52 --ht 1.75 [--k 0.13 --surface auto|ellipsoid|sealevel --geoid-n] --format md|csv|json`。
  * API：`/api/plan?scenario=&station=&backsight=&targets=&hi=&ht=&k=&surface=&geoid_n=&format=json|csv|md`。
  * 网页：实测面板里的「外业观测计划 / 极坐标放样表」。CSV 带 BOM，可以直接用 Excel 打开。
* **验证**（`tests/test_fieldplan.py`）：
  * 用 `tests/test_reduction.py` 的严密 ECEF 正算（真值经纬度、椭球法线天顶距、折光、测地方位角）作独立对照，9–16 km 的 11 条边：斜距差 < 0.01 mm，天顶距差 < 0.005″，水平角差 < 1e-4″。
  * 把表里的斜距 + 天顶距、平距和水平角交给 `reduce_observations` 归算，回到网格距离（1e-6 m）和网格角（1e-9°）。
  * 演示工程里存储的每个角度观测，都等于表中网格方位之差（1e-6″）；野外读数与它正好相差 −Δδ。

## 无观测 / 观测不足的工程

只有点、还没有观测（或观测不足、基准缺失导致设计矩阵秩亏）的工程也能正常打开网页面板：
- 地图和点位照常显示，统计栏显示“mp 无法计算”。
- 方案摘要里的提示框说明原因：没有观测时提示“方案还没有观测”；观测不足时显示秩亏诊断（哪些点、缺哪类基准）。
- 设计报告接口（`/api/report`、`/api/report.md`、`/api/report.docx`）返回 409 并附说明，不再返回 500。
- 通过面板导入观测后刷新页面，提示消失，精度正常显示。

## 误差椭圆（点位与相对，标准与 95 %）

平面实测平差结果中的 `ellipses`（`ctrlnet.ellipses`）：

* 点位椭圆：Su、Sv 取 (E, N) 2×2 验后协方差块的特征值开方，t 为长轴方位角（自北顺时针，0–180°）。
  每点同时给出 `cov_EN_mm2`、标准椭圆和 95 % 椭圆。
* 置信系数：用验后 σ̂0（多余观测 > 0）时 c = √(2F(α; 2, dof))（Ghilani & Wolf 式 19.22；
  F(α; 2, ν) = ν/2·(α^(−2/ν) − 1) 为精确式）；没有多余观测时 c = √χ²(α; 2) = 2.448。
* 相对椭圆：每对由参与平差的观测直接相连的点（距离、方向、方位、角度的两条边）各一个，
  协方差 C_ii + C_jj − C_ij − C_ji；同时给出 95 % 长半轴折合的 ppm。`planar_ellipses(..., tolerance=(c_mm, ppm))`
  可按“95 % 长半轴 ≤ c + ppm·D”检查（例如 ALTA/NSPS 20 mm + 50 ppm）。

导出（`ctrlnet adjust --measured --format …`，或 `GET /api/adjust/measured?format=…`）：

* `csv`：点表增加 `cov_EN_mm2`、`ellipse_a_mm`、`ellipse_b_mm`、`ellipse_t_deg`、`ellipse95_a_mm`、`ellipse95_b_mm`。
* `ellipse-csv`：点位与相对椭圆表（含距离、95 % 半轴、ppm）。
* `geojson`：每点两个 Polygon（`kind=error_ellipse`，`level=standard|95`），**真实大小**（72 个顶点）；
  相对椭圆在 `ctrlnet.relative_ellipses` 中列出。
* `dxf`（R12）：图层 `ELLIPSE_STD`、`ELLIPSE_95` 和 `ELLIPSE_REL95`（相对椭圆画在边的中点），均为闭合 POLYLINE
  （R12 没有 ELLIPSE 实体）。放大倍数取 10 的整数次幂，使最大 95 % 长半轴约为网范围的 1–10 %，倍数写在图上的注记里。

**验证**（`tests/test_ellipses.py`，数据见 `data/reference/ghilani_section_14_5_ellipses.json`）：
Ghilani & Wolf §14.5 测边四边形（单位 ft，dof = 1）用 ctrlnet 平差，得到：

| 量 | ctrlnet | 公布值 |
|---|---|---|
| S0 | 0.135905 | 0.135905 |
| Wisconsin t / Su / Sv | 150.8785°（150°52.7′）/ 0.2462 / 0.1010 | 150°53′ / 0.25 / 0.10 |
| Campus t / Su / Sv | 7.6215°（7°37.3′）/ 0.2726 / 0.0981 | 7°37′ / 0.27 / 0.10 |
| Wisconsin 95 %（c = √(2·199.5) = 19.975） | Su 4.918、Sv 2.017 | 4.99、2.00（书中用四舍五入后的 Su 0.25 计算） |

* Wisconsin 协方差块的特征值与 §19.7 的 0.55222 / 3.28129 一致到 10⁻⁵。§19.4 交会点 u：t 37°52′、Su 0.036、Sv 0.008 一致。
* F 值与表 19.2（dof 1–60）一致到 0.006。
* DXF 用 ezdxf（仅在验证环境中安装）读入，0 个审计错误。

**限制**：椭圆只在平面实测平差结果中给出；水准 / GNSS 分量与联合平差的导出暂不含椭圆
（联合平差结果本身已有点位椭圆）。三维误差椭球未实现。


### GNSS 与联合平差的椭圆、高程中误差与三维椭球；相对精度限差

* **3-D GNSS**（`network_type=gnss3d`）：每个待定点的验后 ECEF 协方差旋转到该点的本地 ENU（`C_ENU = R C_XYZ Rᵀ`），
  水平椭圆取 (E, N) 块，另给 σU 及其 95 % 区间（c₁ = √F(α; 1, dof)），以及 3×3 块特征值开方得到的三维标准
  椭球半轴和 95 % 椭球半轴（c₃ = √(3F(α; 3, dof))）。相对椭圆：每条参与平差的基线一个，端点坐标差的 ECEF
  协方差在起点处旋转到 ENU，距离取水平距离。
* **联合平差**（`network_type=hybrid`）：参数本身是网格 E/N 和椭球高 h，直接取 (E, N, h) 3×3 块；方向是网格坐标轴
  （与 ENU 差一个子午线收敛角），竖向为椭球高 h。相对椭圆：每个参与平差观测的相邻端点对。
* 置信系数按维数取 k = 1 / 2 / 3：验后 √(k·F(α; k, dof))，验前 √χ²(α; k)。95 % 时验前为 1.96 / 2.448 / 2.796，
  对应 Ghilani & Wolf 表 19.4 的 1.96 / 2.45 / 2.80。
* 导出：`ellipse-csv` 增加 `network`、`sigma_U_mm`、`U95_mm`、`axes3d_mm`、`axes3d95_mm`（分号分隔）、
  `allowable_mm`、`passed` 等列；`geojson` / `dxf` 给出 GNSS 和联合平差的椭圆，平面 + GNSS 的组合工程会合并输出；
  联合平差的点表 `csv` 增加椭圆列和 `sigma_h_mm`、`h95_mm`。
* **相对精度限差**：`ctrlnet adjust --measured --tolerance 20mm+50ppm`，或
  `GET /api/adjust/measured?tolerance=20mm%2B50ppm`（URL 里的 `+` 要写成 `%2B`；也接受 `0.02m+50ppm`、`20+50`）。
  每个相对椭圆检查“95 % 长半轴 ≤ c + ppm·D”，结果写进 `allowable_mm` / `passed` 和 `ellipses.tolerance.failed`，
  Markdown 报告末尾加“相对精度限差检核”一节。检核在平差结果之后进行，不改缓存。

**验证**（`tests/test_ellipses_3d.py`）：§17.8 GPS 网书中只公布 Sx/Sy/Sz，没有 ENU 椭圆，因此用以下方法检验：

* 书中 Sx/Sy/Sz 由已有测试复现。
* 4 个待定点的 σE² + σN² + σU² 与 Sx² + Sy² + Sz² 一致（相对 1e-12）；三维椭球半轴平方和也等于这个值。
* 旋转所用纬度、经度与 PROJ 9.8.1（EPSG:4978→4979）相差 ≤ 1.6e-13°。
* 同一网在 UTM 16 网格上做联合平差：σU 相同，三维轴相差 < 0.001 mm；水平半轴之比 1.000085–1.000215，
  即网格比例 k × R/(R+h)；t 之差 −1.957° ~ −2.100°，与 PROJ 子午线收敛角相差 ≤ 1e-4°。

### 网页地图上的误差椭圆与限差

实测平差面板运行后，平面、GNSS、联合平差结果的误差椭圆会画在地图上：

* 点位椭圆画在点上，相对椭圆画在边的中点。
* 可以切换 95 % / 标准（1σ）、开关相对椭圆、选择放大倍数（自动 = 10 的整数次幂，使最大 95 % 长半轴约为网范围的 1–10 %）。
* 面板的「相对限差」框（如 `20mm+50ppm`）会传给 `?tolerance=`；结果区列出检核条数和超限边，超限的相对椭圆画成红色，通过的画成绿色。
* 「椭圆 CSV」下载链接带同样的限差。

浏览器测试 `scripts/test_network_projects_e2e.py` 的 `check_ellipses` 在平面、GNSS、平面 + 水准、联合四类工程上检查：
* 画出的椭圆数量与 API 一致；
* 画出的长半轴 = a95（或 a）× 放大倍数；
* 1σ/95 %、放大倍数、相对椭圆开关都生效；
* 限差取最大相对 a95 的一半时报超限、取 20 mm + 50 ppm 时全部通过。

### 报告中的误差椭圆节

HTML / Markdown / PDF 报告的第 12 章（实测平差）最后一节是「误差椭圆与相对精度」（`ctrlnet.ellipse_report`），平面、GNSS、联合平差都有：

* 每个网各列一张点位椭圆表：Su/Sv、t、95 % 半轴；GNSS 和联合平差另有 σU/U95 和三维 95 % 椭球轴。
* 相对椭圆表：边、距离、95 % 半轴、t、ppm。
* 网图为 SVG，嵌在 HTML 和 PDF 里：画出点、连线、95 % 点位椭圆和相对椭圆（画在边的中点）。放大倍数取 10 的整数次幂，使最大 95 % 半轴约为网范围的 2–20 %，倍数写在图上和图注里；另有坐标比例尺。
* 给了限差时，相对椭圆表增加「允许 mm / 结论」两列，表下写结论，图上的相对椭圆按通过（绿）/ 超限（红）着色。限差的给法：
  * 命令行：`python -m ctrlnet.report --measured-tolerance 20mm+50ppm`；
  * API：`GET /api/report?tolerance=20mm%2B50ppm`（格式不对返回 400）；
  * 网页：面板里的「相对限差」会同时带到报告下载链接上。
* 第 13 章的复现命令里也带上这个限差参数。

### 先验（设计）误差椭圆

设计阶段没有观测值时，用先验协因数阵 Qx（σ0 = 1）和 χ² 置信系数算误差椭圆，用来在外业之前检查网形能否满足限差：

* 系数：水平 c = √χ²(α; 2) = 2.4477，竖向 c₁ = √χ²(α; 1) = 1.96，三维椭球 c₃ = √χ²(α; 3) = 2.7955（95 %）。
* 平面设计：结果里的 `ellipses`（点位 + 每条观测边的相对椭圆）。95 % 点位椭圆与设计结果原有的 `points[].ellipse` 一致。
* GNSS 设计：`components.gnss3d.ellipses`，按各点经纬度旋到 ENU，另给 σU、三维椭球。每条基线一个相对椭圆。
* 联合设计：`run_hybrid_design` / `/api/design/hybrid` 结果的 `ellipses`（网格 E/N + 椭球高 h）。
* 设计结果里有 `design_revision`。旧缓存缺少椭圆时，读取时会自动重算。

有以下几种取法：

* 命令行：`ctrlnet adjust --project p.sqlite --format ellipse-csv|geojson|dxf [--model hybrid --zeta plane] [--tolerance 20mm+50ppm]`，不加 `--measured`。JSON 设计输出加 `--tolerance` 时也会给出检核结果。
* API：`GET /api/design/ellipses?scenario=&model=separate|hybrid&zeta=&tolerance=&format=json|ellipse-csv|geojson|dxf`。
* 网页：面板里的「设计（先验）椭圆」按钮会用当前的模型、ζ 和相对限差，把椭圆画在地图上。图层与实测椭圆相同，提示里标「先验」。椭圆 CSV / GeoJSON / DXF 链接指向设计 API。再点「运行实测平差」就切回实测结果。
* 报告：第 5 章最后一节是「先验误差椭圆与相对精度（设计，σ0 = 1）」，包括表、限差结论和 SVG 网图（`assets/design_ellipses.svg`）。限差与实测节共用 `--measured-tolerance` / `?tolerance=`。

限差检核规则：先验 95 % 相对长半轴 ≤ c + ppm·D。

**验证**（`tests/test_design_ellipses.py`）：做法是把观测取精确值，再交替加 ±0.1 mm，使 σ̂0 > 0。这时实测椭圆 ÷ σ̂0 应等于先验椭圆。

| 网 | 数据 | 先验 vs 实测 ÷ σ̂0 |
|---|---|---|
| 平面（Ghilani §14.5 四边形几何） | 精确 ±0.1 mm | 点位 / 相对半轴相对差 ≤ 7.8e-9 |
| GNSS（§17.8 书中坐标） | 精确 ±0.1 mm | 半轴、σU、三维轴相对差 ≤ 5e-13 |
| 联合合成网 | seed 7 带噪声 | ≤ 5.8e-5 |

联合合成网的误差来自线性化点不同：设计用近似坐标，平差用平差坐标。浏览器测试 `check_design_ellipses` 在平面、GNSS、平面 + 水准、联合四类工程上检查：数量、χ² 系数、画出的长半轴，以及先验限差超限 / 通过两种情形。

### 误差椭圆置信水平（90 / 95 / 99 %）

实测椭圆和设计（先验）椭圆的置信水平都可以选，默认 95 %。

* **系数**
  * 实测（验后，有多余观测）：c_k = √(k·F(α; k, dof))，k = 2 为水平椭圆，k = 1 为竖向，k = 3 为三维椭球。
  * 设计（先验，σ0 = 1）或没有多余观测：c_k = √χ²(α; k)。
* **重算方式**：换置信水平时，从结果里存的标准半轴、dof 和验前/验后标志重新算系数，然后缩放所有置信量（a/b、σU、三维轴、ppm）。相对限差在新水平上重新检核。平面设计结果按 `options.confidence` 直接计算，`points[].ellipse` 和 `ellipses` 一致。
* **取法**
  * 命令行：`ctrlnet adjust --ellipse-confidence 99`，实测和设计都适用；报告用 `python -m ctrlnet.report --confidence 99`（也接受 0.99 / 99%）。
  * API：`?confidence=99`，适用于 `/api/adjust/measured`、`/api/design/ellipses`、`/api/report`。格式错误时，前两个返回 422，报告返回 400。
  * 网页：面板里的「置信」下拉框（90/95/99），同时作用于实测、设计椭圆、导出链接和报告链接。地图上的显示水平和提示、限差结论跟着变。
  * 主地图设计叠加层也跟着这个下拉框变：`/api/scenario/{id}`、`/api/project`、`/api/layers`、`/api/layers/geographic` 都接受 `?confidence=`（错误值返回 422；不传时用方案设定的水平，没有设定就是 95 %）。每个水平在服务端单独计算并缓存（会在工程库里新增一条设计结果）。椭圆和点位弹窗、检查器、图层列表、图例都显示实际水平。显示放大倍数按新水平的椭圆尺寸重新选择。换水平时地图视野不变，面板当前的实测/设计椭圆会按新水平重新计算。只有平面（二维）设计椭圆画在主地图上；纯 GNSS 和联合网的主地图没有二维设计椭圆，它们的椭圆看面板。
* **导出命名**：列名、DXF 图层和点表字段都跟随置信水平，例如 `a99_mm`、`ppm99`、`U99_mm`、DXF 图层 `ELLIPSE_99` / `ELLIPSE_REL99`、点表 `ellipse99_a_mm` / `h99_mm`。默认 95 % 时与以前完全相同。

**验证**（`tests/test_ellipse_confidence.py`）：

* **对照表格**：NIST/SEMATECH e-Handbook §1.3.6.7.3 的 F 上侧临界值表（α = 0.10 / 0.05 / 0.01，ν1 = 1–3，ν2 = 3 / 10 / 27 / 30 / 100）和 §1.3.6.7.4 的 χ² 表（k = 1–3，0.90 / 0.95 / 0.99）。表值存于 `data/reference/nist_f_chi2_critical_values.json`。
  * χ² 在表格精度（±0.0005）内一致。
  * F 在末位 ±1 内一致：NIST 末位不全是四舍五入，例如 F(0.01; 2, 3) = 30.81652，表上印的是 30.816。
* **Ghilani §17.8（dof 27）**：95 % 系数 2.5900 与书中一致；90 % / 99 % 系数为 2.2408 / 3.3130。用 NIST 表中的 F(α; 2, 27) = 2.511 / 5.488 折算是 2.2410 / 3.3130，差别来自表格只有三位小数。竖向 / 三维系数：90 % 为 1.7033 / 2.6260，99 % 为 2.7707 / 3.7152。
* **同一组限差**：取 15.0078 mm + 0 ppm，在 90 % / 95 % / 99 % 下分别超限 3 / 6 / 9 条（共 11 条）。
