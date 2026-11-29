"""自定义标题栏（无边框窗口）。

包含应用 LOGO 与窗口控制按钮。窗口的最小化 / 最大化 / 关闭
属于操作系统交互，统一由 :mod:`view.window` 处理；本模块只负责排布。
"""

from __future__ import annotations

import ui

from cstos.view.design import LOGO_SIZE, Palette
from cstos.view.hooks import use_theme
from cstos.view.icons import app_logo_src
from cstos.view.window import use_window, window_controls


@ui.component
def TitleBar() -> ui.Row:
    """标题栏：左侧 LOGO + 中间拖动区 + 右侧窗口按钮。

    LOGO 固定在与侧栏等宽的左列（自身也是拖动区），绝不进入可展开的拖动区，
    因此不会被居中；中间拖动区占据剩余宽度；除右侧按钮外，整个顶部支持
    拖动与双击最大化 / 还原；窗口控制按钮固定在最右。

    Returns:
        标题栏行。
    """
    theme = use_theme()
    palette = Palette.of(theme.colors)
    window = use_window()
    height = theme.layout.title_bar_h

    def toggle_maximize(_: object) -> None:
        """显式处理双击：不依赖 WindowDragArea 的内置双击实现。"""
        window.toggle_maximize()

    fallback = ui.Icon(ui.Icons.APPS, size=LOGO_SIZE, color=palette.accent)
    logo_src = app_logo_src()
    logo = (
        ui.Image(
            src=logo_src,
            width=LOGO_SIZE,
            height=LOGO_SIZE,
            fit=ui.BoxFit.CONTAIN,
            error_content=fallback,
        )
        if logo_src is not None
        else fallback
    )

    return ui.Row(
        [
            ui.WindowDragArea(
                width=theme.layout.nav_width,
                height=height,
                maximizable=False,
                content=ui.GestureDetector(
                    on_double_tap=toggle_maximize,
                    content=ui.Container(
                        width=theme.layout.nav_width,
                        height=height,
                        bgcolor=palette.bar,
                        alignment=ui.Alignment.CENTER,
                        content=logo,
                    ),
                ),
            ),
            ui.WindowDragArea(
                expand=True,
                maximizable=False,
                content=ui.GestureDetector(
                    on_double_tap=toggle_maximize,
                    content=ui.Container(
                        expand=True, height=height, bgcolor=palette.bar
                    ),
                ),
            ),
            ui.Container(
                height=height,
                bgcolor=palette.bar,
                content=window_controls(
                    palette=palette, actions=window, height=height
                ),
            ),
        ],
        height=height,
        spacing=0,
        vertical_alignment=ui.CrossAxisAlignment.CENTER,
    )


__all__ = ["TitleBar"]
