"""页面卡片类展示控件：分组卡片、步骤徽标、分隔线、标签。

纯展示：配色与文案全部由参数传入，不读任何全局状态，便于单独渲染。
"""

from __future__ import annotations

from collections.abc import Callable

import ui

from cstos.view.design import (
    FONT_CAPTION,
    FONT_SMALL,
    FONT_TITLE,
    LG,
    MD,
    RADIUS_FULL,
    RADIUS_XL,
    SM,
    XS,
    Palette,
)

_BADGE_SIZE = 26


def section_card(
    palette: Palette,
    *,
    title: str,
    controls: list[ui.Control],
    hint: str = "",
    index: int | None = None,
) -> ui.Container:
    """分组卡片：可选步骤序号 + 标题 + 说明，下方纵向排列内容。

    Args:
        palette: 当前色板。
        title: 卡片标题。
        controls: 卡片内容控件（纵向排列、交叉轴拉伸）。
        hint: 标题下的一行说明；空串不显示。
        index: 步骤序号；给出时在标题左侧画一个圆形序号徽标。

    Returns:
        卡片容器。
    """
    header: list[ui.Control] = []
    if index is not None:
        header.append(
            ui.Container(
                width=_BADGE_SIZE,
                height=_BADGE_SIZE,
                border_radius=RADIUS_FULL,
                bgcolor=palette.accent_soft,
                alignment=ui.Alignment.CENTER,
                content=ui.Text(
                    str(index),
                    size=FONT_SMALL,
                    weight=ui.FontWeight.W_700,
                    color=palette.accent,
                ),
            )
        )
    title_block: list[ui.Control] = [
        ui.Text(
            title,
            size=FONT_TITLE,
            weight=ui.FontWeight.W_600,
            color=palette.text,
        )
    ]
    if hint:
        title_block.append(ui.Text(hint, size=FONT_SMALL, color=palette.muted))
    header.append(ui.Column(title_block, spacing=XS, expand=True))
    return ui.Container(
        bgcolor=palette.surface,
        border=ui.Border.all(1, palette.border),
        border_radius=RADIUS_XL,
        padding=ui.Padding.all(LG + XS),
        content=ui.Column(
            [ui.Row(header, spacing=MD, vertical_alignment=ui.CrossAxisAlignment.CENTER), *controls],
            spacing=LG,
            horizontal_alignment=ui.CrossAxisAlignment.STRETCH,
        ),
    )


def hairline(palette: Palette) -> ui.Container:
    """1px 分隔线。

    Args:
        palette: 当前色板。

    Returns:
        高度为 1 的细线容器。
    """
    return ui.Container(height=1, bgcolor=palette.border)


def tag(
    palette: Palette,
    text: str,
    *,
    color: str | None = None,
    background: str | None = None,
) -> ui.Container:
    """圆角小标签。

    Args:
        palette: 当前色板。
        text: 标签文字。
        color: 文字色，默认取次要文字色。
        background: 底色，默认取文字色 10% 的淡底。

    Returns:
        标签容器。
    """
    foreground = color or palette.muted
    return ui.Container(
        bgcolor=background or ui.Colors.with_opacity(0.10, foreground),
        border_radius=RADIUS_FULL,
        padding=ui.Padding.symmetric(horizontal=SM, vertical=2),
        content=ui.Text(
            text,
            size=FONT_CAPTION,
            weight=ui.FontWeight.W_500,
            color=foreground,
            no_wrap=True,
        ),
    )


def filter_chip(
    palette: Palette,
    text: str,
    *,
    active: bool = False,
    on_click: Callable[[], None] | None = None,
    color: str | None = None,
    tooltip: str | None = None,
) -> ui.Container:
    """可点的筛选标签：未选中是淡底小标签，选中是强调色实底。

    Args:
        palette: 当前色板。
        text: 标签文字（通常是「名称 + 计数」）。
        active: 是否为当前筛选（实底强调色 + 反白文字）。
        on_click: 点击回调；``None`` 时不可点。
        color: 未选中时的语义色（文字与淡底同源，默认次要文字色）。
        tooltip: 悬停提示。

    Returns:
        筛选标签容器。
    """
    foreground = color or palette.muted
    if active:
        background, text_color = palette.accent, palette.on_accent
    else:
        background = ui.Colors.with_opacity(0.10, foreground)
        text_color = foreground
    clickable = on_click is not None
    return ui.Container(
        bgcolor=background,
        border_radius=RADIUS_FULL,
        padding=ui.Padding.symmetric(horizontal=SM, vertical=2),
        on_click=(lambda _: on_click()) if on_click is not None else None,
        ink=clickable,
        tooltip=tooltip,
        content=ui.Text(
            text,
            size=FONT_CAPTION,
            weight=ui.FontWeight.W_500,
            color=text_color,
            no_wrap=True,
        ),
    )


__all__ = ["filter_chip", "hairline", "section_card", "tag"]