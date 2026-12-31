"""测试辅助：展开 cs-ui 1.2.2 的 themed 节点。

cs-ui 1.2.2 起 ``Button`` / ``Tag`` / ``MetricCard`` / ``ProgressBar`` /
``StatusBar`` 改为 ``themed(lambda colors: ...)`` 工厂：返回的是随
``theme_mode`` 自动重绘的 ``ft.Component`` 节点，而不是具体的 flet 控件。
视图层把它们当普通 ``ui.Control`` 使用即可；测试若要检查展开后的具体字段
（``style`` / ``content`` / ``tooltip`` / ``on_click``），先用 :func:`materialize`
按应用固定的浅色主题展开成真实控件树。
"""

from __future__ import annotations

from typing import Any

from flet.components.component import Component
from ui.core.theme import theme_colors

APP_THEME_MODE = "light"
"""应用固定浅色主题（见 :func:`cstos.bootstrap.configure_page`）。"""

__all__ = ["materialize"]


def materialize(control: Any) -> Any:
    """把 cs-ui 的 themed 节点按浅色主题展开为具体控件。

    Args:
        control: 任意控件、themed 节点或普通返回值。

    Returns:
        非 themed 节点原样返回；themed 节点返回其渲染函数在当前固定主题下
        产出的具体控件（如 ``ft.Button`` / ``ft.Container``）。
    """
    if not isinstance(control, Component):
        return control
    args = getattr(control, "args", ())
    if args and callable(args[0]):
        return args[0](theme_colors(APP_THEME_MODE))
    return control
