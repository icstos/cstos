"""工具模块视图：子功能栏（Menu）+ 工具一览 + 未上线工具的占位页。

路由结构::

    /tools                → ToolsView（左侧子功能栏 + 右侧路由出口）
      index               → ToolsOverviewView（工具一览，独立一层）
      :tool_id            → ToolPageView（按目录分派到具体工具或占位页）

子功能栏的层级来自 :mod:`models.tools`：顶层依次为工具一览、图片、音频、视频；
图片 / 视频的子选项先以禁用项占位（备用），音频 › 格式转换 与 音频 › 文件重命名 已上线。

视图只渲染状态、分发导航；菜单实例用 ``use_ref`` 钉住，避免每次重绘都把
展开 / 选中状态重置回初始值。
"""

from __future__ import annotations

from collections.abc import Callable

import ui

from cstos.models import (
    AUDIO_FORMAT_KEY,
    AUDIO_RENAME_KEY,
    TOOL_CATEGORIES,
    TOOLS_OVERVIEW_KEY,
    TOOLS_ROUTE,
    ToolCategory,
    ToolEntry,
    find_category,
    find_tool,
    menu_key_for_location,
    tool_route,
)
from cstos.view.audio_convert import AudioConvertView
from cstos.view.audio_rename import AudioRenameView
from cstos.view.design import (
    CONTENT_PADDING,
    FONT_BODY,
    FONT_HEADLINE,
    FONT_SMALL,
    FONT_TITLE,
    LG,
    MD,
    RADIUS_FULL,
    RADIUS_MD,
    RADIUS_XL,
    SM,
    TOOL_CONTENT_MAX_WIDTH,
    TOOL_NAV_WIDTH,
    XL,
    XS,
    Palette,
)
from cstos.view.hooks import use_navigate, use_palette
from cstos.view.icons import resolve_icon
from cstos.view.widgets.buttons import primary_button
from cstos.view.widgets.cards import hairline, tag

_MENU_PADDING = SM
"""子功能栏左右留白；菜单宽度 = 栏宽 − 两侧留白。"""
_TILE = 44
_ENTRY_TILE = 32
_PLACEHOLDER_ICON = "HOURGLASS_EMPTY"

_TOOL_VIEWS: dict[str, Callable[[], ui.Control]] = {
    AUDIO_FORMAT_KEY: AudioConvertView,
    AUDIO_RENAME_KEY: AudioRenameView,
}
"""已上线工具 key → 视图组件。未登记的工具一律落到占位页。"""


def _menu_items() -> list[ui.MenuItem]:
    """由工具目录生成 Menu 树：一览 + 三个分类（各带子选项）。"""
    items: list[ui.MenuItem] = [
        ui.MenuItem(
            key=TOOLS_OVERVIEW_KEY,
            text="工具一览",
            icon=resolve_icon("DASHBOARD_OUTLINED"),
        )
    ]
    for category in TOOL_CATEGORIES:
        items.append(
            ui.MenuItem(
                key=category.key,
                text=category.label,
                icon=resolve_icon(category.icon),
                children=[
                    ui.MenuItem(
                        key=entry.key,
                        text=entry.label,
                        disabled=not entry.available,
                        tooltip=entry.summary
                        if entry.available
                        else f"{entry.label} · 备用（即将推出）",
                    )
                    for entry in category.entries
                ],
            )
        )
    return items


def _open_tool(navigate: Callable[[str], None], key: str) -> None:
    """子功能栏选中回调：一览回到 ``/tools``，其余进入对应工具页。"""
    navigate(TOOLS_ROUTE if key == TOOLS_OVERVIEW_KEY else tool_route(key))


def _page_heading(palette: Palette, *, title: str, subtitle: str) -> ui.Column:
    """页面标题块：大标题 + 一行说明。"""
    return ui.Column(
        [
            ui.Text(
                title,
                size=FONT_HEADLINE,
                weight=ui.FontWeight.W_700,
                color=palette.text,
            ),
            ui.Text(subtitle, size=FONT_SMALL, color=palette.muted),
        ],
        spacing=XS,
    )


@ui.component
def ToolsView() -> ui.Control:
    """工具模块外壳：左侧子功能栏（Menu）+ 右侧内容出口。

    Returns:
        两栏布局容器。
    """
    palette = use_palette()
    navigate = use_navigate()
    location = ui.use_route_location()
    outlet = ui.use_route_outlet()

    holder = ui.use_ref(None)
    if holder.current is None:
        holder.current = ui.Menu(
            items=_menu_items(),
            selected_key=menu_key_for_location(location),
            expanded_keys=("audio",),
            width=TOOL_NAV_WIDTH - 2 * _MENU_PADDING,
            on_select=lambda item: _open_tool(navigate, item.key),
        )
    menu: ui.Menu = holder.current

    ui.use_effect(
        lambda: menu.select(menu_key_for_location(location)),
        dependencies=[location],
    )

    subnav = ui.Container(
        width=TOOL_NAV_WIDTH - 2 * _MENU_PADDING,
        bgcolor=palette.surface,
        border=ui.Border.only(right=ui.BorderSide(1, palette.border)),
        padding=ui.Padding.only(
            left=_MENU_PADDING, right=_MENU_PADDING, top=MD, bottom=MD
        ),
        content=ui.Column(
            [
                ui.Column(
                    [
                        ui.Text(
                            "工具",
                            size=FONT_TITLE,
                            weight=ui.FontWeight.W_600,
                            color=palette.text,
                        ),
                        ui.Text(
                            "本地处理 · 无需上传",
                            size=FONT_SMALL,
                            color=palette.muted,
                        ),
                    ],
                    spacing=2,
                    horizontal_alignment=ui.CrossAxisAlignment.START,
                ),
                menu.ui(),
            ],
            spacing=MD,
            scroll=ui.ScrollMode.AUTO,
            expand=True,
        ),
    )
    return ui.Row(
        [
            subnav,
            ui.Container(content=outlet, expand=True, bgcolor=palette.canvas),
        ],
        expand=True,
        spacing=0,
        vertical_alignment=ui.CrossAxisAlignment.STRETCH,
    )


@ui.component
def _entry_row(
    entry: ToolEntry,
    palette: Palette,
    navigate: Callable[[str], None],
) -> ui.Control:
    """一览页里的工具行：已上线可点击进入，未上线显示「即将推出」。"""
    hovered, set_hovered = ui.use_state(False)
    available = entry.available
    accent = palette.accent if available else palette.muted
    trailing: ui.Control
    if available:
        trailing = ui.Row(
            [
                ui.Text(
                    "开始使用",
                    size=FONT_SMALL,
                    weight=ui.FontWeight.W_500,
                    color=palette.accent,
                ),
                ui.Icon(ui.Icons.ARROW_FORWARD, size=14, color=palette.accent),
            ],
            spacing=XS,
            tight=True,
            vertical_alignment=ui.CrossAxisAlignment.CENTER,
        )
    else:
        trailing = tag(palette, "即将推出")
    return ui.Container(
        padding=ui.Padding.symmetric(horizontal=SM, vertical=SM),
        border_radius=RADIUS_MD,
        bgcolor=palette.hover if (hovered and available) else None,
        ink=available,
        on_click=(lambda _: navigate(tool_route(entry.key))) if available else None,
        on_hover=(lambda event: set_hovered(event.data == "true")) if available else None,
        content=ui.Row(
            [
                ui.Container(
                    width=_ENTRY_TILE,
                    height=_ENTRY_TILE,
                    border_radius=RADIUS_MD,
                    bgcolor=palette.accent_soft if available else palette.field,
                    alignment=ui.Alignment.CENTER,
                    content=ui.Icon(resolve_icon(entry.icon), size=18, color=accent),
                ),
                ui.Column(
                    [
                        ui.Text(
                            entry.label,
                            size=FONT_BODY,
                            weight=ui.FontWeight.W_500,
                            color=palette.text if available else palette.muted,
                        ),
                        ui.Text(entry.summary, size=FONT_SMALL, color=palette.muted),
                    ],
                    spacing=2,
                    expand=True,
                ),
                trailing,
            ],
            spacing=MD,
            vertical_alignment=ui.CrossAxisAlignment.CENTER,
        ),
    )


def _category_card(
    category: ToolCategory,
    palette: Palette,
    navigate: Callable[[str], None],
) -> ui.Container:
    """一览页的分类卡片：分类图标 + 名称 + 可用数量 + 工具行。"""
    available = sum(1 for entry in category.entries if entry.available)
    header = ui.Row(
        [
            ui.Container(
                width=_TILE,
                height=_TILE,
                border_radius=RADIUS_MD,
                bgcolor=palette.accent_soft,
                alignment=ui.Alignment.CENTER,
                content=ui.Icon(
                    resolve_icon(category.icon), size=22, color=palette.accent
                ),
            ),
            ui.Column(
                [
                    ui.Text(
                        category.label,
                        size=FONT_TITLE,
                        weight=ui.FontWeight.W_600,
                        color=palette.text,
                    ),
                    ui.Text(category.summary, size=FONT_SMALL, color=palette.muted),
                ],
                spacing=2,
                expand=True,
            ),
            tag(
                palette,
                f"{available} 项可用" if available else "规划中",
                color=palette.accent if available else None,
                background=palette.accent_soft if available else None,
            ),
        ],
        spacing=MD,
        vertical_alignment=ui.CrossAxisAlignment.CENTER,
    )
    return ui.Container(
        bgcolor=palette.surface,
        border=ui.Border.all(1, palette.border),
        border_radius=RADIUS_XL,
        padding=ui.Padding.all(XL),
        content=ui.Column(
            [
                header,
                hairline(palette),
                *(_entry_row(entry, palette, navigate) for entry in category.entries),
            ],
            spacing=SM,
            horizontal_alignment=ui.CrossAxisAlignment.STRETCH,
        ),
    )


@ui.component
def ToolsOverviewView() -> ui.Control:
    """工具一览：按分类展示全部工具及其可用状态。

    Returns:
        工具一览页容器。
    """
    palette = use_palette()
    navigate = use_navigate()
    return ui.Container(
        expand=True,
        bgcolor=palette.canvas,
        padding=ui.Padding.all(CONTENT_PADDING),
        content=ui.Column(
            [
                ui.Column(
                    [
                        _page_heading(
                            palette,
                            title="工具一览",
                            subtitle="图片、音频、视频的本地处理工具，全部离线运行、不上传云端。",
                        ),
                        *(
                            _category_card(category, palette, navigate)
                            for category in TOOL_CATEGORIES
                        ),
                    ],
                    width=TOOL_CONTENT_MAX_WIDTH,
                    spacing=LG,
                    horizontal_alignment=ui.CrossAxisAlignment.STRETCH,
                )
            ],
            scroll=ui.ScrollMode.AUTO,
            expand=True,
            horizontal_alignment=ui.CrossAxisAlignment.CENTER,
        ),
    )


@ui.component
def PlannedToolView(entry: ToolEntry | None) -> ui.Control:
    """尚未上线（或不存在）的工具占位页。

    Args:
        entry: 目录里的工具条目；``None`` 表示该 key 未登记。

    Returns:
        占位页容器。
    """
    palette = use_palette()
    navigate = use_navigate()
    category = find_category(entry.category) if entry is not None else None
    heading = _page_heading(
        palette,
        title=entry.label if entry is not None else "未找到工具",
        subtitle=(
            f"{category.label} · {entry.summary}"
            if entry is not None and category is not None
            else "该工具不存在或已下线，请从工具一览重新选择。"
        ),
    )
    card = ui.Container(
        width=520,
        bgcolor=palette.surface,
        border=ui.Border.all(1, palette.border),
        border_radius=RADIUS_XL,
        padding=ui.Padding.all(XL + XS),
        content=ui.Column(
            [
                ui.Container(
                    width=_TILE,
                    height=_TILE,
                    border_radius=RADIUS_FULL,
                    bgcolor=palette.accent_soft,
                    alignment=ui.Alignment.CENTER,
                    content=ui.Icon(
                        resolve_icon(_PLACEHOLDER_ICON),
                        size=22,
                        color=palette.accent,
                    ),
                ),
                ui.Text(
                    "即将推出",
                    size=FONT_TITLE,
                    weight=ui.FontWeight.W_600,
                    color=palette.text,
                ),
                ui.Text(
                    "该入口已预留，后续版本将开放此功能。",
                    size=FONT_SMALL,
                    color=palette.muted,
                    text_align=ui.TextAlign.CENTER,
                ),
                primary_button(palette, "返回工具一览", lambda: navigate(TOOLS_ROUTE)),
            ],
            spacing=MD,
            horizontal_alignment=ui.CrossAxisAlignment.CENTER,
        ),
    )
    return ui.Container(
        expand=True,
        bgcolor=palette.canvas,
        padding=ui.Padding.all(CONTENT_PADDING),
        content=ui.Column(
            [heading, card],
            spacing=LG,
            scroll=ui.ScrollMode.AUTO,
            expand=True,
            horizontal_alignment=ui.CrossAxisAlignment.CENTER,
        ),
    )


@ui.component
def ToolPageView() -> ui.Control:
    """``/tools/<tool_id>``：按目录分派到具体工具页；未上线或未知名落到占位页。

    Returns:
        对应工具的视图或占位页。
    """
    params = ui.use_route_params()
    key = params.get("tool_id", "")
    entry = find_tool(key)
    view = _TOOL_VIEWS.get(key)
    if entry is not None and entry.available and view is not None:
        return view()
    return PlannedToolView(entry)


__all__ = [
    "PlannedToolView",
    "ToolPageView",
    "ToolsOverviewView",
    "ToolsView",
]