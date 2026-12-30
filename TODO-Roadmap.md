## 技术约束

- **UI 库 cs-ui（`import ui`）**，依赖声明 `cs-ui>=1.2.0,<1.3`，底层 Flet `>=1.2.0,<1.3`，
  Python `>=3.12`。业务代码**不出现 `import flet`**（测试会扫描全项目强制校验），需要用到
  Flet 原生控件时从 `ui` 拿同名符号。用 `ui.Button`（不是 `ElevatedButton`）、
  `ui.NoInputBorder()`（不是 `InputBorder.NONE`）。
- **flet 1.2 / cs-ui 1.2 适配口径**（护栏见 `tests/test_flet12_compat.py`）：
  - 键盘事件 `KeyboardEvent.key` 是 `ui.KeyboardKey` 枚举（成员与自己的字符串值相等），
    快捷键判断按枚举成员写（如 `ui.KeyboardKey.F` / `ui.KeyboardKey.ESCAPE`），不要用小写字符串；
  - `on_hover` 的 `event.data` 可能是布尔值也可能是 `"true"` 字符串，统一用
    `view.hooks.use_hover()` / `hover_entered()` 归一，不在视图里直接 `== "true"`；
  - `ui.SegmentedButton.selected` 是 `set[str]`：单选取 `next(iter(selected), None)`，
    不按下标读；回调里读 `event.control.selected` 或 `event.data` 均可；
  - 有状态组件（`Input` / `SelectBox` / `Switch` / `NumberInput` / `Menu` 等）必须 `use_ref`
    固定实例后再调 `.ui()`，且 `.ui()` 只能在渲染上下文里调；
  - 输入框边框只走 `border=ui.outline_input(...)` / `ui.NoInputBorder()`，
    不再使用 flet 1.2 已弃用的 `TextField.border_radius` / `border_color` / `border_width` /
    `focused_border_*` 与 `InputBorder.OUTLINE` 旧写法（1.3.0 删除）；
  - 表单族组件内部走 `ft.use_page_size`，不调 `apply_responsive(page)` 也会随窗口跨档；
    `use_responsive()` 仍需 `apply_responsive(page)`，当前项目未使用应用级响应式。
- **样式必须显式给全**：`ui.Button` 的 `bgcolor` / `side` / `shape` 都有预设，
  自定义配色时要同时给 `bgcolor`、`overlay_color`、`side`、`shape`，
  否则会出现「白底白字」这类预设色回写的问题。
- 几何与配色只从 `view/design.py` 取（`SPACE`/`RADIUS`/`FONT_*`/`Palette`），
  视图里不写魔法数字与裸色值。
- `page.padding` / `page.spacing` / `page.bgcolor` 在 1.x 已不存在，
  赋值**不报错但不生效**；页面背景用根视图的 `Container`，
  窗口底色用 `page.window.bgcolor`。
- `@ft.component` 组件只能由 `page.render()` 渲染，不能直接调用；
  `page.render()` 收的是组件函数本身。
- 全部类型注解，优先新语法（`X | None`、`list[T]`、PEP 695 泛型）。

## 架构红线（测试会强制校验）

依赖**单向**：`view -> viewmodel -> service -> infra`，所有层可依赖 `models`。
目录即分层：

- `models/` 无逻辑、无 IO，不依赖任何其它层。包括实体、枚举、常量、路由值对象、Observable等
- `infra/` 通过 `infra/protocols.py` 暴露 `Protocol`；实现放在各 `*_store` /
  `*_repository` 模块。
- `service/` **只**导入 `infra.protocols`，不得导入具体实现。
- `viewmodel/` **零 UI 依赖**，纯 Python 类，不操作 UI 组件。
- `view/` 无业务逻辑，只渲染状态、分发事件；只允许 `from ui import ...`
  形式的整包导入（禁止 `from ui.xxx import`，保持库内部结构调整时不波及业务）。
- `container.py` 是唯一知道「接口→实现」映射的地方。
- 校验命令：`pytest tests/test_architecture.py`。

## 惯用写法

- **状态驱动渲染**：组件内 `vm = use_view_model(use_container().xxx)`，
  VM 状态变更 → `notify()` → 组件重渲染。禁止用 `importlib.reload` 或
  反复导航来强制刷新。
- **导航**：VM 方法返回目标路由字符串（`RouteTarget`），由 View 执行
  `use_navigate()` 返回的函数。VM 内不得出现 `page.navigate`。
- **纯展示控件**放在 `view/widgets/`，配色等依赖由参数传入，不自行读状态。
- 组件内的 Hook 调用必须在任何提前 `return` 之前。
- 所有面向用户的文案统一使用中文。

## 已知坑

- `models/entities.py` 不能加 `from __future__ import annotations`，
  否则 SQLModel 的 Relationship 注解解析失败。
- 密码哈希格式 `salt$hash`（PBKDF2-SHA256，100000 次）**不可更改**，
  否则既有用户无法登录。
- 数据库表名由类名决定（`Module`→`module`），字段名即列名，不可随意改名。
- `data/cstos.db` 与 `data/auth.json` 是用户数据，测试须使用临时目录
  （见 `tests/conftest.py`）。
- `config.toml` 里的键名与 `models/settings.py` 字段名一一对应，不可改名。

## 验证习惯

改动后至少跑：

```bash
pytest tests/                          # 全量自动化（含 test_flet12_compat.py）
python tests/manual/startup_check.py   # 真机启动
python tests/manual/render_check.py    # 截图 + 灰块检测
ruff check .
```

静态检查全绿**不等于**能跑：历史上有两个错误（`page.render` 上下文、
`Container(spacing=...)`）只有真机启动才暴露；`tests/test_flet12_compat.py`
会把依赖下限、键盘事件枚举、悬停载荷归一与弃用边框写法的回流挡在提交之前。
真机点击的坐标是**逻辑**坐标（物理像素 / DPI）。

## 真机点击坐标（tests/manual/）

- `probe_support.ROOT_PADDING = 0.0`：根视图内边距已在 `apply_window_settings` 清零
  （Flet `View` 默认 `Padding.all(10)`），内容贴合客户区四边，截图像素 / DPI 即逻辑坐标。
- 缩放手柄（`view/window.py::resize_handle_specs`）按外壳骨架避让窗口按钮：
  顶边只压标题栏拖动区，左右边从标题栏下方开始，顶右角不设手柄。改标题栏 /
  按钮尺寸时需同步检查 `tests/test_window_chrome.py`。
- `probe_support.client_logical_size()` 取客户区尺寸；窗口矩形尺寸已删除勿再用。
- 验证截图用**程序化判据**（数特定颜色像素），不要靠 Read 工具看图——
  它会按内容去重，文件变了也可能显示旧图。
- 扫颜色边界用精确取值；`#f4f6f9` 与 `#F7F9FB` 仅差 3，容差稍大就混淆。
- 前几次点击可能被系统吃掉，坐标正确也可能一次不生效，需要重试。

## UI 尺寸调整

导航栏尺寸集中在 `view/nav_rail.py` 顶部的 `RAIL_*` 常量中，改栏宽时
按钮/图标/头像/设置键应同比收缩。外层 Column 必须设
`horizontal_alignment=CENTER`，否则子列会左对齐而非栏内居中。
`Container.width` 是内容宽度，水平 padding 会额外撑大占位。

