from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field

ProjectProgressSheetId = Annotated[int, Field(ge=1, le=2**63 - 1)]


class ProjectProgress(BaseModel):
    sheet_id: int
    status: Literal["constructing", "collecting"]
    completed: int = Field(ge=0)
    required: int = Field(ge=0)


class DailyContribution(BaseModel):
    day: date
    net_blocks: int
    activity_count: int = Field(ge=0)


class ContributionActivity(BaseModel):
    day: date
    kind: Literal["construction", "materials", "joined"]
    sheet_id: int
    sheet_title: str


class MaterialContribution(BaseModel):
    sheet_id: int
    sheet_title: str
    item_name: str
    quantity: int = Field(gt=0)
    row_updated_at: datetime = Field(description="材料清单行最后更新时间")


class MyContributionsResponse(BaseModel):
    daily: list[DailyContribution] = Field(min_length=1, max_length=365)
    materials: list[MaterialContribution] = Field(max_length=6)
    activity: list[ContributionActivity] = Field(max_length=8)
