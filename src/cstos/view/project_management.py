"""项目管理视图：把 cs-project-management 的根组件直接挂进路由内容区。

不再经过 socket server 与 ``ui.FletApp``：视图只从容器拿到工厂造一份视图模型，
然后渲染 cs-pm 的 ``App``。视图模型在首次渲染时创建，此时宿主主题配置已完成，
cs-pm 导入期求值的语义色才能跟随用户配色。

cs-pm 的快捷键与宿主的全局搜索串成一条链，双方互不覆盖。
"""

from __future__ import annotations

import ui

from cstos.view.contexts import use_container


@ui.component
def ProjectManagementView() -> ui.Control:
    """直接集成的项目管理页。

    Returns:
        cs-pm 根组件；它自身 ``expand=True``，填满路由内容区。
    """
    container = use_container()
    vm = ui.use_ref(container.build_project_management_view_model).current

    # 延迟到渲染期导入：cs-pm 的语义色在模块导入时求值，必须晚于宿主主题配置。
    from cs_pm.view.app import App

    return App(vm=vm)


__all__ = ["ProjectManagementView"]
