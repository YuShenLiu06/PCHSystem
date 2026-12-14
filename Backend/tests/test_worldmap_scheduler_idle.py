"""全服地图调度器无人自动暂停与内存释放单元测试（纯内存，不依赖 DB）。"""
from __future__ import annotations

import asyncio
from datetime import timedelta

import pytest

from app.services.worldmap import anvil_renderer, mod_colors
from app.services.worldmap import service as wm_service


def test_scheduler_unknown_presence_keeps_running_for_compat():
    sched = wm_service.WorldMapScheduler(presence_ttl_seconds=180)
    assert sched.online_players is None
    assert sched.is_idle_paused is False
    assert sched.scheduler_state(True) == "running"
    assert sched.scheduler_state(False) == "disabled"


def test_scheduler_pauses_and_releases_memory_when_zero_players():
    # 先往 WebP 内存缓存和外置色表放入数据，验证无人时会被释放
    with anvil_renderer._WEBP_CACHE_LOCK:
        anvil_renderer._WEBP_CACHE["dummy-hash"] = b"RIFFwebp"
    mod_colors.default_resolver._colors["create:andesite_casing"] = (120, 120, 120)

    sched = wm_service.WorldMapScheduler(presence_ttl_seconds=180)
    changed = sched.update_server_presence(0, server_running=True)

    assert changed is True
    assert sched.online_players == 0
    assert sched.is_idle_paused is True
    assert sched.next_scheduled_at is None
    assert sched.scheduler_state(True) == "paused_no_players"
    assert len(anvil_renderer._WEBP_CACHE) == 0
    assert len(mod_colors.default_resolver._colors) == 0


def test_scheduler_pauses_when_server_stopped_even_with_nonzero_count():
    sched = wm_service.WorldMapScheduler(presence_ttl_seconds=180)
    sched.update_server_presence(3, server_running=True)
    assert sched.scheduler_state(True) == "running"

    changed = sched.update_server_presence(3, server_running=False)
    assert changed is True
    assert sched.online_players == 0
    assert sched.scheduler_state(True) == "paused_no_players"


def test_scheduler_ttl_expiry_auto_pauses():
    sched = wm_service.WorldMapScheduler(presence_ttl_seconds=60)
    sched.update_server_presence(2, server_running=True)
    assert sched.online_players == 2
    assert sched.scheduler_state(True) == "running"

    # 模拟超过 TTL 未收到新心跳（如 MC 服务器异常退出）
    sched._presence_updated_at = wm_service._now_utc() - timedelta(seconds=65)
    assert sched.online_players == 0
    assert sched.scheduler_state(True) == "paused_no_players"


def test_scheduler_loop_suspends_without_rendering_when_idle_and_resumes_on_join(monkeypatch):
    render_calls = 0

    async def _fake_render_cycle(*_args, **_kwargs):
        nonlocal render_calls
        render_calls += 1

    monkeypatch.setattr(wm_service, "run_render_cycle", _fake_render_cycle)

    async def _scenario() -> None:
        sched = wm_service.WorldMapScheduler(presence_ttl_seconds=180)
        sched.update_server_presence(0, server_running=True)
        sched.start()
        try:
            await asyncio.sleep(0.05)
            assert sched.is_idle_paused is True
            assert sched.next_scheduled_at is None
            assert render_calls == 0

            # 玩家进服：立刻唤醒并建立下次计划时间
            woke = sched.update_server_presence(1, server_running=True)
            assert woke is True
            await asyncio.sleep(0.05)
            assert sched.is_idle_paused is False
            assert sched.next_scheduled_at is not None

            # 玩家全部离开：立刻取消倒计时、重新休眠且不误触发渲染
            paused = sched.update_server_presence(0, server_running=True)
            assert paused is True
            await asyncio.sleep(0.05)
            assert sched.is_idle_paused is True
            assert sched.next_scheduled_at is None
            assert render_calls == 0
        finally:
            await sched.stop()

    asyncio.run(_scenario())


def test_note_player_activity_respects_explicit_zero_grace():
    sched = wm_service.WorldMapScheduler(presence_ttl_seconds=180)
    sched.update_server_presence(0, server_running=True)

    # 刚收到明确 0 人后的 10s 宽限期内不误唤醒
    sched.note_player_activity()
    assert sched.online_players == 0

    # 超过宽限期后收到真实区块上报，自动唤醒（防止 MCDR 断联导致长期卡休眠）
    sched._last_explicit_zero_at = wm_service._now_utc() - timedelta(seconds=15)
    sched.note_player_activity()
    assert sched.online_players == 1
    assert sched.scheduler_state(True) == "running"
