"""FastAPI 应用入口。"""
from __future__ import annotations

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.api import router
from app.config import BASE_DIR
from app.db import init_db

app = FastAPI(
    title="基于大语言模型的旅游行程规划智能体",
    description="对话理解 → 工具调用 → 行程编排 → 规则校验 → 结果呈现",
    version="1.0.0",
)

init_db()
app.include_router(router)
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(BASE_DIR / "static" / "index.html")


@app.get("/api/health")
def health():
    return {"status": "ok"}
