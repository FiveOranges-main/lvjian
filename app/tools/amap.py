"""高德 Web 服务接口封装，内置 Mock 降级。所有调用按类型缓存。"""
from __future__ import annotations

from typing import Any

import httpx

from app.cache import cached_call
from app.config import settings
from app.tools import mock

_AMAP_BASE = "https://restapi.amap.com/v3"
_MODE_MAP = {"walk": "walking", "bike": "riding", "transit": "transit/integration", "car": "driving"}


def _get(path: str, params: dict) -> dict:
    response = httpx.get(
        _AMAP_BASE + path,
        params={**params, "key": settings.AMAP_KEY, "output": "json"},
        timeout=10.0,
    )
    response.raise_for_status()
    return response.json()


def search_poi(keywords: str, city: str = "杭州", location: Any = None, radius: int = 50000) -> list[dict]:
    params = {"keywords": keywords, "city": city, "location": str(location or ""), "radius": radius}

    def producer():
        if settings.USE_MOCK_AMAP:
            return mock.mock_search_poi(keywords, city, location, radius)
        data = _get("/place/text", {**params, "offset": 25, "page": 1, "extensions": "all"})
        return data.get("pois", [])

    return cached_call("poi", params, producer)


def route(origin: Any, dest: Any, mode: str = "transit") -> dict:
    params = {"origin": str(origin), "dest": str(dest), "mode": mode}

    def producer():
        if settings.USE_MOCK_AMAP:
            return mock.mock_route(origin, dest, mode)
        amap_mode = _MODE_MAP.get(mode, "transit/integration")
        path = "/direction/transit/integration" if mode == "transit" else f"/direction/{amap_mode}"
        data = _get(path, {"origin": str(origin), "destination": str(dest)})
        if mode == "transit":
            transits = data.get("transits", [])
            return {"duration": int(transits[0].get("duration", 1)) // 60} if transits else {"duration": 1}
        paths = data.get("paths", [])
        return {"duration": int(paths[0].get("duration", 1)) // 60} if paths else {"duration": 1}

    return cached_call("route", params, producer)


def weather(city: str = "杭州", date: str = "") -> dict:
    params = {"city": city, "date": date}

    def producer():
        if settings.USE_MOCK_AMAP:
            return mock.mock_weather(city, date)
        data = _get("/weather/weatherInfo", {"city": city, "extensions": "all"})
        lives = data.get("lives", [])
        return lives[0] if lives else {"city": city, "condition": "未知"}

    return cached_call("weather", params, producer)


def search_hotel(city: str = "杭州", location: Any = None, price_range: str = "") -> list[dict]:
    params = {"city": city, "location": str(location or ""), "price_range": price_range}

    def producer():
        if settings.USE_MOCK_AMAP:
            return mock.mock_search_hotel(city, location, price_range)
        data = _get(
            "/place/text",
            {"keywords": "酒店", "city": city, "offset": 25, "page": 1, "extensions": "all"},
        )
        return data.get("pois", [])

    return cached_call("hotel", params, producer)


def geocode(address: str = "") -> str | None:
    """地址 -> GCJ-02 坐标字符串，用于「周边」出行半径筛选。"""
    if not address:
        return None

    def producer():
        if settings.USE_MOCK_AMAP:
            return mock.mock_geocode(address)
        data = _get("/geocode/geo", {"address": address})
        geocodes = data.get("geocodes", [])
        return geocodes[0].get("location") if geocodes else None

    return cached_call("geocode", {"address": address}, producer)
