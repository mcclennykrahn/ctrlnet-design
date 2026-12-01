# 主地图设计椭圆跟随置信下拉框（90 / 95 / 99 %）

## 改了什么
- `state.py`：设计结果按 `(方案, 置信水平)` 缓存；`result / scenario_payload / layers / summary / project_payload` 都可以传 `confidence`（默认用方案元数据里的水平，没有就是 0.95）。`analysis.confidence` 写成实际用的水平。
- `app.py`：`/api/scenario/{id}`、`/api/project`、`/api/layers`、`/api/layers/geographic` 新增 `?confidence=`，用 `parse_confidence` 解析，错误值返回 422。
- `render.py`：椭圆图层标题和点属性 `ellipse_confidence` 都来自实际水平。
- `app.js` / `index.html`：设计图层请求带上面板选的水平；换水平时重新加载图层（视野不变），面板正在显示的实测/设计椭圆按新水平重新计算。椭圆和点位弹窗、检查器、图层列表、图例、XYZ 底图弹窗都不再写死 95 %。

## 验证（真实运行）
- `tests/test_dashboard_confidence.py`（演示库的临时副本，dem-all 方案）：99 % / 90 % 的 a、b 与 95 % 之比等于 √χ²(p;2)/√χ²(0.95;2)（图层数据舍入到 0.001 mm，所以容差取 2e-3 mm）；方位角不变；σ、mp 不随水平变；标题为「99% / 90% …」；点属性 `ellipse_confidence` = 0.99；不传时仍为 95 %；`abc`、`100`、`0.3`、`120%` 返回 422。
- e2e（`scripts/test_network_projects_e2e.py`，`check_dashboard_level`）：在浏览器里把下拉框切到 99，读取主地图上实际画出的设计椭圆：
  - 期望比值 √χ²(0.01;2)/√χ²(0.05;2) = 1.2398563
  - 混合网：3 个设计椭圆，R 点 a 由 11.865 变为 14.711 mm，显示放大 2000× 没变，多边形半径/放大倍数之比 1.2398669
  - 平面归算工程：2 个设计椭圆，K3 点 a 由 60.463 变为 74.965 mm，显示放大由 20000× 自动换成 10000×，半径/放大倍数之比 1.2398561
  - 弹窗显示「99% 误差椭圆」，图例显示「99% 椭圆」，图层列表显示「99% …」
  - 切回 95 后，a 值与切换前完全一致
  - GNSS 和联合网工程的主地图没有二维设计椭圆（n = 0），只检查了标签
- 检查方式：自检加复检（直接执行；没有独立 AI 审阅）。
