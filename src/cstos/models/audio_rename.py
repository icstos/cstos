"""音频重命名的领域数据：标签、改名项、状态与结果。

只描述数据形状与状态枚举，不含 IO，也不含命名规则
（规则与校验属于业务层 :mod:`service.audio_rename`）。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path


class RenameState(StrEnum):
    """一行改名项的状态。"""

    UNCHANGED = "unchanged"
    """新名称与当前文件名相同：无需改动。"""

    PENDING = "pending"
    """新名称与当前文件名不同且合法：确认后执行。"""

    CONFLICT = "conflict"
    """新名称非法，或与已有文件 / 其它行冲突：不会执行。"""

    DONE = "done"
    """上一次确认时已成功改名。"""

    FAILED = "failed"
    """上一次确认时改名失败（原因见 ``note``），可再次确认重试。"""


@dataclass(frozen=True, slots=True)
class AudioTags:
    """从音频文件里读到的标签。

    Attributes:
        artist: 歌手（缺失为空串）。
        title: 歌名（缺失为空串）。
        error: 读取失败原因；读取成功为空串。
    """

    artist: str = ""
    title: str = ""
    error: str = ""

    @property
    def complete(self) -> bool:
        """歌手与歌名都齐全且读取成功。"""
        return not self.error and bool(self.artist) and bool(self.title)


@dataclass(slots=True)
class RenameItem:
    """列表里的一行：当前文件、规则建议名、可人工修改的新名与状态。

    Attributes:
        source: 当前文件的绝对路径（确认成功后会指向改名后的新路径）。
        suggestion: 命名规则给出的建议文件名；没有建议时等于原名。
        new_name: 待应用的新文件名（初始为建议名，可人工修改）。
        state: 该行当前状态。
        note: 状态原因（冲突 / 失败原因等）；无原因为空串。
        hint: 规则说明（缺少标签、读取失败等）；无说明为空串。
    """

    source: Path
    suggestion: str
    new_name: str
    state: RenameState = RenameState.UNCHANGED
    note: str = ""
    hint: str = ""

    @property
    def current_name(self) -> str:
        """当前文件名（不含目录）。"""
        return self.source.name

    @property
    def edited(self) -> bool:
        """新名称是否被人工改过（与规则建议不同）。"""
        return self.new_name != self.suggestion


@dataclass(frozen=True, slots=True)
class RenameResult:
    """单个文件的改名结果。

    Attributes:
        source: 改名前的路径。
        target: 改名后的路径。
        ok: 是否成功。
        error: 失败原因；成功为空串。
    """

    source: Path
    target: Path
    ok: bool
    error: str = ""


__all__ = ["AudioTags", "RenameItem", "RenameResult", "RenameState"]