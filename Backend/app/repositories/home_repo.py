from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import Date, and_, cast, func, literal, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.construction import Participant, PlacementRecord, ReportEvent
from app.models.sheet import (
    SHEET_PHASE_ACTIVE_SET,
    SHEET_PHASE_COLLECTING,
    SHEET_PHASE_CONSTRUCTING,
    Sheet,
    SheetRow,
    SheetRowContributor,
)
from app.models.user import Player
from app.repositories.sheet_repo import MODE_LOCK, MODE_PROGRESS

BEIJING = ZoneInfo("Asia/Shanghai")
DAILY_DAYS = 14
MATERIAL_LIMIT = 6
ACTIVITY_LIMIT = 8


def _activity_groups(account_id: int, start: datetime | None, end: datetime):
    def in_window(occurred_at):
        before_end = occurred_at < end
        if start is None:
            return (before_end,)
        return occurred_at >= start, before_end

    construction = (
        select(
            ReportEvent.sheet_id.label("sheet_id"),
            ReportEvent.recorded_at.label("occurred_at"),
            literal("construction").label("kind"),
            ReportEvent.net_delta.label("net_blocks"),
        )
        .where(
            ReportEvent.account_id == account_id,
            ReportEvent.action == "accepted",
            *in_window(ReportEvent.recorded_at),
        )
    )
    materials = (
        select(SheetRow.sheet_id, SheetRowContributor.joined_at, literal("materials"), literal(0))
        .join(SheetRow, SheetRow.id == SheetRowContributor.row_id)
        .join(Player, Player.uuid == SheetRowContributor.player_uuid)
        .where(
            Player.web_account_id == account_id,
            SheetRow.mode == MODE_PROGRESS,
            SheetRowContributor.contributed_qty > 0,
            *in_window(SheetRowContributor.joined_at),
        )
    )
    joined = (
        select(Participant.sheet_id, Participant.joined_at, literal("joined"), literal(0))
        .where(Participant.web_account_id == account_id, *in_window(Participant.joined_at))
    )
    events = union_all(construction, materials, joined).subquery()
    day = cast(func.timezone(BEIJING.key, events.c.occurred_at), Date)
    return (
        select(
            day.label("day"),
            events.c.sheet_id,
            events.c.kind,
            func.sum(events.c.net_blocks).label("net_blocks"),
            func.max(events.c.occurred_at).label("latest_at"),
        )
        .group_by(day, events.c.sheet_id, events.c.kind)
        .subquery()
    )


async def get_contribution_timeline(
    session: AsyncSession, account_id: int, days: int, activity_day: date | None
) -> tuple[list[tuple[date, int, int]], list[tuple[date, str, int, str]]]:
    today = datetime.now(BEIJING).date()
    tomorrow = today + timedelta(days=1)
    first_day = today - timedelta(days=days - 1)
    groups = _activity_groups(
        account_id,
        datetime.combine(first_day, time.min, BEIJING),
        datetime.combine(tomorrow, time.min, BEIJING),
    )
    # 无项目的施工记录可以贡献净放置量，不能计作项目动态。
    totals_stmt = select(
        groups.c.day,
        func.sum(groups.c.net_blocks),
        func.count(groups.c.sheet_id),
    ).group_by(groups.c.day)
    totals = {
        day: (int(net or 0), count)
        for day, net, count in (await session.execute(totals_stmt)).all()
    }
    dates = (first_day + timedelta(days=offset) for offset in range(days))
    daily = [(day, *totals.get(day, (0, 0))) for day in dates]

    # 最早日期的北京时间午夜换算成 UTC 会超出 datetime 的范围。
    if activity_day is not None and (activity_day == date.min or activity_day > today):
        return daily, []
    start = datetime.combine(activity_day, time.min, BEIJING) if activity_day else None
    end_day = activity_day + timedelta(days=1) if activity_day else tomorrow
    groups = _activity_groups(account_id, start, datetime.combine(end_day, time.min, BEIJING))
    activity_stmt = (
        select(groups.c.day, groups.c.kind, Sheet.id, Sheet.title)
        .join(Sheet, Sheet.id == groups.c.sheet_id)
        .order_by(groups.c.latest_at.desc(), Sheet.id.desc(), groups.c.kind)
        .limit(ACTIVITY_LIMIT)
    )
    activity = [tuple(row) for row in (await session.execute(activity_stmt)).all()]
    return daily, activity


async def get_recent_materials(
    session: AsyncSession, account_id: int
) -> list[tuple[int, str, str, int, datetime]]:
    own_uuids = select(Player.uuid).where(Player.web_account_id == account_id)
    lock = (
        select(SheetRow.id.label("row_id"), SheetRow.delivered_qty.label("quantity"))
        .where(SheetRow.mode == MODE_LOCK, SheetRow.claimant_uuid.in_(own_uuids))
    )
    progress = (
        select(SheetRowContributor.row_id, SheetRowContributor.contributed_qty)
        .join(SheetRow, SheetRow.id == SheetRowContributor.row_id)
        .where(
            SheetRow.mode == MODE_PROGRESS,
            SheetRowContributor.player_uuid.in_(own_uuids),
        )
    )
    contributions = union_all(lock, progress).subquery()
    quantity = func.sum(contributions.c.quantity)
    stmt = (
        select(Sheet.id, Sheet.title, SheetRow.item_name, quantity, SheetRow.updated_at)
        .select_from(contributions)
        .join(SheetRow, SheetRow.id == contributions.c.row_id)
        .join(Sheet, Sheet.id == SheetRow.sheet_id)
        .group_by(Sheet.id, SheetRow.id)
        .having(quantity > 0)
        .order_by(SheetRow.updated_at.desc(), SheetRow.id.desc())
        .limit(MATERIAL_LIMIT)
    )
    return [tuple(row) for row in (await session.execute(stmt)).all()]


async def get_project_progress(
    session: AsyncSession, sheet_ids: list[int]
) -> list[tuple[int, str, int, int]]:
    active = (
        select(Sheet.id.label("sheet_id"), Sheet.status)
        .where(Sheet.id.in_(sheet_ids), Sheet.status.in_(SHEET_PHASE_ACTIVE_SET))
        .cte()
    )
    row_need = func.greatest(SheetRow.need_qty, 0)
    collected = (
        select(
            SheetRow.sheet_id,
            func.sum(func.least(func.greatest(SheetRow.delivered_qty, 0), row_need)).label("completed"),
            func.sum(row_need).label("required"),
        )
        .join(active, active.c.sheet_id == SheetRow.sheet_id)
        .where(active.c.status == SHEET_PHASE_COLLECTING, SheetRow.parent_row_id.is_(None))
        .group_by(SheetRow.sheet_id)
    )

    # 施工量跨账号按注册名独立聚合，再与需求连接，避免材料行和账号数量互相放大。
    construction_ids = select(active.c.sheet_id).where(active.c.status == SHEET_PHASE_CONSTRUCTING)
    needs = (
        select(
            SheetRow.sheet_id,
            SheetRow.registry_id,
            func.greatest(func.sum(SheetRow.need_qty), 0).label("need"),
        )
        .where(SheetRow.sheet_id.in_(construction_ids), SheetRow.registry_id != "")
        .group_by(SheetRow.sheet_id, SheetRow.registry_id)
        .subquery()
    )
    placed = (
        select(PlacementRecord.sheet_id, PlacementRecord.registry_id, func.sum(PlacementRecord.net_qty).label("net"))
        .where(PlacementRecord.sheet_id.in_(construction_ids))
        .group_by(PlacementRecord.sheet_id, PlacementRecord.registry_id)
        .subquery()
    )
    built = (
        select(
            needs.c.sheet_id,
            func.sum(func.least(func.greatest(func.coalesce(placed.c.net, 0), 0), needs.c.need)),
            func.sum(needs.c.need),
        )
        .outerjoin(placed, and_(needs.c.sheet_id == placed.c.sheet_id, needs.c.registry_id == placed.c.registry_id))
        .group_by(needs.c.sheet_id)
    )
    progress = union_all(collected, built).subquery()
    stmt = select(
        active.c.sheet_id,
        active.c.status,
        func.coalesce(progress.c.completed, 0),
        func.coalesce(progress.c.required, 0),
    ).outerjoin(progress, progress.c.sheet_id == active.c.sheet_id)
    by_id = {
        sheet_id: (sheet_id, status, int(completed), int(required))
        for sheet_id, status, completed, required in (await session.execute(stmt)).all()
    }
    return [by_id[sheet_id] for sheet_id in dict.fromkeys(sheet_ids) if sheet_id in by_id]
