"""嵌入式子应用服务：在同进程内为项目管理程序提供 Flet 会话。

``ui.FletApp`` 通过 ``tcp://`` 连接一个 Flet socket server。这里把
``projects/cs-project-management`` 的主程序作为**宿主进程内的另一个会话**
跑起来：不另开窗口、不另起 Python 进程，因此用户点一次图标即可使用。

设计要点：

* **按需启动**：服务直到项目管理页首次渲染才真正 import 子程序，启动成本不摊到
  冷启动上；
* **单一实例**：``start`` 幂等，主题切换引起的组件重渲染不会重复建服务；
* **端口交给组合根**：端口在装配期选定并随容器下发，视图只拿到 URL 字符串，
  不需要知道传输细节。
"""

from __future__ import annotations

import logging
import socket
from functools import partial

import ui

logger = logging.getLogger(__name__)

_HOST = "127.0.0.1"
"""仅监听本机回环地址，避免把子应用暴露到局域网。"""

_APP_NAME = "cstos-project-management"
"""子应用会话名，仅用于日志与内部标识。"""

_application = None
"""子程序装配结果；服务是进程级单例，会话状态由 ``create_view_model`` 隔离。"""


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


def _guest_components():
    """惰性导入子程序的装配器与根组件。"""
    global _application
    if _application is None:
        from cs_pm.viewmodel.container import build_application

        _application = build_application()

    from cs_pm.view.app import App

    return _application, App


def _guest_main(page: ui.Page) -> None:
    """子应用会话入口：装配视图模型并渲染根组件。"""
    application, app_component = _guest_components()
    # 日志钩子与数据库只在第一次会话准备；重复会话由 Flet 的 socket server 管理。
    application.prepare()
    page.title = "项目管理"
    page.padding = 0
    # 宿主主题是全局单例，直接沿用；这里只把已算好的主题下发到子页面。
    ui.apply_theme(page, ui.theme_state())
    page.render(partial(app_component, vm=application.create_view_model()))


class ProjectManagementServer:
    """管理嵌入式子应用的 Flet socket server。

    Args:
        port: 组合根选定的本机端口。
    """

    def __init__(self, port: int) -> None:
        self._port = port
        self._running = False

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
                _guest_main,
                name=_APP_NAME,
                host=_HOST,
                port=self._port,
                view=None,
                assets_dir=None,
            )
        except Exception:
            logger.exception("项目管理子应用启动失败")
            raise
        finally:
            self._running = False


__all__ = ["ProjectManagementServer", "app_url", "free_local_port"]
