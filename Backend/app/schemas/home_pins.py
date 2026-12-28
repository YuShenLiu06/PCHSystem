from typing import Annotated

from pydantic import BaseModel, Field, field_validator

SheetId = Annotated[int, Field(strict=True, ge=1, le=2**63 - 1)]


class HomePins(BaseModel):
    sheet_ids: list[SheetId] = Field(max_length=4, description="首页置顶项目 ID，按显示顺序排列")

    @field_validator("sheet_ids")
    @classmethod
    def require_unique_ids(cls, sheet_ids: list[int]) -> list[int]:
        if len(set(sheet_ids)) != len(sheet_ids):
            raise ValueError("项目 ID 不得重复")
        return sheet_ids
