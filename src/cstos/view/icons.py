"""图标名到图标常量的解析，以及应用 LOGO 的读取。

数据库中的模块以字符串保存图标名（如 ``CHAT_BUBBLE_OUTLINE``），
在此集中转换为常量；名称不存在时回退为帮助图标。
"""

from __future__ import annotations

from functools import lru_cache

import ui

from cstos._paths import assets_dir

_FALLBACK = ui.Icons.HELP_OUTLINE
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_LOGO_FILE = "icon_windows.ico"


def resolve_icon(name: str) -> ui.IconData:
    """把图标名解析为图标常量。

    Args:
        name: :class:`ui.Icons` 的属性名。

    Returns:
        对应的图标常量；未知名返回回退图标。
    """
    return getattr(ui.Icons, name, _FALLBACK)


@lru_cache(maxsize=1)
def app_logo_src() -> bytes | None:
    """读取标题栏 LOGO，返回渲染端可直接显示的 PNG 字节。

    Windows ICO（Vista+）内部包裹 PNG，直接取出即可：Flet 不解码 ICO，
    而 PNG 受支持，这样无需引入图像处理依赖。文件缺失或格式不符时返回
    ``None``，由调用方降级为内置图标。

    Returns:
        PNG 字节；不可用时返回 ``None``。
    """
    try:
        data = (assets_dir() / _LOGO_FILE).read_bytes()
    except OSError:
        return None

    start = data.find(_PNG_SIGNATURE)
    if start < 0:
        return None
    end = data.find(b"IEND", start)
    return data[start : end + 8] if end >= 0 else data[start:]


__all__ = ["app_logo_src", "resolve_icon"]
