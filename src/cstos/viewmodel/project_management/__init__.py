"""项目管理视图模型层。

持有不可变界面状态、调用业务服务，并通过宿主 :class:`~cstos.models.reactive.Observable`
通知视图重渲染。本层不依赖任何 UI 组件库，可脱离界面单独测试。

* :class:`AppViewModel` —— 页签、全局项目列表、快捷键
* :class:`ProjectsViewModel` —— 项目台账的增删改查与筛选
* :class:`PullViewModel` —— 远程仓库、抓取对照与拉取
* :class:`CommitViewModel` —— 提交与推送
* :class:`ReportsViewModel` —— 提交统计与 CSV 导出
* :class:`BuildViewModel` —— 打包
* :class:`SettingsViewModel` —— 打包参数
"""

from __future__ import annotations

from cstos.viewmodel.project_management.app_vm import (
    AppState,
    AppViewModel,
    Tab,
    VersionTab,
)
from cstos.viewmodel.project_management.build_vm import (
    ArchiveFailure,
    BuildState,
    BuildViewModel,
    ToolInfo,
)
from cstos.viewmodel.project_management.commit_vm import (
    ChangeSummary,
    CommitResult,
    CommitState,
    CommitViewModel,
)
from cstos.viewmodel.project_management.projects_vm import (
    ProjectDraft,
    ProjectFilter,
    ProjectsState,
    ProjectsViewModel,
    SortKey,
)
from cstos.viewmodel.project_management.pull_vm import (
    PullResult,
    PullState,
    PullViewModel,
    RemoteDraft,
    RemoteMode,
)
from cstos.viewmodel.project_management.reports_vm import (
    ReportsState,
    ReportsViewModel,
)
from cstos.viewmodel.project_management.settings_vm import (
    SettingsState,
    SettingsViewModel,
)

__all__ = [
    "AppState",
    "AppViewModel",
    "ArchiveFailure",
    "BuildState",
    "BuildViewModel",
    "ChangeSummary",
    "CommitResult",
    "CommitState",
    "CommitViewModel",
    "ProjectDraft",
    "ProjectFilter",
    "ProjectsState",
    "ProjectsViewModel",
    "PullResult",
    "PullState",
    "PullViewModel",
    "RemoteDraft",
    "RemoteMode",
    "ReportsState",
    "ReportsViewModel",
    "SettingsState",
    "SettingsViewModel",
    "SortKey",
    "Tab",
    "ToolInfo",
    "VersionTab",
]
