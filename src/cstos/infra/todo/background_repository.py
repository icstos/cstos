"""后台任务持久化实现：任务表、运行记录表与幂等建表。

与任务表共用宿主共享的 SQLite 数据库与引擎（由 :class:`SqliteDatabase` 统一管理）。
两张表通过 SQLModel 的 metadata 一起创建：``background_jobs`` 存自定义调度任务，
``background_runs`` 存每一次执行的结果摘要，应用重启后任务与历史都还在。
"""
from __future__ import annotations

from datetime import UTC, datetime

from sqlmodel import SQLModel, delete, select

from cstos.infra.database import SqliteDatabase
from cstos.infra.todo.ports import BackgroundRepository
from cstos.models.todo.background import (
    BackgroundJob,
    BackgroundJobChanges,
    BackgroundJobDraft,
    BackgroundRun,
)

__all__ = ["SqliteBackgroundRepository"]


def _utc_now() -> datetime:
    """带 UTC 时区的当前时间。"""
    return datetime.now(UTC)


class SqliteBackgroundRepository(BackgroundRepository):
    """基于 SQLModel + 宿主 SQLite 数据库的后台任务仓储实现。"""

    def __init__(self, database: SqliteDatabase) -> None:
        self._db = database

    def initialize(self) -> None:
        """建表（幂等）；首次运行同时创建任务表与运行记录表。"""
        SQLModel.metadata.create_all(self._db.engine)

    def list_jobs(self) -> list[BackgroundJob]:
        """返回全部后台任务（最近创建的在前）。"""
        with self._db.transaction() as session:
            rows = session.exec(
                select(BackgroundJob).order_by(
                    BackgroundJob.created_at.desc(), BackgroundJob.id.desc()
                )
            ).all()
            return list(rows)

    def get_job(self, job_id: int) -> BackgroundJob | None:
        """按 id 取后台任务。"""
        with self._db.transaction() as session:
            return session.get(BackgroundJob, job_id)

    def create_job(self, draft: BackgroundJobDraft) -> BackgroundJob:
        """新建后台任务并落库。"""
        with self._db.transaction() as session:
            job = BackgroundJob(
                name=draft.name,
                kind=draft.kind,
                schedule_kind=draft.schedule_kind,
                interval_value=draft.interval_value,
                interval_unit=draft.interval_unit,
                daily_time=draft.daily_time,
                run_at=draft.run_at,
                message=draft.message,
                script_path=draft.script_path,
                script_args=draft.script_args,
            )
            session.add(job)
            session.commit()
            session.refresh(job)
            return job

    def update_job(
        self, job_id: int, changes: BackgroundJobChanges
    ) -> BackgroundJob | None:
        """局部更新后台任务；字段不存在时跳过，任务不存在返回 ``None``。"""
        with self._db.transaction() as session:
            job = session.get(BackgroundJob, job_id)
            if job is None:
                return None
            for key, value in changes.items():
                if not hasattr(job, key):
                    continue
                setattr(job, key, value)
            job.updated_at = _utc_now()
            session.add(job)
            session.commit()
            session.refresh(job)
            return job

    def delete_job(self, job_id: int) -> bool:
        """删除任务及其全部运行记录（同一事务）。"""
        with self._db.transaction() as session:
            job = session.get(BackgroundJob, job_id)
            if job is None:
                return False
            session.exec(delete(BackgroundRun).where(BackgroundRun.job_id == job_id))
            session.delete(job)
            return True

    def create_run(self, run: BackgroundRun) -> BackgroundRun:
        """追加一条运行记录。"""
        with self._db.transaction() as session:
            session.add(run)
            session.commit()
            session.refresh(run)
            return run

    def list_runs(
        self, job_id: int | None = None, limit: int = 20
    ) -> list[BackgroundRun]:
        """按开始时间倒序返回运行记录。"""
        with self._db.transaction() as session:
            statement = select(BackgroundRun)
            if job_id is not None:
                statement = statement.where(BackgroundRun.job_id == job_id)
            statement = statement.order_by(
                BackgroundRun.started_at.desc(), BackgroundRun.id.desc()
            ).limit(max(1, limit))
            return list(session.exec(statement).all())

    def dispose(self) -> None:
        """释放资源（空操作）：连接池归宿主数据库所有，仓储不单独关闭共享引擎。"""
        return