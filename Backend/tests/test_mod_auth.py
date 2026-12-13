"""客户端模组一次性授权码签发与兑换集成测试。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from httpx import AsyncClient
from sqlalchemy import update

from app.core.db import async_session_factory
from app.core.jwt import decode_token
from app.models.user import ModAuthCode
from app.services.auth_service import mod_exchange_by_ip
from tests.conftest import seed_player_with_account


@pytest.fixture(autouse=True)
def _reset_mod_exchange_limiter():
    mod_exchange_by_ip._hits.clear()
    yield
    mod_exchange_by_ip._hits.clear()


@pytest.mark.asyncio
async def test_mod_auth_code_requires_web_jwt(client: AsyncClient):
    resp = await client.post("/auth/mod-code", json={"mod_id": "voxelmap"})
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_mod_auth_code_roundtrip_single_use_and_refresh_keeps_mod_id(
    client: AsyncClient,
):
    player_uuid, bearer = await seed_player_with_account(
        name="SteveMap", role="user"
    )
    account_id = int(decode_token(bearer.removeprefix("Bearer "))["sub"])

    # 1. 已登录网页签发一次性授权码（临时账号也允许）
    issue_resp = await client.post(
        "/auth/mod-code",
        json={"mod_id": "voxelmap", "ttl_seconds": 120},
        headers={"Authorization": bearer},
    )
    assert issue_resp.status_code == 200
    issue_data = issue_resp.json()
    code = issue_data["code"]
    assert code.startswith("PCH-") and len(code) == 13
    assert issue_data["mod_id"] == "voxelmap"
    assert issue_data["expires_in"] == 120

    # 2. 容错大小写/去连字符兑换 JWT 对
    messy_code = code.lower().replace("-", "  ")
    ex_resp = await client.post("/auth/mod-exchange", json={"code": messy_code})
    assert ex_resp.status_code == 200
    ex_data = ex_resp.json()
    assert ex_data["account"]["id"] == account_id
    assert ex_data["player"]["uuid"] == str(player_uuid)

    access_payload = decode_token(ex_data["access_token"])
    refresh_payload = decode_token(ex_data["refresh_token"])
    assert access_payload["mod_id"] == "voxelmap"
    assert refresh_payload["mod_id"] == "voxelmap"
    assert access_payload["sub"] == str(account_id)

    # 3. 兑换后的 JWT 可直接访问地图同步接口
    worlds_resp = await client.get(
        "/v1/map/worlds",
        headers={"Authorization": f"Bearer {ex_data['access_token']}"},
    )
    assert worlds_resp.status_code == 200

    # 4. 一次性防重放：再次兑换必须 401
    replay = await client.post("/auth/mod-exchange", json={"code": code})
    assert replay.status_code == 401

    # 5. refresh 续签保留 mod_id claim
    ref_resp = await client.post(
        "/auth/refresh", json={"refresh_token": ex_data["refresh_token"]}
    )
    assert ref_resp.status_code == 200
    new_access = decode_token(ref_resp.json()["access_token"])
    new_refresh = decode_token(ref_resp.json()["refresh_token"])
    assert new_access["mod_id"] == "voxelmap"
    assert new_refresh["mod_id"] == "voxelmap"


@pytest.mark.asyncio
async def test_mod_auth_code_reissue_revokes_previous_and_expired_rejected(
    client: AsyncClient,
):
    _, bearer = await seed_player_with_account(name="AlexMap", role="user")
    headers = {"Authorization": bearer}

    r1 = await client.post("/auth/mod-code", json={"mod_id": "voxelmap"}, headers=headers)
    code1 = r1.json()["code"]
    r2 = await client.post("/auth/mod-code", json={"mod_id": "voxelmap"}, headers=headers)
    code2 = r2.json()["code"]
    assert code1 != code2

    # 旧码应已软失效
    old_ex = await client.post("/auth/mod-exchange", json={"code": code1})
    assert old_ex.status_code == 401

    # 人为将新码置为过期 → 兑换 401
    async with async_session_factory() as session:
        await session.execute(
            update(ModAuthCode)
            .where(ModAuthCode.code == code2)
            .values(expires_at=datetime.now(timezone.utc) - timedelta(seconds=10))
        )
        await session.commit()

    exp_ex = await client.post("/auth/mod-exchange", json={"code": code2})
    assert exp_ex.status_code == 401
