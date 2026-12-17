"""行程方案、模型结构化输出与校验违规项的数据模型。"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from app.models.demand import Demand
from app.models.poi import Category, POI


class ItineraryItem(BaseModel):
    """带时刻的行程项，由代码推进时间轴生成，不由模型直接填写时刻。"""

    poi_id: str
    name: str
    category: Category
    start_time: str
    end_time: str
    cost: float = 0.0
    travel_in_minutes: int = Field(default=0, description="从上一项到本项的通勤时长")
    is_conflict: bool = Field(default=False, description="时刻推演阶段标记的待解决冲突")


class DayPlan(BaseModel):
    day_index: int
    date: str = ""
    items: list[ItineraryItem] = Field(default_factory=list)

    @property
    def total_cost(self) -> float:
        return round(sum(item.cost for item in self.items), 2)

    @property
    def scenic_count(self) -> int:
        return sum(1 for i in self.items if i.category == Category.SCENIC)

    @property
    def restaurant_count(self) -> int:
        return sum(1 for i in self.items if i.category == Category.RESTAURANT)


class ItineraryPlan(BaseModel):
    id: str = ""
    demand: Demand
    days: list[DayPlan] = Field(default_factory=list)
    unresolved: list[str] = Field(default_factory=list, description="3 轮重排后仍未解决的冲突")
    booking_list: list[dict] = Field(default_factory=list, description="预订清单（不直接下单）")
    poi_pool: dict[str, POI] = Field(default_factory=dict, exclude=True, description="内部候选池，不返回前端")


class ToolCall(BaseModel):
    name: str
    args: dict = Field(default_factory=dict)


class ModelOutput(BaseModel):
    """大模型的统一结构化输出。

    kind=tool_call : calls 为待执行工具
    kind=selection : days 为 {'day_index': int, 'poi_ids': [...]} 的选点顺序
    """

    kind: Literal["tool_call", "selection"]
    calls: list[ToolCall] = Field(default_factory=list)
    days: list[dict] = Field(default_factory=list)


class DaySelection(BaseModel):
    """模型给出的单日选点（只含编号与顺序，不含时刻）。"""

    day_index: int
    poi_ids: list[str]


class Violation(BaseModel):
    """一条规则校验违规。"""

    rule: str  # R0 ~ R5
    message: str
    day_index: int


class IntentResult(BaseModel):
    """自然语言对话的意图路由结果。

    intent:
      confirm       确认复述，进入规划
      update_demand 修改出行需求后重排
      refine        基于现有方案调整选点/顺序
      explain       解释行程安排，不改变方案
      history       回退/切换到旧版方案
      clarify       信息不足或无法理解，需要反问
    """

    intent: Literal["confirm", "update_demand", "refine", "explain", "history", "clarify"] = "clarify"
    reply: str = Field(default="", description="explain / clarify 时的自然语言回复")
    instruction: str = Field(default="", description="refine 时的修改要求")
    demand_patch: dict = Field(default_factory=dict, description="update_demand 时需要变更的需求字段")
    version_index: int | None = Field(default=None, description="history 时的目标稿次（从 1 开始）")
