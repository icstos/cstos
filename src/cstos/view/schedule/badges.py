"""行内徽标：列表行与四象限卡片共用同一套小角标。

同一个"截止日""项目""象限"在两种视图里必须长得一样 —— 否则切一次视图就要重新
认一遍颜色。这里只做视觉投影：文案来自 :mod:`cstos.models.schedule.constants`，颜色与图标来自
:mod:`cstos.view.schedule.design`，不含任何判断。
"""
from __future__ import annotations

import ui

from cstos.models.schedule.enums import ScheduleStatus
from cstos.models.schedule.schedule import Schedule
from cstos.view.schedule.design import (
    DUE_COLOR,
    DUE_ICON,
    PROJECT_COLOR,
    PROJECT_ICON,
)
from cstos.view.schedule.formatting import format_datetime_label, format_due

__all__ = [
    "badge",
    "due_badge",
    "progress_badge",
    "project_badge",
]


def badge(
    text: str,
    color: str,
    *,
    icon: str | None = None,
    pill: bool = False,
    tooltip: str | None = None,
) -> ui.Control:
    """淡底 + 同色文字的角标；``pill`` 用于用户自定义标签。"""
    content: ui.Control
    if icon is not None:
        content = ui.Row(
            controls=[
                ui.Icon(icon, size=ui.ICON_SIZE["xs"], color=color),
                ui.Text(text, size=11, color=color, weight=ui.FontWeight.W_500),
            ],
            spacing=4,
            tight=True,
        )
    else:
        content = ui.Text(text, size=11, color=color, weight=ui.FontWeight.W_600)

    return ui.Container(
        content=content,
        padding=ui.Padding.symmetric(vertical=2, horizontal=6),
        border_radius=ui.RADIUS["full"] if pill else ui.RADIUS["sm"],
        bgcolor=ui.Colors.with_opacity(0.08, color),
        tooltip=tooltip,
    )


def project_badge(project: str) -> ui.Control | None:
    """项目角标：文件夹图标 + 项目名；未关联项目时返回 ``None``。

    项目不再是"三选一的类别"，而是一条日程归属的某件具体事情：文案直接写
    项目名，悬停补一句完整说明，避免长名字在窄行里被截断后读不懂。
    """
    if not project:
        return None
    return badge(
        project,
        PROJECT_COLOR,
        icon=PROJECT_ICON,
        tooltip=f"项目：{project}",
    )


def progress_badge(done: int, total: int, color: str) -> ui.Control:
    """子日程进度角标：``1/3``，悬停说清是哪一边的数。

    父日程一眼要能看出"这摊子还剩多少"；把它放在标题旁边，而不是塞进行末的
    一堆角标里 —— 它说的是这一条日程自己，不是它的项目或期限。
    """
    return badge(
        f"{done}/{total}",
        color,
        icon=(
            ui.Icons.CHECK_CIRCLE_OUTLINE
            if done == total
            else ui.Icons.SUBDIRECTORY_ARROW_RIGHT
        ),
        tooltip=f"{total} 条子日程，已完成 {done} 条",
    )


def due_badge(schedule: Schedule) -> ui.Control:
    """截止时间角标：文案说"今天 18:00 截止 / 逾期 2 小时"，悬停给出完整日期与时刻。

    语气只影响颜色与图标；已完成的日程一律转成 muted —— 已经做完的事再喊
    "逾期"只是噪音。
    """
    due = schedule.due_date
    assert due is not None  # 调用点已判过空，这里只为类型收窄
    done = schedule.status == ScheduleStatus.COMPLETED.value
    text, tone = format_due(due, schedule.due_time, done=done)
    return badge(
        text,
        # 已完成不喊逾期：语气一律回到 plain（次级文字）；这里不用 TEXT_MUTED，
        # 它是叠了透明度的角色值，再套一层 8% 底色会变脏
        DUE_COLOR["plain"] if done else DUE_COLOR[tone],
        icon=DUE_ICON[tone],
        tooltip=f"截止 {format_datetime_label(due, schedule.due_time)}",
    )