"""本地 ffprobe 命令行适配。

只做两件事：找到本机 ``ffprobe``，异步执行一份参数列表并回收标准输出。
参数如何组织、结果如何解析属于业务规则（见 :mod:`service.audio_rename`），
这里不关心。

查找顺序：环境变量 ``CSTOS_FFPROBE`` → ``PATH`` → 与 ``ffmpeg`` 同目录的
``ffprobe``（FFmpeg 发行包通常同时附带两个程序）。结果会被缓存，应用运行期间
不重复探测。
"""

from __future__ import annotations

import asyncio
import locale
import os
import shutil
import subprocess
from collections.abc import Sequence
from pathlib import Path

from cstos.infra.ffmpeg import FFMPEG_ENV
from cstos.infra.protocols import CommandResult

FFPROBE_ENV = "CSTOS_FFPROBE"
"""指定 ffprobe 可执行文件的环境变量（优先于 PATH 查找）。"""

_EXECUTABLE_NAME = "ffprobe"
_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
"""Windows 下不为子进程创建控制台窗口，避免闪烁黑框。"""


def _decode(data: bytes | None) -> str:
    """把子进程输出解码为文本：优先 UTF-8，失败回退系统编码。"""
    if not data:
        return ""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode(locale.getpreferredencoding(False), errors="replace")


class FfprobeReader:
    """本机 ffprobe 的 :class:`~infra.protocols.MediaProbe` 实现。

    Args:
        executable: 显式指定的可执行文件路径；``None`` 表示按环境变量 / PATH 查找。
    """

    def __init__(self, executable: str | None = None) -> None:
        self._override = executable
        self._resolved: str | None = None
        self._searched = False

    @property
    def executable(self) -> str | None:
        """ffprobe 可执行文件路径；找不到时为 ``None``（首次访问后缓存结果）。"""
        if self._override:
            return self._override
        if not self._searched:
            self._resolved = self._discover()
            self._searched = True
        return self._resolved

    @staticmethod
    def _discover() -> str | None:
        """按「环境变量 → PATH → 与 ffmpeg 同目录」顺序查找 ffprobe。"""
        configured = os.environ.get(FFPROBE_ENV, "").strip().strip('"')
        if configured and os.path.isfile(configured):
            return configured
        found = shutil.which(_EXECUTABLE_NAME)
        if found:
            return found
        ffmpeg = os.environ.get(FFMPEG_ENV, "").strip().strip('"') or shutil.which("ffmpeg")
        if ffmpeg:
            sibling = Path(ffmpeg).with_name(f"{_EXECUTABLE_NAME}{Path(ffmpeg).suffix}")
            if sibling.is_file():
                return str(sibling)
        return None

    async def run(self, arguments: Sequence[str]) -> CommandResult:
        """异步执行一次 ffprobe 并收回标准输出；用户取消时先收掉子进程再继续抛取消。

        Args:
            arguments: 不含可执行文件的完整参数列表。

        Returns:
            退出码、标准错误输出与标准输出；未找到 ffprobe 时返回退出码 ``-1`` 与提示文本。
        """
        executable = self.executable
        if executable is None:
            return CommandResult(
                returncode=-1,
                stderr=(
                    "未找到 ffprobe：请安装 FFmpeg（含 ffprobe）并加入 PATH，"
                    f"或设置环境变量 {FFPROBE_ENV} 指向 ffprobe 可执行文件。"
                ),
            )
        process = await asyncio.create_subprocess_exec(
            executable,
            *arguments,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            creationflags=_CREATE_NO_WINDOW,
        )
        try:
            stdout, stderr = await process.communicate()
        except asyncio.CancelledError:
            process.kill()
            await process.wait()
            raise
        return CommandResult(
            returncode=process.returncode if process.returncode is not None else -1,
            stderr=_decode(stderr),
            stdout=_decode(stdout),
        )


__all__ = ["FFPROBE_ENV", "FfprobeReader"]