"""全服世界地图 API 与服务端 Anvil 渲染端到端集成测试。"""
from __future__ import annotations

import asyncio
import io
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from httpx import AsyncClient
from PIL import Image
from pydantic import ValidationError
from sqlalchemy import event, update

from app.core.config import get_settings
from app.core.db import async_session_factory, engine
from app.core.jwt import create_access_token
from app.models.user import Player, WebAccount
from app.models.worldmap import MapTile
from app.repositories import worldmap_repo
from app.schemas.worldmap import RegisteredEndpoint
from app.services.admin_account_service import sync_admin_account
from app.services.worldmap.service import run_render_cycle
from tests.conftest import seed_player_with_account
from tests.helpers.anvil_writer import (
    build_anvil_chunk_nbt,
    write_anvil_region_for_chunks,
)


def _write_test_world(
    world_root: Path,
    *,
    block_0_0: str = "minecraft:grass_block",
    ts_0_0: int | None = None,
    include_extra_chunk: bool = True,
) -> None:
    ts = ts_0_0 if ts_0_0 is not None else int(time.time())
    region_dir = world_root / "region"
    chunks = []
    # (0,0) 可变地块：用于验证定时按最新时间覆盖与版本回滚
    b0 = [[block_0_0] * 16 for _ in range(16)]
    h0 = [[70] * 16 for _ in range(16)]
    chunks.append((0, 0, build_anvil_chunk_nbt(0, 0, b0, h0), ts))

    # (1,0) 沙滩与海水
    b1 = [["minecraft:sand"] * 16 for _ in range(16)]
    h1 = [[58 if x < 8 else 66 for x in range(16)] for _ in range(16)]
    chunks.append((1, 0, build_anvil_chunk_nbt(1, 0, b1, h1, water_level=63), ts))

    if include_extra_chunk:
        # (3,0) 服务器里存在但玩家尚未点亮的区块（验证战争迷雾与 discover_from_world）
        b3 = [["minecraft:snow_block"] * 16 for _ in range(16)]
        h3 = [[84] * 16 for _ in range(16)]
        chunks.append((3, 0, build_anvil_chunk_nbt(3, 0, b3, h3), ts))

    write_anvil_region_for_chunks(region_dir, chunks)


def _waypoint_version(waypoint: dict) -> dict[str, str]:
    return {"If-Match": f'"{waypoint["content_hash"]}"'}


@contextmanager
def _capture_sql():
    queries = []

    def record_sql(conn, cursor, statement, parameters, context, executemany):
        queries.append(statement.lower())

    event.listen(engine.sync_engine, "before_cursor_execute", record_sql)
    try:
        yield queries
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", record_sql)


@pytest.mark.asyncio
async def test_worldmap_auth_guards(client: AsyncClient):
    # 未登录全部 401
    r = await client.get("/v1/map/worlds")
    assert r.status_code == 401

    r = await client.post(
        "/v1/map/sync/chunks",
        json={"dimension_key": "minecraft:overworld", "chunks": [{"cx": 0, "cz": 0}]},
    )
    assert r.status_code == 401

    # 普通玩家调 admin 接口 → 403
    alice_uuid, alice_auth = await seed_player_with_account("alice", role="user")
    r = await client.post("/v1/map/admin/render-now", headers={"Authorization": alice_auth})
    assert r.status_code == 403
    r = await client.patch(
        "/v1/map/settings",
        headers={"Authorization": alice_auth},
        json={"refresh_interval_seconds": 60},
    )
    assert r.status_code == 403

    # 白名单已移除玩家不能上报点亮区块，也不能通过 Web 接口创建标点 → 均 403
    async with async_session_factory() as s:
        await s.execute(
            update(Player)
            .where(Player.uuid == alice_uuid)
            .values(whitelist_state="removed")
        )
        await s.commit()

    r = await client.post(
        "/v1/map/sync/chunks",
        headers={"Authorization": alice_auth},
        json={"dimension_key": "overworld", "chunks": [{"cx": 0, "cz": 0}]},
    )
    assert r.status_code == 403

    r_wp = await client.post(
        "/v1/map/waypoints",
        headers={"Authorization": alice_auth},
        json={
            "dimension_key": "overworld",
            "visibility": "public",
            "name": "违规刷标点",
            "x": 0,
            "y": 64,
            "z": 0,
        },
    )
    assert r_wp.status_code == 403


@pytest.mark.asyncio
async def test_latest_wins_chunks_render_versions_and_rollback(
    client: AsyncClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    map_root = tmp_path / "mapdata"
    world_root = tmp_path / "world"
    monkeypatch.setenv("MAP_DATA_ROOT", str(map_root))
    monkeypatch.setenv("MC_WORLD_ROOT", str(world_root))

    _, alice_auth = await seed_player_with_account("Alice", role="user")
    _, bob_auth = await seed_player_with_account("Bob", role="user")
    _, admin_auth = await seed_player_with_account("Admin", role="admin")

    now = datetime.now(timezone.utc)
    t_old = now - timedelta(minutes=20)
    t_mid = now - timedelta(minutes=10)
    t_new = now - timedelta(minutes=2)
    t_future = now + timedelta(days=365)

    # 1. Alice 先点亮 (0,0) 和 (1,0)
    r = await client.post(
        "/v1/map/sync/chunks",
        headers={"Authorization": alice_auth},
        json={
            "dimension_key": "overworld",
            "chunks": [
                {"cx": 0, "cz": 0, "observed_at": t_mid.isoformat()},
                {"cx": 1, "cz": 0, "observed_at": t_mid.isoformat()},
            ],
        },
    )
    assert r.status_code == 200
    body = r.json()
    assert body["newly_lit"] == 2
    assert body["updated_latest"] == 0

    # 2. Bob 用更旧时间报 (0,0) → 应被忽略，不覆盖 Alice
    r = await client.post(
        "/v1/map/sync/chunks",
        headers={"Authorization": bob_auth},
        json={
            "dimension_key": "minecraft:overworld",
            "chunks": [{"cx": 0, "cz": 0, "observed_at": t_old.isoformat()}],
        },
    )
    assert r.status_code == 200
    assert r.json()["ignored_older"] == 1
    assert r.json()["updated_latest"] == 0

    # 3. Bob 用更新的时间覆盖 (0,0)，同时验证超前 1 年的时间戳被钳位
    r = await client.post(
        "/v1/map/sync/chunks",
        headers={"Authorization": bob_auth},
        json={
            "dimension_key": "minecraft:overworld",
            "chunks": [
                {"cx": 0, "cz": 0, "observed_at": t_new.isoformat()},
                {"cx": 2, "cz": 0, "observed_at": t_future.isoformat()},
            ],
        },
    )
    assert r.status_code == 200
    assert r.json()["updated_latest"] == 1
    assert r.json()["newly_lit"] == 1

    # 4. 写真实服务器 .mca 世界（v1：(0,0) 为草地；(3,0) 未点亮）并触发渲染
    ts_v1 = int(time.time()) - 60
    _write_test_world(world_root, block_0_0="minecraft:grass_block", ts_0_0=ts_v1)

    r = await client.post(
        "/v1/map/admin/render-now",
        headers={"Authorization": admin_auth},
        json={"dimension_key": "minecraft:overworld"},
    )
    assert r.status_code == 200
    run1 = r.json()
    assert run1["status"] == "completed"
    assert run1["chunks_processed"] == 3
    assert run1["new_versions_created"] >= 1

    # 检查 DB 瓦片磁盘索引 + 真实 PNG 像素（(0,0) 绿草，(3,0) 未点亮必须全透明！）
    tiles_resp = await client.get(
        "/v1/map/worlds/minecraft:overworld/tiles?z=0",
        headers={"Authorization": alice_auth},
    )
    assert tiles_resp.status_code == 200
    tiles = tiles_resp.json()["tiles"]
    assert len(tiles) == 1
    assert tiles[0]["tx"] == 0 and tiles[0]["ty"] == 0
    assert tiles[0]["version_no"] == 1
    v1_file_path = tiles[0]["file_path"]
    assert (map_root / v1_file_path).is_file()

    png_v1_resp = await client.get(
        "/v1/map/worlds/minecraft:overworld/tiles/0/0/0.png",
        headers={"Authorization": alice_auth},
    )
    assert png_v1_resp.status_code == 200
    assert png_v1_resp.headers["x-tile-version"] == "1"
    v1_png_bytes = png_v1_resp.content
    with Image.open(io.BytesIO(v1_png_bytes)) as img1:
        assert img1.size == (256, 256)
        r_px, g_px, b_px, a_px = img1.getpixel((4, 4))
        assert a_px == 255 and g_px > r_px and g_px > b_px  # 绿草地
        # (3,0) 未点亮：x=48..63 必须全透明
        assert img1.getpixel((52, 4))[3] == 0

    # 检查父级金字塔 z-1 也已自动生成
    parent_resp = await client.get(
        "/v1/map/worlds/minecraft:overworld/tiles/-1/0/0.png",
        headers={"Authorization": alice_auth},
    )
    assert parent_resp.status_code == 200

    # 检查鼠标滑过贡献者接口（/chunks/meta）
    meta_resp = await client.get(
        "/v1/map/worlds/minecraft:overworld/chunks/meta?min_cx=0&max_cx=4&min_cz=0&max_cz=1",
        headers={"Authorization": alice_auth},
    )
    assert meta_resp.status_code == 200
    chunk_by_coord = {(c["cx"], c["cz"]): c for c in meta_resp.json()["chunks"]}
    assert chunk_by_coord[(0, 0)]["contributor_name"] == "Bob"
    assert chunk_by_coord[(0, 0)]["first_contributor_name"] == "Alice"
    assert chunk_by_coord[(0, 0)]["tile_version"] == 1
    assert chunk_by_coord[(0, 0)]["tile_file_path"] == v1_file_path
    assert chunk_by_coord[(1, 0)]["contributor_name"] == "Alice"
    # 时间戳被钳位，不应在 2099/明年
    clamped_ts = datetime.fromisoformat(chunk_by_coord[(2, 0)]["last_contributed_at"])
    assert clamped_ts < datetime.now(timezone.utc) + timedelta(minutes=2)

    # 5. 模拟服务器 .mca 世界更新（(0,0) 建成金色建筑 + 更新 mca 时间戳）→ 固定周期自动按最新时间覆盖为 v2！
    ts_v2 = int(time.time()) + 30
    _write_test_world(world_root, block_0_0="minecraft:gold_block", ts_0_0=ts_v2)

    async with async_session_factory() as s:
        sched_run = await run_render_cycle(s, trigger_reason="scheduled")
        assert sched_run.status == "completed"
        assert sched_run.new_versions_created >= 1

    png_v2_resp = await client.get(
        "/v1/map/worlds/minecraft:overworld/tiles/0/0/0.png",
        headers={"Authorization": alice_auth},
    )
    assert png_v2_resp.status_code == 200
    assert png_v2_resp.headers["x-tile-version"] == "2"
    with Image.open(io.BytesIO(png_v2_resp.content)) as img2:
        r2, g2, b2, a2 = img2.getpixel((4, 4))
        assert a2 == 255 and r2 > 200 and g2 > 170 and b2 < 100  # 金块色

    # 历史版本 v1 仍可按 ?version=1 预览，且字节完全不变！
    v1_preview = await client.get(
        "/v1/map/worlds/minecraft:overworld/tiles/0/0/0.png?version=1",
        headers={"Authorization": alice_auth},
    )
    assert v1_preview.status_code == 200
    assert v1_preview.content == v1_png_bytes

    # 版本历史接口应包含 v2 (scheduled) 与 v1 (manual)
    vers_resp = await client.get(
        "/v1/map/worlds/minecraft:overworld/versions?z=0&tx=0&ty=0",
        headers={"Authorization": alice_auth},
    )
    assert vers_resp.status_code == 200
    vers = vers_resp.json()["versions"]
    assert [v["version_no"] for v in vers] == [2, 1]
    assert vers[0]["is_current"] is True
    assert vers[0]["trigger_reason"] == "scheduled"

    # 6. 管理员回滚到 v1 → 生成 append-only v3，画面回到草地
    rb_resp = await client.post(
        "/v1/map/worlds/minecraft:overworld/tiles/0/0/0/rollback",
        headers={"Authorization": admin_auth},
        json={"target_version_no": 1, "note": "撤回测试建筑"},
    )
    assert rb_resp.status_code == 200
    assert rb_resp.json()["new_version_no"] == 3
    assert rb_resp.json()["file_path"] == v1_file_path

    png_v3_resp = await client.get(
        "/v1/map/worlds/minecraft:overworld/tiles/0/0/0.png",
        headers={"Authorization": alice_auth},
    )
    assert png_v3_resp.content == v1_png_bytes

    # 7. discover_from_world=True 可从服务器 .mca 主动发现并点亮 (3,0)
    r = await client.post(
        "/v1/map/admin/render-now",
        headers={"Authorization": admin_auth},
        json={"dimension_key": "minecraft:overworld", "discover_from_world": True},
    )
    assert r.status_code == 200
    png_v4_resp = await client.get(
        "/v1/map/worlds/minecraft:overworld/tiles/0/0/0.png",
        headers={"Authorization": alice_auth},
    )
    with Image.open(io.BytesIO(png_v4_resp.content)) as img4:
        # (3,0) 雪块现在已点亮且不透明
        r4, g4, b4, a4 = img4.getpixel((52, 4))
        assert a4 == 255 and r4 > 210 and g4 > 210 and b4 > 210


@pytest.mark.asyncio
async def test_waypoints_public_vs_personal_isolation_and_sync(client: AsyncClient):
    _, alice_auth = await seed_player_with_account("Alice", role="user")
    _, bob_auth = await seed_player_with_account("Bob", role="user")
    _, admin_auth = await seed_player_with_account("Admin", role="admin")

    # Alice 创建公共、个人、共享三种标点
    wp_pub = (
        await client.post(
            "/v1/map/waypoints",
            headers={"Authorization": alice_auth},
            json={
                "dimension_key": "overworld",
                "visibility": "public",
                "name": "公共刷石机",
                "x": 120,
                "y": 68,
                "z": -40,
                "color": "#4ade80",
            },
        )
    )
    assert wp_pub.status_code == 201
    pub_id = wp_pub.json()["id"]

    wp_priv = (
        await client.post(
            "/v1/map/waypoints",
            headers={"Authorization": alice_auth},
            json={
                "dimension_key": "overworld",
                "visibility": "personal",
                "name": "Alice秘密基地",
                "x": 999,
                "y": 40,
                "z": 999,
                "color": "#dc5b4a",
            },
        )
    )
    assert wp_priv.status_code == 201
    priv_id = wp_priv.json()["id"]

    # Alice 自己能看到全部 2 条（区分 visibility）
    alice_list = (
        await client.get("/v1/map/waypoints", headers={"Authorization": alice_auth})
    ).json()["waypoints"]
    assert {w["name"] for w in alice_list} == {"公共刷石机", "Alice秘密基地"}

    # Bob 与 Admin 均绝看不到 Alice 的 personal 标点！
    bob_list = (
        await client.get("/v1/map/waypoints", headers={"Authorization": bob_auth})
    ).json()["waypoints"]
    assert [w["name"] for w in bob_list] == ["公共刷石机"]

    admin_list = (
        await client.get("/v1/map/waypoints", headers={"Authorization": admin_auth})
    ).json()["waypoints"]
    assert [w["name"] for w in admin_list] == ["公共刷石机"]

    # Bob 不能改/删 Alice 的个人标点（404 隐藏存在性）或公共标点（403）
    assert (
        await client.patch(
            f"/v1/map/waypoints/{priv_id}",
            headers={"Authorization": bob_auth},
            json={"name": "偷改"},
        )
    ).status_code == 404
    assert (
        await client.delete(
            f"/v1/map/waypoints/{priv_id}", headers={"Authorization": admin_auth}
        )
    ).status_code == 404
    assert (
        await client.patch(
            f"/v1/map/waypoints/{pub_id}",
            headers={"Authorization": bob_auth},
            json={"name": "乱改公共标点"},
        )
    ).status_code == 403

    # 客户端双向标点同步：Bob 尝试覆写 Alice 的 pub_id 应被忽略，但能正常拉到增量并同步自己的标点
    sync_resp = await client.post(
        "/v1/map/waypoints/sync",
        headers={"Authorization": bob_auth},
        json={
            "dimension_key": "minecraft:overworld",
            "since_rev": 0,
            "upserts": [
                {
                    "id": pub_id,  # 越权尝试覆盖 Alice 标点
                    "visibility": "public",
                    "name": "劫持",
                    "x": 0,
                    "y": 64,
                    "z": 0,
                },
                {
                    "visibility": "shared",
                    "name": "Bob分享的交易所",
                    "x": -50,
                    "y": 72,
                    "z": 80,
                },
            ],
            "delete_ids": [pub_id],
        },
    )
    assert sync_resp.status_code == 200
    sbody = sync_resp.json()
    assert sbody["upserted"] == 1  # 仅写入 Bob 自己的那条
    assert sbody["deleted"] == 0   # 未删 Alice 的
    names_seen = {w["name"] for w in sbody["remote_changes"]}
    assert "公共刷石机" in names_seen
    assert "Bob分享的交易所" in names_seen
    assert "Alice秘密基地" not in names_seen

    # 软删除产生墓碑：Alice 删除公共标点后，manifest/sync 能拿到 deleted_at != None
    rev_before = sbody["head_revision"]
    del_resp = await client.delete(
        f"/v1/map/waypoints/{pub_id}",
        headers={"Authorization": alice_auth} | _waypoint_version(wp_pub.json()),
    )
    assert del_resp.status_code == 204

    manifest = (
        await client.get(
            f"/v1/map/sync/manifest?dimension_key=overworld&since_rev={rev_before}",
            headers={"Authorization": bob_auth},
        )
    ).json()
    tombstones = [w for w in manifest["changed_waypoints"] if w["id"] == pub_id]
    assert len(tombstones) == 1
    assert tombstones[0]["deleted_at"] is not None


@pytest.mark.asyncio
async def test_web_waypoint_resolves_map_surface_before_sync(
    client: AsyncClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    world_root = tmp_path / "world"
    monkeypatch.setenv("MC_WORLD_ROOT", str(world_root))
    _write_test_world(world_root)
    _, alice_auth = await seed_player_with_account("Alice")
    _, bob_auth = await seed_player_with_account("Bob")

    created = await client.post(
        "/v1/map/waypoints",
        headers={"Authorization": alice_auth},
        json={"visibility": "public", "name": "码头", "x": 0, "z": 0},
    )
    assert created.status_code == 201
    waypoint = created.json()
    assert waypoint["y"] == 71
    path = f"/v1/map/waypoints/{waypoint['id']}"

    moved = await client.patch(
        path,
        headers={"Authorization": alice_auth} | _waypoint_version(waypoint),
        json={"x": 16, "y": None},
    )
    assert moved.status_code == 200
    assert moved.json()["y"] == 64  # 水面 Y=63，标点在上一格

    for auth, expected_mine in ((alice_auth, True), (bob_auth, False)):
        manifest = await client.get(
            "/v1/map/sync/manifest",
            headers={"Authorization": auth},
            params={"since_rev": waypoint["revision"]},
        )
        assert manifest.status_code == 200
        [point] = manifest.json()["changed_waypoints"]
        assert (point["id"], point["x"], point["y"], point["is_mine"]) == (
            waypoint["id"], 16, 64, expected_mine
        )

    missing_terrain = {"x": 320, "y": None}
    forbidden = await client.patch(path, headers={"Authorization": bob_auth}, json=missing_terrain)
    assert forbidden.status_code == 403
    invalid_move = await client.patch(
        path,
        headers={"Authorization": alice_auth} | _waypoint_version(moved.json()),
        json=missing_terrain,
    )
    assert invalid_move.status_code == 409
    invalid_create = await client.post(
        "/v1/map/waypoints",
        headers={"Authorization": alice_auth},
        json={"name": "未生成区块", "x": 320, "z": 0},
    )
    assert invalid_create.status_code == 409
    remaining = await client.get("/v1/map/waypoints", headers={"Authorization": alice_auth})
    assert remaining.json()["waypoints"] == [moved.json()]


@pytest.mark.asyncio
@pytest.mark.parametrize(("tiles", "waypoints"), [
    (True, True), (True, False), (False, True), (False, False),
])
async def test_manifest_skips_disabled_queries(client: AsyncClient, tiles: bool, waypoints: bool):
    _, token = await seed_player_with_account("Alice")
    headers = {"Authorization": token}
    async with async_session_factory() as session:
        dim = await worldmap_repo.get_or_create_dimension(session, "minecraft:overworld")
        revision = await worldmap_repo.bump_dimension_revision(session, dim.id)
        session.add(MapTile(
            dimension_id=dim.id, z=0, tx=0, ty=0, revision=revision,
            file_path="tiles/test.png", content_hash="1234567890abcdef",
        ))
        await session.commit()
    published = await client.post(
        "/v1/map/waypoints/sync", headers=headers,
        json={"upserts": [{"visibility": "personal", "name": "家", "x": 0, "z": 0}]},
    )
    assert published.status_code == 200
    head = published.json()["head_revision"]
    assert head > revision
    params = {"waypoint_snapshot": True}
    if not tiles:
        params["include_tiles"] = False
    if not waypoints:
        params["include_waypoints"] = False
    with _capture_sql() as queries:
        response = await client.get("/v1/map/sync/manifest", headers=headers, params=params)
    assert response.status_code == 200
    body = response.json()
    assert body["head_revision"] == head
    assert body["waypoint_snapshot"] is waypoints
    assert len(body["changed_tiles"]) == int(tiles)
    assert len(body["changed_waypoints"]) == int(waypoints)
    sql = "\n".join(queries)
    assert ("worldmap.tiles" in sql) is tiles
    assert ("worldmap.waypoints" in sql) is waypoints
    assert ("worldmap.waypoint_subscriptions" in sql) is waypoints
    assert "worldmap.tile_versions" not in sql


@pytest.mark.asyncio
async def test_waypoint_snapshot_omits_withdrawn_and_deleted_points(client: AsyncClient):
    _, alice_auth = await seed_player_with_account("Alice")
    _, bob_auth = await seed_player_with_account("Bob")
    owner_headers = {"Authorization": alice_auth}
    viewer_headers = {"Authorization": bob_auth}
    sync_response = await client.post(
        "/v1/map/waypoints/sync",
        headers=owner_headers,
        json={"upserts": [
            {"visibility": "public", "name": "已公开", "x": 0, "z": 0},
            {"visibility": "shared", "name": "已共享", "x": 0, "z": 0},
            {"visibility": "public", "name": "保留标点", "x": 0, "z": 0},
        ]},
    )
    assert sync_response.status_code == 200
    by_name = {point["name"]: point for point in sync_response.json()["remote_changes"]}
    since_rev = sync_response.json()["head_revision"]

    withdrawn_id = by_name["已公开"]["id"]
    withdrawn = await client.patch(
        f"/v1/map/waypoints/{withdrawn_id}",
        headers=owner_headers | _waypoint_version(by_name["已公开"]),
        json={"visibility": "personal", "name": "仅自己可见"},
    )
    assert withdrawn.status_code == 200
    deleted_id = by_name["已共享"]["id"]
    deleted = await client.delete(
        f"/v1/map/waypoints/{deleted_id}",
        headers=owner_headers | _waypoint_version(by_name["已共享"]),
    )
    assert deleted.status_code == 204

    incremental = await client.get(
        "/v1/map/sync/manifest", headers=viewer_headers, params={"since_rev": since_rev}
    )
    assert incremental.status_code == 200
    assert incremental.json()["waypoint_snapshot"] is False
    [tombstone] = incremental.json()["changed_waypoints"]
    assert tombstone["id"] == deleted_id and tombstone["deleted_at"] is not None

    snapshot = await client.get(
        "/v1/map/sync/manifest",
        headers=viewer_headers,
        params={"since_rev": since_rev, "waypoint_snapshot": True},
    )
    assert snapshot.status_code == 200
    snapshot_body = snapshot.json()
    assert snapshot_body["waypoint_snapshot"] is True
    assert snapshot_body["head_revision"] == incremental.json()["head_revision"]
    [active] = snapshot_body["changed_waypoints"]
    assert active["id"] == by_name["保留标点"]["id"]
    assert active["revision"] == since_rev


@pytest.mark.asyncio
async def test_waypoint_publication_cas_with_web_and_mod_sessions(client: AsyncClient):
    _, bearer = await seed_player_with_account("Alice")
    web = {"Authorization": bearer}
    issue = await client.post("/auth/mod-code", headers=web, json={"mod_id": "voxelmap"})
    assert issue.status_code == 200
    exchange = await client.post("/auth/mod-exchange", json={"code": issue.json()["code"]})
    assert exchange.status_code == 200
    mod = {"Authorization": f"Bearer {exchange.json()['access_token']}"}

    body = {
        "id": str(uuid.uuid4()), "visibility": "personal", "name": "工位", "x": 6, "y": 72, "z": 9,
    }
    path = f"/v1/map/waypoints/{body['id']}"
    created = await client.post("/v1/map/waypoints", headers=mod, json=body)
    assert created.status_code == 201
    initial = created.json()
    assert initial["id"] == body["id"] and initial["y"] == 72

    repeated = await client.post("/v1/map/waypoints", headers=web, json=body)
    assert repeated.status_code == 201
    assert repeated.json() == initial
    previous_version = _waypoint_version(initial)
    changes = {"icon": "beacon", "description": "新版说明"}
    published = await client.patch(path, headers=web | previous_version, json=changes)
    assert published.status_code == 200
    latest = published.json()
    assert latest["content_hash"] != initial["content_hash"]
    assert latest["revision"] > initial["revision"]

    for method, data in (("PATCH", changes), ("DELETE", None)):
        unversioned = await client.request(method, path, headers=mod, json=data)
        assert unversioned.status_code == 428
        stale = await client.request(method, path, headers=mod | previous_version, json=data)
        assert stale.status_code == 412
    stale_batch = await client.post(
        "/v1/map/waypoints/sync", headers=mod, json={"upserts": [body], "delete_ids": [body["id"]]}
    )
    assert stale_batch.status_code == 200
    assert (stale_batch.json()["upserted"], stale_batch.json()["deleted"]) == (0, 0)
    assert stale_batch.json()["remote_changes"] == [latest]

    current_version = _waypoint_version(latest)
    no_change = await client.patch(path, headers=mod | current_version, json=changes)
    assert no_change.status_code == 200
    assert no_change.json() == latest
    assert (await client.delete(path, headers=mod | current_version)).status_code == 204
    assert (await client.delete(path, headers=mod | current_version)).status_code == 404
    assert (await client.post("/v1/map/waypoints", headers=mod, json=body)).status_code == 412
    resurrect = await client.post("/v1/map/waypoints/sync", headers=mod, json={"upserts": [body]})
    assert resurrect.status_code == 200
    assert resurrect.json()["upserted"] == 0
    assert resurrect.json()["remote_changes"][0]["deleted_at"] is not None


@pytest.mark.asyncio
async def test_waypoint_subscriptions_and_playerless_admin_visibility(client: AsyncClient):
    _, alice_token = await seed_player_with_account("Alice")
    _, bob_token = await seed_player_with_account("Bob")
    async with async_session_factory() as session:
        managed = WebAccount(role="owner")
        session.add(managed)
        await session.commit()
        admin_token = create_access_token(managed.id, "owner")

    alice = {"Authorization": alice_token}
    bob = {"Authorization": bob_token}
    admin = {"Authorization": f"Bearer {admin_token}"}
    created = await client.post(
        "/v1/map/waypoints", headers=alice,
        json={"visibility": "shared", "name": "仓库", "x": 0, "y": 74, "z": 0},
    )
    assert created.status_code == 201
    target = created.json()
    path = f"/v1/map/waypoints/{target['id']}"
    current_version = _waypoint_version(target)
    listing = await client.get("/v1/map/waypoints", headers=bob)
    assert listing.json()["waypoints"][0]["is_subscribed"] is False

    for _ in range(2):
        subscribed = await client.put(f"{path}/subscription", headers=bob, json={"subscribed": True})
        assert subscribed.status_code == 200
        assert subscribed.json()["is_subscribed"] is True
        assert subscribed.json()["content_hash"] == target["content_hash"]
        assert subscribed.json()["revision"] == target["revision"]
    admin_listing = await client.get("/v1/map/waypoints", headers=admin)
    assert admin_listing.json()["waypoints"][0]["is_subscribed"] is False
    assert admin_listing.json()["waypoints"][0]["can_edit"] is True

    snapshot_path = "/v1/map/sync/manifest?waypoint_snapshot=true"
    bob_snapshot = await client.get(snapshot_path, headers=bob)
    assert bob_snapshot.json()["waypoint_publication"] is True
    assert bob_snapshot.json()["waypoint_writes_enabled"] is True
    assert bob_snapshot.json()["changed_waypoints"][0]["is_subscribed"] is True
    unsubscribed = await client.put(f"{path}/subscription", headers=bob, json={"subscribed": False})
    assert unsubscribed.status_code == 200
    assert unsubscribed.json()["is_subscribed"] is False

    modified = await client.patch(path, headers=admin | current_version, json={"description": "管理备注"})
    assert modified.status_code == 200
    assert modified.json()["content_hash"] != target["content_hash"]
    made_private = await client.patch(
        path, headers=alice | _waypoint_version(modified.json()), json={"visibility": "personal"}
    )
    assert made_private.status_code == 200
    assert made_private.json()["content_hash"] != modified.json()["content_hash"]
    for viewer in (bob, admin):
        snapshot = await client.get(snapshot_path, headers=viewer)
        assert snapshot.json()["changed_waypoints"] == []
        assert (await client.patch(path, headers=viewer | current_version, json={"name": "更改"})).status_code == 404
        assert (await client.delete(path, headers=viewer | current_version)).status_code == 404
        assert (await client.put(f"{path}/subscription", headers=viewer, json={"subscribed": True})).status_code == 404

    disabled = await client.patch("/v1/map/settings", headers=admin, json={"sync_enabled": False})
    assert disabled.status_code == 200
    snapshot = await client.get(snapshot_path, headers=alice)
    assert snapshot.json()["waypoint_publication"] is True
    assert snapshot.json()["waypoint_writes_enabled"] is False
    assert snapshot.json()["changed_waypoints"] == [made_private.json()]


@pytest.mark.asyncio
async def test_managed_owner_map_writes_do_not_unblock_removed_player(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("ADMIN_USERNAME", "panel_map_admin")
    monkeypatch.setenv("ADMIN_PASSWORD", "PanelMapPass1")
    async with async_session_factory() as session:
        managed = await sync_admin_account(session, get_settings())
    assert managed is not None

    login = await client.post(
        "/auth/login", json={"username": "panel_map_admin", "password": "PanelMapPass1"}
    )
    assert login.status_code == 200
    web = {"Authorization": f"Bearer {login.json()['access_token']}"}
    issued = await client.post("/auth/mod-code", headers=web, json={"mod_id": "voxelmap"})
    assert issued.status_code == 200
    exchange = await client.post("/auth/mod-exchange", json={"code": issued.json()["code"]})
    assert exchange.status_code == 200
    mod = {"Authorization": f"Bearer {exchange.json()['access_token']}"}
    body = {"visibility": "public", "name": "管理标点", "x": 0, "y": 70, "z": 0}
    assert (await client.post("/v1/map/waypoints", headers=web, json=body)).status_code == 201
    assert (await client.post("/v1/map/waypoints", headers=mod, json=body)).status_code == 201

    removed_uuid = uuid.uuid4()
    async with async_session_factory() as session:
        session.add(Player(
            uuid=removed_uuid, current_name="RemovedPlayer", role="owner",
            whitelist_state="removed", web_account_id=managed.id,
        ))
        await session.commit()
    removed = create_access_token(managed.id, "owner", active_uuid=removed_uuid)
    assert (await client.post(
        "/v1/map/waypoints", headers={"Authorization": f"Bearer {removed}"}, json=body,
    )).status_code == 403
    unbound_token = create_access_token(managed.id, "owner")
    assert (await client.post(
        "/v1/map/waypoints", headers={"Authorization": f"Bearer {unbound_token}"}, json=body,
    )).status_code == 401


@pytest.mark.asyncio
async def test_worldmap_settings_fixed_interval_update(client: AsyncClient):
    _, admin_auth = await seed_player_with_account("Admin", role="admin")
    r = await client.get("/v1/map/settings", headers={"Authorization": admin_auth})
    assert r.status_code == 200
    assert r.json()["settings"]["refresh_interval_seconds"] == 300

    r2 = await client.patch(
        "/v1/map/settings",
        headers={"Authorization": admin_auth},
        json={"refresh_interval_seconds": 120, "auto_render_enabled": False},
    )
    assert r2.status_code == 200
    assert r2.json()["refresh_interval_seconds"] == 120
    assert r2.json()["auto_render_enabled"] is False


_DIRECTORY = "/v1/map/sync/servers"
_SETTINGS = "/v1/map/settings"


def _main_server(*endpoints: dict) -> dict:
    return {"map_id": "main", "kind": "survival", "enabled": True, "endpoints": list(endpoints)}


def _directory_patch(*servers: dict) -> dict:
    return {"server_directory": {"servers": list(servers)}}


@pytest.mark.parametrize("endpoint", [
    {"host": "play.example", "port": invalid}
    for invalid in (0, -1, 65536, None, True, "25565", 25565.0)
] + [
    {"host": invalid}
    for invalid in (
        "", "*.example", "host:25565", "https://play.example", "play.example/path",
        "user@play.example", "play.example..", "bad-.example", "bad host", "host\n",
        "127.1", "192.0.2.256", "192.0.02.1", "[::1]:25565", "fe80::1%eth0",
    )
])
def test_server_directory_rejects_ambiguous_addresses(endpoint: dict):
    with pytest.raises(ValidationError):
        RegisteredEndpoint.model_validate(endpoint)


@pytest.mark.asyncio
async def test_server_directory_auth_and_empty_default(client: AsyncClient):
    player_uuid, token = await seed_player_with_account("Alice")
    player = {"Authorization": token}
    proxy = {"X-Service-Token": get_settings().mcdr_service_token, "X-Player-UUID": str(player_uuid)}
    for headers in ({}, proxy, {**proxy, "Authorization": "Bearer invalid"}):
        assert (await client.get(_DIRECTORY, headers=headers)).status_code == 401
    for headers, status in ((player, 403), (proxy, 401)):
        denied = await client.patch(_SETTINGS, headers=headers, json=_directory_patch())
        assert denied.status_code == status
    response = await client.get(_DIRECTORY, headers=player)
    assert response.json() == {"revision": 0, "ttl_seconds": 300, "servers": []}
    assert response.headers["Cache-Control"] == "private, no-store"
    async with async_session_factory() as session:
        await session.execute(
            update(Player).where(Player.uuid == player_uuid).values(whitelist_state="removed")
        )
        await session.commit()
    assert (await client.get(_DIRECTORY, headers=player)).status_code == 403


@pytest.mark.asyncio
async def test_server_directory_visibility_and_revocation(client: AsyncClient):
    admin_uuid, admin_auth = await seed_player_with_account("Admin", role="admin")
    _, user_auth = await seed_player_with_account("Alice")
    admin = {"Authorization": admin_auth}
    user = {"Authorization": user_auth}
    proxy = {"X-Service-Token": get_settings().mcdr_service_token, "X-Player-UUID": str(admin_uuid)}
    main = _main_server(
        {"host": "PLAY.Example."},
        {"host": "play.example", "port": 30123},
        {"host": "192.0.2.1", "port": 1},
        {"host": "[2001:db8:0::1]", "port": 65535},
        {"host": "mixed.example", "shared_proxy": True},
    )
    creative = {"map_id": "creative-01", "kind": "creative", "endpoints": [{"host": "build.example"}]}
    r = await client.patch(_SETTINGS, headers=admin, json=_directory_patch(main, creative))
    assert r.status_code == 200
    saved = r.json()["server_directory"]
    assert saved["revision"] == 1
    assert saved["servers"][0]["endpoints"][-1]["shared_proxy"] is True
    assert saved["servers"][1]["enabled"] is False
    settings = await client.get(_SETTINGS, headers=admin)
    assert settings.json()["settings"]["server_directory"] == saved
    assert "no-store" in settings.headers["Cache-Control"]
    for headers in (user, proxy):
        public = await client.get(_SETTINGS, headers=headers)
        assert public.status_code == 200 and "server_directory" not in public.json()["settings"]
    worlds = await client.get("/v1/map/worlds", headers=admin)
    assert "server_directory" not in worlds.json()["settings"]

    changed = await client.patch(_SETTINGS, headers=admin, json={"sync_enabled": False})
    assert changed.json()["server_directory"] == saved
    with _capture_sql() as queries:
        response = await client.get(_DIRECTORY, headers=user)
    assert len([sql for sql in queries if "system.settings" in sql]) == 1
    assert not any("worldmap." in sql for sql in queries)
    assert response.json() == {
        "revision": 1, "ttl_seconds": 300,
        "servers": [{
            "map_id": "main", "kind": "survival",
            "endpoints": [
                {"host": "play.example", "port": 25565},
                {"host": "play.example", "port": 30123},
                {"host": "192.0.2.1", "port": 1},
                {"host": "2001:db8::1", "port": 65535},
            ],
        }],
    }
    assert (await client.get(_DIRECTORY, headers=admin)).json() == response.json()
    mixed = _main_server({"host": "mixed.example", "shared_proxy": True})
    for revision, replacement in enumerate((
        _directory_patch(mixed, creative),
        _directory_patch({**main, "enabled": False}),
        _directory_patch(),
    ), start=2):
        assert (await client.patch(_SETTINGS, headers=admin, json=replacement)).status_code == 200
        current = await client.get(_DIRECTORY, headers=user)
        assert current.json() == {"revision": revision, "ttl_seconds": 300, "servers": []}


@pytest.mark.asyncio
async def test_server_directory_validates_whole_patch(client: AsyncClient):
    _, owner_auth = await seed_player_with_account("Owner", role="owner")
    owner = {"Authorization": owner_auth}
    main = _main_server({"host": "play.example"})
    saved = await client.patch(_SETTINGS, headers=owner, json=_directory_patch(main))
    assert saved.status_code == 200
    duplicate = {"host": "PLAY.EXAMPLE.", "port": 25565}
    other = {"map_id": "creative-01", "kind": "creative", "endpoints": [duplicate]}
    for invalid in (
        _directory_patch(main, other),
        _directory_patch(main, _main_server({"host": "relay.example"})),
        _directory_patch(_main_server({"host": "play.example"}, duplicate)),
        _directory_patch(_main_server({"host": "[::1]"}, {"host": "0:0:0:0:0:0:0:1"})),
        _directory_patch(_main_server({**duplicate, "shared_proxy": True}), other),
        _directory_patch({**other, "enabled": True}),
        _directory_patch({**main, "kind": "creative"}),
        _directory_patch({**main, "map_id": "another"}),
        _directory_patch(_main_server({"host": "play.example", "port": 0})),
        _directory_patch(_main_server({"host": "[::ffff:192.0.2.19]"})),
        _directory_patch(_main_server({"host": "::ffff:c000:213"})),
        _directory_patch({**main, "world_root": "/private"}),
        {"server_directory": {"servers": [], "revision": 22}},
    ):
        r = await client.patch(_SETTINGS, headers=owner, json={**invalid, "sync_enabled": False})
        assert r.status_code == 422
    current = await client.get(_SETTINGS, headers=owner)
    assert current.json()["settings"] == saved.json()


@pytest.mark.asyncio
async def test_server_directory_concurrent_first_write(client: AsyncClient):
    _, admin_auth = await seed_player_with_account("Admin", role="admin")
    admin = {"Authorization": admin_auth}
    results = await asyncio.gather(*(
        client.patch(
            _SETTINGS, headers=admin,
            json=_directory_patch(_main_server({"host": f"line{i}.example"})),
        )
        for i in range(4)
    ))
    assert all(r.status_code == 200 for r in results)
    by_revision = {r.json()["server_directory"]["revision"]: r.json() for r in results}
    assert sorted(by_revision) == [1, 2, 3, 4]
    final = await client.get(_SETTINGS, headers=admin)
    assert final.json()["settings"] == by_revision[4]


@pytest.mark.asyncio
async def test_worldmap_guardrails_and_sync_edge_cases(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
):
    import uuid

    _, alice_auth = await seed_player_with_account("Alice", role="user")
    _, admin_auth = await seed_player_with_account("Admin", role="admin")

    # 1. 未配置 MAP_DATA_ROOT 时触发渲染返 503
    monkeypatch.setenv("MAP_DATA_ROOT", "")
    r503 = await client.post(
        "/v1/map/admin/render-now", headers={"Authorization": admin_auth}
    )
    assert r503.status_code == 503

    # 2. 关闭同步开关 → 403；超单批上限 → 413
    await client.patch(
        "/v1/map/settings",
        headers={"Authorization": admin_auth},
        json={"sync_enabled": False, "max_chunks_per_sync": 16},
    )
    r403 = await client.post(
        "/v1/map/sync/chunks",
        headers={"Authorization": alice_auth},
        json={"dimension_key": "overworld", "chunks": [{"cx": 0, "cz": 0}]},
    )
    assert r403.status_code == 403

    await client.patch(
        "/v1/map/settings",
        headers={"Authorization": admin_auth},
        json={"sync_enabled": True, "max_chunks_per_sync": 16},
    )
    r413 = await client.post(
        "/v1/map/sync/chunks",
        headers={"Authorization": alice_auth},
        json={
            "dimension_key": "overworld",
            "chunks": [{"cx": i, "cz": 0} for i in range(17)],
        },
    )
    assert r413.status_code == 413

    # 3. 标点同步：同批重复 UUID 不 500；跨维度带已有 UUID 不劫持原维度标点
    dup_id = str(uuid.uuid4())
    r_dup = await client.post(
        "/v1/map/waypoints/sync",
        headers={"Authorization": alice_auth},
        json={
            "dimension_key": "minecraft:the_nether",
            "since_rev": 0,
            "upserts": [
                {"id": dup_id, "visibility": "public", "name": "旧名", "x": 1, "y": 64, "z": 1},
                {"id": dup_id, "visibility": "public", "name": "新名", "x": 2, "y": 64, "z": 2},
            ],
        },
    )
    assert r_dup.status_code == 200
    assert r_dup.json()["upserted"] == 1
    assert any(w["name"] == "新名" for w in r_dup.json()["remote_changes"])

    # 在主世界同步里误带下界标点 dup_id，应安全跳过（不改下界标点、不 500）
    r_cross = await client.post(
        "/v1/map/waypoints/sync",
        headers={"Authorization": alice_auth},
        json={
            "dimension_key": "minecraft:overworld",
            "since_rev": 0,
            "upserts": [
                {"id": dup_id, "visibility": "public", "name": "跨维覆盖", "x": 99, "y": 64, "z": 99},
            ],
            "delete_ids": [dup_id],
        },
    )
    assert r_cross.status_code == 200
    assert r_cross.json()["upserted"] == 0
    assert r_cross.json()["deleted"] == 0

    nether_wps = (
        await client.get(
            "/v1/map/waypoints?dimension_key=the_nether",
            headers={"Authorization": alice_auth},
        )
    ).json()["waypoints"]
    assert [w["name"] for w in nether_wps] == ["新名"]


@pytest.mark.asyncio
async def test_worldmap_delta_compaction_auto_gc_and_http_compression(
    client: AsyncClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """端到端验证：逆向像素 Diff 压缩与回滚、Auto-GC 引用计数安全删盘、HTTP GZip + WebP 协商 + ETag 304。"""
    import numpy as np

    map_root = tmp_path / "mapdata"
    world_root = tmp_path / "world"
    monkeypatch.setenv("MAP_DATA_ROOT", str(map_root))
    monkeypatch.setenv("MC_WORLD_ROOT", str(world_root))

    _, alice_auth = await seed_player_with_account("Alice", role="user")
    _, admin_auth = await seed_player_with_account("Admin", role="admin")

    # 1. 点亮 (0,0) 与 (1,0) 并连续渲染 4 个不同建筑版本 (v1 keyframe full, v2/v3 reverse_delta, v4 HEAD full)
    await client.post(
        "/v1/map/sync/chunks",
        headers={"Authorization": alice_auth},
        json={
            "dimension_key": "overworld",
            "chunks": [{"cx": 0, "cz": 0}, {"cx": 1, "cz": 0}],
        },
    )

    blocks_seq = [
        "minecraft:grass_block",
        "minecraft:gold_block",
        "minecraft:diamond_block",
        "minecraft:emerald_block",
    ]
    png_by_ver: dict[int, bytes] = {}
    base_ts = int(time.time()) - 10
    for idx, blk in enumerate(blocks_seq, start=1):
        _write_test_world(
            world_root,
            block_0_0=blk,
            ts_0_0=base_ts + idx * 60,
            include_extra_chunk=False,
        )
        r = await client.post(
            "/v1/map/admin/render-now",
            headers={"Authorization": admin_auth},
            json={"dimension_key": "minecraft:overworld", "force": True},
        )
        assert r.status_code == 200
        resp_png = await client.get(
            "/v1/map/worlds/minecraft:overworld/tiles/0/0/0.png",
            headers={"Authorization": alice_auth, "Accept": "image/png"},
        )
        assert resp_png.status_code == 200
        assert resp_png.headers["x-tile-version"] == str(idx)
        png_by_ver[idx] = resp_png.content

    # 2. 检查版本表：v1 (关键帧) 与 v4 (HEAD) 为 full；v2 & v3 已压缩为 reverse_delta！
    vers = (
        await client.get(
            "/v1/map/worlds/minecraft:overworld/versions?z=0&tx=0&ty=0",
            headers={"Authorization": alice_auth},
        )
    ).json()["versions"]
    by_v = {v["version_no"]: v for v in vers}
    assert by_v[1]["storage_kind"] == "full"
    assert by_v[4]["storage_kind"] == "full"
    assert by_v[2]["storage_kind"] == "reverse_delta"
    assert by_v[3]["storage_kind"] == "reverse_delta"
    assert by_v[2]["changed_pixels"] == 16 * 16
    assert by_v[3]["changed_pixels"] == 16 * 16
    assert by_v[2]["file_size_bytes"] < by_v[4]["file_size_bytes"]

    # 3. 通过 ?version=2 / ?version=3 读取被压缩成 reverse_delta 的历史版本 → 必须 100% 像素精确还原！
    for vno in (1, 2, 3, 4):
        r_hist = await client.get(
            f"/v1/map/worlds/minecraft:overworld/tiles/0/0/0.png?version={vno}",
            headers={"Authorization": alice_auth, "Accept": "image/png"},
        )
        assert r_hist.status_code == 200
        arr_got = np.asarray(Image.open(io.BytesIO(r_hist.content)).convert("RGBA"))
        arr_exp = np.asarray(Image.open(io.BytesIO(png_by_ver[vno])).convert("RGBA"))
        assert np.array_equal(arr_got, arr_exp)

    # 4. 测试 HTTP GZip（JSON 元数据）+ Lossless WebP 内容协商 + ETag 304
    r_json_gz = await client.get(
        "/v1/map/worlds/minecraft:overworld/versions?z=0&tx=0&ty=0",
        headers={"Authorization": alice_auth, "Accept-Encoding": "gzip"},
    )
    assert r_json_gz.status_code == 200
    assert r_json_gz.headers.get("content-encoding") == "gzip"

    r_webp = await client.get(
        "/v1/map/worlds/minecraft:overworld/tiles/0/0/0.png",
        headers={"Authorization": alice_auth, "Accept": "image/webp,image/png,*/*"},
    )
    assert r_webp.status_code == 200
    assert r_webp.headers["content-type"] == "image/webp"
    assert "accept" in r_webp.headers.get("vary", "").lower()
    assert len(r_webp.content) < len(png_by_ver[4])
    arr_webp = np.asarray(Image.open(io.BytesIO(r_webp.content)).convert("RGBA"))
    arr_v4 = np.asarray(Image.open(io.BytesIO(png_by_ver[4])).convert("RGBA"))
    assert np.array_equal(arr_webp, arr_v4)

    r_304 = await client.get(
        "/v1/map/worlds/minecraft:overworld/tiles/0/0/0.png",
        headers={
            "Authorization": alice_auth,
            "Accept": "image/webp,image/png,*/*",
            "If-None-Match": r_webp.headers["etag"],
        },
    )
    assert r_304.status_code == 304
    assert r_304.content == b""

    # 5. 从 reverse_delta 版本 (v2) 执行回滚 → 生成 v5 全图 HEAD，像素精确匹配 v2！
    rb = await client.post(
        "/v1/map/worlds/minecraft:overworld/tiles/0/0/0/rollback",
        headers={"Authorization": admin_auth},
        json={"target_version_no": 2, "note": "从 Diff 版本回滚"},
    )
    assert rb.status_code == 200
    assert rb.json()["new_version_no"] == 5
    r_v5 = await client.get(
        "/v1/map/worlds/minecraft:overworld/tiles/0/0/0.png",
        headers={"Authorization": alice_auth, "Accept": "image/png"},
    )
    assert np.array_equal(
        np.asarray(Image.open(io.BytesIO(r_v5.content)).convert("RGBA")),
        np.asarray(Image.open(io.BytesIO(png_by_ver[2])).convert("RGBA")),
    )

    # 6. Auto-GC：设每瓦片最多保留 2 个版本，投放一个过期 .tmp 文件，手动触发 GC
    tmp_dir = map_root / ".tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    stale_tmp = tmp_dir / "orphan_test.png"
    stale_tmp.write_bytes(b"stale")
    import os
    old_ts = time.time() - 7200
    os.utime(stale_tmp, (old_ts, old_ts))

    r_set = await client.patch(
        "/v1/map/settings",
        headers={"Authorization": admin_auth},
        json={"version_retention_count": 2},
    )
    assert r_set.status_code == 200
    assert r_set.json()["version_retention_count"] == 2

    # 普通玩家不能触发 GC → 403
    assert (
        await client.post("/v1/map/admin/gc-now", headers={"Authorization": alice_auth})
    ).status_code == 403

    gc_resp = await client.post(
        "/v1/map/admin/gc-now", headers={"Authorization": admin_auth}
    )
    assert gc_resp.status_code == 200
    gc_body = gc_resp.json()
    assert gc_body["versions_pruned"] >= 3  # z0 至少裁掉 v1/v2/v3（保留 v4, v5）
    assert gc_body["files_deleted"] >= 1
    assert gc_body["bytes_freed"] > 0
    assert gc_body["tmp_files_cleaned"] == 1
    assert not stale_tmp.exists()

    # GC 后仅剩最新 2 版 (v5 HEAD + v4 reverse_delta)，且两者均仍完整可读！
    vers_after = (
        await client.get(
            "/v1/map/worlds/minecraft:overworld/versions?z=0&tx=0&ty=0",
            headers={"Authorization": alice_auth},
        )
    ).json()["versions"]
    assert [v["version_no"] for v in vers_after] == [5, 4]
    r_v4_after = await client.get(
        "/v1/map/worlds/minecraft:overworld/tiles/0/0/0.png?version=4",
        headers={"Authorization": alice_auth, "Accept": "image/png"},
    )
    assert r_v4_after.status_code == 200
    assert np.array_equal(
        np.asarray(Image.open(io.BytesIO(r_v4_after.content)).convert("RGBA")),
        np.asarray(Image.open(io.BytesIO(png_by_ver[4])).convert("RGBA")),
    )


@pytest.mark.asyncio
async def test_worldmap_immutable_cache_batch_zip_and_fair_batched_render(
    client: AsyncClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """验证 ?h= immutable 缓存头、/tiles/batch 无压缩 ZIP 打包与分批公平排队渲染提交。"""
    import zipfile
    from app.core.db import async_session_factory
    from app.services.worldmap.service import run_render_cycle

    map_root = tmp_path / "mapdata"
    monkeypatch.setenv("MAP_DATA_ROOT", str(map_root))
    monkeypatch.setenv("MC_WORLD_ROOT", "")

    _, alice_auth = await seed_player_with_account("Alice", role="user")

    # 点亮分布在 3 张不同 z0 瓦片上的区块：(0,0) -> (0,0), (16,0) -> (1,0), (32,0) -> (2,0)
    r_sync = await client.post(
        "/v1/map/sync/chunks",
        headers={"Authorization": alice_auth},
        json={
            "dimension_key": "minecraft:overworld",
            "chunks": [{"cx": 0, "cz": 0}, {"cx": 16, "cz": 0}, {"cx": 32, "cz": 0}],
        },
    )
    assert r_sync.status_code == 200

    # batch_size=2：3 张脏瓦片分 2 批独立提交，分别推进 revision
    async with async_session_factory() as session:
        run_res = await run_render_cycle(
            session,
            trigger_reason="manual",
            dimension_key="minecraft:overworld",
            batch_size=2,
        )
    assert run_res.status == "completed"
    assert run_res.chunks_processed == 3

    tiles_resp = await client.get(
        "/v1/map/worlds/minecraft:overworld/tiles?z=0",
        headers={"Authorization": alice_auth},
    )
    assert tiles_resp.status_code == 200
    tiles = tiles_resp.json()["tiles"]
    assert len(tiles) == 3
    # 3 张瓦片分 2 批提交，因此应有 2 个不同的 revision
    revs = {t["revision"] for t in tiles}
    assert len(revs) == 2

    t0 = tiles[0]
    # 带匹配 ?h= -> immutable 强缓存
    r_imm = await client.get(
        f"/v1/map/worlds/minecraft:overworld/tiles/0/{t0['tx']}/{t0['ty']}.png?h={t0['content_hash']}",
        headers={"Authorization": alice_auth, "Accept": "image/png"},
    )
    assert r_imm.status_code == 200
    assert "immutable" in r_imm.headers["cache-control"]

    # 带不匹配 ?h= -> 回退短缓存
    r_miss = await client.get(
        f"/v1/map/worlds/minecraft:overworld/tiles/0/{t0['tx']}/{t0['ty']}.png?h=wronghash",
        headers={"Authorization": alice_auth, "Accept": "image/png"},
    )
    assert r_miss.status_code == 200
    assert "max-age=60" in r_miss.headers["cache-control"]

    # /tiles/batch 打包下载：去重 + 跳过不存在瓦片 + 无压缩 ZIP
    r_batch = await client.post(
        "/v1/map/worlds/minecraft:overworld/tiles/batch",
        headers={"Authorization": alice_auth},
        json={
            "z": 0,
            "tiles": [
                {"tx": 0, "ty": 0},
                {"tx": 1, "ty": 0},
                {"tx": 0, "ty": 0},     # 重复
                {"tx": 99, "ty": 99},   # 不存在
            ],
        },
    )
    assert r_batch.status_code == 200
    assert r_batch.headers["x-tile-count"] == "2"
    with zipfile.ZipFile(io.BytesIO(r_batch.content), "r") as zf:
        names = sorted(zf.namelist())
        assert len(names) == 2
        for name in names:
            assert name.endswith(".png")
            data = zf.read(name)
            assert data[:8] == b"\x89PNG\r\n\x1a\n"


@pytest.mark.asyncio
async def test_worldmap_fair_queue_order_and_mid_batch_failure_cleanup(
    client: AsyncClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """验证公平排队（未渲染 > 旧脏 > 热点脏）以及第 2 批抛异常时不残留 running 僵尸记录。"""
    from datetime import datetime, timedelta, timezone
    from sqlalchemy import select
    from app.core.db import async_session_factory
    from app.models.worldmap import LitChunk, MapRenderRun
    from app.services.worldmap import service as wm_service

    map_root = tmp_path / "mapdata"
    monkeypatch.setenv("MAP_DATA_ROOT", str(map_root))
    monkeypatch.setenv("MC_WORLD_ROOT", "")

    _, alice_auth = await seed_player_with_account("Alice", role="user")

    # 1. 先点亮 (0,0) [tx=0] 与 (16,0) [tx=1] 并渲染，随后人为把 tx=0 设为更早渲染的旧脏片、
    #    tx=1 设为刚渲染的热点脏片，再新增未渲染新瓦片 (32,0) [tx=2]。
    await client.post(
        "/v1/map/sync/chunks",
        headers={"Authorization": alice_auth},
        json={
            "dimension_key": "minecraft:overworld",
            "chunks": [{"cx": 0, "cz": 0}, {"cx": 16, "cz": 0}],
        },
    )
    async with async_session_factory() as session:
        await wm_service.run_render_cycle(
            session, trigger_reason="manual", dimension_key="minecraft:overworld"
        )

    await client.post(
        "/v1/map/sync/chunks",
        headers={"Authorization": alice_auth},
        json={
            "dimension_key": "minecraft:overworld",
            "chunks": [{"cx": 32, "cz": 0}],
        },
    )
    now = datetime.now(timezone.utc)
    async with async_session_factory() as session:
        rows = (await session.execute(select(LitChunk))).scalars().all()
        for row in rows:
            if row.tx == 0:
                row.dirty = True
                row.last_rendered_at = now - timedelta(hours=2)  # 旧脏片
            elif row.tx == 1:
                row.dirty = True
                row.last_rendered_at = now - timedelta(seconds=5)  # 刚渲完的热点脏片
        await session.commit()

    render_order: list[int] = []
    orig_render = wm_service.render_z0_tile_png

    def _recording_render(*args, **kwargs):
        tx_arg = args[2]
        render_order.append(tx_arg)
        return orig_render(*args, **kwargs)

    monkeypatch.setattr(wm_service, "render_z0_tile_png", _recording_render)
    async with async_session_factory() as session:
        await wm_service.run_render_cycle(
            session,
            trigger_reason="manual",
            dimension_key="minecraft:overworld",
            batch_size=1,
        )
    # 公平顺序：未渲染(tx=2) -> 旧脏(tx=0) -> 热点脏(tx=1)
    assert render_order == [2, 0, 1]

    # 2. 第 2 批抛异常：第 1 批保留，不残留 status="running" 僵尸记录，仅原地标记为 failed
    async with async_session_factory() as session:
        rows = (await session.execute(select(LitChunk))).scalars().all()
        for row in rows:
            row.dirty = True
        await session.commit()

    call_cnt = 0

    def _fail_on_second(*args, **kwargs):
        nonlocal call_cnt
        call_cnt += 1
        if call_cnt == 2:
            raise RuntimeError("simulated batch-2 boom")
        return orig_render(*args, **kwargs)

    monkeypatch.setattr(wm_service, "render_z0_tile_png", _fail_on_second)
    with pytest.raises(RuntimeError, match="simulated batch-2 boom"):
        async with async_session_factory() as session:
            await wm_service.run_render_cycle(
                session,
                trigger_reason="manual",
                dimension_key="minecraft:overworld",
                batch_size=1,
            )

    async with async_session_factory() as session:
        runs = (
            await session.execute(select(MapRenderRun).order_by(MapRenderRun.id.desc()))
        ).scalars().all()
        assert all(r.status != "running" for r in runs)
        latest = runs[0]
        assert latest.status == "failed"
        assert "simulated batch-2 boom" in (latest.error_message or "")
        assert latest.chunks_processed == 1


@pytest.mark.asyncio
async def test_render_busy_and_resume_missing_pyramid(client, tmp_path, monkeypatch):
    """重复请求显式冲突。中断后即使没有脏区块，也要补齐最后一批的高层瓦片。"""
    from sqlalchemy import delete, select
    from app.models.worldmap import MapTile
    from app.services.worldmap import service
    from app.schemas.worldmap import RenderProgressResponse

    monkeypatch.setenv("MAP_DATA_ROOT", str(tmp_path))
    monkeypatch.setenv("MC_WORLD_ROOT", "")
    _, auth = await seed_player_with_account("MapAdmin", role="admin")
    headers = {"Authorization": auth}
    with monkeypatch.context() as busy:
        busy.setattr(service, "_RENDER_PROGRESS", RenderProgressResponse(running=True))
        resp = await client.post("/v1/map/admin/render-now", headers=headers, json={"background": True})
        assert resp.status_code == 409

    dim = "minecraft:the_end"
    resp = await client.post("/v1/map/sync/chunks", headers=headers, json={
        "dimension_key": dim, "chunks": [{"cx": -1, "cz": 2}]
    })
    assert resp.status_code == 200
    async with async_session_factory() as session:
        await run_render_cycle(session, dimension_key=dim)
        await session.execute(delete(MapTile).where(MapTile.z <= -2))
        await session.commit()
        repaired = await run_render_cycle(session, dimension_key=dim)
        assert repaired.chunks_processed == 0 and repaired.tiles_updated == 3
        assert set((await session.scalars(select(MapTile.z))).all()) == {0, -1, -2, -3, -4}
        again = await run_render_cycle(session, dimension_key=dim)
        assert again.tiles_updated == 0
