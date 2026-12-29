"""基础设施层对外暴露的抽象接口。

服务层只依赖这里的 ``Protocol``，不认识 SQLite、会话或事务细节。组合根注入
具体实现，因此换数据库只需替换实现，业务代码一行不动。

接口只描述"能做什么"；返回的一律是 models 层的 :class:`~cstos.models.schedule.schedule.Schedule`。
"""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Protocol, runtime_checkable

from cstos.models.schedule.background import (
    BackgroundJob,
    BackgroundJobChanges,
    BackgroundJobDraft,
    BackgroundRun,
    JobScheduleSpec,
)
from cstos.models.schedule.schedule import Schedule
from cstos.models.schedule.state import ScheduleChanges, ScheduleDraft

__all__ = ["BackgroundRepository", "SchedulerGateway", "ScheduleRepository"]


@runtime_checkable
class ScheduleRepository(Protocol):
    """日程持久化端口：实现内部自行管理事务与连接。"""

    def initialize(self) -> None:
        """建表（幂等）。"""

    def list(self) -> list[Schedule]:
        """按 ``sort_order`` 升序返回全部日程。"""

    def get(self, schedule_id: int) -> Schedule | None:
        """按 id 取日程；不存在返回 ``None``。"""

    def create(self, draft: ScheduleDraft) -> Schedule:
        """新建日程并置于列表最前。"""

    def update(self, schedule_id: int, changes: ScheduleChanges) -> Schedule | None:
        """局部更新；日程不存在返回 ``None``。"""

    def set_status(self, schedule_id: int, status: str) -> Schedule | None:
        """写入完成态，并同步维护完成时刻（单次数据库往返）。"""

    def delete(self, schedule_id: int) -> bool:
        """删除日程；日程不存在返回 ``False``。"""

    def reorder(self, ordered_ids: list[int]) -> None:
        """按 id 顺序持久化排序。"""


@runtime_checkable
class BackgroundRepository(Protocol):
    """后台任务与运行记录的持久化端口。"""

    def initialize(self) -> None:
        """建表（幂等）。"""

    def list_jobs(self) -> list[BackgroundJob]:
        """返回全部后台任务（最近创建在前）。"""

    def get_job(self, job_id: int) -> BackgroundJob | None:
        """按 id 取后台任务。"""

    def create_job(self, draft: BackgroundJobDraft) -> BackgroundJob:
        """新建后台任务。"""

    def update_job(
        self, job_id: int, changes: BackgroundJobChanges
    ) -> BackgroundJob | None:
        """局部更新后台任务并刷新 ``updated_at``。"""

    def delete_job(self, job_id: int) -> bool:
        """删除后台任务及其运行记录；不存在返回 ``False``。"""

    def create_run(self, run: BackgroundRun) -> BackgroundRun:
        """追加一条运行记录。"""

    def list_runs(self, job_id: int | None = None, limit: int = 20) -> list[BackgroundRun]:
        """按时间倒序返回运行记录；``job_id`` 为空时返回全局最近记录。"""


@runtime_checkable
class SchedulerGateway(Protocol):
    """异步调度器端口：由 APScheduler 适配器实现，业务层不认识具体调度库。"""

    @property
    def running(self) -> bool:
        """调度器是否已启动。"""

    def start(self, loop: asyncio.AbstractEventLoop) -> None:
        """绑定事件循环并启动调度器（幂等）。"""

    def add_job(
        self,
        job_id: int,
        spec: JobScheduleSpec,
        callback: Callable[[], Awaitable[None]],
    ) -> None:
        """按规则注册一个异步回调日程；同 id 会覆盖旧规则。"""

    def remove_job(self, job_id: int) -> None:
        """移除日程（不存在时静默忽略）。"""

    def pause_job(self, job_id: int) -> None:
        """暂停日程（不存在时静默忽略）。"""

    def resume_job(self, job_id: int) -> None:
        """恢复日程（不存在时静默忽略）。"""

    def next_run_time(self, job_id: int) -> datetime | None:
        """下一次触发时刻（本地 naive）；暂停 / 已移除返回 ``None``。"""

    def shutdown(self) -> None:
        """停止调度器并释放定时器（幂等）。"""
