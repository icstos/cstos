"""任务管理领域规则与持久化回归：纯函数规则表 + 宿主数据库仓储往返。"""

from __future__ import annotations

import sqlite3
from datetime import date, datetime, time

import pytest

from cstos.infra.database import SqliteDatabase
from cstos.infra.todo import SqliteTaskRepository
from cstos.models.todo.agenda import entries_on, entry_of, unscheduled_count
from cstos.models.todo.due import (
    default_due_time,
    due_moment,
    is_overdue,
    minute_floor,
)
from cstos.models.todo.errors import InvalidTaskError
from cstos.models.todo.state import TaskChanges, TaskDraft
from cstos.models.todo.task import Task
from cstos.service.todo import TaskServiceImpl
from cstos.view.todo.formatting import (
    format_clock,
    format_datetime_label,
    format_due,
)


def _task(
    task_id: int,
    title: str,
    *,
    due: date | None = None,
    at: time | None = None,
    importance: str = "high",
    urgency: str = "low",
    status: str = "pending",
    sort_order: int = 0,
) -> Task:
    """造一条最小任务：只填断言关心的字段，其余走模型默认值。"""
    return Task(
        id=task_id,
        title=title,
        due_date=due,
        due_time=at,
        importance=importance,
        urgency=urgency,
        status=status,
        sort_order=sort_order,
    )


def _service(tmp_path) -> TaskServiceImpl:
    """在临时 SQLite 文件上装配任务仓储与服务。"""
    db_path = tmp_path / "todo.db"
    database = SqliteDatabase(f"sqlite:///{db_path.as_posix()}")
    repository = SqliteTaskRepository(database)
    service = TaskServiceImpl(repository)
    service.initialize()
    return service


def test_default_due_time_and_minute_floor() -> None:
    """默认时刻 = 下一个整点；23 点后落在 23:59；时刻只留到分钟。"""
    assert default_due_time(datetime(2026, 12, 17, 8, 0)) == time(9, 0)
    assert default_due_time(datetime(2026, 12, 17, 20, 37)) == time(21, 0)
    assert default_due_time(datetime(2026, 12, 17, 23, 0)) == time(23, 59)
    assert minute_floor(time(9, 30, 45, 123)) == time(9, 30)
    assert minute_floor(None) is None
    assert format_clock(time(9, 5)) == "09:05"
    assert format_datetime_label(date(2026, 12, 20), time(9, 30)) == "2026年12月20日 09:30"
    assert format_datetime_label(date(2026, 12, 20), None) == "2026年12月20日"


def test_due_formatting_rules() -> None:
    """只到日期与到分钟两套文案规则表逐项一致。"""
    now = datetime(2026, 12, 20, 12, 0)
    assert format_due(date(2026, 12, 15), None, now=now) == ("逾期 5 天", "overdue")
    assert format_due(date(2026, 12, 20), None, now=now) == ("今天截止", "today")
    assert format_due(date(2026, 12, 21), None, now=now) == ("明天截止", "soon")
    assert format_due(date(2026, 12, 22), None, now=now) == ("12月22日", "plain")
    assert format_due(date(2027, 1, 5), None, now=now) == ("2027年1月5日", "plain")
    assert format_due(date(2026, 12, 15), None, done=True, now=now) == (
        "12月15日",
        "plain",
    )

    day = date(2026, 12, 20)
    at = time(9, 30)
    assert format_due(day, at, now=datetime(2026, 12, 20, 8, 0)) == (
        "今天 09:30 截止",
        "today",
    )
    assert format_due(day, at, now=datetime(2026, 12, 20, 9, 30)) == (
        "今天 09:30 截止",
        "today",
    )
    assert format_due(day, at, now=datetime(2026, 12, 20, 9, 31)) == (
        "逾期 1 分钟",
        "overdue",
    )
    assert format_due(day, at, now=datetime(2026, 12, 20, 10, 30)) == (
        "逾期 1 小时",
        "overdue",
    )
    assert format_due(day, at, now=datetime(2026, 12, 23, 12, 0)) == (
        "逾期 3 天",
        "overdue",
    )
    assert format_due(
        date(2026, 12, 21), at, now=datetime(2026, 12, 20, 20, 0)
    ) == ("明天 09:30 截止", "soon")
    assert format_due(
        day, at, done=True, now=datetime(2026, 12, 21, 8, 0)
    ) == ("12月20日 09:30", "plain")


def test_overdue_and_agenda_placement() -> None:
    """逾期判定与日历落位规则：精确定时不动，只定日期才错开。"""
    timed = _task(1, "定时", due=date(2026, 12, 20), at=time(9, 30))
    assert is_overdue(timed, now=datetime(2026, 12, 20, 9, 29)) is False
    assert is_overdue(timed, now=datetime(2026, 12, 20, 9, 30)) is False
    assert is_overdue(timed, now=datetime(2026, 12, 20, 9, 31)) is True
    assert due_moment(timed) == datetime(2026, 12, 20, 9, 30)
    all_day = _task(2, "全天", due=date(2026, 12, 20))
    assert is_overdue(all_day, now=datetime(2026, 12, 20, 23, 59)) is False
    assert is_overdue(all_day, now=datetime(2026, 12, 21, 0, 0)) is True
    assert due_moment(all_day) is None
    done = _task(3, "已做完", due=date(2026, 12, 1), at=time(9, 0), status="completed")
    assert is_overdue(done, now=datetime(2026, 12, 20, 12, 0)) is False

    day = date(2026, 12, 20)
    entry = entry_of(_task(1, "定时 09:30", due=day, at=time(9, 30)))
    assert entry is not None and (entry.clock, entry.exact) == ("09:30", True)
    entry = entry_of(_task(2, "全天-立即做", due=day, urgency="high"))
    assert entry is not None and (entry.clock, entry.exact) == ("09:00", False)

    legacy = [
        _task(1, "A", due=day, urgency="high", sort_order=0),
        _task(2, "B", due=day, urgency="high", sort_order=1),
    ]
    assert [item.clock for item in entries_on(legacy, day)] == ["09:00", "09:30"]

    mixed = [
        _task(1, "精确 09:00", due=day, at=time(9, 0), urgency="high", sort_order=0),
        _task(2, "大致 09:00", due=day, urgency="high", sort_order=1),
        _task(3, "精确 09:30", due=day, at=time(9, 30), sort_order=2),
    ]
    placed = {item.task.title: item.clock for item in entries_on(mixed, day)}
    assert placed == {"精确 09:00": "09:00", "精确 09:30": "09:30", "大致 09:00": "09:15"}
    assert unscheduled_count([timed, all_day]) == 0
    assert unscheduled_count([timed, _task(9, "不限期")]) == 1


def test_legacy_schema_upgrade_and_write_contract(tmp_path) -> None:
    """旧库补列 + 写入契约：老行 due_time 为 NULL，新行按分钟规整并在清空日期时清时刻。"""
    legacy_db = tmp_path / "legacy.db"
    conn = sqlite3.connect(legacy_db)
    conn.execute(
        "CREATE TABLE tasks ("
        "id INTEGER NOT NULL PRIMARY KEY, title VARCHAR(200) NOT NULL, "
        "importance VARCHAR NOT NULL, urgency VARCHAR NOT NULL, "
        "category VARCHAR NOT NULL, status VARCHAR NOT NULL, "
        "labels VARCHAR(1000) NOT NULL, note VARCHAR(2000) NOT NULL, "
        "sort_order INTEGER NOT NULL, due_date DATE, parent_id INTEGER, "
        "created_at DATETIME NOT NULL, updated_at DATETIME NOT NULL, "
        "completed_at DATETIME)"
    )
    conn.execute(
        "INSERT INTO tasks (id, title, importance, urgency, category, status, "
        "labels, note, sort_order, due_date, parent_id, created_at, updated_at, "
        "completed_at) VALUES (1, '旧任务', 'high', 'low', 'work', 'pending', '', '', 0, "
        "'2026-12-20', NULL, '2026-12-01 00:00:00', '2026-12-01 00:00:00', NULL)"
    )
    conn.commit()
    conn.close()

    database = SqliteDatabase(f"sqlite:///{legacy_db.as_posix()}")
    repository = SqliteTaskRepository(database)
    repository.initialize()
    old = repository.get(1)
    assert old is not None
    assert old.due_time is None
    assert old.due_date == date(2026, 12, 20)

    service = TaskServiceImpl(repository)
    created = service.create_task(
        TaskDraft(title="新任务", due_date=date(2026, 12, 20), due_time=time(9, 30, 45))
    )
    assert created.id is not None
    assert created.due_time == time(9, 30)
    reloaded = service.get_task(created.id)
    assert reloaded is not None and reloaded.due_time == time(9, 30)

    cleared = service.update_task(created.id, TaskChanges(due_date=None))
    assert cleared is not None
    assert (cleared.due_date, cleared.due_time) == (None, None)
    restored = service.update_task(
        created.id,
        TaskChanges(due_date=date(2027, 1, 2), due_time=time(7, 0)),
    )
    assert restored is not None
    assert (restored.due_date, restored.due_time) == (date(2027, 1, 2), time(7, 0))


def test_task_service_crud_filter_and_hierarchy(tmp_path) -> None:
    """业务服务：校验、搜索、子任务层级约束与删除级联。"""
    service = _service(tmp_path)
    with pytest.raises(InvalidTaskError, match="任务标题不能为空"):
        service.create_task(TaskDraft(title="   "))

    parent = service.create_task(
        TaskDraft(title="季度汇报", labels="客户, 本周", note="准备数据")
    )
    child = service.create_task(
        TaskDraft(title="收集数据", parent_id=parent.id, urgency="high")
    )
    assert child.parent_id == parent.id
    disabled = service.create_task(TaskDraft(title="已完成项", category="life"))
    assert disabled.id is not None
    service.set_status(disabled.id, "completed")

    found = service.filter_tasks(service.list_tasks(), search_query="客户")
    assert [task.id for task in found] == [parent.id]
    completed, total = service.task_stats(service.list_tasks())
    assert (completed, total) == (1, 3)

    with pytest.raises(InvalidTaskError, match="子任务下面不能再挂子任务"):
        service.create_task(TaskDraft(title="孙任务", parent_id=child.id))

    assert service.delete_task(parent.id) is True
    assert service.get_task(child.id) is None
    assert [task.id for task in service.list_tasks()] == [disabled.id]
