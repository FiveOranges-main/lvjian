"""数据预处理流水线测试：映射、缺值处理、中位数补齐、去重。"""
from app.models.poi import Category
from app.tools.preprocessor import preprocess_poi


def test_类目映射与评分缺失保持空缺():
    raw = [{"id": "p1", "name": "某景点", "location": "120.1,30.2", "typename": "风景名胜", "cost": 0}]
    poi = preprocess_poi(raw, "杭州")[0]
    assert poi.category == Category.SCENIC
    assert poi.rating is None


def test_营业时间缺失按类目估算并标记():
    raw = [
        {"id": "p1", "name": "景点", "location": "120.1,30.2", "typename": "风景名胜", "cost": 0},
        {"id": "p2", "name": "餐厅", "location": "120.2,30.2", "typename": "餐厅", "cost": 50},
    ]
    pois = preprocess_poi(raw, "杭州")
    assert pois[0].open_hours == ("08:30", "17:30")
    assert pois[0].estimated.get("open_hours") is True
    assert pois[1].open_hours == ("10:00", "21:30")


def test_人均消费缺失按同类目中位数补齐():
    raw = [
        {"id": "p1", "name": "甲", "location": "120.1,30.2", "typename": "餐厅", "cost": 100},
        {"id": "p2", "name": "乙", "location": "120.2,30.2", "typename": "餐厅", "cost": 200},
        {"id": "p3", "name": "丙", "location": "120.3,30.2", "typename": "美食"},  # 缺失
    ]
    pois = preprocess_poi(raw, "杭州")
    assert pois[2].cost == 150
    assert pois[2].estimated.get("cost") is True


def test_同名近距离合并保留高优先级来源():
    raw = [
        {"id": "a", "name": "西湖", "location": "120.100,30.200", "typename": "风景名胜",
         "rating": "4.5", "cost": 0, "source_priority": 1},
        {"id": "b", "name": "西湖", "location": "120.1005,30.200", "typename": "风景名胜",
         "rating": "4.9", "cost": 0, "source_priority": 2},
    ]
    pois = preprocess_poi(raw, "杭州")
    assert len(pois) == 1
    assert pois[0].id == "b" and pois[0].rating == 4.9


def test_同名远距离不合并():
    raw = [
        {"id": "a", "name": "公园", "location": "120.10,30.20", "typename": "公园", "cost": 0},
        {"id": "b", "name": "公园", "location": "120.20,30.20", "typename": "公园", "cost": 0},
    ]
    assert len(preprocess_poi(raw, "杭州")) == 2
