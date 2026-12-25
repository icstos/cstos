"""视图层与视图模型之间的桥接 hooks。

这是全应用**唯一**把「外部状态对象」接入渲染管线的地方：订阅视图模型 ->
状态变更时自增一个本地计数 -> 触发当前组件重新渲染。
组件因此永远只是「当前状态的纯函数」。
"""

from __future__ import annotations

from collections.abc import Callable

import ui

from cstos.models.reactive import Observable
from cstos.view.contexts import use_container
from cstos.view.design import Palette
from cstos.viewmodel.theme import ThemeState


def hover_entered(payload: object) -> bool:
    """把 ``on_hover`` 的事件载荷归一成「是否进入」。

    flet 1.2 的悬停载荷可能是布尔值，也可能是字符串 ``"true"`` / ``"false"``；
    统一在这里归一，视图里不再各自比较字符串（cs-ui 1.2 同样收敛到 ``truthy``）。

    Args:
        payload: ``ui.ControlEvent.data``（或等价的原始载荷）。

    Returns:
        进入悬停区域返回 ``True``，离开返回 ``False``。
    """
    if isinstance(payload, bool):
        return payload
    return str(payload).strip().lower() in {"true", "1", "yes"}


def use_hover() -> tuple[bool, Callable[[ui.ControlEvent], None]]:
    """悬停状态 hook：返回当前是否悬停与可直接挂到 ``on_hover`` 的回调。

    状态挂在组件本地，进入 / 离开只重绘当前组件，不会牵连整页；
    载荷归一交给 :func:`hover_entered`，适配 flet 1.2 的布尔 / 字符串两种形态。

    Returns:
        ``(hovered, on_hover)``，回调签名与 ``Control.on_hover`` 一致。
    """
    hovered, set_hovered = ui.use_state(False)

    def on_hover(event: ui.ControlEvent) -> None:
        set_hovered(hover_entered(event.data))

    return hovered, on_hover


def use_view_model[T: Observable](view_model: T) -> T:
    """订阅视图模型并返回它。

    视图模型状态变化时，当前组件会重新渲染。

    Args:
        view_model: 要订阅的视图模型（或任何 :class:`~models.reactive.Observable`）。

    Returns:
        传入的视图模型本身，便于链式书写。
    """
    _, bump = ui.use_state(0)

    def setup() -> Callable[[], None]:
        def on_change() -> None:
            bump(lambda count: count + 1)

        return view_model.subscribe(on_change)

    ui.use_effect(setup, dependencies=[view_model])
    return view_model


def use_theme() -> ThemeState:
    """订阅全局主题状态（配色 + 布局尺寸）。

    Returns:
        :class:`~viewmodel.theme.ThemeState`。
    """
    return use_view_model(use_container().theme)


def use_palette() -> Palette:
    """订阅全局配色并派生语义色板。

    配色变更（设置页保存）后，调用方组件自动重新渲染。

    Returns:
        当前配色对应的 :class:`~view.design.Palette`。
    """
    return Palette.of(use_theme().colors)


def use_navigate() -> Callable[[str], None]:
    """返回一个导航函数。

    视图层只拿这一个入口跳转，避免每个组件各写一遍 ``page.navigate``。

    Returns:
        接收路由路径的函数。
    """
    page = ui.context.page

    def navigate(route: str) -> None:
        page.navigate(route)

    return navigate


__all__ = [
    "hover_entered",
    "use_hover",
    "use_navigate",
    "use_palette",
    "use_theme",
    "use_view_model",
]
