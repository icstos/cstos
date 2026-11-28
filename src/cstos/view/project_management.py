"""项目管理视图：用 ``ui.FletApp`` 承载 cs-project-management 主程序。

子程序的会话由组合根注入的启动器按需拉起；这里只做两件事：
首次渲染时启动服务，然后把子应用挂进当前路由的内容区。
传输地址、端口与子程序依赖都不属于视图层职责。
"""

from __future__ import annotations

import ui

from cstos.view.contexts import use_container


@ui.component
def ProjectManagementView() -> ui.Control:
    """嵌入式项目管理页。

    Returns:
        填满内容区的 FletApp 控件；连接失败时显示一行错误提示。
    """
    container = use_container()
    page = ui.context.page
    error, set_error = ui.use_state("")

    def launch() -> None:
        """首个渲染周期启动子应用会话；重复渲染由服务端保证幂等。"""
        page.run_task(container.launch_project_management)

    ui.use_effect(launch, dependencies=[])

    def on_error(event) -> None:
        set_error(str(getattr(event, "data", "子应用连接失败")))

    def on_title_change(event) -> None:
        """子应用上报标题即视为连接已恢复，撤下失败提示。"""
        if error:
            set_error("")

    embedded = ui.FletApp(
        url=container.project_management_url,
        expand=True,
        # 端口每次启动都可能变化，显式前缀让子应用的存储键保持稳定。
        storage_prefix="cstos.project-management.",
        on_error=on_error,
        on_title_change=on_title_change,
    )

    if not error:
        return embedded

    return ui.Column(
        [
            ui.Container(
                ui.Text(f"项目管理加载失败：{error}", color="#e74c3c"),
                padding=ui.Padding.all(16),
            ),
            embedded,
        ],
        expand=True,
        spacing=0,
    )


__all__ = ["ProjectManagementView"]
