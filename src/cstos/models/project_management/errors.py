"""项目管理领域异常。

异常属于业务契约的一部分，放在模型层供基础设施与业务层共同引用，
避免业务层为了捕获异常而依赖某个具体基础设施实现模块。
"""

from __future__ import annotations

__all__ = [
    "BuildError",
    "CommandError",
    "CommandNotFound",
    "CommandTimeout",
    "GitError",
    "SettingsError",
]


class CommandError(RuntimeError):
    """命令没能跑起来（找不到可执行文件 / 启动失败 / 超时）。"""


class CommandNotFound(CommandError):
    """未找到要执行的可执行文件。"""

    def __init__(self, executable: str) -> None:
        super().__init__(f"未找到可执行文件：{executable}")
        self.executable = executable


class CommandTimeout(CommandError):
    """命令执行超时并已被终止。"""

    def __init__(self, command: str, timeout: float) -> None:
        super().__init__(f"{command} 执行超时（>{timeout:.0f}s，已终止）")
        self.command = command
        self.timeout = timeout


class GitError(RuntimeError):
    """git 不可用、目录不是仓库或命令执行失败。"""


class BuildError(RuntimeError):
    """环境不满足打包条件（找不到 flet、源目录不可用……）。"""


class SettingsError(RuntimeError):
    """打包参数校验或保存失败。"""
