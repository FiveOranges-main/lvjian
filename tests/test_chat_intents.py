"""自然语言统一对话与 Mock 意图路由测试。"""
from app.core.instruction import parse_instruction
from app.core.llm import MockLLM
from app.models import DayPlan, Demand, DemandDraft, ItineraryItem, ItineraryPlan, POI
from app.models.poi import Category


def make_demand() -> Demand:
    return Demand(
        destination="杭州", dates=("2027-01-16", "2027-01-17"),
        days=2, people=1, budget=1000, transport="transit", pace="moderate",
    )


def make_plan(demand: Demand) -> ItineraryPlan:
    items = [
        ItineraryItem(poi_id="s1", name="西湖", category=Category.SCENIC,
                      start_time="09:00", end_time="11:00", cost=0),
        ItineraryItem(poi_id="r1", name="外婆家", category=Category.RESTAURANT,
                      start_time="11:06", end_time="12:06", cost=90, travel_in_minutes=6),
        ItineraryItem(poi_id="h1", name="湖滨客栈", category=Category.HOTEL,
                      start_time="13:00", end_time="13:00", cost=220, travel_in_minutes=8),
    ]
    return ItineraryPlan(
        id="p1", demand=demand,
        days=[DayPlan(day_index=1, date="2027-01-16", items=items)],
    )


def test_confirm_detection_in_collecting_stage():
    llm = MockLLM()
    draft = DemandDraft(destination="杭州", dates=("2027-01-16", "2027-01-17"), days=2, budget=1000)
    assert llm.route_intent("就这样排", "confirming", draft=draft).intent == "confirm"
    assert llm.route_intent("预算改成 1200", "confirming", draft=draft).intent == "update_demand"


def test_draft_merges_natural_language_changes():
    llm = MockLLM()
    base = DemandDraft(destination="杭州", dates=("2027-01-16", "2027-01-17"), days=2, budget=1000)
    draft = llm.extract_draft("预算改成1200", [], base)
    assert draft.budget == 1200
    draft = llm.extract_draft("再加一天", [], draft)
    assert draft.days == 3
    assert draft.dates == ("2027-01-16", "2027-01-18")


def test_planned_stage_intent_routing():
    llm = MockLLM()
    demand = make_demand()
    plan = make_plan(demand)
    assert llm.route_intent("为什么第二天这么安排", "planned", demand=demand, plan=plan).intent == "explain"
    patch = llm.route_intent("预算改成 1200", "planned", demand=demand, plan=plan).demand_patch
    assert patch == {"budget": 1200.0}
    assert llm.route_intent("再加一天", "planned", demand=demand, plan=plan).demand_patch == {"days": 3}
    assert llm.route_intent("第二天少去一个景点", "planned", demand=demand, plan=plan).intent == "refine"
    history = llm.route_intent("用回上一版", "planned", demand=demand, plan=plan,
                               versions=[{"index": 1}, {"index": 2}], current_version=2)
    assert history.intent == "history" and history.version_index == 1
    assert llm.route_intent("今天天气不错", "planned", demand=demand, plan=plan).intent == "clarify"


def test_parse_instruction_remove_and_replace():
    pool = {
        "s1": POI(id="s1", name="西湖", coord=(120.10, 30.20), category=Category.SCENIC, stay_minutes=60),
        "s2": POI(id="s2", name="雷峰塔", coord=(120.11, 30.21), category=Category.SCENIC, stay_minutes=60),
        "s3": POI(id="s3", name="断桥残雪", coord=(120.12, 30.22), category=Category.SCENIC, stay_minutes=60),
        "r1": POI(id="r1", name="外婆家", coord=(120.13, 30.23), category=Category.RESTAURANT, stay_minutes=60),
    }
    selections = [{"day_index": 2, "poi_ids": ["s1", "s2", "s3", "r1"]}]

    action = parse_instruction("第二天不想去雷峰塔")
    removed = action.apply(selections, pool)[0]["poi_ids"]
    assert "s2" not in removed and len([p for p in removed if p in pool and pool[p].category == Category.SCENIC]) == 2

    action = parse_instruction("第二天换个近一点的景点")
    replaced = action.apply(selections, pool)[0]["poi_ids"]
    assert len([p for p in replaced if p in pool and pool[p].category == Category.SCENIC]) == 3

    action = parse_instruction("第二天少去一个景点")
    assert len(action.apply(selections, pool)[0]["poi_ids"]) == 3
