# 多工程管理（工程库）

一个**工程 = 一个 SQLite 文件**（`.sqlite`）。工程之间互相隔离：各自的点、观测、方案、平差结果缓存都在自己的文件里，管理操作只碰文件和文件名，不跨工程读写数据。论文模式（`/thesis`、`/api/thesis`、`/api/engineering`）完全不变，也不会出现管理面板。

## 审计：已有 / 新增

| 能力 | 之前 | 现在 |
|---|---|---|
| 命名工程 | 编辑器“已存工程”（`thesis_projects` JSON 表，保存/读取）；工程库内 `projects` 表 + 方案/快照桥接（“保存为命名新工程”、分支快照） | 保持原样；编辑器已存工程另有搜索/排序/复制/重命名/归档/恢复/永久删除/最近读取（仅中性编辑器 `/api/editor/*`） |
| 工程列表 | 无元数据（名称、时间戳、点/线/角数） | 名称、CRS、点数、观测数、创建/修改时间、最近打开、文件大小；搜索（`q`）、排序、升降序 |
| 多个工程文件 | `ctrlnet serve --project X` 一次只服务一个文件，换工程要重启 | 工程库目录（`--library` / `CTRLNET_LIBRARY`）里的每个文件都是一个工程；页面内“打开”直接切换 |
| 新建 | `ctrlnet new`（由文件建工程） | 另有空工程新建（可带 CRS），CLI / API / 仪表盘 |
| 复制 | 无 | SQLite 在线备份：副本一致、独立，源文件不动，边写边复制也安全 |
| 重命名 | 仅编辑器草稿 | 工程库只改工程显示名（文件名与标识不变，旧链接不失效） |
| 删除 | 无（编辑器草稿也无删除） | 两步：先**归档**（可恢复，需确认），再**永久删除**（只能删已归档的，且须逐字输入工程名） |
| 最近打开 | 无 | 最近 20 个（`.library.json`），失效文件自动跳过 |

## 工程库目录

- 默认 `~/.local/share/ctrlnet/projects`（`$XDG_DATA_HOME` 优先），或 `CTRLNET_LIBRARY`，或 `--library DIR`。只读列表**不会创建**目录。
- 库内 `X.sqlite` 的标识（key）是文件名去掉后缀；显示名是文件里第一条 `projects` 记录的名称，**不区分大小写不能重名**。
- 库外文件（例如 `ctrlnet serve --project /data/a.sqlite`）也会列出，标识为 `ext-<路径哈希>`，标“库外”；它们只登记不移动、不归档、不删除。离开当前页面的库外工程会被记住，仍在列表里。
- `.archive/` 放归档文件（`<标识>--<时间>.sqlite` 与同名 `.json` 说明）；`.library.json` 是最近打开登记；`.library.lock` 是互斥锁。

## 命令行

```
ctrlnet projects list [--q 关键字] [--sort name|created|updated|crs|points|observations|opened] [--order asc|desc] [--archived] [--json]
ctrlnet projects new "站点 A" [--crs EPSG:4547] [--description ...]
ctrlnet projects copy <标识> "新名字"
ctrlnet projects rename <标识> "新名字"
ctrlnet projects archive <标识> --yes
ctrlnet projects restore <归档标识>
ctrlnet projects purge <归档标识> --confirm-name "工程原名"
ctrlnet projects recent | info <标识> | opened <标识或路径>
```

所有命令都有 `--library DIR` 与 `--json`；错误以退出码 2 加中文说明返回，不抛栈。

## 接口（仪表盘）

`GET /api/library/projects?q=&sort=&order=&archived=`、`POST /api/library/projects`（`name`、`crs`、`description`、`open`）、`POST /api/library/projects/{key}/copy|rename|archive|restore|open`、`DELETE /api/library/projects/{key}?confirm_name=`、`GET /api/library/recent`。归档需要 `{"confirm": true}`。“打开”调用 `ProjectStore.switch`：先完整读取并校验新文件（不是 CtrlNet 工程则 422，当前页面不变），再在锁内替换工程并清空所有缓存；打开不写任何工程文件。

编辑器（中性模式 `/api/editor/projects`）：`GET`（`q/sort/order/archived`）、`/recent`、`POST /rename|copy|archive|restore|purge`。归档的草稿不会出现在列表里，也不能被同名保存/读取覆盖；旧版编辑器库在第一次管理操作时原地增加两个可空列（`archived_at`、`opened_at`），旧数据照常读取。论文数据库永远不会被加列。

页面：仪表盘与 `/editor` 都有“工程管理”折叠面板（搜索、排序、最近打开、打开/复制/重命名/归档/恢复/永久删除，破坏性操作有确认框）。

## 安全与并发

- 互斥：所有改库操作（新建/复制/重命名/归档/恢复/删除）在 `.library.lock` 上 `flock`；最近打开登记用临时文件 + `os.replace` 原子写。
- 复制用 SQLite 在线备份 API，边有人写入也能得到一致的副本；复制的文件先写临时名再改名。
- 归档先 `BEGIN EXCLUSIVE` 确认没有别的连接在写（有写入方则拒绝，409），再 WAL 检查点后移动；正在被页面服务的工程不能归档。
- 路径穿越：标识不允许路径分隔符、开头的点、NUL、空；只能解析到库目录内的文件或已登记的库外文件。
- 读元数据用只读连接（`mode=ro`、`query_only`），缺表缺列时报“不可读”而不是崩溃；不会改动被列出的文件（演示样例的 `-wal` 检查点之外字节不变）。
- 旧存档：没有新列/新表的旧文件照常列出与打开。

## 已知限制

- 工程内同一文件里的多条 `projects` 记录只显示第一条的名称；多工程管理以文件为单位。
- “打开”是原地切换：切换瞬间已经在处理中的请求仍用旧工程的数据返回；之后的请求只看到新工程。需要严格隔离的并发使用，请对每个工程各起一个 `serve`。
- 没有多用户权限和跨机器同步；库目录放在网络盘上时 `flock` 的效果取决于文件系统。
- 论文模式的已存工程没有这些管理功能（保持不变）。
