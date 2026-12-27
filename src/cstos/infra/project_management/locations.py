"""打包产物位置解析。

数据库与日志位置统一由宿主管理（数据库走配置里的连接串，日志走
:func:`cstos.startup.configure_logging`），这里只保留与打包输出相关的路径推导。
所有结果都是纯计算，不创建目录、不探测存在性。
"""

from __future__ import annotations

import os
from pathlib import Path

__all__ = ["build_output_root", "build_template_dir"]


def build_output_root(default: str) -> Path:
    """打包产物的落盘根目录。

    环境变量 ``CSTOS_BUILD_OUTPUT`` 优先，便于换盘或做隔离验证；
    未设置时使用配置给出的默认发布目录，非 Windows 退回用户主目录下的
    ``Softwares``。
    """
    override = os.environ.get("CSTOS_BUILD_OUTPUT")
    if override:
        return Path(override).expanduser()
    if os.name == "nt":
        return Path(default)
    return Path.home() / "Softwares"


def build_template_dir(output_root: Path, override_env: str = "CSTOS_FLET_TEMPLATE") -> Path:
    """Flutter bootstrap 模板目录（对应 ``flet build --template``）。"""
    configured = os.environ.get(override_env)
    if configured:
        return Path(configured).expanduser()
    return output_root / "dev" / "flet-build-template" / "build"
