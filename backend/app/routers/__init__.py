"""业务路由汇总：归档清册路由先于通用资源路由注册，避免动态路径抢占。"""
from __future__ import annotations

from app.routers import archive, resource

ROUTERS = [archive, resource]
