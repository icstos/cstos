"""任务管理直接集成的可复算契约。

覆盖三件事：工厂确实产出活的 cs-todo 视图模型、容器只暴露工厂而不是
``FletApp`` 地址、键盘回调链式共存不互相覆盖。
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from cstos.todo_integration import build_todo_view_model, ensure_todo_importable

_ROOT = Path(__file__).resolve().parents[1]


def test_factory_builds_live_view_model() -> None:
    """工厂走 cs-todo 自己的装配函数，首帧数据即已装载。"""
    vm = build_todo_view_model()
    assert callable(vm.bind)
    assert callable(vm.on_shortcut)
    assert vm.view is not None

    from cs_todo.infra.sqlite import DB_PATH

    assert DB_PATH.name == "cs_todo.db"


def test_container_exposes_factory_not_socket_channel(container) -> None:
    """容器只下发装配工厂；任务管理不再需要 URL 与启动器。"""
    assert callable(container.build_todo_view_model)
    assert not hasattr(container, "todo_url")
    assert not hasattr(container, "launch_todo")

    vm = container.build_todo_view_model()
    assert vm.view is not None


def test_todo_view_renders_child_root_directly() -> None:
    """契约：待办视图直接渲染 cs-todo 根组件，不得回退到 FletApp。"""
    source = (_ROOT / "src" / "cstos" / "view" / "todo.py").read_text(
        encoding="utf-8"
    )
    assert "ui.FletApp(" not in source
    assert "from cs_todo.view.app import App" in source
    assert "build_todo_view_model" in source


def test_keyboard_chain_runs_both_handlers_in_order() -> None:
    """新处理器先收事件，宿主处理器后收事件。"""
    ensure_todo_importable()
    from cs_todo.view.hooks import chain_keyboard_handlers

    seen: list[str] = []
    chained = chain_keyboard_handlers(
        lambda event: seen.append("previous"),
        lambda event: seen.append("handler"),
    )
    chained(MagicMock())
    assert seen == ["handler", "previous"]


def test_keyboard_chain_without_previous_returns_handler() -> None:
    """独立运行时链退化为原处理器，行为不变。"""
    ensure_todo_importable()
    from cs_todo.view.hooks import chain_keyboard_handlers

    def handler(event: object) -> None:
        return None

    assert chain_keyboard_handlers(None, handler) is handler


def test_keyboard_chain_keeps_previous_when_handler_fails() -> None:
    """新处理器抛错也不能吞掉宿主的快捷键。"""
    ensure_todo_importable()
    from cs_todo.view.hooks import chain_keyboard_handlers

    seen: list[str] = []

    def failing(event: object) -> None:
        raise ValueError("boom")

    chained = chain_keyboard_handlers(
        lambda event: seen.append("previous"), failing
    )
    with pytest.raises(ValueError, match="boom"):
        chained(MagicMock())
    assert seen == ["previous"]
