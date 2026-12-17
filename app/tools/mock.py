"""内置模拟数据源：无 API Key 时替代高德 / 天气接口，保证系统可离线演示与测试。

数据刻意保留字段缺失与异构格式（评分缺失、营业时间缺失、类目为平台原始值），
用于验证预处理流水线的补齐、映射与去重逻辑。
"""
from __future__ import annotations

from typing import Any

from app.utils import haversine_km

# 原始 POI 数据（模拟高德返回，字段不统一）
_MOCK_CITIES: dict[str, list[dict]] = {
    "杭州": [
        # ---- 景点 ----
        {"id": "hz_s1", "name": "西湖", "location": "120.149,30.247", "typename": "风景名胜",
         "rating": "4.9", "cost": 0, "businesshours": "08:00-18:00", "stay_minutes": 120},
        {"id": "hz_s2", "name": "灵隐寺", "location": "120.098,30.240", "typename": "风景名胜",
         "rating": "4.7", "cost": 45, "businesshours": "07:30-17:30", "stay_minutes": 120},
        {"id": "hz_s3", "name": "断桥残雪", "location": "120.150,30.259", "typename": "风景名胜",
         "rating": "4.6", "cost": 0, "stay_minutes": 60},  # 营业时间缺失，待估算
        {"id": "hz_s4", "name": "河坊街", "location": "120.168,30.241", "typename": "风景名胜",
         "cost": 0, "businesshours": "全天开放", "stay_minutes": 90},  # 评分缺失
        {"id": "hz_s5", "name": "雷峰塔", "location": "120.148,30.231", "typename": "风景名胜",
         "rating": "4.5", "cost": 40, "businesshours": "08:00-17:30", "stay_minutes": 90},
        {"id": "hz_s6", "name": "西溪湿地", "location": "120.065,30.267", "typename": "公园",
         "rating": "4.5", "cost": 80, "businesshours": "08:30-17:00", "stay_minutes": 180},
        # ---- 餐饮 ----
        {"id": "hz_r1", "name": "楼外楼", "location": "120.145,30.255", "typename": "餐厅",
         "rating": "4.5", "cost": 150, "businesshours": "10:00-21:30", "stay_minutes": 60},
        {"id": "hz_r2", "name": "知味观", "location": "120.163,30.242", "typename": "美食",
         "rating": "4.4", "businesshours": "10:00-21:30", "stay_minutes": 60},  # 消费缺失，按中位数补齐
        {"id": "hz_r3", "name": "外婆家", "location": "120.155,30.245", "typename": "餐厅",
         "rating": "4.3", "cost": 90, "businesshours": "10:30-21:00", "stay_minutes": 60},
        {"id": "hz_r4", "name": "海底捞火锅", "location": "120.156,30.246", "typename": "餐厅",
         "rating": "4.5", "cost": 110, "businesshours": "10:00-22:00", "stay_minutes": 90},
        # ---- 住宿 ----
        {"id": "hz_h1", "name": "西湖饭店", "location": "120.152,30.250", "typename": "酒店",
         "rating": "4.6", "cost": 280, "businesshours": "全天开放", "stay_minutes": 0},
        {"id": "hz_h2", "name": "湖滨客栈", "location": "120.160,30.248", "typename": "宾馆",
         "rating": "4.3", "cost": 220, "stay_minutes": 0},
        # ---- 交通枢纽 ----
        {"id": "hz_t1", "name": "杭州东站", "location": "120.213,30.289", "typename": "火车站",
         "rating": "4.2", "stay_minutes": 0},
    ],
    "北京": [
        {"id": "bj_s1", "name": "故宫博物院", "location": "116.397,39.917", "typename": "风景名胜",
         "rating": "4.9", "cost": 60, "businesshours": "08:30-17:00", "stay_minutes": 180},
        {"id": "bj_s2", "name": "景山公园", "location": "116.396,39.924", "typename": "公园",
         "rating": "4.6", "cost": 2, "businesshours": "06:30-21:00", "stay_minutes": 60},
        {"id": "bj_s3", "name": "什刹海", "location": "116.385,39.940", "typename": "风景名胜",
         "rating": "4.5", "cost": 0, "stay_minutes": 90},
        {"id": "bj_s4", "name": "颐和园", "location": "116.275,39.999", "typename": "风景名胜",
         "rating": "4.8", "cost": 30, "businesshours": "08:30-17:00", "stay_minutes": 180},
        {"id": "bj_s5", "name": "天坛公园", "location": "116.407,39.882", "typename": "公园",
         "rating": "4.7", "cost": 15, "businesshours": "08:00-17:00", "stay_minutes": 120},
        {"id": "bj_s6", "name": "北海公园", "location": "116.389,39.926", "typename": "公园",
         "rating": "4.6", "cost": 10, "businesshours": "08:30-17:00", "stay_minutes": 90},
        {"id": "bj_r1", "name": "全聚德", "location": "116.401,39.905", "typename": "餐厅",
         "rating": "4.4", "cost": 200, "businesshours": "10:00-21:30", "stay_minutes": 60},
        {"id": "bj_r2", "name": "护国寺小吃", "location": "116.378,39.938", "typename": "美食",
         "rating": "4.3", "cost": 60, "businesshours": "06:30-21:00", "stay_minutes": 60},
        {"id": "bj_r3", "name": "姚记炒肝", "location": "116.390,39.937", "typename": "美食",
         "rating": "4.2", "cost": 30, "businesshours": "06:00-21:00", "stay_minutes": 60},
        {"id": "bj_r4", "name": "老北京炸酱面", "location": "116.395,39.930", "typename": "餐厅",
         "rating": "4.2", "cost": 45, "businesshours": "10:00-21:00", "stay_minutes": 60},
        {"id": "bj_h1", "name": "王府井酒店", "location": "116.410,39.915", "typename": "酒店",
         "rating": "4.5", "cost": 350, "stay_minutes": 0},
    ],
}

_CATEGORY_HINTS = {
    "景点": {"风景名胜", "公园"},
    "餐饮": {"餐厅", "美食"},
    "住宿": {"酒店", "宾馆"},
    "交通枢纽": {"火车站", "机场", "地铁站"},
}

_SPEED_KMH = {"walk": 4.5, "bike": 15.0, "transit": 25.0, "car": 35.0}


def _city_data(city: str) -> list[dict]:
    return _MOCK_CITIES.get(city, _MOCK_CITIES["杭州"])


def mock_search_poi(
    keywords: str = "",
    city: str = "杭州",
    location: str | None = None,
    radius: int = 50000,
) -> list[dict]:
    data = _city_data(city)
    if not keywords:
        return list(data)
    kws = [k.strip() for k in keywords.replace("，", ",").split(",") if k.strip()]
    result: list[dict] = []
    for poi in data:
        cat = poi.get("typename", "")
        for kw in kws:
            if kw in poi["name"] or any(hint in _CATEGORY_HINTS.get(kw, set()) for hint in [cat]):
                result.append(poi)
                break
    return result or list(data)


def _coord(value: Any) -> tuple[float, float]:
    if isinstance(value, (list, tuple)) and len(value) >= 2:
        return float(value[0]), float(value[1])
    if isinstance(value, dict):
        c = value.get("coord")
        if isinstance(c, (list, tuple)) and len(c) >= 2:
            return float(c[0]), float(c[1])
        return float(value.get("lng", 0)), float(value.get("lat", 0))
    if isinstance(value, str) and "," in value:
        a, b = value.split(",", 1)
        return float(a), float(b)
    return (0.0, 0.0)


def mock_route(origin: Any, dest: Any, mode: str = "transit") -> dict:
    """按球面距离与交通方式速度估算通勤（分钟）。"""
    distance = haversine_km(_coord(origin), _coord(dest))
    speed = _SPEED_KMH.get(mode, 25.0)
    minutes = round(distance / speed * 60 + (5 if mode == "transit" else 0))
    return {"distance": round(distance, 2), "duration": max(minutes, 1), "mode": mode}


def mock_weather(city: str = "杭州", date: str = "") -> dict:
    return {"city": city, "date": date, "condition": "晴", "temp_high": 26, "temp_low": 18, "rain": False}


def mock_search_hotel(city: str = "杭州", location: str | None = None, price_range: str = "") -> list[dict]:
    data = _city_data(city)
    hotels = [p for p in data if p.get("typename") in {"酒店", "宾馆"}]
    return list(hotels)


def mock_geocode(address: str = "") -> str | None:
    """Mock 城市中心坐标；未知城市返回 None，由上层跳过半径筛选。"""
    if address not in _MOCK_CITIES:
        return None
    return str(_MOCK_CITIES[address][0].get("location", ""))
