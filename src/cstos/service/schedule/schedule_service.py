"""日程业务服务：编排仓储调用，承载校验、筛选与统计规则。

不认识 SQLite，也不认识任何控件：构造时只拿到 :class:`~cstos.infra.schedule.ports.ScheduleRepository`
抽象。搜索命中的文案来自 :mod:`cstos.models.schedule.constants` —— 与界面文案同源，避免"看得见却
搜不到"的漂移；四象限的判定只在 :mod:`cstos.models.schedule.quadrant` 里有一份。
"""
from __future__ import annotations

from collections.abc import Sequence
from datetime import date, time

from cstos.infra.schedule.ports import ScheduleRepository
from cstos.models.schedule.constants import (
    CATEGORY_LABEL,
    IMPORTANCE_LABEL,
    QUADRANT_LABEL,
    URGENCY_LABEL,
)
from cstos.models.schedule.due import minute_floor
from cstos.models.schedule.enums import Category, FilterStatus, ScheduleStatus
from cstos.models.schedule.errors import InvalidScheduleError
from cstos.models.schedule.hierarchy import nest_refusal, parent_refusal
from cstos.models.schedule.quadrant import Level, Quadrant
from cstos.models.schedule.schedule import Schedule
from cstos.models.schedule.state import ScheduleChanges, ScheduleDraft
from cstos.service.schedule.ports import ScheduleService

__all__ = ["ScheduleServiceImpl"]

_TEXT_FIELDS = ("title", "note", "labels")


def _cleaned_due(
    due_date: date | None, due_time: time | None
) -> tuple[date | None, time | None]:
    """规整截止时间的两个字段，守住不变量：

    * 时刻只保留到分钟（秒与微秒清零）—— 写入契约就是“至分钟级”；
    * 没有日期就没有时刻：``due_date`` 为空时 ``due_time`` 一律归 ``None``。
    """
    if due_date is None:
        return None, None
    return due_date, minute_floor(due_time)


def _matches_search(schedule: Schedule, query: str) -> bool:
    """在标题、备注、标签、分类与两个维度（含象限名）中模糊匹配（不区分大小写）。"""
    needle = query.strip().lower()
    if not needle:
        return True
    haystack = " ".join(
        (
            schedule.title,
            schedule.note,
            schedule.labels,
            CATEGORY_LABEL.get(schedule.category, ""),
            IMPORTANCE_LABEL.get(schedule.importance, ""),
            URGENCY_LABEL.get(schedule.urgency, ""),
            QUADRANT_LABEL.get(schedule.quadrant.value, ""),
        )
    ).lower()
    return needle in haystack


class ScheduleServiceImpl(ScheduleService):
    """默认业务实现。无状态，可跨会话复用。"""

    def __init__(self, repository: ScheduleRepository) -> None:
        self._repo = repository

    def initialize(self) -> None:
        """初始化底层存储。"""
        self._repo.initialize()

    def list_schedules(self) -> list[Schedule]:
        """返回全部日程。"""
        return self._repo.list()

    def get_schedule(self, schedule_id: int) -> Schedule | None:
        """按 id 取日程。"""
        return self._repo.get(schedule_id)

    def create_schedule(self, draft: ScheduleDraft) -> Schedule:
        """校验并新建日程。"""
        due_date, due_time = _cleaned_due(draft.due_date, draft.due_time)
        cleaned = ScheduleDraft(
            title=draft.title.strip(),
            importance=draft.importance or Level.HIGH.value,
            urgency=draft.urgency or Level.LOW.value,
            category=draft.category or Category.WORK.value,
            note=draft.note.strip(),
            labels=draft.labels.strip(),
            due_date=due_date,
            due_time=due_time,
            parent_id=draft.parent_id,
        )
        if not cleaned.title:
            raise InvalidScheduleError("日程标题不能为空")
        # 子日程只能挂一层：挂在子日程下面的请求在这里就被挡住，界面照常给一句人话。
        refusal = parent_refusal(self._repo.list(), cleaned.parent_id)
        if refusal is not None:
            raise InvalidScheduleError(refusal)
        return self._repo.create(cleaned)

    def update_schedule(self, schedule_id: int, changes: ScheduleChanges) -> Schedule | None:
        """校验并局部更新日程。"""
        cleaned: ScheduleChanges = dict(changes)
        for key in _TEXT_FIELDS:
            value = cleaned.get(key)
            if isinstance(value, str):
                cleaned[key] = value.strip()  # type: ignore[literal-required]
        if "title" in cleaned and not cleaned["title"]:
            raise InvalidScheduleError("日程标题不能为空")
        if "parent_id" in cleaned:
            refusal = nest_refusal(self._repo.list(), schedule_id, cleaned["parent_id"])
            if refusal is not None:
                raise InvalidScheduleError(refusal)
        if "due_date" in cleaned or "due_time" in cleaned:
            # 局部更新可能只带两个字段中的一个：拿库里现存的另一个补齐再规整，
            # 清掉日期时顺带把时刻也收掉，不留下“有时刻没日期”的脏数据。
            existing = self._repo.get(schedule_id)
            if existing is None:
                return None
            date_value = cleaned.get("due_date", existing.due_date)
            time_value = cleaned.get("due_time", existing.due_time)
            date_value, time_value = _cleaned_due(date_value, time_value)
            if "due_date" in cleaned:
                cleaned["due_date"] = date_value
            if "due_time" in cleaned or time_value != existing.due_time:
                cleaned["due_time"] = time_value
        return self._repo.update(schedule_id, cleaned)

    def set_status(self, schedule_id: int, status: str) -> Schedule | None:
        """写入完成态；完成时刻由仓储层在同一事务里维护。"""
        return self._repo.set_status(schedule_id, status)

    def delete_schedule(self, schedule_id: int) -> bool:
        """删除日程。"""
        return self._repo.delete(schedule_id)

    def reorder_schedules(self, ordered_ids: list[int]) -> None:
        """持久化日程顺序。"""
        self._repo.reorder(ordered_ids)

    def filter_schedules(
        self,
        schedules: Sequence[Schedule],
        *,
        category: str = "all",
        status: str = "all",
        focus_mode: bool = False,
        search_query: str = "",
    ) -> list[Schedule]:
        """按专注模式 / 分类 / 状态 / 关键词筛选，保留用户自定义排序。"""
        if focus_mode:
            # 专注 = 只留"重要且紧急"的未完成日程，也就是第一象限
            filtered = [
                schedule
                for schedule in schedules
                if schedule.quadrant is Quadrant.DO_NOW
                and schedule.status == ScheduleStatus.PENDING.value
            ]
        else:
            filtered = [
                schedule
                for schedule in schedules
                if (category == FilterStatus.ALL.value or schedule.category == category)
                and (status == FilterStatus.ALL.value or schedule.status == status)
            ]

        if search_query.strip():
            filtered = [schedule for schedule in filtered if _matches_search(schedule, search_query)]
        return filtered

    def schedule_stats(self, schedules: Sequence[Schedule]) -> tuple[int, int]:
        """返回 ``(已完成数, 总数)``。"""
        total = len(schedules)
        completed = sum(1 for schedule in schedules if schedule.status == ScheduleStatus.COMPLETED.value)
        return completed, total