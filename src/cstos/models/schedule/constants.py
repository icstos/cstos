"""展示文案常量：业务语义到中文标签的唯一映射。

业务语义到中文标签只在这里定义一份：服务层用它做搜索匹配，视图层用它做胶囊文案，
改一处两边同步，也便于 Agent 静态核对"界面上出现的词"与"搜索能命中的词"是否一致。

四象限的四个名字刻意写成动词短语（立即做 / 计划做 / 委托做 / 稍后做）：
用户扫一眼就知道下一步动作，而不是再去换算"重要 + 紧急 = 什么"。

颜色 / 图标属于视觉设计，见 :mod:`cstos.view.schedule.design`。
"""
from __future__ import annotations

from cstos.models.schedule.enums import (
    Category,
    FilterStatus,
    IntervalUnit,
    JobKind,
    JobScheduleKind,
    RunStatus,
    ScheduleStatus,
)
from cstos.models.schedule.quadrant import Level, Quadrant

__all__ = [
    "CATEGORY_LABEL",
    "IMPORTANCE_LABEL",
    "INTERVAL_UNIT_LABEL",
    "JOB_KIND_LABEL",
    "QUADRANT_HINT",
    "QUADRANT_LABEL",
    "QUADRANT_TRAIT",
    "JOB_SCHEDULE_KIND_LABEL",
    "RUN_STATUS_LABEL",
    "SCHEDULE_STATUS_LABEL",
    "STATUS_LABEL",
    "URGENCY_LABEL",
]

IMPORTANCE_LABEL: dict[str, str] = {
    Level.HIGH.value: "重要",
    Level.LOW.value: "一般",
}
URGENCY_LABEL: dict[str, str] = {
    Level.HIGH.value: "紧急",
    Level.LOW.value: "不急",
}
QUADRANT_LABEL: dict[str, str] = {
    Quadrant.DO_NOW.value: "立即做",
    Quadrant.PLAN.value: "计划做",
    Quadrant.DELEGATE.value: "委托做",
    Quadrant.LATER.value: "稍后做",
}
#: 卡片抬头上的两个维度，写成「重要·紧急」—— 让 2×2 的两根轴在每一格里都看得见。
QUADRANT_TRAIT: dict[str, str] = {
    Quadrant.DO_NOW.value: "重要·紧急",
    Quadrant.PLAN.value: "重要·不急",
    Quadrant.DELEGATE.value: "一般·紧急",
    Quadrant.LATER.value: "一般·不急",
}
#: 悬停说明：一句"为什么"。
QUADRANT_HINT: dict[str, str] = {
    Quadrant.DO_NOW.value: "重要且紧急：马上处理",
    Quadrant.PLAN.value: "重要不紧急：安排时间做",
    Quadrant.DELEGATE.value: "紧急不重要：交给别人做",
    Quadrant.LATER.value: "不重要也不紧急：有空再说",
}
CATEGORY_LABEL: dict[str, str] = {
    Category.WORK.value: "工作",
    Category.STUDY.value: "学习",
    Category.LIFE.value: "生活",
}
SCHEDULE_STATUS_LABEL: dict[str, str] = {
    ScheduleStatus.PENDING.value: "进行中",
    ScheduleStatus.COMPLETED.value: "已完成",
}
STATUS_LABEL: dict[str, str] = {
    FilterStatus.ALL.value: "全部",
    **SCHEDULE_STATUS_LABEL,
}

#: 后台任务：形态 / 调度方式 / 间隔单位 / 执行结果的中文标签。
JOB_KIND_LABEL: dict[str, str] = {
    JobKind.NOTIFY.value: "通知提醒",
    JobKind.SCRIPT.value: "定时脚本",
    JobKind.REFRESH.value: "数据刷新",
}
JOB_SCHEDULE_KIND_LABEL: dict[str, str] = {
    JobScheduleKind.INTERVAL.value: "间隔循环",
    JobScheduleKind.DAILY.value: "每天定时",
    JobScheduleKind.ONCE.value: "单次触发",
}
INTERVAL_UNIT_LABEL: dict[str, str] = {
    IntervalUnit.SECONDS.value: "秒",
    IntervalUnit.MINUTES.value: "分钟",
    IntervalUnit.HOURS.value: "小时",
}
RUN_STATUS_LABEL: dict[str, str] = {
    RunStatus.SUCCESS.value: "成功",
    RunStatus.FAILED.value: "失败",
}