"""端到端闭环测试：需求抽取 -> 工具调用 -> 选点 -> 推演 -> 校验。"""
from app.core import orchestrator
from app.core.validator import validate


def test_杭州两日行程一次通过全部校验():
    demand = orchestrator.extract_demand("下个月去杭州玩两天，人均1000，别太累")
    assert demand.destination == "杭州" and demand.days == 2
    assert demand.pace == "relaxed"

    plan = orchestrator.plan(demand)
    assert len(plan.days) == 2
    assert plan.unresolved == []
    assert validate(plan, plan.poi_pool, demand) == []

    for day in plan.days:
        assert day.scenic_count >= 2
        assert day.restaurant_count >= 1
        for item in day.items:
            assert item.poi_id in plan.poi_pool


def test_中文数字与无单位预算解析():
    demand = orchestrator.extract_demand("去北京玩三天，人均1500")
    assert demand.days == 3
    assert demand.budget == 1500
    assert demand.daily_budget == 500


def test_预算过紧时标注未解决冲突():
    demand = orchestrator.extract_demand("杭州两天，人均300")
    plan = orchestrator.plan(demand)
    assert plan.unresolved  # 预算不足以覆盖最低配置，交由用户决定


def test_预订清单不含下单动作():
    plan = orchestrator.plan(orchestrator.extract_demand("杭州两天，人均1000"))
    assert all("link" in b for b in plan.booking_list)
    assert all("pay" not in str(b).lower() for b in plan.booking_list)
