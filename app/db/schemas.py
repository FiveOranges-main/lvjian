"""六张数据表的 ORM 模型：会话、需求、方案、每日安排、行程项、地点缓存。"""
from __future__ import annotations

from sqlalchemy import Boolean, Column, Float, ForeignKey, Integer, String, Text

from app.db.database import Base


class UserRecord(Base):
    __tablename__ = "user"

    id = Column(String(64), primary_key=True)
    username = Column(String(64), unique=True, index=True, nullable=False)
    password_hash = Column(String(255), nullable=False)
    nickname = Column(String(64), default="")
    avatar_char = Column(String(8), default="旅")
    home_city = Column(String(64), default="")
    prefs_json = Column(Text, default="{}")
    created_at = Column(String(32), nullable=False)
    updated_at = Column(String(32), nullable=False)


class SessionRecord(Base):
    __tablename__ = "session"

    id = Column(String(64), primary_key=True, index=True)
    user_id = Column(String(64), default="default", index=True)
    title = Column(String(128), default="")
    pinned = Column(Boolean, default=False)
    created_at = Column(String(32), nullable=False)
    updated_at = Column(String(32), default="")
    status = Column(String(32), default="active")
    dialog_json = Column(Text, default="[]")


class DemandRecord(Base):
    __tablename__ = "demand"

    id = Column(String(64), primary_key=True)
    session_id = Column(String(64), ForeignKey("session.id"), index=True, nullable=False)
    destination = Column(String(64), nullable=False)
    date_start = Column(String(16), nullable=False)
    date_end = Column(String(16), nullable=False)
    days = Column(Integer, nullable=False)
    people = Column(Integer, default=1)
    budget = Column(Float, nullable=False)
    transport = Column(String(16), default="transit")
    interests_json = Column(Text, default="[]")
    pace = Column(String(16), default="moderate")
    origin = Column(String(64), nullable=True)
    radius_km = Column(Float, nullable=True)


class PlanRecord(Base):
    __tablename__ = "plan"

    id = Column(String(64), primary_key=True, index=True)
    session_id = Column(String(64), ForeignKey("session.id"), index=True, nullable=False)
    demand_id = Column(String(64), ForeignKey("demand.id"), nullable=False)
    status = Column(String(16), default="completed")
    unresolved_json = Column(Text, default="[]")
    booking_json = Column(Text, default="[]")
    created_at = Column(String(32), nullable=False)


class DayPlanRecord(Base):
    __tablename__ = "day_plan"

    id = Column(String(64), primary_key=True)
    plan_id = Column(String(64), ForeignKey("plan.id"), index=True, nullable=False)
    day_index = Column(Integer, nullable=False)
    date = Column(String(16), nullable=False)


class ItineraryItemRecord(Base):
    __tablename__ = "itinerary_item"

    id = Column(String(64), primary_key=True)
    day_plan_id = Column(String(64), ForeignKey("day_plan.id"), index=True, nullable=False)
    poi_id = Column(String(64), ForeignKey("poi_cache.id"), nullable=False)
    name = Column(String(128), nullable=False)
    category = Column(String(32), nullable=False)
    start_time = Column(String(8), nullable=False)
    end_time = Column(String(8), nullable=False)
    cost = Column(Float, default=0.0)
    travel_in_minutes = Column(Integer, default=0)
    is_conflict = Column(Boolean, default=False)


class POICacheRecord(Base):
    __tablename__ = "poi_cache"

    id = Column(String(64), primary_key=True)
    name = Column(String(128), nullable=False, index=True)
    coord_json = Column(Text, nullable=False)
    category = Column(String(32), nullable=False)
    rating = Column(Float, nullable=True)  # 评分缺失保持空缺
    cost = Column(Float, default=0.0)
    open_hours_json = Column(Text, nullable=False)
    stay_minutes = Column(Integer, default=60)
    estimated_json = Column(Text, default="{}")
    source = Column(String(32), default="mock")
    source_priority = Column(Integer, default=0)
    cached_at = Column(String(32), nullable=False)
    extra_hours_json = Column(Text, default="[]")
    business_status = Column(String(32), default="")
    price_mode = Column(String(16), default="per_person")


class FavoriteRecord(Base):
    __tablename__ = "favorite"

    id = Column(String(64), primary_key=True)
    user_id = Column(String(64), ForeignKey("user.id"), index=True, nullable=False)
    plan_id = Column(String(64), ForeignKey("plan.id"), index=True, nullable=False)
    created_at = Column(String(32), nullable=False)
