from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.home_pins import HomePin
from app.models.sheet import SHEET_PHASE_ACTIVE_SET, Sheet
from app.models.user import WebAccount


class PinSheetUnavailable(Exception):
    """有项目已归档、已删除或不可见。"""


async def list_pins(session: AsyncSession, account_id: int) -> list[int]:
    # 项目列表和详情向所有已认证 Web 账号开放，包括无玩家身份的账号。
    sheet_ids = await session.scalars(
        select(HomePin.sheet_id)
        .join(Sheet, Sheet.id == HomePin.sheet_id)
        .where(HomePin.account_id == account_id, Sheet.status.in_(SHEET_PHASE_ACTIVE_SET))
        .order_by(HomePin.position)
    )
    return list(sheet_ids)


async def replace_pins(session: AsyncSession, account_id: int, sheet_ids: list[int]) -> None:
    # 锁账号行，确保两次并发全量替换按顺序执行，初始没有置顶时同样有效。
    account = await session.execute(
        select(WebAccount.id).where(WebAccount.id == account_id).with_for_update(key_share=True)
    )
    account.scalar_one()

    if sheet_ids:
        # 共享项目行锁允许其他账号同时置顶，并防止校验后、写入前项目被归档或删除。
        visible_sheet_ids = await session.scalars(
            select(Sheet.id)
            .where(Sheet.id.in_(sheet_ids), Sheet.status.in_(SHEET_PHASE_ACTIVE_SET))
            .order_by(Sheet.id)
            .with_for_update(read=True)
        )
        if set(visible_sheet_ids) != set(sheet_ids):
            raise PinSheetUnavailable

    await session.execute(delete(HomePin).where(HomePin.account_id == account_id))
    session.add_all(
        HomePin(account_id=account_id, sheet_id=sheet_id, position=position)
        for position, sheet_id in enumerate(sheet_ids)
    )
