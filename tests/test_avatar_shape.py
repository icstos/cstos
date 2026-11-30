"""头像形状契约：微信式圆角方形，且各尺寸等比一致。

头像分散在聊天列表、通讯录、邮箱列表、详情、搜索结果与侧栏本人头像，
但都从同一个 :func:`cstos.view.widgets.avatar.avatar` 构建。这里把"不再是
圆形、圆角按边长等比"固化成可回归断言，避免某一处悄悄回退成圆形。
"""

from __future__ import annotations

import pytest
import ui

from cstos.models import ColorSettings
from cstos.view.design import (
    AVATAR_CORNER_RATIO,
    AVATAR_DETAIL,
    AVATAR_LIST,
    AVATAR_RESULT,
    RAIL_AVATAR,
    UNREAD_BADGE_OFFSET,
    UNREAD_BADGE_SIZE,
    Palette,
    avatar_radius,
    unread_badge_text,
)


@pytest.mark.parametrize("size", [RAIL_AVATAR, AVATAR_RESULT, AVATAR_DETAIL, AVATAR_LIST])
def test_avatar_is_rounded_square_not_circle(size: int) -> None:
    """圆角半径约为边长五分之一，明显小于半边长（圆形的判据）。"""
    radius = avatar_radius(size)
    assert radius == size * AVATAR_CORNER_RATIO
    assert radius < size / 2


def test_radius_scales_with_size() -> None:
    """头像越大圆角越大，视觉比例保持一致。"""
    radii = [avatar_radius(size) for size in (RAIL_AVATAR, AVATAR_RESULT, AVATAR_DETAIL, AVATAR_LIST)]
    assert radii == sorted(radii)
    assert len(set(radii)) == len(radii)


def test_tiny_size_keeps_one_pixel_corner() -> None:
    """极小尺寸仍保留最小圆角，不出现尖角。"""
    assert avatar_radius(2) == 1.0


def test_avatar_control_uses_shared_radius() -> None:
    """头像控件的圆角直接取自共享函数，没有第二处魔法数字。"""
    from cstos.view.widgets.avatar import avatar

    for size in (AVATAR_LIST, AVATAR_DETAIL, AVATAR_RESULT, RAIL_AVATAR):
        control = avatar("张", "#3b7cff", size)
        assert isinstance(control, ui.Container)
        assert control.width == size and control.height == size
        assert control.border_radius == avatar_radius(size)


def test_unread_badge_text_caps_at_99() -> None:
    """角标文案：无未读为空，1~99 原样，超过按微信习惯显示 99+。"""
    assert unread_badge_text(0) == ""
    assert unread_badge_text(-3) == ""
    assert unread_badge_text(1) == "1"
    assert unread_badge_text(99) == "99"
    assert unread_badge_text(100) == "99+"
    assert unread_badge_text(1000) == "99+"


def test_avatar_with_unread_returns_plain_avatar_when_read() -> None:
    """已读条目不叠角标，仍是普通头像容器。"""
    from cstos.view.widgets.avatar import avatar_with_unread

    control = avatar_with_unread(
        "张", "#3b7cff", 0, Palette.of(ColorSettings()), AVATAR_LIST
    )
    assert isinstance(control, ui.Container)
    assert not isinstance(control, ui.Stack)


def test_badge_overlay_also_wraps_nav_icons() -> None:
    """同一套角标可叠在导航图标上，数字仍居中且红底白字。"""
    from cstos.view.widgets.avatar import badge_overlay

    palette = Palette.of(ColorSettings())
    icon = ui.Icon(ui.Icons.CHAT, size=22)
    control = badge_overlay(icon, 5, palette, 22)

    assert isinstance(control, ui.Stack)
    assert control.controls[0] is icon
    assert control.alignment == ui.Alignment.CENTER
    badge = control.controls[1]
    assert isinstance(badge.content, ui.Text)
    assert badge.content.value == "5"
    assert badge.content.text_align == ui.TextAlign.CENTER


def test_unread_badge_sits_on_avatar_top_right() -> None:
    """角标压在头像右上角：Stack 不裁剪、负偏移探出边界、红底白字。"""
    from cstos.view.widgets.avatar import avatar_with_unread

    palette = Palette.of(ColorSettings())
    control = avatar_with_unread("张", "#3b7cff", 3, palette, AVATAR_LIST)

    assert isinstance(control, ui.Stack)
    assert control.width == AVATAR_LIST and control.height == AVATAR_LIST
    assert control.clip_behavior == ui.ClipBehavior.NONE

    base, badge = control.controls
    assert isinstance(base, ui.Container) and base.bgcolor == "#3b7cff"
    assert badge.right == UNREAD_BADGE_OFFSET and badge.top == UNREAD_BADGE_OFFSET
    assert badge.width == UNREAD_BADGE_SIZE and badge.height == UNREAD_BADGE_SIZE
    assert badge.bgcolor == palette.unread
    assert badge.border is None  # 微信式角标不带白色描边
    assert isinstance(badge.content, ui.Text)
    assert badge.content.value == "3"
    assert badge.content.color == palette.on_unread
    assert badge.content.text_align == ui.TextAlign.CENTER
