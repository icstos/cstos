"""任务管理五层集成的可复算契约。

覆盖四件事：宿主容器装配出的视图模型直接使用宿主数据库；视图入口延迟加载
任务管理根组件且不出现 ``FletApp``；键盘回调链式共存不互相覆盖；源码不再引用
废弃的 ``cs_todo`` 独立包。
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from cstos.view.todo.hooks import chain_keyboard_handlers

_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "src" / "cstos"


def test_container_factory_builds_view_model_on_host_database(container) -> None:
    """工厂装配的视图模型已装载数据，且任务表直接建在宿主数据库里。"""
    vm = container.build_todo_view_model()
    assert callable(vm.bind)
    assert callable(vm.on_shortcut)
    assert vm.view is not None

    from sqlalchemy import inspect

    from cstos.models.todo.background import BackgroundJob, BackgroundRun
    from cstos.models.todo.task import Task

    database = container.workspace_service._repository._database
    inspector = inspect(database.engine)
    tables = set(inspector.get_table_names())
    assert Task.__tablename__ in tables
    assert BackgroundJob.__tablename__ in tables
    assert BackgroundRun.__tablename__ in tables


def test_container_exposes_factory_not_socket_channel(container) -> None:
    """容器只下发装配工厂；任务管理不再需要 URL 与启动器。"""
    assert callable(container.build_todo_view_model)
    assert not hasattr(container, "todo_url")
    assert not hasattr(container, "launch_todo")

    vm = container.build_todo_view_model()
    assert vm.view is not None


def test_todo_view_defers_app_import_and_has_no_flet_app() -> None:
    """契约：任务管理视图入口在渲染期才加载根组件，不得回退到 FletApp。"""
    source = (_SRC / "view" / "todo" / "__init__.py").read_text(encoding="utf-8")
    assert "ui.FletApp(" not in source
    assert "from cstos.view.todo.app import App" in source
    assert "build_todo_view_model" in source


def test_no_source_file_references_legacy_cs_todo_package() -> None:
    """废弃独立文件夹后，源码不再导入或指向 ``cs_todo`` / ``projects/cs-todo``。"""
    offenders: list[str] = []
    for path in sorted(_SRC.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        text = path.read_text(encoding="utf-8")
        if "cs_todo" in text or "projects/cs-todo" in text:
            offenders.append(str(path.relative_to(_ROOT)))
    assert not offenders, "以下文件仍引用废弃的 cs-todo：\n" + "\n".join(offenders)


def test_keyboard_chain_runs_both_handlers_in_order() -> None:
    """新处理器先收事件，宿主处理器后收事件。"""
    seen: list[str] = []
    chained = chain_keyboard_handlers(
        lambda event: seen.append("previous"),
        lambda event: seen.append("handler"),
    )
    chained(MagicMock())
    assert seen == ["handler", "previous"]


def test_keyboard_chain_without_previous_returns_handler() -> None:
    """独立运行时链退化为原处理器，行为不变。"""
    def handler(event: object) -> None:
        return None

    assert chain_keyboard_handlers(None, handler) is handler


def test_keyboard_chain_keeps_previous_when_handler_fails() -> None:
    """新处理器抛错也不能吞掉宿主的快捷键。"""
    seen: list[str] = []

    def failing(event: object) -> None:
        raise ValueError("boom")

    chained = chain_keyboard_handlers(
        lambda event: seen.append("previous"), failing
    )
    with pytest.raises(ValueError, match="boom"):
        chained(MagicMock())
    assert seen == ["previous"]
