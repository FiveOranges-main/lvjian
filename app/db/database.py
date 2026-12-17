"""数据库配置与会话管理。默认 SQLite，可通过 DATABASE_URL 切换 MySQL。"""
from __future__ import annotations

from collections.abc import Generator

from sqlalchemy import create_engine
from sqlalchemy.orm import declarative_base, sessionmaker

from app.config import settings

_is_sqlite = settings.DATABASE_URL.startswith("sqlite")
engine = create_engine(
    settings.DATABASE_URL,
    connect_args={"check_same_thread": False} if _is_sqlite else {},
    echo=False,
)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
Base = declarative_base()

# create_all 不会为已存在的表补列，这里做轻量迁移
_ADDED_COLUMNS = {
    "session": {
        "title": "VARCHAR(128) DEFAULT ''",
        "pinned": "BOOLEAN DEFAULT 0",
        "updated_at": "VARCHAR(32) DEFAULT ''",
    },
    "demand": {
        "origin": "VARCHAR(64)",
        "radius_km": "FLOAT",
    },
    "poi_cache": {
        "extra_hours_json": "TEXT DEFAULT '[]'",
        "business_status": "VARCHAR(32) DEFAULT ''",
        "price_mode": "VARCHAR(16) DEFAULT 'per_person'",
    },
}


def _ensure_columns() -> None:
    """为已有 SQLite 库补齐新增列。"""
    with engine.begin() as conn:
        for table, columns in _ADDED_COLUMNS.items():
            existing = {row[1] for row in conn.exec_driver_sql(f"PRAGMA table_info({table})")}
            for name, ddl in columns.items():
                if name not in existing:
                    conn.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")


def init_db() -> None:
    """建表。导入 schemas 以确保所有模型已注册到元数据。"""
    from app.db import schemas  # noqa: F401

    Base.metadata.create_all(bind=engine)
    if _is_sqlite:
        _ensure_columns()


def get_db() -> Generator:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
