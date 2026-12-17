"""大语言模型客户端：OpenAI 兼容接口与内置 Mock 双实现。

Mock 实现按开题报告的职责边界工作：只发起工具调用、给出选点与顺序，不输出时刻。
"""
from __future__ import annotations

import json
import math
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import date, timedelta

from app.config import settings
from app.core.instruction import RefineAction, parse_instruction
from app.core.prompts import (
    DEMAND_PROMPT,
    INTENT_PROMPT,
    ROLE_PROMPT,
    TOOL_DECLARATIONS,
    describe_feedback,
    refine_instruction,
    selection_instruction,
)
from app.models import Demand, DemandDraft, IntentResult, ModelOutput, POI, ToolCall
from app.models.poi import Category
from app.utils import haversine_km

KNOWN_CITIES = ["杭州", "北京", "上海", "成都", "西安", "广州", "南京", "苏州", "厦门", "重庆", "武汉"]

_CN_DIGITS = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}


def _cn_number(token: str) -> int | float | None:
    """解析中文数字，如 两 -> 2、十五 -> 15；纯数字支持小数。"""
    if re.fullmatch(r"\d+(?:\.\d+)?", token):
        return float(token) if "." in token else int(token)
    if "十" in token:
        high, _, low = token.partition("十")
        return (_CN_DIGITS.get(high, 1) if high else 1) * 10 + (_CN_DIGITS.get(low, 0) if low else 0)
    return _CN_DIGITS.get(token)


# ---------- 自然语言意图路由辅助 ----------
_CONFIRM_RE = re.compile(
    r"^(好的?|好呀|好啊|好嘞|行|行啊|可以|可以的|没问题|对|是的|嗯|确认|确定|同意|"
    r"就这样|就按这个来?|按这个来?|按这个排|开始(排|生成)?|开始吧|生成吧|排吧|"
    r"就这个|ok|okay)[。.!！~～\s]*$",
    re.I,
)
_CONFIRM_PHRASES = (
    "确认", "就这样", "就按这个", "按这个来", "按上面", "开始排", "开始生成",
    "生成吧", "没问题", "可以，开始", "可以开始", "就这么排",
)
_CONFIRM_BLOCKERS = ("不要", "不行", "不对", "先别", "等一下", "再改", "但是", "不过")

_ROLLBACK_RE = re.compile(
    r"(?:用回|回到|退回|恢复|回退|回滚|切回|返回).{0,8}(?:版|稿|初稿|上一|之前|刚才|原来的)"
    r"|(?:用|要|选|还是|换成)\s*(?:上一版|上一稿|初稿|第[一二两三四五六七八九十\d]+[版稿])"
    r"|^(?:上一版|上一稿|初稿|第[一二两三四五六七八九十\d]+[版稿])[。.!！]*$"
)
_EXPLAIN_RE = re.compile(
    r"为什么|为何|怎么安排|怎么排|解释|原因|合理吗|靠谱吗|来得及吗|够不够|多少钱|总花费|"
    r"花费多少|预算够|有没有问题|帮我看看|检查一下|会下雨|下雨吗|下雨怎么办|有雨吗|"
    r"天气(?:怎么样|如何|好吗|情况|预报|会|有雨|影响|吗)|值不值|会不会太赶|赶不赶"
)
_REFINE_RE = re.compile(
    r"第[一二两三四五六七八九十\d]+天|少去|去掉|删掉|别去|不去|换成|换个|换一个|换掉|换一家|换家|"
    r"换餐厅|换酒店|换个景点|早点回|提前回|不要晚上|火锅|太赶|别太累|不赶|轻松|"
    r"减少景点|加一个景点|多去一个|重排|重新排"
)
_REFINE_SCRIPT_RE = re.compile(r"改成|改为|换成|换个|换掉|去掉|删掉|别去|不去|少去|多去|提前|早点回|加[一二两三四五六七八九十\d]*天")


def _is_confirmation(text: str) -> bool:
    t = (text or "").strip()
    low = t.lower()
    if not low or any(b in t for b in _CONFIRM_BLOCKERS):
        return False
    if _CONFIRM_RE.match(t):
        return True
    return any(p in t for p in _CONFIRM_PHRASES) and len(t) <= 18 and "?" not in t and "？" not in t


def _looks_rollback(text: str) -> bool:
    return bool(_ROLLBACK_RE.search(text or ""))


def _looks_explain(text: str) -> bool:
    t = (text or "").strip()
    if _EXPLAIN_RE.search(t):
        return True
    return bool(re.search(r"[?？]\s*$", t)) and not bool(_REFINE_SCRIPT_RE.search(t))


def _loads_json(text: str) -> dict:
    """解析模型返回的 JSON，兼容 markdown 代码块与前后说明文字。"""
    raw = (text or "").strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*", "", raw, flags=re.I)
        raw = re.sub(r"\s*```$", "", raw)
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", raw, flags=re.S)
        if not match:
            return {}
        try:
            data = json.loads(match.group(0))
        except json.JSONDecodeError:
            return {}
    return data if isinstance(data, dict) else {}


def _fill_prompt(template: str, **values) -> str:
    """用命名占位符填充提示词，不转义正文里的 JSON 花括号。"""
    def repl(match: re.Match) -> str:
        key = match.group(1)
        return str(values[key]) if key in values else match.group(0)
    return re.sub(r"\{([a-z_]+)\}", repl, template)


def _normalize_draft_payload(data: dict) -> dict:
    """兼容真实模型返回 null 或非标准类型：清掉 null 默认字段并做基础类型修正。"""
    cleaned = dict(data or {})
    for key in ("transport", "pace", "interests", "people"):
        if cleaned.get(key) is None:
            cleaned.pop(key, None)
    if cleaned.get("pace") not in (None, "relaxed", "moderate", "tight"):
        cleaned.pop("pace", None)
    if cleaned.get("transport") not in (None, "walk", "bike", "transit", "car"):
        cleaned.pop("transport", None)
    if isinstance(cleaned.get("dates"), list):
        dates = cleaned["dates"]
        cleaned["dates"] = tuple(dates) if len(dates) >= 2 and all(isinstance(d, str) for d in dates[:2]) else None
    for key, cast in (("days", int), ("people", int), ("budget", float)):
        if cleaned.get(key) is not None:
            try:
                cleaned[key] = cast(cleaned[key])
            except (TypeError, ValueError):
                cleaned.pop(key, None)
    return cleaned


def _parse_version_index(text: str, current_version: int) -> int:
    m = re.search(r"第\s*([一二两三四五六七八九十\d]+)\s*[稿版]", text)
    if m:
        return _cn_number(m.group(1)) or 0
    if "初稿" in text or "第一版" in text or "第一稿" in text:
        return 1
    return current_version - 1


def _extract_demand_patch(text: str, demand) -> dict:
    """从用户话语中抽取相对当前需求（Demand 或 DemandDraft）真正发生变化的字段。"""
    patch: dict = {}

    # 预算
    m = re.search(
        r"(?:人均预算|预算|人均|花费)\s*(?:改成|改为|调整为|调到|变成|加到|提到|提高到|设为|是|到)?\s*[¥￥]?\s*(\d+(?:\.\d+)?|[零一二两三四五六七八九十]+)",
        text,
    )
    if m:
        value = _cn_number(m.group(1))
        if value and value > 0 and value != getattr(demand, "budget", None):
            patch["budget"] = float(value)

    # 人数
    m = re.search(r"([一二两三四五六七八九十\d]+)\s*个?人", text)
    if m:
        value = _cn_number(m.group(1))
        current_people = getattr(demand, "people", 1) or 1
        if value and 1 <= value <= 20 and value != current_people:
            patch["people"] = int(value)

    # 天数
    current_days = getattr(demand, "days", None)
    new_days = None
    m = re.search(
        r"(?:改成|改为|换成|变为|变成|调整为|调成|增加到|延长到|缩短到|玩|待|住)\s*([一二两三四五六七八九十\d]+)\s*天",
        text,
    )
    if m:
        new_days = _cn_number(m.group(1))
    if new_days is None and current_days:
        m = re.search(r"(?:再|多|加|增加|追加|延长)\s*([一二两三四五六七八九十\d]+)?\s*天", text)
        if m:
            n = (_cn_number(m.group(1)) if m.group(1) else 1) or 1
            new_days = current_days + n
    if new_days is None and current_days:
        m = re.search(r"(?:少|减|减少|缩短)\s*([一二两三四五六七八九十\d]+)?\s*天", text)
        if m:
            n = (_cn_number(m.group(1)) if m.group(1) else 1) or 1
            new_days = current_days - n
    if new_days is not None and new_days != current_days and 1 <= new_days <= 15:
        patch["days"] = int(new_days)

    # 节奏
    m = re.search(r"(?:节奏|整体|整个行程|全程|行程)\s*(?:改成|换成|调整为|设为|改为|调成)?\s*(轻松|适中|紧凑)", text)
    if not m:
        m = re.search(r"(?:改成|换成|调整为|调成|设为)\s*(轻松|适中|紧凑)\s*(?:一点|些)?(?:的)?(?:节奏)?", text)
    if m:
        pace = {"轻松": "relaxed", "适中": "moderate", "紧凑": "tight"}[m.group(1)]
        if pace != (getattr(demand, "pace", "moderate") or "moderate"):
            patch["pace"] = pace

    # 交通方式
    m = re.search(
        r"(?:交通方式|出行方式|交通)\s*(?:改成|换成|改为|调整为|调成)?\s*(步行|骑行|公交|公共交通|地铁|打车|驾车|自驾)",
        text,
    )
    if m:
        transport = {
            "步行": "walk", "骑行": "bike", "公交": "transit", "公共交通": "transit",
            "地铁": "transit", "打车": "car", "驾车": "car", "自驾": "car",
        }[m.group(1)]
        if transport != (getattr(demand, "transport", "transit") or "transit"):
            patch["transport"] = transport

    # 目的地
    m = re.search(
        r"(?:目的地|城市)\s*(?:改成|换成|改为|调整为|变成|换到|改到)?\s*([一-龥]{2,8})"
        r"|(?:改去|换去|改到|换到)\s*([一-龥]{2,8})",
        text,
    )
    if m:
        token = m.group(1) or m.group(2) or ""
        city = next((c for c in KNOWN_CITIES if c in token), None)
        if city and city != getattr(demand, "destination", None):
            patch["destination"] = city

    # 显式日期区间
    dates = re.findall(r"\d{4}-\d{2}-\d{2}", text)
    existing_dates = getattr(demand, "dates", None)
    if len(dates) >= 2 and (existing_dates is None or tuple(dates[:2]) != tuple(existing_dates)):
        patch["dates"] = (dates[0], dates[1])

    return patch


def _explain_plan(text: str, demand: Demand | None, plan) -> str:
    """Mock 模型的解释回复：只复述方案里已有的事实。"""
    if demand is None or plan is None or not plan.days:
        return "现在还没有可解释的行程方案，先告诉我你的出行需求吧。"

    rooms = max(1, math.ceil(demand.people / 2))

    def day_cost(day) -> float:
        return sum(
            item.cost / rooms if item.category.value == "住宿" else item.cost
            for item in day.items
        )

    if re.search(r"预算|花费|多少钱|够不够|费用|贵", text):
        daily = "、".join(f"第{d.day_index}天约 ¥{day_cost(d):.0f}" for d in plan.days)
        total = sum(day_cost(d) for d in plan.days)
        tail = (
            f"目前还有未解决项：{'；'.join(plan.unresolved)}。"
            if plan.unresolved
            else "预算规则校验通过。"
        )
        return (
            f"按当前方案估算，每天人均花费为：{daily}（合计约 ¥{total:.0f}，住宿按间折算到人均）。"
            f"你的每日预算上限是 ¥{demand.daily_budget:.0f}。{tail}"
        )
    if re.search(r"天气|下雨|雨", text):
        return (
            "出行前后可以留意目的地天气；如果某天有雨，直接对我说“第二天下雨，换成室内景点”，"
            "我会重新选点，并照常推演时刻和校验。"
        )

    m = re.search(r"第([一二两三四五六七八九十\d]+)天", text)
    target = _cn_number(m.group(1)) if m else None
    days = [d for d in plan.days if target is None or d.day_index == target]
    if not days:
        return f"目前方案里没有第{target}天，共有 {len(plan.days)} 天。"
    lines = []
    for day in days:
        names = " → ".join(f"{item.start_time} {item.name}" for item in day.items)
        travels = [item.travel_in_minutes for item in day.items if item.travel_in_minutes]
        travel_text = (
            f"相邻通勤约 {' / '.join(map(str, travels))} 分钟"
            if travels
            else "地点彼此相邻"
        )
        lines.append(
            f"第{day.day_index}天（{day.date}）：{names}。{travel_text}，人均约 ¥{day_cost(day):.0f}。"
        )
    tail = "以上地点都来自工具检索的候选池，时刻由代码按营业时间和通勤推演，并经过 R0~R5 校验。"
    if plan.unresolved:
        tail = f"这版还有未解决项：{'；'.join(plan.unresolved)}。"
    return "\n".join(lines) + "\n" + tail


@dataclass
class OrchestrationContext:
    """一次规划过程中累积的上下文。"""

    demand: Demand
    pool: dict[str, POI] = field(default_factory=dict)
    dialog: list[dict] = field(default_factory=list)
    feedback: str = ""
    tool_round: int = 0
    weather: dict[str, dict] = field(default_factory=dict)
    origin_coord: tuple[float, float] | None = None
    keep_days: dict[int, list[dict]] = field(default_factory=dict)
    user_instruction: str = ""
    refine_action: RefineAction | None = None
    base_selections: list[dict] = field(default_factory=list)
    day_end_min: int | None = None
    allow_tools: bool = True


class BaseLLM(ABC):
    @abstractmethod
    def extract_demand(self, user_input: str, history: list[dict] | None = None) -> Demand:
        """把自然语言需求抽取为结构化需求对象。"""

    @abstractmethod
    def extract_draft(
        self,
        user_input: str,
        history: list[dict] | None = None,
        base: DemandDraft | None = None,
    ) -> DemandDraft:
        """抽取需求草稿，并给出缺失字段与追问问题。"""

    @abstractmethod
    def next_action(self, ctx: OrchestrationContext) -> ModelOutput:
        """决定下一步：调用工具，或给出选点顺序。"""

    @abstractmethod
    def route_intent(
        self,
        text: str,
        stage: str,
        draft: DemandDraft | None = None,
        demand: Demand | None = None,
        plan=None,
        versions: list[dict] | None = None,
        current_version: int = 0,
    ) -> IntentResult:
        """判断用户话语的意图，供统一自然语言对话调度。"""


class MockLLM(BaseLLM):
    """离线模拟模型：按规则解析需求，从候选池中挑选可执行的选点方案。"""

    @staticmethod
    def _parse_draft_text(text: str) -> DemandDraft:
        city = next((c for c in KNOWN_CITIES if c in text), None)

        day_tokens = []
        for match in re.finditer(r"(\d+|[零一二两三四五六七八九十]+)\s*天", text):
            prefix = text[:match.start()]
            if prefix.endswith(("第", "再", "多", "加", "少", "减", "增", "短", "长")):
                continue  # “第二天”“再加一天”等不是总天数
            if prefix.endswith(("追加", "增加", "延长", "缩短", "减少")):
                continue
            day_tokens.append(match.group(1))
        days = _cn_number(day_tokens[-1]) if day_tokens else None
        if days is not None:
            days = int(max(1, min(days, 15)))

        budget_tokens = re.findall(
            r"(?:人均预算|预算|人均|花费)\s*(?:改成|改为|调整为|调到|变成|加到|提到|提高到|设为|是|到)?\s*[¥￥]?\s*(\d+(?:\.\d+)?|[零一二两三四五六七八九十]+)",
            text,
        )
        if not budget_tokens:
            budget_tokens = re.findall(r"(\d+(?:\.\d+)?)\s*(?:元|块|以内)", text)
        parsed_budget = _cn_number(budget_tokens[-1]) if budget_tokens else None
        budget = float(parsed_budget) if parsed_budget else None

        people_tokens = re.findall(r"([一二两三四五六七八九十\d]+)\s*个?人", text)
        people = int(_cn_number(people_tokens[-1])) if people_tokens else 1

        pace = None
        if any(k in text for k in ("轻松", "别太累", "放松", "不赶", "悠闲")):
            pace = "relaxed"
        elif any(k in text for k in ("紧凑", "赶", "多去几个")):
            pace = "tight"

        start: date | None = None
        iso_dates = re.findall(r"(\d{4}-\d{2}-\d{2})", text)
        if iso_dates:
            start = date.fromisoformat(iso_dates[-1])
        elif "下个月" in text:
            start = date.today() + timedelta(days=30)
        elif "周末" in text:
            today = date.today()
            start = today + timedelta(days=(5 - today.weekday()) % 7 or 7)
        dates = None
        if start is not None:
            end = start + timedelta(days=(days or 1) - 1)
            dates = (start.isoformat(), end.isoformat())

        interests = [tag for tag in ("美食", "自然", "人文", "亲子", "购物", "古迹") if tag in text]

        origin = None
        m = re.search(r"从([一-龥]{2,6})(?:出发|周边|附近)", text)
        if m:
            origin = m.group(1)
        near = "周边" in text or "附近" in text

        return DemandDraft(
            destination=city, dates=dates, days=days, people=people, budget=budget,
            pace=pace or "moderate", interests=interests, origin=origin,
            radius_km=30.0 if near else None,
        )

    def extract_draft(
        self,
        user_input: str,
        history: list[dict] | None = None,
        base: DemandDraft | None = None,
    ) -> DemandDraft:
        turns = [t.get("content", "") for t in (history or []) if t.get("role") == "user"]
        text = " ".join(turns + [user_input])
        parsed = self._parse_draft_text(text)
        draft = base.model_copy(deep=True) if base else DemandDraft()
        days_before = draft.days

        for name in ("destination", "dates", "days", "budget", "origin", "radius_km"):
            value = getattr(parsed, name)
            if value is not None:
                setattr(draft, name, value)
        if re.search(r"[一二两三四五六七八九十\d]+\s*个?人", text):
            draft.people = parsed.people
        if parsed.pace != "moderate":
            draft.pace = parsed.pace
        if parsed.interests:
            draft.interests = parsed.interests

        # 最新一句话里的显式改动覆盖历史值（如“预算改成1200”“再加一天”）
        patch = _extract_demand_patch(user_input, draft)
        for name, value in patch.items():
            setattr(draft, name, value)
        if draft.days and draft.dates and ("days" in patch or draft.days != days_before):
            try:
                start_day = date.fromisoformat(draft.dates[0])
                draft.dates = (
                    start_day.isoformat(),
                    (start_day + timedelta(days=int(draft.days) - 1)).isoformat(),
                )
            except (ValueError, TypeError):
                pass
        if re.search(r"轻松|别太累|放松|不赶|悠闲", user_input):
            draft.pace = "relaxed"
        elif re.search(r"紧凑|多去几个", user_input):
            draft.pace = "tight"

        # 预算缺失时，允许用户只回一个数字（如“1000”）
        if draft.budget is None:
            m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*(?:元|块|左右)?\s*", user_input)
            if m:
                draft.budget = float(m.group(1))

        # 天数已给、日期缺失时按下个月补全，交由复述确认，避免对话无法收敛
        if draft.days and not draft.dates:
            start = date.today() + timedelta(days=30)
            draft.dates = (
                start.isoformat(),
                (start + timedelta(days=draft.days - 1)).isoformat(),
            )

        near = "周边" in text or "附近" in text
        missing: list[str] = []
        questions: list[str] = []
        if not draft.destination:
            missing.append("destination")
            questions.append("请问想去哪个城市？")
        if not draft.dates or not draft.days:
            missing.append("dates/days")
            questions.append("请告诉我出行日期（或月份）和玩几天？")
        if not draft.budget:
            missing.append("budget")
            questions.append("人均预算大概是多少元？")
        if near and not draft.origin:
            missing.append("origin")
            questions.append("您说的「周边」以哪个城市为中心？")

        draft.missing = missing
        draft.questions = questions[:2]  # 一次最多两个问题
        return draft

    def extract_demand(self, user_input: str, history: list[dict] | None = None) -> Demand:
        """兼容一步到位入口：缺失字段按默认值补全，不追问。"""
        text = user_input
        city = next((c for c in KNOWN_CITIES if c in text), "杭州")

        m = re.search(r"(\d+|[零一二两三四五六七八九十]+)\s*天", text)
        days = (_cn_number(m.group(1)) if m else None) or 2
        days = max(1, min(days, 7))

        m = re.search(r"(?:人均|预算|花费)\s*(\d+(?:\.\d+)?|[零一二两三四五六七八九十]+)", text)
        if not m:
            m = re.search(r"(\d+(?:\.\d+)?)\s*(?:元|块|以内)", text)
        parsed_budget = _cn_number(m.group(1)) if m else None
        budget = float(parsed_budget) if parsed_budget else 1000.0

        m = re.search(r"(\d+)\s*人", text)
        people = int(m.group(1)) if m else 1

        if any(k in text for k in ("轻松", "别太累", "放松", "不赶", "悠闲")):
            pace = "relaxed"
        elif any(k in text for k in ("紧凑", "赶", "多去几个")):
            pace = "tight"
        else:
            pace = "moderate"

        m = re.search(r"(\d{4}-\d{2}-\d{2})", text)
        start = date.fromisoformat(m.group(1)) if m else date.today() + timedelta(days=30)
        dates = (start.isoformat(), (start + timedelta(days=days - 1)).isoformat())

        interests = [tag for tag in ("美食", "自然", "人文", "亲子", "购物", "古迹") if tag in text]

        return Demand(
            destination=city, dates=dates, days=days, people=people, budget=budget,
            transport="transit", interests=interests, pace=pace,
        )

    def route_intent(
        self,
        text: str,
        stage: str,
        draft: DemandDraft | None = None,
        demand: Demand | None = None,
        plan=None,
        versions: list[dict] | None = None,
        current_version: int = 0,
    ) -> IntentResult:
        text = (text or "").strip()
        if plan is None:
            if _is_confirmation(text):
                if draft is not None and draft.is_ready:
                    return IntentResult(intent="confirm")
                return IntentResult(intent="clarify", reply="信息还不太完整，我先确认几个问题。")
            return IntentResult(intent="update_demand", instruction=text)

        if _looks_rollback(text):
            return IntentResult(
                intent="history",
                version_index=_parse_version_index(text, current_version),
            )

        if _looks_explain(text):
            return IntentResult(intent="explain", reply=_explain_plan(text, demand, plan))

        if demand is not None:
            patch = _extract_demand_patch(text, demand)
            if patch:
                return IntentResult(intent="update_demand", demand_patch=patch, instruction=text)

        if _REFINE_RE.search(text):
            return IntentResult(intent="refine", instruction=text)

        return IntentResult(
            intent="clarify",
            reply=(
                "我记下了，但还没确定要改哪里。可以这样说：“第二天太赶，少去一个景点”"
                "“把火锅换进来”“第二天不想去雷峰塔”；想改需求可以说“预算改成 1200”“再加一天”；"
                "也可以问“为什么第二天这么早出发”。"
            ),
        )

    def next_action(self, ctx: OrchestrationContext) -> ModelOutput:
        if ctx.feedback:
            return self._select(ctx, conservative=True)  # 校验失败：收紧策略重排
        if ctx.user_instruction:
            action = ctx.refine_action or parse_instruction(ctx.user_instruction, ctx.demand)
            ctx.refine_action = action
            return ModelOutput(kind="selection", days=action.apply(ctx.base_selections, ctx.pool))

        city = ctx.demand.destination
        if ctx.tool_round == 0:
            return ModelOutput(kind="tool_call", calls=[
                ToolCall(name="search_poi", args={"keywords": "景点", "city": city}),
            ])
        if ctx.tool_round == 1:
            return ModelOutput(kind="tool_call", calls=[
                ToolCall(name="search_poi", args={"keywords": "餐饮", "city": city}),
            ])
        if ctx.tool_round == 2:
            return ModelOutput(kind="tool_call", calls=[
                ToolCall(name="search_poi", args={"keywords": "住宿", "city": city}),
                ToolCall(name="weather", args={"city": city, "date": ctx.demand.dates[0]}),
            ])
        return self._select(ctx)

    def _select(self, ctx: OrchestrationContext, conservative: bool = False) -> ModelOutput:
        pool = list(ctx.pool.values())
        if not pool:
            return ModelOutput(kind="selection", days=[])

        scenics = [p for p in pool if p.category == Category.SCENIC]
        foods = [p for p in pool if p.category == Category.RESTAURANT]
        hotels = [p for p in pool if p.category == Category.HOTEL]
        if not scenics or not foods or not hotels:
            return ModelOutput(kind="selection", days=[])

        rain = any("雨" in json.dumps(w, ensure_ascii=False) for w in ctx.weather.values())
        interests = ctx.demand.interests

        def hits(p: POI) -> int:
            return sum(
                1 for tag in interests
                if tag in p.name
                or (tag == "美食" and p.category == Category.RESTAURANT)
                or (tag in ("自然", "人文", "古迹") and p.category == Category.SCENIC)
            )

        def outdoor(p: POI) -> bool:
            return rain and p.category == Category.SCENIC and not any(
                k in p.name for k in ("博物馆", "美术馆", "馆", "室内")
            )

        def score(p: POI):
            return (1 if outdoor(p) else 0, p.cost, -(p.rating or 0), -hits(p))

        scenics.sort(key=score)
        foods.sort(key=score)
        hotels.sort(key=lambda p: (p.cost, -(p.rating or 0)))

        daily_scenic = min(ctx.demand.max_scenic, max(2, len(scenics) // max(ctx.demand.days, 1)))
        if conservative:
            daily_scenic = 2

        selections: list[dict] = []
        for i in range(ctx.demand.days):
            picked = [scenics[(i * daily_scenic + j) % len(scenics)] for j in range(daily_scenic)]
            food = foods[i % len(foods)]
            hotel = hotels[i % len(hotels)]
            ordered = self._nearest_order(picked + [food])
            ordered.append(hotel)  # 住宿放最后
            selections.append({"day_index": i + 1, "poi_ids": [p.id for p in ordered]})
        return ModelOutput(kind="selection", days=selections)

    @staticmethod
    def _nearest_order(points: list[POI]) -> list[POI]:
        """最近邻贪心排序，减少跨城折返（降低 R3 通勤超标概率）。"""
        if not points:
            return []
        ordered = [points[0]]
        rest = list(points[1:])
        current = points[0]
        while rest:
            nxt = min(rest, key=lambda p: haversine_km(current.coord, p.coord))
            ordered.append(nxt)
            rest.remove(nxt)
            current = nxt
        return ordered


class OpenAILLM(BaseLLM):
    """兼容 OpenAI 函数调用协议的真实模型客户端。"""

    def __init__(self) -> None:
        from openai import OpenAI

        self.client = OpenAI(api_key=settings.LLM_API_KEY, base_url=settings.LLM_BASE_URL)
        self.model = settings.LLM_MODEL

    def extract_draft(
        self,
        user_input: str,
        history: list[dict] | None = None,
        base: DemandDraft | None = None,
    ) -> DemandDraft:
        prompt = _fill_prompt(
            DEMAND_PROMPT,
            history=json.dumps(history or [], ensure_ascii=False),
            user_input=user_input,
            today=date.today().isoformat(),
        )
        response = self.client.chat.completions.create(
            model=self.model,
            messages=[
                {"role": "system", "content": ROLE_PROMPT},
                {"role": "user", "content": prompt},
            ],
            response_format={"type": "json_object"},
        )
        data = _loads_json(response.choices[0].message.content or "{}")
        try:
            draft = DemandDraft.model_validate(_normalize_draft_payload(data))
        except Exception:
            draft = base.model_copy(deep=True) if base is not None else DemandDraft()
        if base is not None:
            for name in (
                "destination", "dates", "days", "budget", "people",
                "transport", "interests", "pace", "origin", "radius_km",
            ):
                value = getattr(draft, name)
                default = getattr(DemandDraft(), name)
                if value is None or value == default:
                    setattr(draft, name, getattr(base, name))
        return draft

    def extract_demand(self, user_input: str, history: list[dict] | None = None) -> Demand:
        draft = self.extract_draft(user_input, history)
        if draft.is_ready:
            return draft.to_demand()
        return Demand(
            destination=draft.destination or "杭州",
            dates=draft.dates or ("", ""),
            days=draft.days or 2,
            people=draft.people,
            budget=draft.budget or 1000.0,
            transport=draft.transport,
            interests=draft.interests,
            pace=draft.pace,
            origin=draft.origin,
            radius_km=draft.radius_km,
        )

    def route_intent(
        self,
        text: str,
        stage: str,
        draft: DemandDraft | None = None,
        demand: Demand | None = None,
        plan=None,
        versions: list[dict] | None = None,
        current_version: int = 0,
    ) -> IntentResult:
        plan_summary = ""
        if plan is not None:
            plan_summary = json.dumps(
                {
                    "demand": plan.demand.model_dump(),
                    "days": [
                        {
                            "day_index": day.day_index,
                            "date": day.date,
                            "items": [
                                {
                                    "name": item.name,
                                    "category": item.category.value,
                                    "start_time": item.start_time,
                                    "end_time": item.end_time,
                                    "cost": item.cost,
                                    "travel_in_minutes": item.travel_in_minutes,
                                }
                                for item in day.items
                            ],
                        }
                        for day in plan.days
                    ],
                    "unresolved": plan.unresolved,
                },
                ensure_ascii=False,
            )
        prompt = _fill_prompt(
            INTENT_PROMPT,
            stage=stage,
            draft=json.dumps(draft.model_dump(), ensure_ascii=False) if draft else "无",
            demand=json.dumps(demand.model_dump(), ensure_ascii=False) if demand else "无",
            plan=plan_summary or "无",
            versions=json.dumps(versions or [], ensure_ascii=False),
            current_version=current_version,
            text=text,
        )
        response = self.client.chat.completions.create(
            model=self.model,
            messages=[
                {"role": "system", "content": ROLE_PROMPT},
                {"role": "user", "content": prompt},
            ],
            response_format={"type": "json_object"},
        )
        try:
            data = _loads_json(response.choices[0].message.content or "{}")
            result = IntentResult.model_validate(data)
        except Exception:
            return IntentResult(
                intent="clarify", reply="我暂时没理解你的意思，可以换个说法再试一次。"
            )
        if plan is None and result.intent not in {"confirm", "clarify", "update_demand"}:
            result = IntentResult(intent="update_demand", instruction=text, demand_patch=result.demand_patch)
        if result.intent == "update_demand" and not result.demand_patch:
            result.instruction = result.instruction or text
        return result

    def next_action(self, ctx: OrchestrationContext) -> ModelOutput:
        messages: list[dict] = [
            {"role": "system", "content": ROLE_PROMPT},
            {"role": "user", "content": f"出行需求：{ctx.demand.model_dump_json()}"},
            *ctx.dialog[-settings.RECENT_DIALOG_TURNS:],
        ]
        if ctx.pool:
            pool_text = "\n".join(
                f"{p.id} | {p.name} | {p.category.value} | 评分{p.rating} | 人均{p.cost:.0f}元 | "
                f"营业{p.open_hours[0]}-{p.open_hours[1]}"
                for p in ctx.pool.values()
            )
            messages.append({"role": "user", "content": "候选池：\n" + pool_text})
        if ctx.base_selections:
            current = json.dumps(ctx.base_selections, ensure_ascii=False)
            messages.append({"role": "user", "content": f"当前行程选点：{current}"})
        if ctx.user_instruction:
            messages.append({"role": "user", "content": refine_instruction(ctx.user_instruction, ctx.demand.days)})
        if ctx.feedback:
            messages.append({"role": "user", "content": describe_feedback(ctx.feedback, ctx.keep_days)})
        if not ctx.user_instruction and not ctx.feedback:
            messages.append({
                "role": "user",
                "content": selection_instruction(ctx.demand.days, ctx.demand, ctx.weather, ctx.keep_days),
            })

        kwargs: dict = {"model": self.model, "messages": messages}
        if ctx.allow_tools:
            kwargs["tools"] = TOOL_DECLARATIONS
            kwargs["tool_choice"] = "auto"
        else:
            kwargs["response_format"] = {"type": "json_object"}

        response = self.client.chat.completions.create(**kwargs)
        message = response.choices[0].message
        if getattr(message, "tool_calls", None) and ctx.allow_tools:
            calls = []
            for tc in message.tool_calls:
                try:
                    args = json.loads(tc.function.arguments or "{}")
                except json.JSONDecodeError:
                    args = {}
                calls.append(ToolCall(name=tc.function.name, args=args if isinstance(args, dict) else {}))
            return ModelOutput(kind="tool_call", calls=calls)
        data = _loads_json(message.content or "{}")
        return ModelOutput(kind="selection", days=data.get("days", []))


def get_llm() -> BaseLLM:
    """按配置返回模型实例。"""
    if settings.USE_MOCK_LLM or not settings.LLM_API_KEY:
        return MockLLM()
    return OpenAILLM()
