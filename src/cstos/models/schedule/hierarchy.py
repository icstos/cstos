"""日程层级：父 / 子关系的全部判定与排列，只有这一份。

**只有一层**：一条日程可以挂在另一条**顶级**日程下面，子日程下面不能再挂。再深的
树在这种"今日日程"的界面里既看不出层次，也没有对应的操作收益 —— 一格四象限、
一行一条日程，两层已经够用。

这里的函数全是纯函数、只吃 :class:`~cstos.models.schedule.schedule.Schedule` 列表：视图模型用它算
展示顺序，服务层用它做校验。于是"什么算合法、谁排在谁后面"只写一次，界面和数据库
不会各说各话。
"""
from __future__ import annotations

from collections.abc import Sequence

from cstos.models.schedule.quadrant import Quadrant
from cstos.models.schedule.schedule import Schedule

__all__ = [
    "arrange",
    "children_index",
    "include_children",
    "nest_refusal",
    "parent_refusal",
    "placement_index",
]


def children_index(schedules: Sequence[Schedule]) -> dict[int, list[Schedule]]:
    """父日程 id → 它的子日程（已按 ``sort_order`` 升序）。"""
    index: dict[int, list[Schedule]] = {}
    for schedule in sorted(schedules, key=lambda item: item.sort_order):
        if schedule.parent_id is not None:
            index.setdefault(schedule.parent_id, []).append(schedule)
    return index


def arrange(schedules: Sequence[Schedule]) -> tuple[Schedule, ...]:
    """展示顺序：每条顶级日程后面紧跟它的子日程。

    父日程不在这一批里（比如被搜索或筛选挡掉了）时，它的子日程按原位出场 ——
    不会因为父日程没被搜到就一起消失。
    """
    ordered = sorted(schedules, key=lambda item: item.sort_order)
    present = {schedule.id for schedule in ordered}
    kids = children_index(ordered)
    rows: list[Schedule] = []
    for schedule in ordered:
        if schedule.parent_id is not None and schedule.parent_id in present:
            continue  # 有父日程在场：跟着父日程出场
        rows.append(schedule)
        rows.extend(kids.get(schedule.id, ()))
    return tuple(rows)


def include_children(
    visible: Sequence[Schedule],
    all_schedules: Sequence[Schedule],
) -> tuple[Schedule, ...]:
    """把"在场的父日程"的子日程一并带上。

    父日程被搜到、子日程没命中时，光看一条父日程读不出它还欠着几件事；
    反过来也一样 —— 子日程在场、父日程被筛掉时，子日程自己按顶级出场
    （见 :func:`arrange`）。层级不该被筛选切断。
    """
    present = {schedule.id for schedule in visible}
    extra = [
        schedule
        for schedule in all_schedules
        if schedule.parent_id in present and schedule.id not in present
    ]
    return (*visible, *extra)


def parent_refusal(schedules: Sequence[Schedule], parent_id: int | None) -> str | None:
    """能不能把某条日程挂到 ``parent_id`` 下面：能返回 ``None``，否则给一句原因。

    新建子日程时用这个（那时子日程还没有 id）。
    """
    if parent_id is None:
        return None
    parent = next((schedule for schedule in schedules if schedule.id == parent_id), None)
    if parent is None:
        return "目标日程不存在"
    if parent.parent_id is not None:
        return "子日程下面不能再挂子日程"
    return None


def nest_refusal(schedules: Sequence[Schedule], child_id: int, parent_id: int | None) -> str | None:
    """把一条**已有**日程收成子日程前先问一句"行不行"。

    拒绝的理由都写成给用户看的一句话 —— 视图模型直接把它当提示弹出来，
    不必再翻译一次。
    """
    if parent_id is None:
        return None
    if child_id == parent_id:
        return "不能把日程挂到它自己身上"
    reason = parent_refusal(schedules, parent_id)
    if reason is not None:
        return reason
    child = next((schedule for schedule in schedules if schedule.id == child_id), None)
    if child is None:
        return "日程不存在"
    if child.parent_id == parent_id:
        return None  # 已经是它的子日程
    if any(schedule.parent_id == child_id for schedule in schedules):
        return "它下面还有子日程，不能再变成子日程"
    return None


def placement_index(
    schedules: Sequence[Schedule],
    *,
    quadrant: Quadrant,
    parent_id: int | None,
    before_id: int | None,
) -> int:
    """算出被移动日程在新顺序里的落点下标。

    ``schedules`` 里**不含**被移动的那一条。优先级依次是：

    1. 锚点 —— 落到某条的上沿，就插到它前面（同级；它的父日程就是落点的父日程）；
    2. 目标父日程的末尾 —— 落到某条身上，就排在它最后一个子日程之后；
    3. 该象限顶级日程的末尾 —— 落到空白处，排在那一格最后；
    4. 都没有 —— 放到最前。
    """
    if before_id is not None:
        for index, schedule in enumerate(schedules):
            if schedule.id == before_id:
                return index
    if parent_id is not None:
        siblings = [
            index for index, schedule in enumerate(schedules) if schedule.parent_id == parent_id
        ]
        if siblings:
            return siblings[-1] + 1
        for index, schedule in enumerate(schedules):
            if schedule.id == parent_id:
                return index + 1
        return 0
    members = [
        index
        for index, schedule in enumerate(schedules)
        if schedule.parent_id is None and schedule.quadrant is quadrant
    ]
    return members[-1] + 1 if members else 0