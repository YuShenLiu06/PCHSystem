"""客户端模组一次性授权码仓储（防并发重放）。"""
import secrets
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user import ModAuthCode

# 剔除易混淆字符 0/O/1/I：8 位字符提供 32^8 ≈ 1.1e12 组合空间
_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def generate_mod_auth_code() -> str:
    """生成人类可读的一次性授权码（格式：PCH-XXXX-XXXX）。"""
    part1 = "".join(secrets.choice(_ALPHABET) for _ in range(4))
    part2 = "".join(secrets.choice(_ALPHABET) for _ in range(4))
    return f"PCH-{part1}-{part2}"


def normalize_mod_auth_code(raw: str) -> str:
    """容错归一化玩家粘贴/手输的授权码（去空白、转大写、补回 PCH-XXXX-XXXX）。"""
    compact = "".join(ch for ch in raw.strip().upper() if ch.isalnum())
    if compact.startswith("PCH") and len(compact) == 11:
        body = compact[3:]
        return f"PCH-{body[:4]}-{body[4:]}"
    if len(compact) == 8:
        return f"PCH-{compact[:4]}-{compact[4:]}"
    return raw.strip().upper()


async def revoke_active_mod_codes(
    session: AsyncSession, account_id: int, mod_id: str
) -> int:
    """将同一账号+模组未消费的旧授权码软失效，避免堆积。"""
    stmt = (
        update(ModAuthCode)
        .where(
            ModAuthCode.account_id == account_id,
            ModAuthCode.mod_id == mod_id,
            ModAuthCode.used_at.is_(None),
        )
        .values(used_at=datetime.now(timezone.utc))
    )
    res = await session.execute(stmt)
    return res.rowcount


async def issue_mod_auth_code(
    session: AsyncSession,
    *,
    account_id: int,
    active_uuid: uuid.UUID | None,
    mod_id: str,
    ttl_seconds: int,
    issued_ip: str | None = None,
) -> ModAuthCode:
    """签发一次性模组授权码。"""
    await revoke_active_mod_codes(session, account_id, mod_id)
    now = datetime.now(timezone.utc)
    # 极低概率碰撞兜底重试
    for _ in range(5):
        candidate = generate_mod_auth_code()
        exists = (
            await session.execute(
                select(ModAuthCode.code).where(ModAuthCode.code == candidate)
            )
        ).scalar_one_or_none()
        if exists is None:
            record = ModAuthCode(
                code=candidate,
                account_id=account_id,
                active_uuid=active_uuid,
                mod_id=mod_id,
                expires_at=now + timedelta(seconds=ttl_seconds),
                issued_ip=issued_ip,
            )
            session.add(record)
            await session.flush()
            return record
    raise RuntimeError("failed to allocate unique mod auth code")


async def exchange_mod_auth_code(
    session: AsyncSession,
    raw_code: str,
    *,
    exchanged_ip: str | None = None,
) -> ModAuthCode | None:
    """原子消费一次模组授权码；不存在/已使用/已过期返回 None。"""
    code = normalize_mod_auth_code(raw_code)
    stmt = (
        select(ModAuthCode)
        .where(ModAuthCode.code == code)
        .with_for_update()
    )
    record = (await session.execute(stmt)).scalar_one_or_none()
    now = datetime.now(timezone.utc)
    if (
        record is None
        or record.used_at is not None
        or record.expires_at < now
    ):
        return None
    record.used_at = now
    record.exchanged_ip = exchanged_ip
    await session.flush()
    return record
