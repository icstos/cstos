"""嵌入式子应用服务的可复算测试。

服务层只负责「会话名 / 地址 / 幂等启动」，子程序本身在冒烟测试里渲染；
这里不启动真实 socket，避免在单元测试里占用端口或依赖 GUI 事件循环。
"""

from __future__ import annotations

import asyncio
import importlib
import importlib.util
import socket

import pytest

from cstos.embedded_apps import (
    ProjectManagementServer,
    TodoServer,
    _ensure_todo_importable,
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


def test_servers_have_distinct_names_and_urls() -> None:
    """两个子程序使用不同会话名与端口，避免 Flet 会话串台。"""
    project = ProjectManagementServer(free_local_port())
    todo = TodoServer(free_local_port())
    assert project.name == "cstos-project-management"
    assert todo.name == "cstos-todo"
    assert project.url != todo.url


def test_todo_package_is_importable_in_host_process() -> None:
    """cs-todo 未做 editable 安装时，装配期能按 src 布局补上导入路径。"""
    _ensure_todo_importable()
    spec = importlib.util.find_spec("cs_todo")
    assert spec is not None
    assert spec.submodule_search_locations


def test_start_is_idempotent(monkeypatch) -> None:
    """重复渲染不应重复建服务；首个会话存活期间 start 只生效一次。"""
    from cstos import embedded_apps

    calls: list[object] = []

    async def fake_run_async(main, **kwargs):
        calls.append((main, kwargs))
        await asyncio.sleep(0.01)

    monkeypatch.setattr(embedded_apps.ui, "run_async", fake_run_async)

    async def probe() -> None:
        server = TodoServer(12345)
        await asyncio.gather(server.start(), server.start(), server.start())

    asyncio.run(probe())
    assert len(calls) == 1
    assert calls[0][1]["name"] == "cstos-todo"
    assert calls[0][1]["port"] == 12345


class _FakePage:
    """最小页面替身：只记录 render 收到的组件。"""

    def __init__(self) -> None:
        self.title = ""
        self.padding = None
        self.rendered: list[object] = []

    def render(self, control: object) -> None:
        self.rendered.append(control)


@pytest.mark.parametrize(
    ("module_name", "guest_main"),
    [
        (
            "cs_pm.view.app",
            "_guest_main_project_management",
        ),
        ("cs_todo.view.app", "_guest_main_todo"),
    ],
)
def test_guest_main_passes_only_supported_kwargs(
    monkeypatch, module_name: str, guest_main: str
) -> None:
    """回归：会话入口传入的关键字参数必须被子程序根组件接受。

    ``@ui.component`` 会延迟到渲染期才绑定参数，因此直接调用 ``App(...)``
    抓不到多余参数；这里用同签名的替身接住 render 的 partial 并立即调用。
    """
    from cstos import embedded_apps

    module = importlib.import_module(module_name)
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

    import cs_todo.bootstrap as todo_bootstrap

    monkeypatch.setattr(todo_bootstrap, "build_view_model", lambda: object())
    monkeypatch.setattr(module, "App", spy_app)

    page = _FakePage()
    getattr(embedded_apps, guest_main)(page)
    component = page.rendered[0]
    # 若会话入口多传了 App 不认识的参数，这行立即 TypeError。
    component.func(**component.keywords)  # type: ignore[attr-defined]
    assert set(seen) == {"vm"}


def test_container_exposes_todo_launcher(container) -> None:
    """组合根下发的待办事项 URL 与启动器可供视图直接使用。"""
    assert container.todo_url.startswith("tcp://127.0.0.1:")
    assert callable(container.launch_todo)
