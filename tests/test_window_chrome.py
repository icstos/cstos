"""窗口外壳的几何契约：内容贴合客户区、缩放手柄避让窗口控件。

两组断言都脱离真机、可复算：

1. ``apply_window_settings`` 必须把根视图 ``page.views[0]`` 的 Flet 默认内边距
   （``Padding.all(10)``）与间距清零，并同步根视图底色——否则整窗四周会露出
   一圈 10px 空白（最小化 / 最大化 / 关闭按钮与窗口顶边之间也会有缝）；
2. ``resize_handle_specs`` 给出的每条手柄在常见窗口尺寸下都落在客户区内，
   且不与标题栏右侧的窗口按钮组（最小化 / 最大化 / 关闭）重叠。
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import cast

import pytest
from ui import ft

from cstos.models import WindowSettings
from cstos.view.design import (
    NAV_WIDTH,
    ROOT_VIEW_PADDING,
    TITLE_BAR_HEIGHT,
    WINDOW_BUTTON_WIDTH,
    WINDOW_CONTROLS_WIDTH,
    WINDOW_RESIZE_CORNER,
    WINDOW_RESIZE_EDGE,
)
from cstos.view.window import (
    ResizeHandleSpec,
    _close_window,
    apply_window_settings,
    resize_handle_specs,
)

_BG = "#f4f6f9"


def _intersects(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> bool:
    """两个 ``(x, y, w, h)`` 矩形是否有面积重叠（边贴边不算）。"""
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    return ax < bx + bw and bx < ax + aw and ay < by + bh and by < ay + ah


def test_apply_window_settings_zeros_root_view_inset() -> None:
    """根视图内边距 / 间距清零并铺上底色，窗口字段照常下发。"""
    root = ft.View()
    # Flet 默认值正是那圈 10px 空白的来源，先钉住前提
    assert root.padding == ft.Padding.all(10)
    assert root.spacing == 10

    page = SimpleNamespace(title=None, window=ft.Window(), views=[root])
    window = WindowSettings(frameless=True)

    apply_window_settings(cast(ft.Page, page), window, bgcolor=_BG)

    assert root.padding == ft.Padding.all(ROOT_VIEW_PADDING)
    assert root.spacing == 0
    assert root.bgcolor == _BG
    assert page.title == window.title
    assert page.window.width == window.width
    assert page.window.height == window.height
    assert page.window.min_width == window.min_width
    assert page.window.min_height == window.min_height
    assert page.window.bgcolor == _BG
    assert page.window.resizable is True
    assert page.window.frameless is True
    assert page.window.title_bar_hidden is True


def test_root_padding_token_is_flush() -> None:
    """令牌本身必须是 0：界面要求贴边，不留任何内边距。"""
    assert ROOT_VIEW_PADDING == 0
    assert WINDOW_CONTROLS_WIDTH == WINDOW_BUTTON_WIDTH * 3


@pytest.mark.parametrize(
    ("window_width", "window_height"),
    [(920, 520), (1180, 720), (1920, 1080), (3840, 2104)],
)
def test_resize_handles_stay_inside_window_and_avoid_controls(
    window_width: int, window_height: int
) -> None:
    """所有手柄都在客户区内，且不覆盖窗口按钮组（最小化 / 最大化 / 关闭）。"""
    controls = (
        window_width - WINDOW_CONTROLS_WIDTH,
        0,
        WINDOW_CONTROLS_WIDTH,
        TITLE_BAR_HEIGHT,
    )
    specs = resize_handle_specs()
    assert {spec.edge for spec in specs} == set(ft.WindowResizeEdge) - {
        ft.WindowResizeEdge.TOP_RIGHT
    }
    for spec in specs:
        x, y, width, height = spec.rect(window_width, window_height)
        assert width > 0 and height > 0, f"{spec.edge} 几何退化"
        assert x >= 0 and y >= 0, f"{spec.edge} 越出客户区左上角"
        assert x + width <= window_width, f"{spec.edge} 越出客户区右边"
        assert y + height <= window_height, f"{spec.edge} 越出客户区下边"
        assert not _intersects((x, y, width, height), controls), (
            f"{spec.edge} 遮挡了窗口按钮组"
        )


def test_resize_handles_hug_edges_without_touching_title_buttons() -> None:
    """顶边只压拖动区；左右边从标题栏下方开始；底边与底角完整覆盖。"""
    width, height = 1180, 720
    by_edge = {spec.edge: spec for spec in resize_handle_specs()}

    top = by_edge[ft.WindowResizeEdge.TOP]
    assert top.rect(width, height) == (
        NAV_WIDTH,
        0,
        width - NAV_WIDTH - WINDOW_CONTROLS_WIDTH,
        WINDOW_RESIZE_EDGE,
    )

    left = by_edge[ft.WindowResizeEdge.LEFT].rect(width, height)
    right = by_edge[ft.WindowResizeEdge.RIGHT].rect(width, height)
    assert (
        left[0] == 0 and left[1] == TITLE_BAR_HEIGHT and left[2] == WINDOW_RESIZE_EDGE
    )
    assert (
        right[0] + right[2] == width
        and right[1] == TITLE_BAR_HEIGHT
        and right[2] == WINDOW_RESIZE_EDGE
    )
    assert left[1] + left[3] == height - WINDOW_RESIZE_CORNER
    assert right[1] + right[3] == height - WINDOW_RESIZE_CORNER

    bottom = by_edge[ft.WindowResizeEdge.BOTTOM].rect(width, height)
    assert bottom == (
        WINDOW_RESIZE_CORNER,
        height - WINDOW_RESIZE_EDGE,
        width - 2 * WINDOW_RESIZE_CORNER,
        WINDOW_RESIZE_EDGE,
    )

    tl = by_edge[ft.WindowResizeEdge.TOP_LEFT].rect(width, height)
    bl = by_edge[ft.WindowResizeEdge.BOTTOM_LEFT].rect(width, height)
    br = by_edge[ft.WindowResizeEdge.BOTTOM_RIGHT].rect(width, height)
    assert tl == (0, 0, WINDOW_RESIZE_CORNER, WINDOW_RESIZE_CORNER)
    assert bl == (
        0,
        height - WINDOW_RESIZE_CORNER,
        WINDOW_RESIZE_CORNER,
        WINDOW_RESIZE_CORNER,
    )
    assert br == (
        width - WINDOW_RESIZE_CORNER,
        height - WINDOW_RESIZE_CORNER,
        WINDOW_RESIZE_CORNER,
        WINDOW_RESIZE_CORNER,
    )


def test_resize_handle_cursor_follows_edge() -> None:
    """每个方向都配了对应的缩放指针，不留空指针。"""
    spec = ResizeHandleSpec(edge=ft.WindowResizeEdge.RIGHT)
    assert spec.cursor == ft.MouseCursor.RESIZE_LEFT_RIGHT
    for item in resize_handle_specs():
        assert item.cursor is not None


def test_resize_specs_accept_custom_layout_metrics() -> None:
    """手柄几何跟随主题布局尺寸：改导航栏宽度后顶边起点同步移动。"""
    specs = resize_handle_specs(title_bar_height=52, nav_width=64)
    by_edge = {spec.edge: spec for spec in specs}
    assert by_edge[ft.WindowResizeEdge.TOP].left == 64
    assert by_edge[ft.WindowResizeEdge.LEFT].top == 52
    assert by_edge[ft.WindowResizeEdge.RIGHT].top == 52


def test_close_window_awaits_close_and_swallows_closed_session() -> None:
    """关闭按钮：正常等待窗口关闭；会话先断开的 RuntimeError 不向上冒泡。"""

    class _OpenWindow:
        closed = False

        async def close(self) -> None:
            self.closed = True

    class _ClosedWindow:
        async def close(self) -> None:
            raise RuntimeError("Session closed")

    opened = _OpenWindow()
    asyncio.run(_close_window(cast(ft.Window, opened)))
    assert opened.closed is True
    # 不抛异常即视为「日志里不再出现 Task exception was never retrieved」
    asyncio.run(_close_window(cast(ft.Window, _ClosedWindow())))
