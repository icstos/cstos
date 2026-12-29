"""日程管理领域规则与持久化回归：纯函数规则表 + 宿主数据库仓储往返。"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

import pytest
from sqlalchemy import inspect, text

from cstos.infra.database import SqliteDatabase
from cstos.infra.schedule import SqliteScheduleRepository
from cstos.models.schedule.agenda import entries_on, entry_of, unscheduled_count
from cstos.models.schedule.due import (
    default_due_time,
    due_moment,
    is_overdue,
    minute_floor,
)
from cstos.models.schedule.errors import InvalidScheduleError
from cstos.models.schedule.schedule import Schedule
from cstos.models.schedule.state import ScheduleChanges, ScheduleDraft
from cstos.service.schedule import ScheduleServiceImpl
from cstos.view.schedule.formatting import (
    format_clock,
    format_datetime_label,
    format_due,
)


def _schedule(
    schedule_id: int,
    title: str,
    *,
    due: date | None = None,
    at: time | None = None,
    importance: str = "high",
    urgency: str = "low",
    status: str = "pending",
    sort_order: int = 0,
) -> Schedule:
    """造一条最小日程：只填断言关心的字段，其余走模型默认值。"""
    return Schedule(
        id=schedule_id,
        title=title,
        due_date=due,
        due_time=at,
        importance=importance,
        urgency=urgency,
        status=status,
        sort_order=sort_order,
    )


def _service(tmp_path) -> ScheduleServiceImpl:
    """在临时 SQLite 文件上装配日程仓储与服务。"""
    db_path = tmp_path / "schedule.db"
    database = SqliteDatabase(f"sqlite:///{db_path.as_posix()}")
    repository = SqliteScheduleRepository(database)
    service = ScheduleServiceImpl(repository)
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
    timed = _schedule(1, "定时", due=date(2026, 12, 20), at=time(9, 30))
    assert is_overdue(timed, now=datetime(2026, 12, 20, 9, 29)) is False
    assert is_overdue(timed, now=datetime(2026, 12, 20, 9, 30)) is False
    assert is_overdue(timed, now=datetime(2026, 12, 20, 9, 31)) is True
    assert due_moment(timed) == datetime(2026, 12, 20, 9, 30)
    all_day = _schedule(2, "全天", due=date(2026, 12, 20))
    assert is_overdue(all_day, now=datetime(2026, 12, 20, 23, 59)) is False
    assert is_overdue(all_day, now=datetime(2026, 12, 21, 0, 0)) is True
    assert due_moment(all_day) is None
    done = _schedule(3, "已做完", due=date(2026, 12, 1), at=time(9, 0), status="completed")
    assert is_overdue(done, now=datetime(2026, 12, 20, 12, 0)) is False

    day = date(2026, 12, 20)
    entry = entry_of(_schedule(1, "定时 09:30", due=day, at=time(9, 30)))
    assert entry is not None and (entry.clock, entry.exact) == ("09:30", True)
    entry = entry_of(_schedule(2, "全天-立即做", due=day, urgency="high"))
    assert entry is not None and (entry.clock, entry.exact) == ("09:00", False)

    all_day_schedules = [
        _schedule(1, "A", due=day, urgency="high", sort_order=0),
        _schedule(2, "B", due=day, urgency="high", sort_order=1),
    ]
    assert [item.clock for item in entries_on(all_day_schedules, day)] == ["09:00", "09:30"]

    mixed = [
        _schedule(1, "精确 09:00", due=day, at=time(9, 0), urgency="high", sort_order=0),
        _schedule(2, "大致 09:00", due=day, urgency="high", sort_order=1),
        _schedule(3, "精确 09:30", due=day, at=time(9, 30), sort_order=2),
    ]
    placed = {item.schedule.title: item.clock for item in entries_on(mixed, day)}
    assert placed == {"精确 09:00": "09:00", "精确 09:30": "09:30", "大致 09:00": "09:15"}
    assert unscheduled_count([timed, all_day]) == 0
    assert unscheduled_count([timed, _schedule(9, "不限期")]) == 1


def test_due_time_write_contract(tmp_path) -> None:
    """写入契约：时刻按分钟规整，清空日期时一并清掉时刻。"""
    service = _service(tmp_path)
    created = service.create_schedule(
        ScheduleDraft(title="新日程", due_date=date(2026, 12, 20), due_time=time(9, 30, 45))
    )
    assert created.id is not None
    assert created.due_time == time(9, 30)
    reloaded = service.get_schedule(created.id)
    assert reloaded is not None and reloaded.due_time == time(9, 30)

    cleared = service.update_schedule(created.id, ScheduleChanges(due_date=None))
    assert cleared is not None
    assert (cleared.due_date, cleared.due_time) == (None, None)
    restored = service.update_schedule(
        created.id,
        ScheduleChanges(due_date=date(2027, 1, 2), due_time=time(7, 0)),
    )
    assert restored is not None
    assert (restored.due_date, restored.due_time) == (date(2027, 1, 2), time(7, 0))


def test_schedule_service_crud_filter_and_hierarchy(tmp_path) -> None:
    """业务服务：校验、搜索、子日程层级约束与删除级联。"""
    service = _service(tmp_path)
    with pytest.raises(InvalidScheduleError, match="日程标题不能为空"):
        service.create_schedule(ScheduleDraft(title="   "))

    parent = service.create_schedule(
        ScheduleDraft(title="季度汇报", labels="客户, 本周", note="准备数据")
    )
    child = service.create_schedule(
        ScheduleDraft(title="收集数据", parent_id=parent.id, urgency="high")
    )
    assert child.parent_id == parent.id
    disabled = service.create_schedule(
        ScheduleDraft(title="已完成项", project="  旧项目  ")
    )
    assert disabled.id is not None
    assert disabled.project == "旧项目"
    service.set_status(disabled.id, "completed")

    found = service.filter_schedules(service.list_schedules(), search_query="客户")
    assert [schedule.id for schedule in found] == [parent.id]
    by_project = service.filter_schedules(service.list_schedules(), search_query="旧项目")
    assert [schedule.id for schedule in by_project] == [disabled.id]
    completed, total = service.schedule_stats(service.list_schedules())
    assert (completed, total) == (1, 3)

    with pytest.raises(InvalidScheduleError, match="子日程下面不能再挂子日程"):
        service.create_schedule(ScheduleDraft(title="孙日程", parent_id=child.id))

    assert service.delete_schedule(parent.id) is True
    assert service.get_schedule(child.id) is None
    assert [schedule.id for schedule in service.list_schedules()] == [disabled.id]


def test_view_model_refreshes_project_names_when_opening_form(tmp_path) -> None:
    """打开新建 / 编辑表单时刷新项目候选；读取失败沿用上一份快照。"""
    from cstos.viewmodel.schedule import ScheduleViewModelImpl

    class Catalog:
        """可控的项目目录替身。"""

        def __init__(self) -> None:
            self.names: tuple[str, ...] = ("旧项目",)
            self.fail = False

        def project_names(self) -> tuple[str, ...]:
            if self.fail:
                raise RuntimeError("项目台账暂不可用")
            return self.names

    catalog = Catalog()
    service = _service(tmp_path)
    created = service.create_schedule(ScheduleDraft(title="示例日程"))
    vm = ScheduleViewModelImpl(service, projects=catalog)
    vm.bootstrap()
    assert vm.view.project_names == ("旧项目",)

    catalog.names = ("新项目",)
    vm.open_add()
    assert vm.view.project_names == ("新项目",)

    catalog.fail = True
    vm.open_edit(created.id)
    assert vm.view.project_names == ("新项目",)


def test_schedule_project_roundtrip_and_update(tmp_path) -> None:
    """项目名可直接写入、局部更新与清空；空串表示未关联项目。"""
    service = _service(tmp_path)
    created = service.create_schedule(ScheduleDraft(title="联调排期"))
    assert created.project == ""
    assert created.id is not None

    updated = service.update_schedule(created.id, ScheduleChanges(project="  CSTOS  "))
    assert updated is not None and updated.project == "CSTOS"
    cleared = service.update_schedule(created.id, ScheduleChanges(project=""))
    assert cleared is not None and cleared.project == ""
    reloaded = service.get_schedule(created.id)
    assert reloaded is not None and reloaded.project == ""


def test_legacy_schedules_category_column_migrates_once(tmp_path) -> None:
    """已叫 ``schedules`` 的旧库同样做列迁移；重复执行幂等。"""
    from cstos.infra.database import migrate_schedule_project_column

    database = SqliteDatabase(f"sqlite:///{(tmp_path / 'legacy_schedules.db').as_posix()}")
    with database.engine.begin() as connection:
        connection.execute(
            text(
                "CREATE TABLE schedules ("
                "id INTEGER PRIMARY KEY, title VARCHAR(200) NOT NULL, "
                "category VARCHAR NOT NULL)"
            )
        )
        connection.execute(
            text(
                "INSERT INTO schedules (id, title, category) VALUES "
                "(1, '学习英语', 'study'), (2, '整理文档', '')"
            )
        )
        connection.execute(
            text("CREATE INDEX ix_schedules_category ON schedules (category)")
        )

    assert migrate_schedule_project_column(database.engine) is True
    assert migrate_schedule_project_column(database.engine) is False
    with database.engine.connect() as connection:
        rows = connection.execute(
            text("SELECT title, project FROM schedules ORDER BY id")
        ).all()
        indexes = {
            row[1]
            for row in connection.execute(text("PRAGMA index_list(schedules)"))
        }
    assert rows == [("学习英语", ""), ("整理文档", "")]
    assert "ix_schedules_project" in indexes
    assert "ix_schedules_category" not in indexes


def test_week_timeline_slots_cover_full_day() -> None:
    """周时间轴 19 段：00–06 一段、06:00–23:00 每小时一段，无缝覆盖 0–24 点。"""
    from cstos.models.schedule.agenda import (
        NIGHT_END_HOUR,
        WEEK_SLOTS,
        slot_for_hour,
    )

    assert NIGHT_END_HOUR == 6
    assert len(WEEK_SLOTS) == 19
    assert [slot.label for slot in WEEK_SLOTS[:3]] == ["00–06", "06:00", "07:00"]
    assert WEEK_SLOTS[-1].label == "23:00"
    assert (WEEK_SLOTS[0].start_hour, WEEK_SLOTS[0].end_hour) == (0, 6)
    assert WEEK_SLOTS[0].collapsed is True
    assert all(not slot.collapsed for slot in WEEK_SLOTS[1:])
    assert [slot.index for slot in WEEK_SLOTS] == list(range(19))

    # 首段从 0 点起，相邻两段首尾相接，最后一段收在 24 点
    assert WEEK_SLOTS[0].start_hour == 0
    for previous, current in zip(WEEK_SLOTS, WEEK_SLOTS[1:]):
        assert previous.end_hour == current.start_hour
    assert WEEK_SLOTS[-1].end_hour == 24

    assert slot_for_hour(0) is WEEK_SLOTS[0]
    assert slot_for_hour(5) is WEEK_SLOTS[0]
    assert slot_for_hour(6) is WEEK_SLOTS[1]
    assert slot_for_hour(9) is WEEK_SLOTS[4]
    assert slot_for_hour(23) is WEEK_SLOTS[-1]
    # 越界整点夹到两端，界面不因脏数据崩
    assert slot_for_hour(-1) is WEEK_SLOTS[0]
    assert slot_for_hour(30) is WEEK_SLOTS[-1]


def test_timeline_grid_places_entries_into_hour_rows() -> None:
    """周视图时间轴投影：每条日程落进所属时段格，同格多条保持既有顺序。"""
    from cstos.models.schedule.agenda import WEEK_SLOTS, timeline_grid, week_days

    monday = date(2026, 12, 21)
    tuesday = monday + timedelta(days=1)
    schedules = [
        _schedule(1, "凌晨整理", due=monday, at=time(3, 30)),
        _schedule(2, "六点晨跑", due=monday, at=time(6, 0)),
        _schedule(3, "九点评审", due=monday, at=time(9, 10)),
        _schedule(4, "九点半沟通", due=monday, at=time(9, 50)),
        _schedule(5, "周二夜里", due=tuesday, at=time(23, 45)),
    ]
    days = week_days(schedules, monday)
    grid = timeline_grid(days)

    assert len(grid) == len(WEEK_SLOTS) == 19
    assert all(len(row) == 7 for row in grid)
    assert [entry.schedule.title for entry in grid[0][0]] == ["凌晨整理"]
    assert [entry.schedule.title for entry in grid[1][0]] == ["六点晨跑"]
    # 09:10 与 09:50 同属 09:00 段（下标 4），按时刻先后排列
    assert [entry.schedule.title for entry in grid[4][0]] == [
        "九点评审",
        "九点半沟通",
    ]
    assert [entry.schedule.title for entry in grid[-1][1]] == ["周二夜里"]
    assert grid[0][1] == ()
    assert grid[2][0] == ()
    assert sum(len(cell) for row in grid for cell in row) == 5


def test_legacy_tasks_table_is_migrated_to_schedules(tmp_path) -> None:
    """既有库的 ``tasks`` 表原样改名为 ``schedules``：数据与列都保留。"""
    database = SqliteDatabase(f"sqlite:///{(tmp_path / 'legacy.db').as_posix()}")
    with database.engine.begin() as connection:
        connection.execute(
            text(
                "CREATE TABLE tasks ("
                "id INTEGER PRIMARY KEY, title VARCHAR(200) NOT NULL, "
                "importance VARCHAR NOT NULL, urgency VARCHAR NOT NULL, "
                "category VARCHAR NOT NULL, status VARCHAR NOT NULL, "
                "labels VARCHAR(1000) NOT NULL, note VARCHAR(2000) NOT NULL, "
                "sort_order INTEGER NOT NULL, due_date DATE, due_time TIME, "
                "parent_id INTEGER, created_at DATETIME NOT NULL, "
                "updated_at DATETIME NOT NULL, completed_at DATETIME)"
            )
        )
        connection.execute(
            text(
                "INSERT INTO tasks (id, title, importance, urgency, category, status, "
                "labels, note, sort_order, due_date, created_at, updated_at) VALUES "
                "(1, '旧表日程', 'high', 'low', 'work', 'pending', '', '', 0, "
                "'2026-12-20', '2026-12-01 00:00:00', '2026-12-01 00:00:00')"
            )
        )

    repository = SqliteScheduleRepository(database)
    repository.initialize()
    repository.initialize()  # 幂等

    migrated = repository.list()
    assert [item.title for item in migrated] == ["旧表日程"]
    assert migrated[0].due_date == date(2026, 12, 20)
    # 旧分类列迁为项目列，旧枚举值（work / study / life）清空为未指定
    assert migrated[0].project == ""
    columns = {
        column["name"] for column in inspect(database.engine).get_columns("schedules")
    }
    assert "project" in columns
    assert "category" not in columns
    tables = set(inspect(database.engine).get_table_names())
    assert "schedules" in tables
    assert "tasks" not in tables


def test_legacy_table_migration_runs_before_host_create_all(tmp_path) -> None:
    """宿主 ``initialize`` 在建表前迁移旧表，不会被一张空的新表挡住。"""
    database = SqliteDatabase(f"sqlite:///{(tmp_path / 'host.db').as_posix()}")
    with database.engine.begin() as connection:
        connection.execute(
            text(
                "CREATE TABLE tasks (id INTEGER PRIMARY KEY, title VARCHAR(200) NOT NULL)"
            )
        )
        connection.execute(text("INSERT INTO tasks (id, title) VALUES (1, '保留')"))

    database.initialize(lambda session: None)
    database.initialize(lambda session: None)  # 幂等

    with database.engine.connect() as connection:
        rows = connection.execute(text("SELECT title FROM schedules")).all()
    assert [row[0] for row in rows] == ["保留"]
