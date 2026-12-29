"""日程表结构：纯数据定义，不含业务规则、不含 UI。

``Schedule`` 由 SQLModel 直接映射 SQLite；时间字段统一存带 UTC 时区的时刻
（见 :mod:`cstos.models.schedule.clock`）。

轻重判断由两个正交维度组成（``importance`` / ``urgency``，取值见
:class:`~cstos.models.quadrant.Level`）；象限不落库，由 :attr:`Schedule.quadrant`
现算，避免"象限和字段对不上"的脏数据。

层级只存一个 ``parent_id``：``None`` 是独立日程，否则挂在一条**顶级**日程下面。
"只能是两层""不能成为自己的后代"这类规矩由 :mod:`cstos.models.schedule.hierarchy` 判定，
表结构只负责把这一列存下来。

完成时刻单独存 ``completed_at``，而不是复用 ``updated_at``：日历要按"这件事是哪天做完的"
归位，编辑一次标题就把时间挪走的话，历史就看不出原样了。

截止日期由两个字段组成：``due_date`` 是**纯日期**（``date``，不带时分秒），
``due_time`` 是当天的**本地墙钟时刻**（``time``，精确到分钟；``None`` = 只到日期的
全天截止）。日程的"什么时候到期"按用户本地的日历与钟点算，存成时间戳反而会在跨
时区时错开一天或一小时。两者都由 :mod:`cstos.models.schedule.due` 统一解释。
"""
from __future__ import annotations

from datetime import date, datetime, time

from sqlmodel import Field, SQLModel

from cstos.models.schedule.clock import utc_now
from cstos.models.schedule.enums import ScheduleStatus
from cstos.models.schedule.quadrant import Level, Quadrant, quadrant_of

__all__ = ["Schedule"]


class Schedule(SQLModel, table=True):
    """一条日程记录。"""

    __tablename__ = "schedules"

    id: int | None = Field(default=None, primary_key=True)
    title: str = Field(index=True, max_length=200)
    importance: str = Field(default=Level.HIGH.value, index=True)
    urgency: str = Field(default=Level.LOW.value, index=True)
    #: 所属项目名称（来自项目管理台账）；``""`` = 未关联项目。
    #: 存名称而不是外键：项目可能被重命名或删除，日程仍保留写下时的归属，
    #: 不因为项目台账的变动而丢失或级联删掉日程。
    project: str = Field(default="", index=True, max_length=200)
    status: str = Field(default=ScheduleStatus.PENDING.value, index=True)
    labels: str = Field(default="", max_length=1000, index=True)
    note: str = Field(default="", max_length=2000)
    sort_order: int = Field(default=0, index=True)
    due_date: date | None = Field(default=None)  # 截止日；None = 不限期
    #: 截止时刻（本地墙钟，分钟精度）；``None`` = 只到日期的全天截止。
    #: 只有 ``due_date`` 有值时才有意义（服务层保证不出现"有时刻没日期"）。
    due_time: time | None = Field(default=None)
    #: 父日程 id；``None`` = 独立日程。自引用外键，删除父日程时由仓储层连带清理。
    parent_id: int | None = Field(
        default=None,
        foreign_key="schedules.id",
        index=True,
    )
    created_at: datetime = Field(default_factory=utc_now, index=True)
    updated_at: datetime = Field(default_factory=utc_now)
    #: 完成时刻（UTC）；未完成为 ``None``。日历靠它把"做完的事"放回它发生的那一天 ——
    #: 用 ``updated_at`` 代替会出错：改个标题就把完成时间挪到今天了。
    completed_at: datetime | None = Field(default=None)

    @property
    def quadrant(self) -> Quadrant:
        """所属象限（派生值，不占列）。筛选、分组、徽标都读它。"""
        return quadrant_of(self.importance, self.urgency)