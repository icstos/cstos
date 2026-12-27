"""任务持久化实现：把数据库技术细节挡在 :class:`TaskRepository` 之后。

数据表由宿主共享的 SQLite 数据库与 SQLModel 元数据统一管理，引擎、会话与事务
来自宿主 :class:`SqliteDatabase`；本模块不感知数据库文件位置。
"""
from __future__ import annotations

from sqlmodel import SQLModel, func, select

from cstos.infra.database import SqliteDatabase
from cstos.infra.todo.ports import TaskRepository
from cstos.models.todo.clock import utc_now
from cstos.models.todo.enums import TaskStatus
from cstos.models.todo.state import TaskChanges, TaskDraft
from cstos.models.todo.task import Task

__all__ = ["SqliteTaskRepository"]

#: 允许被显式改成 ``None`` 的列：截止日（不限期）、截止时刻（全天）与父任务（独立任务）。
_NULLABLE = frozenset({"due_date", "due_time", "parent_id"})


class SqliteTaskRepository(TaskRepository):
    """基于 SQLModel + 宿主 SQLite 数据库的任务仓储实现。"""

    def __init__(self, database: SqliteDatabase) -> None:
        self._db = database

    def initialize(self) -> None:
        """建表（幂等）。"""
        SQLModel.metadata.create_all(self._db.engine)

    def list(self) -> list[Task]:
        """按 ``sort_order`` 升序返回全部任务。"""
        with self._db.transaction() as session:
            rows = session.exec(select(Task).order_by(Task.sort_order.asc())).all()
            # 载入内存后立即关闭 session，避免延迟加载问题。
            return list(rows)

    def get(self, task_id: int) -> Task | None:
        """按 id 取任务。"""
        with self._db.transaction() as session:
            return session.get(Task, task_id)

    def create(self, draft: TaskDraft) -> Task:
        """新建任务，排到当前最前。"""
        with self._db.transaction() as session:
            min_order: int | None = session.exec(select(func.min(Task.sort_order))).one()
            sort_order = (min_order - 1) if min_order is not None else 0
            task = Task(
                title=draft.title,
                importance=draft.importance,
                urgency=draft.urgency,
                category=draft.category,
                note=draft.note,
                labels=draft.labels,
                due_date=draft.due_date,
                due_time=draft.due_time,
                parent_id=draft.parent_id,
                sort_order=sort_order,
            )
            session.add(task)
            session.commit()
            session.refresh(task)
            return task

    def update(self, task_id: int, changes: TaskChanges) -> Task | None:
        """局部更新任务字段。"""
        with self._db.transaction() as session:
            task = session.get(Task, task_id)
            if task is None:
                return None
            for key, value in changes.items():
                # 允许改成 None 的只有三个“清空有意义”的字段：截止日（不限期）、
                # 截止时刻（回到全天）、父任务（提升为独立任务）。其余字段的 None
                # 一律当作“没改”。完成态不走这里 —— 它要连带 ``completed_at``。
                if value is None and key not in _NULLABLE:
                    continue
                setattr(task, key, value)
            task.updated_at = utc_now()
            session.add(task)
            session.commit()
            session.refresh(task)
            return task

    def set_status(self, task_id: int, status: str) -> Task | None:
        """写入完成态，并同步维护 ``completed_at``。

        完成时刻只在**真正完成的那一刻**发生一次：已经是完成态再写一次完成，
        不会把时间刷新成"刚刚"（日历里的绿色条目就不该无故往前跳）。
        """
        with self._db.transaction() as session:
            task = session.get(Task, task_id)
            if task is None:
                return None
            now = utc_now()
            if status == TaskStatus.COMPLETED.value:
                if task.completed_at is None:
                    task.completed_at = now
            else:
                task.completed_at = None
            task.status = status
            task.updated_at = now
            session.add(task)
            # 不能在这里 refresh()：它会用库里的旧值覆盖刚改的 status，
            # 而提交发生在 session_scope 退出时 —— 结果就是勾选永远不落库。
            return task

    def delete(self, task_id: int) -> bool:
        """删除任务；它下面的子任务一并删除（同一个事务）。

        一次事务而不是"先删子再删父"两次往返：中途失败不会留下没有父任务的孤儿。
        """
        with self._db.transaction() as session:
            task = session.get(Task, task_id)
            if task is None:
                return False
            children = session.exec(select(Task).where(Task.parent_id == task_id)).all()
            for child in children:
                session.delete(child)
            if children:
                # 宿主启用了 PRAGMA foreign_keys=ON，必须先让子任务的 DELETE 落库，
                # 否则同一次 flush 里父任务可能先被删除而触发外键约束失败。
                session.flush()
            session.delete(task)
            return True

    def reorder(self, ordered_ids: list[int]) -> None:
        """按 id 列表持久化排序。"""
        with self._db.transaction() as session:
            id_to_order = {task_id: index for index, task_id in enumerate(ordered_ids)}
            rows = session.exec(select(Task).where(Task.id.in_(ordered_ids))).all()
            for task in rows:
                task.sort_order = id_to_order[task.id]
                task.updated_at = utc_now()
                session.add(task)