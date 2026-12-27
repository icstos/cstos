"""项目管理并入宿主后的可复算契约。

覆盖五件事：宿主容器复用统一 SQLite 数据库与日志设施、工厂产出可用视图模型、
视图入口由宿主自有的视图组成、键盘回调链式共存、数据表与宿主实体共享元数据。
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

from sqlmodel import SQLModel

from cstos import project_management_integration as integration
from cstos.infra.database import SqliteDatabase
from cstos.infra.password_hasher import Pbkdf2PasswordHasher
from cstos.infra.seed import initialize_database
from cstos.models.project_management.entities import ProjectEntity
from cstos.models.project_management.enums import Permission

_ROOT = Path(__file__).resolve().parents[1]


def test_factory_builds_live_view_model(container) -> None:
    """容器注入的工厂产出可订阅、可启动的宿主项目管理视图模型。"""
    vm = container.build_project_management_view_model()

    assert hasattr(vm, "state")
    assert callable(vm.bootstrap)
    assert callable(vm.on_shortcut)
    assert callable(vm.subscribe)
    assert vm.state is not None
    assert container.build_project_management_view_model() is not vm


def test_container_exposes_factory_not_socket_channel(container) -> None:
    """容器只下发装配工厂；项目管理不再需要 URL 与启动器。"""
    assert callable(container.build_project_management_view_model)
    assert not hasattr(container, "project_management_url")
    assert not hasattr(container, "launch_project_management")


def test_project_management_view_is_host_owned() -> None:
    """契约：视图入口使用宿主自有根组件，不再引用独立文件夹。"""
    source = (
        _ROOT / "src" / "cstos" / "view" / "project_management" / "__init__.py"
    ).read_text(encoding="utf-8")
    assert "ui.FletApp(" not in source
    assert "cs_pm" not in source
    assert "build_project_management_view_model" in source
    assert "App(vm=vm)" in source


def test_source_has_no_legacy_cs_pm_imports() -> None:
    """源码中不得再出现对 projects/cs-project-management 的导入。"""
    offenders: list[str] = []
    for path in (_ROOT / "src").rglob("*.py"):
        if "__pycache__" in path.parts:
            continue
        text = path.read_text(encoding="utf-8")
        for needle in ("from cs_pm", "import cs_pm", "cs-project-management"):
            if needle in text:
                offenders.append(f"{path.relative_to(_ROOT)}: {needle}")
    assert offenders == []


def test_project_tables_registered_with_host_metadata() -> None:
    """项目、提交与设置表由统一 SQLModel 元数据管理，与宿主表同库。"""
    tables = set(SQLModel.metadata.tables)
    assert {"module", "item", "message", "user"} <= tables
    assert {"project", "commitrecord", "setting"} <= tables


def test_application_uses_host_sqlite_database(tmp_path: Path) -> None:
    """项目管理仓储与宿主共用同一个数据库连接与表结构。"""
    database = SqliteDatabase(f"sqlite:///{tmp_path / 'shared.db'}")
    initialize_database(database, Pbkdf2PasswordHasher())
    application = integration.build_application(database)
    assert callable(application.create_view_model)

    from cstos.infra.project_management.project_repository import SqlProjectRepository

    repository = SqlProjectRepository(database)
    created = repository.create(
        name="demo", local_path=str(tmp_path / "demo"), permission=Permission.PUBLIC
    )
    assert repository.get(created.id) == created

    # 重新装配只共享数据库中的持久化数据，不另起库文件
    rebuilt = integration.build_application(database)
    assert rebuilt is not application
    assert SqlProjectRepository(database).list_all() == [created]
    with database.session() as session:
        entity = session.get(ProjectEntity, created.id)
    assert entity is not None
    assert entity.name == "demo"


def test_container_database_has_all_tables(container) -> None:
    """容器装配完成即创建项目管理表，无需额外建库步骤。"""
    # 通过容器的工作区服务确认宿主表与种子数据可用
    modules = container.workspace_service.list_modules()
    assert len(modules) == 6
    # 工厂产出的视图模型可直接读取共享库中的项目列表
    vm = container.build_project_management_view_model()
    assert vm.state.projects == ()


def test_keyboard_chain_runs_both_handlers_in_order() -> None:
    """新处理器先收事件，宿主处理器后收事件。"""
    from cstos.view.project_management.view_platform import chain_keyboard_handlers

    seen: list[str] = []
    chained = chain_keyboard_handlers(
        lambda event: seen.append("previous"),
        lambda event: seen.append("handler"),
    )
    chained(MagicMock())
    assert seen == ["handler", "previous"]


def test_keyboard_chain_without_previous_returns_handler() -> None:
    """独立运行时链退化为原处理器，行为不变。"""
    from cstos.view.project_management.view_platform import chain_keyboard_handlers

    def handler(event: object) -> None:
        return None

    assert chain_keyboard_handlers(None, handler) is handler


def test_keyboard_chain_keeps_previous_when_handler_fails() -> None:
    """新处理器抛错也不能吞掉宿主的快捷键。"""
    from cstos.view.project_management.view_platform import chain_keyboard_handlers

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
