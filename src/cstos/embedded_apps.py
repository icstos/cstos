"""嵌入式子应用服务：在同进程内为集成的独立程序提供 Flet 会话。

``ui.FletApp`` 通过 ``tcp://`` 连接一个 Flet socket server。这里把
``projects/cs-project-management`` 与 ``projects/cs-todo`` 的主程序作为
**宿主进程内的另一个会话**跑起来：不另开窗口、不另起 Python 进程，
因此用户点一次图标即可使用。

设计要点：

* **按需启动**：服务直到对应页面首次渲染才真正 import 子程序，启动成本不摊到
  冷启动上；
* **单一实例**：``start`` 幂等，主题切换引起的组件重渲染不会重复建服务；
* **端口交给组合根**：端口在装配期选定并随容器下发，视图只拿到 URL 字符串；
* **通用服务 + 薄会话入口**：新增子程序只需补一个 ``_guest_main_*`` 与一个
  两行的 Server 子类，传输机制保持单一事实源。
"""

from __future__ import annotations

import logging
import socket
import sys
from collections.abc import Callable
from functools import partial

import ui

from cstos._paths import project_root

logger = logging.getLogger(__name__)

_HOST = "127.0.0.1"
"""仅监听本机回环地址，避免把子应用暴露到局域网。"""

_PROJECT_MANAGEMENT_NAME = "cstos-project-management"
_TODO_NAME = "cstos-todo"

_project_application = None
"""项目管理的装配结果；服务是进程级单例，会话状态由 ``create_view_model`` 隔离。"""


def free_local_port() -> int:
    """向系统借一个空闲本机端口。

    端口在组合根装配期确定，视图据此拼出稳定的 ``tcp://`` 地址。借到后立即释放，
    短时间内被其它进程占用的概率极低；真被占用时 FletApp 会按默认退避重连。
    """
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind((_HOST, 0))
        return probe.getsockname()[1]


def app_url(port: int) -> str:
    """构造 ``FletApp.url`` 使用的地址。"""
    return f"tcp://{_HOST}:{port}"


def _prepare_page(page: ui.Page, title: str) -> None:
    """子会话的通用页面配置：沿用宿主主题，避免明暗模式分叉。"""
    page.title = title
    page.padding = 0
    ui.apply_theme(page, ui.theme_state())


def _guest_main_project_management(page: ui.Page) -> None:
    """项目管理会话入口：装配视图模型并渲染根组件。"""
    global _project_application
    if _project_application is None:
        from cs_pm.viewmodel.container import build_application

        _project_application = build_application()

    from cs_pm.view.app import App

    application = _project_application
    # 日志钩子与数据库只在第一次会话准备；重复会话由 Flet 的 socket server 管理。
    application.prepare()
    _prepare_page(page, "项目管理")
    page.render(partial(App, vm=application.create_view_model()))


def _ensure_todo_importable() -> None:
    """让未做 editable 安装的 cs-todo 在宿主进程中可导入。

    cs-todo 采用 src 布局且未注册到环境；按其自身 ``main.py`` 的做法把包目录
    临时加入 ``sys.path``。已安装或打包环境里目录不存在时保持原样。
    """
    src = project_root() / "projects" / "cs-todo" / "src"
    if (src / "cs_todo").is_dir() and str(src) not in sys.path:
        sys.path.insert(0, str(src))


def _guest_main_todo(page: ui.Page) -> None:
    """待办事项会话入口：装配视图模型并渲染根组件。"""
    _ensure_todo_importable()
    from cs_todo.bootstrap import build_view_model
    from cs_todo.view.app import App

    # 每会话独立装配，任务数据落在 cs-todo 自己的数据库，不经过 cstos 的业务层。
    _prepare_page(page, "待办事项")
    page.render(partial(App, vm=build_view_model()))


class EmbeddedAppServer:
    """管理一个嵌入式子应用的 Flet socket server。

    Args:
        name: 会话名，用于日志与 Flet 内部标识。
        port: 组合根选定的本机端口。
        main: 子会话入口，签名为 ``(page) -> None``。
    """

    def __init__(
        self,
        name: str,
        port: int,
        main: Callable[[ui.Page], None],
    ) -> None:
        self._name = name
        self._port = port
        self._main = main
        self._running = False

    @property
    def name(self) -> str:
        """会话名。"""
        return self._name

    @property
    def url(self) -> str:
        """供 ``FletApp`` 使用的连接地址。"""
        return app_url(self._port)

    async def start(self) -> None:
        """启动服务；重复调用只会保留第一个会话。

        端口单独起 session，因此不阻塞宿主的事件循环；``page.run_task`` 负责
        保持任务存活，宿主退出时随事件循环一起结束。
        """
        if self._running:
            return
        self._running = True
        try:
            await ui.run_async(
                self._main,
                name=self._name,
                host=_HOST,
                port=self._port,
                view=None,
                assets_dir=None,
            )
        except Exception:
            logger.exception("%s 子应用启动失败", self._name)
            raise
        finally:
            self._running = False


class ProjectManagementServer(EmbeddedAppServer):
    """项目管理子程序：``cs-project-management`` 的会话服务。"""

    def __init__(self, port: int) -> None:
        super().__init__(
            _PROJECT_MANAGEMENT_NAME, port, _guest_main_project_management
        )


class TodoServer(EmbeddedAppServer):
    """待办事项子程序：``cs-todo`` 的会话服务。"""

    def __init__(self, port: int) -> None:
        super().__init__(_TODO_NAME, port, _guest_main_todo)


__all__ = [
    "EmbeddedAppServer",
    "ProjectManagementServer",
    "TodoServer",
    "app_url",
    "free_local_port",
]
