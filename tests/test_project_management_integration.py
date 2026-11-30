"""项目管理直接集成的可复算契约。

覆盖四件事：工厂确实产出 cs-pm 视图模型且保留宿主日志、容器只暴露工厂、
键盘回调链式共存、视图不得回退到 ``FletApp``。
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

from cstos import project_management_integration as integration

_ROOT = Path(__file__).resolve().parents[1]


def test_factory_builds_live_view_model() -> None:
    """工厂走 cs-pm 自己的装配函数，视图模型可用。"""
    vm = integration.build_project_management_view_model()
    assert hasattr(vm, "state")
    assert callable(vm.bootstrap)
    assert callable(vm.on_shortcut)
    assert vm.state is not None


def test_factory_keeps_host_log_hooks() -> None:
    """嵌入宿主时只初始化数据库与设置，不接管宿主日志 / 异常钩子。"""
    stub = MagicMock()
    stub.create_view_model.return_value = object()
    original = integration._application
    integration._application = stub
    try:
        integration.build_project_management_view_model()
    finally:
        integration._application = original

    stub.prepare.assert_called_once_with(install_log_hooks=False)


def test_container_exposes_factory_not_socket_channel(container) -> None:
    """容器只下发装配工厂；项目管理不再需要 URL 与启动器。"""
    assert callable(container.build_project_management_view_model)
    assert not hasattr(container, "project_management_url")
    assert not hasattr(container, "launch_project_management")


def test_project_management_view_renders_child_root_directly() -> None:
    """契约：项目管理视图直接渲染 cs-pm 根组件，不得回退到 FletApp。"""
    source = (
        _ROOT / "src" / "cstos" / "view" / "project_management.py"
    ).read_text(encoding="utf-8")
    assert "ui.FletApp(" not in source
    assert "from cs_pm.view.app import App" in source
    assert "build_project_management_view_model" in source


def test_keyboard_chain_runs_both_handlers_in_order() -> None:
    """新处理器先收事件，宿主处理器后收事件。"""
    integration.ensure_project_management_importable()
    from cs_pm.view.view_platform import chain_keyboard_handlers

    seen: list[str] = []
    chained = chain_keyboard_handlers(
        lambda event: seen.append("previous"),
        lambda event: seen.append("handler"),
    )
    chained(MagicMock())
    assert seen == ["handler", "previous"]


def test_keyboard_chain_without_previous_returns_handler() -> None:
    """独立运行时链退化为原处理器，行为不变。"""
    integration.ensure_project_management_importable()
    from cs_pm.view.view_platform import chain_keyboard_handlers

    def handler(event: object) -> None:
        return None

    assert chain_keyboard_handlers(None, handler) is handler


def test_keyboard_chain_keeps_previous_when_handler_fails() -> None:
    """新处理器抛错也不能吞掉宿主的快捷键。"""
    integration.ensure_project_management_importable()
    from cs_pm.view.view_platform import chain_keyboard_handlers

    seen: list[str] = []

    def failing(event: object) -> None:
        raise ValueError("boom")

    chained = chain_keyboard_handlers(
        lambda event: seen.append("previous"), failing
    )
    try:
        chained(MagicMock())
    except ValueError:
        pass
    else:
        raise AssertionError("新处理器的异常应继续向外传播")
    assert seen == ["previous"]
