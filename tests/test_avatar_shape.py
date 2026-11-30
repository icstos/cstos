"""头像形状契约：微信式圆角方形，且各尺寸等比一致。

头像分散在聊天列表、通讯录、邮箱列表、详情、搜索结果与侧栏本人头像，
但都从同一个 :func:`cstos.view.widgets.avatar.avatar` 构建。这里把"不再是
圆形、圆角按边长等比"固化成可回归断言，避免某一处悄悄回退成圆形。
"""

from __future__ import annotations

import pytest

from cstos.view.design import (
    AVATAR_CORNER_RATIO,
    AVATAR_DETAIL,
    AVATAR_LIST,
    AVATAR_RESULT,
    RAIL_AVATAR,
    avatar_radius,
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
    import ui

    from cstos.view.widgets.avatar import avatar

    for size in (AVATAR_LIST, AVATAR_DETAIL, AVATAR_RESULT, RAIL_AVATAR):
        control = avatar("张", "#3b7cff", size)
        assert isinstance(control, ui.Container)
        assert control.width == size and control.height == size
        assert control.border_radius == avatar_radius(size)
