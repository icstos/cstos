"""新建后台任务表单：名称、形态、调度规则与各形态专属字段。

排版与 :mod:`cstos.view.schedule.form_kit` 同一套语言：每行一个 :class:`ui.FormRow`，
标签在左、控件在右；文本输入用 :class:`~cstos.view.schedule.form_kit.TextBuffer` 暂存
（不逐字触发整棵控件树重渲染），保存按钮从外层登记表读最新值。

调度规则按形态变化：

* **间隔循环** —— 数值输入框 + 秒 / 分钟 / 小时分段；
* **每天定时** —— 小时 / 分钟两个下拉；
* **单次触发** —— 可点击的日期时间字段，点开月历 + 时刻选择对话框（与任务截止
  时间同构，但只到分钟、没有"全天"）。
"""
from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime, time

import ui

from cstos.models.schedule.background import BackgroundJobDraft, default_run_at
from cstos.models.schedule.constants import (
    INTERVAL_UNIT_LABEL,
    JOB_KIND_LABEL,
    JOB_SCHEDULE_KIND_LABEL,
)
from cstos.models.schedule.enums import IntervalUnit, JobKind, JobScheduleKind
from cstos.view.schedule.design import JOB_KIND_ICON, TEXT_MUTED
from cstos.view.schedule.due_picker import (
    HOUR_OPTIONS,
    MINUTE_OPTIONS,
    time_box,
)
from cstos.view.schedule.form_kit import (
    CALENDAR_WIDTH,
    FORM_WIDTH,
    CalendarBuffer,
    FormRegistry,
    TextBuffer,
    form_row,
    moment_field,
    text_field,
)
from cstos.view.schedule.segments import SegmentedChoice

__all__ = [
    "BackgroundTaskForm",
    "build_background_draft",
]

_KIND_ITEMS: tuple[tuple[str, str, ui.IconData | None], ...] = tuple(
    (
        kind.value,
        JOB_KIND_LABEL[kind.value],
        JOB_KIND_ICON[kind.value],
    )
    for kind in (JobKind.NOTIFY, JobKind.SCRIPT, JobKind.REFRESH)
)
_SCHEDULE_ITEMS: tuple[tuple[str, str, ui.IconData | None], ...] = tuple(
    (kind.value, JOB_SCHEDULE_KIND_LABEL[kind.value], None)
    for kind in (JobScheduleKind.INTERVAL, JobScheduleKind.DAILY, JobScheduleKind.ONCE)
)
_UNIT_ITEMS: tuple[tuple[str, str, ui.IconData | None], ...] = tuple(
    (unit.value, INTERVAL_UNIT_LABEL[unit.value], None)
    for unit in (IntervalUnit.SECONDS, IntervalUnit.MINUTES, IntervalUnit.HOURS)
)


def _clock_selector(
    hour: int,
    minute: int,
    *,
    on_hour: Callable[[int], None],
    on_minute: Callable[[int], None],
) -> ui.Control:
    """小时 / 分钟两个下拉：当前值始终由外部状态提供。"""
    return ui.Row(
        spacing=ui.SPACE["2"],
        vertical_alignment=ui.CrossAxisAlignment.CENTER,
        controls=[
            ui.Icon(ui.Icons.SCHEDULE, size=ui.ICON_SIZE["md"], color=TEXT_MUTED),
            time_box(HOUR_OPTIONS, hour, on_pick=on_hour),
            ui.Text(
                ":",
                size=ui.FONT_SIZE["body"],
                weight=ui.FontWeight.W_600,
                color=TEXT_MUTED,
            ),
            time_box(MINUTE_OPTIONS, minute, on_pick=on_minute),
        ],
    )


def build_background_draft(form: FormRegistry) -> BackgroundJobDraft:
    """从外层表单登记表读出最新值，组装成服务层草稿。

    Args:
        form: 表单组件每次渲染都会更新的登记表。

    Returns:
        :class:`BackgroundJobDraft`；间隔数值解析失败时给 ``0``，由服务层统一
        校验并给出「间隔需为正整数」。
    """
    def read_buffer(key: str) -> str:
        value = form.get(key)
        if isinstance(value, TextBuffer):
            return value.value.strip()
        return str(value or "").strip()

    raw_interval = read_buffer("interval_value")
    try:
        interval_value = int(raw_interval)
    except ValueError:
        interval_value = 0
    daily = form.get("daily_time")
    run_at = form.get("run_at")
    return BackgroundJobDraft(
        name=read_buffer("name"),
        kind=str(form.get("kind") or JobKind.NOTIFY.value),
        schedule_kind=str(form.get("schedule_kind") or JobScheduleKind.INTERVAL.value),
        interval_value=interval_value,
        interval_unit=str(form.get("interval_unit") or IntervalUnit.MINUTES.value),
        daily_time=daily if isinstance(daily, time) else None,
        run_at=run_at if isinstance(run_at, datetime) else None,
        message=read_buffer("message"),
        script_path=read_buffer("script_path"),
        script_args=read_buffer("script_args"),
    )


@ui.component
def BackgroundTaskForm(form: FormRegistry) -> ui.Control:
    """新建后台任务表单。调用方用 ``key`` 区分每次打开，从而重置输入状态。"""
    name = ui.use_ref(lambda: TextBuffer("")).current
    interval_text = ui.use_ref(lambda: TextBuffer("10")).current
    message = ui.use_ref(lambda: TextBuffer("")).current
    script_path = ui.use_ref(lambda: TextBuffer("")).current
    script_args = ui.use_ref(lambda: TextBuffer("")).current
    calendar_ref = ui.use_ref(lambda: CalendarBuffer()).current

    initial_run = default_run_at(datetime.now())
    kind, set_kind = ui.use_state(JobKind.NOTIFY.value)
    schedule_kind, set_schedule_kind = ui.use_state(JobScheduleKind.INTERVAL.value)
    interval_unit, set_interval_unit = ui.use_state(IntervalUnit.MINUTES.value)
    daily_time, set_daily_time = ui.use_state(time(9, 0))
    run_at, set_run_at = ui.use_state(initial_run)

    picker_open, set_picker_open = ui.use_state(False)
    draft_date, set_draft_date = ui.use_state(initial_run.date())
    draft_time, set_draft_time = ui.use_state(initial_run.time())

    def pick_kind(value: str) -> None:
        set_kind(value)
        if value == JobKind.REFRESH.value:
            set_schedule_kind(JobScheduleKind.INTERVAL.value)

    def pick_hour(hour: int) -> None:
        set_daily_time(daily_time.replace(hour=hour))

    def pick_minute(minute: int) -> None:
        set_daily_time(daily_time.replace(minute=minute))

    def pick_draft_hour(hour: int) -> None:
        set_draft_time(draft_time.replace(hour=hour))

    def pick_draft_minute(minute: int) -> None:
        set_draft_time(draft_time.replace(minute=minute))

    def pick_day(day: date) -> None:
        set_draft_date(day)

    def open_picker() -> None:
        set_draft_date(run_at.date())
        set_draft_time(run_at.time())
        calendar_ref.calendar = ui.Calendar(value=run_at.date(), on_select=pick_day)
        set_picker_open(True)

    def close_picker() -> None:
        set_picker_open(False)

    def confirm_picker() -> None:
        set_run_at(datetime.combine(draft_date, draft_time).replace(second=0, microsecond=0))
        set_picker_open(False)

    form.update(
        name=name,
        kind=kind,
        schedule_kind=schedule_kind,
        interval_value=interval_text,
        interval_unit=interval_unit,
        daily_time=daily_time,
        run_at=run_at,
        message=message,
        script_path=script_path,
        script_args=script_args,
    )

    def picker_dialog() -> ui.AlertDialog | None:
        calendar = calendar_ref.calendar
        if not picker_open or calendar is None:
            return None
        return ui.AlertDialog(
            modal=True,
            scrollable=True,
            title="选择触发时间",
            content=ui.Column(
                width=CALENDAR_WIDTH,
                tight=True,
                spacing=ui.SPACE["3"],
                controls=[
                    ui.Container(content=calendar.ui()),
                    _clock_selector(
                        draft_time.hour,
                        draft_time.minute,
                        on_hour=pick_draft_hour,
                        on_minute=pick_draft_minute,
                    ),
                ],
            ),
            actions=[
                ui.Button("取消", on_click=lambda _: close_picker()),
                ui.Button(
                    "完成",
                    icon=ui.Icons.CHECK,
                    style_type=ui.StyleType.PRIMARY,
                    on_click=lambda _: confirm_picker(),
                ),
            ],
        )

    ui.use_dialog(picker_dialog())

    rows: list[ui.Control] = [
        form_row("任务名称", text_field(name, "例如：喝水提醒 / 夜间备份"), required=True),
        form_row(
            "任务类型",
            SegmentedChoice(
                _KIND_ITEMS,
                selected=kind,
                on_change=pick_kind,
            ),
        ),
    ]

    if kind == JobKind.REFRESH.value:
        rows.append(
            form_row(
                "调度方式",
                ui.Text(
                    "间隔循环（固定）",
                    size=ui.FONT_SIZE["body"],
                    color=ui.Colors.ON_SURFACE,
                ),
            )
        )
    else:
        rows.append(
            form_row(
                "调度方式",
                SegmentedChoice(
                    _SCHEDULE_ITEMS,
                    selected=schedule_kind,
                    on_change=set_schedule_kind,
                ),
            )
        )

    if schedule_kind == JobScheduleKind.INTERVAL.value or kind == JobKind.REFRESH.value:
        rows.append(
            form_row(
                "执行间隔",
                ui.Row(
                    spacing=ui.SPACE["2"],
                    vertical_alignment=ui.CrossAxisAlignment.CENTER,
                    controls=[
                        text_field(interval_text, "10", width=96),
                        SegmentedChoice(
                            _UNIT_ITEMS,
                            selected=interval_unit,
                            on_change=set_interval_unit,
                        ),
                    ],
                ),
            )
        )
    elif schedule_kind == JobScheduleKind.DAILY.value:
        rows.append(
            form_row(
                "每天时刻",
                _clock_selector(
                    daily_time.hour,
                    daily_time.minute,
                    on_hour=pick_hour,
                    on_minute=pick_minute,
                ),
            )
        )
    else:
        rows.append(form_row("触发时间", moment_field(run_at, open_picker)))

    if kind == JobKind.NOTIFY.value:
        rows.append(
            form_row(
                "通知内容",
                text_field(message, "例如：起来喝口水，活动一下", multiline=True),
                required=True,
            )
        )
    elif kind == JobKind.SCRIPT.value:
        rows.extend(
            [
                form_row(
                    "脚本路径",
                    text_field(
                        script_path,
                        "例如：scripts/cleanup.py 或 backup.bat",
                    ),
                    required=True,
                ),
                form_row(
                    "执行参数",
                    text_field(script_args, "可选，例如：--verbose output.txt"),
                ),
            ]
        )
    else:
        rows.append(
            form_row(
                "刷新说明",
                ui.Text(
                    "每次触发都会重新载入日程与日历数据，界面同步更新。",
                    size=ui.FONT_SIZE["small"],
                    color=ui.Colors.ON_SURFACE_VARIANT,
                ),
            )
        )

    if kind == JobKind.SCRIPT.value:
        rows.append(
            ui.Text(
                "支持 .py / .bat / .cmd / .sh / .ps1 与可执行文件；相对路径按项目根目录解析。",
                size=ui.FONT_SIZE["caption"],
                color=TEXT_MUTED,
            )
        )

    return ui.Column(
        width=FORM_WIDTH,
        spacing=ui.SPACE["2"] + 2,
        tight=True,
        controls=rows,
    )