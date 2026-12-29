"""日程表单：新建 / 编辑对话框的内容区。

排版一律交给 cs-ui 的 :class:`~ui.layout.form_row.FormRow`：左边一列标签、右边控件，
标签右对齐并自动补冒号，控件吃掉剩余宽度 —— 每行字段的左边缘、右边缘各成一条线，
标签与控件纵向居中。字段自己不再带 ``label``，避免同一张表单里出现"标签在上"和
"标签在左"两种气质。

截止时间为什么用一个"假输入框 + 日历与时刻对话框"，而不是现成的 ``DateInput`` /
``DateTimeInput``：这两个控件的面板挂在**页面浮层**，而 Flutter 的对话框是路由，永远画在
浮层之上 —— 面板会整块藏在对话框背后（真机截图确认过）。所以这一行做成"看起来像单行
输入框的可点区域"，点开再弹一个自带 ``ui.Calendar`` 与 :class:`~cstos.view.schedule.due_picker.TimeSelector`
的小对话框：日历与时刻都在对话框里，层级天然正确，也和 Material 自带日期选择器的形态一致。

对话框里的操作是"草稿 -> 完成才生效"：点日期只改草稿并留在对话框里（还要选时刻），
点「完成」才把（日期，时刻）一起交给表单；「取消」原样丢弃，「清除」回到不限期。
全天 = 只到日期（``time`` 为 ``None``）；定时 = 日期 + 到分钟的时刻。

表单值不放在 ``use_state`` 里逐字回写（那会让每次敲键都重渲染整棵控件树）：
三个文本框各自写进一份 :class:`TextBuffer`，选择项（重要度 / 紧急度 / 分类）用
``use_state`` 持有，截止时间用两个 ``use_state``（日期 + 可选时刻）驱动显示与选择器，
并镜像进 :class:`DueBuffer` 供保存时读取。渲染时把这些
数据对象登记到外层 ``form`` 字典，保存按钮点击时读 ``form`` 拿最新值 —— 唯一来源
是数据对象，不是某个控件属性。

"编辑缓冲区"是视图的临时状态：只有提交时才整体交给视图模型，避免逐字触发业务层。
它不含判断规则，因此不违反"视图无业务逻辑"。

两个维度（重要度 / 紧急度）而不是一维优先级：这是艾森豪威尔矩阵的输入，象限由
:mod:`cstos.models.schedule.quadrant` 统一派生，表单只负责收集两个取值，不做任何换算。
"""
from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime

import ui

from cstos.models.schedule.constants import (
    CATEGORY_LABEL,
    IMPORTANCE_LABEL,
    URGENCY_LABEL,
)
from cstos.models.schedule.due import default_due_time
from cstos.models.schedule.enums import Category
from cstos.models.schedule.quadrant import Level, Quadrant, levels_of
from cstos.models.schedule.schedule import Schedule
from cstos.view.schedule.design import CATEGORY_ICON
from cstos.view.schedule.due_picker import TimeSelector
from cstos.view.schedule.form_kit import (
    CALENDAR_WIDTH,
    FORM_WIDTH,
    CalendarBuffer,
    DueBuffer,
    FormRegistry,
    TextBuffer,
    due_field,
    form_row,
    text_field,
)
from cstos.view.schedule.formatting import format_timestamp
from cstos.view.schedule.segments import SegmentedChoice

__all__ = ["ScheduleForm"]

#: 新日程的默认落点：重要、但不紧急 —— 刚记下来的事多半还得挑时间做。
DEFAULT_IMPORTANCE: str = Level.HIGH.value
DEFAULT_URGENCY: str = Level.LOW.value


def _level_choice(
    labels: dict[str, str],
    selected: str,
    on_change: Callable[[str], None],
) -> ui.Control:
    """两个维度的两档选择：``重要 / 一般``、``紧急 / 不急``。

    两个维度共用同一个渲染函数 —— 同一张表单里两块选择必须长得一模一样，
    否则用户会以为它们分量不同。
    """
    return SegmentedChoice(
        (
            (Level.HIGH.value, labels[Level.HIGH.value], None),
            (Level.LOW.value, labels[Level.LOW.value], None),
        ),
        selected=selected,
        on_change=on_change,
    )


@ui.component
def ScheduleForm(
    schedule: Schedule | None,
    form: FormRegistry,
    *,
    seed: Quadrant | None = None,
    parent: Schedule | None = None,
) -> ui.Control:
    """日程表单。调用方用 ``key`` 区分新建 / 编辑，从而重置内部输入状态。

    Args:
        schedule: 编辑目标；``None`` 表示新建。
        form: 取值登记表，保存按钮从这里读最新值。
        seed: 新建时的象限初值 —— 从四象限卡片点「+」进来，落在那一格。
        parent: 父日程 —— 从某行的「＋」进来时，新日程是它的子日程。
    """
    title = ui.use_ref(lambda: TextBuffer(schedule.title if schedule else "")).current
    labels = ui.use_ref(lambda: TextBuffer(schedule.labels if schedule else "")).current
    note = ui.use_ref(lambda: TextBuffer(schedule.note if schedule else "")).current
    due_ref = ui.use_ref(lambda: DueBuffer()).current
    calendar_ref = ui.use_ref(lambda: CalendarBuffer()).current

    # 已确定的截止时间（表单值）：日期 + 可选时刻（``None`` = 全天）。
    due_date, set_due_date = ui.use_state(schedule.due_date if schedule else None)
    due_time, set_due_time = ui.use_state(schedule.due_time if schedule else None)
    picker_open, set_picker_open = ui.use_state(False)

    # 对话框里的草稿：点「完成」才回写上面两个值，所以「取消」天然不脏数据。
    draft_date, set_draft_date = ui.use_state(schedule.due_date if schedule else None)
    draft_time, set_draft_time = ui.use_state(
        schedule.due_time
        if schedule is not None and schedule.due_time is not None
        else default_due_time(datetime.now())
    )
    # 全天：编辑只到日期的日程时原样呈现，不偷偷改成定时；新日程默认「定时」，
    # 所以新建时只要一选日期，截止时间就精确到分钟。
    all_day, set_all_day = ui.use_state(
        schedule is not None and schedule.due_date is not None and schedule.due_time is None
    )

    # 初值优先级：编辑取自己 → 从卡片进来看那一格 → 从某行进来看父日程 → 默认。
    # 子日程默认跟着父日程的象限走，省得"挂上去之后又跳到别的格"。
    default_importance, default_urgency = (
        levels_of(seed)
        if seed is not None
        else (parent.importance, parent.urgency)
        if parent is not None
        else (DEFAULT_IMPORTANCE, DEFAULT_URGENCY)
    )
    importance, set_importance = ui.use_state(
        schedule.importance if schedule else default_importance
    )
    urgency, set_urgency = ui.use_state(schedule.urgency if schedule else default_urgency)
    category, set_category = ui.use_state(
        schedule.category if schedule else Category.WORK.value
    )

    def pick_day(day: date) -> None:
        """点中某一天：只记进草稿，对话框不收起 —— 还要选时刻，再点「完成」。"""
        set_draft_date(day)

    def pick_hour(hour: int) -> None:
        """选小时：只换钟点，分钟保持用户已选的值。"""
        set_draft_time(draft_time.replace(hour=hour))

    def pick_minute(minute: int) -> None:
        """选分钟：只换分钟，小时保持用户已选的值。"""
        set_draft_time(draft_time.replace(minute=minute))

    def open_picker() -> None:
        """打开对话框：草稿复位成当前截止时间（没有时刻就给下一个整点）。"""
        set_draft_date(due_date)
        set_draft_time(
            due_time if due_time is not None else default_due_time(datetime.now())
        )
        set_all_day(due_date is not None and due_time is None)
        calendar_ref.calendar = ui.Calendar(value=due_date, on_select=pick_day)
        set_picker_open(True)

    def close_picker() -> None:
        """取消：丢弃草稿，表单值一点不变。"""
        set_picker_open(False)

    def confirm_picker() -> None:
        """完成：把草稿（日期 + 时刻 / 全天）一起写回表单值并收起。"""
        set_due_date(draft_date)
        set_due_time(None if draft_date is None or all_day else draft_time)
        set_picker_open(False)

    def clear_due() -> None:
        """清除：回到不限期。"""
        set_due_date(None)
        set_due_time(None)
        set_picker_open(False)

    # 每次渲染同步一次引用；保存时读 form 拿到的就是最新值。
    due_ref.value = due_date
    due_ref.time = due_time
    form.update(
        title=title,
        labels=labels,
        note=note,
        due=due_ref,
        importance=importance,
        urgency=urgency,
        category=category,
    )

    def picker_dialog() -> ui.AlertDialog | None:
        """截止时间对话框：月历在上、时刻选择条在下，完成才写入。"""
        calendar = calendar_ref.calendar
        if not picker_open or calendar is None:
            return None
        actions: list[ui.Control] = []
        if draft_date is not None:
            actions.append(ui.Button("清除", on_click=lambda _: clear_due()))
        actions.append(ui.Button("取消", on_click=lambda _: close_picker()))
        actions.append(
            ui.Button(
                "完成",
                icon=ui.Icons.CHECK,
                style_type=ui.StyleType.PRIMARY,
                on_click=lambda _: confirm_picker(),
            )
        )
        return ui.AlertDialog(
            modal=True,
            scrollable=True,
            title="选择截止时间",
            content=ui.Column(
                width=CALENDAR_WIDTH,
                tight=True,
                spacing=ui.SPACE["3"],
                controls=[
                    ui.Container(content=calendar.ui()),
                    TimeSelector(
                        draft_time.hour,
                        draft_time.minute,
                        all_day=all_day,
                        on_hour=pick_hour,
                        on_minute=pick_minute,
                        on_all_day=set_all_day,
                    ),
                ],
            ),
            actions=actions,
        )

    # 对话框：hooks 必须每帧无条件调用，关闭时传 None。
    ui.use_dialog(picker_dialog())

    rows: list[ui.Control] = [
        *(
            [
                form_row(
                    "父日程",
                    # 只读一行而不是另做样式：它和下面的字段左边缘对齐，
                    # "这条挂在谁下面"就写在表单最上面
                    text_field(TextBuffer(parent.title), "", disabled=True),
                )
            ]
            if parent is not None
            else []
        ),
        form_row(
            "日程标题",
            text_field(title, "例如：产品评审会"),
            required=True,
        ),
        form_row(
            "重要度",
            _level_choice(IMPORTANCE_LABEL, importance, set_importance),
        ),
        form_row(
            "紧急度",
            _level_choice(URGENCY_LABEL, urgency, set_urgency),
        ),
        form_row(
            "分类",
            SegmentedChoice(
                tuple(
                    (value, CATEGORY_LABEL[value], CATEGORY_ICON[value])
                    for value in (
                        Category.WORK.value,
                        Category.STUDY.value,
                        Category.LIFE.value,
                    )
                ),
                selected=category,
                on_change=set_category,
            ),
        ),
        form_row(
            "截止时间",
            due_field(due_date, due_time, open_picker),
        ),
        form_row("标签", text_field(labels, "可选，用逗号分隔，例如：会议, 客户, 本周")),
        form_row(
            "备注",
            text_field(note, "可选，补充地点、链接或相关人…", multiline=True),
        ),
    ]

    if schedule is not None:
        # 创建时间是库里自动写的，只读展示；做成输入框是为了和其它行等高
        rows.append(
            form_row(
                "创建时间",
                text_field(
                    TextBuffer(format_timestamp(schedule.created_at)), "", disabled=True
                ),
            )
        )

    return ui.Column(
        width=FORM_WIDTH,
        spacing=ui.SPACE["2"] + 2,  # 10：七行叠起来不超过最小窗口的对话框可视区
        tight=True,
        controls=rows,
    )