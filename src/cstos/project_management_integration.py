"""cs-project-management 的直接集成：路径引导与视图模型装配。

项目管理不再经过 socket server 与 ``ui.FletApp``：这里按它自己的 ``src`` 布局
把包加入导入路径，用其公开的装配函数造一份视图模型，交给 cstos 的视图直接渲染。
数据仍落在 cs-project-management 自己的 ``data/app.db``，宿主不接触它的业务层。

装配放在工厂里而不是模块导入时：cs-pm 的语义色在导入期间求值，必须等宿主完成
页面主题配置后再第一次调用本工厂，颜色才会跟随用户配置。

日志有两个来源，必须明确边界：宿主的 ``cstos.startup`` 已经配好根 logger 与异常
钩子，所以 ``prepare`` 传 ``install_log_hooks=False``，只让 cs-pm 建表与载入设置，
不再接管全局日志。
"""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING

from cstos._paths import project_root

if TYPE_CHECKING:
    from cs_pm.viewmodel.app_vm import AppViewModel

_application = None
"""进程级装配结果；服务无状态可复用，界面状态由每次创建的视图模型隔离。"""

__all__ = ["build_project_management_view_model", "ensure_project_management_importable"]


def ensure_project_management_importable() -> None:
    """让未做 editable 安装的 cs-pm 在宿主进程中可导入。

    按其自身 ``main.py`` 的做法把 ``src`` 加入 ``sys.path``；已安装或打包环境里
    目录不存在时保持原样。
    """
    src = project_root() / "projects" / "cs-project-management" / "src"
    if (src / "cs_pm").is_dir() and str(src) not in sys.path:
        sys.path.insert(0, str(src))


def build_project_management_view_model() -> AppViewModel:
    """构建一份项目管理视图模型；具体实现由 cs-pm 自己决定。"""
    global _application

    ensure_project_management_importable()
    from cs_pm.viewmodel.container import build_application

    if _application is None:
        _application = build_application()
    _application.prepare(install_log_hooks=False)
    return _application.create_view_model()
