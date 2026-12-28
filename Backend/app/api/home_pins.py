from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.exc import NoResultFound
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_account
from app.core.db import get_session
from app.models.user import WebAccount
from app.repositories import home_pins
from app.schemas.home_pins import HomePins

router = APIRouter(prefix="/me", tags=["home"])


@router.get("/pins", response_model=HomePins, summary="读取首页置顶项目")
async def get_home_pins(
    account: WebAccount = Depends(get_current_account),
    session: AsyncSession = Depends(get_session),
) -> HomePins:
    return HomePins(sheet_ids=await home_pins.list_pins(session, account.id))


@router.put("/pins", response_model=HomePins, summary="替换首页置顶项目")
async def put_home_pins(
    body: HomePins,
    account: WebAccount = Depends(get_current_account),
    session: AsyncSession = Depends(get_session),
) -> HomePins:
    try:
        await home_pins.replace_pins(session, account.id, body.sheet_ids)
    except NoResultFound as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "账号不存在") from exc
    except home_pins.PinSheetUnavailable as exc:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "有项目已结束或不可查看，请刷新项目列表后重试。"
        ) from exc

    await session.commit()
    return body
