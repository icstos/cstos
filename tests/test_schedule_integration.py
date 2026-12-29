"""日程管理五层集成的可复算契约。

覆盖五件事：宿主容器装配出的视图模型直接使用宿主数据库；视图入口延迟加载
日程管理根组件且不出现 ``FletApp``；键盘回调链式共存不互相覆盖；术语契约
（日程模块源码不残留旧词）；路由与模块 ID 与「日程」语义一致。
"""

from __future__ import annotations

import re
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from cstos.view.schedule.hooks import chain_keyboard_handlers

_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "src" / "cstos"

#: 日程模块的源码范围：出现旧术语即视为契约破坏。
_SCHEDULE_SOURCE_DIRS = (
    "models/schedule",
    "infra/schedule",
    "service/schedule",
    "viewmodel/schedule",
    "view/schedule",
)
_SCHEDULE_SOURCE_FILES = ("schedule_integration.py",)

#: 事件循环 API（flet / asyncio）与「后台任务」对应的标识符不算旧术语。
_ALLOWED_TASK_TOKENS = frozenset(
    {
        "run_task",
        "create_task",
        "current_task",
        "asyncio.Task",
        "BackgroundTaskForm",
        "create_background_task",
    }
)

#: 日程模块里不允许再出现的旧中文复合词（「后台任务」本身是保留术语，不在此列）。
_LEGACY_PHRASES = (
    "任务管理",
    "任务标题",
    "任务详情",
    "今日任务",
    "父任务",
    "子任务",
)


def _schedule_sources() -> list[Path]:
    files: list[Path] = []
    for relative in _SCHEDULE_SOURCE_DIRS:
        files.extend(
            sorted(
                path
                for path in (_SRC / relative).rglob("*.py")
                if "__pycache__" not in path.parts
            )
        )
    files.extend(_SRC / name for name in _SCHEDULE_SOURCE_FILES)
    return files


def test_container_factory_builds_view_model_on_host_database(container) -> None:
    """工厂装配的视图模型已装载数据，且日程表直接建在宿主数据库里。"""
    vm = container.build_schedule_view_model()
    assert callable(vm.bind)
    assert callable(vm.on_shortcut)
    assert vm.view is not None

    from sqlalchemy import inspect

    from cstos.models.schedule.background import BackgroundJob, BackgroundRun
    from cstos.models.schedule.schedule import Schedule

    database = container.workspace_service._repository._database
    inspector = inspect(database.engine)
    tables = set(inspector.get_table_names())
    assert Schedule.__tablename__ == "schedules"
    assert Schedule.__tablename__ in tables
    assert BackgroundJob.__tablename__ in tables
    assert BackgroundRun.__tablename__ in tables
    assert "tasks" not in tables


def test_schedule_project_options_follow_project_management(container) -> None:
    """「项目」下拉候选来自项目管理台账：按名称去重排序，保存后写回日程。"""
    from cstos.infra.project_management.project_repository import SqlProjectRepository
    from cstos.models.project_management.enums import Permission
    from cstos.models.schedule.state import ScheduleDraft

    database = container.workspace_service._repository._database
    repository = SqlProjectRepository(database)
    repository.create(
        name=" Beta ", local_path="D:/beta", permission=Permission.PUBLIC
    )
    repository.create(
        name="Alpha", local_path="D:/alpha", permission=Permission.PRIVATE
    )
    repository.create(
        name="Alpha", local_path="D:/alpha-copy", permission=Permission.PRIVATE
    )

    vm = container.build_schedule_view_model()
    vm.open_add()
    assert vm.view.project_names == ("Alpha", "Beta")
    vm.save_form(ScheduleDraft(title="项目联调", project="Beta"))
    created = next(item for item in vm.view.all_schedules if item.title == "项目联调")
    assert created.project == "Beta"

    vm.open_edit(created.id)
    assert vm.view.project_names == ("Alpha", "Beta")
    assert vm.view.editing_schedule is not None
    assert vm.view.editing_schedule.project == "Beta"


def test_container_exposes_factory_not_socket_channel(container) -> None:
    """容器只下发装配工厂；日程管理不再需要 URL 与启动器。"""
    assert callable(container.build_schedule_view_model)
    assert not hasattr(container, "schedule_url")
    assert not hasattr(container, "launch_schedule")
    assert not hasattr(container, "build_todo_view_model")

    vm = container.build_schedule_view_model()
    assert vm.view is not None


def test_schedule_view_defers_app_import_and_has_no_flet_app() -> None:
    """契约：日程管理视图入口在渲染期才加载根组件，不得回退到 FletApp。"""
    source = (_SRC / "view" / "schedule" / "__init__.py").read_text(encoding="utf-8")
    assert "ui.FletApp(" not in source
    assert "from cstos.view.schedule.app import App" in source
    assert "build_schedule_view_model" in source


def test_route_and_module_id_match_schedule_domain() -> None:
    """模块 ID、路由常量与路由树三处一致指向 ``schedule``。"""
    from cstos.models import SCHEDULE_ROUTE, ModuleId

    assert ModuleId.SCHEDULE == "schedule"
    assert SCHEDULE_ROUTE == "/schedule"
    assert not hasattr(ModuleId, "TODO")

    app_source = (_SRC / "view" / "app.py").read_text(encoding="utf-8")
    assert 'ui.Route(path="schedule", component=ScheduleView)' in app_source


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


def test_schedule_sources_use_schedule_terminology_only() -> None:
    """术语契约：日程模块保留「后台任务」，其余含义一律用「日程」与 Schedule 命名。"""
    offenders: list[str] = []
    for path in _schedule_sources():
        text = path.read_text(encoding="utf-8")
        for phrase in _LEGACY_PHRASES:
            if phrase in text:
                offenders.append(f"{path.relative_to(_ROOT)} 含旧词「{phrase}」")
        cleaned = text
        for token in _ALLOWED_TASK_TOKENS:
            cleaned = cleaned.replace(token, "")
        match = re.search(r"todo|task", cleaned, re.IGNORECASE)
        if match is not None:
            offenders.append(
                f"{path.relative_to(_ROOT)} 含旧标识符 {match.group(0)!r}"
            )
    assert not offenders, "日程模块仍残留旧术语：\n" + "\n".join(offenders)


def test_schedule_sources_drop_category_taxonomy() -> None:
    """工作 / 学习 / 生活的分类已整体替换为项目：日程模块不再出现分类标识符与文案。"""
    tokens = ("category", "Category", "CATEGORY", "分类")
    offenders: list[str] = []
    for path in _schedule_sources():
        text = path.read_text(encoding="utf-8")
        for token in tokens:
            if token in text:
                offenders.append(f"{path.relative_to(_ROOT)} 含旧分类词 {token!r}")
    assert not offenders, "日程模块仍残留分类旧词：\n" + "\n".join(offenders)


def test_sidebar_terminology_matches_schedule_domain() -> None:
    """侧栏标题与分区文案统一为「日程 / 后台任务」，选中态使用填充图标。"""
    import ui

    from cstos.models.schedule.enums import Section
    from cstos.view.schedule.sidebar import SIDE_TITLE, menu_items

    assert SIDE_TITLE == "日程管理"
    items = menu_items(Section.TODAY)
    assert [item.text for item in items] == ["今日日程", "日历", "后台任务"]
    # 选中项换成填充态图标，未选中项保持描边图标
    assert [item.icon for item in items] == [
        ui.Icons.EVENT_NOTE,
        ui.Icons.CALENDAR_MONTH_OUTLINED,
        ui.Icons.HOURGLASS_TOP,
    ]
    calendar = menu_items(Section.CALENDAR)
    assert calendar[1].icon == ui.Icons.CALENDAR_MONTH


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