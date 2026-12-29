"""领域常量。

集中存放跨层共享的固定取值，避免在各层重复书写字面量。
"""

from __future__ import annotations

COLOR_PRESETS: tuple[str, ...] = (
    "#3b7cff",  # 蓝
    "#50c878",  # 绿
    "#e6a23c",  # 橙
    "#9b59b6",  # 紫
    "#e74c3c",  # 红
    "#4a90d9",  # 天蓝
)
"""设置页「常用颜色」预设。"""

SETTINGS_ROUTE = "/settings"
"""设置页路由。"""

PROJECT_MANAGEMENT_ROUTE = "/project-management"
"""项目管理模块路由，渲染宿主内的项目管理视图。"""

SCHEDULE_ROUTE = "/schedule"
"""日程管理模块路由，渲染宿主内置的日程管理视图。"""

TOOLS_ROUTE = "/tools"
"""工具模块路由；子工具位于 ``/tools/<tool_key>``。"""

LOGIN_ROUTE = "/login"
REGISTER_ROUTE = "/register"
ROOT_ROUTE = "/"
"""认证与根路由。"""
