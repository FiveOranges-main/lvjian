"""候选硬筛选：只执行用户硬约束与接口事实，偏好判断留给模型。"""
from __future__ import annotations

from app.models import Demand, POI
from app.utils import haversine_km


def hard_filter(
    pool: dict[str, POI],
    demand: Demand,
    origin_coord: tuple[float, float] | None = None,
) -> dict[str, POI]:
    """剔除明显进不了方案的地点；某处值不值得去仍交由模型判断。"""
    result: dict[str, POI] = {}
    for poi_id, poi in pool.items():
        # 住宿按晚计价，允许超过单日预算，由 R4 统一折算校验
        if poi.category.value != "住宿" and poi.cost > demand.daily_budget:
            continue
        if (
            demand.radius_km
            and origin_coord is not None
            and haversine_km(origin_coord, poi.coord) > demand.radius_km
        ):
            continue
        result[poi_id] = poi
    return result
