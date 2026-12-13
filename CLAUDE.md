# HTCMC PCHSystem · 根规范（CLAUDE.md）

> 本文件是**分布式 CLAUDE.md 的根**，仅规范全项目统一的要求。
> 各子服务目录下各有自己的 `CLAUDE.md`（雷点 / 关键要素 / 文档索引），由 `service-claude-md` skill 生成与维护。
> 完整工程架构详见 [`Docs/architecture.md`](./Docs/architecture.md)。

---

## 0. 特殊约束（最高优先级，覆盖一切）

| # | 约束 | 说明 |
|---|---|---|
| **S-1** | **MCDR 相关内容必须联网验证后再实现** | 任何 MCDReforged API、命令节点树、RCON 用法、事件监听、插件元数据，**实现前必须**通过官方文档（<https://docs.mcdreforged.com/zh-cn/latest/>）或可靠来源联网核实 API 签名与版本兼容性，**禁止凭记忆臆造**；验证结论需附 URL。 |
| **S-2** | **输出语言使用中文** | 所有解释、注释、用户沟通使用简体中文；代码标识符沿用各语言命名惯例。 |

---

## 1. 命名规范（分层适用）

| 命名对象 | 规范 | 示例 |
|---|---|---|
| 目录 / 文件夹（领域、容器、前端模块） | **大驼峰 PascalCase** | `Backend/`、`Frontend/`、`McdrPlugin/` |
| 类 / 类型 | **大驼峰 PascalCase** | `SubmissionHandler`、`Project` |
| 变量、方法 / 函数 | **蛇形 snake_case** | `player_name`、`calc_score()` |
| Python 包名、模块文件（被 `import` 的） | **PEP8 小写**（例外） | 包 `user_service/`、模块 `score_ledger.py` |
| Vue 组件文件 | **大驼峰 PascalCase** | `ProjectList.vue`、`BindConfirm.vue` |
| 配置键、YAML / JSON 字段 | **蛇形 snake_case** | `api_url`、`service_token` |
| 数据库表 / 列 | **蛇形 snake_case** | `score_ledger`、`player_uuid`（见 [data-model.md](./Docs/architecture/data-model.md)） |
| Skill 目录、`.claude/` 配置 | **kebab-case**（系统例外） | `service-claude-md/` —— 沿用 Claude Code 工具链约定 |
| **文档文件**（`Docs/**/*.md`） | **kebab-case 小写** | `data-model.md`、`user-service.md`、`runbook.md` |
| **文档子目录**（`Docs/` 下） | **小写**（单词或 kebab-case） | `architecture/`、`release-notes/`、`cheatsheets/`、`mcdr-plugin/` |

> **原则**：目录与类用大驼峰；变量与方法用蛇形；Python 可 `import` 的包/模块、SQL 表列、配置键、Claude 工具链目录沿用各自生态惯例。
> 全局 `naming-conventions` skill 的「目录 snake_case」约定**在本项目被本表覆盖**。
>
> **文档目录例外**：「目录 PascalCase」仅适用于代码域/容器目录（`Backend/`、`Frontend/`、`McdrPlugin/`）。`Docs/` 下的子目录是文档内容目录，沿用 Markdown/Web 内容惯例（小写），不适用 PascalCase。
> **文档命名细则**：`services/` 下服务文档统一 `<name>-service.md`（`mcdr-plugin.md` 保留 `-plugin` 后缀，语义正确）；模板文件用 `<name>.template.md`，前缀 kebab-case。

---

## 2. 技术栈与架构（引用，不重复）

完整决策记录（ADR）见 [`Docs/architecture.md`](./Docs/architecture.md) §3。要点：

| 维度 | 选型 |
|---|---|
| 整体架构 | API 网关 · 三端完全分离（MCDR / FastAPI+Vue / wiki.js） |
| 后端 | Python · FastAPI · **模块化单体**（单库单服务，schema 隔离） |
| 前端 | Vue 3 + Element Plus + Vite + Pinia |
| 数据库 | PostgreSQL（Alembic 迁移，唯一业务库） |
| MC 层 | MCDReforged 插件（Fabric + Create + Carpet，**离线模式**） |
| Wiki | wiki.js（经**独立 wiki 内容 git 仓双向同步**，非 GraphQL 单向；后端 publisher 默认 off，配置 `WIKI_GIT_*`） |
| 部署 | Docker Compose（postgres + backend；wiki.js 独立部署、不入本仓 compose） |
| 关键库 | [`litemapy`](https://github.com/SmylerMC/litemapy)（`.litematic` 投影解析，自带 `nbtlib`，**不自研**）、[`amulet-nbt`](https://github.com/Amulet-Team/amulet-nbt)（SNBT 解析，**不自研**） |

---

## 3. 壁垒要点（红线，任何改动都不得违反）

| # | 红线 | 出处 |
|---|---|---|
| **R-1** | **数据唯一拥有者**：所有业务数据集中在 PostgreSQL，由 **FastAPI 后端独占**读写。**MCDR 插件绝不直连数据库**，仅经 HTTP API 与后端交互。 | arch §2.1 |
| **R-2** | **积分流水 append-only**：`score_ledger` **禁止 UPDATE/DELETE**（由权限/触发器保证）；任何积分变动记一条，含 `balance_after`，可审计重建。 | data-model §4.3 |
| **R-3** | *插件不再提供清箱功能* |  |
| **R-4** | *插件不再提供清箱功能* |  |
| **R-5** | **身份主锚 = Web 绑定账号**；MC UUID 为子身份（离线模式 UUID 由玩家名确定性推导，改名即换身份）。 | arch §2.1 |
| **R-6** | **物品 id 统一 registry id**（`namespace:path`），存储前剥离 BlockState properties；block→item 归一化集中在 project-service。 | data-model §0 |
| **R-7** | **MCDR 是纯游戏内客户端**：只做命令交互、箱子/背包扫描、UUID 推导、称号下发、HTTP 上报；**不做积分计算、不持久化业务数据、不做 wiki 同步**。 | mcdr-plugin §1 |
| **R-8** | **wiki.js 经 git 仓库双向同步（非 GraphQL 单向）**：后端把归档（`index.md` + `contributions.png`）提交推送到**独立 wiki 内容 git 仓**（默认 off，配置 `WIKI_GIT_*`；wiki.js 独立部署、不入本仓 compose）；wiki.js 与该远端双向同步渲染，拥有者获授权后可在 wiki.js 编辑自己的页面，改动经 git 回流、支持 PR 审查（host 层分支保护）。**PostgreSQL 业务库仍由后端独占（R-1 不变）—— wiki 是人类可读可编辑的投影，wiki 编辑绝不回写 sheets/score_ledger 等业务表。wiki git 仓 = wiki 内容权威源。** | arch §2.1 |
| **R-9** | **前端权限仅可见性**：真实权限以**后端 RBAC 为准**，前端只控展示。 | frontend §4 |
| **R-10** | **模块化单体**：部署单一 FastAPI 服务，内部按 schema 隔离（`users / projects / scoring / titles / wiki / alerts`），**不拆独立子服务**；跨表事务用单库事务。 | arch §2.2 |
| **R-11** | **密钥不进代码库**：`POSTGRES_*`、`WIKI_API_KEY`、`MCDR_SERVICE_TOKEN`、`JWT_SECRET` 经 `.env` / docker secrets 注入。 | arch §4 |
| **R-12** | **MCDR 阻塞调用放 `@new_thread`**（`mcdreforged.api.decorator.new_thread`）；`schedule_task` 的同步回调跑在 task executor = 主线程，**不可**用于卸载阻塞工作。HTTP 调用必含**超时 + 重试 + 失败回执**。 | mcdr-plugin §3.6 |

> 服务特有、局部的雷点写在各子服务 `CLAUDE.md`，不在此重复。

---

## 4. 项目结构概览

```
PCHSystem/
├── CLAUDE.md                          # 根规范（本文件；AGENTS.md 为其跨工具软链别名）
├── README.md                          # 项目说明 / 快速开始 / 文档导航
├── CONTRIBUTING.md                    # 分支 / Commit / SemVer / MCDR 发布
├── CHANGELOG.md                       # 三端变更日志（Keep a Changelog）
├── docker-compose.yml                 # postgres + backend（dev，源码挂载热重载）
├── .env.example                       # compose 环境变量模板
├── Docs/                              # 架构与设计文档（权威）
│   ├── architecture.md                #   工程架构统一总览
│   ├── guide.md                       #   玩法设计
│   ├── cheatsheets/dev-cheatsheet.md  #   开发指令速查
│   └── architecture/                  #   data-model / frontend / services/* / api/*
├── Backend/        (M1+M2 已实现)     # FastAPI 模块化单体   → 内含 CLAUDE.md
├── Frontend/       (F1–F4 已实现)     # Vue3 后台            → 内含 CLAUDE.md
├── McdrPlugin/     (已实现)           # MCDReforged 插件     → 内含 CLAUDE.md
├── TestServer/                        # 集成测试用 Docker 测试服（mc-test）
├── .agents → .claude                  # 跨工具索引软链（.agents/skills/* 即 .claude/skills/*）
└── .claude/skills/service-claude-md/  # 子服务 CLAUDE.md 生成/维护 skill
```

---

## 5. 文档索引

### 架构与设计
| 文档 | 路径 | 说明 |
|---|---|---|
| 工程架构总览 | [`Docs/architecture.md`](./Docs/architecture.md) | 三端架构、技术栈、ADR、风险矩阵、跨服务流程 |
| 玩法设计 | [`Docs/guide.md`](./Docs/guide.md) | 黄皮子积分体系、项目管理、荣誉激励、风控 |
| 数据模型 | [`Docs/architecture/data-model.md`](./Docs/architecture/data-model.md) | 全部表结构、约束、索引、ER 图 |
| 前端 | [`Docs/architecture/frontend.md`](./Docs/architecture/frontend.md) | Vue3 后台模块、鉴权、构建 |

### 工程规范
| 文档 | 路径 | 说明 |
|---|---|---|
| 贡献与发布规范 | [`CONTRIBUTING.md`](./CONTRIBUTING.md) | 分支模型 / Conventional Commits / 各组件独立 SemVer / MCDR 插件发布（参考 MCDR 标准） |
| 开发指令速查表 | [`Docs/cheatsheets/dev-cheatsheet.md`](./Docs/cheatsheets/dev-cheatsheet.md) | 日常开发高频运维 / 调试指令（Docker / MCDR / 后端 / 前端）速查 |
| 运维手册 | [`Docs/runbook.md`](./Docs/runbook.md) | dev/staging 部署 / 健康检查 / 排错 / 回滚流程 |

### 各服务文档
| 服务 | 路径 |
|---|---|
| MCDR 插件 | [`Docs/architecture/services/mcdr-plugin.md`](./Docs/architecture/services/mcdr-plugin.md) |
| user-service | [`Docs/architecture/services/user-service.md`](./Docs/architecture/services/user-service.md) |
| project-service | [`Docs/architecture/services/project-service.md`](./Docs/architecture/services/project-service.md) |
| scoring-service | [`Docs/architecture/services/scoring-service.md`](./Docs/architecture/services/scoring-service.md) |
| title-service | [`Docs/architecture/services/title-service.md`](./Docs/architecture/services/title-service.md) |
| wiki-service | [`Docs/architecture/services/wiki-service.md`](./Docs/architecture/services/wiki-service.md) |
| alert-service | [`Docs/architecture/services/alert-service.md`](./Docs/architecture/services/alert-service.md) |
| notification-service | [`Docs/architecture/services/notification-service.md`](./Docs/architecture/services/notification-service.md) |
| markdown-service | [`Docs/architecture/services/markdown-service.md`](./Docs/architecture/services/markdown-service.md) |

> 各服务文档权威、完整；子服务目录下的 `CLAUDE.md` 只是其**雷点摘要 + 局部导航**，详情永远以上表文档为准。

### API 参考
| 文档 | 路径 | 说明 |
|---|---|---|
| sheets API | [`Docs/architecture/api/sheets.md`](./Docs/architecture/api/sheets.md) | sheets HTTP 端点 / 鉴权 / 行状态机（认领·交付·解除·打回·贡献·进度）/ 权限矩阵 / 错误码 / CSV 列 |
| submit-extension API | [`Docs/architecture/api/submit-extension.md`](./Docs/architecture/api/submit-extension.md) | `POST /sheets/{id}/submit-batch` 程序化批量提交入口 · 双鉴权（服务端组件 service-token+UUID / 客户端 mod JWT）· 4 类典型场景 · reason 枚举 · 回执折叠策略 |
| parsing API | [`Docs/architecture/api/parsing.md`](./Docs/architecture/api/parsing.md) | `POST /parsing/litematic` 投影解析 + `POST /parsing/nbt` Create 蓝图解析 + 中文翻译 + ABC 架构 / `POST /sheets/from-items` 批量建表 |
| construction API | [`Docs/architecture/api/construction.md`](./Docs/architecture/api/construction.md) | `POST /v1/construction/report` 施工方块净放置上报（双通道：service-token 多玩家 / JWT[mod_id]）· 严格单源 · 归因三分支 · 切源两端点 · admin 设置/白名单 · **默认追踪器实现契约 C-1~C-10**（供 MCDR PR） · 归档/结算接入契约（D8） |
| scoring API | [`Docs/architecture/api/scoring.md`](./Docs/architecture/api/scoring.md) | POST /v1/scoring/credit·debit 批量记账（仅 service-token · append-only ledger · 幂等键 · 透支开关）+ GET /v1/scoring/ledger 多角色流水分页（player_uuid / 特权专用 account_id 过滤，迁移 0024）+ POST /v1/scoring/admin/adjust（**仅特权 JWT**，admin ≠ service-token）+ GET /v1/scoring/admin/players 玩家联想 + GET /v1/scoring/admin/balances 余额排名（积分管理面板双 tab + 余额行下钻流水抽屉）|
| worldmap API | [`Docs/architecture/api/worldmap.md`](./Docs/architecture/api/worldmap.md) | 全服共享地图雏形（迁移 0025 `worldmap` schema + 独立卷 `MAP_DATA_ROOT`）：MC 原生区块点亮上报 + 服务器 Anvil `.mca` 2D 表面渲染与金字塔 + 固定周期按最新时间覆盖 + 瓦片版本历史与回滚 + 公共/个人/共享标点严格隔离 + 鼠标悬停区块贡献者归属（零积分耦合、不同步生物雷达）|

---

## 6. 分布式 CLAUDE.md 体系

| 层级 | 位置 | 职责 | 维护方式 |
|---|---|---|---|
| 根 | `PCHSystem/CLAUDE.md`（本文件） | 全项目统一规范 | 手动 / `persistent-context` skill |
| 子服务 | `<Service>/CLAUDE.md` | 该服务雷点、关键要素、文档索引 | **`service-claude-md` skill** |

**新建 / 更新子服务 CLAUDE.md 时**：调用 `service-claude-md` skill（传入服务名，自动读取对应架构文档按统一模板生成或增量更新），**不要手写**。

**跨工具别名（AGENTS.md / `.agents`）**：CLAUDE.md 永远是唯一权威源。根、`Backend/`、`Frontend/`、`McdrPlugin/` 四处各挂同目录 `AGENTS.md → CLAUDE.md` 相对软链（AGENTS.md 是跨 AI 工具标准，Codex / Cursor / Copilot coding agent / Gemini CLI 新版直读它而不读 CLAUDE.md）；仓库根另有 `.agents → .claude` 索引软链。**修改只落 CLAUDE.md 本体，禁止另建内容副本**；子服务配套软链由 `service-claude-md` skill 在生成/更新时自动保障。

---

## 7. 当前任务状态

> 已完成的工作（按版本 / release 组织）见 [`CHANGELOG.md`](./CHANGELOG.md)——`[Unreleased]` 含最近迭代（submit-batch 批量端点、施工进度上报层迭代 1~3、积分层首批 credit/debit/ledger），`vX.Y.Z` 段含历史发版；具体雷点见各子服务 `CLAUDE.md` 与 [`Docs/architecture/`](./Docs/architecture/)。本节只列**未完成**项。

**待处理**：

- [ ] **玩家客户端 mod 相关命令** `!!PCH construction switch`（切上报源）/ `!!PCH mod-token`（JWT 出码流，复用 bind 双向短码范式）。**MCDR 默认方块追踪器已落地**（v0.9.0-rc.1：追踪器 + 按玩家路由 + `!!PCH construction join/leave/current` 命令，[`api/construction.md`](./Docs/architecture/api/construction.md) §5 C-1~C-10 已兑现）；后端 `get_construction_reporter` 双通道 + 加入施工 + 上报事件流水 + 按材料封顶均已就绪。
- [ ] **施工 switch-self local 的 mod_id 归属校验**（CR M-1，2026-07-27）：`POST /v1/construction/source/switch-self` mode=local 当前接受玩家声明的 `source_id`（mod_id）不校验归属（docstring + [`api/construction.md`](./Docs/architecture/api/construction.md) §6 已标注妥协）。**mod-token PR 必须兑现**：签发带 `mod_id` 的 JWT 时绑定 account，switch-self local 校验 `mod_id ∈ 该 account 已签发集`，防玩家冒充他人 mod。
- [x] ~~测试 flakiness 根治（CR M-2，2026-07-27）~~ **已修（2026-08-30，随 issue #80）**：实际根因是 `_svc_token` fixture 裸赋值 `deps._settings = get_settings()` 的 **service-token 顺序泄漏**（裸赋值换指针不经 monkeypatch 登记，teardown 不还原 → 先跑文件把运行时 token 永久换成 `"svc"`，construction 系顺序性 401），**非** TRUNCATE 死锁；13 个测试文件已改 `monkeypatch.setattr` 属性登记式（范式沉淀 `Backend/CLAUDE.md` RS-14），全量批跑 752 passed 恢复全绿。TRUNCATE 死锁疑点未再复现，若复现再按异步 fixture / `SET lock_timeout` 处理。
- [ ] **前端 `Identities.vue`**：账号下多 UUID 列表 + `active_uuid` 切换 UI 尚未实现（身份主锚升 account 级后规划，2026-07-19）。
- [ ] **后端拆分为 `user_service/` 等子目录**后，用 `service-claude-md` skill 生成各子服务 CLAUDE.md（当前 Backend 仍为单 CLAUDE.md 导航待拆分）。
- [ ] **wiki.js 纳入部署 + wiki 内容 git 仓 host 选型**（GitHub / Gitea / GitLab，未决；当前 compose 仅 postgres + backend，wiki.js 独立部署、不入本仓 compose）。
- [ ] **积分层后续**：`/me/scores` 汇总端点（JWT）、settle 编排（Calculator 链 + 归档 hook 接线）、玩家消耗积分端点（禁透支）、公开榜单。首批 credit/debit/ledger REST 端点 + 迁移 0024 + **积分管理面板**（前端 `/admin/scoring` 双 tab「积分流水/玩家积分」；后端 `admin/adjust` 仅特权 JWT + `admin/players` 联想 + `admin/balances` 余额排名 + `ADMIN_*` env 托管账号，见 [`api/scoring.md`](./Docs/architecture/api/scoring.md)）已落地。
- [ ] **拍板待确认参数**：积分 `k / α / β / r`、赛季周期等（见 [`architecture.md`](./Docs/architecture.md) §9）。

---

*最后更新：2026-08-30（issue #80 子物品生命周期修复：§7 CR M-2 测试 flakiness 待办闭环——实际根因为 service-token fixture 泄漏，非 TRUNCATE 死锁）*
