"""高德 Web 服务接口封装，内置 Mock 降级。所有调用按类型缓存。"""
from __future__ import annotations

from typing import Any

import httpx

from app.cache import cached_call
from app.config import settings
from app.tools import mock
from app.utils import haversine_km

_AMAP_BASE = "https://restapi.amap.com/v3"
_MODE_MAP = {"walk": "walking", "bike": "bicycling", "transit": "transit/integration", "car": "driving"}
_SPEED_KMH = {"walk": 4.5, "bike": 15.0, "transit": 25.0, "car": 35.0}


def _use_mock() -> bool:
    return settings.USE_MOCK_AMAP or not settings.AMAP_KEY


def _provider() -> str:
    return "mock" if _use_mock() else "amap"


def _get(path: str, params: dict) -> dict:
    response = httpx.get(
        _AMAP_BASE + path,
        params={**params, "key": settings.AMAP_KEY, "output": "json"},
        timeout=10.0,
    )
    response.raise_for_status()
    return response.json()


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


def _estimate_route(origin: Any, dest: Any, mode: str) -> dict:
    """高德接口不可用时，按球面距离与交通方式速度估算通勤分钟数。"""
    distance = haversine_km(_coord(origin), _coord(dest))
    speed = _SPEED_KMH.get(mode, 25.0)
    minutes = round(distance / speed * 60 + (5 if mode == "transit" else 0))
    return {"distance": round(distance, 2), "duration": max(minutes, 1), "mode": mode, "estimated": True}


def _normalize_amap_poi(raw: dict) -> dict:
    """把高德原始 POI 字段适配为预处理流水线可识别的统一结构。"""
    biz = raw.get("biz_ext") if isinstance(raw.get("biz_ext"), dict) else {}
    raw_type = str(raw.get("type") or "")
    rating = biz.get("rating")
    cost = biz.get("cost")
    if isinstance(rating, list):
        rating = None
    if isinstance(cost, list):
        cost = None
    hours = biz.get("open_time") or biz.get("opentime2") or ""
    if isinstance(hours, list):
        hours = None
    stay = 60
    if any(k in raw_type for k in ("住宿", "酒店", "宾馆")):
        stay = 0
    elif any(k in raw_type for k in ("风景", "公园", "景点", "游乐", "博物馆", "纪念馆")):
        stay = 90
    return {
        "id": raw.get("id"),
        "name": raw.get("name"),
        "location": raw.get("location"),
        "type": raw_type,
        "typename": raw_type,
        "address": raw.get("address") if isinstance(raw.get("address"), str) else "",
        "cityname": raw.get("cityname") if isinstance(raw.get("cityname"), str) else "",
        "rating": rating,
        "cost": cost,
        "businesshours": hours,
        "businessstatus": raw.get("businessstatus") or "",
        "stay_minutes": stay,
        "source": "amap",
        "source_priority": 3,
    }


def search_poi(keywords: str, city: str = "杭州", location: Any = None, radius: int = 50000) -> list[dict]:
    params = {
        "keywords": keywords, "city": city, "location": str(location or ""),
        "radius": radius, "provider": _provider(),
    }

    def producer():
        if _use_mock():
            return mock.mock_search_poi(keywords, city, location, radius)
        query = {"keywords": keywords, "city": city, "offset": 25, "page": 1, "extensions": "all"}
        if location:
            query["location"] = str(location)
            query["radius"] = radius
        data = _get("/place/text", query)
        return [_normalize_amap_poi(p) for p in (data.get("pois") or [])]

    return cached_call("poi", params, producer)


def route(origin: Any, dest: Any, mode: str = "transit", city: str = "") -> dict:
    params = {
        "origin": str(origin), "dest": str(dest), "mode": mode,
        "city": city, "provider": _provider(),
    }

    def producer():
        if _use_mock():
            return mock.mock_route(origin, dest, mode)
        try:
            if mode == "transit":
                data = _get("/direction/transit/integration", {
                    "origin": str(origin), "destination": str(dest),
                    "city": city or "全国", "cityd": city or "",
                })
                route_data = data.get("route") or {}
                transits = route_data.get("transits") or data.get("transits") or []
                if transits:
                    duration = int(float(transits[0].get("duration", 0)) or 0)
                    return {"duration": max(1, duration // 60), "mode": mode}
                return _estimate_route(origin, dest, mode)
            amap_mode = _MODE_MAP.get(mode, "walking")
            data = _get(f"/direction/{amap_mode}", {
                "origin": str(origin), "destination": str(dest),
            })
            route_data = data.get("route") or {}
            paths = route_data.get("paths") or data.get("paths") or []
            if paths:
                duration = int(float(paths[0].get("duration", 0)) or 0)
                return {"duration": max(1, duration // 60), "mode": mode}
            return _estimate_route(origin, dest, mode)
        except Exception:
            # 单个交通方式接口不可用时降级为距离估算，避免打断整条规划链路
            return _estimate_route(origin, dest, mode)

    return cached_call("route", params, producer)


def weather(city: str = "杭州", date: str = "") -> dict:
    params = {"city": city, "date": date, "provider": _provider()}

    def producer():
        if _use_mock():
            return mock.mock_weather(city, date)
        data = _get("/weather/weatherInfo", {"city": city, "extensions": "all"})
        lives = data.get("lives") or []
        if lives:
            life = lives[0]
            return {
                "city": life.get("city", city),
                "condition": life.get("weather", "未知"),
                "temperature": life.get("temperature"),
                "wind": life.get("windpower"),
                "reporttime": life.get("reporttime"),
            }
        forecasts = data.get("forecasts") or []
        if forecasts and forecasts[0].get("casts"):
            cast = forecasts[0]["casts"][0]
            return {
                "city": city,
                "date": cast.get("date", date),
                "condition": cast.get("dayweather", "未知"),
                "temp_high": cast.get("daytemp"),
                "temp_low": cast.get("nighttemp"),
            }
        return {"city": city, "condition": "未知"}

    return cached_call("weather", params, producer)


def search_hotel(city: str = "杭州", location: Any = None, price_range: str = "") -> list[dict]:
    params = {
        "city": city, "location": str(location or ""),
        "price_range": price_range, "provider": _provider(),
    }

    def producer():
        if _use_mock():
            return mock.mock_search_hotel(city, location, price_range)
        data = _get(
            "/place/text",
            {"keywords": "酒店", "city": city, "offset": 25, "page": 1, "extensions": "all"},
        )
        return [_normalize_amap_poi(p) for p in (data.get("pois") or [])]

    return cached_call("hotel", params, producer)


def geocode(address: str = "") -> str | None:
    """地址 -> GCJ-02 坐标字符串，用于「周边」出行半径筛选。"""
    if not address:
        return None

    def producer():
        if _use_mock():
            return mock.mock_geocode(address)
        data = _get("/geocode/geo", {"address": address})
        geocodes = data.get("geocodes") or []
        return geocodes[0].get("location") if geocodes else None

    return cached_call("geocode", {"address": address, "provider": _provider()}, producer)
