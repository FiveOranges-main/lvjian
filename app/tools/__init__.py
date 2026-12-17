"""工具层统一入口：注册四类工具并对外暴露调用接口。"""
from app.tools.amap import geocode, route, search_hotel, search_poi, weather
from app.tools.base import ToolResult, ToolRegistry, registry, tool

# 注册工具（模型通过函数名调用）
registry.register("search_poi", search_poi)
registry.register("route", route)
registry.register("weather", weather)
registry.register("search_hotel", search_hotel)
registry.register("geocode", geocode)  # 内部使用：把「周边」解析为坐标

__all__ = [
    "search_poi", "route", "weather", "search_hotel", "geocode",
    "registry", "ToolRegistry", "ToolResult", "tool",
]
