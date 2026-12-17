"""行程可行性校验：R0~R5 六条规则，全部由代码实现，可单独单元测试。

R0 地点真实性 / R1 通勤时间 / R2 营业时间与时长 / R3 节奏强度 / R4 预算 / R5 结构完整
"""
from __future__ import annotations

import math

from app.models import Demand, ItineraryPlan, POI, Violation
from app.models.demand import PACE_TRAVEL_LIMIT
from app.utils import to_minutes


def validate(plan: ItineraryPlan, pool: dict[str, POI], demand: Demand) -> list[Violation]:
    violations: list[Violation] = []

    for day in plan.days:
        items = day.items

        # R0 地点真实性：编号必须存在于候选池，杜绝模型自造地名
        for item in items:
            if item.poi_id not in pool:
                violations.append(Violation(
                    rule="R0",
                    message=f"第{day.day_index}天地点「{item.name}」不在候选池",
                    day_index=day.day_index,
                ))

        # R1 通勤时间：相邻两项之间须留有足够通勤时间
        for prev, nxt in zip(items, items[1:]):
            gap = to_minutes(nxt.start_time) - to_minutes(prev.end_time)
            if gap < nxt.travel_in_minutes:
                violations.append(Violation(
                    rule="R1",
                    message=(
                        f"第{day.day_index}天「{prev.name}」至「{nxt.name}」通勤仅 {gap} 分钟，"
                        f"少于所需 {nxt.travel_in_minutes} 分钟"
                    ),
                    day_index=day.day_index,
                ))

        # R2 营业时间与当日时长：起止落在营业时段内，且不超过 9 小时上限
        for item in items:
            poi = pool.get(item.poi_id)
            if item.is_conflict:
                violations.append(Violation(
                    rule="R2",
                    message=(
                        f"第{day.day_index}天「{item.name}」{item.start_time}-{item.end_time} "
                        "超出营业时段或当日 9 小时上限"
                    ),
                    day_index=day.day_index,
                ))
                continue
            if poi and not (
                poi.open_minutes
                <= to_minutes(item.start_time)
                <= to_minutes(item.end_time)
                <= poi.close_minutes
            ):
                violations.append(Violation(
                    rule="R2",
                    message=(
                        f"第{day.day_index}天「{item.name}」{item.start_time}-{item.end_time} "
                        f"不在营业时间 {poi.open_hours[0]}-{poi.open_hours[1]} 内"
                    ),
                    day_index=day.day_index,
                ))

        # R3 节奏强度：单次通勤不得超过阈值
        limit = PACE_TRAVEL_LIMIT.get(demand.pace, 45)
        for prev, nxt in zip(items, items[1:]):
            if nxt.travel_in_minutes > limit:
                violations.append(Violation(
                    rule="R3",
                    message=(
                        f"第{day.day_index}天 {prev.name}至{nxt.name}通勤 {nxt.travel_in_minutes} 分钟，"
                        f"超过 {demand.pace} 节奏 {limit} 分钟上限"
                    ),
                    day_index=day.day_index,
                ))

        # R4 预算：住宿按间折算到人均后，与门票、餐饮一并计入每日预算
        rooms = max(1, math.ceil(demand.people / 2))
        day_cost = sum(
            item.cost / rooms
            if (pool.get(item.poi_id) is not None and pool[item.poi_id].price_mode == "per_room")
            else item.cost
            for item in items
        )
        if day_cost > demand.daily_budget:
            violations.append(Violation(
                rule="R4",
                message=(
                    f"第{day.day_index}天花费 {day_cost:.0f} 元（住宿按间折算），"
                    f"超过人均每日预算 {demand.daily_budget:.0f} 元"
                ),
                day_index=day.day_index,
            ))

        # R5 结构完整：每日至少 2 个景点与 1 次用餐，且不超过节奏对应的景点上限
        if day.scenic_count < 2 or day.restaurant_count < 1:
            violations.append(Violation(
                rule="R5",
                message=(
                    f"第{day.day_index}天仅 {day.scenic_count} 个景点、{day.restaurant_count} 次用餐，"
                    "不满足至少 2 景点 1 用餐"
                ),
                day_index=day.day_index,
            ))
        elif day.scenic_count > demand.max_scenic:
            violations.append(Violation(
                rule="R5",
                message=(
                    f"第{day.day_index}天安排 {day.scenic_count} 个景点，"
                    f"超过 {demand.pace} 节奏的 {demand.max_scenic} 个上限"
                ),
                day_index=day.day_index,
            ))

    return violations


def describe_violations(violations: list[Violation]) -> str:
    """把违规项转写为具体自然语言，供模型重排时理解。"""
    return "\n".join(f"- {v.rule}: {v.message}" for v in violations)
