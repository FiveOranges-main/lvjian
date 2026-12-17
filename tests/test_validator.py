"""R0~R5 六条校验规则的单元测试。"""
from app.core.validator import describe_violations, validate
from tests.conftest import make_item, make_plan


def rules(plan, pool, demand) -> set[str]:
    return {v.rule for v in validate(plan, pool, demand)}


def test_R0_拒绝自造地点(demand, pool):
    items = [
        make_item(pool["s1"], "09:00", "10:00"),
        make_item(pool["s2"], "10:10", "11:10", travel=10),
        make_item(pool["r1"], "11:20", "12:20", travel=10),
        make_item(pool["s1"], "12:30", "13:30", poi_id="模型虚构的编号"),
    ]
    assert "R0" in rules(make_plan(demand, items), pool, demand)


def test_R1_通勤时间不足(demand, pool):
    items = [
        make_item(pool["s1"], "09:00", "10:00"),
        make_item(pool["s2"], "10:05", "11:05", travel=20),  # 间隔 5 分钟 < 20
        make_item(pool["r1"], "11:15", "12:15", travel=10),
    ]
    assert "R1" in rules(make_plan(demand, items), pool, demand)


def test_R2_超出营业时间(demand, pool):
    items = [
        make_item(pool["s1"], "07:00", "08:00"),  # 早于 08:00 开门
        make_item(pool["s2"], "09:00", "10:00", travel=10),
        make_item(pool["r1"], "10:10", "11:10", travel=10),
    ]
    assert "R2" in rules(make_plan(demand, items), pool, demand)


def test_R3_单次通勤超标(demand, pool):
    items = [
        make_item(pool["s1"], "09:00", "10:00"),
        make_item(pool["s2"], "11:00", "12:00", travel=50),  # > 适中 45 分钟
        make_item(pool["r1"], "12:10", "13:10", travel=10),
    ]
    assert "R3" in rules(make_plan(demand, items), pool, demand)


def test_R4_超出每日预算(demand, pool):
    demand.budget = 300  # 人均每日预算 300
    items = [
        make_item(pool["s1"], "09:00", "10:00"),
        make_item(pool["s2"], "10:10", "11:10", travel=10),
        make_item(pool["h1"], "11:20", "12:20", travel=10),  # 住宿 200 + 其余仍可能超标
    ]
    items[1].cost = 200
    assert "R4" in rules(make_plan(demand, items), pool, demand)


def test_R5_景点或用餐不足(demand, pool):
    items = [
        make_item(pool["s1"], "09:00", "10:00"),
        make_item(pool["r1"], "10:10", "11:10", travel=10),  # 仅 1 个景点
    ]
    assert "R5" in rules(make_plan(demand, items), pool, demand)


def test_合法方案无违规(demand, pool):
    items = [
        make_item(pool["s1"], "09:00", "10:00"),
        make_item(pool["s2"], "10:10", "11:10", travel=10),
        make_item(pool["r1"], "11:20", "12:20", travel=10),
        make_item(pool["h1"], "12:30", "13:30", travel=10),
    ]
    assert rules(make_plan(demand, items), pool, demand) == set()


def test_违规描述可读(demand, pool):
    items = [
        make_item(pool["s1"], "09:00", "10:00"),
        make_item(pool["s2"], "11:00", "12:00", travel=50),
        make_item(pool["r1"], "12:10", "13:10", travel=10),
    ]
    violations = validate(make_plan(demand, items), pool, demand)
    text = describe_violations(violations)
    assert "R3" in text and "50 分钟" in text
