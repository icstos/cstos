"""窗口层：无边框窗口配置、窗口状态 hook、窗口控制按钮与缩放手柄。

与操作系统的交互（最小化 / 最大化 / 关闭 / 缩放）只发生在本模块；标题栏与
认证页复用同一组 :func:`window_controls`，因此窗口按钮的外观和行为天然一致。

窗口内容贴紧客户区四边：:func:`apply_window_settings` 会清零 Flet ``View``
默认的 10px 内边距；缩放手柄（:func:`window_resize_edges`）则按外壳骨架
避让窗口按钮，只压在标题栏拖动区与内容区最外缘。

视图模型不参与窗口状态：最大化与否属于设备状态，按组件本地状态处理即可。
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass

import ui

from cstos.models import WindowSettings
from cstos.view.design import (
    NAV_WIDTH,
    ROOT_VIEW_PADDING,
    TITLE_BAR_HEIGHT,
    WINDOW_BUTTON_WIDTH,
    WINDOW_CLOSE_ICON_SIZE,
    WINDOW_CONTROLS_WIDTH,
    WINDOW_ICON_SIZE,
    WINDOW_RESIZE_CORNER,
    WINDOW_RESIZE_EDGE,
    Palette,
)
from cstos.view.hooks import use_hover

_CLOSE_HOVER_BG = "#E81123"
"""关闭按钮悬停底色：Windows 惯例，任何配色下都保持同一个警示红。"""

_CLOSE_HOVER_ICON = "#FFFFFF"


def _apply_root_view_style(page: ui.Page, *, bgcolor: str) -> None:
    """让根视图贴合客户区四边：清零 Flet ``View`` 默认的 10px 内边距与间距。

    ``page.render`` 把组件树写进 ``page.views[0].controls``；该视图默认
    ``padding=Padding.all(10)``、``spacing=10``，前者正是整窗四周那圈空白
    （最小化 / 最大化 / 关闭按钮与窗口顶边之间也会露出一条）的唯一来源。
    底色同步设为内容区底色，启动与缩放重绘的瞬间不会闪出默认浅色。

    Args:
        page: 页面对象。
        bgcolor: 根视图底色，通常取内容区背景色。
    """
    root = page.views[0]
    root.padding = ui.Padding.all(ROOT_VIEW_PADDING)
    root.spacing = 0
    root.bgcolor = bgcolor


def apply_window_settings(
    page: ui.Page, window: WindowSettings, *, bgcolor: str
) -> None:
    """把窗口配置应用到页面。

    flet 1.x 中 ``page.padding`` / ``page.bgcolor`` 已不是 ``Page`` 的属性，
    直接赋值不会报错但也不会生效（页面级留白实际挂在 ``page.views[0]`` 上，
    由 :func:`_apply_root_view_style` 清零）；页面背景由根视图容器承载，
    窗口底色由 ``window.bgcolor`` 承担（避免拖动时露白）。

    Args:
        page: 页面对象。
        window: 窗口配置。
        bgcolor: 窗口底色，通常取内容区背景色。
    """
    page.title = window.title
    page.window.width = window.width
    page.window.height = window.height
    page.window.min_width = window.min_width
    page.window.min_height = window.min_height
    page.window.bgcolor = bgcolor
    # 无边框窗口仍要保留系统级缩放能力，边缘手柄通过
    # ``Window.start_resizing`` 触发的就是这条通道。
    page.window.resizable = True

    if window.frameless:
        page.window.frameless = True
        page.window.title_bar_hidden = True

    _apply_root_view_style(page, bgcolor=bgcolor)


@dataclass(frozen=True, slots=True)
class WindowActions:
    """窗口状态与操作。

    Attributes:
        maximized: 窗口当前是否最大化。
        minimize: 最小化。
        toggle_maximize: 在最大化与还原之间切换。
        close: 关闭窗口。
    """

    maximized: bool
    minimize: Callable[[], None]
    toggle_maximize: Callable[[], None]
    close: Callable[[], None]


async def _close_window(window: ui.Window) -> None:
    """请求客户端关闭窗口；会话随窗口先一步断开时静默收尾。

    点击关闭按钮后客户端会立刻销毁会话，``Window.close()`` 的等待可能落空并
    抛出 ``RuntimeError("Session closed")``——窗口其实已经关闭，这个异常只会
    在 asyncio 日志里留下「Task exception was never retrieved」噪音。

    Args:
        window: 要关闭的窗口。
    """
    try:
        await window.close()
    except RuntimeError:
        return


def use_window() -> WindowActions:
    """订阅窗口状态，并返回窗口操作。

    挂载时注册窗口事件监听，卸载时注销；最大化状态随系统事件同步，
    因此外部（快捷键、双击标题栏）改变窗口大小时按钮图标也会跟着变。

    Returns:
        :class:`WindowActions`。
    """
    window = ui.context.page.window
    maximized, set_maximized = ui.use_state(bool(window.maximized))

    def listen() -> Callable[[], None]:
        def on_event(event: ui.WindowEvent) -> None:
            match event.type:
                case ui.WindowEventType.MAXIMIZE:
                    set_maximized(True)
                case ui.WindowEventType.UNMAXIMIZE:
                    set_maximized(False)

        window.on_event = on_event
        set_maximized(bool(window.maximized))

        def cleanup() -> None:
            window.on_event = None

        return cleanup

    ui.use_effect(listen, dependencies=[])

    def minimize() -> None:
        window.minimized = True
        window.update()

    def toggle_maximize() -> None:
        window.maximized = not window.maximized
        window.update()

    def close() -> None:
        asyncio.create_task(_close_window(window))

    return WindowActions(
        maximized=maximized,
        minimize=minimize,
        toggle_maximize=toggle_maximize,
        close=close,
    )


_RESIZE_CURSORS: dict[ui.WindowResizeEdge, ui.MouseCursor] = {
    ui.WindowResizeEdge.TOP: ui.MouseCursor.RESIZE_UP_DOWN,
    ui.WindowResizeEdge.BOTTOM: ui.MouseCursor.RESIZE_UP_DOWN,
    ui.WindowResizeEdge.LEFT: ui.MouseCursor.RESIZE_LEFT_RIGHT,
    ui.WindowResizeEdge.RIGHT: ui.MouseCursor.RESIZE_LEFT_RIGHT,
    ui.WindowResizeEdge.TOP_LEFT: ui.MouseCursor.RESIZE_UP_LEFT,
    ui.WindowResizeEdge.TOP_RIGHT: ui.MouseCursor.RESIZE_UP_RIGHT,
    ui.WindowResizeEdge.BOTTOM_LEFT: ui.MouseCursor.RESIZE_DOWN_LEFT,
    ui.WindowResizeEdge.BOTTOM_RIGHT: ui.MouseCursor.RESIZE_DOWN_RIGHT,
}


@dataclass(frozen=True, slots=True)
class ResizeHandleSpec:
    """单个缩放手柄的几何与方向（纯数据，可脱离 Flet 复算）。

    几何用锚点表达，与 Flet ``Stack`` 的定位语义一致：靠左 / 靠上用
    ``left`` / ``top``，靠右 / 靠下用 ``right`` / ``bottom``；``width`` /
    ``height`` 给定厚度，另一维由相对两侧的锚点拉伸。窗口缩放时手柄因此
    始终贴着对应的边，无需重新计算坐标。

    Attributes:
        edge: 缩放方向（交给系统 ``Window.start_resizing``）。
        left: 距客户区左边的距离（px）；``None`` 表示由右锚点决定。
        right: 距客户区右边的距离（px）。
        top: 距客户区上边的距离（px）。
        bottom: 距客户区下边的距离（px）。
        width: 手柄宽度（px）；``None`` 表示由左右锚点拉伸。
        height: 手柄高度（px）；``None`` 表示由上下锚点拉伸。
    """

    edge: ui.WindowResizeEdge
    left: int | None = None
    right: int | None = None
    top: int | None = None
    bottom: int | None = None
    width: int | None = None
    height: int | None = None

    @property
    def cursor(self) -> ui.MouseCursor:
        """该方向对应的缩放鼠标指针。"""
        return _RESIZE_CURSORS[self.edge]

    def rect(self, window_width: int, window_height: int) -> tuple[int, int, int, int]:
        """在给定客户区尺寸下解算 ``(x, y, w, h)``（逻辑像素）。

        Args:
            window_width: 客户区宽度。
            window_height: 客户区高度。

        Returns:
            手柄占据的矩形；用于测试断言手柄不遮挡窗口控件。
        """
        x = (
            self.left
            if self.left is not None
            else window_width - (self.right or 0) - (self.width or 0)
        )
        y = (
            self.top
            if self.top is not None
            else window_height - (self.bottom or 0) - (self.height or 0)
        )
        width = (
            self.width
            if self.width is not None
            else window_width - (self.left or 0) - (self.right or 0)
        )
        height = (
            self.height
            if self.height is not None
            else window_height - (self.top or 0) - (self.bottom or 0)
        )
        return x, y, width, height


def resize_handle_specs(
    *,
    title_bar_height: int = TITLE_BAR_HEIGHT,
    nav_width: int = NAV_WIDTH,
    controls_width: int = WINDOW_CONTROLS_WIDTH,
) -> tuple[ResizeHandleSpec, ...]:
    """缩放手柄的几何定义：贴合外壳布局，且不遮挡可交互的窗口控件。

    手柄是覆盖在内容之上的透明命中层（Windows 上无边框窗口的可见边界外
    并没有可命中的原生缩放边），所以「覆盖哪儿」必须与界面骨架对齐：

    * 顶边只覆盖标题栏的拖动区（LOGO 列右侧 ～ 窗口按钮左侧）；顶左角手柄
      落在 LOGO 列的角落留白里，顶右角没有手柄——关闭按钮占据那个角落，
      「关闭按钮每个像素都可点」优先于角部斜向缩放；
    * 左边 / 右边从标题栏下方开始，不遮挡最小化 / 最大化 / 关闭按钮；
    * 底边与底部两角只压在导航栏与内容区的最外缘。

    Args:
        title_bar_height: 标题栏高度（px）。
        nav_width: 标题栏左侧 LOGO 列 / 导航栏宽度（px）。
        controls_width: 右侧窗口按钮组总宽（px）。

    Returns:
        按「边 → 角」顺序排列的手柄定义。
    """
    edge = WINDOW_RESIZE_EDGE
    corner = WINDOW_RESIZE_CORNER
    directions = ui.WindowResizeEdge
    return (
        ResizeHandleSpec(
            edge=directions.TOP,
            left=nav_width,
            right=controls_width,
            top=0,
            height=edge,
        ),
        ResizeHandleSpec(
            edge=directions.LEFT,
            left=0,
            top=title_bar_height,
            bottom=corner,
            width=edge,
        ),
        ResizeHandleSpec(
            edge=directions.RIGHT,
            right=0,
            top=title_bar_height,
            bottom=corner,
            width=edge,
        ),
        ResizeHandleSpec(
            edge=directions.BOTTOM,
            left=corner,
            right=corner,
            bottom=0,
            height=edge,
        ),
        ResizeHandleSpec(
            edge=directions.TOP_LEFT,
            left=0,
            top=0,
            width=corner,
            height=corner,
        ),
        ResizeHandleSpec(
            edge=directions.BOTTOM_LEFT,
            left=0,
            bottom=0,
            width=corner,
            height=corner,
        ),
        ResizeHandleSpec(
            edge=directions.BOTTOM_RIGHT,
            right=0,
            bottom=0,
            width=corner,
            height=corner,
        ),
    )


def _resize_handle(spec: ResizeHandleSpec) -> ui.GestureDetector:
    """把一条手柄定义实例化为透明手势层：按下并拖动时把手势交给系统窗口边框。

    ``Window.start_resizing`` 是异步方法，必须在页面事件循环里启动；
    一次拖拽只触发一次，避免重复请求打断系统原生缩放。

    Args:
        spec: 手柄几何与方向。

    Returns:
        定位好的透明 ``GestureDetector``。
    """
    resizing = False

    def start(_: object) -> None:
        nonlocal resizing
        if resizing:
            return
        resizing = True
        page = ui.context.page

        def done(_: object) -> None:
            nonlocal resizing
            resizing = False

        task = page.run_task(page.window.start_resizing, spec.edge)
        if task is None:  # 测试替身等没有任务句柄的实现
            resizing = False
        else:
            task.add_done_callback(done)

    return ui.GestureDetector(
        mouse_cursor=spec.cursor,
        on_pan_start=start,
        content=ui.Container(expand=True),
        left=spec.left,
        right=spec.right,
        top=spec.top,
        bottom=spec.bottom,
        width=spec.width,
        height=spec.height,
    )


@ui.component
def window_resize_edges(
    *,
    title_bar_height: int = TITLE_BAR_HEIGHT,
    nav_width: int = NAV_WIDTH,
) -> ui.Stack:
    """覆盖在整个界面上的缩放手柄层（按外壳布局避让窗口按钮）。

    手柄只有几像素宽、完全透明，不会遮蔽内容；几何由
    :func:`resize_handle_specs` 统一给出，标题栏右侧的窗口按钮组不被任何
    手柄覆盖，因此关闭 / 最大化 / 最小化在任意像素上都可点。

    Args:
        title_bar_height: 标题栏高度（px），通常取主题的 ``layout.title_bar_h``。
        nav_width: 导航栏 / 标题栏 LOGO 列宽（px），通常取主题的 ``layout.nav_width``。

    Returns:
        覆盖全窗的定位层。
    """
    return ui.Stack(
        controls=[
            _resize_handle(spec)
            for spec in resize_handle_specs(
                title_bar_height=title_bar_height, nav_width=nav_width
            )
        ],
        expand=True,
        fit=ui.StackFit.EXPAND,
    )


@ui.component
def _window_button(
    *,
    icon: ui.IconData,
    icon_size: int,
    on_click: Callable[[], None],
    icon_color: str,
    hover_bg: str | None,
    hover_icon_color: str | None = None,
    height: int,
) -> ui.Container:
    """单个窗口控制按钮（悬停反馈为组件本地状态）。"""
    hovered, on_hover = use_hover()
    return ui.Container(
        width=WINDOW_BUTTON_WIDTH,
        height=height,
        alignment=ui.Alignment.CENTER,
        bgcolor=hover_bg if hovered and hover_bg else None,
        ink=False,
        on_click=lambda _: on_click(),
        on_hover=on_hover,
        content=ui.Icon(
            icon,
            size=icon_size,
            color=(hover_icon_color or icon_color) if hovered else icon_color,
        ),
    )


@ui.component
def window_controls(
    *,
    palette: Palette,
    actions: WindowActions,
    on_light: bool = False,
    show_maximize: bool = True,
    height: int = TITLE_BAR_HEIGHT,
) -> ui.Row:
    """窗口控制按钮组：最小化 / 最大化 / 关闭。

    Args:
        palette: 当前色板。
        actions: 窗口状态与操作。
        on_light: 是否位于浅色背景（认证页），用于挑选悬停底色。
        show_maximize: 是否显示最大化按钮。
        height: 按钮高度，与所在标题栏一致。

    Returns:
        按钮行。
    """
    icon_color = palette.muted if on_light else palette.bar_icon
    hover_bg = (
        palette.hover if on_light else ui.Colors.with_opacity(0.10, ui.Colors.WHITE)
    )

    controls: list[ui.Control] = [
        _window_button(
            icon=ui.Icons.REMOVE,
            icon_size=WINDOW_ICON_SIZE,
            on_click=actions.minimize,
            icon_color=icon_color,
            hover_bg=hover_bg,
            height=height,
        )
    ]
    if show_maximize:
        controls.append(
            _window_button(
                icon=(
                    ui.Icons.FILTER_NONE if actions.maximized else ui.Icons.CROP_SQUARE
                ),
                icon_size=WINDOW_ICON_SIZE,
                on_click=actions.toggle_maximize,
                icon_color=icon_color,
                hover_bg=hover_bg,
                height=height,
            )
        )
    controls.append(
        _window_button(
            icon=ui.Icons.CLOSE,
            icon_size=WINDOW_CLOSE_ICON_SIZE,
            on_click=actions.close,
            icon_color=icon_color,
            hover_bg=_CLOSE_HOVER_BG,
            hover_icon_color=_CLOSE_HOVER_ICON,
            height=height,
        )
    )
    return ui.Row(controls, spacing=0)


__all__ = [
    "ResizeHandleSpec",
    "WindowActions",
    "apply_window_settings",
    "resize_handle_specs",
    "use_window",
    "window_controls",
    "window_resize_edges",
]
