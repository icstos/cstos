"""应用外壳：标题栏 + 侧边导航 + 路由出口 + 全局搜索。"""

from __future__ import annotations

from collections.abc import Callable

import ui

from cstos.view.contexts import use_container
from cstos.view.hooks import use_navigate, use_view_model
from cstos.view.nav_rail import NavRail
from cstos.view.search_overlay import SearchOverlay
from cstos.view.title_bar import TitleBar


def is_search_shortcut(event: ui.KeyboardEvent) -> bool:
    """是否触发全局搜索（Ctrl+Shift+F）。

    flet 1.2 起 ``KeyboardEvent.key`` 是 :class:`ui.KeyboardKey` 枚举成员
    （与自己的字符串值相等），键盘判断统一按枚举成员比较。
    """
    return bool(event.ctrl and event.shift and event.key == ui.KeyboardKey.F)


def is_dismiss_key(event: ui.KeyboardEvent) -> bool:
    """是否按下了关闭弹窗的 ``Esc``。"""
    return event.key == ui.KeyboardKey.ESCAPE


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
        """注册全局快捷键，返回卸载清理函数。

        与直接嵌入的子应用（日程管理）共用同一个页面回调：安装时保留已有处理器，
        卸载时只在仍由自己持有时恢复。这样无论父子组件的 effect 谁先执行，
        双方的快捷键都不会被对方抹掉。
        """
        page = ui.context.page
        previous = getattr(page, "on_keyboard_event", None)

        def on_keyboard(event: ui.KeyboardEvent) -> None:
            if is_search_shortcut(event):
                search.open()
            elif is_dismiss_key(event):
                search.close()

        def chained(event: ui.KeyboardEvent) -> None:
            try:
                on_keyboard(event)
            finally:
                if previous is not None:
                    previous(event)

        page.on_keyboard_event = chained

        def cleanup() -> None:
            if getattr(page, "on_keyboard_event", None) is chained:
                page.on_keyboard_event = previous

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


__all__ = ["ShellLayout", "is_dismiss_key", "is_search_shortcut"]
