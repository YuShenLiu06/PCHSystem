import threading

from mcdreforged.api.all import PluginServerInterface
from mcdreforged.api.command import Literal, Text, Integer, Float, QuotableText, GreedyText

from . import health, notifier, construction_tracker
from .commands import configure, _pch_root, _not_impl, _login, _status, _bind, _bind_consume
from .construction_commands import (
    _construction_status,
    _construction_join,
    _construction_leave,
    _construction_current,
)
from . import construction_commands as _construction_commands_module
from .config import PchSystemConfig
from .sheet_commands import (
    configure as sheet_configure,
    _sheet_root,
    _sheet_list_default,
    _sheet_list_flags,
    _sheet_view,
    _sheet_view_args,
    _sheet_quick,
    _submit_quick,
    _sheet_create,
    _sheet_rename,
    _sheet_delete,
    _sheet_advance_default,
    _sheet_advance_to_constructing,
    _sheet_advance_to_archived,
    _sheet_upsert,
    _sheet_set,
    _sheet_delrow,
    _sheet_addsub,
    _sheet_delsub,
    _sheet_setsub,
    _sheet_claim,
    _sheet_deliver,
    _sheet_done,
    _sheet_progress,
    _sheet_release,
    _sheet_reject,
    _sheet_notify_list,
    _sheet_submit_oneclick,
    _sheet_addhand,
    _sheet_setreg,
    _sheet_manager_list,
    _sheet_manager_add,
    _sheet_manager_remove,
    _sheet_submitchest,
    _sheet_submitchest_coords,
    _submitc_oneclick,
    _submitc_coords,
    _submitc_quick,
)

CONFIG: PchSystemConfig = PchSystemConfig()

# notifier 后台线程停止位：每次 on_load 新建一个，避免 reload 时老循环未退出
# 期间与新循环双循环重复投递（on_unload set 老实例，on_load 用全新实例启动）。
_notifier_stop: threading.Event = threading.Event()

# construction_tracker 后台线程停止位（镜像 _notifier_stop，RS-6）：每次 on_load 重置，
# 避免 reload 时老循环未退出期间与新循环双写 stats 差值 / 重复上报。
_construction_stop: threading.Event = threading.Event()


def on_load(serv: PluginServerInterface, prev):
    global CONFIG, _notifier_stop, _construction_stop
    CONFIG = serv.load_config_simple("config.json", target_class=PchSystemConfig)
    configure(CONFIG)
    sheet_configure(CONFIG)
    notifier.configure(CONFIG)
    construction_tracker.configure(CONFIG)
    _construction_commands_module.configure(CONFIG)
    _register_commands(serv)

    # 事件监听（S-1：https://docs.mcdreforged.com/zh-cn/latest/plugin_dev/event.html）
    serv.register_event_listener("mcdr.player_joined", notifier.on_player_joined)
    serv.register_event_listener("mcdr.player_left", notifier.on_player_left)
    serv.register_event_listener("mcdr.server_stop", notifier.on_server_stop)

    # 兜底：若服务端已启动，用 rcon 'list' 初始化当前在线玩家（重启插件时补齐集合）
    notifier.init_online_from_rcon(serv)

    # 启动通知轮询后台线程（RS-6：@new_thread 卸载阻塞，禁 schedule_task）。
    # 每次用全新 Event，避免 reload 时老循环未退出与新循环双循环重复投递。
    _notifier_stop = threading.Event()
    _start_notifier(serv)
    # 前后端可达性自检（RS-6：@new_thread 后台线程，best-effort 不阻塞 on_load）。
    _start_health_check(serv)
    # 施工进度默认追踪器（RS-6：@new_thread 后台循环，读 stats 差值 + HTTP 上报）。
    # 每次用全新 Event，避免 reload 时老循环未退出与新循环双写 baseline。
    _construction_stop = threading.Event()
    _start_construction_tracker(serv)
    serv.logger.info("PCH System loaded (commands under !!PCH, sheets + notifier + construction)")
    # 打印实际生效的轮询参数，便于部署后从日志确认（防 example/默认值漂移被静默吞掉）
    serv.logger.info(
        "notifier poll interval = %ss (max_per_poll = %s)",
        CONFIG.notify_poll_interval_seconds,
        CONFIG.notify_max_per_poll,
    )


def on_unload(serv: PluginServerInterface):
    # 停止 notifier / construction_tracker 后台线程
    _notifier_stop.set()
    _construction_stop.set()


def _start_notifier(serv: PluginServerInterface):
    from mcdreforged.api.decorator import new_thread

    @new_thread('pch_sheet_notifier')
    def _loop():
        notifier.run(serv, CONFIG, _notifier_stop)

    _loop()


def _start_health_check(serv: PluginServerInterface):
    # 前后端可达性自检：@new_thread fire-and-forget，best-effort 不阻塞 on_load（RS-6）。
    # 镜像 _start_notifier；探针吞所有异常，reload 不炸。
    from mcdreforged.api.decorator import new_thread

    @new_thread('pch_health_check')
    def _check():
        health.run_console_check(serv, CONFIG)

    _check()


def _start_construction_tracker(serv: PluginServerInterface):
    # 施工进度默认追踪器后台循环（RS-6：@new_thread 卸载阻塞 HTTP + stats I/O）。
    # 镜像 _start_notifier；construction_tracker.run 内部含 while not stop_event.is_set()
    # 循环，按 flush_interval 节流，异常吞并继续下一轮（reload 不炸）。
    from mcdreforged.api.decorator import new_thread

    @new_thread('pch_construction')
    def _loop():
        construction_tracker.run(serv, CONFIG, _construction_stop)

    _loop()


def _register_commands(server: PluginServerInterface):
    # 命令树 API 已联网核实（MCDR 2.15.x）：
    # https://docs.mcdreforged.com/zh-cn/latest/plugin_dev/command.html
    # QuotableText 用于允许带空格的标题/物品名（玩家可 "我的 表格"）
    root = (
        Literal("!!PCH")
        .runs(_pch_root)
        .then(Literal("login").runs(_login))
        .then(Literal("status").runs(_status))
        .then(Literal("bind")
            .runs(_bind)
            .then(Text("code").runs(_bind_consume)))
        .then(
            Literal("submit")
            .then(Literal("hand").then(Text("project").runs(_not_impl("submit hand"))))
            .then(
                Text("project")
                .then(Integer("x").then(Integer("y").then(Integer("z").runs(_not_impl("submit box")))))
            )
        )
        .then(
            Literal("project")
            .then(Literal("list").runs(_not_impl("project list")))
            .then(Text("project_id").then(Literal("info").runs(_not_impl("project info"))))
        )
        .then(Literal("score").runs(_not_impl("score")))
        .then(Literal("rank").runs(_not_impl("rank")))
        .then(
            Literal("title")
            .then(Literal("list").runs(_not_impl("title list")))
            .then(Text("title_id").then(Literal("set").runs(_not_impl("title set"))))
        )
        .then(Literal("info").runs(_not_impl("info")))
        # === sheets 子命令树（service-token + X-Player-UUID 代玩家写）===
        .then(
            Literal("sheet")
            .runs(_sheet_root)
            # 表级
            .then(
                Literal("list")
                .runs(_sheet_list_default)                 # !!PCH sheet list → 进行中，参与优先
                .then(Text("flags").runs(_sheet_list_flags))  # !!PCH sheet list <flags...>
            )
            .then(
                Literal("view").then(
                    Integer("sheet_id")
                    .runs(_sheet_view)  # !!PCH sheet view <id> → 第 1 页无搜索
                    .then(GreedyText("args").runs(_sheet_view_args))  # <id> [-p N] [-s kw] / 裸页码
                )
            )
            .then(Literal("last").runs(_sheet_quick))  # !!PCH sheet last → 快速重开上次
            .then(Literal("create").then(QuotableText("title").runs(_sheet_create)))
            .then(
                Literal("rename")
                .then(Integer("sheet_id").then(QuotableText("title").runs(_sheet_rename)))
            )
            .then(Literal("delete").then(Integer("sheet_id").runs(_sheet_delete)))
            # 阶段流转（owner/admin）：advance <sheet_id> [constructing|archived]
            # 字面量目标对齐 add/set 风格；Literal 不进 ctx，故三回调各自硬编码 to
            # （S-1：https://docs.mcdreforged.com/en/latest/plugin_dev/command.html §Context）
            .then(
                Literal("advance")
                .then(
                    Integer("sheet_id")
                    .runs(_sheet_advance_default)  # 缺省 to：后端按状态机默认推进
                    .then(Literal("constructing").runs(_sheet_advance_to_constructing))
                    .then(Literal("archived").runs(_sheet_advance_to_archived))
                )
            )
            # 行级 upsert：add / set 同端点，mode 可选（默认 lock；字面量 lock|progress），sort 可选
            # mode 由分支闭包烘入（MCDR Literal 不入 ctx，S-1：
            # https://docs.mcdreforged.com/en/latest/code_references/command.html §Literal）
            .then(
                Literal("add")
                .then(
                    Integer("sheet_id")
                    .then(
                        QuotableText("item")
                        .then(
                            Integer("need").runs(lambda s, c: _sheet_upsert(s, c, mode=0))
                            .then(
                                Literal("lock").runs(lambda s, c: _sheet_upsert(s, c, mode=0))
                                .then(Integer("sort").runs(lambda s, c: _sheet_upsert(s, c, mode=0)))
                            )
                            .then(
                                Literal("progress").runs(lambda s, c: _sheet_upsert(s, c, mode=1))
                                .then(Integer("sort").runs(lambda s, c: _sheet_upsert(s, c, mode=1)))
                            )
                        )
                    )
                )
            )
            .then(
                Literal("set")
                .then(
                    Integer("sheet_id")
                    .then(
                        Integer("row_id")
                        .then(
                            Integer("need").runs(_sheet_set)
                            .then(Integer("sort").runs(_sheet_set))
                        )
                    )
                )
            )
            .then(
                Literal("delrow")
                .then(Integer("sheet_id").then(Integer("row_id").runs(_sheet_delrow)))
            )
            # 子物品（issue #19）：addsub 建子行 / delsub 删子行 / setsub 改子行
            .then(
                Literal("addsub")
                .then(
                    Integer("sheet_id")
                    .then(
                        Integer("parent_row_id")
                        .then(
                            # mode 由分支闭包烘入（MCDR Literal 不入 ctx，S-1：
                            # https://docs.mcdreforged.com/en/latest/code_references/command.html §Literal）
                            # Float.at_min(0) 输入层挡负数；回调 guard 挡 0（业务要 > 0）
                            Float("qty_per_unit").at_min(0)
                            .runs(lambda s, c: _sheet_addsub(s, c, mode=None))
                            .then(
                                Literal("lock").runs(lambda s, c: _sheet_addsub(s, c, mode=0))
                                .then(Integer("sort").runs(lambda s, c: _sheet_addsub(s, c, mode=0)))
                            )
                            .then(
                                Literal("progress").runs(lambda s, c: _sheet_addsub(s, c, mode=1))
                                .then(Integer("sort").runs(lambda s, c: _sheet_addsub(s, c, mode=1)))
                            )
                        )
                    )
                )
            )
            .then(
                Literal("delsub")
                .then(Integer("sheet_id").then(Integer("row_id").runs(_sheet_delsub)))
            )
            .then(
                Literal("setsub")
                .then(
                    Integer("sheet_id")
                    .then(
                        Integer("row_id")
                        .then(
                            # mode 由分支闭包烘入（同 addsub）；setsub 裸分支 mode=None=不改 mode
                            Float("qty_per_unit").at_min(0)
                            .runs(lambda s, c: _sheet_setsub(s, c, mode=None))
                            .then(
                                Literal("lock").runs(lambda s, c: _sheet_setsub(s, c, mode=0))
                                .then(Integer("sort").runs(lambda s, c: _sheet_setsub(s, c, mode=0)))
                            )
                            .then(
                                Literal("progress").runs(lambda s, c: _sheet_setsub(s, c, mode=1))
                                .then(Integer("sort").runs(lambda s, c: _sheet_setsub(s, c, mode=1)))
                            )
                        )
                    )
                )
            )
            # 一键提交：扫背包匹配行批量上报（纯申报，不清背包）
            .then(
                Literal("submit")
                .then(Integer("sheet_id").runs(_sheet_submit_oneclick))
            )
            # 箱子提交（issue #48）：准星检测 / 坐标模式
            .then(
                Literal("submitchest")
                .then(
                    Integer("sheet_id")
                    .runs(_sheet_submitchest)  # 准星检测
                    .then(
                        Integer("x").then(
                            Integer("y").then(
                                Integer("z").runs(_sheet_submitchest_coords)
                            )
                        )
                    )
                )
            )
            # 手持物品建行：registry_id 取自手持物，mode/sort 可选（沿用 add 节点模式）
            # mode 由分支闭包烘入（同 add，MCDR Literal 不入 ctx）
            .then(
                Literal("addhand")
                .then(
                    Integer("sheet_id")
                    .then(
                        Integer("need").runs(lambda s, c: _sheet_addhand(s, c, mode=0))
                        .then(
                            Literal("lock").runs(lambda s, c: _sheet_addhand(s, c, mode=0))
                            .then(Integer("sort").runs(lambda s, c: _sheet_addhand(s, c, mode=0)))
                        )
                        .then(
                            Literal("progress").runs(lambda s, c: _sheet_addhand(s, c, mode=1))
                            .then(Integer("sort").runs(lambda s, c: _sheet_addhand(s, c, mode=1)))
                        )
                    )
                )
            )
            # 改行 registry_id：按行号定位，registry_id 可选（缺省读手持物品）；
            # QuotableText 允许带空格（实际 registry_id 无空格，但保持一致）
            .then(
                Literal("setreg")
                .then(
                    Integer("sheet_id")
                    .then(
                        Integer("row_id")
                        .runs(_sheet_setreg)
                        .then(QuotableText("registry_id").runs(_sheet_setreg))
                    )
                )
            )
            # 协作
            .then(
                Literal("claim")
                .then(Integer("sheet_id").then(Integer("row_id").runs(_sheet_claim)))
            )
            .then(
                Literal("deliver")
                .then(
                    Integer("sheet_id")
                    .then(Integer("row_id").then(Integer("qty").runs(_sheet_deliver)))
                )
            )
            .then(
                Literal("done")
                .then(Integer("sheet_id").then(Integer("row_id").runs(_sheet_done)))
            )
            .then(
                Literal("progress")
                .then(
                    Integer("sheet_id")
                    .then(Integer("row_id").then(Integer("delivered_qty").runs(_sheet_progress)))
                )
            )
            .then(
                Literal("release")
                .then(Integer("sheet_id").then(Integer("row_id").runs(_sheet_release)))
            )
            .then(
                Literal("reject")
                .then(Integer("sheet_id").then(Integer("row_id").runs(_sheet_reject)))
            )
            # 通知
            .then(Literal("notify").then(Literal("list").runs(_sheet_notify_list)))
            # 协管员（manager，迁移 0014）
            .then(
                Literal("manager")
                .then(
                    Integer("sheet_id")
                    .runs(_sheet_manager_list)
                    .then(Literal("list").runs(_sheet_manager_list))
                    .then(
                        Literal("add")
                        .then(QuotableText("player_name").runs(_sheet_manager_add))
                    )
                    .then(
                        Literal("remove")
                        .then(QuotableText("player_name").runs(_sheet_manager_remove))
                    )
                )
            )
        )
        # === construction 子命令树（施工进度追踪器 + join/leave/current）===
        # Literal 不进 ctx，但 status/current/leave 是叶子字面量，回调不需 ctx 值
        # （S-1：command.html §Literal）；join 可带 Integer sheet_id（节点入 ctx）。
        .then(
            Literal("construction")
            .then(Literal("status").runs(_construction_status))
            .then(
                Literal("join")
                .runs(_construction_join)  # !!PCH construction join（无参：回显/引导）
                .then(Integer("sheet_id").runs(_construction_join))  # 显式 join
            )
            .then(Literal("leave").runs(_construction_leave))
            .then(Literal("current").runs(_construction_current))
        )
    )
    server.register_command(root)
    # sheet 是 !!PCH 的子命令（命令树内 Literal("sheet")），不在 !!help 单列；
    # 其子命令清单由 `!!PCH sheet` 根回调 _sheet_root 展示。文案只留系统名（issue 1/2）。
    server.register_help_message("!!PCH", "黄皮子积分系统")

    # !!sheet 快捷别名根（第二根：无 !!PCH 前缀）
    # S-1：多根注册是 MCDR 标准用法（已联网核实 basic.html）
    sheet_alias = (
        Literal("!!sheet")
        .runs(_sheet_quick)                              # !!sheet → 重开上次
        .then(
            Integer("sheet_id")
            .runs(_sheet_view)    # !!sheet <id> → 直开（第 1 页无搜索）
            .then(GreedyText("args").runs(_sheet_view_args))  # !!sheet <id> [-p N] [-s kw]
        )
    )
    server.register_command(sheet_alias)
    server.register_help_message("!!sheet", "快速打开上次查看的表格；!!sheet <id> 直达")

    # !!submit 快捷别名根（第三根：一键提交；S-1 多根注册已核实）
    submit_alias = (
        Literal("!!submit")
        .runs(_submit_quick)                                     # !!submit → 重开上次并提交
        .then(Integer("sheet_id").runs(_sheet_submit_oneclick))  # !!submit <id> → 指定表
    )
    server.register_command(submit_alias)
    server.register_help_message("!!submit", "一键提交背包材料：!!submit 重开上次表格；!!submit <编号> 指定表格")

    # !!submitc 快捷别名根（第四根：箱子提交；issue #48）
    # 三段式镜像 !!submit：无参→重开上次+准星 / <id>→指定表+准星 / <id> <x y z>→坐标模式
    submitc_alias = (
        Literal("!!submitc")
        .runs(_submitc_quick)                                     # !!submitc → 重开上次 + 准星
        .then(
            Integer("sheet_id")
            .runs(_submitc_oneclick)                              # !!submitc <id> → 指定表 + 准星
            .then(
                Integer("x").then(
                    Integer("y").then(
                        Integer("z").runs(_submitc_coords)       # !!submitc <id> <x y z> → 坐标模式
                    )
                )
            )
        )
    )
    server.register_command(submitc_alias)
    server.register_help_message("!!submitc", "箱子一键提交：!!submitc 准星检测；!!submitc <编号> [x y z] 指定表格")
