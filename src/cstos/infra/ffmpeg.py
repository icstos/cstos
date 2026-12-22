"""本地 FFmpeg 命令行适配。

只做两件事：找到本机 ``ffmpeg``，异步执行一份参数列表并回收结果。
参数如何组织属于业务规则（见 :mod:`service.audio_conversion`），这里不关心。

查找顺序：环境变量 ``CSTOS_FFMPEG``（显式指定路径）→ ``PATH``。结果会被缓存，
应用运行期间不重复探测。
"""

from __future__ import annotations

import asyncio
import locale
import os
import shutil
import subprocess
from collections.abc import Sequence

from cstos.infra.protocols import CommandResult

FFMPEG_ENV = "CSTOS_FFMPEG"
"""指定 ffmpeg 可执行文件的环境变量（优先于 PATH 查找）。"""

_EXECUTABLE_NAME = "ffmpeg"
_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
"""Windows 下不为子进程创建控制台窗口，避免每次转换闪出黑框。"""


def _decode(data: bytes | None) -> str:
    """把子进程输出解码为文本：优先 UTF-8，失败回退系统编码。"""
    if not data:
        return ""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode(locale.getpreferredencoding(False), errors="replace")


class FfmpegConverter:
    """本机 FFmpeg 的 :class:`~infra.protocols.MediaConverter` 实现。

    Args:
        executable: 显式指定的可执行文件路径；``None`` 表示按环境变量 / PATH 查找。
    """

    def __init__(self, executable: str | None = None) -> None:
        self._override = executable
        self._resolved: str | None = None
        self._searched = False

    @property
    def executable(self) -> str | None:
        """ffmpeg 可执行文件路径；找不到时为 ``None``（首次访问后缓存结果）。"""
        if self._override:
            return self._override
        if not self._searched:
            self._resolved = self._discover()
            self._searched = True
        return self._resolved

    @staticmethod
    def _discover() -> str | None:
        """按「环境变量 → PATH」顺序查找 ffmpeg。"""
        configured = os.environ.get(FFMPEG_ENV, "").strip().strip('"')
        if configured and os.path.isfile(configured):
            return configured
        return shutil.which(_EXECUTABLE_NAME)

    async def run(self, arguments: Sequence[str]) -> CommandResult:
        """异步执行一次 FFmpeg；用户取消时先收掉子进程再继续抛取消。

        Args:
            arguments: 不含可执行文件的完整参数列表。

        Returns:
            退出码与标准错误输出；未找到 ffmpeg 时返回退出码 ``-1`` 与提示文本。
        """
        executable = self.executable
        if executable is None:
            return CommandResult(
                returncode=-1,
                stderr=(
                    "未找到 FFmpeg：请安装 FFmpeg 并加入 PATH，"
                    f"或设置环境变量 {FFMPEG_ENV} 指向 ffmpeg 可执行文件。"
                ),
            )
        process = await asyncio.create_subprocess_exec(
            executable,
            *arguments,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
            creationflags=_CREATE_NO_WINDOW,
        )
        try:
            _, stderr = await process.communicate()
        except asyncio.CancelledError:
            process.kill()
            await process.wait()
            raise
        return CommandResult(
            returncode=process.returncode if process.returncode is not None else -1,
            stderr=_decode(stderr),
        )


__all__ = ["FFMPEG_ENV", "FfmpegConverter"]