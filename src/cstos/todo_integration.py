"""cs-todo 的直接集成：路径引导与视图模型装配。

任务管理不再经过 socket server 与 ``ui.FletApp``：这里按 cs-todo 自己的
``src`` 布局把包加入导入路径，再用它公开的装配函数造一份视图模型，交给
cstos 的视图直接渲染。数据仍落在 cs-todo 自己的 ``cs_todo.db``，宿主不接触
它的业务层。

装配放在工厂里而不是模块导入时：cs-todo 的主题色在导入期间求值，必须等宿主
完成页面主题配置后再第一次调用本工厂，颜色才会跟随用户配置。
"""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING

from cstos._paths import project_root

if TYPE_CHECKING:
    from cs_todo.viewmodel.ports import TodoViewModel

__all__ = ["build_todo_view_model", "ensure_todo_importable"]


def ensure_todo_importable() -> None:
    """让未做 editable 安装的 cs-todo 在宿主进程中可导入。

    cs-todo 采用 ``src`` 布局；按其自身 ``main.py`` 的做法把包目录加入
    ``sys.path``。已安装或打包环境里目录不存在时保持原样。
    """
    src = project_root() / "projects" / "cs-todo" / "src"
    if (src / "cs_todo").is_dir() and str(src) not in sys.path:
        sys.path.insert(0, str(src))


def build_todo_view_model() -> TodoViewModel:
    """构建一份任务视图模型；具体实现由 cs-todo 自己决定。"""
    ensure_todo_importable()
    from cs_todo.bootstrap import build_view_model

    return build_view_model()
