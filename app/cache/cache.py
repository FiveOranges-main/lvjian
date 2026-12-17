"""参数哈希键 + TTL 缓存。有效期按数据类型区分（POI 7 天 / 路径 30 天 / 天气 6 小时）。"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from pathlib import Path
from typing import Any

from app.config import BASE_DIR, settings


class TTLCache:
    """线程安全、可落盘的缓存。"""

    def __init__(self, store_path: Path | None = None) -> None:
        self._store: dict[str, tuple[Any, float]] = {}
        self._lock = threading.RLock()
        self._store_path = store_path
        if self._store_path is not None:
            self._load()

    def _load(self) -> None:
        """启动时载入尚未过期的缓存项。"""
        assert self._store_path is not None
        try:
            raw = json.loads(self._store_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, TypeError):
            return
        now = time.time()
        for key, entry in raw.items():
            if (
                isinstance(entry, list)
                and len(entry) == 2
                and isinstance(entry[1], (int, float))
                and entry[1] > now
            ):
                self._store[key] = (entry[0], entry[1])

    def _persist(self) -> None:
        """调用方须持有锁；临时文件 + 原子替换避免写坏缓存。"""
        if self._store_path is None:
            return
        self._store_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._store_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._store, ensure_ascii=False, default=str), encoding="utf-8")
        os.replace(tmp, self._store_path)

    @staticmethod
    def make_key(prefix: str, params: dict) -> str:
        raw = json.dumps(params, sort_keys=True, ensure_ascii=False, default=str)
        digest = hashlib.md5(raw.encode("utf-8")).hexdigest()
        return f"{prefix}:{digest}"

    def get(self, key: str) -> Any | None:
        with self._lock:
            entry = self._store.get(key)
            if entry is None:
                return None
            value, expire_at = entry
            if time.time() > expire_at:
                del self._store[key]
                self._persist()
                return None
            return value

    def set(self, key: str, value: Any, ttl: int) -> None:
        with self._lock:
            self._store[key] = (value, time.time() + ttl)
            self._persist()

    def clear(self) -> None:
        with self._lock:
            self._store.clear()
            self._persist()

    def __len__(self) -> int:
        with self._lock:
            return len(self._store)


cache = TTLCache(BASE_DIR / "data" / "cache.json")


def cached_call(prefix: str, params: dict, producer, ttl: int | None = None):
    """带缓存地执行 producer；命中则直接返回，不命中则调用并写入缓存。"""
    key = TTLCache.make_key(prefix, params)
    hit = cache.get(key)
    if hit is not None:
        return hit
    value = producer()
    cache.set(key, value, ttl if ttl is not None else settings.CACHE_TTL.get(prefix, 3600))
    return value
