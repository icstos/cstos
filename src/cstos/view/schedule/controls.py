"""跨页面复用的通用小控件。"""
from __future__ import annotations

from collections.abc import Callable

import ui

from cstos.view.schedule.design import TEXT_SECONDARY

__all__ = ["icon_action"]


def icon_action(
    icon: str,
    tooltip: str,
    on_click: Callable[[object], None],
) -> ui.Control:
    """行末图标按钮：统一尺寸与留白，避免几枚按钮大小不一。"""
    return ui.IconButton(
        icon=icon,
        icon_color=TEXT_SECONDARY,
        icon_size=ui.ICON_SIZE["md"],
        tooltip=tooltip,
        on_click=on_click,
        style=ui.ButtonStyle(padding=ui.Padding.all(6)),
    )
