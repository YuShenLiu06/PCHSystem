# 首页贡献 API

## `GET /me/contributions`

使用 `Authorization: Bearer <access_token>` 读取当前 Web 账号的贡献。缺少有效访问令牌时返回 `401`。

| 查询参数 | 类型 | 口径 |
| --- | --- | --- |
| `days` | 1–365 的整数 | `daily` 返回的北京时间自然日数，含今天。默认 `14`，年度贡献图可传 `365`。 |
| `day` | `YYYY-MM-DD` | 仅筛选该北京时间日期的 `activity`。省略时读取最近动态。 |

| 字段 | 类型 | 口径 |
| --- | --- | --- |
| `daily` | 数组 | 北京时间从今天往前共 `days` 个自然日，按日期升序排列。 |
| `daily[].day` | `YYYY-MM-DD` | 北京时间日期。 |
| `daily[].net_blocks` | 整数 | 按上报记录时间汇总当前账号已接受的施工净放置增量。保留负值，缺少增量时填 `0`。 |
| `daily[].activity_count` | 非负整数 | 当天可归因的活动数，每个项目的每种活动计一次。无活动时填 `0`。 |
| `materials` | 数组 | 当前账号贡献数量大于零的材料行，按清单行更新时间降序取前 6 条。同一时间按行 ID 降序。没有贡献时为空数组。 |
| `materials[].sheet_id` | 整数 | 材料所属清单 ID。 |
| `materials[].sheet_title` | 字符串 | 清单标题。 |
| `materials[].item_name` | 字符串 | 材料行名称。 |
| `materials[].quantity` | 正整数 | 锁定行取当前账号所属 UUID 的交付量，进度行合计当前账号各 UUID 在该行的贡献量。 |
| `materials[].row_updated_at` | ISO 8601 日期时间 | 材料清单行最后更新时间。行编辑和其他玩家的操作也可能刷新此时间。 |
| `activity` | 数组 | 每日每项目每种活动保留一条，以组内最新事件时间降序取至多 8 条。时间相同按项目 ID 降序、类型升序。 |
| `activity[].day` | `YYYY-MM-DD` | 北京时间日期。 |
| `activity[].kind` | 枚举 | `construction` 为已接受的施工上报，`materials` 为当前账号所属 UUID 在进度行的首次有记录交付，`joined` 为加入施工。 |
| `activity[].sheet_id` | 整数 | 活动所属清单 ID。 |
| `activity[].sheet_title` | 字符串 | 当前清单标题。 |

活动只计可归属到现存清单的记录。进度材料动态读取正贡献量对应的 `joined_at`。累计交付量可随后增加，锁定行的累计交付也会出现在 `materials`。无归属项目的已接受施工仍进入 `net_blocks`。

施工上报事件是展示用记录。事件写入失败时，首页统计可能小于或大于实际净放置量。核对项目施工总量以 `construction.placement_records` 为准。材料交付展示清单行当前累计值，不能从行更新时间推断个人最后一次交付时间。

HTTP 响应结构见 [OpenAPI 工件](../../../Backend/openapi.json)。

## `GET /me/project-progress`

使用 `Authorization: Bearer <access_token>` 批量读取 1 至 4 个项目的进度。通过重复的 `sheet_ids` 查询参数传入项目 ID，例如 `?sheet_ids=1&sheet_ids=2`。响应按请求顺序排列，重复 ID 只返回一次，已归档或不存在的项目省略。缺少有效访问令牌时返回 `401`。

| 字段 | 类型 | 口径 |
| --- | --- | --- |
| `sheet_id` | 整数 | 项目清单 ID。 |
| `status` | `collecting` 或 `constructing` | 项目当前阶段。 |
| `completed` | 非负整数 | 收集中取各顶层材料行的交付量。施工中取各注册名下所有账号的净放置量。每行或每个注册名均先将完成量限制在 0 到需求量之间，再求和。 |
| `required` | 非负整数 | 收集中合计顶层材料行的需求量。施工中按非空注册名合计材料需求，含子行。无目标时 `completed` 与 `required` 均为 `0`。 |
