"""项目管理子系统的组合根：按依赖方向自下而上装配项目、提交、拉取、报表、打包服务。

本模块与 :mod:`cstos.container` 同属进程启动期的连线职责（不在五层业务包内），
是唯一认识项目管理具体实现的地方。数据库、日志与配置均由宿主统一管理：

* 存储复用宿主 ``SqliteDatabase``（表结构由宿主统一的 SQLModel 元数据创建）；
* 日志经标准库 ``logging`` 输出到宿主已配置的处理器；
* 打包参数通过数据库 ``setting`` 表持久化，默认值由运行环境推导。

换掉任何一项技术实现，只需改这个文件；上层服务与视图模型无需改动。
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from cstos.infra.database import SqliteDatabase
from cstos.infra.project_management import locations
from cstos.infra.project_management.commit_repository import SqlCommitRepository
from cstos.infra.project_management.flet_cli import FletCli
from cstos.infra.project_management.git_cli import GitCli
from cstos.infra.project_management.localfs import LocalFileSystem
from cstos.infra.project_management.localpaths import LocalPaths
from cstos.infra.project_management.process import SubprocessRunner
from cstos.infra.project_management.project_repository import SqlProjectRepository
from cstos.infra.project_management.project_settings_store import SqlSettingsRepository
from cstos.infra.project_management.shell import ExplorerShell
from cstos.models.project_management.settings import (
    BuildSettings,
    GitSettings,
    env_flag,
)
from cstos.service.project_management.build_service import BuildService
from cstos.service.project_management.commit_service import CommitService
from cstos.service.project_management.project_service import ProjectService
from cstos.service.project_management.pull_service import PullService
from cstos.service.project_management.report_service import ReportService
from cstos.service.project_management.settings_service import SettingsService
from cstos.viewmodel.project_management.app_vm import AppViewModel

__all__ = [
    "ProjectManagementApplication",
    "ProjectManagementServices",
    "build_application",
]


@dataclass(frozen=True, slots=True)
class ProjectManagementServices:
    """项目管理服务层入口，界面只需认识它们。"""

    projects: ProjectService
    commits: CommitService
    pulls: PullService
    reports: ReportService
    build: BuildService
    settings: SettingsService


@dataclass(frozen=True, slots=True)
class ProjectManagementApplication:
    """装配完成的项目管理子系统；服务无状态可复用，视图模型每个会话独立创建。"""

    services: ProjectManagementServices

    def create_view_model(self) -> AppViewModel:
        """为一次窗口会话创建独立的视图模型树。"""
        return AppViewModel(
            projects=self.services.projects,
            commits=self.services.commits,
            pulls=self.services.pulls,
            reports=self.services.reports,
            build=self.services.build,
            settings=self.services.settings,
        )


def build_application(
    database: SqliteDatabase,
    *,
    build_defaults: BuildSettings | None = None,
) -> ProjectManagementApplication:
    """在宿主已初始化的数据库上装配项目管理子系统。

    Args:
        database: 宿主共享的数据库门面；项目相关表已随宿主建表流程创建。
        build_defaults: 打包参数默认值；``None`` 时按运行环境推导。

    Returns:
        可直接创建视图模型的项目管理应用对象。
    """
    runner = SubprocessRunner()
    paths = LocalPaths()
    shell = ExplorerShell()

    git_settings = GitSettings()
    build_defaults = build_defaults or default_build_settings()

    project_store = SqlProjectRepository(database)
    commit_store = SqlCommitRepository(database)
    settings_store = SqlSettingsRepository(database)
    git = GitCli(runner, git_settings)
    filesystem = LocalFileSystem()

    settings = SettingsService(store=settings_store, defaults=build_defaults)
    settings.reload()

    def current() -> BuildSettings:
        """此刻生效的打包参数；注入函数而非快照，设置页保存后立即生效。"""
        return settings.current

    packager = FletCli(runner, current)

    services = ProjectManagementServices(
        projects=ProjectService(
            projects=project_store,
            commits=commit_store,
            git=git,
            paths=paths,
            shell=shell,
            concurrency=git_settings.concurrency,
        ),
        commits=CommitService(projects=project_store, git=git, shell=shell),
        pulls=PullService(projects=project_store, git=git, shell=shell),
        reports=ReportService(
            projects=project_store,
            commits=commit_store,
            git=git,
            history_limit=git_settings.history_limit,
        ),
        build=BuildService(
            packager=packager,
            filesystem=filesystem,
            shell=shell,
            settings=current,
        ),
        settings=settings,
    )
    return ProjectManagementApplication(services=services)


def default_build_settings() -> BuildSettings:
    """把环境变量与运行环境翻译成打包参数的默认值。

    这些只是默认值：用户在「设置」页保存过的值会覆盖它们。

    Returns:
        默认打包参数包。
    """
    defaults = BuildSettings()
    output_root = locations.build_output_root(defaults.output_root)
    return replace(
        defaults,
        output_root=str(output_root),
        template_dir=str(locations.build_template_dir(output_root)),
        company=env_flag("CSTOS_BUILD_COMPANY", defaults.company),
        copyright=env_flag("CSTOS_BUILD_COPYRIGHT", defaults.copyright),
        python_version=env_flag(
            "CSTOS_BUILD_PYTHON_VERSION", defaults.python_version
        ),
        executable=env_flag(defaults.executable_env, ""),
    )
