"""项目管理视图入口：把子应用根组件挂进宿主路由内容区。

视图模型由容器注入的工厂按窗口会话创建；根组件经宿主 ``use_view_model``
订阅项目管理的视图模型，状态变化时自动重渲染。
"""

from __future__ import annotations

import ui

from cstos.view.contexts import use_container
from cstos.view.project_management.app import App

__all__ = ["ProjectManagementView"]


@ui.component
def ProjectManagementView() -> ui.Control:
    """项目管理页。

    Returns:
        项目管理根组件；自身 ``expand=True``，填满路由内容区。
    """
    container = use_container()
    vm = ui.use_ref(container.build_project_management_view_model).current
    return App(vm=vm)
