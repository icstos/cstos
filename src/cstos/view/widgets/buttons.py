"""按钮工厂：统一主按钮 / 次按钮 / 文字按钮的观感。

强调色底上的前景色按对比度自动选择，用户把主色改成浅色也不会出现
「白字压浅底」读不出来的情况。样式项（底色、叠层、描边、圆角）全部
显式给出，不依赖底层的预设色板。禁用态走色板里的边框 / 次要文字，
与可用态有明显区分。
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import ui

from cstos.view.design import (
    FONT_BODY,
    FONT_SMALL,
    LG,
    MD,
    RADIUS_MD,
    RADIUS_SM,
    Palette,
    readable_on,
)


def primary_button(
    palette: Palette,
    label: str,
    on_click: Callable[[], Any],
    *,
    width: int | None = None,
    height: int = 38,
    danger: bool = False,
    disabled: bool = False,
) -> ui.Control:
    """实心主按钮。

    Args:
        palette: 当前色板。
        label: 按钮文字。
        on_click: 点击回调（无参；可以是同步函数或 ``async`` 函数，
            ``async`` 返回的协程会被 Flet 等待执行）。
        width: 固定宽度。
        height: 固定高度。
        danger: 是否使用危险色（退出登录、删除）。
        disabled: 是否禁用；禁用时以边框色打底、次要文字着色，不响应点击。

    Returns:
        配置好的按钮。cs-ui 1.2.2 起 ``ui.Button`` 返回随主题重绘的
        ``ft.Control``（themed 节点），不再是具体的 ``ft.Button`` 类型。
    """
    background = palette.danger if danger else palette.accent
    foreground = readable_on(background)
    if disabled:
        background = palette.border
        foreground = palette.muted
    return ui.Button(
        content=ui.Text(
            label,
            size=FONT_BODY,
            weight=ui.FontWeight.W_600,
            color=foreground,
            no_wrap=True,
        ),
        width=width,
        height=height,
        disabled=disabled,
        style=ui.ButtonStyle(
            bgcolor=background,
            color=foreground,
            overlay_color=ui.Colors.with_opacity(0.14, foreground),
            side=ui.BorderSide(1, background),
            elevation=0,
            padding=ui.Padding.symmetric(horizontal=LG),
            shape=ui.RoundedRectangleBorder(radius=RADIUS_MD),
            alignment=ui.Alignment.CENTER,
        ),
        on_click=None if disabled else (lambda _: on_click()),
    )


def secondary_button(
    palette: Palette,
    label: str,
    on_click: Callable[[], Any],
    *,
    icon: ui.IconData | None = None,
    height: int = 36,
    disabled: bool = False,
) -> ui.Control:
    """描边次按钮：用于「选择文件 / 选择目录」这类辅助动作。

    Args:
        palette: 当前色板。
        label: 按钮文字。
        on_click: 点击回调（无参；同步或 ``async`` 函数皆可）。
        icon: 可选的前置图标。
        height: 固定高度。
        disabled: 是否禁用。

    Returns:
        配置好的按钮。
    """
    foreground = palette.muted if disabled else palette.text
    style = ui.ButtonStyle(
        bgcolor=palette.surface,
        color=foreground,
        overlay_color=ui.overlay(0.05),
        side=ui.BorderSide(1, palette.border),
        elevation=0,
        padding=ui.Padding.symmetric(horizontal=MD),
        shape=ui.RoundedRectangleBorder(radius=RADIUS_MD),
        alignment=ui.Alignment.CENTER,
    )
    return ui.Button(
        content=ui.Text(label, size=FONT_SMALL, color=foreground, no_wrap=True),
        icon=ui.Icon(icon, size=16, color=foreground) if icon is not None else None,
        height=height,
        disabled=disabled,
        style=style,
        on_click=None if disabled else (lambda _: on_click()),
    )


def text_button(
    palette: Palette,
    label: str,
    on_click: Callable[[], Any],
    *,
    height: int = 32,
    color: str | None = None,
) -> ui.TextButton:
    """无底色的文字按钮（次要操作）。

    Args:
        palette: 当前色板。
        label: 按钮文字。
        on_click: 点击回调（无参；同步或 ``async`` 函数皆可）。
        height: 固定高度。
        color: 文字颜色，默认取次要文字色。

    Returns:
        配置好的文字按钮。
    """
    foreground = color or palette.muted
    return ui.TextButton(
        content=ui.Text(label, size=FONT_SMALL, color=foreground, no_wrap=True),
        height=height,
        style=ui.ButtonStyle(
            color=foreground,
            overlay_color=ui.overlay(0.06),
            padding=ui.Padding.symmetric(horizontal=MD),
            shape=ui.RoundedRectangleBorder(radius=RADIUS_SM),
        ),
        on_click=lambda _: on_click(),
    )


__all__ = ["primary_button", "secondary_button", "text_button"]