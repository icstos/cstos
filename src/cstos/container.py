"""组合根：依赖装配。

这里是**唯一**知道「抽象接口对应哪个具体实现」的地方。所有实现按
``View -> ViewModel -> Service -> Infra`` 的顺序自底向上装配，高层拿到的是
接口而非实现，因此替换存储介质只需改动本文件。

本模块不属于五个业务层，仅承担进程启动期的连线职责。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from cstos.infra import (
    FfmpegConverter,
    FfprobeReader,
    JsonSessionStore,
    Pbkdf2PasswordHasher,
    SqliteDatabase,
    SqlUserRepository,
    SqlWorkspaceRepository,
    TomlSettingsStore,
    initialize_database,
)
from cstos.project_management_integration import build_application
from cstos.schedule_integration import build_application as build_schedule_application
from cstos.service import (
    AudioConversionService,
    AudioRenameService,
    AuthService,
    SettingsService,
    WorkspaceService,
)
from cstos.viewmodel import (
    AudioConversionViewModel,
    AudioRenameViewModel,
    ChangePasswordViewModel,
    ChatDetailViewModel,
    GenericDetailViewModel,
    ListPanelViewModel,
    LoginViewModel,
    NavRailViewModel,
    RegisterViewModel,
    SearchOverlayViewModel,
    SettingsViewModel,
    ShellViewModel,
    ThemeState,
)

if TYPE_CHECKING:
    from cstos.viewmodel.project_management.app_vm import AppViewModel
    from cstos.viewmodel.schedule.ports import ScheduleViewModel


@dataclass(frozen=True, slots=True)
class AppContainer:
    """应用依赖容器。

    服务以 ``*_service`` 命名，视图模型以业务语义命名，避免同名歧义。
    """

    settings_service: SettingsService
    workspace_service: WorkspaceService
    auth_service: AuthService

    theme: ThemeState
    shell: ShellViewModel
    nav_rail: NavRailViewModel
    list_panel: ListPanelViewModel
    chat_detail: ChatDetailViewModel
    generic_detail: GenericDetailViewModel
    search_overlay: SearchOverlayViewModel
    login: LoginViewModel
    register: RegisterViewModel
    change_password: ChangePasswordViewModel
    settings: SettingsViewModel
    audio_conversion: AudioConversionViewModel
    audio_rename: AudioRenameViewModel

    # 项目管理与日程管理都是宿主内置模块，复用宿主数据库、日志与配置设施。
    build_project_management_view_model: Callable[[], AppViewModel]
    build_schedule_view_model: Callable[[], ScheduleViewModel]


def build_container(
    config_path: Path | None = None,
    session_path: Path | None = None,
) -> AppContainer:
    """自底向上装配全部依赖，并完成数据库初始化。

    Args:
        config_path: 配置文件路径；``None`` 表示使用默认位置。
        session_path: 登录状态文件路径；``None`` 表示使用默认位置。

    Returns:
        可直接供视图层使用的容器。
    """
    # ── 基础设施 ────────────────────────────────────────────
    settings_store = TomlSettingsStore(config_path)
    settings_service = SettingsService(settings_store)

    hasher = Pbkdf2PasswordHasher()
    database = SqliteDatabase(settings_service.settings().database.url)
    initialize_database(database, hasher)

    # 项目管理与日程管理都和宿主共享同一个 SQLite 数据库与日志设施。
    project_management = build_application(database)
    schedule_application = build_schedule_application(database)

    # ── 业务服务（只注入抽象接口）────────────────────────────
    workspace_service = WorkspaceService(SqlWorkspaceRepository(database))
    auth_service = AuthService(
        SqlUserRepository(database), hasher, JsonSessionStore(session_path)
    )
    audio_conversion_service = AudioConversionService(FfmpegConverter())
    audio_rename_service = AudioRenameService(FfprobeReader())

    # ── 视图模型 ────────────────────────────────────────────
    theme = ThemeState(settings_service)

    return AppContainer(
        settings_service=settings_service,
        workspace_service=workspace_service,
        auth_service=auth_service,
        theme=theme,
        shell=ShellViewModel(workspace_service, auth_service),
        nav_rail=NavRailViewModel(workspace_service, auth_service),
        list_panel=ListPanelViewModel(workspace_service, settings_service),
        chat_detail=ChatDetailViewModel(workspace_service),
        generic_detail=GenericDetailViewModel(workspace_service),
        search_overlay=SearchOverlayViewModel(workspace_service),
        login=LoginViewModel(auth_service, workspace_service),
        register=RegisterViewModel(auth_service, workspace_service),
        change_password=ChangePasswordViewModel(auth_service),
        settings=SettingsViewModel(settings_service, theme, auth_service),
        audio_conversion=AudioConversionViewModel(audio_conversion_service),
        audio_rename=AudioRenameViewModel(audio_rename_service),
        build_project_management_view_model=project_management.create_view_model,
        build_schedule_view_model=schedule_application.create_view_model,
    )
