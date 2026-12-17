"""数据预处理流水线：把外部接口的异构原始返回转换为统一 POI 记录。

对应开题报告的六条规则：
1. 平台类目映射为六类；2. 坐标统一 GCJ-02；3. 营业时间缺失按类目估算并标记；
4. 评分缺失保持空缺；5. 人均消费缺失按同城同类目中位数补齐；6. 同名且 200m 内合并。
"""
from __future__ import annotations

import math
import re
import statistics
from typing import Any, Iterable

from app.models.poi import Category, POI
from app.utils import haversine_km

# 平台类目 -> 六类映射
CATEGORY_MAP: dict[str, Category] = {
    "风景名胜": Category.SCENIC,
    "旅游景点": Category.SCENIC,
    "公园": Category.SCENIC,
    "scenic": Category.SCENIC,
    "餐厅": Category.RESTAURANT,
    "美食": Category.RESTAURANT,
    "food": Category.RESTAURANT,
    "酒店": Category.HOTEL,
    "宾馆": Category.HOTEL,
    "住宿": Category.HOTEL,
    "火车站": Category.HUB,
    "机场": Category.HUB,
    "地铁站": Category.HUB,
    "交通枢纽": Category.HUB,
    "购物中心": Category.DISTRICT,
    "商场": Category.DISTRICT,
    "商圈": Category.DISTRICT,
}

# 营业时间缺失时的类目默认值
DEFAULT_OPEN_HOURS: dict[str, tuple[str, str]] = {
    "景点": ("08:30", "17:30"),
    "餐饮": ("10:00", "21:30"),
    "住宿": ("00:00", "23:59"),
    "交通枢纽": ("00:00", "23:59"),
    "商圈": ("10:00", "22:00"),
    "其他": ("08:30", "17:30"),
}

_HOURS_RE = re.compile(r"(\d{1,2}:\d{2})\s*[-~至—]\s*(\d{1,2}:\d{2})")

# ---------- 坐标转换（统一到 GCJ-02） ----------
_PI = math.pi
_A = 6378245.0
_EE = 0.00669342162296594323


def _transform_lat(x: float, y: float) -> float:
    ret = -100.0 + 2.0 * x + 3.0 * y + 0.2 * y * y + 0.1 * x * y + 0.2 * math.sqrt(abs(x))
    ret += (20.0 * math.sin(6.0 * x * _PI) + 20.0 * math.sin(2.0 * x * _PI)) * 2.0 / 3.0
    ret += (20.0 * math.sin(y * _PI) + 40.0 * math.sin(y / 3.0 * _PI)) * 2.0 / 3.0
    ret += (160.0 * math.sin(y / 12.0 * _PI) + 320.0 * math.sin(y * _PI / 30.0)) * 2.0 / 3.0
    return ret


def _transform_lng(x: float, y: float) -> float:
    ret = 300.0 + x + 2.0 * y + 0.1 * x * x + 0.1 * x * y + 0.1 * math.sqrt(abs(x))
    ret += (20.0 * math.sin(6.0 * x * _PI) + 20.0 * math.sin(2.0 * x * _PI)) * 2.0 / 3.0
    ret += (20.0 * math.sin(x * _PI) + 40.0 * math.sin(x / 3.0 * _PI)) * 2.0 / 3.0
    ret += (150.0 * math.sin(x / 12.0 * _PI) + 300.0 * math.sin(x / 30.0 * _PI)) * 2.0 / 3.0
    return ret


def wgs84_to_gcj02(lng: float, lat: float) -> tuple[float, float]:
    dlat = _transform_lat(lng - 105.0, lat - 35.0)
    dlng = _transform_lng(lng - 105.0, lat - 35.0)
    radlat = lat / 180.0 * _PI
    magic = math.sin(radlat)
    magic = 1 - _EE * magic * magic
    sqrtmagic = math.sqrt(magic)
    dlat = (dlat * 180.0) / ((_A * (1 - _EE)) / (magic * sqrtmagic) * _PI)
    dlng = (dlng * 180.0) / (_A / sqrtmagic * math.cos(radlat) * _PI)
    return round(lng + dlng, 6), round(lat + dlat, 6)


def bd09_to_gcj02(bd_lng: float, bd_lat: float) -> tuple[float, float]:
    x, y = bd_lng - 0.0065, bd_lat - 0.006
    z = math.sqrt(x * x + y * y) - 0.00002 * math.sin(y * _PI)
    theta = math.atan2(y, x) - 0.000003 * math.cos(x * _PI)
    return wgs84_to_gcj02(z * math.cos(theta), z * math.sin(theta))


def _parse_location(raw: dict) -> tuple[float, float]:
    loc = raw.get("location") or raw.get("coord") or raw.get("lnglat")
    if isinstance(loc, dict):
        lng, lat = loc.get("lng", loc.get("lon", 0)), loc.get("lat", 0)
    elif isinstance(loc, (list, tuple)) and len(loc) >= 2:
        lng, lat = loc[0], loc[1]
    elif isinstance(loc, str) and "," in loc:
        lng, lat = (float(x) for x in loc.split(",", 1))
    else:
        lng, lat = float(raw.get("lng", 0)), float(raw.get("lat", 0))
    lng, lat = float(lng), float(lat)
    crs = str(raw.get("coord_type", "gcj02")).lower()
    if crs in {"wgs84", "gps"}:
        return wgs84_to_gcj02(lng, lat)
    if crs in {"bd09", "baidu"}:
        return bd09_to_gcj02(lng, lat)
    return (lng, lat)  # 高德与内置 Mock 均为 GCJ-02


def _parse_hours(value: Any) -> tuple[tuple[str, str], list[tuple[str, str]]] | None:
    """解析营业时间，返回 (主时段, 额外时段列表)。"""
    if not value or value in {"暂无", "全天开放", "全天", "24小时", "24小时营业"}:
        return None
    if isinstance(value, (list, tuple)) and len(value) == 2 and isinstance(value[0], str):
        return (str(value[0]), str(value[1])), []
    text = str(value).replace("：", ":")
    if "24小时" in text:
        return None
    matches = _HOURS_RE.findall(text)
    if not matches:
        return None

    def norm(token: str) -> str:
        hour, minute = token.split(":")
        return f"{int(hour):02d}:{minute.zfill(2)}"

    spans = [(norm(start), norm(end)) for start, end in matches]
    return spans[0], spans[1:]


def _map_category(raw_cat: Any) -> Category:
    """映射平台类目到六类，兼容高德多级类目（如「风景名胜;公园广场;公园」）。"""
    text = str(raw_cat or "").strip()
    if not text:
        return Category.OTHER
    if text in CATEGORY_MAP:
        return CATEGORY_MAP[text]
    for part in re.split(r"[;；,，/|>]", text):
        part = part.strip()
        if part in CATEGORY_MAP:
            return CATEGORY_MAP[part]
    for key, category in CATEGORY_MAP.items():
        if len(key) > 1 and key in text:
            return category
    if any(k in text for k in ("风景", "公园", "景点", "游乐", "博物馆", "纪念馆", "美术馆", "旅游")):
        return Category.SCENIC
    if any(k in text for k in ("餐饮", "餐厅", "美食", "小吃", "咖啡", "茶艺", "快餐厅", "中餐厅")):
        return Category.RESTAURANT
    if any(k in text for k in ("住宿", "酒店", "宾馆", "旅馆", "民宿")):
        return Category.HOTEL
    if any(k in text for k in ("交通", "火车站", "机场", "地铁", "公交", "港口")):
        return Category.HUB
    if any(k in text for k in ("购物", "商场", "商圈", "超市", "市场")):
        return Category.DISTRICT
    return Category.OTHER


def _to_float(value: Any) -> float | None:
    if value in (None, "", "暂无", "免费且无定价"):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def preprocess_poi(
    raws: Iterable[dict],
    city: str = "",
    source: str = "mock",
    source_priority: int = 1,
) -> list[POI]:
    """执行完整预处理流水线。"""
    pois: list[POI] = []

    for raw in raws:
        status = str(raw.get("businessstatus") or raw.get("business_status") or "")
        if "已停业" in status or "已歇业" in status:
            continue

        raw_cat = raw.get("typename") or raw.get("category") or raw.get("type") or "其他"
        category = _map_category(raw_cat)

        parsed = _parse_hours(raw.get("businesshours") or raw.get("open_hours"))
        extra_hours: list[tuple[str, str]] = []
        estimated: dict[str, bool] = {}
        if parsed is None:
            hours = DEFAULT_OPEN_HOURS[category.value]
            estimated["open_hours"] = True
        else:
            hours, extra_hours = parsed

        rating = _to_float(raw.get("rating"))

        cost = _to_float(raw.get("cost") if raw.get("cost") is not None else raw.get("price"))
        if cost is None:
            cost = 0.0
            estimated["cost"] = True  # 标记为待中位数补齐，区别于真实免费景点

        pois.append(
            POI(
                id=str(raw.get("id") or raw.get("poi_id") or f"{source}_{len(pois)}"),
                name=str(raw.get("name") or "未命名地点"),
                coord=_parse_location(raw),
                category=category,
                rating=rating,
                cost=cost,
                open_hours=hours,
                extra_hours=extra_hours,
                business_status=status,
                price_mode="per_room" if category == Category.HOTEL else "per_person",
                stay_minutes=(
                    int(raw["stay_minutes"]) if raw.get("stay_minutes") is not None else 60
                ),
                estimated=estimated,
                source=str(raw.get("source") or source),
                source_priority=int(raw.get("source_priority", source_priority)),
            )
        )

    _fill_cost_by_median(pois, city)
    return _deduplicate(pois)


def _fill_cost_by_median(pois: list[POI], city: str = "") -> None:
    """规则 5：人均消费缺失时按同城同类目中位数补齐，并保留估算标记。"""
    groups: dict[tuple[str, str], list[float]] = {}
    for p in pois:
        if not p.estimated.get("cost"):
            groups.setdefault((city, p.category.value), []).append(p.cost)
    medians = {k: statistics.median(v) for k, v in groups.items() if v}
    for p in pois:
        if p.estimated.get("cost"):
            key = (city, p.category.value)
            p.cost = round(medians.get(key, medians.get(("", p.category.value), 0.0)), 2)


def _deduplicate(pois: list[POI]) -> list[POI]:
    """规则 6：同名且相距 200m 内的记录合并，保留来源优先级较高者的信息。"""
    result: list[POI] = []
    for p in pois:
        for i, q in enumerate(result):
            if p.name == q.name and haversine_km(p.coord, q.coord) <= 0.2:
                result[i] = _merge(q, p)
                break
        else:
            result.append(p)
    return result


def _merge(a: POI, b: POI) -> POI:
    """合并同名 POI：优先保留来源等级高者，并用另一方填补其空缺字段。"""
    winner, loser = (a, b) if a.source_priority >= b.source_priority else (b, a)
    if winner.rating is None:
        winner.rating = loser.rating
    if winner.estimated.get("cost") and not loser.estimated.get("cost"):
        winner.cost = loser.cost
        winner.estimated.pop("cost", None)
    if winner.estimated.get("open_hours") and not loser.estimated.get("open_hours"):
        winner.open_hours = loser.open_hours
        winner.estimated.pop("open_hours", None)
    if not winner.extra_hours and loser.extra_hours:
        winner.extra_hours = loser.extra_hours
    return winner
