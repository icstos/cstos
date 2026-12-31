"""应用启动逻辑。

集中 ``configure_page`` 与 :func:`run`，让根目录的 ``main.py`` 退化成
「sys.path 引导 + 调用 run」的纯入口。这样开发态 ``python main.py``、
可编辑安装的 ``cstos`` 命令、以及隔离打包三条路径共用同一份实现。

启动策略：重量级的容器装配与视图树导入推迟到 Flet 客户端连接之后，
与客户端自身的启动过程重叠；各阶段耗时写入 :mod:`cstos.startup` 日志。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from cstos.startup import StartupTimer, configure_logging, module_import_elapsed_ms

if TYPE_CHECKING:
    import ui

    from cstos.container import AppContainer


def configure_page(page: ui.Page, container: AppContainer) -> None:
    """把窗口与主题配置下发到页面。

    字体不在此处配置：由 cs-ui 的主题链路统一管理。``ThemeProvider`` 下发
    主题时会调用 ``ui.apply_fonts``，按运行平台选择系统字体与中文回退字体。

    cs-ui 1.2.2 起主题状态按**页面会话**（``UiSession``）隔离：这里必须把
    ``page`` 显式传给 ``ui.theme_state(page)``，否则在页面上下文之外调用会
    落到默认会话，页面自己新建的会话仍是出厂主色 / system 明暗。

    Args:
        page: 页面对象。
        container: 已装配好的应用容器。
    """
    import ui

    from cstos.view.window import apply_window_settings

    settings = container.settings_service
    window = settings.window()
    colors = settings.colors()

    apply_window_settings(page, window, bgcolor=colors.content_bg)

    # Material 主题：主色种子取自用户配置的强调色，整套色板由它推导；
    # 明暗固定为浅色——配色配置本身是一套浅色方案。
    theme_state = ui.theme_state(page)
    theme_state.set_mode("light")
    theme_state.set_primary(colors.accent)


def run() -> None:
    """启动应用，并记录完整启动耗时。"""
    logger = configure_logging()
    timer = StartupTimer()
    logger.info(
        "startup.begin import_to_run_ms=%.2f", module_import_elapsed_ms()
    )

    container: AppContainer | None = None

    def start(page: ui.Page) -> None:
        """Flet 客户端连接后的首帧装配。"""
        nonlocal container

        try:
            # 从 run() 到此处的时间即 Flet 客户端启动 + 建连耗时。
            timer.record("client_connect_wait", timer.elapsed_ms())

            if container is None:
                from cstos.container import build_container

                with timer.stage("build_container"):
                    container = build_container()

            with timer.stage("configure_page"):
                configure_page(page, container)

            # @ui.component 组件不能直接调用：page.render 会建立渲染上下文，
            # 且它接收的是组件函数本身，而非已实例化的控件。
            with timer.stage("render_root"):
                from cstos.view.app import RootWithContainer

                page.render(RootWithContainer, container)

            timer.summary()
        except Exception:
            logger.exception("首帧装配失败")
            raise

    with timer.stage("import_ui"):
        import ui

    logger.info("startup.ui_run_launch elapsed_ms=%.2f", timer.elapsed_ms())
    try:
        ui.run(start)
    except Exception:
        logger.exception("应用启动失败")
        raise
