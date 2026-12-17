"""时刻推演测试：相邻通勤累加、营业时间顺延、超时标记。"""
from app.core.timeline import build_timeline
from app.models import Demand, POI
from app.models.poi import Category


def make_demand(**kwargs) -> Demand:
    base = dict(
        destination="杭州", dates=("2027-01-09", "2027-01-10"),
        days=1, people=1, budget=1000, transport="transit", pace="moderate",
    )
    base.update(kwargs)
    return Demand(**base)


def test_相邻通勤累加与时刻推进():
    pool = {
        "s1": POI(id="s1", name="甲", coord=(120.1, 30.2), category=Category.SCENIC,
                  open_hours=("08:00", "18:00"), stay_minutes=60),
        "s2": POI(id="s2", name="乙", coord=(120.11, 30.2), category=Category.SCENIC,
                  open_hours=("08:00", "18:00"), stay_minutes=60),
    }
    days = build_timeline(
        [{"day_index": 1, "poi_ids": ["s1", "s2"]}],
        pool, make_demand(), route_fn=lambda a, b, m: {"duration": 10},
    )
    items = days[0].items
    assert items[0].start_time == "09:00" and items[0].end_time == "10:00"
    assert items[1].travel_in_minutes == 10
    assert items[1].start_time == "10:10" and items[1].end_time == "11:10"
    assert days[0].date == "2027-01-09"


def test_未到营业时间则顺延():
    pool = {
        "r1": POI(id="r1", name="餐厅", coord=(120.1, 30.2), category=Category.RESTAURANT,
                  open_hours=("11:00", "21:00"), stay_minutes=60),
    }
    days = build_timeline(
        [{"day_index": 1, "poi_ids": ["r1"]}],
        pool, make_demand(), route_fn=lambda a, b, m: {"duration": 5},
    )
    assert days[0].items[0].start_time == "11:00"


def test_超出营业时间标记冲突():
    pool = {
        "s1": POI(id="s1", name="甲", coord=(120.1, 30.2), category=Category.SCENIC,
                  open_hours=("08:00", "10:00"), stay_minutes=120),
    }
    days = build_timeline(
        [{"day_index": 1, "poi_ids": ["s1"]}],
        pool, make_demand(), route_fn=lambda a, b, m: {"duration": 5},
    )
    assert days[0].items[0].is_conflict is True


def test_自造编号被跳过():
    pool = {
        "s1": POI(id="s1", name="甲", coord=(120.1, 30.2), category=Category.SCENIC),
    }
    days = build_timeline(
        [{"day_index": 1, "poi_ids": ["s1", "不存在的编号"]}],
        pool, make_demand(), route_fn=lambda a, b, m: {"duration": 5},
    )
    assert len(days[0].items) == 1
