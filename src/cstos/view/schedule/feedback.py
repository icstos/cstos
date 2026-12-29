"""操作反馈：把视图模型的一次性通知播报成 cs-ui 的轻提示。

``ui.Message`` 顶部居中、几秒自走、同类合并计数；与一次只显示一条、堆叠在底部的
SnackBar 语义不同，这里统一选择轻提示。
"""
from __future__ import annotations

import ui

from cstos.models.schedule.enums import ToastTone

__all__ = ["show_toast", "style_of"]

_STYLES: dict[ToastTone, ui.StyleType] = {
    ToastTone.SUCCESS: ui.StyleType.SUCCESS,
    ToastTone.INFO: ui.StyleType.INFO,
    ToastTone.WARNING: ui.StyleType.WARNING,
    ToastTone.ERROR: ui.StyleType.ERROR,
}


def style_of(tone: ToastTone) -> ui.StyleType:
    """把提示语气投影成 cs-ui 的样式类型。"""
    return _STYLES.get(tone, ui.StyleType.INFO)


def show_toast(page: ui.Page, message: str, *, tone: ToastTone = ToastTone.INFO) -> None:
    """显示一条一次性回执。

    ``page`` 由视图在渲染期取 ``ui.context.page`` 后传入 —— 事件回调里再取上下文并
    不可靠。
    """
    ui.Message(message, style_type=style_of(tone)).show(page)
