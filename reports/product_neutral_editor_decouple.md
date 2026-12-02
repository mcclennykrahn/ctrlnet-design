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
