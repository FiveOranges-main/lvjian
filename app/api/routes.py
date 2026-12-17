"""REST API：需求抽取、方案生成、查询、自然语言调整与历史记录。"""
from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy.orm import Session

from app.config import settings
from app.core import auth as auth_utils
from app.core import orchestrator
from app.db import (
    DayPlanRecord,
    DemandRecord,
    FavoriteRecord,
    ItineraryItemRecord,
    PlanRecord,
    POICacheRecord,
    SessionRecord,
    UserRecord,
    get_db,
)
from app.models import Demand, DemandDraft, DayPlan, ItineraryItem, ItineraryPlan, POI
from app.models.demand import Pace, Transport
from app.models.poi import Category
from app.utils import parse_date

router = APIRouter(prefix="/api")


class TextRequest(BaseModel):
    text: str
    session_id: str | None = None


class PlanRequest(BaseModel):
    demand: Demand
    session_id: str | None = None


class AdjustRequest(BaseModel):
    instruction: str


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


# ---------- 账号与会话归属 ----------

DEFAULT_PREFS = {
    "people": 1,
    "budget": None,
    "pace": "moderate",
    "transport": "transit",
    "interests": [],
}

USERNAME_RE = re.compile(r"^[A-Za-z0-9_\u4e00-\u9fa5]{2,24}$")


class UserPrefs(BaseModel):
    people: int = Field(default=1, ge=1, le=20)
    budget: float | None = Field(default=None, gt=0)
    pace: Pace = "moderate"
    transport: Transport = "transit"
    interests: list[str] = Field(default_factory=list)


def _guest_key(request: Request) -> str | None:
    value = (request.headers.get("X-Guest-Key") or "").strip()
    return value[:48] if value else None


def _user_from_request(request: Request, db: Session) -> UserRecord | None:
    token = request.cookies.get(auth_utils.COOKIE_NAME)
    uid = auth_utils.parse_token(token)
    if not uid:
        return None
    return db.query(UserRecord).filter_by(id=uid).first()


def _require_user(request: Request, db: Session) -> UserRecord:
    user = _user_from_request(request, db)
    if user is None:
        raise HTTPException(status_code=401, detail="请先登录")
    return user


def _set_login_cookie(response: Response, user_id: str) -> None:
    response.set_cookie(
        key=auth_utils.COOKIE_NAME,
        value=auth_utils.create_token(user_id),
        max_age=settings.AUTH_MAX_AGE,
        httponly=True,
        samesite="lax",
        path="/",
    )


def _user_payload(user: UserRecord) -> dict:
    try:
        prefs = json.loads(user.prefs_json or "{}")
    except json.JSONDecodeError:
        prefs = {}
    merged_prefs = {**DEFAULT_PREFS, **prefs}
    return {
        "id": user.id,
        "username": user.username,
        "nickname": user.nickname or user.username,
        "avatar_char": user.avatar_char or "旅",
        "home_city": user.home_city or "",
        "prefs": merged_prefs,
        "created_at": user.created_at,
    }


def _owner_id(user: UserRecord | None, guest_key: str | None) -> str:
    if user is not None:
        return str(user.id)
    if guest_key:
        return f"guest:{guest_key}"
    return "default"


def _claim_guest_sessions(
    db: Session,
    user: UserRecord,
    guest_key: str | None,
    session_id: str | None = None,
) -> int:
    """把当前浏览器（以及可选的指定会话）的游客旧笺并入账号。"""
    claimed = 0
    if guest_key:
        claimed += (
            db.query(SessionRecord)
            .filter(SessionRecord.user_id == f"guest:{guest_key}")
            .update({SessionRecord.user_id: user.id}, synchronize_session=False)
        )
    if session_id:
        record = db.query(SessionRecord).filter_by(id=session_id).first()
        if record is not None and record.user_id != user.id and (
            record.user_id in ("", "default")
            or (guest_key and record.user_id == f"guest:{guest_key}")
        ):
            record.user_id = user.id
            claimed += 1
    if claimed:
        db.commit()
    return claimed


def _can_access_session(
    session: SessionRecord,
    user: UserRecord | None,
    guest_key: str | None,
) -> bool:
    owner = session.user_id or "default"
    if user is not None:
        if owner == user.id:
            return True
        if guest_key and owner == f"guest:{guest_key}":
            return True
        return owner == "default"  # 兼容旧版游客会话
    if guest_key:
        return owner in (f"guest:{guest_key}", "default")
    return owner == "default"


def _ensure_session(
    db: Session,
    session_id: str | None,
    user: UserRecord | None = None,
    guest_key: str | None = None,
) -> str:
    sid = session_id or uuid.uuid4().hex[:12]
    if not db.query(SessionRecord).filter_by(id=sid).first():
        now = _now()
        db.add(SessionRecord(
            id=sid,
            user_id=_owner_id(user, guest_key),
            created_at=now,
            updated_at=now,
        ))
        db.commit()
    return sid


def _is_favorite(db: Session, user: UserRecord | None, plan_id: str | None) -> bool:
    if user is None or not plan_id:
        return False
    return (
        db.query(FavoriteRecord)
        .filter_by(user_id=user.id, plan_id=plan_id)
        .first()
        is not None
    )


def _pace_label(pace: str) -> str:
    return {"relaxed": "轻松", "moderate": "适中", "tight": "紧凑"}.get(pace, pace)


def _save_poi_cache(db: Session, plan: ItineraryPlan) -> None:
    for poi in plan.poi_pool.values():
        if db.query(POICacheRecord).filter_by(id=poi.id).first():
            continue
        db.add(POICacheRecord(
            id=poi.id, name=poi.name, coord_json=json.dumps(poi.coord),
            category=poi.category.value, rating=poi.rating, cost=poi.cost,
            open_hours_json=json.dumps(poi.open_hours), stay_minutes=poi.stay_minutes,
            estimated_json=json.dumps(poi.estimated, ensure_ascii=False),
            source=poi.source, source_priority=poi.source_priority, cached_at=_now(),
            extra_hours_json=json.dumps(poi.extra_hours),
            business_status=poi.business_status, price_mode=poi.price_mode,
        ))


def _save_plan(db: Session, plan: ItineraryPlan, session_id: str) -> None:
    demand = plan.demand
    demand_id = uuid.uuid4().hex[:12]
    db.add(DemandRecord(
        id=demand_id, session_id=session_id, destination=demand.destination,
        date_start=demand.dates[0], date_end=demand.dates[1], days=demand.days,
        people=demand.people, budget=demand.budget, transport=demand.transport,
        interests_json=json.dumps(demand.interests, ensure_ascii=False), pace=demand.pace,
        origin=demand.origin, radius_km=demand.radius_km,
    ))
    db.add(PlanRecord(
        id=plan.id, session_id=session_id, demand_id=demand_id,
        unresolved_json=json.dumps(plan.unresolved, ensure_ascii=False),
        booking_json=json.dumps(plan.booking_list, ensure_ascii=False),
        created_at=_now(),
    ))
    _save_poi_cache(db, plan)

    for day in plan.days:
        day_id = uuid.uuid4().hex[:12]
        db.add(DayPlanRecord(id=day_id, plan_id=plan.id, day_index=day.day_index, date=day.date))
        for item in day.items:
            if item.poi_id not in plan.poi_pool:
                continue
            db.add(ItineraryItemRecord(
                id=uuid.uuid4().hex[:12], day_plan_id=day_id, poi_id=item.poi_id,
                name=item.name, category=item.category.value,
                start_time=item.start_time, end_time=item.end_time,
                cost=item.cost, travel_in_minutes=item.travel_in_minutes,
                is_conflict=item.is_conflict,
            ))
    db.commit()


def _load_plan(db: Session, plan_id: str) -> ItineraryPlan:
    record = db.query(PlanRecord).filter_by(id=plan_id).first()
    if record is None:
        raise HTTPException(status_code=404, detail="方案不存在")

    d = db.query(DemandRecord).filter_by(id=record.demand_id).first()
    if d is None:
        raise HTTPException(status_code=404, detail="方案对应的需求不存在")

    demand = Demand(
        destination=d.destination, dates=(d.date_start, d.date_end), days=d.days,
        people=d.people, budget=d.budget, transport=d.transport,
        interests=json.loads(d.interests_json), pace=d.pace,
        origin=d.origin, radius_km=d.radius_km,
    )

    day_records = (
        db.query(DayPlanRecord)
        .filter_by(plan_id=plan_id)
        .order_by(DayPlanRecord.day_index)
        .all()
    )
    used_ids: set[str] = set()
    items_by_day: dict[str, list[ItineraryItemRecord]] = {}
    for dr in day_records:
        records = db.query(ItineraryItemRecord).filter_by(day_plan_id=dr.id).all()
        items_by_day[dr.id] = records
        used_ids.update(i.poi_id for i in records)

    # 只加载本次方案实际用到的地点，避免把全库缓存当成候选池
    pool: dict[str, POI] = {}
    for p in db.query(POICacheRecord).filter(POICacheRecord.id.in_(used_ids)).all():
        pool[p.id] = POI(
            id=p.id, name=p.name, coord=tuple(json.loads(p.coord_json)),
            category=Category(p.category), rating=p.rating, cost=p.cost,
            open_hours=tuple(json.loads(p.open_hours_json)), stay_minutes=p.stay_minutes,
            estimated=json.loads(p.estimated_json), source=p.source,
            source_priority=p.source_priority,
            extra_hours=[tuple(x) for x in json.loads(p.extra_hours_json or "[]")],
            business_status=p.business_status or "",
            price_mode=p.price_mode or "per_person",
        )

    days: list[DayPlan] = []
    for dr in day_records:
        items = [
            ItineraryItem(
                poi_id=i.poi_id, name=i.name, category=Category(i.category),
                start_time=i.start_time, end_time=i.end_time, cost=i.cost,
                travel_in_minutes=i.travel_in_minutes, is_conflict=i.is_conflict,
            )
            for i in items_by_day[dr.id]
        ]
        days.append(DayPlan(day_index=dr.day_index, date=dr.date, items=items))

    return ItineraryPlan(
        id=plan_id, demand=demand, days=days,
        unresolved=json.loads(record.unresolved_json),
        booking_list=json.loads(record.booking_json), poi_pool=pool,
    )


@router.post("/parse-demand")
def parse_demand(req: TextRequest, db: Session = Depends(get_db)):
    """第一步：抽取需求，供用户复述确认。"""
    sid = _ensure_session(db, req.session_id)
    demand = orchestrator.extract_demand(req.text)
    return {"session_id": sid, "demand": demand.model_dump()}


@router.post("/plan")
def create_plan(req: PlanRequest, db: Session = Depends(get_db)):
    """第二步：根据确认后的需求生成并持久化行程方案。"""
    sid = _ensure_session(db, req.session_id)
    plan = orchestrator.plan(req.demand)
    _save_plan(db, plan, sid)
    return plan.model_dump()


@router.post("/plan/quick")
def quick_plan(req: TextRequest, db: Session = Depends(get_db)):
    """一步到位：输入一句话直接产出方案，便于演示。"""
    sid = _ensure_session(db, req.session_id)
    demand = orchestrator.extract_demand(req.text)
    plan = orchestrator.plan(demand)
    _save_plan(db, plan, sid)
    return plan.model_dump()


@router.get("/plan/{plan_id}")
def get_plan(plan_id: str, db: Session = Depends(get_db)):
    return _load_plan(db, plan_id).model_dump()


@router.post("/plan/{plan_id}/adjust")
def adjust_plan(plan_id: str, req: AdjustRequest, db: Session = Depends(get_db)):
    """自然语言调整：把用户指令作为反馈重排，其余日期保持不变。"""
    current = _load_plan(db, plan_id)
    selections = [
        {"day_index": day.day_index, "poi_ids": [i.poi_id for i in day.items]}
        for day in current.days
    ]
    plan = orchestrator.refine(current.demand, selections, current.poi_pool, req.instruction)
    record = db.query(PlanRecord).filter_by(id=plan_id).first()
    _save_plan(db, plan, record.session_id)
    return plan.model_dump()


@router.get("/history/{session_id}")
def history(session_id: str, db: Session = Depends(get_db)):
    records = (
        db.query(PlanRecord)
        .filter_by(session_id=session_id)
        .order_by(PlanRecord.created_at.asc())
        .all()
    )
    result = []
    for r in records:
        d = db.query(DemandRecord).filter_by(id=r.demand_id).first()
        result.append({
            "id": r.id,
            "created_at": r.created_at,
            "status": r.status,
            "destination": d.destination if d else "",
            "days": d.days if d else 0,
            "budget": d.budget if d else 0,
            "date_start": d.date_start if d else "",
            "date_end": d.date_end if d else "",
        })
    return result


class DialogReplyRequest(BaseModel):
    session_id: str
    text: str


class DialogConfirmRequest(BaseModel):
    session_id: str
    draft: DemandDraft | None = None


def _dialog_state(db: Session, sid: str) -> dict:
    record = db.query(SessionRecord).filter_by(id=sid).first()
    if record is None:
        return {"draft": None, "turns": []}
    try:
        data = json.loads(record.dialog_json or "{}")
    except json.JSONDecodeError:
        return {"draft": None, "turns": []}
    return data if isinstance(data, dict) else {"draft": None, "turns": []}


def _save_dialog_state(db: Session, sid: str, draft: DemandDraft, turns: list[dict]) -> None:
    record = db.query(SessionRecord).filter_by(id=sid).first()
    if record is None:
        return
    record.dialog_json = json.dumps(
        {"draft": draft.model_dump(), "turns": turns}, ensure_ascii=False
    )
    db.commit()


def _dialog_response(sid: str, draft: DemandDraft, turns: list[dict]) -> dict:
    return {
        "session_id": sid,
        "draft": draft.model_dump(),
        "questions": draft.questions,
        "missing": draft.missing,
        "ready": draft.is_ready,
        "confirm_text": draft.to_demand().summary() if draft.is_ready else "",
        "turns": turns,
    }


@router.post("/dialog/start")
def dialog_start(req: TextRequest, db: Session = Depends(get_db)):
    """多轮对话第一步：抽取草稿，若关键字段缺失则返回追问问题。"""
    sid = _ensure_session(db, req.session_id)
    draft = orchestrator.extract_draft(req.text)
    turns = [{"role": "user", "content": req.text}]
    _save_dialog_state(db, sid, draft, turns)
    return _dialog_response(sid, draft, turns)


@router.post("/dialog/reply")
def dialog_reply(req: DialogReplyRequest, db: Session = Depends(get_db)):
    """多轮对话第二步：合并回答与历史草稿，一次最多追问两个问题。"""
    state = _dialog_state(db, req.session_id)
    base = DemandDraft.model_validate(state["draft"]) if state.get("draft") else None
    turns = state.get("turns", [])
    draft = orchestrator.extract_draft(req.text, turns, base)
    turns = turns + [{"role": "user", "content": req.text}]
    turns.append({
        "role": "assistant",
        "content": "；".join(draft.questions) if draft.questions else "需求已完整，请确认",
    })
    _save_dialog_state(db, req.session_id, draft, turns)
    return _dialog_response(req.session_id, draft, turns)


@router.post("/dialog/confirm")
def dialog_confirm(req: DialogConfirmRequest, db: Session = Depends(get_db)):
    """用户确认复述后返回可计算需求，供前端调用 /api/plan 生成行程。"""
    state = _dialog_state(db, req.session_id)
    draft = req.draft or (
        DemandDraft.model_validate(state["draft"]) if state.get("draft") else None
    )
    if draft is None:
        raise HTTPException(status_code=400, detail="尚未开始对话")
    if not draft.is_ready:
        raise HTTPException(status_code=400, detail="需求尚未完整，请先回答追问")

    demand = draft.to_demand()
    turns = state.get("turns", []) + [{"role": "assistant", "content": "用户已确认需求"}]
    _save_dialog_state(db, req.session_id, draft, turns)
    return {
        "session_id": req.session_id,
        "demand": demand.model_dump(),
        "confirm_text": demand.summary(),
    }


@router.get("/config")
def public_config():
    """前端公开配置：仅返回浏览器端地图 Key，不暴露服务端密钥。"""
    return {"amap_js_key": settings.AMAP_JS_KEY, "use_mock_amap": settings.USE_MOCK_AMAP}


# ==================== 统一自然语言对话 ====================

class ChatRequest(BaseModel):
    text: str
    session_id: str | None = None


def _chat_state(db: Session, sid: str) -> dict:
    """读取对话状态，兼容旧版 dialog_json 结构。"""
    state = {"draft": None, "turns": [], "stage": "", "current_plan_id": None, "versions": []}
    record = db.query(SessionRecord).filter_by(id=sid).first()
    if record is None or not record.dialog_json:
        return state
    try:
        data = json.loads(record.dialog_json or "{}")
    except json.JSONDecodeError:
        return state
    if isinstance(data, dict):
        state["draft"] = data.get("draft")
        state["turns"] = data.get("turns") or []
        state["stage"] = data.get("stage") or ""
        state["current_plan_id"] = data.get("current_plan_id")
        state["versions"] = list(data.get("versions") or [])
    return state


def _save_chat_state(db: Session, sid: str, state: dict) -> None:
    record = db.query(SessionRecord).filter_by(id=sid).first()
    if record is None:
        return
    record.dialog_json = json.dumps(state, ensure_ascii=False)
    db.commit()


def _version_infos(db: Session, version_ids: list[str]) -> list[dict]:
    infos: list[dict] = []
    for idx, pid in enumerate(version_ids, start=1):
        record = db.query(PlanRecord).filter_by(id=pid).first()
        if record is None:
            continue
        d = db.query(DemandRecord).filter_by(id=record.demand_id).first()
        infos.append({
            "index": idx,
            "id": pid,
            "created_at": record.created_at,
            "destination": d.destination if d else "",
            "days": d.days if d else 0,
            "budget": d.budget if d else 0,
            "date_start": d.date_start if d else "",
            "date_end": d.date_end if d else "",
        })
    return infos


def _draft_from_demand(demand: Demand) -> DemandDraft:
    return DemandDraft(
        destination=demand.destination,
        dates=demand.dates,
        days=demand.days,
        people=demand.people,
        budget=demand.budget,
        transport=demand.transport,
        interests=list(demand.interests),
        pace=demand.pace,
        origin=demand.origin,
        radius_km=demand.radius_km,
    )


def _apply_demand_patch(demand: Demand, patch: dict) -> Demand:
    """把模型抽取的需求变更合并到当前需求，并通过 Pydantic 重新校验范围。"""
    merged = demand.model_dump()
    allowed = {
        "destination", "dates", "days", "people", "budget",
        "transport", "interests", "pace", "origin", "radius_km",
    }
    for key, value in patch.items():
        if key not in allowed or value is None:
            continue
        merged[key] = tuple(value) if key == "dates" else value
    if "days" in patch and "dates" not in patch:
        try:
            start = parse_date(demand.dates[0])
            end = start + timedelta(days=int(merged["days"]) - 1)
            merged["dates"] = (start.strftime("%Y-%m-%d"), end.strftime("%Y-%m-%d"))
        except (ValueError, TypeError):
            pass
    return Demand.model_validate(merged)


def _describe_patch(patch: dict) -> list[str]:
    labels: list[str] = []
    if "budget" in patch:
        labels.append(f"人均预算 ¥{float(patch['budget']):.0f}")
    if "days" in patch:
        labels.append(f"{int(patch['days'])} 天")
    if "people" in patch:
        labels.append(f"{int(patch['people'])} 人")
    if "pace" in patch:
        labels.append({"relaxed": "轻松", "moderate": "适中", "tight": "紧凑"}.get(patch["pace"], str(patch["pace"])))
    if "transport" in patch:
        labels.append({
            "walk": "步行", "bike": "骑行", "transit": "公共交通", "car": "驾车",
        }.get(patch["transport"], str(patch["transport"])))
    if "destination" in patch:
        labels.append(str(patch["destination"]))
    if "dates" in patch:
        labels.append("日期")
    return labels


@router.post("/chat")
def chat(req: ChatRequest, request: Request, db: Session = Depends(get_db)):
    """统一自然语言入口：确认、改需求、调行程、解释、回退版本都由一句话驱动。"""
    user = _user_from_request(request, db)
    guest_key = _guest_key(request)
    existing = (
        db.query(SessionRecord).filter_by(id=req.session_id).first()
        if req.session_id else None
    )
    if existing is not None:
        if not _can_access_session(existing, user, guest_key):
            raise HTTPException(status_code=404, detail="会话不存在")
        if user is not None and existing.user_id != user.id:
            existing.user_id = user.id
            db.commit()
    sid = _ensure_session(db, req.session_id, user=user, guest_key=guest_key)
    state = _chat_state(db, sid)
    text = req.text.strip()
    if not text:
        raise HTTPException(status_code=400, detail="请输入内容")

    turns = list(state.get("turns") or [])
    draft = DemandDraft.model_validate(state["draft"]) if state.get("draft") else None
    versions = list(state.get("versions") or [])
    current_plan_id = state.get("current_plan_id")
    current_plan: ItineraryPlan | None = None
    if current_plan_id:
        try:
            current_plan = _load_plan(db, current_plan_id)
        except HTTPException:
            current_plan = None
            current_plan_id = None

    if current_plan is not None:
        stage = "planned"
    elif draft is not None and draft.is_ready:
        stage = "confirming"
    else:
        stage = "collecting"
    current_version = (
        versions.index(current_plan_id) + 1 if current_plan_id in versions else 0
    )

    turns.append({"role": "user", "content": text})
    version_infos = _version_infos(db, versions)
    intent_res = orchestrator.llm.route_intent(
        text,
        stage,
        draft=draft,
        demand=current_plan.demand if current_plan else None,
        plan=current_plan,
        versions=version_infos,
        current_version=current_version,
    )
    intent = intent_res.intent
    reply = intent_res.reply
    returned_plan: ItineraryPlan | None = None
    plan_updated = False

    if current_plan is not None:
        if intent == "history":
            target = intent_res.version_index if intent_res.version_index is not None else current_version - 1
            if not (1 <= target <= len(versions)):
                reply = f"目前这趟行程共有 {len(versions)} 稿，没有找到对应的旧笺。可以说“用回第 1 稿”。"
            elif target == current_version:
                reply = f"现在就是第 {target} 稿，没有变化。想改哪里直接说就好。"
            else:
                target_plan = _load_plan(db, versions[target - 1])
                current_plan_id = versions[target - 1]
                current_version = target
                draft = _draft_from_demand(target_plan.demand)
                returned_plan = target_plan
                plan_updated = True
                reply = f"已切回第 {target} 稿（共 {len(versions)} 稿）。想继续改的话，直接说哪里不合意。"

        elif intent == "explain":
            reply = intent_res.reply or "这版行程的时间、通勤和花费都在右侧，你可以问我具体某一天或预算安排。"

        elif intent == "update_demand":
            patch = intent_res.demand_patch or {}
            if not patch:
                reply = (
                    intent_res.reply
                    or "我没听出具体要改哪个需求字段。可以说“预算改成 1200”“再加一天”或“人数改成 2 人”。"
                )
            else:
                try:
                    new_demand = _apply_demand_patch(current_plan.demand, patch)
                except (ValidationError, ValueError):
                    reply = "这个改动暂时无法生效，请检查一下范围（天数 1~15 天、人数 1~20、预算需大于 0）。"
                else:
                    new_plan = orchestrator.plan(new_demand)
                    _save_plan(db, new_plan, sid)
                    versions.append(new_plan.id)
                    current_plan_id = new_plan.id
                    current_version = len(versions)
                    draft = _draft_from_demand(new_demand)
                    returned_plan = new_plan
                    plan_updated = True
                    changes = "、".join(_describe_patch(patch)) or "需求"
                    reply = f"已按新的需求（{changes}）重排为第 {current_version} 稿：{new_demand.summary()}。"
                    if new_plan.unresolved:
                        reply += f"\n仍有待确认事项：{'；'.join(new_plan.unresolved)}"

        elif intent == "refine":
            instruction = intent_res.instruction or text
            pool = orchestrator.prepare_pool(current_plan.demand)
            if not pool:
                pool = current_plan.poi_pool
            selections = [
                {"day_index": day.day_index, "poi_ids": [item.poi_id for item in day.items]}
                for day in current_plan.days
            ]
            new_plan = orchestrator.refine(current_plan.demand, selections, pool, instruction)

            def signature(plan: ItineraryPlan):
                return [
                    (d.day_index, [(i.poi_id, i.start_time, i.end_time) for i in d.items])
                    for d in plan.days
                ]

            changed = (
                new_plan.demand != current_plan.demand
                or signature(new_plan) != signature(current_plan)
            )
            if not changed:
                from app.core.instruction import parse_instruction

                action = parse_instruction(instruction, current_plan.demand)
                if action.kind == "remove_scenic" and not orchestrator._can_remove_scenic(selections, pool):
                    reply = (
                        "每天至少保留 2 个景点，当前行程已经是最少配置，没法再减少景点了。"
                        "想更轻松一点，可以说“换个近一点的景点”或“早点回”。"
                    )
                else:
                    reply = (
                        "这版安排暂时没有变化。可以换一种说法，比如“第二天少去一个景点”"
                        "“把火锅换进来”“第二天别去雷峰塔”。"
                    )
            else:
                _save_plan(db, new_plan, sid)
                versions.append(new_plan.id)
                current_plan_id = new_plan.id
                current_version = len(versions)
                draft = _draft_from_demand(new_plan.demand)
                returned_plan = new_plan
                plan_updated = True
                reply = f"已按你的要求调整为第 {current_version} 稿。"
                if new_plan.unresolved:
                    reply += f"\n还有待确认的地方：{'；'.join(new_plan.unresolved)}"

        elif intent == "confirm":
            reply = f"第 {current_version} 稿已经排好了，直接说想改哪里就好。"
        else:
            reply = intent_res.reply or "我记下了。想改哪里、改需求或问原因，直接说一句就可以。"
        stage = "planned"

    else:
        if intent == "confirm" and draft is not None and draft.is_ready:
            demand = draft.to_demand()
            new_plan = orchestrator.plan(demand)
            _save_plan(db, new_plan, sid)
            versions = [new_plan.id]
            current_plan_id = new_plan.id
            current_version = 1
            returned_plan = new_plan
            plan_updated = True
            stage = "planned"
            reply = (
                f"已经为你排好第 1 稿：{demand.summary()}。\n"
                "右侧是这一页行记。想改哪里、或者想问为什么这样安排，直接对我说。"
            )
        else:
            draft = orchestrator.extract_draft(text, turns[:-1], draft)
            stage = "confirming" if draft.is_ready else "collecting"
            if draft.is_ready:
                draft.questions = []
                confirm_text = draft.to_demand().summary()
                reply = (
                    f"我先复述一下：{confirm_text}。\n"
                    "如果没问题，回一句“就这样排”或“可以，开始”；要改就直接说，比如“预算改成 1200”。"
                )
            else:
                questions = draft.questions or ["还想再了解一点你的出行计划，可以多说几句吗？"]
                reply = "还需要确认几件事：\n" + "\n".join(
                    f"{i + 1}. {q}" for i, q in enumerate(questions)
                )

    turns.append({"role": "assistant", "content": reply})
    _save_chat_state(db, sid, {
        "draft": draft.model_dump() if draft else None,
        "turns": turns,
        "stage": stage,
        "current_plan_id": current_plan_id,
        "versions": versions,
    })
    record = db.query(SessionRecord).filter_by(id=sid).first()
    active_plan = returned_plan if returned_plan is not None else current_plan
    if record is not None:
        record.updated_at = _now()
        if not record.title and active_plan is not None:
            dmd = active_plan.demand
            record.title = f"{dmd.destination} · {dmd.days} 天 · {_pace_label(dmd.pace)}"
        db.commit()
    active_plan_id = (
        returned_plan.id if returned_plan is not None
        else (current_plan.id if current_plan is not None else None)
    )
    return {
        "session_id": sid,
        "title": record.title if record is not None else "",
        "stage": stage,
        "reply": reply,
        "draft": draft.model_dump() if draft else None,
        "ready": bool(draft and draft.is_ready),
        "confirm_text": draft.to_demand().summary() if draft and draft.is_ready else "",
        "plan": returned_plan.model_dump() if returned_plan is not None else None,
        "plan_updated": plan_updated,
        "versions": _version_infos(db, versions),
        "current_version": current_version,
        "favorite": _is_favorite(db, user, active_plan_id),
    }


@router.get("/chat/session/{session_id}")
def chat_session(session_id: str, request: Request, db: Session = Depends(get_db)):
    """刷新或重新打开页面时恢复对话、方案与旧笺列表。"""
    record = db.query(SessionRecord).filter_by(id=session_id).first()
    user = _user_from_request(request, db)
    guest_key = _guest_key(request)
    if record is None or not _can_access_session(record, user, guest_key):
        raise HTTPException(status_code=404, detail="会话不存在")
    if user is not None and record.user_id != user.id:
        record.user_id = user.id
        db.commit()
    state = _chat_state(db, session_id)
    draft = DemandDraft.model_validate(state["draft"]) if state.get("draft") else None
    versions = list(state.get("versions") or [])
    current_plan_id = state.get("current_plan_id")
    plan: ItineraryPlan | None = None
    if current_plan_id:
        try:
            plan = _load_plan(db, current_plan_id)
        except HTTPException:
            plan = None
    current_version = (
        versions.index(current_plan_id) + 1 if current_plan_id in versions else 0
    )
    if plan is not None:
        stage = "planned"
    elif draft is not None and draft.is_ready:
        stage = "confirming"
    else:
        stage = "collecting"
    return {
        "session_id": session_id,
        "title": record.title or "",
        "stage": stage,
        "turns": state.get("turns") or [],
        "draft": draft.model_dump() if draft else None,
        "ready": bool(draft and draft.is_ready),
        "confirm_text": draft.to_demand().summary() if draft and draft.is_ready else "",
        "plan": plan.model_dump() if plan else None,
        "versions": _version_infos(db, versions),
        "current_version": current_version,
        "favorite": _is_favorite(db, user, plan.id if plan else None),
    }


@router.get("/plan/{plan_id}/geojson")
def plan_geojson(plan_id: str, db: Session = Depends(get_db)):
    """地图打点所需的精简坐标数据，避免暴露完整候选池。"""
    plan = _load_plan(db, plan_id)
    points = []
    for day in plan.days:
        for item in day.items:
            poi = plan.poi_pool.get(item.poi_id)
            if poi is None:
                continue
            points.append({
                "id": poi.id, "name": poi.name, "coord": list(poi.coord),
                "category": poi.category.value, "day_index": day.day_index,
                "start_time": item.start_time, "end_time": item.end_time,
                "travel_in_minutes": item.travel_in_minutes,
            })
    return {"points": points}


@router.get("/plan/{plan_id}/hotels")
def plan_hotels(plan_id: str, db: Session = Depends(get_db)):
    """住宿推荐：来自地点缓存的住宿候选，按人均参考价排序。"""
    plan = _load_plan(db, plan_id)
    hotels = [
        p for p in db.query(POICacheRecord).filter_by(category=Category.HOTEL.value).all()
    ]
    hotels.sort(key=lambda p: (p.cost, -(p.rating or 0)))
    return [
        {
            "id": p.id, "name": p.name, "price": p.cost, "rating": p.rating,
            "coord": list(json.loads(p.coord_json)),
            "estimated": bool(json.loads(p.estimated_json or "{}").get("cost")),
        }
        for p in hotels
    ]


# ==================== 账号与个人中心 ====================

class AuthRequest(BaseModel):
    username: str
    password: str
    nickname: str | None = None
    session_id: str | None = None


class PasswordRequest(BaseModel):
    old_password: str
    new_password: str


class ProfileUpdateRequest(BaseModel):
    nickname: str | None = None
    home_city: str | None = None
    avatar_char: str | None = None
    prefs: UserPrefs | None = None


class DeleteAccountRequest(BaseModel):
    password: str


class SessionPatchRequest(BaseModel):
    title: str | None = None
    pinned: bool | None = None


def _delete_session_rows(db: Session, session_ids: list[str]) -> None:
    if not session_ids:
        return
    plans = db.query(PlanRecord).filter(PlanRecord.session_id.in_(session_ids)).all()
    plan_ids = [p.id for p in plans]
    demand_ids = [p.demand_id for p in plans if p.demand_id]
    if plan_ids:
        day_ids = [
            d.id for d in db.query(DayPlanRecord).filter(DayPlanRecord.plan_id.in_(plan_ids)).all()
        ]
        if day_ids:
            db.query(ItineraryItemRecord).filter(
                ItineraryItemRecord.day_plan_id.in_(day_ids)
            ).delete(synchronize_session=False)
        db.query(DayPlanRecord).filter(
            DayPlanRecord.plan_id.in_(plan_ids)
        ).delete(synchronize_session=False)
        db.query(FavoriteRecord).filter(
            FavoriteRecord.plan_id.in_(plan_ids)
        ).delete(synchronize_session=False)
        db.query(PlanRecord).filter(PlanRecord.id.in_(plan_ids)).delete(synchronize_session=False)
    if demand_ids:
        db.query(DemandRecord).filter(DemandRecord.id.in_(demand_ids)).delete(
            synchronize_session=False
        )
    db.query(SessionRecord).filter(SessionRecord.id.in_(session_ids)).delete(
        synchronize_session=False
    )
    db.commit()


@router.post("/auth/register")
def register(req: AuthRequest, request: Request, response: Response, db: Session = Depends(get_db)):
    username = req.username.strip()
    if not USERNAME_RE.match(username):
        raise HTTPException(status_code=400, detail="用户名需为 2~24 位中文、字母、数字或下划线")
    if len(req.password) < 6:
        raise HTTPException(status_code=400, detail="密码至少 6 位")
    if db.query(UserRecord).filter_by(username=username).first() is not None:
        raise HTTPException(status_code=400, detail="用户名已被注册")
    nickname = (req.nickname or username).strip()[:32] or username
    now = _now()
    user = UserRecord(
        id=uuid.uuid4().hex[:12],
        username=username,
        password_hash=auth_utils.hash_password(req.password),
        nickname=nickname,
        avatar_char=nickname[:1] or "旅",
        home_city="",
        prefs_json=json.dumps(DEFAULT_PREFS, ensure_ascii=False),
        created_at=now,
        updated_at=now,
    )
    db.add(user)
    db.commit()
    claimed = _claim_guest_sessions(db, user, _guest_key(request), req.session_id)
    _set_login_cookie(response, user.id)
    return {"user": _user_payload(user), "claimed": claimed}


@router.post("/auth/login")
def login(req: AuthRequest, request: Request, response: Response, db: Session = Depends(get_db)):
    username = req.username.strip()
    user = db.query(UserRecord).filter_by(username=username).first()
    if user is None or not auth_utils.verify_password(req.password, user.password_hash):
        raise HTTPException(status_code=400, detail="用户名或密码不正确")
    claimed = _claim_guest_sessions(db, user, _guest_key(request), req.session_id)
    _set_login_cookie(response, user.id)
    return {"user": _user_payload(user), "claimed": claimed}


@router.post("/auth/logout")
def logout(response: Response):
    response.delete_cookie(auth_utils.COOKIE_NAME, path="/")
    return {"ok": True}


@router.get("/auth/me")
def auth_me(request: Request, db: Session = Depends(get_db)):
    user = _user_from_request(request, db)
    return {"user": _user_payload(user) if user else None}


@router.post("/auth/claim")
def claim_sessions(req: AuthRequest, request: Request, db: Session = Depends(get_db)):
    """登录后单独调用：把当前游客会话并入账号。"""
    user = _require_user(request, db)
    claimed = _claim_guest_sessions(db, user, _guest_key(request), req.session_id)
    return {"claimed": claimed}


@router.put("/me/profile")
def update_profile(req: ProfileUpdateRequest, request: Request, db: Session = Depends(get_db)):
    user = _require_user(request, db)
    if req.nickname is not None:
        nickname = req.nickname.strip()[:32]
        if nickname:
            user.nickname = nickname
    if req.home_city is not None:
        user.home_city = req.home_city.strip()[:32]
    if req.avatar_char is not None:
        char = req.avatar_char.strip()[:1]
        if char:
            user.avatar_char = char
    if req.prefs is not None:
        user.prefs_json = json.dumps(req.prefs.model_dump(), ensure_ascii=False)
    user.updated_at = _now()
    db.commit()
    return {"user": _user_payload(user)}


@router.post("/auth/password")
def change_password(req: PasswordRequest, request: Request, db: Session = Depends(get_db)):
    user = _require_user(request, db)
    if not auth_utils.verify_password(req.old_password, user.password_hash):
        raise HTTPException(status_code=400, detail="原密码不正确")
    if len(req.new_password) < 6:
        raise HTTPException(status_code=400, detail="新密码至少 6 位")
    user.password_hash = auth_utils.hash_password(req.new_password)
    user.updated_at = _now()
    db.commit()
    return {"ok": True}


@router.delete("/me/sessions")
def clear_my_sessions(request: Request, db: Session = Depends(get_db)):
    """清空当前账号下的全部旧笺与方案稿次。"""
    user = _require_user(request, db)
    sessions = db.query(SessionRecord).filter_by(user_id=user.id).all()
    _delete_session_rows(db, [s.id for s in sessions])
    return {"ok": True, "deleted": len(sessions)}


@router.post("/me/delete")
def delete_account(
    req: DeleteAccountRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
):
    user = _require_user(request, db)
    if not auth_utils.verify_password(req.password, user.password_hash):
        raise HTTPException(status_code=400, detail="密码不正确")
    sessions = db.query(SessionRecord).filter_by(user_id=user.id).all()
    _delete_session_rows(db, [s.id for s in sessions])
    db.query(FavoriteRecord).filter_by(user_id=user.id).delete(synchronize_session=False)
    db.delete(user)
    db.commit()
    response.delete_cookie(auth_utils.COOKIE_NAME, path="/")
    return {"ok": True}


# ==================== 历史会话（旧笺） ====================

def _session_summary(db: Session, session: SessionRecord) -> dict:
    state = _chat_state(db, session.id)
    versions = list(state.get("versions") or [])
    turns = state.get("turns") or []
    draft = state.get("draft") or {}

    plan_row = None
    if versions:
        pid = state.get("current_plan_id")
        if pid not in versions:
            pid = versions[-1]
        plan_row = db.query(PlanRecord).filter_by(id=pid).first()
    if plan_row is None:
        plan_row = (
            db.query(PlanRecord)
            .filter_by(session_id=session.id)
            .order_by(PlanRecord.created_at.desc())
            .first()
        )
    demand_row = (
        db.query(DemandRecord).filter_by(id=plan_row.demand_id).first() if plan_row else None
    )
    destination = demand_row.destination if demand_row else (draft.get("destination") or "")
    days = demand_row.days if demand_row else (draft.get("days") or 0)
    budget = demand_row.budget if demand_row else (draft.get("budget") or 0)
    date_start = demand_row.date_start if demand_row else ""
    date_end = demand_row.date_end if demand_row else ""
    title = session.title or (
        f"{destination} · {days} 天" if destination and days else (destination or "未落笔的对话")
    )
    last_message = ""
    for turn in reversed(turns):
        content = (turn.get("content") or "").strip()
        if content and turn.get("role") in ("assistant", "user"):
            last_message = content.splitlines()[0]
            break
    version_count = len(versions) if versions else (1 if plan_row else 0)
    return {
        "id": session.id,
        "title": title,
        "pinned": bool(session.pinned),
        "created_at": session.created_at,
        "updated_at": session.updated_at or session.created_at,
        "destination": destination,
        "days": days,
        "budget": budget,
        "date_start": date_start,
        "date_end": date_end,
        "versions": version_count,
        "has_plan": plan_row is not None,
        "last_message": last_message[:80],
    }


@router.get("/sessions")
def list_sessions(request: Request, q: str = "", db: Session = Depends(get_db)):
    user = _user_from_request(request, db)
    guest_key = _guest_key(request)
    if user is not None:
        records = db.query(SessionRecord).filter_by(user_id=user.id).all()
    elif guest_key:
        records = db.query(SessionRecord).filter_by(user_id=f"guest:{guest_key}").all()
    else:
        return []
    items = [_session_summary(db, record) for record in records]
    keyword = (q or "").strip().lower()
    if keyword:
        items = [
            it for it in items
            if keyword in f"{it['title']} {it['destination']} {it['last_message']}".lower()
        ]
    items.sort(key=lambda it: it["updated_at"] or it["created_at"], reverse=True)
    items.sort(key=lambda it: 0 if it["pinned"] else 1)
    return items


@router.patch("/sessions/{session_id}")
def patch_session(
    session_id: str,
    req: SessionPatchRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    user = _user_from_request(request, db)
    guest_key = _guest_key(request)
    record = db.query(SessionRecord).filter_by(id=session_id).first()
    if record is None or not _can_access_session(record, user, guest_key):
        raise HTTPException(status_code=404, detail="会话不存在")
    if user is not None and record.user_id != user.id:
        record.user_id = user.id
    if req.title is not None:
        title = req.title.strip()[:48]
        if title:
            record.title = title
    if req.pinned is not None:
        record.pinned = bool(req.pinned)
    record.updated_at = _now()
    db.commit()
    return _session_summary(db, record)


@router.delete("/sessions/{session_id}")
def delete_session(session_id: str, request: Request, db: Session = Depends(get_db)):
    user = _user_from_request(request, db)
    guest_key = _guest_key(request)
    record = db.query(SessionRecord).filter_by(id=session_id).first()
    if record is None or not _can_access_session(record, user, guest_key):
        raise HTTPException(status_code=404, detail="会话不存在")
    _delete_session_rows(db, [session_id])
    return {"ok": True}


# ==================== 收藏与足迹 ====================

@router.post("/plan/{plan_id}/favorite")
def add_favorite(plan_id: str, request: Request, db: Session = Depends(get_db)):
    user = _require_user(request, db)
    plan_record = db.query(PlanRecord).filter_by(id=plan_id).first()
    if plan_record is None:
        raise HTTPException(status_code=404, detail="方案不存在")
    session = db.query(SessionRecord).filter_by(id=plan_record.session_id).first()
    if session is None or session.user_id != user.id:
        raise HTTPException(status_code=404, detail="方案不存在")
    existing = (
        db.query(FavoriteRecord).filter_by(user_id=user.id, plan_id=plan_id).first()
    )
    if existing is None:
        db.add(FavoriteRecord(
            id=uuid.uuid4().hex[:12],
            user_id=user.id,
            plan_id=plan_id,
            created_at=_now(),
        ))
        db.commit()
    return {"favorited": True}


@router.delete("/plan/{plan_id}/favorite")
def remove_favorite(plan_id: str, request: Request, db: Session = Depends(get_db)):
    user = _require_user(request, db)
    db.query(FavoriteRecord).filter_by(user_id=user.id, plan_id=plan_id).delete(
        synchronize_session=False
    )
    db.commit()
    return {"favorited": False}


@router.get("/me/favorites")
def my_favorites(request: Request, db: Session = Depends(get_db)):
    user = _require_user(request, db)
    favs = (
        db.query(FavoriteRecord)
        .filter_by(user_id=user.id)
        .order_by(FavoriteRecord.created_at.desc())
        .all()
    )
    result = []
    for fav in favs:
        plan_row = db.query(PlanRecord).filter_by(id=fav.plan_id).first()
        if plan_row is None:
            continue
        demand_row = db.query(DemandRecord).filter_by(id=plan_row.demand_id).first()
        session = db.query(SessionRecord).filter_by(id=plan_row.session_id).first()
        versions = (_chat_state(db, plan_row.session_id).get("versions") or []) if session else []
        version_index = versions.index(plan_row.id) + 1 if plan_row.id in versions else 0
        result.append({
            "plan_id": fav.plan_id,
            "session_id": plan_row.session_id,
            "title": (session.title if session else "") or (
                f"{demand_row.destination} · {demand_row.days} 天" if demand_row else ""
            ),
            "destination": demand_row.destination if demand_row else "",
            "days": demand_row.days if demand_row else 0,
            "budget": demand_row.budget if demand_row else 0,
            "date_start": demand_row.date_start if demand_row else "",
            "date_end": demand_row.date_end if demand_row else "",
            "version": version_index,
            "created_at": plan_row.created_at,
            "favorited_at": fav.created_at,
            "pinned": bool(session.pinned) if session else False,
        })
    return result


@router.get("/me/footprint")
def my_footprint(request: Request, db: Session = Depends(get_db)):
    user = _require_user(request, db)
    sessions = db.query(SessionRecord).filter_by(user_id=user.id).all()
    if not sessions:
        return {
            "cities": [],
            "stats": {"sessions": 0, "cities": 0, "days": 0, "plans": 0},
        }
    session_ids = [s.id for s in sessions]
    plans = db.query(PlanRecord).filter(PlanRecord.session_id.in_(session_ids)).all()
    if not plans:
        return {
            "cities": [],
            "stats": {"sessions": 0, "cities": 0, "days": 0, "plans": 0},
        }
    demand_map = {}
    for demand_row in db.query(DemandRecord).filter(
        DemandRecord.id.in_([p.demand_id for p in plans if p.demand_id])
    ).all():
        demand_map[demand_row.id] = demand_row

    city_map: dict[str, dict] = {}
    for pr in plans:
        d = demand_map.get(pr.demand_id)
        if d is None:
            continue
        entry = city_map.setdefault(d.destination, {
            "destination": d.destination,
            "plans": 0,
            "sessions": set(),
            "days": 0,
            "last_at": "",
        })
        entry["plans"] += 1
        entry["sessions"].add(pr.session_id)
        if pr.created_at >= entry["last_at"]:
            entry["last_at"] = pr.created_at
            entry["days"] = d.days

    total_days = 0
    for sid in {p.session_id for p in plans}:
        latest = max((p for p in plans if p.session_id == sid), key=lambda p: p.created_at)
        d = demand_map.get(latest.demand_id)
        if d is not None:
            total_days += d.days

    cities = [
        {
            "destination": info["destination"],
            "plans": info["plans"],
            "sessions": len(info["sessions"]),
            "days": info["days"],
            "last_at": info["last_at"],
        }
        for info in city_map.values()
    ]
    cities.sort(key=lambda c: c["last_at"], reverse=True)
    return {
        "cities": cities,
        "stats": {
            "sessions": len({p.session_id for p in plans}),
            "cities": len(cities),
            "days": total_days,
            "plans": len(plans),
        },
    }
