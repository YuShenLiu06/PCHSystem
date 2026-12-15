# parsing API 参考

> 投影文件解析子服务的 HTTP API 权威参考（`Backend/app/api/parsing.py`）。
> 相关：在线表格落点见 [`sheets.md`](./sheets.md)（`POST /sheets/from-items`）。
> HTTP 签名以运行时 `/openapi.json` 为准（`/docs` 可联调），本文档记录业务语义与雷点。

---

## 1. 流程概述

上传 Minecraft 投影文件（`.litematic` 或 Create 模组 `.nbt` 蓝图）→ 后端解析材料清单 → 翻译成中文 → 返回分组预览（**不落库、不持久化文件**）。前端预览确认后，按材料清单调 [`POST /sheets/from-items`](./sheets.md#51-表级) 生成在线表格（`mode` 默认 `lock`），随后即可走现成 sheets 协作流（认领·交付·解除·打回）。

**仅 Web 端**（MCDR 不参与上传）。解析无状态、零迁移、复用 `sheets` schema。

- `.litematic`：Litematica 投影格式（Schematic to Litematica 模组）。
- `.nbt`：Create 模组蓝图/structure 格式（标准 Minecraft structure NBT，兼容原版 `/structure save`）。

---

## 2. HTTP 端点

| 方法 | 路径 | 鉴权 | body | 成功 | 说明 |
|---|---|---|---|---|---|
| POST | `/parsing/batch` | `get_current_player`（JWT·Web） | `multipart/form-data`：`files`（1..N 个 `.litematic`/`.nbt`，可混合） | 200 `BatchParsedPreview` | 唯一解析端点：一次上传多文件 → 每文件独立预览。后端只解析不收 multiplier（详细契约见 §8） |
| POST | `/sheets/from-items` | `get_current_player` | `SheetFromItemsRequest{title, items[]}` | 201 `SheetDetail` | 批量建表 + 行（mode 默认 lock），透传 `registry_id`、翻译补名。详见 [`sheets.md`](./sheets.md) |

- 上限：`.litematic` ≤ `LITEMATIC_MAX_UPLOAD_BYTES`（默认 50MB，经 `.env` 可调）；`.nbt` ≤ `NBT_MAX_UPLOAD_BYTES`（默认 50MB，经 `.env` 可调）；`items` ≤ 2000（schema 限）。`/parsing/batch` 额外：文件数 ≤ `PARSING_BATCH_MAX_FILES`（默认 10）、全部文件字节之和 ≤ `PARSING_BATCH_TOTAL_MAX_BYTES`（默认 100MB，单文件 50MB 上限之上的整请求二次护栏）。
- 解析为 CPU 密集，跑在 `asyncio.to_thread`（RS-7，不阻塞事件循环）。
- 错误码（统一走 `/parsing/batch`，per-file 隔离——多数失败为 200 + 该项 `status="error"`）：
  - 401：未鉴权
  - 400：文件数 > `PARSING_BATCH_MAX_FILES`（整请求）
  - 413：全部文件字节之和 > `PARSING_BATCH_TOTAL_MAX_BYTES`（整请求）
  - 422：未提供 `files` 字段（FastAPI `field required`）
  - **200 + 该项 `status="error"`**：扩展名非法 / 空文件 / 单文件超 50MB / 解析失败（损坏或非投影 NBT）。`error` 为玩家可读中文文案，**不泄露内部异常**（如 NBT 键名）；其余文件不受影响、整批仍 200

---

## 3. 响应模型 `ParsedMaterialPreview`

```python
class PreviewMeta(BaseModel):
    filename: str
    schematic_name: str = ""
    author: str = ""
    region_count: int          # ≥0
    total_blocks: int          # ≥0（已放置、非空方块总数）
    total_volume: int          # ≥0（区域体积，按 |w|×|h|×|l| 求和）

class PreviewItem(BaseModel):
    item_id: str               # registry id（namespace:path），如 "create:item_vault"
    item_name: str             # 中文显示名；未命中翻译时回退为 item_id
    count: int                 # ≥0

class ParsedMaterialPreview(BaseModel):
    meta: PreviewMeta
    blocks: list[PreviewItem]          # 已放置方块（按数量降序）
    container_items: list[PreviewItem] # 容器内物品（vanilla Items 键）
    untranslated: list[str]            # 未找到中文翻译的 registry id（item_name 已回退为原 id）
```

---

## 4. 架构（ABC，可扩展）

```mermaid
flowchart TD
    A["上传 bytes"] --> B["MaterialParser (ABC)<br/>LitematicParser · NbtParser"]
    B --> C["ParsedMaterialList<br/>blocks + container_items + meta<br/>纯 registry id + count"]
    C --> D["ItemTranslator (ABC)<br/>LangJsonTranslator"]
    D --> E["PreviewItem<br/>item_id + item_name + count<br/>+ untranslated[]"]
    E --> F["前端预览 → 确认<br/>透传 registry_id"]
    F --> G["POST /sheets/from-items<br/>→ sheets 协作流"]
```

- `MaterialParser`（`parsers/base.py`）：文件字节 → 分组清单（**不翻译**）。换格式（`.schem` / `.nbt`）新增子类。
- `LitematicParser`（`parsers/litematic.py`）：通过 `nbtlib` 读取压缩数据，用 `litemapy` 解析方块状态与实体，用 NumPy 分片统计调色板索引。
- `NbtParser`（`parsers/nbt.py`）：基于 `nbtlib`（litemapy 同款 NBT 库，提升为直接依赖）解析 `.nbt`。NBT 二进制/gzip/tag 解码由 nbtlib 负责，本类只做 palette 查表 + 计数。
- `ItemTranslator`（`translators/base.py`）：registry id → 中文。换数据源（远端 lang / 手维护映射 / Crowdin）新增子类。
- **翻译器入口**（2026-07-09 重构）：路由层经 `app.services.translation.get_translator()` 取 `LangJsonTranslator.default()` 单例（共享模块，parsing 与 sheets 共用，消除 sheets→parsing 反向依赖）；`preview.py` 仍 re-export `get_default_translator` 向后兼容。
- `preview.build_preview`（`preview.py`）：编排 parser + translator → 预览条目 + 未翻译列表。
- 归一化：`normalize.py` 维护 `SKIP_BLOCKS`（air/水/岩浆/结构空）。R-6（剥离 BlockState properties）由 litemapy 的 `BlockState.id` 与 `.nbt` palette `Name` 天然满足。

### 4.1 解析规则

- **`.litematic`** 只预览材料，省去创建和逐格遍历可编辑三维区域的开销。按实际区域尺寸校验包围盒与 `BlockStates` 长度，从压缩数组分片计数。每片最多 262,144 个位置，单一区域也能并行。每个后端进程共享最多 4 条计数线程，单片或单核直接在当前工作线程处理。
  - 按 `BlockState.id` 合并不同属性并排除 `SKIP_BLOCKS`。全零切片按调色板第 0 项计数，这一项也可能是建筑材料。数量相同的材料按原先区域顺序及 `x, y, z` 首次访问顺序排列。
  - 容器继续读取方块实体的 `Items`，兼容 `Count` 与小写 `count`。
- **`.nbt`**（Create 蓝图/structure）：遍历 `blocks` 数组，按 `state` 索引 `palette` 取 `Name`（registry id，形如 `minecraft:stone`）。容器读 block entity 的 vanilla `Items` 键。跳过 `SKIP_BLOCKS`。

---

## 5. 翻译数据来源（S-1 已联网核实）

包内 `translators/lang/*.zh_cn.json`，`LangJsonTranslator.load_bundled_table()` 合并查表（候选 key：`block.<ns>.<path>` → `item.<ns>.<path>`）。

| 文件 | 来源 | 版本 | 校验 |
|---|---|---|---|
| `minecraft.zh_cn.json` | Mojang 资产索引 `5`（`resources.download.minecraft.net`，经 version manifest + asset index 取 `minecraft/lang/zh_cn.json`） | MC 1.20.1 | SHA1 核验，8200 keys |
| `create.zh_cn.json` | Create 模组 jar（Modrinth `LNytGWDc`）`assets/create/lang/zh_cn.json` | Create 6.0.8（1.20.1，2025-11-02） | jar 解包，3635 keys |

> **版本选择**：样例 `create:item_vault` / `create:packager` / `create:stock_link` 是 Create 0.6+「Post Production」物流方块，0.5.1.x lang 中不存在，故取 Create 6.0.8（1.20.1 最新）以全覆盖。
> 升级 MC/Create 版本时替换对应 JSON 即可（loader 无关，jar 内 lang 通用）。

---

## 6. 限制 / 已知近似

| 项 | 说明 | 扩展点 |
|---|---|---|
| **Create 自有存储** | `create:item_vault` 等 Create 仓储方块的内容**不走 vanilla `Items`**（走 Create 全局存储），其内容暂不可提取。普通箱子/木桶/漏斗的 `Items` 正常读取。**该限制对 `.litematic` 与 `.nbt` 均适用。** | 在 parser 内按 tile entity/block entity `id` 分派专用读取器（新增子模块） |
| **多部分方块计数** | 门/床/双层台阶两面共享 `.id`，被计为多块（如一扇门计 2） | `normalize.py` 的 `MERGE_RULES`（预留，形如 `{"minecraft:.*_door": 2}` ÷2 取整） |
| **MC 1.20.5+ 物品格式** | 组件化物品格式与经典 `{id, Count}` 不同 | 容器读取层按版本分派（当前覆盖经典格式） |
| **大文件内存** | 上传大小只限制压缩文件。解析时仍需在内存中读取解压后的 NBT | 批内逐文件处理，分片限制临时计数数组的大小 |
| **翻译未命中** | 三方/冷门方块可能无中文 | 预览返回 `untranslated[]`，`item_name` 回退 registry id；可补 mod lang JSON |

---

## 7. 文件清单

```text
Backend/app/services/parsing/
├── __init__.py
├── models.py                 # frozen dataclass：MaterialEntry / ParseMeta / ParsedMaterialList
├── normalize.py              # SKIP_BLOCKS / MERGE_RULES
├── preview.py                # build_preview 编排（get_default_translator 现为 app/services/translation.py 的 re-export）
├── parsers/
│   ├── base.py               # MaterialParser ABC
│   ├── litematic.py          # LitematicParser + LitematicParseError（litemapy）
│   ├── palette_counts.py     # NumPy 分片统计与同数量排序
│   └── nbt.py                # NbtParser + NbtParseError（nbtlib）
└── translators/
    ├── base.py               # ItemTranslator ABC
    ├── lang_json.py          # LangJsonTranslator + load_bundled_table + lang_key_candidates
    └── lang/
        ├── minecraft.zh_cn.json   # Mojang 1.20.1
        └── create.zh_cn.json      # Create 6.0.8（1.20.1）
```

- 路由：`app/api/parsing.py`；schema：`app/schemas/parsing.py`；配置：`app/core/config.py`（`litematic_max_upload_bytes` / `nbt_max_upload_bytes` / `parsing_batch_max_files` / `parsing_batch_total_max_bytes`）。
- 测试：`tests/test_parsing_unit.py`（parser + translator）、`tests/test_litematic_bulk.py`（与 litemapy 逐格结果对照及异常数据校验）、`tests/test_parsing_batch_api.py`（唯一端点 `/parsing/batch`：鉴权 + 错误码 + per-file 隔离 + 护栏 + 单文件 Create 蓝图 + 不泄漏 NBT 键）、`tests/test_sheets_from_items.py`（批量建表）。
- 测试件：`tests/fixtures/create_blueprint_sample.nbt`（Create 蓝图样例，132 非空方块，15 种，container 为空）。

---

## 8. 批量解析 `POST /parsing/batch`（issue #16）

**场景**：单一项目需建造 N 份同一投影，或由多个子投影组成——一次上传多个文件、每个设整数**倍数（建造份数）**，聚合为**单张项目表**。

**契约要点**：
- 请求：`multipart/form-data`，重复 `files` 字段（N 个 `.litematic`/`.nbt`，可混合）。
- 响应 `BatchParsedPreview{files: [BatchFilePreview]}`：每文件独立 `{filename, kind, status: "ok"|"error", preview: ParsedMaterialPreview | null, error: string | null}`。
- **per-file error isolation**：单文件解析失败仅该项 `status="error"` + 玩家可读中文文案（原始异常仅服务端日志），不中断整批（整批仍 200）。
- **后端不收 multiplier**：倍数是纯 UI 概念，前端聚合时应用（`Frontend/src/utils/batchAggregate.ts::aggregateItems`）——便于随时调倍数无需重新上传。
- 上传时依次检查扩展名、空文件、单文件大小和总大小。通过校验后，`asyncio.to_thread` 将整批工作移出事件循环。批内按上传顺序逐个解析，只有当前 `.litematic` 文件内的分片并行计数。

**前端聚合 → 生成单表**（`Frontend/src/views/parsing/BatchImport.vue`，**唯一解析视图**——原单文件页 `LitematicImport.vue` 已删）：展平各文件 `blocks` + `container_items`，按 `item_id`（registry id）分组求和 `count × 该文件倍数`，`item_name` 优先取已翻译名；**撞名消歧**（不同 item_id 译名相同时追加 ` ({item_id})`，防 from-items 重名 409）；一次 `POST /sheets/from-items` 生成单张项目表（方块与容器物品合并为单一材料清单）。聚合超过 2000 种时禁用生成。每文件材料表用 `el-table :max-height` 固定高度、内部滚动（嵌套滚动条，防大投影撑长整页）；`total_blocks` 显示改用公共 `formatQty`（个/组/盒）。

---

*2026-12-15（大投影按区域分片并行统计材料，接口格式不变）*

*2026-07-24（合并为单一端点：删除 `/parsing/litematic` + `/parsing/nbt`，`/parsing/batch` 成为唯一解析入口——单文件等价于批量 1 个文件；前端移除 `LitematicImport.vue`，`BatchImport.vue` 为唯一视图，`total_blocks` 显示改用公共 `formatQty`（个/组/盒），每文件材料表加 `max-height` 嵌套滚动）*

*2026-07-24（新增 `POST /parsing/batch` 批量解析 issue #16：多文件上传 + per-file 隔离 + 总大小/文件数护栏；后端只解析不收 multiplier，前端 `aggregateItems` 聚合倍数生成单表。DRY 重构两单文件 handler 抽出 `_parse_bytes_to_preview`/`_detect_kind`/`_friendly_parse_error`，行为不变）*

*2026-07-07（新增 POST /parsing/nbt：基于 nbtlib 解析 Create 蓝图/structure .nbt，复用 ParsedMaterialPreview + LangJsonTranslator；新增 NbtParser/NbtParseError 与 nbt_max_upload_bytes 配置）*
