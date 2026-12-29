"""模型层。

定义核心数据结构、状态枚举与常量，并提供响应式状态原语。
本层**不含任何业务逻辑**，也**不做任何 IO**，因此可被其它所有层依赖。
"""

from __future__ import annotations

from cstos.models.audio_rename import (
    AudioTags,
    RenameItem,
    RenameResult,
    RenameState,
)
from cstos.models.constants import (
    COLOR_PRESETS,
    LOGIN_ROUTE,
    PROJECT_MANAGEMENT_ROUTE,
    REGISTER_ROUTE,
    ROOT_ROUTE,
    SETTINGS_ROUTE,
    SCHEDULE_ROUTE,
    TOOLS_ROUTE,
)
from cstos.models.entities import (
    DEFAULT_AVATAR_COLOR,
    Item,
    Message,
    Module,
    User,
)
from cstos.models.enums import MessageRole, ModuleId
from cstos.models.media import (
    AAC_CBR_BITRATE,
    AAC_CUTOFF_HZ,
    AAC_VBR_QUALITY,
    AUDIO_DEFAULT_SOURCE,
    AUDIO_DEFAULT_TARGET,
    AUDIO_SOURCE_FORMATS,
    AUDIO_TARGET_FORMATS,
    COVER_MAX_SIDE,
    COVER_QUALITY_MAX,
    COVER_QUALITY_MIN,
    DEFAULT_COVER_QUALITY,
    AudioConversionOptions,
    BitrateMode,
    ConversionOutcome,
    ConversionTask,
    InputMode,
    RunState,
    TaskState,
)
from cstos.models.project_management import entities as project_management_entities  # noqa: F401
from cstos.models.reactive import Listener, Observable
from cstos.models.route import DEFAULT_MODULE_ID, WorkspaceRoute
from cstos.models.settings import (
    AppSettings,
    ColorSettings,
    DatabaseSettings,
    LayoutSettings,
    WindowSettings,
)
from cstos.models.schedule import background as schedule_background  # noqa: F401
from cstos.models.schedule import schedule as schedule_entity  # noqa: F401
from cstos.models.tools import (
    AUDIO_FORMAT_KEY,
    AUDIO_RENAME_KEY,
    TOOL_CATEGORIES,
    TOOLS_OVERVIEW_KEY,
    ToolCategory,
    ToolEntry,
    find_category,
    find_tool,
    iter_tools,
    menu_key_for_location,
    tool_route,
)

__all__ = [
    "AAC_CBR_BITRATE",
    "AAC_CUTOFF_HZ",
    "AAC_VBR_QUALITY",
    "AUDIO_DEFAULT_SOURCE",
    "AUDIO_DEFAULT_TARGET",
    "AUDIO_FORMAT_KEY",
    "AUDIO_RENAME_KEY",
    "AUDIO_SOURCE_FORMATS",
    "AUDIO_TARGET_FORMATS",
    "COLOR_PRESETS",
    "COVER_MAX_SIDE",
    "COVER_QUALITY_MAX",
    "COVER_QUALITY_MIN",
    "DEFAULT_AVATAR_COLOR",
    "DEFAULT_COVER_QUALITY",
    "DEFAULT_MODULE_ID",
    "LOGIN_ROUTE",
    "PROJECT_MANAGEMENT_ROUTE",
    "REGISTER_ROUTE",
    "ROOT_ROUTE",
    "SETTINGS_ROUTE",
    "SCHEDULE_ROUTE",
    "TOOLS_OVERVIEW_KEY",
    "TOOLS_ROUTE",
    "TOOL_CATEGORIES",
    "AppSettings",
    "AudioConversionOptions",
    "AudioTags",
    "BitrateMode",
    "ColorSettings",
    "ConversionOutcome",
    "ConversionTask",
    "DatabaseSettings",
    "InputMode",
    "Item",
    "LayoutSettings",
    "Listener",
    "Message",
    "MessageRole",
    "Module",
    "ModuleId",
    "Observable",
    "RenameItem",
    "RenameResult",
    "RenameState",
    "RunState",
    "TaskState",
    "ToolCategory",
    "ToolEntry",
    "User",
    "WindowSettings",
    "WorkspaceRoute",
    "find_category",
    "find_tool",
    "iter_tools",
    "menu_key_for_location",
    "tool_route",
]