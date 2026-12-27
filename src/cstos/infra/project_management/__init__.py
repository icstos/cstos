"""项目管理基础设施层。

包含 Git / Flet CLI 封装、子进程执行器、本地路径与文件系统适配、系统外壳集成，
以及基于宿主 SQLite 数据库的项目、提交与设置仓储。业务层只依赖
:mod:`cstos.infra.project_management.protocols` 中的抽象接口。
"""

from __future__ import annotations

from cstos.infra.project_management.commit_repository import SqlCommitRepository
from cstos.infra.project_management.flet_cli import FletCli
from cstos.infra.project_management.git_cli import GitCli
from cstos.infra.project_management.localfs import LocalFileSystem
from cstos.infra.project_management.localpaths import LocalPaths
from cstos.infra.project_management.process import SubprocessRunner
from cstos.infra.project_management.project_repository import SqlProjectRepository
from cstos.infra.project_management.project_settings_store import SqlSettingsRepository
from cstos.infra.project_management.shell import ExplorerShell

__all__ = [
    "ExplorerShell",
    "FletCli",
    "GitCli",
    "LocalFileSystem",
    "LocalPaths",
    "SqlCommitRepository",
    "SqlProjectRepository",
    "SqlSettingsRepository",
    "SubprocessRunner",
]
