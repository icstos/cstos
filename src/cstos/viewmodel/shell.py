"""应用外壳视图模型：登录态守卫与默认会话路由。"""

from __future__ import annotations

from cstos.models import LOGIN_ROUTE, ModuleId, WorkspaceRoute
from cstos.service import AuthService, WorkspaceService
from cstos.viewmodel.base import RouteTarget, ViewModel


class ShellViewModel(ViewModel):
    """外壳状态：只保留登录守卫与默认路由解析。

    Args:
        workspace: 工作区业务服务。
        auth: 认证业务服务。
    """

    def __init__(self, workspace: WorkspaceService, auth: AuthService) -> None:
        super().__init__()
        self._workspace = workspace
        self._auth = auth

    @property
    def is_authenticated(self) -> bool:
        """用户是否已登录。"""
        return self._auth.current_session() is not None

    def guard_route(self) -> RouteTarget:
        """未登录时返回登录路由，已登录时返回 ``None``。"""
        return LOGIN_ROUTE if not self.is_authenticated else None

    def default_route(self) -> str:
        """默认会话路由。"""
        return WorkspaceRoute.for_item(
            ModuleId.CHAT, self._workspace.default_item_id(ModuleId.CHAT)
        )
