# P3 中性编辑器与论文模式解耦

## 目标与边界

产品主应用不再导入或依赖 `ThesisService` 等论文专用代码；论文逻辑收敛到 `/thesis` 专属模块；`/thesis` 页面与现有 API 行为不变；产品默认不预设任何论文数据。

## 结构

| 模块 | 角色 | 是否依赖论文专用代码 |
|---|---|---|
| `webmap/editor_core.py`（新） | 中性编辑器核心：工程状态、投影、几何派生、`_public_state`、`_grade_payload`、`EditorError` | 否（只用 `ctrlnet.thesis` 的控制网等级表与计算核，这是库级计算核，不是 /thesis 页面） |
| `webmap/project_bridge.py` | `/api/engineering/*` 共享工程桥接，接受任意“草稿提供者” | 否 |
| `webmap/scenario_tree.py` | 方案谱系与三方合并 | 否 |
| `webmap/app.py` | 产品主应用 | 否（仅在 `thesis=True` 时懒加载 `thesis_mount`） |
| `webmap/thesis_mount.py`（新） | `/thesis` 唯一接入点：创建 `ThesisService`、挂桥接与论文路由 | 是（论文专属） |
| `webmap/thesis_web.py` | `ThesisService`、`/api/thesis/*`、论文离线底图、示例载入 | 是（论文专属）；从 `editor_core` 导入共享函数并保留旧名 |

- `thesis_web._public_state` = 中性 `_public_state` + 论文离线底图 `basemap`；`ThesisService.public_state` 把它交给桥接，因此 `/thesis` 打开方案返回的状态不变。
- 持久化键 `thesis_state` 保持历史取值（旧方案可读），常量名为 `store.EDITOR_STATE_KEY`。
- 状态 schema 字符串 `ctrlnet.thesis.web/1` 不变。

## 入口

- `create_app(..., thesis=None)`：默认挂载 `/thesis`（保持原行为）；`thesis=False` 或环境变量 `CTRLNET_THESIS=0`，或命令行 `ctrlnet-web --no-thesis` 时，不加载论文模块、不创建论文 SQLite，`/thesis`、`/api/thesis/*`、`/api/engineering/*` 均为 404，`/api/features` 返回 `{"thesis": false}`，仪表盘上的面板与论文编辑器入口被移除。
- 默认 `/thesis` 的初始工程为空（0 点 / 0 线 / 0 角），示例只在显式请求 `/api/thesis/examples/{key}` 时载入。

## 验证

- 回归比对：在改前（HEAD 173bddd）与改后各跑同一条 23 步 API 序列（/thesis 页面、state、examples、两个示例及计算、导出、加点、投影、工程保存/列表/打开/设置/合并预览、旧版保存/列表、仪表盘、根页面、底图），响应 JSON 在去掉随机 ID 与时间戳后逐字相同。
- `tests/test_neutral_editor_decouple.py`：中性模块无论文导入（AST 检查）、`thesis=False` 子进程不加载论文模块且不创建 SQLite、环境变量开关、CLI 开关、默认模式 /thesis 与 API 可用且默认空工程、桥接往返保持 `thesis_state` 键与 basemap、核心状态中性而论文状态带 basemap、旧导入路径兼容、桥接可用于任意草稿提供者。

## 剩余缺口（如实）

- `engineering.js` 面板与 `/api/engineering/*` 仍以论文草稿服务为“草稿提供者”；`thesis=False` 时整套被关闭，而不是提供一个独立的、不带论文语义的中性编辑页。
- `editor_core` 仍使用 `ctrlnet.thesis` 的控制网等级表（二～四等）；`_public_state` 里局部坐标注记仍写“徐州原点”，状态 schema 和 `thesis_state` 键名为兼容旧存档而保留。
- 示例、底图和 `thesis_web.sqlite` 仍在 `data/sample/`（仅 `/thesis` 使用）。


---

# 第二步：独立中性编辑页 `/editor`

## 结构（在上一步基础上）

| 模块 | 角色 |
|---|---|
| `netgrades.py`（新） | 控制网等级表 + 测距先验/定权函数（从 `ctrlnet.thesis` 搬出；`thesis` 重新导出同名对象，旧导入不变）。文档写明：默认表取自论文表 3-1，未与国家标准核对 |
| `webmap/editor_service.py`（新） | `EditorService` / `EditorRepository`：草稿、撤销/重做、点线角编辑、计算、导出、SQLite 持久化（从 `ThesisService` 搬出，不含示例/论文底图） |
| `webmap/editor_web.py`（新） | `create_editor_router`：页面 + 点/线/角/网/历史/导入导出/命名工程/底图偏好路由；`/api/editor` 与 `/api/thesis` 共用同一份 |
| `webmap/editor_mount.py`（新） | `/editor` 的挂载点；草稿服务惰性创建（启动、打开仪表盘都不写盘）；共享工程桥接挂在 `/api/editor/engineering/*` |
| `webmap/thesis_web.py` | `ThesisService(EditorService)`：只追加论文算例、离线底图、论文措辞（默认工程名、导出格式名、Qxx 论文数值口径）、历史局部坐标注记；`AUTO_ZONE=False` |
| `static/editor.html` | 中性页面（无论文步骤、算例、徐州、论文措辞）；与 `/thesis` 共用 `thesis.js`（`window.CTRLNET_EDITOR` 配置接口前缀、无底图标签、不画徐州经纬网）和 `engineering.js` |

## 行为

- 中性编辑页与 `--no-thesis` 并存：编辑、平差、导出、命名工程保存/读取、共享工程（方案谱系、合并、平差、比较）都不需要论文服务。`/api/features` 增加 `editor`、`editor_url`、`engineering_base`。
- 编辑器 SQLite：`create_app(editor_db=...)` / `CTRLNET_EDITOR_DB`，默认在 `$XDG_DATA_HOME/ctrlnet/`（或 `~/.local/share/ctrlnet/`）下按工程区分，首次使用才创建。
- 空工程首点按经度自动选标准 3° 带（高斯，中央子午线 = 3°×round(L/3°)），可再手动改；论文模式不自动选带，仍固定 117°E，与改前一致。
- 局部（小数值）平面坐标：中性状态可带 `local_origin: {lat, lon}`；公开注记在中性模式为“局部平面坐标；经纬度仅用于地图显示，不代表真实位置”，论文模式保持“局部平面锚定徐州原点”。没有 `local_origin` 的旧工程仍沿用历史默认锚点（兼容）。
- `/thesis` 行为不变：同一条 23 步 API 序列的响应与 173bddd 逐字相同（去掉随机 ID 与时间戳）。

## 验证

- `tests/test_neutral_editor_page.py`（新）：页面中性与离线、空工程且无论文数据、编辑/平差/导出/历史、命名工程与中性桥接、惰性建库、论文与中性并存且草稿分离、同一拓扑在两种服务上的平差数值逐项相同（只有措辞不同）、论文措辞与固定带不变、局部注记、`local_origin`、等级表搬迁与旧导入、类继承关系、静态资源一致。
- `scripts/test_editor_page_e2e.py`（新）：浏览器里点地图放 4 点、用表单构线构角、设已知点、平差、导出、命名保存、工程面板保存并重新打开；无 `/api/thesis`、无论文 SQLite、页面无“论文/徐州/算例”字样、`/thesis` 404。
- `scripts/test_no_thesis_e2e.py`：默认模式入口指向 `/thesis`；`--no-thesis` 入口改指 `/editor`，工程面板仍在且用中性桥接。

## 剩余缺口（如实）

- `editor_core` / `editor_service` 的计算核仍是库级 `ctrlnet.thesis`（测角测边网 B 矩阵、Qxx、椭圆），不是新引擎；结果里的 Qxx/Qyy 仍是 cm²/″² 缩放口径（严格 mm² 值同时给出）。
- 等级表默认值来自论文表 3-1，未与国家标准核对，也还没有“自定义等级参数”的界面。
- 中性页面与论文页共用 `thesis.js` / `thesis.css`（文件名和个别 CSS 类名带 thesis）；状态 schema 字符串 `ctrlnet.thesis.web/1` 与元数据键 `thesis_state` 为兼容旧存档保留。
- 没有 `local_origin` 的小数值局部坐标旧工程仍落在历史默认锚点；中性编辑页还没有设置 `local_origin` 的界面（只能通过 JSON 导入）。
- 示例、底图与 `thesis_web.sqlite` 仍在 `data/sample/`，只供 `/thesis` 使用。
