"""视图设计规范：语义投影与视觉令牌的唯一出口。

颜色只有两个来源：

1. **M3 角色名**（``ui.Colors.*``）—— 交给 Flutter 在绘制时解析，切主题零成本；
2. **cs-ui 语义三档**（``semantic_text`` / ``semantic`` / ``on_semantic``）—— 文字取 text 档、实底取 fill 档、实底上的字取 on 档，避免同一个绿出现五种色值。

间距 / 圆角 / 字号不在这里定义 —— 组件直接读 ``ui.SPACE`` / ``ui.RADIUS`` /
``ui.FONT_SIZE``，少一层转发就少一处漂移。中文文案来自 :mod:`cstos.models.schedule.constants`，
这里只负责把它们配上颜色与图标。

主题主色、窗口尺寸与明暗模式由宿主统一配置（设置页可改），本模块不重复定义；
四象限的四色顺带承担了"轻重"的语义：红（马上）、蓝（要安排）、橙（可转交）、
灰（不必挂心）。蓝用主题主色而不是黄，是因为"重要不紧急"是长期价值所在，
不该被画成警告色。
"""
from __future__ import annotations

import ui

from cstos.models.schedule.enums import JobKind
from cstos.models.schedule.quadrant import Quadrant

__all__ = [
    "CALENDAR_CHIP_ALPHA",
    "CALENDAR_CHIP_HOVER_ALPHA",
    "CALENDAR_LINE",
    "DUE_COLOR",
    "DUE_ICON",
    "JOB_KIND_COLOR",
    "JOB_KIND_ICON",
    "PROJECT_COLOR",
    "PROJECT_ICON",
    "QUADRANT_COLOR",
    "QUADRANT_EDGE_ALPHA",
    "QUADRANT_EDGE_HOVER_ALPHA",
    "QUADRANT_FILL",
    "QUADRANT_ICON",
    "QUADRANT_ON",
    "QUADRANT_SPINE_ALPHA",
    "QUADRANT_TINT_ALPHA",
    "QUADRANT_TINT_HOVER_ALPHA",
    "QUADRANT_TRACK",
    "SIDEBAR_HEADER_PADDING",
    "SIDEBAR_ROW_PADDING",
    "SIDEBAR_SELECTED_BAR",
    "SIDEBAR_TITLE_SIZE",
    "SIDEBAR_WIDTH",
    "SUCCESS_FILL",
    "SUCCESS_TEXT",
    "TEXT_MUTED",
    "TEXT_PRIMARY",
    "TEXT_SECONDARY",
    "quadrant_tint",
]

#: 侧栏几何量，与 cstos 通讯录列及项目管理侧栏同值，保证并排时
#: 是同一套视觉语言：纯文字标题 + 淡底左竖条选中 + 单行内容。
#: 四元组顺序统一为 (left, right, top, bottom)。
SIDEBAR_WIDTH: int = 208
SIDEBAR_TITLE_SIZE: int = ui.FONT_SIZE["headline"]  # 20
SIDEBAR_HEADER_PADDING: tuple[int, int, int, int] = (16, 16, 14, 10)
SIDEBAR_ROW_PADDING: tuple[int, int, int, int] = (10, 14, 10, 10)
SIDEBAR_SELECTED_BAR: int = 3

#: 文本层级：角色名随主题解析，不写死浅色专用色值。
TEXT_PRIMARY: str = ui.Colors.ON_SURFACE
TEXT_SECONDARY: str = ui.Colors.ON_SURFACE_VARIANT
TEXT_MUTED: str = ui.overlay(0.55)
#: M3 角色没有 success，完成态走 cs-ui 的语义文字档（对比度已解算）。
#: 这些是导入期就定格的模块常量，必须显式指定 ``mode="light"``：应用主题
#: 固定为浅色（见 bootstrap.configure_page），否则在无页面上下文导入时会落到
#: 默认会话，系统深色下会取出深色档色值，和页面主题不一致。
SUCCESS_TEXT: str = ui.semantic_text("success", mode="light")
#: 完成态实底色：日历里的"做完的事"统一用它，
#: 和列表的勾选、页头的百分比环是同一种绿。
SUCCESS_FILL: str = ui.semantic("success", mode="light")

#: 日历：日程条底色取所属象限色 7% —— 与四象限卡片的 5.5% 同一支色，略重一点，
#: 因为它只有 40px 高、还要压住一行字。左侧 3px 的实色竖条负责"一眼分辨类型"。
CALENDAR_CHIP_ALPHA: float = 0.07
CALENDAR_CHIP_HOVER_ALPHA: float = 0.13
#: 时间轴的整点基线：比正文描边淡一档，16 条横线叠在一起也不喧宾夺主。
CALENDAR_LINE: str = ui.Colors.with_opacity(0.6, ui.Colors.OUTLINE_VARIANT)

#: 四象限：text 档给文字与图标、fill/on 档给实底（专注模式胶囊）。
QUADRANT_COLOR: dict[str, str] = {
    Quadrant.DO_NOW.value: ui.semantic_text("danger", mode="light"),
    Quadrant.PLAN.value: ui.Colors.PRIMARY,
    Quadrant.DELEGATE.value: ui.semantic_text("warning", mode="light"),
    Quadrant.LATER.value: TEXT_SECONDARY,
}
QUADRANT_FILL: dict[str, str] = {
    Quadrant.DO_NOW.value: ui.semantic("danger", mode="light"),
    Quadrant.PLAN.value: ui.Colors.PRIMARY,
    Quadrant.DELEGATE.value: ui.semantic("warning", mode="light"),
    Quadrant.LATER.value: ui.Colors.OUTLINE,
}
QUADRANT_ON: dict[str, str] = {
    Quadrant.DO_NOW.value: ui.on_semantic("danger", mode="light"),
    Quadrant.PLAN.value: ui.Colors.ON_PRIMARY,
    Quadrant.DELEGATE.value: ui.on_semantic("warning", mode="light"),
    Quadrant.LATER.value: ui.Colors.SURFACE,
}
#: 四象限小图章里未选中格的描边色：比正文描边重一点，7px 的小方块才看得见。
QUADRANT_TRACK: str = ui.Colors.with_opacity(0.55, ui.Colors.ON_SURFACE_VARIANT)

#: 象限底色的四档透明度：同一支象限色按深浅复用，四格才是"一个家族"而不是四张彩纸。
#: 卡片底 5.5% —— 分区看得出，又不把标题压成彩底；拖拽悬停提到 12%，落点读得出来；
#: 左侧 3px 背脊取 55%，比底重、比文字轻，像书脊一样标出这一格的身份。
QUADRANT_TINT_ALPHA: float = 0.055
QUADRANT_TINT_HOVER_ALPHA: float = 0.12
QUADRANT_EDGE_ALPHA: float = 0.22
QUADRANT_EDGE_HOVER_ALPHA: float = 0.5
QUADRANT_SPINE_ALPHA: float = 0.55


def quadrant_tint(value: str, alpha: float = QUADRANT_TINT_ALPHA) -> str:
    """象限色的透明度投影：卡片底、背脊、描边、插入线都从这里取，色值只有一份。

    Args:
        value: 象限取值（``Quadrant`` 的字符串）。
        alpha: 透明度，取值见 ``QUADRANT_*_ALPHA`` 常量。

    Returns:
        可直接赋给 ``bgcolor`` / ``border`` 的颜色字符串。
    """
    return ui.Colors.with_opacity(alpha, QUADRANT_COLOR[value])
QUADRANT_ICON: dict[str, str] = {
    Quadrant.DO_NOW.value: ui.Icons.FLASH_ON,
    Quadrant.PLAN.value: ui.Icons.EVENT_AVAILABLE,
    Quadrant.DELEGATE.value: ui.Icons.PEOPLE_ALT_OUTLINED,
    Quadrant.LATER.value: ui.Icons.SNOOZE,
}

#: 后台任务：三种形态各有一支色与图标（通知=主色、脚本=第三色、刷新=完成绿）。
JOB_KIND_COLOR: dict[str, str] = {
    JobKind.NOTIFY.value: ui.Colors.PRIMARY,
    JobKind.SCRIPT.value: ui.Colors.TERTIARY,
    JobKind.REFRESH.value: SUCCESS_TEXT,
}
JOB_KIND_ICON: dict[str, str] = {
    JobKind.NOTIFY.value: ui.Icons.NOTIFICATIONS_ACTIVE_OUTLINED,
    JobKind.SCRIPT.value: ui.Icons.TERMINAL,
    JobKind.REFRESH.value: ui.Icons.SYNC,
}

#: 项目：单一口径。项目名称本身不带类别语义，全部走主题主色 + 文件夹图标，
#: 与项目管理模块里的项目图标同源，明暗主题下保持同一族性格。
PROJECT_COLOR: str = ui.Colors.PRIMARY
PROJECT_ICON: str = ui.Icons.FOLDER_OUTLINED

#: 截止日徽标：逾期是"要抓紧"，用 danger 文字档；今天 / 明天是提醒，用 warning；
#: 其余日期只是信息，走次级文字。语气词由 ``view.formatting.format_due`` 给。
DUE_COLOR: dict[str, str] = {
    "overdue": ui.semantic_text("danger", mode="light"),
    "today": ui.semantic_text("warning", mode="light"),
    "soon": ui.semantic_text("warning", mode="light"),
    "plain": TEXT_SECONDARY,
}
DUE_ICON: dict[str, str] = {
    "overdue": ui.Icons.ERROR_OUTLINE,
    "today": ui.Icons.TODAY,
    "soon": ui.Icons.EVENT_OUTLINED,
    "plain": ui.Icons.EVENT_OUTLINED,
}