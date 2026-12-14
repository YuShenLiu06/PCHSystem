# worldmap API 参考（全服共享地图与标点）

> 对应迁移：`0025_worldmap`、`0026_worldmap_delta_gc` 与 `0028_waypoint_subscriptions`（`worldmap` schema）· 路由前缀：`/v1/map` · 挂载入口：[main.py](../../../Backend/app/main.py)。
> 零积分耦合（与 `scoring` 无任何依赖）；零实体/生物雷达同步。

---

## 1. 核心架构与存储契约

| 维度 | 实现约定 |
|---|---|
| **坐标体系** | 直接使用 Minecraft 原生 `(dimension_key, cx, cz)` 区块坐标；固定瓦片网格 `tx = cx >> 4, ty = cz >> 4`（每张 `z0` 瓦片 = 256×256 px = 16×16 区块） |
| **数据库与磁盘分工** | **PostgreSQL (`worldmap`) 只存轻量元数据与磁盘路径索引**；实际 256×256 PNG 瓦片按内容寻址（CAS）落盘到独立卷 `MAP_DATA_ROOT/tiles/{dim_slug}/z{z}/{tx}_{ty}/{hash16}.png`（绝不塞 PG `BYTEA`，也不混入 `ARCHIVE_ROOT`） |
| **服务器存档渲染** | 配置 `MC_WORLD_ROOT` 后，后台工作进程通过 Rust 或 Python 引擎提取已点亮区块的 **2D 表面层**（顶层方块色 + 水深混合 + 坡度阴影），未点亮区块保持透明战争迷雾；同步生成 `z-1 .. z-4` 四叉树缩略金字塔 |
| **固定时间最新覆盖** | `WorldMapScheduler` 按 `worldmap.refresh_interval_seconds`（默认 300s，可运行时调整）周期扫描脏区块与 `.mca` 更新时间戳，按最新时间覆盖重绘瓦片；上报时间戳钳位至 `now + 60s` 防时钟漂移 |
| **版本管理、逆向 Diff 与自动清理** | `HEAD` 与关键帧（每 10 版，如 `v1/v11/v21...`）保存完整 PNG；其余旧版本在启用 `enable_pixel_delta` 时压缩为按位无损 **RGBA XOR 逆向 Diff PNG**（`d_{hash16}.png`，小改动节省 70–95% 磁盘占用），历史预览 `?version=N` 与回滚透明无损还原；二阶段引用计数 Auto-GC 按 `version_retention_count` / `version_retention_days` 自动清理过期版本与零引用文件，绝不删当前生效版本 |
| **网络带宽压缩** | 后端全链路启用 `GZipMiddleware`（JSON 元数据体积降 ~80%）；瓦片读取端点支持 `Accept: image/webp` / `?format=webp` 无损 WebP 内容协商（相比 PNG 带宽再降 ~65%，客户端模组按 `Accept: image/png` 仍取 PNG）及 `ETag` / `304 Not Modified` |
| **标点三态隔离** | `public` 全服可见，`shared` 全服可发现并按账号订阅，`personal` 仅本人可见和修改。`admin`、`owner` 可管理他人的公共和共享点，访问他人的私人点返回 404。删除保留墓碑 `deleted_at` |
| **身份主锚（R-5）** | 所有区块贡献者与标点归属锚定 `users.web_accounts.id`（离线改名不丢归属） |

---

### 渲染进程和多核配置

手动、定时和同步等待的渲染请求均由 FastAPI 启动一个短期工作进程。API 只负责调度、互斥和接收进度。工作进程使用自己的后端数据库会话。Rust 通过标准输入接收区块快照，按瓦片并行分组、确定贡献者、排序并生成逐区块版本清单。数据库连接和密钥无需传给 Rust。

默认 `WORLDMAP_RENDER_ENGINE=auto`、`WORLDMAP_RENDER_WORKERS=0`。引擎优先级也可在管理设置里修改。安装或升级时同时构建后端与 `pch-anvil-render`，旧二进制不支持 `plan`。没有二进制或自动模式识别到旧协议时使用 Python 进程池。Rust 的并行度受渲染可用 CPU、容器配额和 64 线程上限共同约束。Python 自动最多 4 进程，显式设置最多 8 进程。单核退回低优先级单线程。非 Linux 只控制并行度和进程优先级。

Linux 上 `WORLDMAP_CPU_EXCLUDE` 可指定游戏服保留的 CPU，例如 `0-3`。同物理核的 SMT 线程也一并排除。`WORLDMAP_API_RESERVED_CPUS` 默认 2，优先保留完整物理核。API 与工作进程分别绑定，子进程继承工作进程的掩码。可用物理核不足时优先保证两组各有一核。外部 Java、MCDR 和其他容器需单独配置亲和力。

对于单线程每核、48 个在线 CPU 的机器，可给 Java 分配 `0-3`，后端容器允许 `4-47`，配置排除 `0-3` 并预留 4 个 API 核。此时 API 使用 `4-7`，渲染与 MCDR、备份等批处理共用 `8-47`。该示例依赖主机拓扑，不能直接用于开启 SMT 的机器。

发现存档时每 8192 条记录分段提交。底层瓦片默认每 32 张提交，提交时以区块 ID、维度和快照版本精确匹配，已被新上报更新的区块留到下一次。若任务在高层瓦片汇总前中断，下次运行会补建缺失或过期的父级。

## 2. 端点一览

### 2.1 世界概览、瓦片读取与贡献者归属

| 方法与路径 | 鉴权 | 用途 |
|---|---|---|
| `GET /v1/map/worlds` | `get_current_viewer` | 维度列表、点亮区块/瓦片统计、`head_revision`、固定周期刷新状态与 `next_scheduled_at` |
| `GET /v1/map/worlds/{dim_key}/tiles?z=0&since_rev=0` | `get_current_viewer` | 列出指定缩放层（`z ∈ [-4..0]`）的瓦片索引（含 `file_path`、`version_no`、`content_hash`） |
| `GET /v1/map/worlds/{dim_key}/tiles/{z}/{tx}/{ty}.png?version=&format=` | `get_current_viewer` | 按 DB 磁盘索引读取当前（或 `?version=N` 逆向 Diff 无损还原的历史）瓦片；支持 `Accept: image/webp` 无损 WebP 协商、`If-None-Match` `304`，返回 `ETag` / `Vary` / `X-Tile-Version` / `X-Tile-Storage` |
| `GET /v1/map/worlds/{dim_key}/chunks/meta?min_cx=&max_cx=&min_cz=&max_cz=` | `get_current_viewer` | 视口内已点亮区块的贡献归属（最新贡献者、首次点亮者、更新时间、瓦片版本与磁盘路径，供鼠标悬停提示；单次上限 16,384 区块） |

### 2.2 版本管理与回滚

| 方法与路径 | 鉴权 | 用途 |
|---|---|---|
| `GET /v1/map/worlds/{dim_key}/versions?z=0&tx=&ty=&limit=50` | `get_current_viewer` | 查询瓦片版本历史（含触发原因 `scheduled`/`manual`/`client_sync`/`rollback`、磁盘路径、贡献者、`is_current`） |
| `POST /v1/map/worlds/{dim_key}/tiles/{z}/{tx}/{ty}/rollback` | `require_role("admin")` | 回滚至历史 `target_version_no`（append-only 追加新版本号指向历史不可变磁盘文件，并同步刷新父级金字塔） |

### 2.3 客户端同步（VoxelMap 二开模组）

| 方法与路径 | 鉴权 | 用途 |
|---|---|---|
| `POST /v1/map/sync/chunks` | `get_map_sync_account` | 上报已探索点亮区块 `[{cx, cz, observed_at?}]`；按最新时间覆盖归属并标脏等待固定周期渲染（**不含任何生物雷达字段**） |
| `GET /v1/map/sync/manifest?dimension_key=&since_rev=0` | `get_map_sync_account` | 增量拉取指定维度的瓦片索引及标点，带 `waypoint_snapshot=true` 时返回该维度当前可见的有效标点。`waypoint_publication` 声明版本发布能力，`waypoint_writes_enabled` 表示当前是否开放模组发布 |
| `POST /v1/map/waypoints/sync` | `get_map_sync_account` | 旧客户端兼容入口。可新增 ID 和获取增量，已有标点的修改和删除走版本化的标点管理接口 |

### 2.4 标点管理

| 方法与路径 | 鉴权 | 用途 |
|---|---|---|
| `GET /v1/map/waypoints?dimension_key=&visibility=all\|public\|personal\|shared&q=` | `get_current_viewer` | 返回公共和共享点（含未订阅）与本人的私人点。`is_subscribed` 表示当前账号订阅了该共享点 |
| `POST /v1/map/waypoints` | `get_map_sync_account` | 新建并发布标点。模组给待发布标点分配 UUID，重试沿用同一 ID。网页省略 `y` 时取对应维度制图地表上一格 |
| `PATCH /v1/map/waypoints/{waypoint_id}` | `get_map_sync_account` | 带 `If-Match: "<content_hash>"` 提交编辑或可见范围变更。传 `y: null` 按保存后的 X/Z 重新定位到地表 |
| `DELETE /v1/map/waypoints/{waypoint_id}` | `get_map_sync_account` | 带 `If-Match` 提交删除，置 `deleted_at` 供客户端同步移除 |
| `PUT /v1/map/waypoints/{waypoint_id}/subscription` | `get_map_sync_account` | 提交 `{"subscribed": true}` 或 `{"subscribed": false}`。同账号在网页和模组共用订阅状态 |

网页移动标点时重算 Y，编辑旧标点时可选「按地表重新定位」。服务端缺少存档、区块或可用表层时返回 409，标点保存失败。模组发布仍使用游戏内坐标。

网页和模组使用同一份标点内容、`revision` 和 `content_hash`。编辑及删除缺少基线时返回 428，基线过期时返回 412，客户端重新拉取云端版本。模组按账号和服务地址持久化发布队列，断网时保留显式提交的草稿。私人点只同步给所属账号，旧版纯本地私人点由玩家主动导入。标点订阅和本机显隐可以分别操作，订阅状态的变更不产生新的标点内容版本。升级需同时更新网页与服务端，旧版模组的批量更删入口已收口。

### 2.5 定时覆盖设置与手动渲染

| 方法与路径 | 鉴权 | 用途 |
|---|---|---|
| `GET /v1/map/settings` | `get_current_viewer` | 查看 `worldmap.*` 定时覆盖/清理设置、存储统计（全图/Diff 数与占用字节）及最近 10 次 `render_runs` 记录 |
| `PATCH /v1/map/settings` | `require_role("admin")` | 运行时修改刷新周期、同步开关、`enable_pixel_delta`、`version_retention_count`、`version_retention_days`、`gc_interval_hours` |
| `GET /v1/map/admin/render-progress` | `require_role("admin")` | 查看当前任务阶段、处理数量和最近一次结果 |
| `POST /v1/map/admin/render-now` | `require_role("admin")` | 立即执行一次服务器 `.mca` 渲染与覆盖（支持 `dimension_key`、`force`、`discover_from_world`）。`background=true` 时立即返回运行状态，已有任务时返回 409 |
| `POST /v1/map/admin/gc-now` | `require_role("admin")` | 立即按保留策略执行二阶段引用计数清理（裁剪过期版本行、删除零引用旧文件与残留 `.tmp/`），返回释放统计 |

网页首次打开地图、切换维度时定位到 X=0、Z=0，点「居中」可查看已探索区域中心。渲染期间仅轮询进度，点「刷新」时才拉取最新地图。远景手动刷新可用已提交的 z-1 瓦片补上尚未汇总到 z-2 至 z-4 的区域。任务结束后核对各维度版本，只有当前维度发生变化时才同步地图。更新不移动视角，新瓦片解码完毕前保留旧图。

---

## 3. 部署与环境变量

- `MAP_DATA_ROOT`：瓦片独立磁盘目录（compose 默认挂载 `./MapData:/app/mapdata`）；未配置时瓦片读取与渲染返 503，不阻塞服务启动。
- `MC_WORLD_ROOT`：指向后端进程可读的 Minecraft 服务端世界根目录（含 `region/*.mca`、`DIM-1/region/*.mca`、`DIM1/region/*.mca`），供存档渲染和网页选点计算高度。Compose 部署需把存档目录以只读卷挂到 `backend`，并把 `MC_WORLD_ROOT` 指向容器内的挂载路径。
- `WORLDMAP_AUTO_RENDER_ENABLED` / `WORLDMAP_REFRESH_INTERVAL_SECONDS`：`system.settings` 无值时的默认定时刷新开关与周期。
- Nginx `/api/` 需配置 `client_max_body_size 32m;`（已在 [Frontend/nginx.conf](../../../Frontend/nginx.conf) 与 [pchsystem.host.conf.example](../../../Deploy/Nginx/pchsystem.host.conf.example) 配置）。

---

## 4. 客户端模组授权（浏览器一键 / `!!PCH login` 顺带 / 授权码兜底）

模组不碰账号密码，统一走一次性授权码（迁移 0027 `users.mod_auth_codes`，`PCH-XXXX-XXXX`，单次消费，默认 300s，回跳场景 120s）：

| 方法与路径 | 鉴权 | 用途 |
|---|---|---|
| `POST /auth/mod-code` | Web JWT（临时/永久账号均可） | 签发一次性授权码；同账号同 `mod_id` 的旧未用码自动失效 |
| `POST /auth/mod-exchange` | 无（持码即可，按 IP 限频 20 次/5 分钟） | 兑换为带 `mod_id` claim 的 JWT 对；`/auth/refresh` 续签保留 `mod_id` |

三条入口共用同一机制：① 玩家点聊天里 `!!PCH login` 链接，模组给链接附加本机回环端口 `mod_port/mod_state`，网页换完登录态后自动签码并回调 `127.0.0.1`；② 模组界面「浏览器一键登录」打开 `/mod-auth?port=&state=`；③ 网页 `/mod-auth`（我的身份页入口）复制授权码，模组「粘贴授权码登录」。默认服务地址写入模组元数据 `fabric.mod.json → custom.pchsystem.server_url`，打包时 `-PpchServerUrl=...` 注入。
