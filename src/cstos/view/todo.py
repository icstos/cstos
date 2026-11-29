"""待办事项视图：把 cs-todo 的根组件直接挂进 cstos 的路由内容区。

不再经过 socket server 与 ``ui.FletApp``：视图只做两件事——从容器拿到工厂造一份
视图模型，然后渲染 cs-todo 的 ``App``。视图模型在首次渲染时创建，此时宿主的
主题配置已完成，cs-todo 导入期求值的语义色才能跟随用户配色。

cs-todo 的快捷键会与宿主的全局搜索串成一条链，双方互不覆盖。
"""

from __future__ import annotations

import ui

from cstos.view.contexts import use_container


@ui.component
def TodoView() -> ui.Control:
    """直接集成的待办事项页。

    Returns:
        cs-todo 根组件；它自身 ``expand=True``，填满路由内容区。
    """
    container = use_container()
    vm = ui.use_ref(container.build_todo_view_model).current

    # 延迟到渲染期导入：cs-todo 的语义色在模块导入时求值，必须晚于宿主主题配置。
    from cs_todo.view.app import App

    return App(vm=vm)


__all__ = ["TodoView"]
