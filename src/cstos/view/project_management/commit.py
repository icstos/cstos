"""提交页签：两栏工作台，左栏选项目，右栏依次是仓库状态、结果、待提交清单与提交区。

没有任何页头 —— 标题、页签与「版本管理」这一层语境由 :mod:`cstos.view.project_management.version` 给出，
这里只交界内内容，避免嵌套出两个标题。左栏顶部是「一键探测」—— 并发探测全部项目的
工作区，每完成一个就更新那一行（有变更显示数量，干净时显示绿色的勾）；右栏面板右上
的「重新探测」只服务于当前选中的仓库。

切换项目会重新探测工作区，因此清单就是按下提交时真正会提交的内容。
"""

from __future__ import annotations

import ui

from cstos.models.project_management.dtos import Change, Project
from cstos.models.project_management.enums import ChangeKind, Tone
from cstos.view.hooks import use_view_model
from cstos.view.project_management import design as T
from cstos.view.project_management import widgets
from cstos.view.project_management.guard import guarded
from cstos.view.project_management.ui_exports import (
    SPACE,
    Alignment,
    Column,
    Container,
    CrossAxisAlignment,
    FontWeight,
    FormRow,
    Icons,
    ListView,
    MainAxisAlignment,
    Padding,
    Row,
    Switch,
    Text,
    TextField,
    TextOverflow,
)
from cstos.view.project_management.view_platform import (
    FletPlatform,
    use_notices,
    use_platform_requests,
)
from cstos.viewmodel.project_management.commit_vm import (
    CommitProbe,
    CommitState,
    CommitViewModel,
)

_PANE_WIDTH = 300
_CHANGE_TONES: dict[ChangeKind, Tone] = {
    ChangeKind.ADDED: Tone.SUCCESS,
    ChangeKind.UNTRACKED: Tone.SUCCESS,
    ChangeKind.DELETED: Tone.DANGER,
    ChangeKind.CONFLICT: Tone.DANGER,
    ChangeKind.MODIFIED: Tone.WARNING,
    ChangeKind.RENAMED: Tone.WARNING,
    ChangeKind.TYPE_CHANGED: Tone.WARNING,
}


@guarded
def CommitView(*, vm: CommitViewModel, platform: FletPlatform) -> ui.Control:
    use_view_model(vm)
    page = ui.context.page
    state = vm.state
    use_notices(page, vm)
    use_platform_requests(platform, vm)

    # 换项目就重新探测：这是"提交前能看到真实待提交内容"的关键。
    # async setup 交给 flet 的 effect 任务：项目再变或卸载时上一条探测会被取消。
    ui.use_effect(vm.load_preview, [state.selected_id])

    if not state.projects:
        return widgets.empty_state(
            Icons.INVENTORY_2_OUTLINED,
            "还没有可提交的项目",
            "请先在「项目一览」添加本地 Git 仓库",
        )

    return Row(
        expand=True,
        spacing=T.GRID_GUTTER,
        vertical_alignment=CrossAxisAlignment.STRETCH,
        controls=[
            Container(width=_PANE_WIDTH, content=_project_pane(state, vm, page)),
            Container(expand=True, content=_commit_pane(state, vm, page)),
        ],
    )


# --------------------------------------------------------------------------- 左栏
def _project_pane(state: CommitState, vm: CommitViewModel, page: ui.Page) -> ui.Control:
    """左栏：选择项目，顶部一键探测，每行标出"有多少待提交文件"。

    未探测过的项目沿用台账缓存值；一键探测 / 选中预览过的项目用实时结论：
    有变更显示数量，工作区干净显示绿色的勾。
    """
    rows: list[ui.Control] = []
    for project in state.projects:
        rows.append(
            widgets.picker_row(
                key=f"commit-project-{project.id}",
                name=project.name,
                meta=project.branch,
                active=project.id == state.selected_id,
                badges=_project_badges(project, state),
                # ``choose`` 是同步的：只改选中项，探测由上面的加载 effect 接续，
                # 一处入口只探测一次。
                on_click=lambda _, target=project: vm.choose(target),
            )
        )
    return widgets.picker_pane(
        title="选择项目",
        count=len(state.projects),
        rows=rows,
        action=_probe_button(state, vm, page),
    )


def _project_badges(project: Project, state: CommitState) -> list[ui.Control]:
    """左栏一行的探测结果角标：探测中 → 加载环；完成后 → 变更数或绿色的勾。"""
    probe = state.probes.get(project.id)
    if probe is not None:
        if probe.probing:
            return [widgets.probe_spinner()]
        return [_probe_badge(probe)]
    # 尚未探测：沿用台账里的缓存值（与 selected 预览的实时读数）
    changed = state.changed_files_of(project)
    if changed:
        return [widgets.pill(f"{changed}", tone=Tone.WARNING, dense=True)]
    return []


def _probe_badge(probe: CommitProbe) -> ui.Control:
    """一个项目的探测结论 → 一枚角标（纯映射）。"""
    if probe.issue:
        return widgets.probe_failed(probe.issue)
    if probe.changed:
        return widgets.pill(
            f"{probe.changed}",
            tone=Tone.WARNING,
            dense=True,
            tooltip=f"{probe.changed} 个待提交文件",
        )
    return widgets.probe_ok("工作区干净，无差异")


def _probe_button(state: CommitState, vm: CommitViewModel, page: ui.Page) -> ui.Control:
    """左栏顶部的「一键探测」：探测中显示进度并禁用，结束后恢复可点。"""
    done, total = state.probe_progress
    return widgets.probe_all_button(
        probing=state.probing_all,
        done=done,
        total=total,
        enabled=state.can_probe_all,
        tooltip=(
            "正在逐个探测项目工作区，完成一个更新一行"
            if state.probing_all
            else "探测全部项目的工作区，逐项更新左侧结果"
        ),
        on_click=lambda _: page.run_task(vm.probe_all),
    )


# --------------------------------------------------------------------------- 右栏
def _commit_pane(state: CommitState, vm: CommitViewModel, page: ui.Page) -> ui.Control:
    selected = state.selected
    if selected is None:
        return widgets.surface(
            expand=True,
            content=widgets.empty_state(
                Icons.TOUCH_APP,
                "请选择左侧的项目",
                "选中后可查看待提交文件并填写提交说明",
            ),
        )

    changes = state.changes
    return Column(
        expand=True,
        spacing=T.GRID_GUTTER,
        controls=[
            _repo_panel(state, selected, vm, page),
            *([_notice_row(state)] if state.result else []),
            widgets.surface(
                expand=True,
                content=Column(
                    expand=True,
                    spacing=T.FIELD_GAP,
                    controls=[
                        Row(
                            spacing=SPACE["2"],
                            vertical_alignment=CrossAxisAlignment.CENTER,
                            controls=[
                                T.text(
                                    "待提交变更",
                                    level=T.TextLevel.TITLE,
                                    weight=FontWeight.W_600,
                                ),
                                widgets.pill(f"{len(changes)} 个文件", dense=True),
                                Container(expand=True),
                                widgets.muted(
                                    " · ".join(item.label for item in state.summaries),
                                    size=11,
                                ),
                            ],
                        ),
                        Container(
                            expand=True,
                            content=ListView(
                                spacing=SPACE["1"],
                                padding=Padding.symmetric(vertical=SPACE["1"]),
                                controls=[_change_row(change) for change in changes]
                                or [
                                    widgets.hint_row(
                                        Icons.CHECK_CIRCLE_OUTLINE,
                                        "工作区干净，没有需要提交的变更",
                                        tone=Tone.SUCCESS,
                                    )
                                ],
                            ),
                        ),
                    ],
                ),
            ),
            _composer(state, vm, page),
        ],
    )


def _notice_row(state: CommitState) -> ui.Control:
    """最近一次提交 / 推送的结果。浮层只活 3 秒，失败原因得在界面上留一份。"""
    result = state.result
    assert result is not None  # 由调用方保证
    icon = (
        Icons.CHECK_CIRCLE_OUTLINE
        if result.tone is Tone.SUCCESS
        else Icons.ERROR_OUTLINE
    )
    return widgets.surface(
        padding=SPACE["3"],
        content=widgets.hint_row(icon, result.detail, tone=result.tone),
    )


def _repo_panel(
    state: CommitState, project: Project, vm: CommitViewModel, page: ui.Page
) -> ui.Control:
    """仓库摘要：身份、路径与分支状态共用共享构件，右端是本页的读数与探测入口。"""
    status = state.preview
    pills: list[ui.Control] = []
    if status and status.ahead:
        pills.append(
            widgets.pill(f"领先 {status.ahead}", tone=Tone.INFO, icon=Icons.UPLOAD, dense=True)
        )
    if status and status.behind:
        pills.append(
            widgets.pill(
                f"落后 {status.behind}", tone=Tone.WARNING, icon=Icons.DOWNLOAD, dense=True
            )
        )

    return widgets.repo_summary(
        project,
        branch=status.branch if status else project.branch,
        upstream=status.upstream if status else "",
        has_remote=state.has_remote,
        pills=pills,
        actions=[
            ui.Loading(size_name="small")
            if state.loading_preview
            else widgets.pill(
                f"{state.change_count} 个变更",
                tone=Tone.WARNING if state.change_count else Tone.SUCCESS,
                dense=True,
            ),
            # 探测读的是这个仓库的工作区，动作因此留在这个面板里，
            # 而不是回到页头去指挥别处的列表
            widgets.outlined(
                "重新探测",
                icon=Icons.REFRESH,
                disabled=state.loading_preview,
                on_click=lambda _: page.run_task(vm.load_preview),
            ),
        ],
        error=state.preview_error or "",
    )


def _composer(state: CommitState, vm: CommitViewModel, page: ui.Page) -> ui.Control:
    """提交区：输入说明 + 推送开关 + 提交按钮，永远贴在页面底部。"""
    return widgets.surface(
        content=Column(
            spacing=T.FIELD_GAP,
            tight=True,
            horizontal_alignment=CrossAxisAlignment.STRETCH,
            controls=[
                # 标签放到上方（vertical）：多行输入左边再切一列标签，
                # 会白白窄掉 100px，而这行字本身就该占满整行。
                FormRow(
                    label="提交说明",
                    vertical=True,
                    # 受控输入：文案的唯一来源是 message 状态，
                    # 因此控件每次渲染重建、不在渲染后回写属性。
                    control=TextField(
                        key="commit-message",
                        hint_text="例如：修复登录跳转异常",
                        value=state.message,
                        multiline=True,
                        min_lines=3,
                        max_lines=8,
                        shift_enter=True,
                        on_change=lambda e: vm.set_message(
                            widgets.event_value(e) or ""
                        ),
                        on_submit=lambda _: page.run_task(vm.submit),
                    ),
                ),
                Row(
                    alignment=MainAxisAlignment.SPACE_BETWEEN,
                    vertical_alignment=CrossAxisAlignment.CENTER,
                    wrap=True,
                    run_spacing=SPACE["2"],
                    controls=[
                        Row(
                            spacing=SPACE["2"],
                            tight=True,
                            vertical_alignment=CrossAxisAlignment.CENTER,
                            controls=[
                                Switch(
                                    label="推送到所有远程",
                                    value=state.will_push,
                                    on_toggle=vm.toggle_push,
                                    disabled=state.committing or not state.has_remote,
                                ).ui(),
                            ],
                        ),
                        Row(
                            spacing=SPACE["2"],
                            tight=True,
                            vertical_alignment=CrossAxisAlignment.CENTER,
                            controls=[
                                # shift_enter=True：Enter 提交、Shift+Enter 换行。
                                # 多行输入框不会触发 on_submit，必须靠它。
                                widgets.muted("Enter 提交 · Shift+Enter 换行", size=11),
                                widgets.filled(
                                    "提交中…"
                                    if state.committing
                                    else "提交并推送"
                                    if state.will_push
                                    else "仅提交",
                                    icon=Icons.UPLOAD,
                                    disabled=not state.can_submit,
                                    on_click=lambda _: page.run_task(vm.submit),
                                ),
                            ],
                        ),
                    ],
                ),
                *(
                    [
                        widgets.hint_row(
                            Icons.CLOUD_OFF,
                            "该仓库没有配置任何远程仓库，提交后无处可推。"
                            "可在仓库目录执行 git remote add origin <地址>，"
                            "再点右上角「重新探测」。",
                            tone=Tone.WARNING,
                        )
                    ]
                    if not state.has_remote
                    else []
                ),
            ],
        )
    )


def _change_row(change: Change) -> ui.Control:
    """一条变更：类型角标 + 路径 + 类型文字，悬停时淡淡的底色提示可读区域。"""
    style = T.tone_style(_CHANGE_TONES.get(change.kind, Tone.NEUTRAL))
    return Container(
        padding=Padding.symmetric(horizontal=SPACE["2"], vertical=SPACE["1"]),
        border_radius=T.RADIUS_SM,
        content=Row(
            spacing=T.FIELD_GAP,
            vertical_alignment=CrossAxisAlignment.CENTER,
            controls=[
                Container(
                    width=20,
                    height=20,
                    border_radius=T.RADIUS_XS,
                    bgcolor=style.container,
                    alignment=Alignment.CENTER,
                    content=T.text(
                        change.kind.badge,
                        level=T.TextLevel.CAPTION,
                        weight=FontWeight.W_700,
                        color=style.on_container,
                    ),
                ),
                Text(
                    change.path,
                    size=12,
                    expand=True,
                    max_lines=1,
                    overflow=TextOverflow.ELLIPSIS,
                    tooltip=change.path,
                ),
                widgets.muted(change.kind.label, size=11),
            ],
        ),
    )
