"""测试公共夹具。"""
import os

# 测试固定使用离线 Mock，避免读取本地 .env 中的真实模型 / 高德配置
os.environ["USE_MOCK_LLM"] = "true"
os.environ["USE_MOCK_AMAP"] = "true"
os.environ["LLM_API_KEY"] = ""

import pytest

from app.models import Demand, DayPlan, ItineraryItem, ItineraryPlan, POI
from app.models.poi import Category


@pytest.fixture
def demand() -> Demand:
    return Demand(
        destination="杭州", dates=("2027-01-09", "2027-01-10"),
        days=1, people=1, budget=1000, transport="transit", pace="moderate",
    )


@pytest.fixture
def pool() -> dict[str, POI]:
    return {
        "s1": POI(id="s1", name="景点甲", coord=(120.10, 30.20), category=Category.SCENIC,
                  cost=0, open_hours=("08:00", "18:00"), stay_minutes=60),
        "s2": POI(id="s2", name="景点乙", coord=(120.11, 30.20), category=Category.SCENIC,
                  cost=0, open_hours=("08:00", "18:00"), stay_minutes=60),
        "r1": POI(id="r1", name="餐厅丙", coord=(120.12, 30.20), category=Category.RESTAURANT,
                  cost=50, open_hours=("10:00", "21:00"), stay_minutes=60),
        "h1": POI(id="h1", name="酒店丁", coord=(120.13, 30.20), category=Category.HOTEL,
                  cost=200, open_hours=("00:00", "23:59"), stay_minutes=0),
    }


def make_item(poi: POI, start: str, end: str, travel: int = 0, poi_id: str | None = None) -> ItineraryItem:
    return ItineraryItem(
        poi_id=poi_id or poi.id, name=poi.name, category=poi.category,
        start_time=start, end_time=end, cost=poi.cost, travel_in_minutes=travel,
    )


def make_plan(demand: Demand, items: list[ItineraryItem]) -> ItineraryPlan:
    return ItineraryPlan(
        id="test", demand=demand, days=[DayPlan(day_index=1, date=demand.dates[0], items=items)]
    )
