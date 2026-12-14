"""notifier 单测：在线玩家字典维护、rcon 'list' 解析、deliver_for_player 投递+ack。"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(__file__))
import tests  # noqa: F401,E402

import pch_system.notifier as notifier  # noqa: E402
from pch_system.config import PchSystemConfig  # noqa: E402


def _cfg():
    c = PchSystemConfig()
    c.notify_poll_interval_seconds = 1.0
    c.notify_max_per_poll = 5
    return c


class RconParseTest(unittest.TestCase):
    def test_parse_normal(self):
        raw = "There are 2 of a max 20 players online: Alice, Bob"
        self.assertEqual(notifier._parse_rcon_list(raw), ["Alice", "Bob"])

    def test_parse_single(self):
        raw = "There are 1 of a max 20 players online: Alice"
        self.assertEqual(notifier._parse_rcon_list(raw), ["Alice"])

    def test_parse_empty(self):
        raw = "There are 0 of a max 20 players online: "
        self.assertEqual(notifier._parse_rcon_list(raw), [])

    def test_parse_none(self):
        self.assertEqual(notifier._parse_rcon_list(""), [])
        self.assertEqual(notifier._parse_rcon_list(None), [])

    def test_parse_strips_whitespace(self):
        raw = "online:  Alice ,  Bob , "
        self.assertEqual(notifier._parse_rcon_list(raw), ["Alice", "Bob"])


class OnlineDictTest(unittest.TestCase):
    def setUp(self):
        # 每个测试前清空模块级 dict
        with notifier._online_lock:
            notifier._online_players.clear()

    def test_set_and_pop(self):
        notifier._set_online("Alice", "uuid-a")
        self.assertEqual(notifier._snapshot_online(), {"Alice": "uuid-a"})
        notifier._pop_online("Alice")
        self.assertEqual(notifier._snapshot_online(), {})

    def test_pop_missing_no_error(self):
        notifier._pop_online("Nobody")  # 不应抛

    def test_snapshot_is_copy(self):
        notifier._set_online("Alice", "uuid-a")
        snap = notifier._snapshot_online()
        snap["Alice"] = "mutated"
        # 原字典不受影响
        self.assertEqual(notifier._snapshot_online()["Alice"], "uuid-a")


class OnPlayerJoinedLeftTest(unittest.TestCase):
    def setUp(self):
        with notifier._online_lock:
            notifier._online_players.clear()

    def test_joined_adds_uuid(self):
        server = mock.Mock()
        notifier.on_player_joined(server, "Alice", info=object())
        self.assertIn("Alice", notifier._snapshot_online())

    def test_left_removes(self):
        notifier._set_online("Alice", "uuid-a")
        notifier.on_player_left(mock.Mock(), "Alice")
        self.assertNotIn("Alice", notifier._snapshot_online())

    def test_joined_delivers_pending(self):
        # joined 应立即拉一次 pending（补推离线堆积）
        notifier.configure(_cfg())
        server = mock.Mock()
        with mock.patch.object(notifier.sheet_client, "pending_notifications", return_value=[
            {"id": 1, "category": "sheet_claimed", "payload": {"actor_name": "B", "item_name": "i"}}
        ]):
            with mock.patch.object(notifier.sheet_client, "ack_notifications", return_value={}) as ack:
                notifier.on_player_joined(server, "Alice", info=object())
        # 应 tell 玩家 + 调一次 ack
        self.assertTrue(server.tell.called)
        ack.assert_called_once()
        # ack_notifications(cfg, uuid, ids) —— ids 是第三个位置参数
        args, _ = ack.call_args
        self.assertIn(1, args[2])


class InitFromRconTest(unittest.TestCase):
    def setUp(self):
        with notifier._online_lock:
            notifier._online_players.clear()

    def test_server_not_running_skips(self):
        server = mock.Mock()
        server.is_server_running.return_value = False
        notifier.init_online_from_rcon(server)
        server.rcon_query.assert_not_called()

    def test_parses_online_names(self):
        server = mock.Mock()
        server.is_server_running.return_value = True
        server.rcon_query.return_value = "There are 2 of a max 20 players online: Alice, Bob"
        notifier.init_online_from_rcon(server)
        snap = notifier._snapshot_online()
        self.assertIn("Alice", snap)
        self.assertIn("Bob", snap)

    def test_rcon_none_skips(self):
        server = mock.Mock()
        server.is_server_running.return_value = True
        server.rcon_query.return_value = None
        notifier.init_online_from_rcon(server)
        self.assertEqual(notifier._snapshot_online(), {})


class DeliverForPlayerTest(unittest.TestCase):
    def setUp(self):
        with notifier._online_lock:
            notifier._online_players.clear()

    def test_tells_each_notification_then_acks(self):
        notifier.configure(_cfg())
        server = mock.Mock()
        items = [
            {"id": 1, "category": "sheet_claimed", "payload": {"actor_name": "B", "item_name": "i"}},
            {"id": 2, "category": "sheet_done", "payload": {"actor_name": "B", "item_name": "j"}},
        ]
        with mock.patch.object(notifier.sheet_client, "pending_notifications", return_value=items):
            with mock.patch.object(notifier.sheet_client, "ack_notifications", return_value={}) as ack:
                notifier._deliver_for_player(server, "Alice", "uuid-a", _cfg())
        self.assertEqual(server.tell.call_count, 2)
        ack.assert_called_once()
        args, _ = ack.call_args
        self.assertEqual(sorted(args[2]), [1, 2])

    def test_empty_list_does_nothing(self):
        notifier.configure(_cfg())
        server = mock.Mock()
        with mock.patch.object(notifier.sheet_client, "pending_notifications", return_value=[]):
            with mock.patch.object(notifier.sheet_client, "ack_notifications") as ack:
                notifier._deliver_for_player(server, "Alice", "uuid-a", _cfg())
        server.tell.assert_not_called()
        ack.assert_not_called()

    def test_network_failure_silent_returns_false(self):
        # pending 返回 None（网络失败）→ 不 tell、不 ack、不抛、返回 False
        notifier.configure(_cfg())
        server = mock.Mock()
        with mock.patch.object(notifier.sheet_client, "pending_notifications", return_value=None):
            with mock.patch.object(notifier.sheet_client, "ack_notifications") as ack:
                result = notifier._deliver_for_player(server, "Alice", "uuid-a", _cfg())
        self.assertFalse(result)
        server.tell.assert_not_called()
        ack.assert_not_called()

    def test_empty_list_returns_true(self):
        # pending 返回空 list（HTTP 成功但无通知）→ 返回 True
        notifier.configure(_cfg())
        server = mock.Mock()
        with mock.patch.object(notifier.sheet_client, "pending_notifications", return_value=[]):
            result = notifier._deliver_for_player(server, "Alice", "uuid-a", _cfg())
        self.assertTrue(result)

    def test_success_returns_true(self):
        notifier.configure(_cfg())
        server = mock.Mock()
        with mock.patch.object(notifier.sheet_client, "pending_notifications", return_value=[
            {"id": 1, "category": "sheet_claimed", "payload": {"actor_name": "B", "item_name": "i"}}
        ]):
            with mock.patch.object(notifier.sheet_client, "ack_notifications", return_value={}):
                result = notifier._deliver_for_player(server, "Alice", "uuid-a", _cfg())
        self.assertTrue(result)

    def test_ack_failure_does_not_raise(self):
        notifier.configure(_cfg())
        server = mock.Mock()
        with mock.patch.object(notifier.sheet_client, "pending_notifications", return_value=[
            {"id": 1, "category": "sheet_claimed", "payload": {"actor_name": "B", "item_name": "i"}}
        ]):
            with mock.patch.object(notifier.sheet_client, "ack_notifications", return_value=None):
                # 不应抛
                notifier._deliver_for_player(server, "Alice", "uuid-a", _cfg())
        self.assertTrue(server.tell.called)

    def test_ack_http_error_does_not_raise(self):
        # ack 返回 HttpError（如 body 契约偏差致 422）→ 不抛、tell 仍发生、留 warning。
        # 回归用例：曾因 ack body 缺 player_uuid 致 422，delivered_at 永不置位 → 通知刷屏。
        notifier.configure(_cfg())
        server = mock.Mock()
        http_err = notifier.sheet_client.HttpError(status=422, detail="player_uuid missing")
        with mock.patch.object(notifier.sheet_client, "pending_notifications", return_value=[
            {"id": 1, "category": "sheet_claimed", "payload": {"actor_name": "B", "item_name": "i"}}
        ]):
            with mock.patch.object(notifier.sheet_client, "ack_notifications", return_value=http_err):
                # 不应抛
                notifier._deliver_for_player(server, "Alice", "uuid-a", _cfg())
        self.assertTrue(server.tell.called)


class RunBackoffTest(unittest.TestCase):
    """run() 退避状态机：连续网络失败 → 指数增大间隔 + server.logger 提示；恢复 → 重置。"""

    def setUp(self):
        with notifier._online_lock:
            notifier._online_players.clear()

    def test_backoff_increases_interval_and_logs_transitions(self):
        notifier.configure(_cfg())
        notifier._set_online("Alice", "uuid-a")

        server = mock.Mock()
        server.is_server_running.return_value = True

        # 3 iterations: fail, fail, success → then stop
        pending_returns = [None, None, []]
        wait_returns = [False, False, False, True]

        with mock.patch.object(notifier.sheet_client, "pending_notifications", side_effect=pending_returns):
            with mock.patch.object(notifier.sheet_client, "ack_notifications"):
                stop_event = mock.Mock()
                stop_event.is_set.return_value = False
                stop_event.wait.side_effect = wait_returns
                notifier.run(server, _cfg(), stop_event)

        # 进入退避时 warning 一次
        server.logger.warning.assert_called_once()
        warning_msg = server.logger.warning.call_args[0][0]
        self.assertIn("后端不可达", warning_msg)
        # 恢复时 info 一次
        server.logger.info.assert_called_once()
        info_msg = server.logger.info.call_args[0][0]
        self.assertIn("恢复", info_msg)

        # 验证间隔递增：1.0(base) → 2.0(2^1) → 4.0(2^2) → 1.0(recovered)
        intervals = [call.args[0] for call in stop_event.wait.call_args_list]
        self.assertAlmostEqual(intervals[0], 1.0)
        self.assertAlmostEqual(intervals[1], 2.0)
        self.assertAlmostEqual(intervals[2], 4.0)
        self.assertAlmostEqual(intervals[3], 1.0)

    def test_no_online_players_does_not_trigger_backoff(self):
        notifier.configure(_cfg())
        server = mock.Mock()
        server.is_server_running.return_value = True

        with mock.patch.object(notifier.sheet_client, "pending_notifications") as pending:
            stop_event = mock.Mock()
            stop_event.is_set.return_value = False
            stop_event.wait.side_effect = [False, True]
            notifier.run(server, _cfg(), stop_event)

        # 无在线玩家 → 不调 HTTP、不触发退避日志
        pending.assert_not_called()
        server.logger.warning.assert_not_called()

    def test_presence_reported_on_join_left_and_server_stop(self):
        notifier.configure(_cfg())
        server = mock.Mock()
        server.is_server_running.return_value = True

        with (
            mock.patch.object(notifier.client, "report_server_presence", return_value=True) as report,
            mock.patch.object(notifier.sheet_client, "pending_notifications", return_value=[]),
        ):
            notifier.on_player_joined(server, "Alice", None)
            notifier.on_player_left(server, "Alice")
            notifier.on_server_stop(server, 0)

        calls = [
            (c.args[1], c.kwargs.get("server_running"))
            for c in report.call_args_list
        ]
        self.assertEqual(calls, [(1, True), (0, True), (0, False)])

    def test_refresh_online_count_prefers_rcon_list_and_falls_back_to_dict(self):
        notifier._set_online("Alice", "u1")
        server = mock.Mock()
        server.is_server_running.return_value = True
        server.rcon_query.return_value = "There are 2 of a max 20 players online: Alice, Bob"
        self.assertEqual(notifier._refresh_online_count_from_rcon(server), 2)

        # RCON 不可用时回退内存字典数量
        server.rcon_query.return_value = None
        self.assertEqual(notifier._refresh_online_count_from_rcon(server), 1)


if __name__ == "__main__":
    unittest.main()
