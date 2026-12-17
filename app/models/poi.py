"""统一地点记录：工具返回的原始数据经预处理后一律转换为本结构（开题报告 8 字段）。"""
from __future__ import annotations

from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field

Coord = tuple[float, float]  # (经度, 纬度)，统一采用 GCJ-02


class Category(str, Enum):
    """平台类目映射后的六类。"""

    SCENIC = "景点"
    RESTAURANT = "餐饮"
    HOTEL = "住宿"
    HUB = "交通枢纽"
    DISTRICT = "商圈"
    OTHER = "其他"


class POI(BaseModel):
    """内部地点记录。"""

    id: str = Field(description="内部编号，模型只引用它")
    name: str
    coord: Coord
    category: Category
    rating: float | None = Field(default=None, description="评分缺失保持空缺，不用默认值填补")
    cost: float = Field(default=0.0, description="人均消费（元）")
    open_hours: tuple[str, str] = ("08:30", "17:30")
    stay_minutes: int = Field(default=60, ge=0, description="建议游玩时长")
    estimated: dict[str, bool] = Field(
        default_factory=dict, description="标记哪些字段是估算值，如 {'open_hours': True}"
    )
    source: str = Field(default="mock", description="来源，用于同名合并时判断优先级")
    source_priority: int = Field(default=0, description="来源优先级，数值越大越优先")
    extra_hours: list[tuple[str, str]] = Field(
        default_factory=list, description="额外营业时段，供时刻顺延使用"
    )
    business_status: str = Field(default="", description="接口返回的营业状态")
    price_mode: Literal["per_person", "per_room"] = Field(
        default="per_person", description="住宿按间计价，其余按人计价"
    )

    @property
    def sessions(self) -> list[tuple[str, str]]:
        """当日所有可用营业时段，主时段在前。"""
        return [self.open_hours, *self.extra_hours]

    @property
    def open_minutes(self) -> int:
        return _to_minutes(self.open_hours[0])

    @property
    def close_minutes(self) -> int:
        return _to_minutes(self.open_hours[1])


def _to_minutes(hhmm: str) -> int:
    """把 'HH:MM' 转成自 00:00 起的分钟数。"""
    hour, minute = hhmm.split(":")
    return int(hour) * 60 + int(minute)
