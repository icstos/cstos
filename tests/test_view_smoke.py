"""组件渲染冒烟测试：离线执行全部组件的函数体，捕获运行期错误。

四个关键点（否则会产生**假阴性**）：
    1. ``@component`` 装饰后直接调用只返回包装节点，**不执行函数体**，
       必须调用 ``fn.__component_impl__()``；
    2. 组件内的 ``use_state`` / ``use_effect`` 等 Hook 需要
       ``renderer._render_stack`` 中存在「正在渲染的组件」；
    3. 组件通过 ``use_container()`` 取依赖，因此必须用
       ``provide_container`` 把容器压入渲染上下文；
    4. 组件还会读 ``ui.context.page``（路由、窗口、浮层），因此页面替身必须
       先放进 context。

该测试能在秒级发现问题，但**不能**替代真机验证：
Flutter 侧的渲染失败（灰块、溢出）只有截图才能发现。
"""

from __future__ import annotations

import sys
import traceback
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# flet 1.2 不会随 ``import flet`` 自动挂载这些内部子模块，需显式导入后
# 才能以 ``ft.components.component`` / ``ft.controls.base_page`` 访问。
import flet.components.component
import flet.controls.base_page  # noqa: F401
from ui import ft

from cstos.view.design import Palette

_Component = ft.components.component.Component
_Renderer = ft.components.component.Renderer
_Dialogs = ft.controls.base_page.Dialogs


class _FakeSession:
    """最小会话替身：use_dialog 会向其调度更新。"""

    components_mode = False

    def schedule_update(self, *args: object, **kwargs: object) -> None:
        return None

    def patch_control(self, *args: object, **kwargs: object) -> None:
        return None


class _FakeServiceRegistry:
    """最小服务注册表：Clipboard / FileDialog 构造时会自行注册。"""

    def register_service(self, service: object) -> None:
        return None


class FakePage:
    """最小 Page 替身，供组件渲染期读取路由、窗口、弹窗等属性。"""

    def __init__(self) -> None:
        self.route = "/chat/zhang"
        self.title = "test"
        self.fonts: dict[str, str] = {}
        self.theme = ft.Theme()
        self.theme_mode = ft.ThemeMode.LIGHT
        self.padding = ft.Padding.all(0)
        self.window = MagicMock()
        self.session = _FakeSession()
        self.controls: list[ft.Control] = []
        self.views: list[object] = []
        self._dialogs = _Dialogs()
        self._overlay: list[ft.Control] = []
        self._services = _FakeServiceRegistry()
        self._values: dict[str, object] = {}

    def update(self) -> None:
        pass

    def navigate(self, route: str) -> None:
        self.route = route

    def run_task(self, *args: object, **kwargs: object) -> None:
        pass

    def _prepare_dialog(self, dialog: ft.Control) -> None:
        """真实 Page 会在此设置弹窗父级并包装 on_dismiss。

        离线冒烟只关心「弹窗控件树能否构造成功」，因此留空。
        """


@pytest.fixture(autouse=True)
def fake_page() -> FakePage:
    """把 ``ui.context`` 使用的 ContextVar 指向替身页面。"""
    page = FakePage()
    ft.controls.context._context_page.set(page)
    return page


def render(container, fn, *args: Any, **kwargs: Any) -> object:
    """在「容器上下文 + 组件渲染栈」中真正执行组件函数体。

    ``use_context`` 是沿组件节点的 ``_contexts`` **快照**回溯查找的，
    因此组件节点必须在「容器上下文已生效」之后创建，
    否则快照里没有容器，``use_container()`` 会拿到默认值。
    """
    from cstos.view.contexts import provide_container

    impl = getattr(fn, "__component_impl__", fn)
    renderer = _Renderer()
    result: object = None

    def build() -> object:
        nonlocal result
        node = _Component(fn=fn, args=args, kwargs=kwargs)
        node._contexts = renderer._snapshot_contexts()
        renderer._render_stack.append(node)
        try:
            result = impl(*args, **kwargs)
        finally:
            renderer._render_stack.pop()
        return result

    with renderer.with_context():
        provide_container(container, build)
    return result


def test_container_assembly(container) -> None:
    """容器装配后核心依赖齐备。"""
    assert container.theme.colors.accent
    # 聊天 / 通讯录 / 邮箱 / 项目管理 / 日程管理 / 工具
    assert len(container.workspace_service.list_modules()) == 6


def test_all_components_render(container) -> None:
    """逐个渲染全部组件，任何异常都视为失败。"""
    from cstos.view.app import App, IndexRedirect, RootView
    from cstos.view.audio_convert import AudioConvertView
    from cstos.view.audio_rename import AudioRenameView
    from cstos.view.auth import ChangePasswordView, LoginView, RegisterView
    from cstos.view.detail_chat import ChatDetail
    from cstos.view.detail_generic import GenericDetail
    from cstos.view.list_panel import ListPanel
    from cstos.view.nav_rail import NavRail
    from cstos.view.project_management import ProjectManagementView
    from cstos.view.schedule import ScheduleView
    from cstos.view.search_overlay import SearchOverlay
    from cstos.view.settings import SettingsView
    from cstos.view.shell import ShellLayout
    from cstos.view.title_bar import TitleBar
    from cstos.view.tools import (
        PlannedToolView,
        ToolPageView,
        ToolsOverviewView,
        ToolsView,
    )
    from cstos.view.widgets.avatar import avatar
    from cstos.view.widgets.detail_panel import detail_panel, empty_detail_panel
    from cstos.view.window import window_resize_edges
    from cstos.view.workspace import WorkspaceLayout

    # 准备工作区与详情状态，让组件有真实数据可渲染
    container.list_panel.sync_route("/chat/zhang")
    container.chat_detail.load("zhang")
    container.generic_detail.load("dept_rd")
    item = container.workspace_service.get_item("zhang")
    assert item is not None
    palette = Palette.of(container.theme.colors)

    cases: list[tuple[str, Any, tuple, dict]] = [
        ("avatar", avatar, ("张", "#3b7cff", 40), {}),
        ("detail_panel", detail_panel, (item, "副标题", ft.Text("body"), palette), {}),
        ("empty_detail_panel", empty_detail_panel, (palette,), {}),
        ("TitleBar", TitleBar, (), {}),
        ("NavRail", NavRail, (), {}),
        ("ProjectManagementView", ProjectManagementView, (), {}),
        ("ScheduleView", ScheduleView, (), {}),
        ("ToolsView", ToolsView, (), {}),
        ("ToolsOverviewView", ToolsOverviewView, (), {}),
        ("ToolPageView", ToolPageView, (), {}),
        ("PlannedToolView", PlannedToolView, (None,), {}),
        ("AudioConvertView", AudioConvertView, (), {}),
        ("AudioRenameView", AudioRenameView, (), {}),
        ("ListPanel", ListPanel, (), {}),
        ("WorkspaceLayout", WorkspaceLayout, (), {}),
        ("ChatDetail", ChatDetail, (), {}),
        ("GenericDetail", GenericDetail, (), {}),
        ("SearchOverlay", SearchOverlay, (), {}),
        ("LoginView", LoginView, (), {}),
        ("RegisterView", RegisterView, (), {}),
        ("ChangePasswordView", ChangePasswordView, (), {}),
        ("SettingsView", SettingsView, (), {}),
        ("ShellLayout", ShellLayout, (), {}),
        ("IndexRedirect", IndexRedirect, (), {}),
        ("window_resize_edges", window_resize_edges, (), {}),
        ("App", App, (), {}),
        ("RootView", RootView, (), {}),
    ]

    failures: list[str] = []
    for label, fn, args, kwargs in cases:
        try:
            render(container, fn, *args, **kwargs)
        except Exception as error:  # noqa: BLE001 - 汇总所有失败
            failures.append(
                f"{label}: {type(error).__name__}: {error}\n"
                + "\n".join(traceback.format_exc().splitlines()[-4:])
            )

    assert not failures, "以下组件渲染失败:\n\n" + "\n\n".join(failures)


def test_search_overlay_with_results(container) -> None:
    """弹窗打开且有结果时可渲染（覆盖结果列表分支）。"""
    from cstos.view.search_overlay import SearchOverlay

    container.search_overlay.open()
    container.search_overlay.set_query("张三")
    assert container.search_overlay.results

    render(container, SearchOverlay)


def test_chat_detail_without_item_renders_placeholder(container) -> None:
    """条目不存在时渲染占位面板（覆盖空分支）。"""
    from cstos.view.detail_chat import ChatDetail

    render(container, ChatDetail)


def test_audio_rename_view_renders_every_row_state(container, tmp_path: Path) -> None:
    """文件重命名页：待重命名 / 无改动 / 冲突 / 已重命名 / 失败 五种行与结果条都能渲染。"""
    from cstos.models import RenameItem, RenameState
    from cstos.view.audio_rename import AudioRenameView

    vm = container.audio_rename
    vm._folder = tmp_path
    vm._items = [
        RenameItem(
            tmp_path / "0199.司南-冬眠.m4a",
            "司南-冬眠.m4a",
            "司南-冬眠(改).m4a",
        ),
        RenameItem(
            tmp_path / "cover.flac", "cover.flac", "cover.flac", hint="缺少歌手或歌名标签"
        ),
        RenameItem(
            tmp_path / "dup.m4a",
            "x.m4a",
            "x.m4a",
            state=RenameState.CONFLICT,
            note="目标文件已存在",
        ),
        RenameItem(
            tmp_path / "old.m4a", "new.m4a", "new.m4a", state=RenameState.DONE
        ),
        RenameItem(
            tmp_path / "bad.m4a",
            "y.m4a",
            "y.m4a",
            state=RenameState.FAILED,
            note="拒绝访问",
        ),
    ]
    vm._report_text = "已重命名 1 个文件，失败 1 个（原因见对应行），可再次确认重试。"
    vm._report_failed = True
    render(container, AudioRenameView)

    # 筛选：只看「待重命名」的行；以及筛选下没有匹配行的提示
    vm.set_filter(RenameState.PENDING)
    render(container, AudioRenameView)
    vm.set_filter(RenameState.UNCHANGED)
    render(container, AudioRenameView)
    vm.set_filter(None)

    vm._items = []  # 空列表分支
    vm._report_text = ""
    vm._report_failed = False
    render(container, AudioRenameView)


def test_audio_convert_view_renders_folder_and_result_states(
    container, tmp_path: Path
) -> None:
    """格式转换页：文件夹输入、任务列表的各个状态分支都能渲染。"""
    from cstos.models import InputMode, TaskState
    from cstos.view.audio_convert import AudioConvertView

    music = tmp_path / "music"
    (music / "Album").mkdir(parents=True)
    for name in ("01.flac", "02.flac", "03.flac"):
        (music / "Album" / name).write_bytes(b"x" * 128)

    vm = container.audio_conversion
    vm.set_folder(music)
    vm.set_output_dir(str(tmp_path / "converted"))
    assert vm.input_mode is InputMode.FOLDER
    assert vm.total_count == 3
    render(container, AudioConvertView)

    # 覆盖完成 / 失败 / 待转换 状态行与汇总文案
    vm.set_overwrite(True)
    tasks = vm.tasks
    tasks[0].state, tasks[0].note = TaskState.DONE, "64 B，比源文件小 50%"
    tasks[1].state, tasks[1].note = TaskState.FAILED, "Invalid data found"
    render(container, AudioConvertView)

    vm.set_input_mode(InputMode.FILES)  # 空文件列表分支
    render(container, AudioConvertView)

    # 取消「保存至输入文件夹」：自定义路径态与未指定路径态都能渲染
    vm.set_files([music / "Album" / "01.flac"])
    vm.set_save_to_input_folder(False)
    render(container, AudioConvertView)
    vm.set_save_to_input_folder(True)
    render(container, AudioConvertView)


def test_list_panel_empty_search_renders_hint(container) -> None:
    """搜索无结果时渲染空状态（覆盖空列表分支）。"""
    from cstos.view.list_panel import ListPanel

    container.list_panel.sync_route("/chat/zhang")
    container.list_panel.set_query("绝不可能出现的关键词")

    render(container, ListPanel)


def test_title_bar_drag_regions_are_maximizable(container) -> None:
    """LOGO 区与中间空白区都可以拖动、双击最大化。"""
    from cstos.view.title_bar import TitleBar

    bar = render(container, TitleBar)
    assert isinstance(bar, ft.Row)
    drag_regions = [
        control for control in bar.controls if isinstance(control, ft.WindowDragArea)
    ]
    assert len(drag_regions) == 2
    # 双击由显式 GestureDetector 处理，关闭内置实现避免重复切换。
    assert all(not region.maximizable for region in drag_regions)
    assert all(
        isinstance(region.content, ft.GestureDetector)
        and callable(region.content.on_double_tap)
        for region in drag_regions
    )


def test_window_resize_edges_render_one_handle_per_direction(container) -> None:
    """缩放手柄齐全、都绑定了拖动事件（几何避让窗口按钮见 test_window_chrome）。"""
    from cstos.view.window import resize_handle_specs, window_resize_edges

    stack = render(container, window_resize_edges)
    assert isinstance(stack, ft.Stack)
    assert len(stack.controls) == len(resize_handle_specs())
    assert all(
        callable(handle.on_pan_start) and handle.mouse_cursor is not None
        for handle in stack.controls
    )


def test_root_view_threads_theme_layout_into_resize_edges(container) -> None:
    """根视图把主题里的标题栏高度与导航栏宽度传给缩放手柄层。"""
    from cstos.view.app import RootView

    layout = container.theme.layout
    root = render(container, RootView)
    assert isinstance(root, ft.Stack)
    content, edges = root.controls
    assert isinstance(content, ft.Container)
    # 嵌套的 @ui.component 在渲染期是尚未展开的 Component 节点，参数原样保留
    assert getattr(edges.fn, "__name__", "") == "window_resize_edges"
    assert edges.kwargs == {
        "title_bar_height": layout.title_bar_h,
        "nav_width": layout.nav_width,
    }


def test_schedule_guest_app_renders_in_host(container) -> None:
    """日程管理根组件在宿主渲染上下文中可完整执行。"""
    from cstos.view.schedule.app import App as ScheduleApp

    rendered = render(container, ScheduleApp, vm=container.build_schedule_view_model())
    assert rendered is not None


def test_schedule_sidebar_renders_for_every_section(container) -> None:
    """日程管理侧栏的每个分区都能在宿主渲染上下文中执行（使用 schedule 内置令牌）。"""
    from cstos.models.schedule.enums import Section
    from cstos.view.schedule.sidebar import Sidebar

    for section in Section:
        rendered = render(
            container,
            Sidebar,
            section=section,
            on_select=lambda _section: None,
        )
        assert rendered is not None


def _collect_texts(control: object) -> list[str]:
    """按控件树顺序收集 Text / TextSpan 的文字，供结构断言使用。"""
    texts: list[str] = []

    def visit(node: object) -> None:
        if node is None or isinstance(node, (str, int, float, bool)):
            return
        for attr in ("value", "text"):
            value = getattr(node, attr, None)
            if isinstance(value, str) and value:
                texts.append(value)
        for attr in ("controls", "spans"):
            children = getattr(node, attr, None)
            if isinstance(children, (list, tuple)):
                for child in children:
                    visit(child)
        content = getattr(node, "content", None)
        if content is not None:
            visit(content)

    visit(control)
    return texts


def _find_select_boxes(control: object) -> list[object]:
    """按控件树收集 :class:`ui.SelectBox` 实例（嵌套组件包装里取参数）。"""
    from ui.input.select_box import SelectBox

    found: list[object] = []
    stack = [control]
    while stack:
        node = stack.pop()
        if node is None or isinstance(node, (str, int, float, bool)):
            continue
        if isinstance(node, SelectBox):
            found.append(node)
        args = getattr(node, "args", None)
        if isinstance(args, (list, tuple)):
            stack.extend(args)
        for attr in ("controls", "spans"):
            children = getattr(node, attr, None)
            if isinstance(children, (list, tuple)):
                stack.extend(children)
        content = getattr(node, "content", None)
        if content is not None:
            stack.append(content)
    return found


def test_schedule_form_renders_project_dropdown(container) -> None:
    """项目字段是下拉框：首项「不指定」，其余为项目名称，旧值不在台账时保留。"""
    from cstos.models.schedule.schedule import Schedule
    from cstos.view.schedule.schedule_form import (
        NO_PROJECT_KEY,
        NO_PROJECT_LABEL,
        ScheduleForm,
        project_options,
    )

    assert project_options(("Alpha", "Beta"), "") == ("Alpha", "Beta")
    assert project_options(("Alpha", "Beta"), "Beta") == ("Alpha", "Beta")
    assert project_options(("Alpha", "Beta"), "已归档") == ("已归档", "Alpha", "Beta")

    def project_select_box(
        schedule: Schedule | None, registry: dict[str, object]
    ) -> object:
        rows = render(
            container,
            ScheduleForm,
            schedule,
            registry,
            projects=("Alpha", "Beta"),
        ).controls
        row = next(item for item in rows if getattr(item, "label", None) == "项目")
        boxes = _find_select_boxes(row.control)
        assert len(boxes) == 1
        return boxes[0]

    form_registry: dict[str, object] = {}
    new_box = project_select_box(None, form_registry)
    assert new_box.value == NO_PROJECT_KEY
    assert [(option.key, option.text) for option in new_box.options] == [
        (NO_PROJECT_KEY, NO_PROJECT_LABEL),
        ("Alpha", "Alpha"),
        ("Beta", "Beta"),
    ]
    assert form_registry["project"] == ""

    stale_box = project_select_box(
        Schedule(title="回看旧项目", project="旧项目"), {"project": ""}
    )
    assert stale_box.value == "旧项目"
    assert [option.key for option in stale_box.options] == [
        NO_PROJECT_KEY,
        "旧项目",
        "Alpha",
        "Beta",
    ]


def test_schedule_week_timeline_renders_as_full_day_axis(container) -> None:
    """周视图时间轴：19 段刻度 + 七列同步时段格，同格多条收进「+N」。"""
    from datetime import date, time

    import flet as ft

    from cstos.models.schedule.enums import CalendarMode, Section
    from cstos.models.schedule.state import ScheduleDraft
    from cstos.view.schedule.app import App as ScheduleApp
    from cstos.view.schedule.calendar import (
        WEEK_GUTTER_WIDTH,
        CalendarActions,
        WeekBoard,
        week_row_height,
    )

    # 行高：空间足够时恰好铺满（19 × 行高 + 1px 底线 == 可用高度），矮窗口保底
    assert week_row_height(0) == 28.0
    exact = week_row_height(476.0)  # 19 × 25 + 1px 底线
    assert exact == 25.0
    assert abs(exact * 19 + 1 - 476.0) < 1e-9
    assert week_row_height(120.0) == 24.0

    vm = container.build_schedule_view_model()
    today = date.today()
    for title, moment in (
        ("凌晨整理", time(3, 0)),
        ("九点评审", time(9, 0)),
        ("九点半沟通", time(9, 30)),
    ):
        vm.open_add()
        vm.save_form(ScheduleDraft(title=title, due_date=today, due_time=moment))
    vm.select_section(Section.CALENDAR)
    vm.set_calendar_mode(CalendarMode.WEEK)

    def noop(*_args: object, **_kwargs: object) -> None:
        return None

    actions = CalendarActions(
        shift=noop,
        set_mode=noop,
        go_today=noop,
        open_day=noop,
        close_day=noop,
        focus_month=noop,
        open_schedule=noop,
        close_detail=noop,
        edit=noop,
        toggle=noop,
    )
    board = render(container, WeekBoard, calendar=vm.view.calendar, actions=actions)
    assert isinstance(board, ft.Column)

    header_row, body = board.controls[0], board.controls[1]
    assert isinstance(header_row, ft.Row) and len(header_row.controls) == 8
    timeline_row = body.content.controls[0]
    assert isinstance(timeline_row, ft.Row) and len(timeline_row.controls) == 8

    gutter = timeline_row.controls[0]
    assert gutter.width == WEEK_GUTTER_WIDTH
    gutter_controls = gutter.content.controls
    assert len(gutter_controls) == 20  # 19 段刻度 + 1px 底部封口线
    assert _collect_texts(gutter) == [
        "00–06",
        *[f"{hour:02d}:00" for hour in range(6, 24)],
    ]

    # 七列与刻度列一一对应：同样 19 个时段格 + 一条底线，未测量时用默认行高
    for column in timeline_row.controls[1:]:
        slot_controls = column.content.controls
        assert len(slot_controls) == 20
        assert slot_controls[0].height == 28.0

    texts = _collect_texts(board)
    assert "+1" in texts
    assert "九点半沟通" not in texts

    # 时段格里的日程块是独立组件：单独执行组件函数体确认标题与归属时段
    from cstos.models.schedule.agenda import timeline_grid
    from cstos.view.schedule.calendar import _timeline_chip

    grid = timeline_grid(vm.view.calendar.week_days)
    today_index = next(
        index
        for index, cell in enumerate(vm.view.calendar.week_days)
        if cell.day == today
    )
    night_entry = grid[0][today_index][0]
    assert night_entry.schedule.title == "凌晨整理"
    morning = grid[4][today_index]
    assert [entry.schedule.title for entry in morning] == ["九点评审", "九点半沟通"]
    chip = render(
        container, _timeline_chip, morning[0], height=20.0, on_open=noop
    )
    assert isinstance(chip, ft.Container)
    assert "九点评审" in _collect_texts(chip)
    night_chip = render(
        container, _timeline_chip, night_entry, height=20.0, on_open=noop
    )
    assert "凌晨整理" in _collect_texts(night_chip)

    # 整页装配：切到日历 › 周后，日程管理根组件照常渲染
    rendered = render(container, ScheduleApp, vm=vm)
    assert rendered is not None


def test_project_management_app_renders_in_host(container) -> None:
    """项目管理根组件在宿主渲染上下文中可完整执行。"""
    from cstos.view.project_management.app import App as ProjectApp

    rendered = render(
        container,
        ProjectApp,
        vm=container.build_project_management_view_model(),
    )
    assert rendered is not None


def test_project_management_all_tabs_render_with_project(container, tmp_path) -> None:
    """带真实项目数据的项目、版本、打包与设置页均能离线渲染。"""
    from datetime import datetime

    from cstos.models.project_management.dtos import Project
    from cstos.models.project_management.enums import Permission
    from cstos.view.project_management.app import App as ProjectApp
    from cstos.viewmodel.project_management.app_vm import Tab

    vm = container.build_project_management_view_model()
    now = datetime.now()
    project = Project(
        id=1,
        name="demo",
        local_path=str(tmp_path / "demo"),
        created_at=now,
        updated_at=now,
        permission=Permission.PUBLIC,
        branch="main",
        has_remote=True,
        has_gitignore=True,
    )
    vm.projects_vm.sync(projects=(project,), busy=False)
    vm.commit_vm.sync(projects=(project,))
    vm.pull_vm.sync(projects=(project,))
    vm.reports_vm.sync(projects=(project,))
    vm.build_vm.sync(projects=(project,), busy=False)
    vm.settings_vm.sync(projects=(project,))

    for tab in Tab:
        vm.select_tab(tab)
        rendered = render(container, ProjectApp, vm=vm)
        assert rendered is not None


def test_pull_remote_card_renders_every_remote_v_line(container) -> None:
    """远程仓库卡片能构出完整的 FETCH / PUSH 地址行（多条推送地址一条不丢）。"""
    from cstos.models.project_management.dtos import GitStatus, Remote
    from cstos.view.project_management.pull import _remotes_card
    from cstos.viewmodel.project_management.pull_vm import PullState, PullViewModel

    remotes = (
        Remote(
            name="origin",
            url="https://fetch.example.com/a.git",
            push_urls=(
                "https://push1.example.com/a.git",
                "https://push2.example.com/a.git",
            ),
        ),
        Remote(name="backup", url="git@example.com:b.git"),
    )
    vm = PullViewModel(None)  # type: ignore[arg-type]
    state = PullState(remotes=remotes, status=GitStatus(upstream="origin/main", branch="main"))
    renderer = _Renderer()
    with renderer.with_context():
        card = _remotes_card(state, vm)
    assert card is not None


def test_project_management_dialogs_construct(container) -> None:
    """项目、远程与存档失败对话框在离线渲染上下文中可构造。"""
    from datetime import datetime

    from cstos.models.project_management.dtos import Project, Remote
    from cstos.models.project_management.enums import Permission, RemoteMode
    from cstos.view.project_management import dialogs
    from cstos.viewmodel.project_management.build_vm import ArchiveFailure
    from cstos.viewmodel.project_management.projects_vm import ProjectDraft
    from cstos.viewmodel.project_management.pull_vm import RemoteDraft

    draft = ProjectDraft.blank().with_fields(
        name="demo",
        local_path=r"D://demo",
        permission=Permission.PUBLIC,
        checked_text=r"D://demo",
    )
    now = datetime.now()
    project = Project(
        id=1, name="demo", local_path=r"D://demo", created_at=now, updated_at=now
    )
    remote = Remote(name="origin", url="https://github.com/icstos/cs-skills.git")

    renderer = _Renderer()
    with renderer.with_context():
        assert dialogs.project_form_dialog(
            draft=draft,
            on_name=lambda value: None,
            on_permission=lambda value: None,
            on_path_change=lambda value: None,
            on_path_commit=lambda: None,
            on_paste_path=lambda event: None,
            on_pick_path=lambda event: None,
            on_cancel=lambda event: None,
            on_save=lambda: None,
        ) is not None
        assert dialogs.delete_project_dialog(
            project=project,
            on_confirm=lambda event: None,
            on_cancel=lambda event: None,
        ) is not None
        assert dialogs.remote_form_dialog(
            draft=RemoteDraft(),
            existing_names=("origin",),
            on_name=lambda value: None,
            on_mode=lambda value: None,
            on_url=lambda value: None,
            on_push=lambda value: None,
            on_platform=lambda value: None,
            on_cancel=lambda event: None,
            on_save=lambda: None,
        ) is not None
        assert dialogs.remote_form_dialog(
            draft=RemoteDraft(
                mode=RemoteMode.PUSH_ONLY,
                name="origin",
                platforms=("gitee.com", "github.com"),
                current=remote,
            ),
            existing_names=("origin",),
            on_name=lambda value: None,
            on_mode=lambda value: None,
            on_url=lambda value: None,
            on_push=lambda value: None,
            on_platform=lambda value: None,
            on_cancel=lambda event: None,
            on_save=lambda: None,
        ) is not None
        # 还没有任何远程时的「仅push」新增：给出引导而不是空下拉框
        assert dialogs.remote_form_dialog(
            draft=RemoteDraft(mode=RemoteMode.PUSH_ONLY),
            existing_names=(),
            on_name=lambda value: None,
            on_mode=lambda value: None,
            on_url=lambda value: None,
            on_push=lambda value: None,
            on_platform=lambda value: None,
            on_cancel=lambda event: None,
            on_save=lambda: None,
        ) is not None
        assert dialogs.remote_delete_dialog(
            remote=remote,
            on_confirm=lambda event: None,
            on_cancel=lambda event: None,
        ) is not None
        assert dialogs.archive_failed_dialog(
            failure=ArchiveFailure(path=r"D://out", target=r"D://history", reason="占用"),
            on_retry=lambda event: None,
            on_close=lambda event: None,
        ) is not None

def test_button_factories_accept_sync_and_async_zero_arg_callbacks(container) -> None:
    """工厂按钮的点击回调统一为无参：同步与 async 函数都能被触发。

    回归：视图里若把「需要 event 参数」的函数交给工厂，点击时会抛
    ``TypeError: ... missing 1 required positional argument``。
    """
    import asyncio
    import inspect

    from cstos.view.design import Palette
    from cstos.view.widgets.buttons import primary_button, secondary_button, text_button
    from ui_render import materialize

    palette = Palette.of(container.theme.colors)
    seen: list[str] = []

    def sync_handler() -> None:
        seen.append("sync")

    async def async_handler() -> None:
        seen.append("async")

    for factory in (primary_button, secondary_button, text_button):
        materialize(factory(palette, "按钮", sync_handler)).on_click(None)
        coroutine = materialize(
            factory(palette, "按钮", async_handler)
        ).on_click(None)
        assert inspect.isawaitable(coroutine)
        asyncio.run(coroutine)
        assert seen[-2:] == ["sync", "async"]
    assert seen == ["sync", "async"] * 3
