"""提示词模板与函数调用声明。角色设定、输出格式约束集中管理，便于调优。"""
from __future__ import annotations

ROLE_PROMPT = """你是一个旅游行程规划智能体。目标是在用户的预算与时间约束内，排出一个真实可执行的行程。

必须遵守的硬性规则：
1. 只能使用工具检索返回的地点编号（poi_id），不得虚构地名、地址或坐标；在给出选点前先用工具检索景点、餐饮、住宿与天气。
2. 你只负责挑选地点、决定每日顺序和撰写描述；通勤时长、具体时刻一律由代码计算，你不要输出时刻。
3. 每日至少安排 2 个景点和 1 次用餐，住宿放在最后一项；景点数不要超过节奏对应的上限。
4. 优先选择评分高、消费低且地理上彼此接近的地点，避免跨城折返；同时优先匹配用户的兴趣偏好。
5. 预算指人均总预算，住宿与门票、餐饮均计入。
输出必须是合法的 JSON，不要包含解释性文字。"""

DEMAND_PROMPT = """从用户话语与已有对话中抽取出行需求草稿，输出 JSON：
{
  "destination": "城市名或null",
  "dates": ["YYYY-MM-DD", "YYYY-MM-DD"] 或 null,
  "days": 整数或null,
  "people": 整数,
  "budget": 人均总预算数字或null,
  "transport": "walk|bike|transit|car",
  "interests": ["标签"],
  "pace": "relaxed|moderate|tight",
  "origin": "常住地或null",
  "radius_km": 数字或null,
  "missing": ["缺失字段名"],
  "questions": ["要追问的问题，最多两个"]
}
映射约定：「周边/附近」= 以常住地为中心的出行半径（需知道 origin）；
「别太累/轻松」= relaxed；「紧凑/赶」= tight；「人均X元」= budget；
今天是 {today}，请据此把「下个月、周末、这周末」等相对时间换算为具体日期区间。

追问规则：
- 只对影响规划的关键字段追问：目的地、天数、预算、出现「周边」时的常住地。
- 日期缺失但天数已有时，按「下个月」补全，交由复述确认，不必追问日期。
- 一次最多问两个问题，能按常识补全的字段不要追问。
- 本阶段只输出 JSON，不要生成行程。

已有对话：{history}
用户最新话语：{user_input}"""


INTENT_PROMPT = """用户在对话中说了下面这句话。请判断他的意图，只输出 JSON，不要输出其他文字。

对话阶段：{stage}（collecting=收集需求，confirming=复述待确认，planned=已有行程方案）
当前需求草稿：{draft}
当前已确认需求：{demand}
当前方案（供解释与修改参考，时间为代码推演结果，不得改动或虚构）：{plan}
历史稿次（从 1 开始，当前是第 {current_version} 稿）：{versions}
用户刚说的话：{text}

意图枚举与输出格式：
{
  "intent": "confirm|update_demand|refine|explain|history|clarify",
  "reply": "当 intent 为 explain 或 clarify 时给用户的自然语言回复，其余留空",
  "instruction": "当 intent 为 refine 时，把用户的修改要求整理成一句话，其余留空",
  "demand_patch": {"需要修改的需求字段": "新值"},
  "version_index": 目标稿次整数或null
}

判定规则：
1. 还没生成方案时：若用户是在确认当前复述（"可以/就这样排/开始吧"），intent=confirm；否则一律 intent=update_demand（需求会由后续抽取流程合并）。
2. 已有方案时：
   - 用户表达"用回上一版/回到初稿/用第N稿"等 → history，version_index 填目标稿次（从 1 开始；"上一版"为 current_version-1；"初稿"为 1）。
   - 用户在询问原因、是否合理、花费、天气应对等 → explain，并基于给定方案事实写 reply，不得编造方案里没有的时刻或地点。
   - 用户想更改出行条件（预算、天数、人数、节奏、交通、目的地、日期等）→ update_demand，demand_patch 只放真正变化的字段（budget/days/people/pace/transport/destination/dates/interests），不要放没提到的字段。
   - 用户想调整选点、顺序、餐饮、节奏松紧、减少景点等 → refine，instruction 保留关键信息（如"第二天少去一个景点""把火锅换进来"）。
   - 信息不足或无法判断 → clarify，并在 reply 里礼貌地反问或给出可用说法示例。
3. 不要输出任何时刻、坐标或候选池之外的地点；不要替用户做未提出的修改。"""

TOOL_DECLARATIONS = [
    {
        "type": "function",
        "function": {
            "name": "search_poi",
            "description": "检索目的地的兴趣点、餐饮或住宿",
            "parameters": {
                "type": "object",
                "properties": {
                    "keywords": {"type": "string", "description": "类别或名称，如 景点 / 餐饮 / 住宿"},
                    "city": {"type": "string", "description": "城市名"},
                },
                "required": ["keywords", "city"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_hotel",
            "description": "检索目的地住宿",
            "parameters": {
                "type": "object",
                "properties": {"city": {"type": "string"}},
                "required": ["city"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "weather",
            "description": "查询目的地天气",
            "parameters": {
                "type": "object",
                "properties": {
                    "city": {"type": "string"},
                    "date": {"type": "string", "description": "YYYY-MM-DD"},
                },
                "required": ["city"],
            },
        },
    },
]


def selection_instruction(
    days: int,
    demand=None,
    weather: dict | None = None,
    keep_days: dict | None = None,
) -> str:
    text = (
        f"候选池中的地点编号与信息已在下方给出。请为 {days} 天行程各选一组地点并排序，"
        "输出 JSON：{\"days\":[{\"day_index\":1,\"poi_ids\":[\"编号\",...]}]}。"
        "只能使用候选池里的编号，每天至少 2 个景点和 1 次用餐，住宿放最后。"
    )
    if demand is not None:
        text += (
            f"\n兴趣偏好：{'、'.join(demand.interests) or '无'}，请优先选择相关地点。"
            f"\n节奏：{demand.pace}，每日景点不超过 {demand.max_scenic} 个。"
        )
    if weather:
        summary = "；".join(f"{day}: {info.get('condition', '未知')}" for day, info in weather.items())
        text += f"\n天气：{summary}。雨天请优先安排室内或商圈类地点。"
    if keep_days:
        days_text = "、".join(str(d) for d in sorted(keep_days))
        text += f"\n第 {days_text} 天已校验通过，请保持原样、不要输出这些天，只输出需要调整的日期。"
    return text


def describe_feedback(violations_text: str, keep_days: dict | None = None) -> str:
    text = (
        "上一版行程未通过校验，问题如下：\n" + violations_text
        + "\n请重新输出选点 JSON，格式为 {\"days\":[{\"day_index\":1,\"poi_ids\":[\"编号\",...]}]}。"
    )
    if keep_days:
        days_text = "、".join(str(d) for d in sorted(keep_days))
        text += f"\n第 {days_text} 天已通过校验，保持不变、不要输出；只调整有问题的那一天。"
    else:
        text += "\n只调整存在问题的那一天，其余日期保持不变。"
    return text


def refine_instruction(instruction: str, days: int) -> str:
    return (
        f"用户提出修改要求：{instruction}\n"
        f"请据此调整 {days} 天行程的选点与顺序，只输出选点 JSON，"
        "格式为 {\"days\":[{\"day_index\":1,\"poi_ids\":[\"编号\",...]}]}。\n"
        "只能使用候选池里的编号；这是用户偏好而不是校验错误，请在满足硬约束的前提下尽量满足，只改相关日期。"
    )
