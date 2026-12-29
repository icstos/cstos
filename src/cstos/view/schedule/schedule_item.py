"""列表日程行：勾选、标题、子日程进度、角标与行内操作。

两种形态共用一套排版，只差两处：**子日程缩进一格**、手柄换成 ``↳`` 这样的向导图标，
父日程标题后面多一枚 ``1/3`` 的进度角标。这样一眼就能看出"哪条属于谁"，
不必再画树线。

拖拽交给 :mod:`cstos.view.schedule.dragdrop` 的 :class:`~cstos.view.schedule.dragdrop.DragRow`：
拖到某条的上沿 = 排到它前面，拖到它身上 = 收成子日程，拖到底部空白 = 独立日程。
能抓的是行首那一整条左侧区域（手柄图标 + 行首留白），不是图标那一小块。

悬停只改状态、不直接改控件属性：组件树是 frozen 的，任何 ``control.update()``
都会抛异常；状态变化触发整行重渲染才是这套范式的正确写法。
"""
from __future__ import annotations

from collections.abc import Callable

import ui

from cstos.models.schedule.enums import ScheduleStatus
from cstos.models.schedule.state import ScheduleRow
from cstos.view.hooks import hover_entered
from cstos.view.schedule.badges import badge, due_badge, progress_badge, project_badge
from cstos.view.schedule.controls import icon_action
from cstos.view.schedule.design import (
    QUADRANT_COLOR,
    SUCCESS_TEXT,
    TEXT_MUTED,
    TEXT_PRIMARY,
    TEXT_SECONDARY,
    quadrant_tint,
)
from cstos.view.schedule.dragdrop import (
    DRAG_ZONE_WIDTH,
    DragRow,
    DropIntent,
    schedule_ghost,
)

__all__ = ["ScheduleRowItem"]

#: 子日程相对父日程缩进的像素：一粒图标那么宽，正好把"它属于上面那条"说出来。
CHILD_INDENT: int = 22

type ScheduleHandler = Callable[[int], None]
type DropHandler = Callable[[int, DropIntent, int], None]


@ui.component
def ScheduleRowItem(
    row: ScheduleRow,
    *,
    on_toggle: ScheduleHandler,
    on_edit: ScheduleHandler,
    on_delete: ScheduleHandler,
    on_add_child: ScheduleHandler,
    on_promote: ScheduleHandler,
    on_drop: DropHandler,
) -> ui.Control:
    """一条日程（父日程或子日程）。"""
    hovered, set_hovered = ui.use_state(False)

    schedule = row.schedule
    is_completed = schedule.status == ScheduleStatus.COMPLETED.value
    quadrant = schedule.quadrant.value
    accent = QUADRANT_COLOR[quadrant]

    def handle_hover(event: ui.HoverEvent) -> None:
        # 悬停载荷可能是 bool，也可能是 "true"/"false" 字符串；交给 cs-ui 归一。
        value = hover_entered(event.data)
        if value != hovered:
            set_hovered(value)

    labels = [item.strip() for item in schedule.labels.split(",") if item.strip()]
    project_chip = project_badge(schedule.project)

    def body(handle_view: ui.Control, nesting: bool) -> ui.Control:
        """行内容；``handle_view`` 是行首那枚手柄图标，``nesting`` 为真时换成"收进来"的样子。"""
        return ui.GestureDetector(
            content=ui.Container(
                content=ui.Row(
                    controls=[
                        handle_view,
                        ui.IconButton(
                            icon=(
                                ui.Icons.CHECK_CIRCLE
                                if is_completed
                                else ui.Icons.RADIO_BUTTON_UNCHECKED
                            ),
                            icon_color=SUCCESS_TEXT if is_completed else TEXT_MUTED,
                            icon_size=ui.ICON_SIZE["xl"],
                            tooltip="标记未完成" if is_completed else "标记完成",
                            on_click=lambda _: on_toggle(schedule.id),
                            style=ui.ButtonStyle(padding=ui.Padding.all(6)),
                        ),
                        ui.Column(
                            controls=[
                                ui.Row(
                                    controls=[
                                        ui.Text(
                                            spans=[
                                                ui.TextSpan(
                                                    text=schedule.title,
                                                    style=ui.TextStyle(
                                                        size=ui.FONT_SIZE["body"],
                                                        weight=ui.FontWeight.W_500,
                                                        color=(
                                                            TEXT_MUTED
                                                            if is_completed
                                                            else TEXT_PRIMARY
                                                        ),
                                                        decoration=(
                                                            ui.TextDecoration.LINE_THROUGH
                                                            if is_completed
                                                            else None
                                                        ),
                                                    ),
                                                )
                                            ],
                                            max_lines=1,
                                            overflow=ui.TextOverflow.ELLIPSIS,
                                            expand=True,
                                        ),
                                        *(
                                            [
                                                progress_badge(
                                                    row.done_children,
                                                    row.children,
                                                    ui.Colors.PRIMARY
                                                    if row.done_children == row.children
                                                    else TEXT_SECONDARY,
                                                )
                                            ]
                                            if row.has_children
                                            else []
                                        ),
                                    ],
                                    spacing=ui.SPACE["2"],
                                    vertical_alignment=ui.CrossAxisAlignment.CENTER,
                                ),
                                *(
                                    [
                                        ui.Text(
                                            value=schedule.note,
                                            size=ui.FONT_SIZE["caption"],
                                            color=TEXT_MUTED,
                                            max_lines=1,
                                            overflow=ui.TextOverflow.ELLIPSIS,
                                            italic=True,
                                        )
                                    ]
                                    if schedule.note
                                    else []
                                ),
                            ],
                            spacing=2,
                            alignment=ui.MainAxisAlignment.CENTER,
                            expand=True,
                        ),
                        *([project_chip] if project_chip is not None else []),
                        *([due_badge(schedule)] if schedule.due_date else []),
                        *(
                            [
                                ui.Row(
                                    controls=[
                                        badge(label, TEXT_SECONDARY, pill=True)
                                        for label in labels
                                    ],
                                    wrap=True,
                                    spacing=ui.SPACE["2"],
                                    run_spacing=ui.SPACE["1"],
                                )
                            ]
                            if labels
                            else []
                        ),
                        icon_action(
                            (
                                ui.Icons.FORMAT_INDENT_DECREASE
                                if row.is_child
                                else ui.Icons.SUBDIRECTORY_ARROW_RIGHT
                            ),
                            "提升为独立日程" if row.is_child else "新建子日程",
                            (
                                (lambda _: on_promote(schedule.id))
                                if row.is_child
                                else (lambda _: on_add_child(schedule.id))
                            ),
                        ),
                        icon_action(ui.Icons.EDIT_OUTLINED, "编辑", lambda _: on_edit(schedule.id)),
                        icon_action(
                            ui.Icons.DELETE_OUTLINE, "删除", lambda _: on_delete(schedule.id)
                        ),
                    ],
                    alignment=ui.MainAxisAlignment.START,
                    vertical_alignment=ui.CrossAxisAlignment.CENTER,
                    spacing=ui.SPACE["2"] + 2,
                ),
                padding=ui.Padding.only(
                    left=ui.SPACE["3"] + (CHILD_INDENT if row.is_child else 0),
                    right=ui.SPACE["3"],
                    top=ui.SPACE["2"] + 2,
                    bottom=ui.SPACE["2"] + 2,
                ),
                border_radius=ui.RADIUS["lg"],
                bgcolor=(
                    quadrant_tint(quadrant, 0.12)
                    if nesting
                    else ui.overlay(0.04)
                    if hovered
                    else ui.Colors.SURFACE
                ),
                # 描边只换颜色不换厚度：悬停到"收进来"时行不会跳一下
                border=ui.Border.all(
                    1, accent if nesting else ui.Colors.OUTLINE_VARIANT
                ),
                animate=ui.Animation(ui.DURATION["fast"], ui.AnimationCurve.EASE_OUT),
                on_hover=handle_hover,
            ),
            mouse_cursor=ui.MouseCursor.CLICK,
            on_double_tap=lambda _: on_edit(schedule.id),
        )

    return DragRow(
        key=f"schedule-{schedule.id}",
        schedule_id=schedule.id,
        color=ui.Colors.PRIMARY,
        ghost=schedule_ghost(schedule, accent),
        handle=(
            ui.Icons.SUBDIRECTORY_ARROW_RIGHT
            if row.is_child
            else ui.Icons.DRAG_INDICATOR
        ),
        handle_size=ui.ICON_SIZE["md"],
        # 拖拽区从行的左边缘起算：子日程多出来的那段缩进属于"行首留白"，
        # 也算在里面，手指落在缩进上一样能拖。
        zone_width=DRAG_ZONE_WIDTH + (CHILD_INDENT if row.is_child else 0),
        render=body,
        # 只有"子日程"不能当父级；已经有子日程的父日程照样能再收一个
        can_host=not row.is_child,
        on_drop=on_drop,
        # 点在上沿那条落在带上时，和点行身一样进编辑 —— 不留看不见的死区
        on_tap=lambda: on_edit(schedule.id),
    )
