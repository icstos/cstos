"""任务管理视图入口：把任务管理子应用根组件挂进宿主路由内容区。

本包**不得在导入期**加载 ``app`` / ``design`` 等模块：任务管理的语义色在模块导入
时由 cs-ui 求值，必须晚于宿主完成主题配置；``app`` 因此只在 :func:`TodoView`
首次渲染时延迟导入。视图模型由容器注入的工厂按窗口会话创建，快捷键经
:func:`cstos.view.todo.hooks.use_shortcuts` 与宿主全局搜索串成链，互不覆盖。
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

import ui

from cstos.view.contexts import use_container

if TYPE_CHECKING:
    from cstos.viewmodel.todo.ports import TodoViewModel

__all__ = ["TodoView"]


def _page_loop(page: object) -> asyncio.AbstractEventLoop | None:
    """取当前页面事件循环；非桌面会话或测试替身取不到时返回 ``None``。"""
    try:
        loop = page.loop
    except Exception:  # noqa: BLE001 - 无窗口环境不阻塞页面渲染
        return None
    return loop if isinstance(loop, asyncio.AbstractEventLoop) else None


@ui.component
def TodoView() -> ui.Control:
    """任务管理页。

    Returns:
        任务管理根组件；它自身 ``expand=True``，填满路由内容区。
    """
    container = use_container()
    page = ui.context.page

    def build_view_model() -> TodoViewModel:
        view_model = container.build_todo_view_model()
        loop = _page_loop(page)
        if loop is not None:
            view_model.start_background(loop)
        return view_model

    vm = ui.use_ref(build_view_model).current

    # 延迟到渲染期导入：语义色在导入期求值，必须晚于宿主主题配置。
    from cstos.view.todo.app import App

    return App(vm=vm)
