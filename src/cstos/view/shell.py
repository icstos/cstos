"""应用外壳：标题栏 + 侧边导航 + 路由出口 + 全局搜索。"""

from __future__ import annotations

from collections.abc import Callable

import ui

from cstos.view.contexts import use_container
from cstos.view.hooks import use_navigate, use_view_model
from cstos.view.nav_rail import NavRail
from cstos.view.search_overlay import SearchOverlay
from cstos.view.title_bar import TitleBar

_SEARCH_KEY = "F"


@ui.component
def ShellLayout() -> ui.Control:
    """主应用骨架。

    外壳承担三件事：登录守卫、注册全局快捷键、拼装固定布局。
    业务状态一律留在视图模型里。

    Returns:
        外壳布局容器。
    """
    container = use_container()
    shell = use_view_model(container.shell)
    search = use_view_model(container.search_overlay)
    navigate = use_navigate()
    location = ui.use_route_location()

    def enforce_login() -> None:
        """未登录时跳转登录页。"""
        target = shell.guard_route()
        if target:
            navigate(target)

    ui.use_effect(enforce_login, dependencies=[location])

    def bind_shortcuts() -> Callable[[], None]:
        """注册全局快捷键，返回卸载清理函数。"""
        page = ui.context.page

        def on_keyboard(event: ui.KeyboardEvent) -> None:
            if event.ctrl and event.shift and event.key == _SEARCH_KEY:
                search.open()
            elif event.key == "Escape":
                search.close()

        page.on_keyboard_event = on_keyboard

        def cleanup() -> None:
            page.on_keyboard_event = None

        return cleanup

    ui.use_effect(bind_shortcuts, dependencies=[])

    outlet = ui.use_route_outlet()

    return ui.Column(
        [
            TitleBar(),
            ui.Row(
                [NavRail(), ui.Container(content=outlet, expand=True)],
                expand=True,
                spacing=0,
                vertical_alignment=ui.CrossAxisAlignment.STRETCH,
            ),
            SearchOverlay(),
        ],
        expand=True,
        spacing=0,
        horizontal_alignment=ui.CrossAxisAlignment.STRETCH,
    )


__all__ = ["ShellLayout"]
