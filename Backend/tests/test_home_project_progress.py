from datetime import UTC, datetime
from decimal import Decimal

from app.core.db import async_session_factory
from app.models.construction import PlacementRecord
from app.models.sheet import Sheet, SheetRow
from app.models.user import Player
from tests.conftest import seed_player_with_account


async def test_project_progress_requires_jwt_and_bounds_sheet_ids(client):
    _, bearer = await seed_player_with_account()
    path = "/me/project-progress"
    headers = {"Authorization": bearer}

    assert (await client.get(path, params={"sheet_ids": 1})).status_code == 401
    for params in ({}, {"sheet_ids": [1, 2, 3, 4, 5]}, {"sheet_ids": 0}, {"sheet_ids": 2**63}):
        assert (await client.get(path, params=params, headers=headers)).status_code == 422


async def test_project_progress_aggregates_by_project_phase(client):
    viewer_uuid, bearer = await seed_player_with_account()
    owner_uuid, _ = await seed_player_with_account("bob")

    async with async_session_factory() as session:
        viewer = await session.get(Player, viewer_uuid)
        owner = await session.get(Player, owner_uuid)
        collecting = Sheet(owner_uuid=owner_uuid, title="收集项目")
        constructing = Sheet(owner_uuid=owner_uuid, title="施工项目", status="constructing")
        empty = Sheet(owner_uuid=owner_uuid, title="无目标项目", status="constructing")
        archived = Sheet(
            owner_uuid=owner_uuid, title="历史项目", status="archived",
            archived_path="projects/archived/index.md", archived_at=datetime.now(UTC),
        )
        session.add_all([collecting, constructing, empty, archived])
        await session.flush()
        collection_parent = SheetRow(
            sheet_id=collecting.id, item_name="木板", need_qty=10, delivered_qty=25
        )
        build_parent = SheetRow(
            sheet_id=constructing.id, item_name="石材", registry_id="minecraft:stone", need_qty=5
        )
        session.add_all([collection_parent, build_parent])
        await session.flush()
        session.add_all([
            SheetRow(
                sheet_id=collecting.id, item_name="子材料", registry_id="minecraft:stick",
                parent_row_id=collection_parent.id, qty_per_unit=Decimal(10),
                need_qty=100, delivered_qty=100,
            ),
            SheetRow(sheet_id=collecting.id, item_name="沙子", need_qty=12, delivered_qty=-3),
            SheetRow(sheet_id=collecting.id, item_name="铁锭", need_qty=5, delivered_qty=2),
            SheetRow(sheet_id=collecting.id, item_name="自由交付", need_qty=0, delivered_qty=200),
            SheetRow(
                sheet_id=constructing.id, item_name="子石材", registry_id="minecraft:stone",
                parent_row_id=build_parent.id, qty_per_unit=Decimal("1.4"), need_qty=7,
            ),
            SheetRow(sheet_id=constructing.id, item_name="木板", registry_id="minecraft:oak_planks", need_qty=6),
            SheetRow(sheet_id=constructing.id, item_name="沙子", registry_id="minecraft:sand", need_qty=5),
            SheetRow(sheet_id=constructing.id, item_name="砖块", registry_id="minecraft:bricks", need_qty=9),
            SheetRow(sheet_id=constructing.id, item_name="自定义材料", need_qty=100),
            SheetRow(sheet_id=constructing.id, item_name="空注册名材料", registry_id="", need_qty=200),
            SheetRow(sheet_id=empty.id, item_name="说明行", need_qty=100),
        ])
        for account_id, registry_id, net in (
            (viewer.web_account_id, "minecraft:stone", 20),
            (owner.web_account_id, "minecraft:stone", 2),
            (viewer.web_account_id, "minecraft:oak_planks", 2),
            (owner.web_account_id, "minecraft:oak_planks", -6),
            (owner.web_account_id, "minecraft:sand", 3),
            (viewer.web_account_id, "minecraft:stick", 50),
        ):
            session.add(PlacementRecord(
                sheet_id=constructing.id, account_id=account_id, registry_id=registry_id,
                placed_qty=max(net, 0), broken_qty=max(-net, 0), net_qty=net,
            ))
        await session.commit()

    headers = {"Authorization": bearer}
    path = "/me/project-progress"
    response = await client.get(
        path, params={"sheet_ids": [constructing.id, empty.id, collecting.id, archived.id]},
        headers=headers,
    )
    assert response.status_code == 200
    assert response.json() == [
        {"sheet_id": constructing.id, "status": "constructing", "completed": 15, "required": 32},
        {"sheet_id": empty.id, "status": "constructing", "completed": 0, "required": 0},
        {"sheet_id": collecting.id, "status": "collecting", "completed": 12, "required": 27},
    ]

    missing = await client.get(path, params={"sheet_ids": [archived.id, archived.id + 1]}, headers=headers)
    assert missing.status_code == 200
    assert missing.json() == []

    duplicate = await client.get(path, params={"sheet_ids": [collecting.id, collecting.id]}, headers=headers)
    assert duplicate.status_code == 200
    assert duplicate.json() == response.json()[-1:]
