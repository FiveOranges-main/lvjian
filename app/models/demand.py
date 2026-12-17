"""出行需求结构：开题报告定义的 8 类字段，作为对话抽取与规则校验的数据契约。"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

Transport = Literal["walk", "bike", "transit", "car"]
Pace = Literal["relaxed", "moderate", "tight"]

# 节奏强度 -> 单次通勤时长上限（分钟），对应校验规则 R3
PACE_TRAVEL_LIMIT: dict[str, int] = {
    "relaxed": 30,
    "moderate": 45,
    "tight": 60,
}


class Demand(BaseModel):
    """一份可计算的出行需求。"""

    destination: str = Field(description="目的地城市")
    dates: tuple[str, str] = Field(description="起止日期 (YYYY-MM-DD, YYYY-MM-DD)")
    days: int = Field(gt=0, le=15, description="出行天数")
    people: int = Field(gt=0, le=20, default=1, description="出行人数")
    budget: float = Field(gt=0, description="人均总预算（元）")
    transport: Transport = "transit"
    interests: list[str] = Field(default_factory=list, description="兴趣偏好标签")
    pace: Pace = "moderate"
    origin: str | None = Field(default=None, description="常住地，用于解析「周边」")
    radius_km: float | None = Field(default=None, gt=0, description="可接受出行半径（公里）")

    @property
    def daily_budget(self) -> float:
        """人均每日预算上限，用于校验规则 R4。"""
        return self.budget / self.days

    @property
    def max_scenic(self) -> int:
        """每日景点数上限：轻松 2 个，适中/紧凑 3 个。"""
        return 2 if self.pace == "relaxed" else 3

    def summary(self) -> str:
        transport_label = {"walk": "步行", "bike": "骑行", "transit": "公共交通", "car": "驾车"}.get(
            self.transport, self.transport
        )
        pace_label = {"relaxed": "轻松", "moderate": "适中", "tight": "紧凑"}.get(
            self.pace, self.pace
        )
        return (
            f"{self.destination} {self.days} 天（{self.dates[0]} 至 {self.dates[1]}），"
            f"{self.people} 人，人均预算 {self.budget:.0f} 元，"
            f"交通方式 {transport_label}，节奏 {pace_label}"
        )


class DemandDraft(BaseModel):
    """对话阶段的宽松需求草稿：允许字段缺失，由多轮追问逐步补全。"""

    destination: str | None = None
    dates: tuple[str, str] | None = None
    days: int | None = Field(default=None, gt=0, le=15)
    people: int = Field(default=1, gt=0, le=20)
    budget: float | None = Field(default=None, gt=0)
    transport: Transport = "transit"
    interests: list[str] = Field(default_factory=list)
    pace: Pace = "moderate"
    origin: str | None = None
    radius_km: float | None = None
    missing: list[str] = Field(default_factory=list)
    questions: list[str] = Field(default_factory=list)

    @property
    def is_ready(self) -> bool:
        """关键字段齐全，可以复述确认。"""
        return bool(self.destination and self.dates and self.days and self.budget)

    def to_demand(self) -> Demand:
        """用户确认后转为可计算需求。"""
        assert self.destination is not None
        assert self.dates is not None
        assert self.days is not None
        assert self.budget is not None
        return Demand(
            destination=self.destination,
            dates=self.dates,
            days=self.days,
            people=self.people,
            budget=self.budget,
            transport=self.transport,
            interests=self.interests,
            pace=self.pace,
            origin=self.origin,
            radius_km=self.radius_km,
        )
