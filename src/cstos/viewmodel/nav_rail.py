"""侧边导航栏视图模型。"""

from __future__ import annotations

from cstos.models import Module, ModuleId
from cstos.models.session import AuthSession
from cstos.service import AuthService, WorkspaceService
from cstos.viewmodel.base import ViewModel

FALLBACK_USERNAME = "用户"
"""未登录时展示的占位用户名。"""


class NavRailViewModel(ViewModel):
    """导航栏状态：模块列表与当前登录用户。

    Args:
        workspace: 工作区业务服务。
        auth: 认证业务服务。
    """

    def __init__(self, workspace: WorkspaceService, auth: AuthService) -> None:
        super().__init__()
        self._workspace = workspace
        self._auth = auth
        self._session: AuthSession | None = auth.current_session()
        # 模块清单只在启动期写入，渲染期复用快照，避免每次导航都查库。
        self._modules: tuple[Module, ...] = workspace.list_modules()
        self._chat_unread_total = workspace.unread_total(ModuleId.CHAT)
        # 工作区写入（标未读 / 查看 / 隐藏 / 删除）后同步侧栏角标。
        workspace.subscribe(self._on_workspace_changed)

    @property
    def chat_unread_total(self) -> int:
        """聊天模块的未读消息总数；0 表示不显示角标。"""
        return self._chat_unread_total

    @property
    def modules(self) -> tuple[Module, ...]:
        """全部功能模块（启动期快照）。"""
        return self._modules

    @property
    def session(self) -> AuthSession | None:
        """当前登录会话；未登录为 ``None``。"""
        return self._session

    @property
    def display_name(self) -> str:
        """用于展示的用户名。"""
        return self._session.username if self._session else FALLBACK_USERNAME

    def refresh(self) -> None:
        """重新读取登录态与聊天未读总数；有变化才通知视图。"""
        session = self._auth.current_session()
        session_changed = session != self._session
        if session_changed:
            self._session = session

        total = self._workspace.unread_total(ModuleId.CHAT)
        total_changed = total != self._chat_unread_total
        if total_changed:
            self._chat_unread_total = total

        if session_changed or total_changed:
            self.notify()

    def _on_workspace_changed(self) -> None:
        """工作区条目变更后重算角标（由服务通知触发）。"""
        self.refresh()

    @staticmethod
    def is_module_active(module_id: str, location: str) -> bool:
        """判断模块是否为当前激活项。

        Args:
            module_id: 模块 ID。
            location: 当前路由位置。

        Returns:
            路由以该模块为前缀时返回 ``True``。
        """
        return location.startswith(f"/{module_id}")
