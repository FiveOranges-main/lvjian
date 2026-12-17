"""通用工具：地理距离与时间格式换算，供工具层、时刻推演与校验层共用。"""
from __future__ import annotations

import math
from datetime import datetime, timedelta


def haversine_km(a: tuple[float, float], b: tuple[float, float]) -> float:
    """计算两个 (经度, 纬度) 坐标间的球面距离（公里）。"""
    lng1, lat1 = map(math.radians, a)
    lng2, lat2 = map(math.radians, b)
    dlng, dlat = lng2 - lng1, lat2 - lat1
    h = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlng / 2) ** 2
    return 2 * 6371.0 * math.asin(math.sqrt(h))


def to_minutes(hhmm: str) -> int:
    """'HH:MM' -> 自 00:00 起的分钟数。"""
    hour, minute = hhmm.split(":")
    return int(hour) * 60 + int(minute)


def to_hhmm(minutes: int) -> str:
    """分钟数 -> 'HH:MM'（自动处理跨天取模）。"""
    minutes = int(minutes) % (24 * 60)
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def parse_date(s: str) -> datetime:
    return datetime.strptime(s, "%Y-%m-%d")
