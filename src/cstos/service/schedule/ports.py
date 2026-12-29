"""服务层对外暴露的抽象接口。

视图模型只依赖这里的 ``Protocol``，因此业务编排可以脱离 SQLite 与 UI 单独测试。
"""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from datetime import datetime
from typing import Protocol, runtime_checkable

from cstos.models.schedule.background import (
    BackgroundEvent,
    BackgroundJob,
    BackgroundJobDraft,
    BackgroundRun,
)
from cstos.models.schedule.schedule import Schedule
from cstos.models.schedule.state import ScheduleChanges, ScheduleDraft

__all__ = ["BackgroundService", "ProjectCatalog", "RefreshAction", "ScheduleService"]

#: 周期数据刷新动作：返回一句完成摘要（也允许是异步实现）。
type RefreshAction = Callable[[], str | Awaitable[str]]


@runtime_checkable
class ProjectCatalog(Protocol):
    """「项目」下拉的数据源：项目管理台账里的项目名称。"""

    def project_names(self) -> tuple[str, ...]:
        """返回全部项目名称（去重、按名称排序；无项目时为空元组）。"""


@runtime_checkable
class ScheduleService(Protocol):
    """日程业务服务：CRUD 编排 + 查询投影。"""

    def initialize(self) -> None:
        """初始化底层存储（幂等）。"""

    def list_schedules(self) -> list[Schedule]:
        """返回全部日程，顺序由仓储决定。"""

    def get_schedule(self, schedule_id: int) -> Schedule | None:
        """按 id 取日程。"""

    def create_schedule(self, draft: ScheduleDraft) -> Schedule:
        """校验并新建日程；标题为空抛 :class:`InvalidScheduleError`。"""

    def update_schedule(self, schedule_id: int, changes: ScheduleChanges) -> Schedule | None:
        """校验并局部更新日程。"""

    def set_status(self, schedule_id: int, status: str) -> Schedule | None:
        """写入完成态（连带完成时刻）。"""

    def delete_schedule(self, schedule_id: int) -> bool:
        """删除日程。"""

    def reorder_schedules(self, ordered_ids: list[int]) -> None:
        """持久化日程顺序。"""

    def filter_schedules(
        self,
        schedules: Sequence[Schedule],
        *,
        status: str = "all",
        focus_mode: bool = False,
        search_query: str = "",
    ) -> list[Schedule]:
        """按专注模式 / 状态 / 关键词筛选，保留既有顺序。"""

    def schedule_stats(self, schedules: Sequence[Schedule]) -> tuple[int, int]:
        """返回 ``(已完成数, 总数)``。"""


@runtime_checkable
class BackgroundService(Protocol):
    """后台任务服务：持久化、调度、执行、通知与生命周期。"""

    @property
    def ready(self) -> bool:
        """调度器是否已启动并可以接收新日程。"""

    def initialize(self) -> None:
        """初始化持久化存储（幂等）。"""

    def bind_listener(self, listener: Callable[[BackgroundEvent], None] | None) -> None:
        """绑定唯一事件监听者；传 ``None`` 解绑。"""

    def set_refresh_action(self, action: RefreshAction | None) -> None:
        """注册周期刷新要调用的数据重载动作。"""

    def start(self, loop: asyncio.AbstractEventLoop) -> None:
        """绑定事件循环、启动调度器并恢复持久化日程。"""

    def shutdown(self) -> None:
        """停止调度器、取消运行中的日程并清理子进程（幂等）。"""

    def list_jobs(self) -> list[BackgroundJob]:
        """返回全部后台任务。"""

    def get_job(self, job_id: int) -> BackgroundJob | None:
        """按 id 取后台任务。"""

    def add_job(self, draft: BackgroundJobDraft) -> BackgroundJob:
        """校验并新建后台任务，随后按规则注册到调度器。"""

    def delete_job(self, job_id: int) -> bool:
        """删除日程、停止调度并清掉运行记录。"""

    def pause_job(self, job_id: int) -> BackgroundJob | None:
        """暂停日程（持久化暂停态）。"""

    def resume_job(self, job_id: int) -> BackgroundJob | None:
        """恢复日程（重新排期）。"""

    def run_now(self, job_id: int) -> bool:
        """立刻手动执行一次（不改变原有调度）；已在运行返回 ``False``。"""

    def list_runs(self, job_id: int | None = None, limit: int = 20) -> list[BackgroundRun]:
        """按时间倒序返回运行记录。"""

    def next_run(self, job_id: int) -> datetime | None:
        """下一次触发时刻（本地 naive）；未排期返回 ``None``。"""
