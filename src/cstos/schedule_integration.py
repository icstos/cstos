"""日程管理子系统的组合根：按五层架构在宿主数据库上装配服务与视图模型。

本模块与 :mod:`cstos.container` 同属进程启动期的连线职责（不在五层业务包内），
是唯一认识日程管理具体实现的地方。日志经标准库 ``logging`` 输出到宿主已配置的
处理器；数据表与数据并入宿主共享的 SQLite 数据库，由宿主统一的 SQLModel 元数据
创建，不再自建数据库文件或连接池。

每个窗口会话调用 :meth:`ScheduleApplication.create_view_model` 得到独立的视图模型与
后台调度器；服务层按依赖倒置注入仓储与调度网关，业务代码不认识 SQLite / APScheduler。
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

from cstos.infra.database import SqliteDatabase
from cstos.infra.schedule import (
    ApschedulerGateway,
    SqliteBackgroundRepository,
    SqliteScheduleRepository,
)
from cstos.service.schedule import BackgroundServiceImpl, ScheduleServiceImpl
from cstos.viewmodel.schedule import ScheduleViewModelImpl

__all__ = ["ScheduleApplication", "build_application"]


@dataclass(frozen=True, slots=True)
class ScheduleApplication:
    """装配完成的日程管理子系统；日程服务无状态可复用，视图模型每会话独立创建。"""

    database: SqliteDatabase
    schedules: ScheduleServiceImpl

    def create_view_model(
        self,
        loop: asyncio.AbstractEventLoop | None = None,
    ) -> ScheduleViewModelImpl:
        """为一次窗口会话创建独立的视图模型与后台调度服务。

        Args:
            loop: 页面事件循环；传入后立即启动后台调度器并恢复持久化日程，
                ``None`` 时只装配不启动调度（便于无界面测试）。

        Returns:
            已完成首帧数据装载的视图模型。
        """
        background = BackgroundServiceImpl(
            SqliteBackgroundRepository(self.database),
            ApschedulerGateway(),
        )
        background.initialize()
        view_model = ScheduleViewModelImpl(self.schedules, background=background)
        view_model.bootstrap()
        if loop is not None:
            view_model.start_background(loop)
        return view_model


def build_application(database: SqliteDatabase) -> ScheduleApplication:
    """在宿主已初始化的数据库上装配日程管理子系统。

    Args:
        database: 宿主共享的数据库门面；日程与后台任务表已随宿主建表流程创建。

    Returns:
        可直接创建视图模型的日程管理应用对象。
    """
    repository = SqliteScheduleRepository(database)
    schedules = ScheduleServiceImpl(repository)
    schedules.initialize()
    return ScheduleApplication(database=database, schedules=schedules)
