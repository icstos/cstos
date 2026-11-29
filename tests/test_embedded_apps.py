"""嵌入式子应用服务的可复算测试。

服务层只负责「会话名 / 地址 / 幂等启动」，子程序本身在冒烟测试里渲染；
这里不启动真实 socket，避免在单元测试里占用端口或依赖 GUI 事件循环。

待办事项已改为直接集成，见 :mod:`test_todo_integration`。
"""

from __future__ import annotations

import asyncio
import importlib
import socket

import pytest

from cstos.embedded_apps import (
    ProjectManagementServer,
    app_url,
    free_local_port,
)


def test_app_url_only_binds_loopback() -> None:
    """地址必须只指向本机回环，不能把子应用暴露到局域网。"""
    assert app_url(18765) == "tcp://127.0.0.1:18765"


def test_free_local_port_returns_bindable_port() -> None:
    """借到的端口可立即被系统绑定。"""
    port = free_local_port()
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", port))
    assert probe.fileno() == -1


def test_project_management_uses_dedicated_session() -> None:
    """项目管理有独立会话名与可用的回环地址。"""
    server = ProjectManagementServer(free_local_port())
    assert server.name == "cstos-project-management"
    assert server.url.startswith("tcp://127.0.0.1:")


def test_start_is_idempotent(monkeypatch) -> None:
    """重复渲染不应重复建服务；首个会话存活期间 start 只生效一次。"""
    from cstos import embedded_apps

    calls: list[object] = []

    async def fake_run_async(main, **kwargs):
        calls.append((main, kwargs))
        await asyncio.sleep(0.01)

    monkeypatch.setattr(embedded_apps.ui, "run_async", fake_run_async)

    async def probe() -> None:
        server = ProjectManagementServer(12345)
        await asyncio.gather(server.start(), server.start(), server.start())

    asyncio.run(probe())
    assert len(calls) == 1
    assert calls[0][1]["name"] == "cstos-project-management"
    assert calls[0][1]["port"] == 12345


class _FakePage:
    """最小页面替身：只记录 render 收到的组件。"""

    def __init__(self) -> None:
        self.title = ""
        self.padding = None
        self.rendered: list[object] = []

    def render(self, control: object) -> None:
        self.rendered.append(control)


def test_guest_main_passes_only_supported_kwargs(monkeypatch) -> None:
    """回归：会话入口传入的关键字参数必须被子程序根组件接受。

    ``@ui.component`` 会延迟到渲染期才绑定参数，因此直接调用 ``App(...)``
    抓不到多余参数；这里用同签名的替身接住 render 的 partial 并立即调用。
    """
    from cstos import embedded_apps

    module = importlib.import_module("cs_pm.view.app")
    seen: dict[str, object] = {}

    def spy_app(**kwargs: object) -> object:
        seen.update(kwargs)
        return object()

    class StubApplication:
        def prepare(self) -> None:
            return None

        def create_view_model(self) -> object:
            return object()

    monkeypatch.setattr(embedded_apps.ui, "apply_theme", lambda page, theme: None)
    monkeypatch.setattr(embedded_apps.ui, "theme_state", lambda: object())
    monkeypatch.setattr(embedded_apps, "_project_application", StubApplication())
    monkeypatch.setattr(module, "App", spy_app)

    page = _FakePage()
    embedded_apps._guest_main_project_management(page)
    component = page.rendered[0]
    # 若会话入口多传了 App 不认识的参数，这行立即 TypeError。
    component.func(**component.keywords)  # type: ignore[attr-defined]
    assert set(seen) == {"vm"}


@pytest.mark.parametrize("name", ["TodoServer", "_guest_main_todo", "_ensure_todo_importable"])
def test_todo_socket_channel_is_removed(name: str) -> None:
    """待办事项不再走 socket 通道，避免旧集成方式被误用。"""
    from cstos import embedded_apps

    assert not hasattr(embedded_apps, name)
