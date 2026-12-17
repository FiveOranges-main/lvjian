"""编排层：维护状态、组织「模型—工具」往返、驱动生成—校验—重排闭环。"""
from __future__ import annotations

import uuid
from typing import Any

from pydantic import ValidationError

from app.config import settings
from app.core.filter import hard_filter
from app.core.instruction import parse_instruction
from app.core.llm import BaseLLM, OrchestrationContext, get_llm
from app.core.timeline import build_timeline
from app.core.validator import describe_violations, validate
from app.models import Demand, DemandDraft, DaySelection, ItineraryPlan, POI
from app.models.poi import Category
from app.tools import registry
from app.tools.preprocessor import preprocess_poi


class Orchestrator:
    """行程规划总调度。"""

    def __init__(self, llm: BaseLLM | None = None) -> None:
        self.llm = llm or get_llm()

    def extract_demand(self, user_input: str, history: list[dict] | None = None) -> Demand:
        return self.llm.extract_demand(user_input, history)

    def extract_draft(
        self,
        user_input: str,
        history: list[dict] | None = None,
        base: DemandDraft | None = None,
    ) -> DemandDraft:
        """增量抽取需求草稿，并给出追问问题。"""
        return self.llm.extract_draft(user_input, history, base)

    clarify = extract_draft

    @staticmethod
    def _normalize(tool_name: str, data: Any, demand: Demand) -> dict[str, POI]:
        """工具原始返回 -> 预处理 -> 内部 POI 记录。天气等非地点数据不入候选池。"""
        if not isinstance(data, list) or not data:
            return {}
        pois = preprocess_poi(data, city=demand.destination, source=tool_name, source_priority=2)
        return {p.id: p for p in pois}

    @staticmethod
    def _origin_coord(demand: Demand) -> tuple[float, float] | None:
        """把常住地解析为坐标；无半径约束时不做地理编码。"""
        if not (demand.origin and demand.radius_km):
            return None
        result = registry.execute("geocode", {"address": demand.origin})
        if not result.ok or not result.data:
            return None
        data = result.data
        if isinstance(data, str) and "," in data:
            try:
                lng, lat = data.split(",", 1)
                return (float(lng), float(lat))
            except ValueError:
                return None
        if isinstance(data, dict):
            return (float(data.get("lng", 0)), float(data.get("lat", 0)))
        return None

    @staticmethod
    def _valid_selections(raw_days: list[dict] | None) -> list[dict]:
        """模型输出逐项校验，非法选点不进入时刻推演。"""
        result: list[dict] = []
        for item in raw_days or []:
            try:
                selection = DaySelection.model_validate(item)
            except (ValidationError, TypeError, ValueError):
                continue
            result.append({"day_index": selection.day_index, "poi_ids": selection.poi_ids})
        return result

    def _collect_candidates(self, ctx: OrchestrationContext) -> None:
        """阶段一：模型—工具往返（候选池逐步累积，天气单独保存）。"""
        while ctx.tool_round < settings.MAX_TOOL_ROUNDS:
            output = self.llm.next_action(ctx)
            if output.kind == "selection":
                break
            for call in output.calls:
                result = registry.execute(call.name, call.args)
                if not result.ok:
                    ctx.dialog.append({"role": "system", "content": result.error})
                    continue
                if call.name == "weather":
                    if isinstance(result.data, dict):
                        ctx.weather[str(call.args.get("date", ""))] = result.data
                    continue
                ctx.pool.update(self._normalize(call.name, result.data, ctx.demand))
            ctx.tool_round += 1

    @staticmethod
    def _filtered_pool(
        pool: dict[str, POI],
        demand: Demand,
        origin_coord: tuple[float, float] | None,
    ) -> dict[str, POI]:
        """硬约束筛选；若筛空则退回原候选池，避免无解时直接崩溃。"""
        filtered = hard_filter(pool, demand, origin_coord)
        scenic_count = sum(1 for p in filtered.values() if p.category == Category.SCENIC)
        food_count = sum(1 for p in filtered.values() if p.category == Category.RESTAURANT)
        return filtered if scenic_count >= 2 and food_count >= 1 else pool

    def _ensure_pool(self, ctx: OrchestrationContext) -> None:
        """模型漏调某类工具时补齐三类基础候选，保证真实模型下规划链路稳定。"""
        def has(category: Category) -> bool:
            return any(p.category == category for p in ctx.pool.values())

        for keywords, category in (
            ("景点", Category.SCENIC),
            ("餐饮", Category.RESTAURANT),
            ("酒店", Category.HOTEL),
        ):
            if has(category):
                continue
            result = registry.execute("search_poi", {"keywords": keywords, "city": ctx.demand.destination})
            if result.ok and isinstance(result.data, list):
                ctx.pool.update(self._normalize("search_poi", result.data, ctx.demand))

    def prepare_pool(self, demand: Demand) -> dict[str, POI]:
        """重新收集完整候选池（复用工具与缓存），供自然语言调整时换入新地点。"""
        ctx = OrchestrationContext(demand=demand)
        ctx.origin_coord = self._origin_coord(demand)
        self._collect_candidates(ctx)
        self._ensure_pool(ctx)
        return self._filtered_pool(ctx.pool, demand, ctx.origin_coord)

    def plan(self, demand: Demand, history: list[dict] | None = None) -> ItineraryPlan:
        ctx = OrchestrationContext(demand=demand, dialog=history or [])
        ctx.origin_coord = self._origin_coord(demand)

        # 阶段一：模型—工具往返（候选池逐步累积，天气单独保存）
        self._collect_candidates(ctx)
        self._ensure_pool(ctx)
        ctx.pool = self._filtered_pool(ctx.pool, demand, ctx.origin_coord)
        ctx.allow_tools = False

        # 阶段二：选点 -> 推演时刻 -> 校验 -> 局部重排（上限 3 轮）
        final_plan: ItineraryPlan | None = None
        selections: list[dict] = []
        for retry in range(settings.MAX_REARRANGE_ROUNDS + 1):
            output = self.llm.next_action(ctx)
            parsed = self._valid_selections(output.days)
            if parsed:
                selections = parsed
            elif not selections:
                final_plan = ItineraryPlan(id=uuid.uuid4().hex[:12], demand=demand, days=[])
                final_plan.unresolved = ["模型未输出合法的选点结果"]
                break

            # 冻结已通过校验的日期：模型只改违规日，其余由代码恢复
            if ctx.keep_days:
                merged = dict(ctx.keep_days)
                for selection in selections:
                    merged[selection["day_index"]] = selection
                selections = [merged[key] for key in sorted(merged)]

            days = build_timeline(selections, ctx.pool, demand)
            final_plan = ItineraryPlan(id=uuid.uuid4().hex[:12], demand=demand, days=days)
            violations = validate(final_plan, ctx.pool, demand)
            if not violations:
                break
            if retry >= settings.MAX_REARRANGE_ROUNDS:
                final_plan.unresolved = [v.message for v in violations]
                break

            bad_days = {v.day_index for v in violations}
            ctx.keep_days = {
                s["day_index"]: s for s in selections if s["day_index"] not in bad_days
            }
            ctx.feedback = describe_violations(violations)
            ctx.dialog.append({"role": "assistant", "content": f"校验未通过，需重排：\n{ctx.feedback}"})

        assert final_plan is not None
        final_plan.booking_list = self._booking_list(final_plan, ctx.pool)
        final_plan.poi_pool = ctx.pool
        return final_plan

    def refine(
        self,
        demand: Demand,
        selections: list[dict],
        pool: dict[str, POI],
        instruction: str,
        origin_coord: tuple[float, float] | None = None,
    ) -> ItineraryPlan:
        """用户用自然语言修改行程：以现有选点为基线，按指令重排并重新校验。"""
        action = parse_instruction(instruction, demand)
        ctx = OrchestrationContext(
            demand=demand,
            pool=pool,
            user_instruction=instruction,
            refine_action=action,
            base_selections=selections,
            origin_coord=origin_coord if origin_coord is not None else self._origin_coord(demand),
            day_end_min=action.day_end_min,
            allow_tools=False,
        )
        effective = demand.model_copy(update={"pace": "relaxed"}) if action.kind == "relax" else demand
        ctx.demand = effective

        plan = ItineraryPlan(id=uuid.uuid4().hex[:12], demand=effective, days=[])
        for retry in range(settings.MAX_REARRANGE_ROUNDS + 1):
            output = self.llm.next_action(ctx)
            parsed = self._valid_selections(output.days)
            selected = parsed or action.apply(selections, pool)
            days = build_timeline(selected, ctx.pool, effective, day_end_min=action.day_end_min)
            plan = ItineraryPlan(id=plan.id, demand=effective, days=days)
            violations = validate(plan, pool, effective)
            if not violations:
                break
            if retry >= settings.MAX_REARRANGE_ROUNDS:
                plan.unresolved = [v.message for v in violations]
                break
            ctx.feedback = describe_violations(violations)

        if action.kind == "remove_scenic" and not self._can_remove_scenic(selections, pool):
            plan.unresolved.append("当前已是每日最少 2 个景点，无法再减少")

        plan.booking_list = self._booking_list(plan, pool)
        plan.poi_pool = pool
        return plan

    @staticmethod
    def _can_remove_scenic(selections: list[dict], pool: dict[str, POI]) -> bool:
        return any(
            sum(
                1 for pid in s.get("poi_ids", [])
                if pid in pool and pool[pid].category == Category.SCENIC
            ) > 2
            for s in selections
        )

    @staticmethod
    def _booking_list(plan: ItineraryPlan, pool: dict[str, POI]) -> list[dict]:
        """生成预订清单与跳转链接，不直接下单（受授权与支付安全限制）。"""
        bookings: list[dict] = []
        for day in plan.days:
            for item in day.items:
                poi = pool.get(item.poi_id)
                if poi is None:
                    continue
                if poi.category == Category.HOTEL:
                    bookings.append({
                        "type": "酒店", "name": poi.name, "date": day.date,
                        "price": poi.cost, "link": f"https://www.amap.com/search?query={poi.name}",
                    })
                elif poi.category == Category.SCENIC and poi.cost > 0:
                    bookings.append({
                        "type": "门票", "name": poi.name, "date": day.date,
                        "price": poi.cost, "link": f"https://www.amap.com/search?query={poi.name}",
                    })
        return bookings


orchestrator = Orchestrator()
