"""工具模块的目录：分类、工具条目与路由键解析。

子功能栏（``Menu``）与「工具一览」页都由这里的数据派生：分类是顶层分组，
条目是分类下的工具。未上线的工具保留条目并标记 ``available=False``，
界面据此渲染为占位项，路由也仍能优雅地落到「即将推出」页。

本模块只描述数据与纯函数，不含 IO，也不依赖 UI。
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass

from cstos.models.constants import TOOLS_ROUTE

TOOLS_OVERVIEW_KEY = "overview"
"""「工具一览」在子功能栏里的菜单键（也是 ``/tools`` 的默认页）。"""

AUDIO_FORMAT_KEY = "audio-format"
"""音频 › 格式转换。"""

AUDIO_RENAME_KEY = "audio-rename"
"""音频 › 文件重命名：按标签里的「歌手-歌名」批量改名。"""


@dataclass(frozen=True, slots=True)
class ToolEntry:
    """一个具体工具。

    Attributes:
        key: 工具唯一标识，同时是路由段（``/tools/<key>``）与菜单键。
        category: 所属分类的 key。
        label: 子功能栏与列表中的名称。
        summary: 一句话说明「它能做什么」。
        icon: 图标名（见 :func:`view.icons.resolve_icon`）。
        available: 是否已上线；``False`` 表示预留占位。
    """

    key: str
    category: str
    label: str
    summary: str
    icon: str
    available: bool = False


@dataclass(frozen=True, slots=True)
class ToolCategory:
    """工具分类（图片 / 音频 / 视频）。

    Attributes:
        key: 分类唯一标识，在菜单树里作父节点键。
        label: 分类名称。
        summary: 分类说明。
        icon: 图标名。
        entries: 该分类下的工具条目。
    """

    key: str
    label: str
    summary: str
    icon: str
    entries: tuple[ToolEntry, ...]


TOOL_CATEGORIES: tuple[ToolCategory, ...] = (
    ToolCategory(
        key="image",
        label="图片",
        summary="图片格式转换、压缩与批处理",
        icon="IMAGE_OUTLINED",
        entries=(
            ToolEntry(
                key="image-format",
                category="image",
                label="格式转换",
                summary="PNG、JPG、WebP 等图片格式互转，保留透明通道与尺寸",
                icon="SYNC_ALT",
                available=False,
            ),
        ),
    ),
    ToolCategory(
        key="audio",
        label="音频",
        summary="音频格式转换、封面、标签与文件重命名",
        icon="AUDIO_FILE_OUTLINED",
        entries=(
            ToolEntry(
                key=AUDIO_FORMAT_KEY,
                category="audio",
                label="格式转换",
                summary="FLAC 转 M4A 等：小体积、高音质，保留封面与元数据",
                icon="SYNC_ALT",
                available=True,
            ),
            ToolEntry(
                key=AUDIO_RENAME_KEY,
                category="audio",
                label="文件重命名",
                summary="按「歌手-歌名.后缀」批量重命名音频，逐行对照、可人工修改",
                icon="DRIVE_FILE_RENAME_OUTLINE",
                available=True,
            ),
        ),
    ),
    ToolCategory(
        key="video",
        label="视频",
        summary="视频转码、压缩与格式转换",
        icon="VIDEO_FILE_OUTLINED",
        entries=(
            ToolEntry(
                key="video-format",
                category="video",
                label="格式转换",
                summary="MP4、MKV、WebM 等视频格式互转，支持调整码率",
                icon="SYNC_ALT",
                available=False,
            ),
        ),
    ),
)
"""全部分类与工具（顺序即子功能栏与一览页的顺序）。"""


def iter_tools() -> Iterator[ToolEntry]:
    """按目录顺序遍历全部工具条目。"""
    for category in TOOL_CATEGORIES:
        yield from category.entries


def find_tool(key: str) -> ToolEntry | None:
    """按 key 查找工具；不存在返回 ``None``。

    Args:
        key: 工具标识。

    Returns:
        命中的工具条目或 ``None``。
    """
    return next((entry for entry in iter_tools() if entry.key == key), None)


def find_category(key: str) -> ToolCategory | None:
    """按 key 查找分类；不存在返回 ``None``。

    Args:
        key: 分类标识。

    Returns:
        命中的分类或 ``None``。
    """
    return next((category for category in TOOL_CATEGORIES if category.key == key), None)


def tool_route(key: str) -> str:
    """工具页路由。

    Args:
        key: 工具标识。

    Returns:
        形如 ``/tools/audio-format`` 的路径。
    """
    return f"{TOOLS_ROUTE}/{key}"


def menu_key_for_location(location: str) -> str:
    """把当前路由位置映射为子功能栏应选中的菜单键。

    ``/tools`` 及其子目录之外一律回落到「工具一览」；未知工具 key 也回落到
    一览，保证菜单永远有一个合法的选中项。

    Args:
        location: 当前路由位置，如 ``/tools/audio-format``。

    Returns:
        菜单键：``overview`` 或某个已登记工具的 key。
    """
    path = location.split("?", 1)[0].split("#", 1)[0]
    remainder = path[len(TOOLS_ROUTE):] if path.startswith(TOOLS_ROUTE) else ""
    key = remainder.strip("/").split("/", 1)[0]
    return key if find_tool(key) is not None else TOOLS_OVERVIEW_KEY


__all__ = [
    "AUDIO_FORMAT_KEY",
    "AUDIO_RENAME_KEY",
    "TOOLS_OVERVIEW_KEY",
    "TOOL_CATEGORIES",
    "ToolCategory",
    "ToolEntry",
    "find_category",
    "find_tool",
    "iter_tools",
    "menu_key_for_location",
    "tool_route",
]