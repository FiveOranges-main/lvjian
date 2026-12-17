"""全局配置管理：优先读取环境变量，其次读取 .env 文件，最后用默认值。"""
from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _load_dotenv() -> None:
    """轻量 .env 读取，避免额外依赖 python-dotenv。"""
    env_file = BASE_DIR / ".env"
    if not env_file.exists():
        return
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip())


_load_dotenv()


def _env_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.lower() in {"1", "true", "yes", "on"}


class Settings:
    """系统配置，所有可变量集中在这里。"""

    # 大模型
    USE_MOCK_LLM: bool = _env_bool("USE_MOCK_LLM", True)
    LLM_API_KEY: str = os.getenv("LLM_API_KEY", "")
    LLM_BASE_URL: str = os.getenv("LLM_BASE_URL", "https://api.openai.com/v1")
    LLM_MODEL: str = os.getenv("LLM_MODEL", "gpt-4o-mini")

    # 地图 / 天气
    USE_MOCK_AMAP: bool = _env_bool("USE_MOCK_AMAP", True)
    AMAP_KEY: str = os.getenv("AMAP_KEY", "")
    AMAP_JS_KEY: str = os.getenv("AMAP_JS_KEY", "")  # 浏览器端地图 Key，与服务端 Key 分开

    # 数据库
    DATABASE_URL: str = os.getenv("DATABASE_URL", "sqlite:///./travel_agent.db")

    # 登录态签名密钥与有效期（秒）；生产环境请通过环境变量覆盖
    AUTH_SECRET: str = os.getenv("AUTH_SECRET", "lvjian-local-dev-secret-change-me")
    AUTH_MAX_AGE: int = 30 * 24 * 3600

    # 编排参数
    MAX_TOOL_ROUNDS = 6          # 模型—工具往返上限（开题报告：3~6 轮）
    MAX_REARRANGE_ROUNDS = 3     # 校验失败后重排上限
    RECENT_DIALOG_TURNS = 8      # 上下文携带的最近对话轮数

    # 缓存有效期（秒）
    CACHE_TTL = {
        "poi": 7 * 24 * 3600,
        "route": 30 * 24 * 3600,
        "weather": 6 * 3600,
        "hotel": 7 * 24 * 3600,
        "geocode": 7 * 24 * 3600,
    }


settings = Settings()
