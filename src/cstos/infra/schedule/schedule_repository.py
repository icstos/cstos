"""日程持久化实现：把数据库技术细节挡在 :class:`ScheduleRepository` 之后。

数据表由宿主共享的 SQLite 数据库与 SQLModel 元数据统一管理，引擎、会话与事务
来自宿主 :class:`SqliteDatabase`；本模块不感知数据库文件位置。
"""
from __future__ import annotations

from sqlmodel import SQLModel, func, select

from cstos.infra.database import (
    SqliteDatabase,
    migrate_schedule_project_column,
    rename_legacy_tables,
)
from cstos.infra.schedule.ports import ScheduleRepository
from cstos.models.schedule.clock import utc_now
from cstos.models.schedule.enums import ScheduleStatus
from cstos.models.schedule.schedule import Schedule
from cstos.models.schedule.state import ScheduleChanges, ScheduleDraft

__all__ = ["SqliteScheduleRepository"]

#: 允许被显式改成 ``None`` 的列：截止日（不限期）、截止时刻（全天）与父日程（独立日程）。
_NULLABLE = frozenset({"due_date", "due_time", "parent_id"})


class SqliteScheduleRepository(ScheduleRepository):
    """基于 SQLModel + 宿主 SQLite 数据库的日程仓储实现。"""

    def __init__(self, database: SqliteDatabase) -> None:
        self._db = database

    def initialize(self) -> None:
        """迁移历史表名与列名并建表（幂等）。"""
        rename_legacy_tables(self._db.engine)
        migrate_schedule_project_column(self._db.engine)
        SQLModel.metadata.create_all(self._db.engine)

    def list(self) -> list[Schedule]:
        """按 ``sort_order`` 升序返回全部日程。"""
        with self._db.transaction() as session:
            rows = session.exec(select(Schedule).order_by(Schedule.sort_order.asc())).all()
            # 载入内存后立即关闭 session，避免延迟加载问题。
            return list(rows)

    def get(self, schedule_id: int) -> Schedule | None:
        """按 id 取日程。"""
        with self._db.transaction() as session:
            return session.get(Schedule, schedule_id)

    def create(self, draft: ScheduleDraft) -> Schedule:
        """新建日程，排到当前最前。"""
        with self._db.transaction() as session:
            min_order: int | None = session.exec(select(func.min(Schedule.sort_order))).one()
            sort_order = (min_order - 1) if min_order is not None else 0
            schedule = Schedule(
                title=draft.title,
                importance=draft.importance,
                urgency=draft.urgency,
                project=draft.project,
                note=draft.note,
                labels=draft.labels,
                due_date=draft.due_date,
                due_time=draft.due_time,
                parent_id=draft.parent_id,
                sort_order=sort_order,
            )
            session.add(schedule)
            session.commit()
            session.refresh(schedule)
            return schedule

    def update(self, schedule_id: int, changes: ScheduleChanges) -> Schedule | None:
        """局部更新日程字段。"""
        with self._db.transaction() as session:
            schedule = session.get(Schedule, schedule_id)
            if schedule is None:
                return None
            for key, value in changes.items():
                # 允许改成 None 的只有三个“清空有意义”的字段：截止日（不限期）、
                # 截止时刻（回到全天）、父日程（提升为独立日程）。其余字段的 None
                # 一律当作“没改”。完成态不走这里 —— 它要连带 ``completed_at``。
                if value is None and key not in _NULLABLE:
                    continue
                setattr(schedule, key, value)
            schedule.updated_at = utc_now()
            session.add(schedule)
            session.commit()
            session.refresh(schedule)
            return schedule

    def set_status(self, schedule_id: int, status: str) -> Schedule | None:
        """写入完成态，并同步维护 ``completed_at``。

        完成时刻只在**真正完成的那一刻**发生一次：已经是完成态再写一次完成，
        不会把时间刷新成"刚刚"（日历里的绿色条目就不该无故往前跳）。
        """
        with self._db.transaction() as session:
            schedule = session.get(Schedule, schedule_id)
            if schedule is None:
                return None
            now = utc_now()
            if status == ScheduleStatus.COMPLETED.value:
                if schedule.completed_at is None:
                    schedule.completed_at = now
            else:
                schedule.completed_at = None
            schedule.status = status
            schedule.updated_at = now
            session.add(schedule)
            # 不能在这里 refresh()：它会用库里的旧值覆盖刚改的 status，
            # 而提交发生在 session_scope 退出时 —— 结果就是勾选永远不落库。
            return schedule

    def delete(self, schedule_id: int) -> bool:
        """删除日程；它下面的子日程一并删除（同一个事务）。

        一次事务而不是"先删子再删父"两次往返：中途失败不会留下没有父日程的孤儿。
        """
        with self._db.transaction() as session:
            schedule = session.get(Schedule, schedule_id)
            if schedule is None:
                return False
            children = session.exec(select(Schedule).where(Schedule.parent_id == schedule_id)).all()
            for child in children:
                session.delete(child)
            if children:
                # 宿主启用了 PRAGMA foreign_keys=ON，必须先让子日程的 DELETE 落库，
                # 否则同一次 flush 里父日程可能先被删除而触发外键约束失败。
                session.flush()
            session.delete(schedule)
            return True

    def reorder(self, ordered_ids: list[int]) -> None:
        """按 id 列表持久化排序。"""
        with self._db.transaction() as session:
            id_to_order = {schedule_id: index for index, schedule_id in enumerate(ordered_ids)}
            rows = session.exec(select(Schedule).where(Schedule.id.in_(ordered_ids))).all()
            for schedule in rows:
                schedule.sort_order = id_to_order[schedule.id]
                schedule.updated_at = utc_now()
                session.add(schedule)