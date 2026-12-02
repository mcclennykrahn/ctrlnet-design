# 网页 CRS 选择器与地方独立坐标系

## 做了什么
- 网页左侧「工程设置 · 坐标系」：搜索中国坐标系表和已支持的 EPSG 横轴墨卡托，显示椭球、中央经线、加常数、适用范围；选中后写入工程，默认按经纬度重算平面坐标（同椭球纯投影，不做基准转换）。
- 支持自定义地方独立坐标系：任意中央经线、东/北加常数、k0、投影高程面 h0。写成 `TM:ell=…,cm=…,fe=…,fn=…,k0=…[,h0=…,lat0=…]`，工程 CRS、归算、联合平差、底图经纬度转换都认这个字符串。
- 投影高程面按椭球放大（扁率不变）：`R = √(M N)` 在参考纬度 lat0，`a' = a (1 + h0 / R)`。扁率不变时与把 k0 乘以 `(1 + h0/R)` 数学等价，两种算法交叉核对。
- `ctrlnet crs search|define|set|info|project`；API：`/api/crs/catalog`、`/api/crs/describe`、`POST /api/crs/define`、`PUT /api/project/crs`。XYZ 底图的经纬度转换改为对任意 `tm_params` 支持的 CRS 做 Krüger 反算（不再只认 WGS84 UTM）。

## 核对依据
- PROJ 9.8.1：`tests/data/custom_tm_proj_reference.json`（`scripts/custom_tm_proj_reference.py`）。源是同一椭球上的经纬度，不是 EPSG:4326，避免夹进基准转换。6 组 × 5 个点（含 Krassowsky h0=400 m、CGCS2000 h0=80 m）：ctrlnet 正算最大差 6.5×10⁻⁹ m，反算最大差 5.5×10⁻⁹ m。
- a' 公式：与独立计算的 `a (1 + h0/R)` 以及 `projection.local_curvature_radius` 一致；放大路线与 k0 缩放路线在全部检核点上相差小于 1×10⁻⁷ m（数值噪声）。
- 写入工程：三个点从 EPSG:4548 转到自定义 CM 117.2°，重算后的 E/N 与直接正算一致（差小于 1 μm）。

## 测试
- `tests/test_custom_tm.py` 6 项；全量 pytest 1729 passed, 3 skipped, 2 xfailed。
- 审查：执行者自审加复审，没有独立的 AI 审查者。

## 遗留缺口
- 自定义 TM 只改投影；椭球不同时不会自动做 Helmert / 公共点基准转换，只会警告。
- 投影高程面用单一参考纬度的 R，不是逐点变 R；与“把整个椭球按该 R 放大”的定义一致。
- 网页选择器没有按测区自动推荐唯一最优带（会按距离中央经线排序，仍需人工确认）。
- 不含垂直基准、地方原点平移之外的其它多项式改正。
