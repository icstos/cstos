# CSTOS

Enterprise collaboration desktop application built on **cs-ui**, a local declarative UI library that wraps Flet 1.x. Ships chat, contacts, email, project management, and schedule management modules.

## Features

- **Chat Module**: Real-time messaging with bubble-style chat interface
- **Contacts**: Department and contact browsing
- **Email**: Email list and detail viewing
- **Project Management**: A first-class built-in module implemented across all five layers: project ledger (local Git repositories with remote/branch/change detection), version management (pull, commit & push, commit statistics with CSV export), and packaging & settings (runs `flet build`, archives previous output to a history folder, persists build options). Shares the host database and logging; no external app is required
- **Schedule Management**: A first-class built-in module implemented across all five layers: today's schedules in list / quadrant views, a month / week (hourly timeline) / year calendar, one-level sub-schedules, filters and drag ordering, due date & time badges, and background tasks (notifications, scripts, periodic refresh) driven by APScheduler. Shares the host database, logging, theme and shortcuts; no external app is required
- **Tools**: a Menu-based sub-navigation (overview / image / audio / video). Audio ships two tools. **Format Conversion** calls the local FFmpeg to batch-convert audio; the default preset targets FLAC → M4A (native AAC-LC / twoloop, VBR by default `-q:a 1.1` or switchable CBR 192 kbps, `-cutoff 20000`; cover always re-encoded to standard 4:2:0 baseline JPEG via `-pix_fmt yuvj420p` with `-q:v` 3–5 and scaled to max 1000px, marked as attached picture; `-map_metadata 0`, faststart; input/output paths always double-quoted in the displayed command line); after each file the output container is checked for real cover data (MP4 `covr` / MP3 `APIC` / FLAC `PICTURE`) and reported in the task note, runs asynchronously with per-file status, progress and cancellation. **File Rename** scans a folder recursively, reads `artist` / `title` tags via ffprobe (repairing GBK-as-Latin-1 mojibake) and proposes `artist-title.ext` names shown side by side with the current ones; every new name can be edited per row, conflicts (invalid name, duplicate target, existing file) are flagged and skipped; the summary chips above the list (total / pending / unchanged, plus done / failed / conflict when present) act as filters — clicking one shows only the rows of that state (the number on the chip is the row count), clicking it again or「显示全部」returns to the total view; and 「确认重命名」 applies the plan with a two-phase rename (temp name first, so swaps/chains work; failures roll back to the original name)
- **Theme Customization**: Customizable accent color, sidebar color, background, and more
- **Frameless Window**: Custom title bar; content is flush with the client area on all four sides (no outer inset). Supports drag, double-click maximize, minimize/maximize/close, and resizing from the window edges (top / left / right / bottom and three bottom corners; the transparent resize grips steer clear of the title-bar buttons, leaving the top-right corner to Close)
- **Responsive Layout**: List panel width can be freely adjusted by dragging

## Tech Stack

- **UI library**: [cs-ui](projects/cs-ui) >= 1.2.0, < 1.3 (local package, built on Flet >= 1.2.0, < 1.3)
- **Flet usage rule**: application code only does `import ui`; no `import flet` anywhere in the project
- **Database**: SQLite + [SQLModel](https://sqlmodel.tiangolo.com/) >= 0.0.22
- **Scheduling / Notifications**: APScheduler >= 3.10, < 4 + flet-notifications >= 1.2.0 (background task reminders & alerts)
- **Configuration**: TOML config file + dataclass typed loading
- **Python Version**: >= 3.12

## Architecture

MVVM with strict layered dependency inversion. Dependencies flow in one
direction only — `View -> ViewModel -> Service -> Infra` — and every layer may
use `Models`. High-level layers depend on **abstractions**, never on concrete
technology.

| Layer | Responsibility | May import |
| --- | --- | --- |
| `models` | Entities, enums, constants, route value objects, reactive primitives. No business logic, no I/O. | `models` |
| `infra` | Wraps technology (TOML, SQLite, JSON, hashing) behind `Protocol` interfaces defined in `infra/protocols.py`. | `models`, `infra` |
| `service` | Orchestrates business use cases against those interfaces. | `models`, `infra.protocols`, `service` |
| `viewmodel` | Pure-Python UI state. Calls services, notifies subscribers. **Zero UI imports.** | `models`, `service`, `viewmodel` |
| `view` | Declarative `ui` components. Renders state, dispatches events. No business logic. | `models`, `viewmodel`, `view`, `ui` |

UI is a pure function of state (`UI = f(state)`). A `ViewModel` extends
`Observable`; `view/hooks.py::use_view_model` subscribes a component to a
view model, and any state change re-renders it. Theme changes therefore apply
instantly without reload hacks.

`src/cstos/container.py` is the composition root (the only place that knows which
concrete implementation satisfies each interface) and root `main.py` is the entry (sys.path bootstrap delegating to `cstos.bootstrap.run`)
point. Neither is part of the five layers.

## Project Structure

```
cstos/
├── src/
│   └── cstos/
│       ├── __init__.py
│       ├── _paths.py            # 资源路径唯一出口
│       ├── bootstrap.py         # 启动入口，暴露 run()
│       ├── container.py         # 组合根
│       ├── project_management_integration.py  # Project management composition root: services + VM factory on the host database
│       ├── schedule_integration.py  # Schedule management composition root: services + VM factory on the host database
│       ├── models/                  # 第 1 层：数据结构，无逻辑、无 IO
│       │   ├── entities.py  # Module / Item / Message / User（SQLModel）
│       │   └── project_management/  # Project/commit/setting entities, DTOs, build options, errors
│       │   ├── schedule/  # Schedule / background-task entities, quadrant & due rules, lunar calendar, agenda, DTOs, errors
│       │   ├── enums.py  # ModuleId、MessageRole
│       │   ├── settings.py  # AppSettings 及四个配置节
│       │   ├── route.py  # WorkspaceRoute 值对象
│       │   ├── reactive.py  # Observable（状态 + 通知）
│       │   ├── session.py  # AuthSession 值对象
│       │   └── constants.py  # 预设色、路由常量
│       ├── infra/                  # 第 2 层：抽象接口背后的技术实现
│       │   ├── protocols.py  # SettingsStore / SessionStore / 仓库 / 哈希器
│       │   ├── config_store.py  # TOML 读写
│       │   ├── database.py  # 引擎、会话、结构迁移
│       │   ├── seed.py  # 演示数据 + 默认账号
│       │   ├── workspace_repository.py
│       │   ├── user_repository.py
│       │   ├── auth_store.py  # 登录态 JSON 持久化
│       │   ├── password_hasher.py  # PBKDF2-HMAC-SHA256
│       │   └── project_management/  # Repositories, Git/Flet CLI, local FS/paths/shell, subprocess runner
│       │   └── schedule/  # Schedule & background-task repositories on the host database, APScheduler gateway
│       ├── service/                  # 第 3 层：业务用例
│       │   ├── auth_service.py  # 登录 / 注册 / 改密 / 登出
│       │   ├── workspace_service.py  # 模块、条目、消息、搜索、置顶、隐藏、删除
│       │   ├── audio_conversion.py  # 音频转换：FFmpeg 参数构造、输出路径、异步执行
│       │   ├── audio_rename.py  # 音频重命名：命名规则、标签读取（含 GBK 乱码修复）、两阶段改名
│       │   ├── settings_service.py  # 配置读取 / 更新 / 持久化
│       │   └── project_management/  # Project/commit/pull/report/build/settings services
│       │   └── schedule/  # Schedule service (CRUD, hierarchy, filtering) + background task service
│       ├── viewmodel/                  # 第 4 层：纯 Python 界面状态
│       │   ├── base.py  # ViewModel 基类 + RouteTarget 约定
│       │   ├── theme.py  # ThemeState（全局响应式配色）
│       │   ├── shell.py  # Login guard + default route
│       │   ├── nav_rail.py  # 模块列表、当前用户、激活模块
│       │   ├── list_panel.py  # 条目、搜索词、宽度、右键菜单动作
│       │   ├── chat_detail.py  # 消息与草稿
│       │   ├── generic_detail.py  # 详情正文
│       │   ├── search_overlay.py  # 开关、关键词、结果
│       │   ├── settings.py  # 可编辑配色、保存 / 恢复 / 登出
│       │   ├── audio_conversion.py  # 音频转换表单、转换计划与异步批处理
│       │   ├── audio_rename.py  # 音频重命名：逐行改名项、状态判定、确认写入
│       │   ├── auth.py  # 登录 / 注册 / 改密表单
│       │   └── project_management/  # Project management view models (host Observable contract)
│       │   └── schedule/  # Schedule management view model (host Observable contract)
│       └── view/                  # 第 5 层：声明式 ui 组件
│           ├── design.py  # 视觉基线：几何令牌 + 语义色板 Palette
│           ├── hooks.py  # use_view_model / use_palette：状态→渲染桥接
│           ├── contexts.py  # 容器注入
│           ├── app.py  # 根视图 + 路由树
│           ├── window.py  # 窗口配置 + use_window() + 窗口按钮组
│           ├── shell.py  # 标题栏 + 导航栏 + 内容区 + 搜索
│           ├── title_bar.py  # 自有标题栏（无边框窗口）
│           ├── nav_rail.py  # 侧边导航栏
│           ├── project_management/  # Project management views (pages, dialogs, widgets, platform adapter)
│           ├── schedule/  # Schedule management views (app, quadrants, calendar, schedule form/item, background tasks, sidebar)
│           ├── tools.py  # Tools module: Menu sub-navigation + overview + placeholder page
│           ├── audio_convert.py  # Audio › Format Conversion page (input, options, plan & results)
│           ├── audio_rename.py  # Audio › File Rename page (folder scan, side-by-side compare, confirm)
│           ├── workspace.py  # 列表 + 详情双栏布局
│           ├── list_panel.py  # 列表、搜索、右键菜单、拖动调宽
│           ├── detail_chat.py  # 消息气泡 + 输入栏
│           ├── detail_generic.py  # 可滚动详情正文
│           ├── search_overlay.py  # 全局搜索弹窗
│           ├── settings.py  # 设置页
│           ├── auth.py  # 登录 / 注册 / 改密视图
│           ├── icons.py  # 图标名解析
│           └── widgets/  # 纯展示控件（头像、按钮、字段、详情面板）
├── tests/                      # 自动化测试
│   ├── test_architecture.py    # 强制校验上述分层规则
│   ├── test_viewmodel.py       # 业务行为，无需启动 UI
│   ├── test_view_smoke.py      # 离线渲染全部组件
│   ├── test_audio_conversion.py  # Audio conversion: arguments, paths, service, view model
│   ├── test_audio_rename.py  # Audio rename: naming rules, tags, two-phase rename, view model
│   ├── test_schedule_domain.py  # Schedule domain: due rules, table migration, service CRUD/filter/hierarchy
│   ├── test_schedule_background.py  # Background tasks: rules, shared-DB repository, scheduler, VM events
│   ├── test_schedule_integration.py  # Five-layer wiring, route/module ID, terminology contract
│   └── manual/                 # 真机窗口验证脚本
├── main.py                     # 应用入口（sys.path 引导）
└── config.toml                 # 配置文件
```

The project uses a **src layout**: the five layers live under the top-level
`cstos/` package and are imported as `cstos.models`, `cstos.view`, etc.
`config.toml`, `assets/`, `data/` and `tests/` stay at the repository root;
resource paths are resolved exclusively through `cstos._paths`.


## Installation

### Option 1: pip install (Recommended)

```bash
pip install -e .
```

### Option 2: Manual dependency installation

```bash
pip install -e projects/cs-ui   # local UI library (editable)
pip install sqlmodel>=0.0.22
```

## Running

```bash
python main.py
```

## Configuration

Configuration file is located at [config.toml](config.toml), with the following sections:

### \[layout] - Layout Configuration

| Field          | Type | Default | Description                    |
| -------------- | ---- | ------- | ------------------------------ |
| `nav_width`    | int  | 48      | Side navigation bar width (px) |
| `list_min`     | int  | 200     | List panel minimum width (px)  |
| `list_max`     | int  | 480     | List panel maximum width (px)  |
| `list_default` | int  | 300     | List panel default width (px)  |
| `title_bar_h`  | int  | 40      | Title bar height (px)          |

### \[window] - Window Configuration

| Field        | Type | Default                    | Description           |
| ------------ | ---- | -------------------------- | --------------------- |
| `title`      | str  | "CSTOS"                    | Window title          |
| `subtitle`   | str  | "Enterprise Collaboration" | Window subtitle       |
| `width`      | int  | 1180                       | Default window width  |
| `height`     | int  | 720                        | Default window height |
| `min_width`  | int  | 920                        | Minimum window width  |
| `min_height` | int  | 520                        | Minimum window height |
| `frameless`  | bool | true                       | Use frameless window  |

### \[colors] - Color Theme

| Field              | Description                       |
| ------------------ | --------------------------------- |
| `sidebar`          | Sidebar background color          |
| `sidebar_hover`    | Sidebar hover color               |
| `sidebar_active`   | Sidebar active/selected color     |
| `accent`           | Theme accent color                |
| `accent_soft`      | Soft accent color                 |
| `list_bg`          | List background color             |
| `content_bg`       | Content area background color     |
| `border`           | Border color                      |
| `text`             | Primary text color                |
| `text_sec`         | Secondary text color              |
| `title_bar`        | Title bar background color        |
| `search_bg`        | Search box background color       |
| `icon_inactive`    | Inactive icon color               |
| `window_btn_icon`  | Window button icon color          |
| `title_text`       | Title bar text color              |
| `title_subtitle`   | Title bar subtitle color          |
| `input_bg`         | Input field background color      |
| `chat_self_bg`     | Self chat bubble background color |
| `chat_self_border` | Self chat bubble border color     |

### \[database] - Database Configuration

| Field | Type | Default                   | Description             |
| ----- | ---- | ------------------------- | ----------------------- |
| `url` | str  | "sqlite:///data/cstos.db" | Database connection URL |

## Startup Logging

Every launch writes per-stage timings to `logs/cstos.log` and mirrors them to the console. Once the first frame is assembled, a `startup.ready` JSON summary records `total_ms` plus each stage's `duration_ms` (`import_ui`, `client_connect_wait`, `build_container`, `configure_page`, `render_root`).

| Environment variable | Default | Description |
| --- | --- | --- |
| `CSTOS_LOG_LEVEL` | `INFO` | Log level; use `DEBUG` for more detail |
| `CSTOS_LOG_FILE` | `logs/cstos.log` | Custom log path; falls back to console-only if unwritable |

## Data Models

### Module (Feature Module)

| Field         | Type | Description              |
| ------------- | ---- | ------------------------ |
| `id`          | str  | Unique module identifier |
| `label`       | str  | Display name             |
| `icon`        | str  | Unselected icon name     |
| `icon_filled` | str  | Selected icon name       |
| `sort_order`  | int  | Sort order               |

### Item (List Entry)

| Field          | Type | Description             |
| -------------- | ---- | ----------------------- |
| `id`           | str  | Unique item identifier  |
| `module_id`    | str  | Parent module ID        |
| `name`         | str  | Item name               |
| `subtitle`     | str  | Subtitle                |
| `preview`      | str  | Preview text            |
| `time`         | str  | Time display            |
| `color`        | str  | Avatar background color |
| `detail_title` | str  | Detail page title       |
| `detail_body`  | str  | Detail page content     |

### Message (Chat Message)

| Field        | Type | Description                  |
| ------------ | ---- | ---------------------------- |
| `id`         | int  | Auto-increment ID            |
| `item_id`    | str  | Parent item ID               |
| `role`       | str  | Message role (`me` / `them`) |
| `text`       | str  | Message content              |
| `sort_order` | int  | Sort order                   |

### Schedule Management Tables (shared database, unified SQLModel metadata)

| Table | Entity | Description |
| --- | --- | --- |
| `schedules` | `Schedule` | Schedule ledger: title, notes, quadrant (`importance` / `urgency`), due date & local due time, status, `parent_id` (one-level sub-schedules), ordering, completion timestamp |
| `background_jobs` | `BackgroundJob` | Background task records: name, kind (notify / script / refresh), schedule rule (`schedule_kind` + interval / daily time / one-shot time), pause & finish flags, last run state |
| `background_runs` | `BackgroundRun` | Execution history per background task: started/finished timestamps, outcome, message |

## Development

### Running Tests

```bash
pytest tests/                      # Architecture rules + view models + component rendering
python tests/manual/startup_check.py   # Launch the real app and report runtime errors
python tests/manual/render_check.py    # Screenshot the window and detect Flutter grey blocks
python tests/manual/theme_check.py     # Drive a real theme change and verify it applies
```

`tests/test_architecture.py` statically enforces the layering rules, so a
layering violation fails the suite instead of silently rotting.

### Adding a New Module

1. Add a `Module` record in `src/cstos/infra/seed.py`
2. Add the route in `src/cstos/view/app.py` and a view model in `src/cstos/viewmodel/`
3. Register the view model in `src/cstos/container.py`

External apps are integrated **directly into the host tree**:

1. Keep path bootstrapping and an assembly factory in `src/cstos/<integration>.py`,
   and inject that factory from the container.
2. `view/<module>.py` only builds the view model from the factory and renders the
   child root component.
3. Chain page-level callbacks such as keyboard handlers — never overwrite them —
   and disable the child's own log hooks when embedded so it cannot take over the
   host's logging and exception handlers.
4. When the child's semantic colors are evaluated at import time, defer the first
   factory call until the host theme is configured.

Project management and schedule management are fully merged into the host's five
layers: their tables live in the shared SQLModel metadata (see Data Models), and
database access, logging and exception hooks all reuse host facilities;
`project_management_integration.py` and `schedule_integration.py` only wire services
on the host database and expose view-model factories. Existing databases are migrated
in place: the legacy `tasks` table is renamed to `schedules`, and the legacy `todo`
module row becomes `schedule` / 日程管理 with its icon refreshed (user-customised
labels are preserved).

### Customizing Theme

Click the settings button in the bottom-left corner to adjust accent, sidebar,
content background and text colour. Pressing "Save" writes `config.toml` and
pushes the new palette into `ThemeState`, which re-renders every subscribed
view immediately — no restart and no navigation required.

## License

MIT
