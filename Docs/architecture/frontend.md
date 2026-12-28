<!-- omit in toc -->
# 前端文档：Web 后台（Vue 3 + Element Plus）

> **统一总览**：[`../architecture.md`](../architecture.md) §5
> **对接后端**：所有 REST API 见 [`services/`](./services/) 各服务文档

---

- [1. 定位与技术栈](#1-%E5%AE%9A%E4%BD%8D%E4%B8%8E%E6%8A%80%E6%9C%AF%E6%A0%88)
- [2. 页面模块地图（与后端服务对应）](#2-%E9%A1%B5%E9%9D%A2%E6%A8%A1%E5%9D%97%E5%9C%B0%E5%9B%BE%E4%B8%8E%E5%90%8E%E7%AB%AF%E6%9C%8D%E5%8A%A1%E5%AF%B9%E5%BA%94)
- [3. 关键交互流程](#3-%E5%85%B3%E9%94%AE%E4%BA%A4%E4%BA%92%E6%B5%81%E7%A8%8B)
  - [3.1 立项（上传 .litematic）](#31-%E7%AB%8B%E9%A1%B9%E4%B8%8A%E4%BC%A0-litematic)
  - [3.2 绑定确认（双向流程）](#32-%E7%BB%91%E5%AE%9A%E7%A1%AE%E8%AE%A4%E5%8F%8C%E5%90%91%E6%B5%81%E7%A8%8B)
  - [3.3 协管员管理（三层 RBAC）](#33-%E5%8D%8F%E7%AE%A1%E5%91%98%E7%AE%A1%E7%90%86%E4%B8%89%E5%B1%82-rbac)
  - [3.4 告警处理](#34-%E5%91%8A%E8%AD%A6%E5%A4%84%E7%90%86)
- [4. 鉴权与路由守卫](#4-%E9%89%B4%E6%9D%83%E4%B8%8E%E8%B7%AF%E7%94%B1%E5%AE%88%E5%8D%AB)
- [5. 构建与部署](#5-%E6%9E%84%E5%BB%BA%E4%B8%8E%E9%83%A8%E7%BD%B2)
- [6. 风险与待确认](#6-%E9%A3%8E%E9%99%A9%E4%B8%8E%E5%BE%85%E7%A1%AE%E8%AE%A4)


## 1. 定位与技术栈

玩家在网页端查看自己的施工与交付记录、参与项目和查看地图。项目负责人管理材料和施工进度。管理员还可管理上报源和核对积分。

| 维度 | 选型 | 理由 |
|---|---|---|
| 框架 | **Vue 3**（Composition API） | 生态成熟、上手快 |
| UI 库 | **Element Plus** | 中文后台组件齐全（表格/表单/上传/对话框） |
| 构建 | Vite | 快速 HMR |
| 状态 | Pinia | Vue3 官方推荐 |
| 路由 | Vue Router + 守卫 | JWT 鉴权拦截 |
| HTTP | Axios + 拦截器 | 统一注入 token / 错误处理 |
| 图表 | ECharts（可选） | 榜单/进度可视化 |
| i18n | vue-i18n（中文为主） | — |

## 2. 页面模块地图（与后端服务对应）

```mermaid
flowchart LR
    subgraph 前端模块
        HOME[玩家首页]
        AUTH[身份管理]
        USER[玩家·账号管理]
        PROJ[项目管理]
        SCORE[提交·积分·榜单]
        TITLE[称号管理]
        WIKI[Wiki 同步日志]
        ALERT[告警中心]
        SYS[系统设置]
    end
    HOME -->|/me,/me/contributions| U
    HOME -->|/sheets,/v1/construction/me/*| P
    AUTH -->|/auth/*,/web-accounts/*,/bind/*| U[user-service]
    USER -->|/players,/web-accounts| U
    PROJ -->|/sheets/*,/sheets/{id}/managers| P[project-service]
    SCORE -->|/v1/scoring/*| S[scoring-service]
    TITLE -->|/titles/*| T[title-service]
    WIKI -->|/wiki/sync-log| W[wiki-service]
    ALERT -->|/alerts| A[alert-service]
    SYS -->|配置参数| S
```

| 模块 | 关键页面 | 对接服务 |
|---|---|---|
| 玩家首页 | `Me.vue` 显示游戏身份、当前施工、置顶或新项目、年度贡献日历和最近活动。账号设置与贡献明细按需打开。 | user-service、project-service |
| 身份管理 | `Login.vue`（密码登录）/ `Register.vue`（临时→永久）/ `BindConfirm.vue`（game_init 短码确认）/ `ClaimBind.vue`（web_init 挂接）/ `Home/AccountPanel.vue`（账号、游戏身份和昵称）/ `AuthExchange.vue`（token 兑换 + 临时/永久分流） | user-service |
| 玩家·账号 | 玩家列表、改名过户、白名单状态、Web 账号 | user-service |
| 项目管理 | 项目列表、立项（上传 `.litematic`）、材料清单、CSV 导出、状态流转、协管员管理（项目管理中授权或撤销，其他玩家可查看列表） | project-service |
| 提交·积分·榜单 | 积分管理 `ScoringAdmin.vue` 支持按玩家和时间筛选流水。选择玩家后，`ScoringBalances.vue` 按账号加载明细。管理员先[核对扣分](images/score-confirmation.png)或加分信息，再提交调整。 | scoring-service |
| 称号管理 | 称号梯度配置、玩家已解锁称号、前缀预览 | title-service |
| Wiki 同步 | 同步日志、失败重试 | wiki-service |
| 告警中心 | 告警队列、ack/resolve、转白名单复核 | alert-service |
| 系统设置 | 积分参数（k/α/β/r）、Service Token 管理 | scoring/title-service |
| 全服地图 | [公开标点前核对受众和坐标](images/waypoint-publication.png)。共享标点供全服发现和订阅，公共标点全服可见。管理员按当前维度渲染。历史清理使用已保存的全服规则，草稿有变更时须先保存或放弃。 | worldmap |

## 3. 关键交互流程

从根路径或密码登录进入 `/me`。登录前已有站内目标页时，登录后返回该页。顶栏昵称打开用户菜单，手机导航在左侧抽屉中。

| 玩家目标 | 入口与行为 |
| --- | --- |
| 继续施工 | 首页显示当前项目，点「进入项目」查看施工进度。退出施工需要确认。前端在提交前重新读取当前项目，发现项目已切换时中止。 |
| 看个人贡献 | 首页按北京时间展示过去 365 天的活跃记录。点击格子筛选当天，重复点击、按 Esc 或点“返回最近活动”取消。方向键可逐日和逐周移动，窄屏可横滑。详见[贡献接口](api/home.md)。 |
| 看活动 | 读取最近 8 条按日期、项目、类型去重的活动，再把同日同项目的动作合并为一行。默认展示 4 行，手机 3 行。未明确记录日期的材料不计入绿墙。 |
| 核对明细 | `/me?panel=contributions` 提供最近施工、材料交付、上报历史。打开明细才加载最近 50 条施工上报。材料链接用 `/sheets/:id?tab=materials` 直达清单，返回保留明细页签。 |
| 找项目 | 取 `/sheets?status=active` 中按创建时间倒序的前四项，宽度不超过 720 像素时默认两项。可搜索、排序并[置顶至多四项](api/home-pins.md)，按账号保存，清空后恢复新项目。点「全部项目」可搜索名称或查归档。材料支持名称、注册名和未完成筛选，施工图表按需加载。 |
| 看项目进度 | 首页通过 [批量进度接口](api/home.md) 读取可见项目。收集中按顶层材料交付量，施工中按注册名对应的方块净放置量。无目标时不显示百分比。 |
| 管理身份 | `/me?panel=account` 可修改昵称、绑定身份、展开复制 UUID、获取地图模组授权码和配置施工上报源。未绑定玩家的账号可浏览项目，不显示认领与加入施工操作。 |

首页和账号设置在浏览器中按游戏名请求 [MCHeads 的公开皮肤](https://mc-heads.net/)。仅使用 3 至 16 位英文字母、数字或下划线组成的名称，请求不携带站点来源页路径、本站令牌或离线 UUID。公开皮肤可能与离线服外观不同。名称不适用或图片加载失败时显示默认图标，保留身份文字。

### 3.1 立项（上传 .litematic）

```mermaid
sequenceDiagram
    participant L as 负责人
    participant F as frontend
    participant API as project-service
    L->>F: 输入标题，选择投影或蓝图
    F->>API: POST /parsing/batch
    API-->>F: 逐文件解析结果
    F->>L: 预览材料清单
    L->>F: 核对份数和数量，确认创建
    F->>API: POST /sheets/from-items
    API-->>F: 新项目详情
```

[移除文件后的建表清单](images/import-preview.png)只对应本次解析的文件。增删文件后需重新解析。施工图表按每种材料的需求和净放置量计算缺口，玩家占比仅以正净放置量为分母。

### 3.2 绑定确认（双向流程）

[登录页展开注册说明](images/login-help.png)时保留已填内容和登录后的目标页。绑定列表显示玩家名和当前身份，展开后可以复制 UUID。模组授权页会在手动生成前说明旧码失效。

```mermaid
sequenceDiagram
    participant P as 玩家
    participant M as MCDR
    participant W as Web
    participant API as user-service
    Note over P,API: game_init 方向（游戏发起）
    P->>M: !!PCH bind
    M->>API: POST /bind/token (service-token)
    API-->>M: short_code (6位短码)
    M-->>P: 显示短码
    P->>W: 访问 /bind/confirm，输入短码
    W->>API: POST /bind/confirm {short_code} (JWT)
    API-->>W: 绑定成功（player 挂接到当前 account）
    W-->>P: 成功提示，跳转 /me?panel=account
    Note over P,API: web_init 方向（Web 发起）
    W->>API: POST /bind/issue (JWT)
    API-->>W: short_code (6位短码)
    W-->>P: 显示短码
    P->>M: !!PCH bind <code>
    M->>API: POST /bind/consume {short_code} (service-token + X-Player-UUID)
    API-->>M: 绑定成功（当前 UUID 挂接到 account）
    M-->>P: 成功提示
    Note over W: 临时会话可凭永久账号凭据经 /bind/claim 挂接
```

**关键端点**：
- `POST /bind/token`（service-token，game_init 出码）
- `POST /bind/confirm`（JWT，消费 game_init 码）
- `POST /bind/issue`（JWT，web_init 出码）
- `POST /bind/consume`（service-token + X-Player-UUID，消费 web_init 码）
- `POST /bind/claim`（临时会话 JWT，凭永久账号凭据挂接）

**临时账号引导**（`isTemporaryAccount` getter → `Me.vue` 横幅）：
- 横幅显示「当前是临时账号」+「注册永久账号」/「绑定已有账号」按钮
- `AuthExchange.vue` 按 `is_temporary` 分流到 `/register` 或 `/me`

### 3.3 协管员管理（三层 RBAC）

**权限层级**（`useSheetDetail` composable）：
- **Tier A（canManage）**：表 owner 或 superuser（admin/owner）——高危操作（改名/删表/归档/授予撤销协管员）
- **Tier B（canEdit）**：Tier A ∨ 协管员（isManager）——常规写操作（增删改行/子物品/进度/解除/打回/进入施工）
- **isManager 判定**：`managers.some(m => m.member_uuids.some(u => viewer_uuids.includes(u)))`（同账号任一 UUID 继承）

**关键概念**：
- **viewer_uuids**：后端按当前查看者的 account 解析返回，= 同 account 所有 UUID（`auth store 绑定 UUIDs + 当前 UUID`）
- **account 级**：manager 与 owner 锚定 `web_account_id`，同账号任一 UUID 继承权限（R-5 一致）

**协管员管理**（`SheetEditor` 的「项目管理」或「协管员」入口）
- 项目所有者和全局管理员可以添加或撤销协管员。协管员可以退出自己的协管身份。其他玩家只能查看列表。
- [手机材料清单](images/sheet-collection.png)直接展示缺口。删除、打回或解除已有交付的认领前先说明影响。确认期间操作对象变化时，用户需重新核对。
- **授予流程**：玩家名联想（el-autocomplete 远程搜索）→ 选中后存 uuid → `POST /sheets/{id}/managers {player_uuid}`
- **撤销流程**：`DELETE /sheets/{id}/managers {web_account_id}`（self-revoke 需 `player.web_account_id is not null`）
- **权限矩阵**：详见 [`Docs/architecture/api/sheets.md`](./api/sheets.md) §7.1（M01-M26 全覆盖）

### 3.4 告警处理

- 告警中心列表（按 severity/status 过滤）→ 详情查看 evidence → ack/resolve / 转白名单复核。

## 4. 鉴权与路由守卫

- 路由守卫见 [router/index.ts](../../Frontend/src/router/index.ts)。公开入口为 `/auth` 和 `/login`。注册永久账号需要临时会话。未登录访问受保护页面时保留站内目标路径。
- Pinia 与 localStorage 保存令牌及当前玩家和账号。退出或切换身份时清空含查看者信息的项目详情缓存。
- [HTTP 拦截器](../../Frontend/src/utils/http.ts) 为受保护请求附上访问令牌，过期时尝试续签并重放一次。缺少活跃游戏身份或绑定已有账号时目标密码错误，由当前页面反馈，保留有效会话。
- 管理入口按 `auth.account.role` 展示。实际权限由后端 RBAC 判定。
- **三层 RBAC 详解**：见 §3.3 协管员管理

## 5. 构建与部署

- **开发**：`vite dev`（默认 :5173），代理 `/api` → `http://localhost:8000`（去 `/api` 前缀）。
- **生产**：`vite build` 产出 `Frontend/dist/` 纯静态文件，与后端同源避免 CORS（无 `VITE_*` 环境变量，同一份 dist 任意环境通用）。两条托管路径：
  - **容器内 web 服务（默认）**：compose `web` 服务（多阶段 `Frontend/Dockerfile`：node 构建 → nginx 托管）；`.env` 的 `COMPOSE_PROFILES=web` 激活、`WEB_PORT`（默认 5173，免 root + 对齐 `WEB_BASE_URL`）；nginx 反代 `/api/` → compose 服务名 `backend:8000`（配置权威源 `Frontend/nginx.conf`）。
  - **非容器**：宿主 nginx 托管 `Frontend/dist/` + 反代 `/api/` → `127.0.0.1:8000`（模板 `Deploy/Nginx/pchsystem.host.conf.example`）。
- history 路由模式需 nginx `try_files $uri $uri/ /index.html`；`proxy_pass` 末尾 `/` 必带以去 `/api` 前缀。
- `Frontend/` 变更时 `Scripts/update.sh` 自动重建 web 镜像（dist 烘焙进镜像，非 bind-mount）；web 禁用则走宿主 `npm run build`。
- 与 wiki.js（:3000）独立域名/端口，通过链接跳转。

## 6. 风险与待确认

| 项 | 说明 | 缓解 |
|---|---|---|
| 前端权限仅可见性 | 绕过前端直接调 API | **后端 RBAC 为准**，前端只控展示（R-9） |
| 大文件上传 | `.litematic` 较大 | 限制大小 + 分块/进度条 |
| 榜单实时性 | 高频刷新压力 | 轮询限频 / WebSocket（后续） |
| Token 存储 | localStorage 易 XSS | 配合 CSP + 输入转义缓解；后续若改 HttpOnly cookie 需重做鉴权链路（RS-4） |
| 参数误改 | 系统设置改坏积分参数 | 改前确认 + 审计日志 + 灰度 |

账号设置已支持查看多个游戏身份和绑定新身份。当前游戏身份由后端会话的 `active_uuid` 确定，网页尚未提供主动切换功能。
