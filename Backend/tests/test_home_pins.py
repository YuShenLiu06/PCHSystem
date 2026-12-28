import asyncio
from datetime import UTC, datetime

import pytest

from app.core.db import async_session_factory
from app.core.jwt import create_access_token
from app.models.sheet import SHEET_PHASE_ARCHIVED, SHEET_PHASE_CONSTRUCTING, Sheet
from app.models.user import WebAccount
from tests.conftest import seed_player_with_account


async def _seed_sheets(owner_uuid, count=2):
    async with async_session_factory() as session:
        sheets = [Sheet(owner_uuid=owner_uuid, title=f"项目 {index}") for index in range(count)]
        sheets[-1].status = SHEET_PHASE_CONSTRUCTING
        session.add_all(sheets)
        await session.commit()
        return [sheet.id for sheet in sheets]


async def test_pins_order_replace_clear_and_isolate_accounts(client):
    owner_uuid, owner_token = await seed_player_with_account()
    first, second = await _seed_sheets(owner_uuid)
    async with async_session_factory() as session:
        account = WebAccount(role="user")
        session.add(account)
        await session.commit()
    owner_headers = {"Authorization": owner_token}
    viewer_headers = {"Authorization": f"Bearer {create_access_token(account.id, account.role)}"}

    response = await client.get("/me/pins", headers=viewer_headers)
    assert response.status_code == 200
    assert response.json() == {"sheet_ids": []}
    response = await client.put("/me/pins", headers=owner_headers, json={"sheet_ids": [first]})
    assert response.status_code == 200

    for expected in ([second, first], [second, first], [second], []):
        body = {"sheet_ids": expected}
        response = await client.put("/me/pins", headers=viewer_headers, json=body)
        assert response.status_code == 200
        assert response.json() == body
        assert (await client.get("/me/pins", headers=viewer_headers)).json() == body
        assert (await client.get("/me/pins", headers=owner_headers)).json() == {"sheet_ids": [first]}


async def test_pins_require_web_access_token(client):
    for headers in ({}, {"Authorization": "Bearer invalid"}, {"X-Service-Token": "svc"}):
        assert (await client.get("/me/pins", headers=headers)).status_code == 401
        response = await client.put("/me/pins", headers=headers, json={"sheet_ids": []})
        assert response.status_code == 401


@pytest.mark.parametrize("sheet_ids", [[1, 1], [1, 2, 3, 4, 5], [0], ["1"], [True], [2**63]])
async def test_pins_reject_invalid_payload_shape(client, sheet_ids):
    _, token = await seed_player_with_account()
    response = await client.put(
        "/me/pins", headers={"Authorization": token}, json={"sheet_ids": sheet_ids}
    )
    assert response.status_code == 422


async def test_pins_filter_archived_and_cascade_deleted_sheets(client):
    owner_uuid, token = await seed_player_with_account()
    first, second, third = await _seed_sheets(owner_uuid, count=3)
    headers = {"Authorization": token}
    response = await client.put("/me/pins", headers=headers, json={"sheet_ids": [third, first, second]})
    assert response.status_code == 200

    async with async_session_factory() as session:
        archived = await session.get(Sheet, first)
        archived.status = SHEET_PHASE_ARCHIVED
        archived.archived_at = datetime.now(UTC)
        archived.archived_path = f"projects/{first}/index.md"
        await session.delete(await session.get(Sheet, third))
        await session.commit()

    response = await client.get("/me/pins", headers=headers)
    assert response.status_code == 200
    assert response.json() == {"sheet_ids": [second]}

    for unavailable in (first, third):
        response = await client.put("/me/pins", headers=headers, json={"sheet_ids": [second, unavailable]})
        assert response.status_code == 409
        assert (await client.get("/me/pins", headers=headers)).json() == {"sheet_ids": [second]}


async def test_concurrent_pin_replacement_preserves_whole_lists(client):
    owner_uuid, token = await seed_player_with_account()
    first, second, third, fourth = await _seed_sheets(owner_uuid, count=4)
    headers = {"Authorization": token}
    bodies = ({"sheet_ids": [first, third]}, {"sheet_ids": [fourth, second]})

    responses = await asyncio.gather(
        *(client.put("/me/pins", headers=headers, json=body) for body in bodies)
    )

    for response, body in zip(responses, bodies, strict=True):
        assert response.status_code == 200
        assert response.json() == body
    assert (await client.get("/me/pins", headers=headers)).json() in bodies
