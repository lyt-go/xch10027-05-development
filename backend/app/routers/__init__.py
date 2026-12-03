"""业务路由汇总：所有模块共用一套资源路由，由领域服务完成分派。

交接补件路由含 /api/handover 等固定前缀，必须排在通用资源路由之前注册，
否则 /api/handover/voyages 这类三段路径会被 /api/{module}/{entry_id} 抢先匹配。
"""
from __future__ import annotations

from app.routers import handover, resource, analysis, stats

ROUTERS = [handover, resource, analysis, stats]
