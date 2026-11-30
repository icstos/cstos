"""圆角方形文字头像（微信式）。

纯展示控件：不读取任何状态，全部输入经由参数传入。
圆角按边长等比缩放，列表 / 详情 / 搜索 / 侧栏各处观感一致。
"""

from __future__ import annotations

import ui

from cstos.view.design import AVATAR_LIST, avatar_radius, readable_on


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


__all__ = ["avatar"]
