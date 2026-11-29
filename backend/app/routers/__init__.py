"""业务路由汇总：业务引擎与 v2 坐标接口先于资源路由注册，避免动态路径冲突。"""
from __future__ import annotations

from app.routers import business, point_v2, resource

ROUTERS = [business, point_v2, resource]
