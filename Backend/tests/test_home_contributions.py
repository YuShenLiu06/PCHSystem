from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import pytest

from app.api import deps
from app.core.db import async_session_factory
from app.core.jwt import create_access_token
from app.models.construction import Participant, ReportEvent
from app.models.sheet import Sheet, SheetRow, SheetRowContributor
from app.models.user import Player, WebAccount
from app.repositories import home_repo
from app.repositories.sheet_repo import MODE_LOCK, MODE_PROGRESS
from tests.conftest import seed_player_with_account


@pytest.fixture
def fixed_home_date(monkeypatch):
    class FixedTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 28, 9, tzinfo=UTC).astimezone(tz)

    monkeypatch.setattr(home_repo, "datetime", FixedTime)


async def test_contributions_requires_web_access_token(client, monkeypatch):
    monkeypatch.setattr(deps._settings, "mcdr_service_token", "home-test")
    player_uuid, _ = await seed_player_with_account()

    for headers in (
        {},
        {"Authorization": "Bearer invalid"},
        {"X-Service-Token": "home-test", "X-Player-UUID": str(player_uuid)},
    ):
        response = await client.get("/me/contributions", headers=headers)
        assert response.status_code == 401


async def test_contributions_empty_for_account_without_players(client):
    async with async_session_factory() as session:
        account = WebAccount(role="user")
        session.add(account)
        await session.commit()

    token = create_access_token(account.id, account.role)
    response = await client.get(
        "/me/contributions", headers={"Authorization": f"Bearer {token}"}
    )

    assert response.status_code == 200
    daily = response.json()["daily"]
    assert len(daily) == 14
    assert all(entry["net_blocks"] == entry["activity_count"] == 0 for entry in daily)
    assert response.json()["materials"] == []
    assert response.json()["activity"] == []


async def test_contributions_groups_accepted_events_by_beijing_day(client, fixed_home_date):
    player_uuid, bearer = await seed_player_with_account()
    other_uuid, _ = await seed_player_with_account("bob")
    first_day = datetime(2026, 12, 14, 16, tzinfo=UTC)
    today = datetime(2026, 12, 27, 16, tzinfo=UTC)

    async with async_session_factory() as session:
        player = await session.get(Player, player_uuid)
        other = await session.get(Player, other_uuid)
        for owner, at, action, net in (
            (player, first_day - timedelta(seconds=1), "accepted", 99),
            (player, first_day, "accepted", 4),
            (player, today - timedelta(seconds=1), "accepted", 10),
            (player, today, "accepted", -5),
            (player, today, "accepted", 2),
            (player, today, "accepted", None),
            (player, today, "skipped", 90),
            (other, today, "accepted", 80),
            (player, today + timedelta(days=1), "accepted", 60),
        ):
            session.add(
                ReportEvent(
                    account_id=owner.web_account_id,
                    player_uuid=owner.uuid,
                    recorded_at=at,
                    action=action,
                    reason="",
                    net_delta=net,
                )
            )
        await session.commit()

    response = await client.get("/me/contributions", headers={"Authorization": bearer})

    assert response.status_code == 200
    assert response.json()["daily"] == [
        {
            "day": f"2026-12-{day:02d}",
            "net_blocks": {15: 4, 27: 10, 28: -3}.get(day, 0),
            "activity_count": 0,
        }
        for day in range(15, 29)
    ]
    assert response.json()["activity"] == []


async def test_contributions_limits_and_merges_own_material_rows(client):
    player_uuid, bearer = await seed_player_with_account()
    other_uuid, _ = await seed_player_with_account("bob")
    alt_uuid = uuid4()
    baseline = datetime(2026, 12, 27, 10, tzinfo=UTC)

    async with async_session_factory() as session:
        player = await session.get(Player, player_uuid)
        other = await session.get(Player, other_uuid)
        session.add(
            Player(uuid=alt_uuid, current_name="aliceAlt", web_account_id=player.web_account_id)
        )
        sheet = Sheet(owner_uuid=other_uuid, title="材料清单")
        session.add(sheet)
        await session.flush()

        progress = SheetRow(
            sheet_id=sheet.id,
            item_name="石头",
            mode=MODE_PROGRESS,
            delivered_qty=28,
            updated_at=baseline + timedelta(hours=7),
        )
        older_lock_rows = [
            SheetRow(
                sheet_id=sheet.id,
                item_name=f"木材 {index}",
                mode=MODE_LOCK,
                status="claimed",
                claimant_uuid=alt_uuid,
                delivered_qty=index + 1,
                updated_at=baseline + timedelta(hours=index // 2),
            )
            for index in range(7)
        ]
        session.add_all([progress, *older_lock_rows])
        session.add_all([
            SheetRow(
                sheet_id=sheet.id,
                item_name="其他玩家锁定行",
                mode=MODE_LOCK,
                status="claimed",
                claimant_uuid=other_uuid,
                delivered_qty=30,
                updated_at=baseline + timedelta(hours=8),
            ),
            SheetRow(
                sheet_id=sheet.id,
                item_name="本账号未交付",
                mode=MODE_LOCK,
                status="claimed",
                claimant_uuid=player_uuid,
                delivered_qty=0,
                updated_at=baseline + timedelta(hours=8),
            ),
        ])
        await session.flush()
        session.add_all([
            SheetRowContributor(
                row_id=progress.id, player_uuid=contributor, contributed_qty=quantity
            )
            for contributor, quantity in [(player_uuid, 3), (alt_uuid, 5), (other_uuid, 20)]
        ])
        await session.commit()

    response = await client.get(
        "/me/contributions",
        params={"account_id": other.web_account_id},
        headers={"Authorization": bearer},
    )

    assert response.status_code == 200
    materials = response.json()["materials"]
    assert [row["item_name"] for row in materials] == [
        "石头", "木材 6", "木材 5", "木材 4", "木材 3", "木材 2"
    ]
    assert [row["quantity"] for row in materials] == [8, 7, 6, 5, 4, 3]
    assert all(
        row["sheet_id"] == sheet.id and row["sheet_title"] == sheet.title
        for row in materials
    )
    assert datetime.fromisoformat(materials[0]["row_updated_at"]) == progress.updated_at


async def test_contributions_counts_distinct_project_activities_in_beijing(client, fixed_home_date):
    player_uuid, bearer = await seed_player_with_account()
    other_uuid, _ = await seed_player_with_account("bob")
    alt_uuid = uuid4()
    midnight = datetime(2026, 12, 27, 16, tzinfo=UTC)
    before_midnight = midnight - timedelta(seconds=1)

    async with async_session_factory() as session:
        player = await session.get(Player, player_uuid)
        other = await session.get(Player, other_uuid)
        own_id = player.web_account_id
        session.add(Player(uuid=alt_uuid, current_name="aliceAlt", web_account_id=own_id))
        first = Sheet(owner_uuid=other_uuid, title="主项目")
        second = Sheet(owner_uuid=other_uuid, title="次项目")
        session.add_all([first, second])
        await session.flush()

        progress = SheetRow(sheet_id=first.id, item_name="石头", mode=MODE_PROGRESS)
        empty = SheetRow(sheet_id=second.id, item_name="木材", mode=MODE_PROGRESS)
        lock = SheetRow(
            sheet_id=second.id, item_name="木板", mode=MODE_LOCK,
            claimant_uuid=player_uuid, delivered_qty=4, status="claimed",
            updated_at=midnight,
        )
        session.add_all([progress, empty, lock])
        await session.flush()
        session.add_all([
            SheetRowContributor(row_id=progress.id, player_uuid=player_uuid, contributed_qty=2,
                                joined_at=midnight + timedelta(minutes=10)),
            SheetRowContributor(row_id=progress.id, player_uuid=alt_uuid, contributed_qty=1,
                                joined_at=midnight + timedelta(minutes=11)),
            SheetRowContributor(row_id=empty.id, player_uuid=other_uuid, contributed_qty=9,
                                joined_at=midnight),
            SheetRowContributor(row_id=empty.id, player_uuid=player_uuid, contributed_qty=0,
                                joined_at=midnight),
        ])
        for account_id, sheet_id, at, action, net in (
            (own_id, first.id, before_midnight, "accepted", 9),
            (own_id, first.id, midnight, "accepted", 2),
            (own_id, first.id, midnight + timedelta(minutes=20), "accepted", -3),
            (own_id, second.id, midnight + timedelta(minutes=30), "accepted", 5),
            (own_id, second.id, midnight + timedelta(minutes=31), "skipped", 80),
            (other.web_account_id, first.id, midnight + timedelta(minutes=40), "accepted", 90),
        ):
            session.add(ReportEvent(
                account_id=account_id, sheet_id=sheet_id, recorded_at=at,
                action=action, reason="", net_delta=net,
            ))
        for account_id, sheet_id, at in (
            (own_id, first.id, midnight + timedelta(minutes=4)),
            (own_id, first.id, midnight + timedelta(minutes=5)),
            (other.web_account_id, second.id, midnight + timedelta(minutes=6)),
        ):
            session.add(Participant(
                web_account_id=account_id, sheet_id=sheet_id, join_source="manual",
                joined_at=at, left_at=at + timedelta(seconds=1), left_reason="manual_leave",
            ))
        await session.commit()

    headers = {"Authorization": bearer}
    response = await client.get("/me/contributions", params={"days": 365}, headers=headers)
    assert response.status_code == 200
    payload = response.json()
    assert len(payload["daily"]) == 365
    assert payload["daily"][0] == {"day": "2025-12-29", "net_blocks": 0, "activity_count": 0}
    assert payload["daily"][-2:] == [
        {"day": "2026-12-27", "net_blocks": 9, "activity_count": 1},
        {"day": "2026-12-28", "net_blocks": 4, "activity_count": 4},
    ]
    assert payload["activity"] == [
        {"day": day, "kind": kind, "sheet_id": sheet.id, "sheet_title": sheet.title}
        for day, kind, sheet in (
            ("2026-12-28", "construction", second),
            ("2026-12-28", "construction", first),
            ("2026-12-28", "materials", first),
            ("2026-12-28", "joined", first),
            ("2026-12-27", "construction", first),
        )
    ]

    filtered = await client.get(
        "/me/contributions", params={"day": "2026-12-27", "days": 365}, headers=headers
    )
    assert filtered.status_code == 200
    assert filtered.json() == {**payload, "activity": payload["activity"][-1:]}


async def test_contributions_limits_activity_beyond_daily_window(client, fixed_home_date):
    player_uuid, bearer = await seed_player_with_account()
    old_day = datetime(2026, 11, 5, 0, tzinfo=UTC)

    async with async_session_factory() as session:
        player = await session.get(Player, player_uuid)
        sheets = [Sheet(owner_uuid=player_uuid, title=f"项目 {index}") for index in range(10)]
        session.add_all(sheets)
        await session.flush()
        session.add_all([
            ReportEvent(account_id=player.web_account_id, sheet_id=sheet.id, action="accepted",
                        reason="", net_delta=1, recorded_at=old_day + timedelta(minutes=index))
            for index, sheet in enumerate(sheets)
        ])
        await session.commit()

    headers = {"Authorization": bearer}
    unfiltered = await client.get("/me/contributions", headers=headers)
    assert unfiltered.status_code == 200
    payload = unfiltered.json()
    assert len(payload["daily"]) == 14
    assert all(entry["activity_count"] == 0 for entry in payload["daily"])
    assert [entry["sheet_id"] for entry in payload["activity"]] == [
        sheet.id for sheet in reversed(sheets[-8:])
    ]

    for day, expected_activity in (
        (old_day.date(), payload["activity"]), (date(2026, 11, 6), []), (date.min, []),
    ):
        filtered = await client.get("/me/contributions", params={"day": day.isoformat()}, headers=headers)
        assert filtered.status_code == 200
        assert filtered.json() == {**payload, "activity": expected_activity}

    annual = await client.get(
        "/me/contributions", params={"day": "2026-11-06", "days": 365}, headers=headers
    )
    assert annual.status_code == 200
    assert annual.json()["activity"] == []
    assert next(entry for entry in annual.json()["daily"] if entry["day"] == "2026-11-05") == {
        "day": "2026-11-05", "net_blocks": 10, "activity_count": 10,
    }

    invalid = await client.get("/me/contributions", params={"days": 366, "day": "明天"}, headers=headers)
    assert invalid.status_code == 422
