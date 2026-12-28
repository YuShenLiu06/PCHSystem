from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, Index, SmallInteger, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class HomePin(Base):
    """按 Web 账号保存的首页置顶项目。"""

    __tablename__ = "home_pins"
    __table_args__ = (
        UniqueConstraint("account_id", "position", name="uq_home_pins_account_position"),
        CheckConstraint("position BETWEEN 0 AND 3", name="ck_home_pins_position"),
        Index("ix_home_pins_sheet", "sheet_id"),
        {"schema": "users"},
    )

    account_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.web_accounts.id", ondelete="CASCADE"), primary_key=True
    )
    sheet_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("sheets.sheets.id", ondelete="CASCADE"), primary_key=True
    )
    position: Mapped[int] = mapped_column(SmallInteger, nullable=False)
