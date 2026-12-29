"""视图模型层统一出口：日程管理视图模型契约、实现与纯 Python 基类。"""
from __future__ import annotations

from cstos.viewmodel.schedule.base import ViewModel
from cstos.viewmodel.schedule.ports import ScheduleViewModel
from cstos.viewmodel.schedule.schedule_vm import ScheduleViewModelImpl

__all__ = ["ScheduleViewModel", "ScheduleViewModelImpl", "ViewModel"]
