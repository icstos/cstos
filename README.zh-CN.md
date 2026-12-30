# CSTOS

企业协作桌面应用，基于本地 UI 库 **cs-ui**（封装 Flet 1.x 的声明式组件库）构建，提供聊天、通讯录、邮箱、项目管理、日程管理和工具等功能模块。

## 功能特性

- **聊天模块**：实时消息收发，支持气泡式聊天界面
- **通讯录**：部门和联系人浏览
- **邮箱**：邮件列表与详情查看
- **项目管理**：宿主内置模块，按五层架构完整实现：项目一览（本地 Git 仓库台账、探测远程/分支/变更）、版本管理（拉取、提交与推送、提交统计与 CSV 导出）、打包与设置（调用 `flet build`，旧产物自动移入历史版本，打包参数持久化）。与宿主同库同日志，不再依赖任何外部程序
- **日程管理**：宿主内置模块，按五层架构完整实现：今日日程（列表 / 四象限看板）、月 / 周（时间轴）/ 年日历、一层子日程、筛选与拖拽排序、截止日期与时刻徽标，以及后台任务（通知提醒 / 定时脚本 / 周期刷新，由 APScheduler 调度）。与宿主同库同日志，复用宿主主题与快捷键，不再依赖任何外部程序
- **工具**：基于 Menu 的子功能栏（工具一览 / 图片 / 音频 / 视频）；音频 › 格式转换调用本机 FFmpeg 批量转换音频格式，默认面向 FLAC → M4A（原生 AAC-LC · twoloop，VBR 均衡 `-q:a 1.1`、可切换 CBR 192 kbps；保留封面与元数据、元数据前置），支持异步执行、进度与取消
- **主题自定义**：支持自定义主题色、侧栏色、背景色等
- **无边框窗口**：自定义标题栏，内容贴合客户区四边（无外层留白）；支持拖动、双击最大化、最小化/最大化/关闭，以及从界面边缘拖拽缩放（顶部 / 左右 / 底部与三个底角；缩放手柄避让标题栏右侧的窗口按钮，右上角让位给关闭按钮）
- **响应式布局**：列表面板宽度可自由拖拽调整

## 技术栈

- **UI 库**：[cs-ui](projects/cs-ui) >= 1.2.0, < 1.3（本地包，底层 Flet >= 1.2.0, < 1.3）
- **Flet 用法约束**：业务代码只 `import ui`，全项目不出现 `import flet`
- **数据库**：SQLite + [SQLModel](https://sqlmodel.tiangolo.com/) >= 0.0.22
- **调度与通知**：APScheduler >= 3.10, < 4 + flet-notifications >= 1.2.0（后台任务提醒与通知）
- **配置管理**：TOML 配置文件 + dataclass 类型化加载
- **Python 版本**：>= 3.12

## 架构

采用 MVVM + 严格分层依赖倒置。依赖**单向流动**：
`View -> ViewModel -> Service -> Infra`，且所有层都可依赖 `Models`。
高层只依赖**抽象接口**，不依赖具体技术实现。

| 层级 | 职责 | 允许导入 |
| --- | --- | --- |
| `models` | 实体、枚举、常量、路由值对象、响应式原语。无业务逻辑、无 IO。 | `models` |
| `infra` | 封装底层技术（TOML / SQLite / JSON / 哈希），并通过 `cstos/infra/protocols.py` 中的 `Protocol` 暴露抽象接口。 | `models`、`infra` |
| `service` | 编排业务流程，只针对抽象接口编程。 | `models`、`infra.protocols`、`service` |
| `viewmodel` | 纯 Python 的界面状态；调用业务服务并通知订阅者。**零 UI 依赖。** | `models`、`service`、`viewmodel` |
| `view` | 声明式 `ui` 组件：渲染状态、分发事件，无业务逻辑。 | `models`、`viewmodel`、`view`、`ui` |

界面完全是状态的纯函数（`UI = f(state)`）。视图模型继承 `Observable`，
`cstos/view/hooks.py::use_view_model` 把组件订阅到视图模型，状态一变即重渲染。
因此换主题是即时生效的，不再需要重载模块或连续导航。

`src/cstos/container.py` 是组合根（唯一知道「抽象接口对应哪个具体实现」的地方），
根目录 `main.py` 只做 sys.path 引导并转调 `cstos.bootstrap.run`；两者都不属于五个层级。

## 项目结构

```
cstos/
├── src/
│   └── cstos/
│       ├── __init__.py
│       ├── _paths.py            # 资源路径唯一出口
│       ├── bootstrap.py         # 启动入口，暴露 run()
│       ├── container.py         # 组合根
│       ├── project_management_integration.py  # 项目管理组合根：复用宿主数据库装配服务与 VM 工厂
│       ├── schedule_integration.py  # 日程管理组合根：复用宿主数据库装配服务与 VM 工厂
│       ├── models/                  # 第 1 层：数据结构，无逻辑、无 IO
│       │   ├── entities.py  # Module / Item / Message / User（SQLModel）
│       │   └── project_management/  # 项目/提交/设置实体、DTO、打包参数与领域异常
│       │   ├── schedule/  # 日程 / 后台任务实体、象限与到期规则、农历、日历投影、DTO 与领域异常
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
│       │   └── project_management/  # 项目仓储、Git/Flet CLI、本地文件/路径/外壳、子进程
│       │   └── schedule/  # 宿主数据库上的日程 / 后台任务仓储与 APScheduler 网关
│       ├── service/                  # 第 3 层：业务用例
│       │   ├── auth_service.py  # 登录 / 注册 / 改密 / 登出
│       │   ├── workspace_service.py  # 模块、条目、消息、搜索、置顶、隐藏、删除
│       │   ├── audio_conversion.py  # 音频转换：FFmpeg 参数构造、输出路径、异步执行
│       │   ├── audio_rename.py  # 音频重命名：命名规则、标签读取（含 GBK 乱码修复）、两阶段改名
│       │   ├── settings_service.py  # 配置读取 / 更新 / 持久化
│       │   └── project_management/  # 项目/提交/拉取/报表/打包/打包参数服务
│       │   └── schedule/  # 日程服务（增删改查、层级、筛选）与后台任务服务
│       ├── viewmodel/                  # 第 4 层：纯 Python 界面状态
│       │   ├── base.py  # ViewModel 基类 + RouteTarget 约定
│       │   ├── theme.py  # ThemeState（全局响应式配色）
│       │   ├── shell.py  # 登录守卫 + 默认路由
│       │   ├── nav_rail.py  # 模块列表、当前用户、激活模块
│       │   ├── list_panel.py  # 条目、搜索词、宽度、右键菜单动作
│       │   ├── chat_detail.py  # 消息与草稿
│       │   ├── generic_detail.py  # 详情正文
│       │   ├── search_overlay.py  # 开关、关键词、结果
│       │   ├── settings.py  # 可编辑配色、保存 / 恢复 / 登出
│       │   ├── audio_conversion.py  # 音频转换表单、转换计划与异步批处理
│       │   ├── audio_rename.py  # 音频重命名：逐行改名项、状态判定、确认写入
│       │   ├── auth.py  # 登录 / 注册 / 改密表单
│       │   └── project_management/  # 项目管理视图模型（遵循宿主 Observable 契约）
│       │   └── schedule/  # 日程管理视图模型（遵循宿主 Observable 契约）
│       └── view/                  # 第 5 层：声明式 ui 组件
│           ├── design.py  # 视觉基线：几何令牌 + 语义色板 Palette
│           ├── hooks.py  # use_view_model / use_palette：状态→渲染桥接
│           ├── contexts.py  # 容器注入
│           ├── app.py  # 根视图 + 路由树
│           ├── window.py  # 窗口配置 + use_window() + 窗口按钮组
│           ├── shell.py  # 标题栏 + 导航栏 + 内容区 + 搜索
│           ├── title_bar.py  # 自有标题栏（无边框窗口）
│           ├── nav_rail.py  # 侧边导航栏
│           ├── project_management/  # 项目管理视图包（页面、对话框、组件、平台适配）
│           ├── schedule/  # 日程管理视图包（应用主体、象限、日历、日程表单 / 条目、后台任务、侧栏）
│           ├── tools.py  # 工具模块：Menu 子功能栏 + 工具一览 + 占位页
│           ├── audio_convert.py  # 音频 › 格式转换页（输入、参数、计划与结果）
│           ├── audio_rename.py  # 音频 › 文件重命名页（扫描、左右对照、确认）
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
│   ├── test_audio_conversion.py  # 音频转换：参数构造、路径推导、服务与视图模型
│   ├── test_audio_rename.py  # 音频重命名：命名规则、标签、两阶段改名、视图模型
│   ├── test_schedule_domain.py  # 日程领域：到期规则、表迁移、服务增删改查 / 筛选 / 层级
│   ├── test_schedule_background.py  # 后台任务：规则、共享库仓储、调度器、VM 事件
│   ├── test_schedule_integration.py  # 五层装配、路由 / 模块 ID、术语契约
│   └── manual/                 # 真机窗口验证脚本
├── main.py                     # 应用入口（sys.path 引导）
└── config.toml                 # 配置文件
```

项目采用 **src 布局**：五个业务层收在顶层包 `cstos/` 下，模块以
`cstos.models`、`cstos.view` 等形式导入。`config.toml`、`assets/`、`data/`
与 `tests/` 留在仓库根，不随包迁移；资源路径统一由 `cstos._paths` 解析。


## 安装

### 方式一：pip 安装（推荐）

```bash
pip install -e .
```

### 方式二：使用依赖文件

```bash
pip install -e projects/cs-ui    # 本地 UI 库（可编辑安装）
pip install sqlmodel>=0.0.22
```

## 运行

```bash
python main.py
```

## 配置说明

配置文件位于 [config.toml](config.toml)，包含以下配置节：

### \[layout] - 布局配置

| 字段             | 类型  | 默认值 | 说明           |
| -------------- | --- | --- | ------------ |
| `nav_width`    | int | 48  | 侧边导航栏宽度（px）  |
| `list_min`     | int | 200 | 列表面板最小宽度（px） |
| `list_max`     | int | 480 | 列表面板最大宽度（px） |
| `list_default` | int | 300 | 列表面板默认宽度（px） |
| `title_bar_h`  | int | 40  | 标题栏高度（px）    |

### \[window] - 窗口配置

| 字段           | 类型   | 默认值     | 说明        |
| ------------ | ---- | ------- | --------- |
| `title`      | str  | "CSTOS" | 窗口标题      |
| `subtitle`   | str  | "企业协作"  | 窗口副标题     |
| `width`      | int  | 1180    | 窗口默认宽度    |
| `height`     | int  | 720     | 窗口默认高度    |
| `min_width`  | int  | 920     | 窗口最小宽度    |
| `min_height` | int  | 520     | 窗口最小高度    |
| `frameless`  | bool | true    | 是否使用无边框窗口 |

### \[colors] - 颜色主题

| 字段                 | 说明        |
| ------------------ | --------- |
| `sidebar`          | 侧边栏背景色    |
| `sidebar_hover`    | 侧边栏悬停色    |
| `sidebar_active`   | 侧边栏选中色    |
| `accent`           | 主题强调色     |
| `accent_soft`      | 柔和强调色     |
| `list_bg`          | 列表背景色     |
| `content_bg`       | 内容区背景色    |
| `border`           | 边框颜色      |
| `text`             | 主文字颜色     |
| `text_sec`         | 次要文字颜色    |
| `title_bar`        | 标题栏背景色    |
| `search_bg`        | 搜索框背景色    |
| `icon_inactive`    | 未激活图标颜色   |
| `window_btn_icon`  | 窗口按钮图标颜色  |
| `title_text`       | 标题栏文字颜色   |
| `title_subtitle`   | 标题栏副标题颜色  |
| `input_bg`         | 输入框背景色    |
| `chat_self_bg`     | 己方聊天气泡背景色 |
| `chat_self_border` | 己方聊天气泡边框色 |

### \[database] - 数据库配置

| 字段    | 类型  | 默认值                       | 说明        |
| ----- | --- | ------------------------- | --------- |
| `url` | str | "sqlite:///data/cstos.db" | 数据库连接 URL |

## 启动日志与耗时

每次启动都会把各阶段耗时写入 `logs/cstos.log`（同时输出到控制台），并在首帧装配完成后输出一条 `startup.ready` JSON 汇总，包含 `total_ms` 与分阶段 `duration_ms`。典型阶段：`import_ui`、`client_connect_wait`、`build_container`、`configure_page`、`render_root`。

| 环境变量 | 默认值 | 说明 |
| --- | --- | --- |
| `CSTOS_LOG_LEVEL` | `INFO` | 日志级别，设为 `DEBUG` 可看到更多细节 |
| `CSTOS_LOG_FILE` | `logs/cstos.log` | 自定义日志文件路径；不可写时自动退化为仅控制台输出 |

## 数据模型

### Module（功能模块）

| 字段            | 类型  | 说明     |
| ------------- | --- | ------ |
| `id`          | str | 模块唯一标识 |
| `label`       | str | 显示名称   |
| `icon`        | str | 未选中图标名 |
| `icon_filled` | str | 选中图标名  |
| `sort_order`  | int | 排序序号   |

### Item（列表条目）

| 字段             | 类型  | 说明      |
| -------------- | --- | ------- |
| `id`           | str | 条目唯一标识  |
| `module_id`    | str | 所属模块 ID |
| `name`         | str | 名称      |
| `subtitle`     | str | 副标题     |
| `preview`      | str | 预览文本    |
| `time`         | str | 时间显示    |
| `color`        | str | 头像背景色   |
| `detail_title` | str | 详情页标题   |
| `detail_body`  | str | 详情页正文   |

### Message（聊天消息）

| 字段           | 类型  | 说明                  |
| ------------ | --- | ------------------- |
| `id`         | int | 自增 ID               |
| `item_id`    | str | 所属条目 ID             |
| `role`       | str | 消息角色（`me` / `them`） |
| `text`       | str | 消息内容                |
| `sort_order` | int | 排序序号                |

### 项目管理表（与宿主同库，统一由 SQLModel 管理）

| 表名 | 对应实体 | 说明 |
| --- | --- | --- |
| `project` | `ProjectEntity` | 项目台账：名称、本地路径、可见性，以及探测缓存（远程/分支/领先落后/待提交数/错误） |
| `commitrecord` | `CommitEntity` | 采集到的提交历史：所属项目、哈希、作者、说明、提交时间、增删行数与文件数（项目删除时一并清理） |
| `setting` | `SettingEntity` | `flet build` 打包参数的键值持久化（文本值，新增参数无需迁移） |

### 日程管理表（与宿主同库，统一由 SQLModel 管理）

| 表名 | 对应实体 | 说明 |
| --- | --- | --- |
| `schedules` | `Schedule` | 日程台账：标题、备注、象限（`importance` / `urgency`）、`due_date` 与本地 `due_time`、状态、`parent_id`（一层子日程）、排序与完成时间 |
| `background_jobs` | `BackgroundJob` | 后台任务：名称、形态（通知提醒 / 定时脚本 / 数据刷新）、调度规则（`schedule_kind` + 间隔 / 每天时刻 / 单次时间）、暂停与完成标记、上次运行状态 |
| `background_runs` | `BackgroundRun` | 每次执行的运行记录：起止时间、结果与说明 |

## 开发

### 运行测试

```bash
pytest tests/                        # 分层规则 + 视图模型 + 组件渲染
python tests/manual/startup_check.py # 真实启动应用并捕获运行期异常
python tests/manual/render_check.py  # 截图窗口并检测 Flutter 灰块
python tests/manual/theme_check.py   # 驱动一次真实换肤并验证全局生效
```

`tests/test_architecture.py` 会静态校验分层规则，因此一旦出现跨层依赖，
测试会直接失败，而不是等到日后腐化。

### 添加新模块

1. 在 `src/cstos/infra/seed.py` 中添加 `Module` 记录
2. 在 `src/cstos/view/app.py` 中登记路由，并在 `src/cstos/viewmodel/` 中添加对应视图模型
3. 在 `src/cstos/container.py` 中完成装配

集成外部程序走**直接融入宿主**一条路：

1. 在 `src/cstos/<integration>.py` 收口路径引导与装配工厂，由组合根下发工厂；
2. `view/<module>.py` 只取工厂造视图模型，然后直接渲染子程序根组件；
3. 页面级回调（键盘事件）串成链，不能相互覆盖；子程序自己的日志钩子要在嵌入时
   关闭，避免接管宿主的异常与日志配置；
4. 子程序的语义色若在模块导入期求值，工厂必须延迟到宿主主题配置完成后再调用。

项目管理与日程管理均已完全并入宿主五层：表结构由宿主统一的 SQLModel 元数据管理（见「数据模型」），
数据库连接、日志与异常钩子全部复用宿主设施，`project_management_integration.py` 与
`schedule_integration.py` 只负责在宿主数据库上装配服务并下发视图模型工厂。既有数据库会在启动时
原地迁移：旧表 `tasks` 改名为 `schedules`，旧模块行 `todo` 迁到 `schedule` 并同步为「日程管理」
与日历图标（用户自定义过的名称保持不变）；新增表与模块记录自动补齐，无需手工重建。

### 工具模块（音频格式转换 / 文件重命名）

「工具」模块位于日程管理之下，子功能栏基于 cs-ui 的 `Menu` 组件：顶层为工具一览、
图片、音频、视频，图片 / 视频的子选项先以禁用项占位备用。音频下已上线两个工具：
**格式转换** 与 **文件重命名**。

#### 音频 › 格式转换

调用本机 FFmpeg（`PATH` 中的 `ffmpeg`，或用环境变量 `CSTOS_FFMPEG` 指定）异步转换：

- 输入支持多选文件或整个文件夹（递归扫描指定格式）；「保存至输入文件夹」勾选（默认开启）时
  输出到源文件所在目录（文件夹输入时保留原有子目录结构），关闭后可在「输出路径」里指定目录，
  未指定时不允许开始并给出引导；
- 默认参数面向 FLAC → M4A（最优方案，仅有限自定义）：
  - 音频：`-c:a aac -profile:a aac_low -aac_coder twoloop`，码率默认 VBR 均衡
    `-q:a 1.1`（实测平均约 160–200 kbps，可切换为 CBR `-b:a 192k`）、`-cutoff 20000`、首条音轨 `-map 0:a:0`；
  - 封面：`-map 0:v:0?`（无封面不报错）`-c:v mjpeg -q:v 4 -pix_fmt yuvj420p`
    `-vf "scale='min(1000,iw)':'min(1000,ih)':force_original_aspect_ratio=decrease"`
    `-disposition:v:0 attached_pic`；`-q:v` 质量只开放 3–5（默认 4）；
  - 容器与全局：`-map_metadata 0`、`-movflags +faststart`、`-threads 0`、
    `-hide_banner -loglevel error -nostdin -n`（开启「自动覆盖输出文件」时换 `-y`）；
  - 封面没有开关：目标容器支持封面（WAV 不支持，自动加 `-vn`）就一律转码并标记。
    `-pix_fmt yuvj420p` 不可省：省略时 MJPG 编码器会沿 4:4:4 写出 1×2 采样因子，
    Apple 系 JPEG 解码器直接拒绘（封面等于没写）；
  - 路径在界面显示的命令行里一律用双引号包裹（实际执行走 argv，不经 shell，中文 /
    空格 / 特殊字符原样到达 FFmpeg）；
- 转换完成后校验输出容器里实际存在的封面数据（MP4 `covr` / MP3 `APIC` / FLAC
  `PICTURE`），通过时任务说明标注「封面 ✓」，未检出时明确提示；
- 输出先写同目录临时文件，成功后原子替换；失败或取消不会留下残缺文件；
- 页面实时展示转换计划、将执行的完整命令、逐项状态与进度，可随时取消。

#### 音频 › 文件重命名

选择文件夹 → 递归扫描全部音频文件，读取内嵌标签（本机 ffprobe：`PATH` / 与 ffmpeg
同目录，或用环境变量 `CSTOS_FFPROBE` 指定）→ 逐行左右对照「当前名称 → 建议的新名称」：

- 命名规则：`歌手-歌名.后缀`（例 `0199.司南-冬眠.m4a` → `司南-冬眠.m4a`）；歌手与歌名
  取自 `artist` / `title` 标签，任一缺失（或标签文字编码损坏）时不给建议、保留原名并在
  行下注明原因；非法字符（`< > : " / \ | ? *`）会被清理，首尾空白与点会去掉；
- 右侧「新名称」可直接人工修改；每行状态：待重命名 / 无改动 / 冲突（名称为空、含非法
  字符、扩展名与原文件不一致、与其它行的新名称相同、目标文件已存在）/ 已重命名 / 失败；
- 列表上方的统计标签（总计 / 待重命名 / 无改动，以及出现的 已重命名 / 失败 / 冲突）
  即筛选器：点击只看对应状态的行，标签上的数字就是筛选后的行数；再点一次当前标签或点
  「显示全部」回到「总计」。筛选按实时状态匹配，正在编辑的行即使暂时变为冲突也会留在当前
  筛选里不消失；在该筛选下确认后若无匹配行（如待重命名已全部完成）自动回到「总计」；
- 「确认重命名（N）」才真正写入文件名：两阶段改名（源文件 → 同目录临时名 → 目标名），
  支持互换 / 链式改名，失败时把文件挪回原名并标注原因，可再次确认重试；冲突行不执行；
- 老中文 MP3 常见的「GBK 字节被当成 Latin-1」乱码标签会先修复（`音频怪物`，而不是
  `ÒôÆµ¹ÖÎï`），避免用乱码当文件名；带 `U+FFFD` 的损坏标签一律不给建议；
- 对照列表用 `ListView`（固定行高 + 按视口懒构建），上千个文件也能流畅滚动；读取标签
  进度实时显示，ffprobe 并发 6 个。

### 自定义主题

在应用内点击左下角设置按钮，可调整主颜色、侧栏色、内容背景与文字色。
点击「保存」后配置写入 `config.toml`，同时把新配色推入 `ThemeState`，
所有已订阅的视图立即重渲染——无需重启，也无需跳转。

## License

MIT
