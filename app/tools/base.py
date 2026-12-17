"""工具注册中心：统一参数与返回结构，接口异常时返回空结果而非抛异常（降级不中断）。"""
from __future__ import annotations

from typing import Any, Callable

from pydantic import BaseModel


class ToolResult(BaseModel):
    ok: bool
    data: Any
    error: str = ""


class ToolRegistry:
    """保存工具名到执行函数的映射。"""

    def __init__(self) -> None:
        self._tools: dict[str, Callable[..., Any]] = {}

    def register(self, name: str, func: Callable[..., Any]) -> None:
        self._tools[name] = func

    def execute(self, name: str, args: dict | None = None) -> ToolResult:
        func = self._tools.get(name)
        if func is None:
            return ToolResult(ok=False, data=None, error=f"未注册的工具: {name}")
        try:
            return ToolResult(ok=True, data=func(**(args or {})))
        except Exception as exc:  # 单点失败不中断整轮生成
            return ToolResult(ok=False, data=None, error=f"{name} 调用失败: {exc}")

    def names(self) -> list[str]:
        return list(self._tools)


def tool(name: str):
    """装饰器：把函数注册为工具。"""
    def decorator(func: Callable[..., Any]):
        registry.register(name, func)
        return func
    return decorator


registry = ToolRegistry()
