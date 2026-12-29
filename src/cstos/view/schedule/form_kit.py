"""日程与后台任务表单共用的输入控件、尺寸常量与缓冲对象。

两个对话框共用同一套排版与输入样式：标签在左、控件在右；文本框用
:class:`TextBuffer` 暂存，保存时从外层登记表 :type:`FormRegistry` 读最新值，
避免逐字触发整棵控件树重渲染。
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, time

import ui

from cstos.view.schedule.formatting import format_datetime_label

__all__ = [
    "CALENDAR_WIDTH",
    "CONTROL_HEIGHT",
    "FORM_LABEL_WIDTH",
    "FORM_WIDTH",
    "CalendarBuffer",
    "DueBuffer",
    "FormRegistry",
    "TextBuffer",
    "clickable_field",
    "due_field",
    "form_row",
    "moment_field",
    "outline_border",
    "text_field",
]

#: 标签列宽：与 cs-ui ``FormRow`` 的默认值同值，每行叠起来左边缘才齐。
FORM_LABEL_WIDTH: int = 96

#: 表单宽度。控件一律铺满标签右侧，对话框宽度因此由这里定一次，
#: 不会随某个字段的文案长短忽胖忽瘦。
FORM_WIDTH: int = 460

#: 单行控件高度：dense 文本框的自然高度。自绘的日期外壳也取这个值，
#: 一行高出一截，整张表单看着就像没做完。
CONTROL_HEIGHT: int = 31

#: 日期对话框的宽度（月历吃满它，时刻条也在同一列里）。
#: 420 而不是 360：时刻条一行要放「图标 + 时间 + 两个 84 宽的下拉 + 冒号 + 定时/全天」
#: —— cs-ui 1.2 的下拉自带展开箭头，360 会把两位数裁成一位（真机截图确认过）。
CALENDAR_WIDTH: int = 420


@dataclass(slots=True)
class TextBuffer:
    """文本框的临时缓冲：每次按键写这里，保存时读一次 ``value``。

    刻意不走 ``use_state``（逐字回写会重渲染整棵控件树），也不依赖控件自身的
    ``value``（渲染期重建时容易把光标顶回行首）。
    """

    value: str = ""


@dataclass(slots=True)
class DueBuffer:
    """截止时间的取值出口：显示由 ``use_state`` 驱动，这里镜像最新值给保存用。

    ``value`` 是本地纯日期（``None`` = 不限期）；``time`` 是当天的本地墙钟时刻
    （``None`` = 只到日期的全天截止）。两者总是成对更新，不留"有时刻没日期"。
    """

    value: date | None = None
    time: time | None = None


@dataclass(slots=True)
class CalendarBuffer:
    """本次打开对话框所用的 :class:`ui.Calendar` 实例。

    放进 ``use_ref`` 而不是每帧新建：日历自己记着"正在翻到哪个月"，表单因
    选时分而重渲染时，新建实例会把视图拽回选中日期所在的月份。每次打开
    选择器时重建一颗，从当前值开始看。
    """

    calendar: ui.Calendar | None = None


type FormRegistry = dict[str, object]


def outline_border() -> dict[ui.ControlState, ui.OutlineInputBorder]:
    """输入框描边（常规 / 聚焦两态）：与 cs-ui 输入类控件同一套。

    每次现造一份而不是共用模块级字典 —— 控件初始化时若就地改写样式对象，
    两个字段会互相染色。
    """
    return ui.outline_input(
        ui.RADIUS["lg"],
        ui.Colors.OUTLINE_VARIANT,
        ui.Colors.PRIMARY,
    )


def text_field(
    buffer: TextBuffer,
    hint: str,
    *,
    multiline: bool = False,
    disabled: bool = False,
    width: int | None = None,
) -> ui.TextField:
    """一列文本输入：标签交给外层 FormRow，控件本身不带 label。"""
    return ui.TextField(
        value=buffer.value,
        hint_text=hint,
        multiline=multiline,
        # 两行起：多行输入再高一点，整张表在最小窗口（560 高）里就装不下了
        min_lines=2 if multiline else None,
        dense=True,
        filled=False,
        disabled=disabled,
        width=width,
        text_size=ui.FONT_SIZE["body"],
        border=outline_border(),
        hover_color=ui.state_layer("hover", role=ui.Colors.PRIMARY),
        cursor_color=ui.Colors.PRIMARY,
        selection_color=ui.Colors.with_opacity(0.24, ui.Colors.PRIMARY),
        on_change=(
            None
            if disabled
            else lambda event: setattr(buffer, "value", event.data or "")
        ),
    )


def form_row(label: str, control: ui.Control, *, required: bool = False) -> ui.Control:
    """一行字段：左标签、右控件，纵向居中；所有表单共用这一处。"""
    return ui.FormRow(
        label=label,
        label_width=FORM_LABEL_WIDTH,
        required=required,
        control=control,
        label_align=ui.CrossAxisAlignment.CENTER,
    )


def clickable_field(
    text: str,
    *,
    empty: bool,
    tooltip: str,
    on_click: Callable[[], None],
) -> ui.Control:
    """长得像单行输入框、整块可点的字段外壳。

    用自绘容器而不是只读 ``TextField``：``TextField`` 会吞掉指针事件，点框体
    没反应，只有尾巴上的图标能点。
    """
    return ui.Container(
        height=CONTROL_HEIGHT,
        border_radius=ui.RADIUS["lg"],
        border=ui.Border.all(1, ui.Colors.OUTLINE_VARIANT),
        padding=ui.Padding.symmetric(horizontal=ui.SPACE["3"]),
        alignment=ui.Alignment.CENTER_LEFT,
        tooltip=tooltip,
        on_click=lambda _: on_click(),
        ink=True,
        ink_color=ui.state_layer("hover", role=ui.Colors.PRIMARY),
        content=ui.Row(
            spacing=ui.SPACE["2"],
            vertical_alignment=ui.CrossAxisAlignment.CENTER,
            controls=[
                ui.Text(
                    text,
                    size=ui.FONT_SIZE["body"],
                    color=(
                        ui.Colors.ON_SURFACE
                        if not empty
                        else ui.Colors.ON_SURFACE_VARIANT
                    ),
                    max_lines=1,
                    overflow=ui.TextOverflow.ELLIPSIS,
                    expand=True,
                ),
                ui.Icon(
                    ui.Icons.CALENDAR_MONTH,
                    size=18,
                    color=ui.Colors.ON_SURFACE_VARIANT,
                ),
            ],
        ),
    )


def due_field(
    value: date | None,
    moment: time | None,
    on_click: Callable[[], None],
) -> ui.Control:
    """截止时间外壳：定时日程显示完整日期与时刻，全天日程只显示日期。"""
    has_value = value is not None
    text = (
        format_datetime_label(value, moment)
        if has_value
        else "可选，点击选择日期与时间"
    )
    return clickable_field(
        text,
        empty=not has_value,
        tooltip="选择截止时间",
        on_click=on_click,
    )


def moment_field(moment: datetime, on_click: Callable[[], None]) -> ui.Control:
    """单次触发时刻外壳：显示本地日期与分钟精度时刻，整块可点开选择器。"""
    return clickable_field(
        format_datetime_label(moment.date(), moment.time()),
        empty=False,
        tooltip="选择触发日期与时间",
        on_click=on_click,
    )
