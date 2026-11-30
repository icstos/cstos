"""圆角方形文字头像（微信式）与未读数字角标。

纯展示控件：不读取任何状态，全部输入经由参数传入。
圆角按边长等比缩放，列表 / 详情 / 搜索 / 侧栏各处观感一致；
未读角标压在头像右上角，探出的部分靠 ``Stack`` 的 ``clip_behavior`` 保留。
"""

from __future__ import annotations

import ui

from cstos.view.design import (
    AVATAR_LIST,
    UNREAD_BADGE_FONT,
    UNREAD_BADGE_OFFSET,
    UNREAD_BADGE_SIZE,
    Palette,
    avatar_radius,
    readable_on,
    unread_badge_text,
)


def avatar(name: str, color: str, size: int = AVATAR_LIST) -> ui.Container:
    """构建圆角方形文字头像。

    Args:
        name: 名称，取首字作为头像文字。
        color: 头像底色。
        size: 头像边长。

    Returns:
        圆角方形头像容器；圆角半径由 :func:`avatar_radius` 统一决定。
    """
    initial = name[:1] if name else "?"
    return ui.Container(
        width=size,
        height=size,
        border_radius=avatar_radius(size),
        bgcolor=color,
        alignment=ui.Alignment.CENTER,
        content=ui.Text(
            initial,
            size=round(size * 0.42),
            weight=ui.FontWeight.W_600,
            color=readable_on(color),
        ),
    )


def badge_overlay(
    content: ui.Control,
    count: int,
    palette: Palette,
    size: int,
) -> ui.Control:
    """把微信式未读数字角标压在任意方形控件右上角。

    头像、导航图标共用同一套角标几何与配色，避免两处各画一个红点。

    Args:
        content: 底层控件，宽高由 ``size`` 指定。
        count: 未读条数；小于等于 0 时原样返回 ``content``。
        palette: 当前色板，决定角标红底与白字。
        size: 底层控件的边长。

    Returns:
        无未读时为原控件；有未读时为控件 + 角标的层叠容器。
    """
    text = unread_badge_text(count)
    if not text:
        return content

    badge = ui.Container(
        right=UNREAD_BADGE_OFFSET,
        top=UNREAD_BADGE_OFFSET,
        width=UNREAD_BADGE_SIZE,
        height=UNREAD_BADGE_SIZE,
        border_radius=UNREAD_BADGE_SIZE / 2,
        bgcolor=palette.unread,
        alignment=ui.Alignment.CENTER,
        content=ui.Text(
            text,
            size=UNREAD_BADGE_FONT,
            weight=ui.FontWeight.W_700,
            color=palette.on_unread,
            text_align=ui.TextAlign.CENTER,
        ),
    )
    return ui.Stack(
        width=size,
        height=size,
        alignment=ui.Alignment.CENTER,
        clip_behavior=ui.ClipBehavior.NONE,
        controls=[content, badge],
    )


def avatar_with_unread(
    name: str,
    color: str,
    count: int,
    palette: Palette,
    size: int = AVATAR_LIST,
) -> ui.Control:
    """在头像右上角叠加微信式未读数字角标。

    Args:
        name: 名称，取首字作为头像文字。
        color: 头像底色。
        count: 未读条数；小于等于 0 时不画角标，直接返回普通头像。
        palette: 当前色板。
        size: 头像边长。

    Returns:
        无未读时为普通头像容器；有未读时为头像 + 角标的层叠容器。
    """
    return badge_overlay(avatar(name, color, size), count, palette, size)


__all__ = ["avatar", "avatar_with_unread", "badge_overlay"]
