"""时刻推演：按模型给出的选点顺序，由代码取相邻通勤并推进时间轴。

对应开题报告：模型确定内容，代码确定时刻；超出营业时间或当日 9 小时上限则标记冲突。
"""
from __future__ import annotations

from datetime import timedelta

from app.models import DayPlan, Demand, ItineraryItem, POI
from app.tools import route
from app.utils import parse_date, to_hhmm, to_minutes

DAY_START_MIN = 9 * 60      # 每日 09:00 出发
MAX_DAY_MINUTES = 9 * 60    # 当日累计游玩不超过 9 小时


def _find_slot(
    poi: POI, clock: int, stay: int, day_end_min: int | None
) -> tuple[int, bool] | None:
    """在可用营业时段内寻找能容纳停留的起点；返回 (起点, 是否顺延)。"""
    delayed = False
    for start_text, end_text in poi.sessions:
        candidate = max(clock, to_minutes(start_text))
        close = to_minutes(end_text)
        if day_end_min is not None:
            close = min(close, day_end_min)
        if candidate + stay <= close:
            return candidate, delayed
        delayed = True
    return None


def build_timeline(
    selections: list[dict],
    pool: dict[str, POI],
    demand: Demand,
    route_fn=None,
    day_end_min: int | None = None,
) -> list[DayPlan]:
    """把模型选点转换为带时刻的每日行程。"""
    get_route = route_fn or route
    plans: list[DayPlan] = []

    for index, selection in enumerate(selections):
        day_index = int(selection.get("day_index", index + 1))
        poi_ids = selection.get("poi_ids", [])
        items: list[ItineraryItem] = []
        clock = DAY_START_MIN
        previous: POI | None = None

        for poi_id in poi_ids:
            if poi_id not in pool:
                continue  # R0 会在校验阶段报告自造编号
            poi = pool[poi_id]

            travel = 0
            if previous is not None:
                result = get_route(previous.coord, poi.coord, demand.transport)
                travel = max(1, int(result.get("duration", 1)))
                clock += travel

            slot = _find_slot(poi, clock, poi.stay_minutes, day_end_min)
            if slot is None:
                # 当日已找不到可用营业时段：保留原始时刻并标记，由校验回传模型换点/换顺序
                start = max(clock, poi.open_minutes)
                conflict = True
            else:
                start, _ = slot
                conflict = (start + poi.stay_minutes - DAY_START_MIN) > MAX_DAY_MINUTES
            end = start + poi.stay_minutes

            items.append(
                ItineraryItem(
                    poi_id=poi_id,
                    name=poi.name,
                    category=poi.category,
                    start_time=to_hhmm(start),
                    end_time=to_hhmm(end),
                    cost=poi.cost,
                    travel_in_minutes=travel,
                    is_conflict=conflict,
                )
            )
            clock = end
            previous = poi

        day_date = parse_date(demand.dates[0]) + timedelta(days=day_index - 1)
        plans.append(
            DayPlan(day_index=day_index, date=day_date.strftime("%Y-%m-%d"), items=items)
        )

    return plans
