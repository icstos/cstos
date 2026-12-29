"""日历分区：一块占满内容区的日历，三种粒度共用同一个锚点。

左上角是"我在看哪一段"（月份 / 第几周 / 年份）与前后翻页，右上角是月 / 周 / 年切换：

* **月** —— 六周网格，每格摊开那一天的简易日程：小字日程条按时刻排（定时的是真实时刻，
  只定日期的是象限大致时段），时间在前、标题在后，底色即状态（绿 = 已完成并带删除线，
  象限色 = 进行中）。放不下的收进「+N 更多」。
* **周** —— 左侧一列时间轴（00–06 合并成一段，06:00–23:00 每小时一段，铺满整块
  纵向区域），右侧周一至周日七列：每条日程落在所属时段格里（底色与左竖条 = 状态 /
  象限色），同格放不下的收进「+N」，列头给出进行中 / 已完成计数，今天那一列淡主色底。
* **年** —— 十二个月各一张迷你月历，格子深浅 = 当天日程条数（按全年峰值归一，
  所以月份之间可以互相比）。点月份标题跳回那个月。

三种视图点同一样东西：点日程条 → 详情对话框，点空白处 / 「+N 更多」→ 当天的完整日程。
条目的锚点与时刻规则全部来自 :mod:`cstos.models.schedule.agenda`，视图只负责画。
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date

import ui

from cstos.models.schedule.agenda import (
    WEEK_SLOTS,
    WEEKDAY_LABELS,
    AgendaEntry,
    AgendaRow,
    CalendarDay,
    DayCell,
    DayLoad,
    TimelineSlot,
    YearMonth,
    month_weeks,
    timeline_grid,
)
from cstos.models.schedule.constants import (
    QUADRANT_HINT,
    QUADRANT_LABEL,
    QUADRANT_TRAIT,
    SCHEDULE_STATUS_LABEL,
)
from cstos.models.schedule.due import is_overdue
from cstos.models.schedule.enums import CalendarMode, ScheduleStatus
from cstos.models.schedule.lunar import lunar_label, lunar_of, lunar_text
from cstos.models.schedule.quadrant import Quadrant
from cstos.models.schedule.state import CalendarView, ScheduleDetail
from cstos.view.hooks import hover_entered
from cstos.view.schedule.badges import badge
from cstos.view.schedule.design import (
    CALENDAR_CHIP_ALPHA,
    CALENDAR_CHIP_HOVER_ALPHA,
    CALENDAR_LINE,
    QUADRANT_COLOR,
    QUADRANT_FILL,
    QUADRANT_ICON,
    SUCCESS_FILL,
    SUCCESS_TEXT,
    TEXT_MUTED,
    TEXT_PRIMARY,
    TEXT_SECONDARY,
)
from cstos.view.schedule.formatting import (
    format_date_label,
    format_datetime_label,
    format_month_title,
    format_timestamp,
    format_week_title,
    format_weekday,
    format_year_title,
    is_weekend,
)
from cstos.view.schedule.segments import SegmentedChoice

__all__ = [
    "AgendaChip",
    "CalendarActions",
    "CalendarPage",
    "DayDialog",
    "MonthGrid",
    "ScheduleDetailDialog",
    "WeekBoard",
    "YearBoard",
]

type DayHandler = Callable[[date], None]
type ScheduleHandler = Callable[[int], None]

#: 状态文案与筛选栏同源（进行中 / 已完成），日历里不另写一套「待办」。
_PENDING_LABEL: str = SCHEDULE_STATUS_LABEL[ScheduleStatus.PENDING.value]
_DONE_LABEL: str = SCHEDULE_STATUS_LABEL[ScheduleStatus.COMPLETED.value]


@dataclass(frozen=True, slots=True)
class CalendarActions:
    """日历页的全部回调：打包传递，页面与子组件的签名不会越堆越长。"""

    shift: Callable[[int], None]
    """翻页：按月 / 按周 / 按年，由视图模型按当前粒度决定。"""

    set_mode: Callable[[CalendarMode], None]
    go_today: Callable[[], None]
    open_day: DayHandler
    close_day: Callable[[], None]
    focus_month: DayHandler
    open_schedule: ScheduleHandler
    close_detail: Callable[[], None]
    edit: ScheduleHandler
    toggle: ScheduleHandler

#: 一格里一行日程的高度与行距；小字（caption）压得住，也在鼠标下点得中。
_CHIP_H: int = 18
_CHIP_GAP: int = 2
#: 日期数字那一行的高度（含它与日程行之间的空隙）。
_NUMBER_H: int = 18


def _lunar_color(day: date, *, today: bool) -> str:
    """农历那一行小字的颜色：节日用主色，今天用次级字，其余用弱化字。

    今天不抢主色 —— 数字圆已经是主色了，旁边再亮一次就看不清哪个是"今天"。
    """
    if _is_festival(day):
        return TEXT_SECONDARY if today else ui.Colors.PRIMARY
    return TEXT_SECONDARY if today else TEXT_MUTED


def _is_festival(day: date) -> bool:
    """当天是不是传统节日（春节 / 中秋 …）：是的话这行小字加重。"""
    info = lunar_of(day)
    return bool(info and info.festival)
def lines_for(row_height: float) -> int:
    """一行能放几行日程：格子先量出真实高度，再决定放几条。

    量出来的值比估算可靠：1024×720 放三行、820×560 放两行，都是量完才算的，
    所以日程条永远不会被裁到一半，也不会留下大片空白。

    Args:
        row_height: 一格的高度（逻辑像素）。

    Returns:
        可容纳的日程行数，夹在 1–6 之间（再少不值得显示，再多也没人看）。
    """
    usable = row_height - _NUMBER_H - 6  # 6 = 格子上下内边距
    lines = int((usable + _CHIP_GAP) // (_CHIP_H + _CHIP_GAP))
    return max(1, min(6, lines))


# --------------------------------------------------------------------------- 小零件
def _card(content: ui.Control) -> ui.Container:
    """日历卡：白底 + 发丝描边 + 大圆角，从浅灰页底上抬起来。"""
    return ui.Container(
        expand=True,
        bgcolor=ui.Colors.SURFACE,
        border=ui.Border.all(1, ui.Colors.OUTLINE_VARIANT),
        border_radius=ui.RADIUS["xl"],
        padding=ui.Padding.all(ui.SPACE["3"]),
        content=content,
    )


def _legend(color: str, label: str) -> ui.Control:
    """图例：一枚 8px 色点 + 一句说明。"""
    return ui.Row(
        spacing=ui.SPACE["1"],
        tight=True,
        vertical_alignment=ui.CrossAxisAlignment.CENTER,
        controls=[
            ui.Container(
                width=8,
                height=8,
                bgcolor=color,
                border_radius=ui.RADIUS["full"],
            ),
            ui.Text(label, size=ui.FONT_SIZE["caption"], color=TEXT_SECONDARY),
        ],
    )


def _accent(entry: AgendaEntry) -> str:
    """条目主色：已完成 = 绿，进行中 = 象限色。底色与竖条都从这里取。"""
    return SUCCESS_FILL if entry.is_done else QUADRANT_FILL[entry.schedule.quadrant.value]


def _entry_tooltip(entry: AgendaEntry) -> str:
    """悬停说明：为什么落在这个时刻。"""
    schedule = entry.schedule
    hint = QUADRANT_HINT[schedule.quadrant.value]
    if entry.is_done:
        return f"{entry.clock} 完成 · {hint}"
    if schedule.due_time is not None:
        # 用户明确定时刻的：写时刻就是时刻，不再说“大致”
        return f"截止 {format_datetime_label(schedule.due_date, schedule.due_time)} · {hint}"
    return f"截止 {format_date_label(schedule.due_date)} · 大致 {entry.clock} · {hint}"


@ui.component
def EntryChip(entry: AgendaEntry, *, on_open: ScheduleHandler) -> ui.Control:
    """格子里的一条日程：小字「时间 + 标题」，底色说明状态。"""
    hovered, set_hovered = ui.use_state(False)

    accent = _accent(entry)
    alpha = CALENDAR_CHIP_HOVER_ALPHA if hovered else CALENDAR_CHIP_ALPHA
    done = entry.is_done

    return ui.Container(
        height=_CHIP_H,
        bgcolor=ui.Colors.with_opacity(alpha, accent),
        border=ui.Border.only(left=ui.BorderSide(2, accent)),
        border_radius=ui.RADIUS["xs"],
        padding=ui.Padding.only(left=4, right=4),
        alignment=ui.Alignment.CENTER_LEFT,
        tooltip=_entry_tooltip(entry),
        on_click=lambda _: on_open(entry.schedule.id or 0),
        on_hover=lambda event: set_hovered(hover_entered(event.data)),
        content=ui.Text(
            # 时间与标题写在同一个 Text 里（而不是两个控件并排）：宽度不够时
            # 省略的是**整串的尾巴**，读者先看到时间、再看标题 —— 两个控件并排的
            # 写法在窄格子里会把标题压成 0，只剩一个时间，信息丢一半。
            size=ui.FONT_SIZE["caption"],
            max_lines=1,
            no_wrap=True,
            overflow=ui.TextOverflow.ELLIPSIS,
            spans=[
                ui.TextSpan(
                    entry.clock,
                    style=ui.TextStyle(
                        weight=ui.FontWeight.W_600,
                        color=accent if done else TEXT_SECONDARY,
                    ),
                ),
                ui.TextSpan("  "),
                ui.TextSpan(
                    entry.schedule.title,
                    style=ui.TextStyle(
                        weight=ui.FontWeight.W_500,
                        color=TEXT_MUTED if done else TEXT_PRIMARY,
                        decoration=(
                            ui.TextDecoration.LINE_THROUGH if done else None
                        ),
                    ),
                ),
            ],
        ),
    )


def _more_line(hidden: int, accent: str, on_open: Callable[[], None]) -> ui.Control:
    """「+N 更多」：把它做成一行小字，点它看这一天的全部日程。"""
    return ui.Container(
        height=_CHIP_H,
        padding=ui.Padding.only(left=6),
        alignment=ui.Alignment.CENTER_LEFT,
        on_click=lambda _: on_open(),
        tooltip="查看这一天的全部日程",
        content=ui.Text(
            f"+{hidden} 更多",
            size=ui.FONT_SIZE["caption"],
            weight=ui.FontWeight.W_500,
            color=accent,
            max_lines=1,
            no_wrap=True,
        ),
    )


@ui.component
def _day_cell(
    day: date,
    *,
    cell: DayCell | None,
    today: bool,
    in_month: bool,
    lines: int,
    on_open_day: DayHandler,
    on_open_schedule: ScheduleHandler,
    last_in_row: bool,
) -> ui.Control:
    """月历里的一格：日期 + 当天的日程行（或「+N 更多」）。

    整格都是"打开这一天的日程"的点击区；日程条自己要吞掉点击去开详情，
    所以从格子里直接点日程，不必先打开日程。
    """
    hovered, set_hovered = ui.use_state(False)

    number_color = TEXT_PRIMARY if in_month else TEXT_MUTED
    rows: list[ui.Control] = []

    if in_month and cell is not None:
        entries = cell.entries
        hidden = len(entries) - lines
        shown = entries if hidden <= 0 else entries[: lines - 1]
        rows.extend(
            EntryChip(entry, key=f"entry-{entry.schedule.id}", on_open=on_open_schedule)
            for entry in shown
        )
        if hidden > 0:
            rows.append(_more_line(hidden, ui.Colors.PRIMARY, lambda: on_open_day(day)))

    hint = f"{day.month}月{day.day}日"
    if lunar := lunar_text(day):
        hint += f" · {lunar}"
    if cell is not None:
        hint += f" · {cell.total} 项（{cell.pending} {_PENDING_LABEL} / {cell.done} {_DONE_LABEL}）"

    return ui.Container(
        expand=True,
        bgcolor=(
            ui.Colors.with_opacity(0.045, ui.Colors.PRIMARY)
            if today and in_month
            else ui.overlay(0.03)
            if hovered and in_month
            else None
        ),
        border=ui.Border.only(
            right=None if last_in_row else ui.BorderSide(1, CALENDAR_LINE),
            # 底边一律画：最后一行如果不封口，空行会和下方的图例连成一片，
            # 看起来像"月历底下多出一块空白"
            bottom=ui.BorderSide(1, CALENDAR_LINE),
        ),
        padding=ui.Padding.only(left=6, right=6, top=3, bottom=3),
        tooltip=hint,
        on_click=lambda _: on_open_day(day),
        on_hover=lambda event: set_hovered(hover_entered(event.data)),
        content=ui.Column(
            spacing=_CHIP_GAP,
            tight=True,
            horizontal_alignment=ui.CrossAxisAlignment.STRETCH,
            controls=[
                ui.Container(
                    height=_NUMBER_H,
                    alignment=ui.Alignment.CENTER_LEFT,
                    content=ui.Row(
                        spacing=ui.SPACE["1"],
                        vertical_alignment=ui.CrossAxisAlignment.CENTER,
                        controls=[
                            ui.Container(
                                width=22,
                                height=22,
                                bgcolor=ui.Colors.with_opacity(0.12, ui.Colors.PRIMARY)
                                if today and in_month
                                else None,
                                border_radius=ui.RADIUS["full"],
                                alignment=ui.Alignment.CENTER,
                                content=ui.Text(
                                    str(day.day),
                                    size=ui.FONT_SIZE["small"],
                                    weight=ui.FontWeight.W_600
                                    if today
                                    else ui.FontWeight.W_500,
                                    color=(
                                        ui.Colors.PRIMARY
                                        if today and in_month
                                        else number_color
                                    ),
                                ),
                            ),
                            # 农历：一行只有三四个字的位置，所以只给"节日 > 月名 > 日名"
                            # 里最值钱的那一个；本月之外的格子不写，免得和灰数字抢地方。
                            ui.Text(
                                lunar_label(day) if in_month else "",
                                size=ui.FONT_SIZE["caption"],
                                weight=ui.FontWeight.W_600
                                if in_month and _is_festival(day)
                                else ui.FontWeight.W_400,
                                color=_lunar_color(day, today=today),
                                max_lines=1,
                                overflow=ui.TextOverflow.ELLIPSIS,
                            ),
                        ],
                    ),
                ),
                *rows,
            ],
        ),
    )


@ui.component
def MonthGrid(
    *,
    calendar: CalendarView,
    on_open_day: DayHandler,
    on_open_schedule: ScheduleHandler,
) -> ui.Control:
    """6 周 × 7 列的表格：周一开头，固定 6 行（翻月时高度不跳）。

    行与列之间用发丝线分格 —— 一整屏摊下来像一张真正的月历，而不是四十二个浮着的数字。
    "一格放几行日程"取自布局回来的真实高度（``on_size_change``），窗口怎么变都对得上。
    """
    measured, set_measured = ui.use_state(0.0)

    def handle_size(event: ui.LayoutSizeChangeEvent) -> None:
        # 差不到 1px 的抖动不必重渲染：翻来覆去地量会让画面发抖
        if abs(float(event.height) - measured) >= 1:
            set_measured(float(event.height))

    # 行高由量出来的高度决定：六行严格等分。只用 expand 的话，最后一行的内容
    # 一变（多一条 / 少一条）行高就会自己变，整张月历的底边跟着上下跳。
    row_height = measured / 6 if measured else None
    lines = lines_for(row_height) if row_height else 2
    first = calendar.month
    today = date.today()
    weeks = month_weeks(first)

    rows = [
        ui.Row(
            spacing=0,
            expand=True,
            # 没有 STRETCH，格子只会长到内容那么高：表格竖线断在半空、今天的底色
            # 只铺一条窄带。拉伸之后每一格才真正占满它那一周。
            vertical_alignment=ui.CrossAxisAlignment.STRETCH,
            controls=[
                _day_cell(
                    day,
                    key=f"day-{day.isoformat()}",
                    cell=calendar.cell_of(day),
                    today=day == today,
                    in_month=(day.month == first.month and day.year == first.year),
                    lines=lines,
                    on_open_day=on_open_day,
                    on_open_schedule=on_open_schedule,
                    last_in_row=(index == 6),
                )
                for index, day in enumerate(week)
            ],
        )
        for week in weeks
    ]

    return ui.Container(
        expand=True,
        on_size_change=handle_size,
        content=ui.Column(spacing=0, expand=True, controls=rows),
    )


# --------------------------------------------------------------------------- 周视图
#: 时间轴左侧刻度列的宽度：容得下「00–06」「23:00」，七列正文与列头才能对齐。
WEEK_GUTTER_WIDTH: int = 52

#: 时段行的最小高度：再矮就放不下一行标题，矮窗口改为纵向滚动。
WEEK_MIN_ROW_HEIGHT: float = 24.0

#: 尚未量到可用高度（首帧）时的行高：按默认窗口估算，量到后立即贴合。
WEEK_DEFAULT_ROW_HEIGHT: float = 28.0

#: 时间轴底部封口线的厚度：从可分配高度里先扣掉它，铺满时不会多出滚动条。
_TIMELINE_BOTTOM_LINE: int = 1

#: 时间轴共 19 段：0–6 点一段 + 6–24 点每小时一段。
_WEEK_SLOT_COUNT: int = len(WEEK_SLOTS)


def week_row_height(available: float) -> float:
    """按可用高度算出时段行高：铺满整块高度，但不低于可读下限。

    Args:
        available: 时间轴正文区的可用高度（逻辑像素）；``<= 0`` 表示尚未测量。

    Returns:
        每一段的高度。空间足够时 ``19 × 行高 + 底线 == available``，正好铺满
        纵向区域；矮窗口封顶在下限，由外层纵向滚动承接。
    """
    if available <= 0:
        return WEEK_DEFAULT_ROW_HEIGHT
    usable = max(0.0, available - _TIMELINE_BOTTOM_LINE)
    return max(WEEK_MIN_ROW_HEIGHT, usable / _WEEK_SLOT_COUNT)


@ui.component
def _timeline_chip(
    entry: AgendaEntry, *, height: float, on_open: ScheduleHandler
) -> ui.Control:
    """时间轴上的一枚日程块：单行标题，底色与左竖条即状态 / 象限色。"""
    hovered, set_hovered = ui.use_state(False)

    schedule = entry.schedule
    accent = _accent(entry)
    alpha = CALENDAR_CHIP_HOVER_ALPHA if hovered else CALENDAR_CHIP_ALPHA
    done = entry.is_done

    return ui.Container(
        height=height,
        expand=True,
        bgcolor=ui.Colors.with_opacity(alpha, accent),
        border=ui.Border.only(left=ui.BorderSide(3, accent)),
        border_radius=ui.RADIUS["md"],
        padding=ui.Padding.only(left=6, right=6),
        alignment=ui.Alignment.CENTER_LEFT,
        tooltip=_entry_tooltip(entry),
        on_click=lambda _: on_open(schedule.id or 0),
        on_hover=lambda event: set_hovered(hover_entered(event.data)),
        content=ui.Text(
            schedule.title,
            size=ui.FONT_SIZE["small"],
            weight=ui.FontWeight.W_500,
            color=TEXT_MUTED if done else TEXT_PRIMARY,
            max_lines=1,
            no_wrap=True,
            overflow=ui.TextOverflow.ELLIPSIS,
            style=ui.TextStyle(
                decoration=ui.TextDecoration.LINE_THROUGH if done else None
            ),
        ),
    )


def _overflow_tooltip(hidden: tuple[AgendaEntry, ...]) -> str:
    """「+N」的悬停说明：列出最多三个被收起的标题，并说明点击去处。"""
    names = "、".join(entry.schedule.title for entry in hidden[:3])
    if len(hidden) > 3:
        names += " 等"
    return f"另 {len(hidden)} 条：{names}（点击查看当天全部）"


def _overflow_badge(
    hidden: tuple[AgendaEntry, ...],
    *,
    height: float,
    on_open_day: Callable[[], None],
) -> ui.Control:
    """同一时段放不下的其余日程：一枚轻量「+N」，点它打开当天完整日程。"""
    return ui.Container(
        height=height,
        padding=ui.Padding.symmetric(horizontal=4),
        border_radius=ui.RADIUS["full"],
        bgcolor=ui.accent_soft("primary"),
        alignment=ui.Alignment.CENTER,
        tooltip=_overflow_tooltip(hidden),
        on_click=lambda _: on_open_day(),
        content=ui.Text(
            f"+{len(hidden)}",
            size=ui.FONT_SIZE["caption"],
            weight=ui.FontWeight.W_600,
            color=ui.Colors.PRIMARY,
            max_lines=1,
            no_wrap=True,
        ),
    )


def _timeline_cell(
    entries: tuple[AgendaEntry, ...],
    *,
    row_height: float,
    on_open: ScheduleHandler,
    on_open_day: Callable[[], None],
) -> ui.Control:
    """某天 × 某时段的一格：第一枚日程铺满这一格，放不下的收进「+N」。

    空格只留一条发丝上边线（横向网格线由这一行起笔）；有内容的格子把日程块
    上下各留 2px，行高再小也不会贴到分隔线上。
    """
    line = ui.Border.only(top=ui.BorderSide(1, CALENDAR_LINE))
    if not entries:
        return ui.Container(height=row_height, border=line)

    first, hidden = entries[0], entries[1:]
    chip_height = max(16.0, row_height - 4)
    controls: list[ui.Control] = [
        _timeline_chip(
            first,
            key=f"wt-{first.schedule.id}",
            height=chip_height,
            on_open=on_open,
        )
    ]
    if hidden:
        controls.append(
            _overflow_badge(
                hidden, height=chip_height, on_open_day=on_open_day
            )
        )
    return ui.Container(
        height=row_height,
        border=line,
        padding=ui.Padding.symmetric(horizontal=3, vertical=2),
        content=ui.Row(
            spacing=3,
            vertical_alignment=ui.CrossAxisAlignment.CENTER,
            controls=controls,
        ),
    )


def _gutter_cell(slot: TimelineSlot, *, row_height: float) -> ui.Control:
    """时间轴左侧的一格刻度：整点标签贴着行顶的发丝线，与右侧时段行一一对应。"""
    return ui.Container(
        height=row_height,
        border=ui.Border.only(top=ui.BorderSide(1, CALENDAR_LINE)),
        padding=ui.Padding.only(left=ui.SPACE["1"], top=2),
        alignment=ui.Alignment.TOP_LEFT,
        content=ui.Text(
            slot.label,
            size=ui.FONT_SIZE["caption"],
            weight=ui.FontWeight.W_500,
            color=TEXT_MUTED,
            max_lines=1,
            no_wrap=True,
        ),
    )


def _week_gutter(*, row_height: float) -> ui.Control:
    """时间轴刻度列：19 段刻度 + 底部封口线，和七天正文同高同步。"""
    return ui.Container(
        width=WEEK_GUTTER_WIDTH,
        border=ui.Border.only(right=ui.BorderSide(1, CALENDAR_LINE)),
        content=ui.Column(
            spacing=0,
            horizontal_alignment=ui.CrossAxisAlignment.STRETCH,
            controls=[
                *(
                    _gutter_cell(slot, row_height=row_height)
                    for slot in WEEK_SLOTS
                ),
                ui.Container(height=_TIMELINE_BOTTOM_LINE, bgcolor=CALENDAR_LINE),
            ],
        ),
    )


def _week_header(cell: DayCell, *, is_today: bool) -> ui.Control:
    """列头：星期 + 农历 + 日期圆徽，下一行是当天进度计数。"""
    return ui.Column(
        spacing=2,
        tight=True,
        controls=[
            ui.Row(
                spacing=0,
                vertical_alignment=ui.CrossAxisAlignment.CENTER,
                controls=[
                    ui.Text(
                        format_weekday(cell.day),
                        size=ui.FONT_SIZE["caption"],
                        weight=ui.FontWeight.W_600 if is_today else ui.FontWeight.W_500,
                        color=ui.Colors.PRIMARY if is_today else TEXT_SECONDARY,
                    ),
                    # 农历挤在星期与日期之间：列只有一百来像素，窄了就省略农历，
                    # 星期与日期这两个"定位信息"保留。
                    ui.Text(
                        f"  {lunar_label(cell.day)}",
                        size=ui.FONT_SIZE["caption"],
                        weight=ui.FontWeight.W_600
                        if _is_festival(cell.day)
                        else ui.FontWeight.W_400,
                        color=_lunar_color(cell.day, today=is_today),
                        expand=True,
                        max_lines=1,
                        overflow=ui.TextOverflow.ELLIPSIS,
                    ),
                    ui.Container(
                        width=24,
                        height=24,
                        bgcolor=ui.Colors.PRIMARY if is_today else None,
                        border_radius=ui.RADIUS["full"],
                        alignment=ui.Alignment.CENTER,
                        content=ui.Text(
                            str(cell.day.day),
                            size=ui.FONT_SIZE["small"],
                            weight=ui.FontWeight.W_600,
                            color=ui.Colors.ON_PRIMARY if is_today else TEXT_PRIMARY,
                        ),
                    ),
                ],
            ),
            ui.Text(
                f"{cell.pending} {_PENDING_LABEL} · {cell.done} {_DONE_LABEL}"
                if cell.total
                else "没有安排",
                size=ui.FONT_SIZE["caption"],
                color=TEXT_MUTED,
                max_lines=1,
                no_wrap=True,
                overflow=ui.TextOverflow.ELLIPSIS,
            ),
        ],
    )


def _week_column(
    cell: DayCell,
    *,
    column: tuple[tuple[AgendaEntry, ...], ...],
    is_today: bool,
    is_last: bool,
    row_height: float,
    on_open_day: DayHandler,
    on_open: ScheduleHandler,
) -> ui.Control:
    """一周里的一列：19 个时段格自上而下铺满，格内日程块点击进详情。"""
    def open_this_day() -> None:
        on_open_day(cell.day)

    controls: list[ui.Control] = [
        _timeline_cell(
            entries,
            row_height=row_height,
            on_open=on_open,
            on_open_day=open_this_day,
        )
        for entries in column
    ]
    controls.append(
        ui.Container(height=_TIMELINE_BOTTOM_LINE, bgcolor=CALENDAR_LINE)
    )
    return ui.Container(
        expand=True,
        bgcolor=ui.Colors.with_opacity(0.045, ui.Colors.PRIMARY)
        if is_today
        else None,
        border=ui.Border.only(
            right=None if is_last else ui.BorderSide(1, CALENDAR_LINE)
        ),
        on_click=lambda _: on_open_day(cell.day),
        tooltip=f"查看 {cell.day.month}月{cell.day.day}日 的全部日程",
        content=ui.Column(
            spacing=0,
            horizontal_alignment=ui.CrossAxisAlignment.STRETCH,
            controls=controls,
        ),
    )


@ui.component
def WeekBoard(*, calendar: CalendarView, actions: CalendarActions) -> ui.Control:
    """周视图：左侧时间轴 + 周一至周日七列，19 个时段行铺满整块高度。

    时间轴把凌晨 0–6 点并成一段、6–24 点每小时一段；每条日程落在所属时段的
    格子里，同一格放不下的收进「+N」（点它看当天完整日程）。行高由测得的可用
    高度均分（:func:`week_row_height`）：高窗口恰好铺满纵向区域，矮窗口保底
    可读高度并转为纵向滚动。
    """
    measured, set_measured = ui.use_state(0.0)

    def handle_size(event: ui.LayoutSizeChangeEvent) -> None:
        # 差不到 1px 的抖动不必重渲染：翻来覆去地量会让画面发抖
        height = float(event.height)
        if abs(height - measured) >= 1:
            set_measured(height)

    row_height = week_row_height(measured)
    today = date.today()
    days = calendar.week_days
    grid = timeline_grid(days)
    # grid 是「时段 × 天」；转置成每天一列（19 个时段格），与列头一一对齐。
    day_columns = tuple(zip(*grid, strict=True)) if days else ()

    headers: list[ui.Control] = [
        ui.Container(width=WEEK_GUTTER_WIDTH),
        *(
            ui.Container(
                expand=True,
                padding=ui.Padding.only(
                    left=ui.SPACE["2"], right=ui.SPACE["2"], bottom=ui.SPACE["2"]
                ),
                on_click=lambda _, day=cell.day: actions.open_day(day),
                tooltip=f"查看 {cell.day.month}月{cell.day.day}日 的全部日程",
                content=_week_header(cell, is_today=cell.day == today),
            )
            for cell in days
        ),
    ]

    columns: list[ui.Control] = [
        _week_column(
            cell,
            column=column,
            is_today=cell.day == today,
            is_last=index == len(days) - 1,
            row_height=row_height,
            on_open_day=actions.open_day,
            on_open=actions.open_schedule,
        )
        for index, (cell, column) in enumerate(zip(days, day_columns, strict=True))
    ]

    return ui.Column(
        expand=True,
        spacing=0,
        controls=[
            ui.Row(
                spacing=0,
                vertical_alignment=ui.CrossAxisAlignment.CENTER,
                controls=headers,
            ),
            ui.Container(
                expand=True,
                on_size_change=handle_size,
                content=ui.Column(
                    expand=True,
                    scroll=ui.ScrollMode.AUTO,
                    spacing=0,
                    horizontal_alignment=ui.CrossAxisAlignment.STRETCH,
                    controls=[
                        ui.Row(
                            spacing=0,
                            vertical_alignment=ui.CrossAxisAlignment.START,
                            controls=[
                                _week_gutter(row_height=row_height),
                                *columns,
                            ],
                        )
                    ],
                ),
            ),
        ],
    )

# --------------------------------------------------------------------------- 年视图
#: 年视图每行几个月：内容区宽度减去侧栏与内边距后，四列能让每格接近正方形；
#: 照参考图那样排六列，格子会被压成竖条，深浅反而看不出层次。
_MONTHS_PER_ROW: int = 4

#: 密度五档（0 = 没有日程）：0 档用极淡的中性底，1–4 档逐级加深主色。
_HEAT_ALPHA: tuple[float, ...] = (0.045, 0.26, 0.46, 0.68, 0.92)

#: 一格的高度上限：比宽度略小一点，铺出来是"近方形"的格子，和参考图一个气质。
_HEAT_CELL_H: int = 22
#: 年视图整体的最大宽度：再宽就把格子留成窄条，深浅读不出层次。
_YEAR_MAX_WIDTH: int = 900

#: 每块小月历里，抬头（"1月"）占的高度与格子之间的行距。
_HEAT_LABEL_H: int = 22
_HEAT_GAP: int = 3


def heat_cell_height(available: float) -> int:
    """年视图里格子该多高：把可用高度按"三行月份 × 六个星期"摊平。

    矮窗口里格子自动收小（最短 10），这样三行月份不用滚动也看得全；
    高窗口里封顶在 22，格子不会胖成方块。

    Args:
        available: 年视图可用高度（逻辑像素）。
    """
    usable = available - 2 * ui.SPACE["6"] - 3 * _HEAT_LABEL_H
    per_month = usable / 3
    height = (per_month - 5 * _HEAT_GAP) / 6
    return int(max(10, min(_HEAT_CELL_H, height)))


def _heat_color(level: int) -> str:
    """数量档位 → 格子底色。"""
    alpha = _HEAT_ALPHA[max(0, min(4, level))]
    if level <= 0:
        return ui.Colors.with_opacity(alpha, ui.Colors.ON_SURFACE)
    return ui.Colors.with_opacity(alpha, ui.Colors.PRIMARY)


@ui.component
def _heat_cell(
    load: DayLoad | None, *, height: int, on_open_day: DayHandler
) -> ui.Control:
    """年视图里的一格：当天有几条日程，底色就多深。"""
    if load is None:
        return ui.Container(expand=True, height=height)
    return ui.Container(
        expand=True,
        height=height,
        bgcolor=_heat_color(load.level),
        border=ui.Border.all(1, ui.Colors.PRIMARY) if load.day == date.today() else None,
        border_radius=ui.RADIUS["xs"],
        tooltip=(
            f"{load.day.month}月{load.day.day}日"
            + (f" · {lunar_text(load.day)}" if lunar_text(load.day) else "")
            + (f" · {load.total} 项" if load.total else " · 没有安排")
        ),
        on_click=lambda _: on_open_day(load.day),
    )


@ui.component
def _month_heat(
    month: YearMonth,
    *,
    cell_height: int,
    on_open_day: DayHandler,
    on_focus_month: DayHandler,
) -> ui.Control:
    """年视图里的一块小月历：月份标题 + 6×7 的密度格。"""
    header = ui.Container(
        on_click=lambda _: on_focus_month(month.month),
        tooltip="跳到这个月",
        ink=True,
        border_radius=ui.RADIUS["sm"],
        content=ui.Row(
            spacing=ui.SPACE["1"],
            vertical_alignment=ui.CrossAxisAlignment.CENTER,
            controls=[
                ui.Text(
                    f"{month.month.month}月",
                    size=ui.FONT_SIZE["small"],
                    weight=ui.FontWeight.W_600,
                    color=TEXT_PRIMARY,
                ),
                ui.Container(expand=True),
                ui.Text(
                    f"{month.total}" if month.total else "",
                    size=ui.FONT_SIZE["caption"],
                    color=TEXT_MUTED,
                ),
            ],
        ),
    )

    grid = ui.Column(
        spacing=_HEAT_GAP,
        controls=[
            ui.Row(
                spacing=_HEAT_GAP,
                controls=[
                    _heat_cell(load, height=cell_height, on_open_day=on_open_day)
                    for load in week
                ],
            )
            for week in month.weeks
        ],
    )

    return ui.Container(
        expand=True,
        content=ui.Column(spacing=ui.SPACE["1"], tight=True, controls=[header, grid]),
    )


@ui.component
def YearBoard(*, calendar: CalendarView, actions: CalendarActions) -> ui.Control:
    """年视图：十二个月各一张迷你月历，深浅表示当天的日程数量。"""
    measured, set_measured = ui.use_state((0.0, 0.0))

    def handle_size(event: ui.LayoutSizeChangeEvent) -> None:
        # 量出来才敢定格子：矮窗口里收小高度，宽窗口里收窄整块 —— 格子始终接近方形
        size = (float(event.width), float(event.height))
        if abs(size[0] - measured[0]) >= 1 or abs(size[1] - measured[1]) >= 1:
            set_measured(size)

    cell_height = heat_cell_height(measured[1]) if measured[1] else _HEAT_CELL_H
    board_width = min(measured[0], _YEAR_MAX_WIDTH) if measured[0] else None
    rows = [
        ui.Row(
            spacing=ui.SPACE["6"],
            controls=[
                _month_heat(
                    month,
                    key=f"heat-{month.month.isoformat()}",
                    cell_height=cell_height,
                    on_open_day=actions.open_day,
                    on_focus_month=actions.focus_month,
                )
                for month in calendar.months[start : start + _MONTHS_PER_ROW]
            ],
        )
        for start in range(0, len(calendar.months), _MONTHS_PER_ROW)
    ]

    # 兜底可滚：真到了比最小窗口还矮的尺寸，第三行也不会被裁掉
    return ui.Container(
        expand=True,
        on_size_change=handle_size,
        alignment=ui.Alignment.CENTER,
        content=ui.Container(
            # 宽屏上不跟着无限拉宽：格子保持近方形，年视图才像一张热力图而不是一排行条
            width=board_width,
            content=ui.Column(spacing=ui.SPACE["6"], tight=True, controls=rows),
        ),
    )


# --------------------------------------------------------------------------- 某一天
def _chip_colors(entry: AgendaEntry) -> tuple[str, str]:
    """对话框里的日程条：(实色, 底色)。"""
    accent = _accent(entry)
    return accent, ui.Colors.with_opacity(CALENDAR_CHIP_ALPHA, accent)


@ui.component
def AgendaChip(entry: AgendaEntry, *, on_open: ScheduleHandler) -> ui.Control:
    """完整形态的日程条（用在"某一天"的对话框里）：时刻 + 标题 + 轻重。"""
    hovered, set_hovered = ui.use_state(False)

    schedule = entry.schedule
    accent, tint = _chip_colors(entry)
    if hovered:
        tint = ui.Colors.with_opacity(CALENDAR_CHIP_HOVER_ALPHA, accent)

    overdue = not entry.is_done and is_overdue(schedule)
    right: list[ui.Control] = []
    if overdue:
        right.append(
            ui.Text(
                "逾期",
                size=ui.FONT_SIZE["caption"],
                weight=ui.FontWeight.W_600,
                color=QUADRANT_COLOR[Quadrant.DO_NOW.value],
            )
        )
    right.append(
        ui.Icon(
            ui.Icons.CHECK_CIRCLE if entry.is_done else QUADRANT_ICON[schedule.quadrant.value],
            size=ui.ICON_SIZE["md"],
            color=accent,
        )
    )

    return ui.Container(
        height=44,
        bgcolor=tint,
        border=ui.Border.only(left=ui.BorderSide(3, accent)),
        border_radius=ui.RADIUS["md"],
        padding=ui.Padding.symmetric(horizontal=ui.SPACE["3"]),
        alignment=ui.Alignment.CENTER_LEFT,
        tooltip=_entry_tooltip(entry),
        on_click=lambda _: on_open(schedule.id or 0),
        on_hover=lambda event: set_hovered(hover_entered(event.data)),
        ink=True,
        ink_color=ui.state_layer("hover", role=ui.Colors.ON_SURFACE),
        content=ui.Row(
            spacing=ui.SPACE["2"],
            vertical_alignment=ui.CrossAxisAlignment.CENTER,
            controls=[
                ui.Text(
                    entry.clock,
                    size=ui.FONT_SIZE["caption"],
                    weight=ui.FontWeight.W_600,
                    color=accent if entry.is_done else TEXT_SECONDARY,
                    width=40,
                ),
                ui.Column(
                    spacing=0,
                    tight=True,
                    expand=True,
                    controls=[
                        ui.Text(
                            schedule.title,
                            size=ui.FONT_SIZE["body"],
                            weight=ui.FontWeight.W_500,
                            color=TEXT_MUTED if entry.is_done else TEXT_PRIMARY,
                            max_lines=1,
                            overflow=ui.TextOverflow.ELLIPSIS,
                            style=ui.TextStyle(
                                decoration=(
                                    ui.TextDecoration.LINE_THROUGH
                                    if entry.is_done
                                    else None
                                )
                            ),
                        ),
                        ui.Text(
                            (
                                f"{QUADRANT_LABEL[schedule.quadrant.value]} · {schedule.project}"
                                if schedule.project
                                else QUADRANT_LABEL[schedule.quadrant.value]
                            ),
                            size=ui.FONT_SIZE["caption"],
                            color=TEXT_SECONDARY,
                            max_lines=1,
                            overflow=ui.TextOverflow.ELLIPSIS,
                        ),
                    ],
                ),
                *right,
            ],
        ),
    )


def _hour_row(row: AgendaRow, *, on_open: ScheduleHandler) -> ui.Control:
    """时间轴一行：左侧整点、一条发丝基线、右侧日程条。"""
    return ui.Row(
        spacing=ui.SPACE["2"],
        vertical_alignment=ui.CrossAxisAlignment.START,
        controls=[
            ui.Container(
                width=40,
                padding=ui.Padding.only(top=ui.SPACE["1"]),
                alignment=ui.Alignment.TOP_RIGHT,
                content=ui.Text(
                    row.label,
                    size=ui.FONT_SIZE["caption"],
                    color=TEXT_MUTED,
                    weight=ui.FontWeight.W_500,
                ),
            ),
            ui.Container(
                expand=True,
                padding=ui.Padding.only(
                    left=ui.SPACE["3"], top=ui.SPACE["1"], bottom=ui.SPACE["1"]
                ),
                border=ui.Border.only(top=ui.BorderSide(1, CALENDAR_LINE)),
                content=ui.Column(
                    controls=[AgendaChip(entry, on_open=on_open) for entry in row.entries],
                    spacing=ui.SPACE["1"],
                )
                if row.filled
                else ui.Container(height=40),
            ),
        ],
    )


def DayDialog(
    calendar: CalendarView,
    *,
    on_close: Callable[[], None],
    on_open_schedule: ScheduleHandler,
) -> ui.AlertDialog:
    """某一天的完整日程：格子放不下的都在这里，点任一条进详情。"""
    day = calendar.day_open or date.today()
    agenda: CalendarDay = calendar.day_agenda or CalendarDay(day, (), 0, 0)

    body: ui.Control = ui.Container(
        width=420,
        height=380 if not agenda.empty else 190,
        content=ui.Column(
            expand=True,
            scroll=ui.ScrollMode.AUTO,
            spacing=0,
            controls=[_hour_row(row, on_open=on_open_schedule) for row in agenda.rows],
        )
        if not agenda.empty
        else ui.Container(
            expand=True,
            alignment=ui.Alignment.CENTER,
            content=ui.empty_block(
                "这一天没有安排",
                hint="把日程的截止日设在这一天，它就会落进这里",
                icon=ui.Icons.EVENT_NOTE,
            ),
        ),
    )

    return ui.AlertDialog(
        modal=True,
        title=ui.Row(
            spacing=ui.SPACE["2"],
            vertical_alignment=ui.CrossAxisAlignment.CENTER,
            controls=[
                ui.Text(
                    f"{day.month}月{day.day}日",
                    size=ui.FONT_SIZE["title"],
                    weight=ui.FontWeight.W_600,
                    color=TEXT_PRIMARY,
                ),
                ui.Text(
                    format_weekday(day),
                    size=ui.FONT_SIZE["small"],
                    color=(
                        QUADRANT_COLOR[Quadrant.DO_NOW.value]
                        if is_weekend(day)
                        else TEXT_SECONDARY
                    ),
                ),
                # 农历跟在星期后面：标题行宽裕，写全一点（节日带上名字）
                ui.Text(
                    lunar_text(day),
                    size=ui.FONT_SIZE["small"],
                    weight=ui.FontWeight.W_600 if _is_festival(day) else ui.FontWeight.W_400,
                    color=ui.Colors.PRIMARY if _is_festival(day) else TEXT_MUTED,
                ),
                ui.Container(expand=True),
                badge(f"{agenda.done} 已完成", SUCCESS_TEXT, icon=ui.Icons.CHECK_CIRCLE),
                badge(f"{agenda.pending} {_PENDING_LABEL}", TEXT_SECONDARY),
            ],
        ),
        content=body,
        actions=[ui.Button("关闭", on_click=lambda _: on_close())],
    )


# --------------------------------------------------------------------------- 日程详情
def _with_lunar(text: str, day: date | None) -> str:
    """日期后面补一句农历：``2026年12月20日 · 冬月十二``。

    只有公历日期时，用户还得自己算"离过年还有几周"；多三个字就省了这一步。
    """
    if day is None:
        return text
    lunar = lunar_label(day)
    return f"{text} · {lunar}" if lunar else text


def _meta_row(label: str, value: str) -> ui.Control:
    """详情里的一行：左边小字标签、右边正文。"""
    return ui.Row(
        spacing=ui.SPACE["3"],
        vertical_alignment=ui.CrossAxisAlignment.START,
        controls=[
            ui.Container(
                width=56,
                content=ui.Text(
                    label, size=ui.FONT_SIZE["small"], color=TEXT_SECONDARY
                ),
            ),
            ui.Text(value, size=ui.FONT_SIZE["body"], color=TEXT_PRIMARY, expand=True),
        ],
    )


def ScheduleDetailDialog(
    detail: ScheduleDetail,
    *,
    on_close: Callable[[], None],
    on_edit: ScheduleHandler,
    on_toggle: ScheduleHandler,
) -> ui.AlertDialog:
    """日程详情：只读信息 + 三个动作（关闭 / 编辑 / 勾选完成）。"""
    schedule = detail.schedule
    quadrant = schedule.quadrant.value
    due_text = (
        format_datetime_label(schedule.due_date, schedule.due_time)
        if schedule.due_date is not None
        else "不限期"
    )

    meta: list[ui.Control] = [
        _meta_row("象限", f"{QUADRANT_LABEL[quadrant]} · {QUADRANT_TRAIT[quadrant]}"),
        _meta_row("项目", schedule.project or "未指定"),
        _meta_row("截止", _with_lunar(due_text, schedule.due_date)),
    ]
    if detail.is_child and detail.parent is not None:
        meta.append(_meta_row("父日程", detail.parent.title))
    if detail.has_children:
        meta.append(
            _meta_row("子日程", f"{detail.done_children}/{detail.children} 已完成")
        )
    meta.append(_meta_row("创建", format_timestamp(schedule.created_at)))
    if schedule.completed_at is not None:
        meta.append(_meta_row("完成", format_timestamp(schedule.completed_at)))

    labels = [item.strip() for item in schedule.labels.split(",") if item.strip()]
    extra: list[ui.Control] = []
    if labels:
        extra.append(
            ui.Row(
                wrap=True,
                spacing=ui.SPACE["1"],
                run_spacing=ui.SPACE["1"],
                controls=[badge(label, TEXT_SECONDARY, pill=True) for label in labels],
            )
        )
    if schedule.note.strip():
        extra.append(
            ui.Container(
                bgcolor=ui.Colors.SURFACE_CONTAINER_LOW,
                border_radius=ui.RADIUS["md"],
                padding=ui.Padding.all(ui.SPACE["3"]),
                content=ui.Text(
                    schedule.note.strip(),
                    size=ui.FONT_SIZE["small"],
                    color=TEXT_SECONDARY,
                ),
            )
        )

    status_chip = (
        badge("已完成", SUCCESS_TEXT, icon=ui.Icons.CHECK_CIRCLE)
        if detail.is_done
        else badge("进行中", QUADRANT_COLOR[quadrant], icon=ui.Icons.TIMELAPSE)
    )

    return ui.AlertDialog(
        modal=True,
        title="日程详情",
        content=ui.Container(
            width=440,
            content=ui.Column(
                tight=True,
                spacing=ui.SPACE["3"],
                controls=[
                    ui.Row(
                        spacing=ui.SPACE["2"],
                        vertical_alignment=ui.CrossAxisAlignment.START,
                        controls=[
                            ui.Text(
                                schedule.title,
                                size=ui.FONT_SIZE["title"],
                                weight=ui.FontWeight.W_600,
                                color=TEXT_PRIMARY,
                                expand=True,
                            ),
                            status_chip,
                        ],
                    ),
                    ui.Column(tight=True, spacing=ui.SPACE["2"], controls=meta),
                    ui.Container(height=1, bgcolor=ui.Colors.OUTLINE_VARIANT),
                    *extra,
                ],
            ),
        ),
        actions=[
            ui.Button("关闭", on_click=lambda _: on_close()),
            ui.Button(
                "编辑",
                icon=ui.Icons.EDIT_OUTLINED,
                on_click=lambda _: on_edit(schedule.id or 0),
            ),
            ui.Button(
                "取消完成" if detail.is_done else "标记完成",
                icon=ui.Icons.UNDO if detail.is_done else ui.Icons.CHECK,
                style_type=(
                    ui.StyleType.DEFAULT if detail.is_done else ui.StyleType.PRIMARY
                ),
                on_click=lambda _: on_toggle(schedule.id or 0),
            ),
        ],
    )


# --------------------------------------------------------------------------- 页面
#: 三种粒度：顺序即"由细到粗"，也照参考图放在右上角。
_CALENDAR_MODES: tuple[tuple[str, str, ui.IconData | None], ...] = (
    (CalendarMode.MONTH.value, "月", None),
    (CalendarMode.WEEK.value, "周", None),
    (CalendarMode.YEAR.value, "年", None),
)


def _period_title(calendar: CalendarView) -> str:
    """左上角那句"我在看哪一段"：月份 / 第几周 / 年份。"""
    if calendar.mode is CalendarMode.WEEK:
        return format_week_title(calendar.month, calendar.week_index)
    if calendar.mode is CalendarMode.YEAR:
        return format_year_title(calendar.year)
    return format_month_title(calendar.month)


def _nav_arrow(icon: str, tooltip: str, on_click: Callable[[], None]) -> ui.Control:
    """翻页箭头：贴着标题，说明它翻的就是标题里那一段。"""
    return ui.IconButton(
        icon=icon,
        icon_size=ui.ICON_SIZE["lg"],
        width=28,
        height=28,
        padding=0,
        tooltip=tooltip,
        icon_color=TEXT_SECONDARY,
        on_click=lambda _: on_click(),
    )


def _heat_legend() -> ui.Control:
    """年视图的图例：四枚由浅到深的方格 + 一句"日程量"。"""
    return ui.Row(
        spacing=ui.SPACE["1"],
        tight=True,
        vertical_alignment=ui.CrossAxisAlignment.CENTER,
        controls=[
            ui.Text("日程量", size=ui.FONT_SIZE["caption"], color=TEXT_SECONDARY),
            *[
                ui.Container(
                    width=10,
                    height=10,
                    bgcolor=_heat_color(level),
                    border_radius=ui.RADIUS["xs"],
                )
                for level in (0, 1, 2, 3, 4)
            ],
        ],
    )


def _today_chip(on_click: Callable[[], None]) -> ui.Control:
    """「今天」：一枚轻量的胶囊，任何粒度下都回到今天所在的那一段。"""
    return ui.Container(
        padding=ui.Padding.symmetric(horizontal=ui.SPACE["3"], vertical=ui.SPACE["1"]),
        border_radius=ui.RADIUS["full"],
        bgcolor=ui.accent_soft("primary"),
        on_click=lambda _: on_click(),
        tooltip="回到今天",
        content=ui.Text(
            "今天",
            size=ui.FONT_SIZE["caption"],
            weight=ui.FontWeight.W_600,
            color=ui.Colors.PRIMARY,
        ),
    )


@ui.component
def CalendarPage(
    *,
    calendar: CalendarView,
    detail: ScheduleDetail | None,
    actions: CalendarActions,
) -> ui.Control:
    """日历分区：一块日历 + 两个对话框（某一天 / 日程详情）。"""
    ui.use_dialog(
        DayDialog(calendar, on_close=actions.close_day, on_open_schedule=actions.open_schedule)
        if calendar.day_open is not None and detail is None
        else None
    )
    ui.use_dialog(
        ScheduleDetailDialog(
            detail,
            on_close=actions.close_detail,
            on_edit=actions.edit,
            on_toggle=actions.toggle,
        )
        if detail is not None
        else None
    )

    # 页脚：颜色图例 + 未排期提示。放在卡片底部而不是页头 —— 窄窗口里页头会挤，
    # 而这一行永远有地方，也不会和"月 / 周 / 年"抢注意力。
    footer_items: list[ui.Control] = (
        [_heat_legend()]
        if calendar.mode is CalendarMode.YEAR
        else [
            _legend(SUCCESS_FILL, "已完成"),
            _legend(ui.Colors.PRIMARY, _PENDING_LABEL),
        ]
    )
    if calendar.unscheduled:
        footer_items.append(
            ui.Text(
                f"{calendar.unscheduled} 项未排期（没有截止日，不在日历上）",
                size=ui.FONT_SIZE["caption"],
                color=TEXT_MUTED,
            )
        )

    header = ui.Row(
        spacing=ui.SPACE["2"],
        vertical_alignment=ui.CrossAxisAlignment.CENTER,
        controls=[
            ui.Text(
                _period_title(calendar),
                size=ui.FONT_SIZE["headline"],
                weight=ui.FontWeight.W_700,
                color=TEXT_PRIMARY,
            ),
            _nav_arrow(ui.Icons.CHEVRON_LEFT, "上一页", lambda: actions.shift(-1)),
            _nav_arrow(ui.Icons.CHEVRON_RIGHT, "下一页", lambda: actions.shift(1)),
            ui.Container(expand=True),
            SegmentedChoice(
                _CALENDAR_MODES,
                selected=calendar.mode.value,
                on_change=lambda value: actions.set_mode(CalendarMode(value)),
            ),
            _today_chip(actions.go_today),
        ],
    )

    if calendar.mode is CalendarMode.WEEK:
        body: ui.Control = WeekBoard(calendar=calendar, actions=actions)
    elif calendar.mode is CalendarMode.YEAR:
        body = YearBoard(calendar=calendar, actions=actions)
    else:
        body = ui.Column(
            spacing=0,
            expand=True,
            controls=[
                ui.Row(
                    spacing=0,
                    controls=[
                        ui.Container(
                            expand=True,
                            alignment=ui.Alignment.CENTER_LEFT,
                            padding=ui.Padding.only(left=6, bottom=4),
                            content=ui.Text(
                                label,
                                size=ui.FONT_SIZE["caption"],
                                color=TEXT_SECONDARY,
                                weight=ui.FontWeight.W_500,
                            ),
                        )
                        for label in WEEKDAY_LABELS
                    ],
                ),
                MonthGrid(
                    calendar=calendar,
                    on_open_day=actions.open_day,
                    on_open_schedule=actions.open_schedule,
                ),
            ],
        )

    return ui.Container(
        expand=True,
        bgcolor=ui.Colors.SURFACE_CONTAINER_LOW,
        padding=ui.Padding.only(
            left=ui.SPACE["5"], right=ui.SPACE["5"], top=ui.SPACE["4"], bottom=ui.SPACE["4"]
        ),
        content=ui.Column(
            spacing=ui.SPACE["3"],
            expand=True,
            controls=[
                header,
                _card(
                    content=ui.Column(
                        spacing=ui.SPACE["2"],
                        expand=True,
                        controls=[
                            body,
                            ui.Row(
                                spacing=ui.SPACE["3"],
                                vertical_alignment=ui.CrossAxisAlignment.CENTER,
                                controls=footer_items,
                            ),
                        ],
                    )
                ),
            ],
        ),
    )