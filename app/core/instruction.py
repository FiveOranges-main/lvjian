"""自然语言修改指令解析：把常见说法转成可执行的调整动作。"""
from __future__ import annotations

import re
from dataclasses import dataclass

from app.models import Demand, POI
from app.models.poi import Category
from app.utils import haversine_km

_CN_DIGITS = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_GENERIC_WORDS = ("一个", "一家", "景点", "餐厅", "地方", "这个", "那个", "这家", "那家", "太远", "太累", "早上", "晚上")


def _cn_num(token: str) -> int | None:
    if token.isdigit():
        return int(token)
    if "十" in token:
        high, _, low = token.partition("十")
        return (_CN_DIGITS.get(high, 1) if high else 1) * 10 + (_CN_DIGITS.get(low, 0) if low else 0)
    return _CN_DIGITS.get(token)


def _pick_unused(
    pids: list[str],
    pool: dict[str, POI],
    category: Category,
    near_coord: tuple[float, float],
    keyword: str = "",
    exclude_id: str = "",
) -> POI | None:
    """在同一类目中挑选尚未出现在当日行程里的地点；有名称关键词时优先匹配，否则取离被替换项最近的。"""
    candidates = [
        p for p in pool.values()
        if p.category == category and p.id not in pids and p.id != exclude_id
    ]
    if not candidates:
        return None
    if keyword:
        matched = [p for p in candidates if keyword in p.name]
        if matched:
            candidates = matched
    return min(candidates, key=lambda p: haversine_km(near_coord, p.coord))


@dataclass
class RefineAction:
    """一条可执行的修改动作。"""

    kind: str = "none"           # none / remove_scenic / remove_poi / replace_scenic / replace_food / relax / change_food / early_finish
    day_index: int | None = None
    keyword: str = ""
    day_end_min: int | None = None
    note: str = ""

    @staticmethod
    def _count(pids: list[str], pool: dict[str, POI], category: Category) -> int:
        return sum(1 for pid in pids if pid in pool and pool[pid].category == category)

    def apply(self, selections: list[dict], pool: dict[str, POI]) -> list[dict]:
        """对选点做代码侧调整，实现"少去一个点""换一个景点/餐厅"等确定性修改。"""
        result = [
            {"day_index": int(s.get("day_index", i + 1)), "poi_ids": list(s.get("poi_ids", []))}
            for i, s in enumerate(selections or [])
        ]
        if self.kind == "none":
            return result

        targets = [
            s for s in result if self.day_index is None or s["day_index"] == self.day_index
        ]
        for day in targets:
            pids = day["poi_ids"]
            if self.kind == "remove_scenic":
                scenics = [
                    pid for pid in pids
                    if pid in pool and pool[pid].category == Category.SCENIC
                ]
                if len(scenics) > 2:
                    pids.remove(scenics[-1])

            elif self.kind == "remove_poi" and self.keyword:
                idx = next(
                    (i for i, pid in enumerate(pids)
                     if pid in pool and self.keyword in pool[pid].name),
                    None,
                )
                if idx is not None:
                    removed = pool[pids[idx]]
                    pids.pop(idx)
                    minimum = (
                        2 if removed.category == Category.SCENIC
                        else 1 if removed.category == Category.RESTAURANT
                        else 0
                    )
                    if self._count(pids, pool, removed.category) < minimum:
                        repl = _pick_unused(
                            pids, pool, removed.category, removed.coord,
                            exclude_id=removed.id,
                        )
                        if repl is not None:
                            pids.insert(idx, repl.id)

            elif self.kind in {"replace_scenic", "replace_food"}:
                category = Category.SCENIC if self.kind == "replace_scenic" else Category.RESTAURANT
                idx = next(
                    (i for i, pid in enumerate(pids)
                     if pid in pool and pool[pid].category == category),
                    None,
                )
                if idx is not None:
                    removed = pool[pids[idx]]
                    repl = _pick_unused(
                        pids, pool, category, removed.coord,
                        keyword=self.keyword, exclude_id=removed.id,
                    )
                    if repl is not None:
                        pids[idx] = repl.id

            elif self.kind == "change_food" and self.keyword:
                replacement = next(
                    (
                        p.id for p in pool.values()
                        if p.category == Category.RESTAURANT
                        and self.keyword in p.name
                        and p.id not in pids
                    ),
                    None,
                )
                if replacement:
                    for idx, pid in enumerate(pids):
                        if pid in pool and pool[pid].category == Category.RESTAURANT:
                            pids[idx] = replacement
                            break
        return result


def parse_instruction(text: str, demand: Demand | None = None) -> RefineAction:
    """解析用户调整指令；未识别的指令交给真实模型理解。"""
    text = text or ""
    m = re.search(r"第([一二两三四五六七八九十\d]+)天", text)
    day_index = _cn_num(m.group(1)) if m else None

    if "火锅" in text:
        return RefineAction("change_food", day_index, "火锅", note="已将餐饮替换为火锅")

    # 点名去掉某个地点
    m = re.search(r"(?:别去|不去|不要去|去掉|删掉|取消|不想去|不想要)\s*([\u4e00-\u9fa5A-Za-z0-9]{2,12})", text)
    if m:
        keyword = re.sub(r"(?:了|吧|这个景点|这个|这家|那个|的|景点|餐厅)$", "", m.group(1))
        if keyword and len(keyword) >= 2 and not any(word == keyword for word in _GENERIC_WORDS):
            return RefineAction("remove_poi", day_index, keyword, note=f"已尝试去掉包含「{keyword}」的地点并补位")

    if any(k in text for k in ("少去一个景点", "减少景点", "去掉一个景点", "少去一个", "少一个景点", "少去点景点")):
        return RefineAction("remove_scenic", day_index, note="已减少一个景点（至少保留 2 个）")

    if "景点" in text and any(k in text for k in ("换", "改成", "换掉")):
        keyword = "馆" if any(k in text for k in ("室内", "下雨", "展馆", "博物馆")) else ""
        return RefineAction("replace_scenic", day_index, keyword, note="已尝试换一个更近的景点")

    if "餐厅" in text and any(k in text for k in ("换", "改成", "换掉")):
        return RefineAction("replace_food", day_index, note="已尝试换一家更近的餐厅")

    if any(k in text for k in ("早点回", "早一点回", "提前回", "不要晚上", "早点结束")):
        return RefineAction("early_finish", day_index, day_end_min=18 * 60, note="当日行程提前到 18:00 结束")

    if any(k in text for k in ("轻松", "别太累", "不赶", "太赶", "少走", "悠闲", "放松", "太满", "太紧凑")):
        return RefineAction("relax", day_index, note="已放宽节奏")

    return RefineAction("none", day_index)
