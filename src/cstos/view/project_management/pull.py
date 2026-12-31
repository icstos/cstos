"""拉取页签：先看清远程有没有比本地更新的提交，再把选中的远程拉进本地分支。

右栏自上而下四段，顺序就是操作的顺序：仓库摘要（重新探测当前项目）→ 远程清单（增删改）→
提交对照（本地 ⟷ 远程，逐行对齐）→ 拉取按钮。远程清单把 ``git remote -v`` 的每一行
完整画出来：每个远程一块，FETCH 与 PUSH 分行标注、地址不截断。四段都用页面已有的构件拼，不新造
视觉语言；左栏顶部是「一键探测」—— 对全部项目并发抓取对照，每完成一个就更新那一行
（有更新显示「远程 +N」，无差异显示绿色的勾）；拉取只有底部一条入口。

窗口矮的时候三张卡片放不下，所以只有下方那条拉取栏是钉住的，上面三段整体滚动 ——
宁可让用户滚一下，也不把对照压成一条缝、更不让主操作滑出视野。

网络只在"这一栏真的被打开"时才发生：页签内容常驻挂载，``active`` 由版本管理页
按当前子页签传入，切到「统计」不该付一次抓取的开销。
"""

from __future__ import annotations

from typing import NamedTuple

import ui

from cstos.models.project_management.dtos import (
    Commit,
    Project,
    Remote,
    RemoteComparison,
)
from cstos.models.project_management.enums import CommitSide, Tone
from cstos.view.hooks import use_view_model
from cstos.view.project_management import design as T
from cstos.view.project_management import widgets
from cstos.view.project_management.dialogs import (
    remote_delete_dialog,
    remote_form_dialog,
)
from cstos.view.project_management.guard import guarded
from cstos.view.project_management.ui_exports import (
    SPACE,
    Column,
    Container,
    CrossAxisAlignment,
    FontWeight,
    Icon,
    Icons,
    Padding,
    Row,
    ScrollMode,
    Tag,
    Text,
    TextOverflow,
)
from cstos.view.project_management.view_platform import use_notices
from cstos.viewmodel.project_management.formatting import format_relative
from cstos.viewmodel.project_management.pull_vm import (
    PullProbe,
    PullState,
    PullViewModel,
)

#: 与提交页左栏同宽：两栏页签来回切时左栏不该跳一下。
_PANE_WIDTH = 300
#: 提交行高固定：左右两栏靠它逐行对齐，"对应着看"才成立。
_COMMIT_ROW_HEIGHT = 40
#: 只给差异提交上色：共有提交再标一遍，整张表会花掉。
_SIDE_TONES: dict[CommitSide, Tone] = {
    CommitSide.LOCAL: Tone.INFO,
    CommitSide.REMOTE: Tone.WARNING,
}


@guarded
def PullView(*, vm: PullViewModel, active: bool) -> ui.Control:
    use_view_model(vm)
    page = ui.context.page
    state = vm.state
    use_notices(page, vm)

    # 依赖只放"用户能改的选择"：切项目、换远程。探测结果不回写这两项，
    # 因此不会出现"改一次状态就再抓一次"的回环。async setup 交给 flet 的 effect
    # 任务：切走页签时（``active`` 变假）在途抓取会被取消，不白跑网络。
    async def load_if_active() -> None:
        if active:
            await vm.load()

    ui.use_effect(
        load_if_active,
        [active, state.selected_id, state.selected_remote],
    )

    ui.use_dialog(
        remote_form_dialog(
            draft=state.draft,
            existing_names=tuple(remote.name for remote in state.remotes),
            on_name=vm.change_remote_name,
            on_mode=vm.change_remote_mode,
            on_url=vm.change_remote_url,
            on_push=vm.change_remote_push_text,
            on_platform=vm.toggle_remote_platform,
            on_cancel=vm.close_form,
            on_save=lambda: page.run_task(vm.save_remote),
        )
        if state.draft is not None
        else None
    )
    ui.use_dialog(
        remote_delete_dialog(
            remote=state.pending_delete,
            on_confirm=lambda _: page.run_task(vm.confirm_delete),
            on_cancel=lambda _: vm.cancel_delete(),
        )
        if state.pending_delete is not None
        else None
    )

    if not state.projects:
        return widgets.empty_state(
            Icons.CLOUD_DOWNLOAD_OUTLINED,
            "还没有可拉取的项目",
            "请先在「项目一览」添加本地 Git 仓库",
        )

    return Row(
        expand=True,
        spacing=T.GRID_GUTTER,
        vertical_alignment=CrossAxisAlignment.STRETCH,
        controls=[
            Container(width=_PANE_WIDTH, content=_project_pane(state, vm, page)),
            Container(expand=True, content=_pull_pane(state, vm, page)),
        ],
    )


# --------------------------------------------------------------------------- 左栏
def _project_pane(state: PullState, vm: PullViewModel, page: ui.Page) -> ui.Control:
    """左栏：选择项目，顶部一键探测，每行标出"远程有没有比本地更新"。

    未探测过的项目沿用台账缓存值；一键探测 / 选中探测过的项目用实时结论：
    有更新显示「远程 +N」，本地领先显示「本地 +N」，完全一致显示绿色的勾。
    """
    rows: list[ui.Control] = []
    for project in state.projects:
        rows.append(
            widgets.picker_row(
                key=f"pull-project-{project.id}",
                name=project.name,
                meta=project.branch,
                active=project.id == state.selected_id,
                badges=_project_badges(project, state),
                # ``choose`` 是同步的：它只改选中项，真正的探测由上面的加载 effect 接续，
                # 一处入口只抓一次。交给 ``run_task`` 会因为不是协程而直接报 TypeError。
                on_click=lambda _, target=project: vm.choose(target),
            )
        )
    return widgets.picker_pane(
        title="选择项目",
        count=len(state.projects),
        rows=rows,
        action=_probe_button(state, vm, page),
    )


def _project_badges(project: Project, state: PullState) -> list[ui.Control]:
    """左栏一行的探测结果角标：探测中 → 加载环；完成后 → 差异标签或绿色的勾。"""
    probe = state.probes.get(project.id)
    if probe is not None:
        if probe.probing:
            return [widgets.probe_spinner()]
        return [_probe_badge(probe)]
    # 尚未探测：沿用台账缓存的「远程领先」读数
    behind = state.behind_of(project)
    if behind:
        return [
            widgets.pill(
                f"远程 +{behind}",
                tone=Tone.WARNING,
                icon=Icons.DOWNLOAD,
                dense=True,
            )
        ]
    return []


def _probe_badge(probe: PullProbe) -> ui.Control:
    """一个项目的探测结论 → 一枚角标（纯映射，可从视图模型结论独立推导）。"""
    if probe.issue:
        return widgets.probe_failed(probe.issue)
    if not probe.has_remote:
        return widgets.pill(
            "无远程",
            tone=Tone.NEUTRAL,
            icon=Icons.CLOUD_OFF,
            dense=True,
            tooltip="这个仓库还没有配置远程仓库，无法对照",
        )
    if not probe.remote_exists:
        return widgets.pill(
            "远程无分支",
            tone=Tone.NEUTRAL,
            dense=True,
            tooltip="远程没有与本地同名的分支，没有可拉取的内容",
        )
    if probe.behind:
        detail = f"远程领先 {probe.behind} 条"
        if probe.ahead:
            detail += f"，本地领先 {probe.ahead} 条（已分叉）"
        return widgets.pill(
            f"远程 +{probe.behind}",
            tone=Tone.WARNING,
            icon=Icons.DOWNLOAD,
            dense=True,
            tooltip=detail,
        )
    if probe.ahead:
        return widgets.pill(
            f"本地 +{probe.ahead}",
            tone=Tone.INFO,
            icon=Icons.UPLOAD,
            dense=True,
            tooltip="本地领先远程，无需拉取",
        )
    return widgets.probe_ok("与远程一致，无差异")


def _probe_button(state: PullState, vm: PullViewModel, page: ui.Page) -> ui.Control:
    """左栏顶部的「一键探测」：探测中显示进度并禁用，结束后恢复可点。"""
    done, total = state.probe_progress
    return widgets.probe_all_button(
        probing=state.probing_all,
        done=done,
        total=total,
        enabled=state.can_probe_all,
        tooltip=(
            "正在逐个抓取并对照远程，完成一个更新一行"
            if state.probing_all
            else "抓取并对照全部项目的远程分支，逐项更新左侧结果"
        ),
        on_click=lambda _: page.run_task(vm.probe_all),
    )


# --------------------------------------------------------------------------- 右栏
def _pull_pane(state: PullState, vm: PullViewModel, page: ui.Page) -> ui.Control:
    project = state.selected
    if project is None:
        return widgets.surface(
            expand=True,
            content=widgets.empty_state(
                Icons.TOUCH_APP,
                "请选择左侧的项目",
                "选中后会自动抓取远程，并列出两边最近的提交",
            ),
        )

    return Column(
        expand=True,
        spacing=T.GRID_GUTTER,
        controls=[
            Column(
                expand=True,
                scroll=ScrollMode.AUTO,
                spacing=T.GRID_GUTTER,
                controls=[
                    _repo_panel(state, project, vm, page),
                    _remotes_card(state, vm),
                    _compare_card(state, vm),
                ],
            ),
            _pull_bar(state, vm, page),
        ],
    )


def _repo_panel(state: PullState, project: Project, vm: PullViewModel, page: ui.Page) -> ui.Control:
    """仓库摘要：与提交页共用一张脸，右端是"远程领先几条"与探测入口。"""
    pills: list[ui.Control] = []
    if state.ahead:
        pills.append(
            widgets.pill(f"领先 {state.ahead}", tone=Tone.INFO, icon=Icons.UPLOAD, dense=True)
        )

    return widgets.repo_summary(
        project,
        branch=state.branch,
        upstream=state.status.upstream,
        has_remote=state.has_remote,
        pills=pills,
        actions=[
            ui.Loading(size_name="small")
            if state.loading
            else widgets.pill(
                f"远程领先 {state.behind}" if state.behind else "已是最新",
                tone=Tone.WARNING if state.behind else Tone.SUCCESS,
                dense=True,
            ),
            widgets.outlined(
                "重新探测",
                icon=Icons.REFRESH,
                disabled=state.busy,
                tooltip="抓取远程（git fetch）并与本地对照",
                on_click=lambda _: page.run_task(vm.load),
            ),
        ],
        error=state.error or "",
    )


def _remotes_card(state: PullState, vm: PullViewModel) -> ui.Control:
    """远程清单：完整显示 ``git remote -v`` 的每一行，并按远程分组维护。

    每个远程一块：头部是名字、状态角标与增删改入口；下面逐行列出它的全部
    FETCH / PUSH 地址（不截断、不套内层滚动条，远程再多也交给外栏整体滚动）。
    """
    remotes = state.remotes
    tracked = state.status.upstream.partition("/")[0]
    blocks = [_remote_block(remote, tracked=remote.name == tracked, vm=vm) for remote in remotes]

    return widgets.surface(
        padding=SPACE["3"],
        content=Column(
            spacing=SPACE["2"],
            tight=True,
            controls=[
                Row(
                    spacing=SPACE["2"],
                    vertical_alignment=CrossAxisAlignment.CENTER,
                    controls=[
                        T.text("远程仓库", level=T.TextLevel.TITLE, weight=FontWeight.W_600),
                        widgets.pill(f"{len(remotes)} 个", dense=True),
                        Container(expand=True),
                        widgets.muted("完整对应 git remote -v", size=11),
                        widgets.outlined(
                            "添加远程", icon=Icons.ADD, on_click=lambda _: vm.start_add()
                        ),
                    ],
                ),
                *(
                    [Column(spacing=SPACE["2"], tight=True, controls=blocks)]
                    if blocks
                    else [
                        widgets.hint_row(
                            Icons.CLOUD_OFF,
                            "还没有配置远程仓库：添加一个之后才能抓取、对照与拉取",
                            tone=Tone.WARNING,
                        )
                    ]
                ),
            ],
        ),
    )


def _remote_block(remote: Remote, *, tracked: bool, vm: PullViewModel) -> ui.Control:
    """一个远程的完整配置：名字、状态角标、增删改，以及 ``git remote -v`` 的全部地址行。

    ``tracked`` 是当前分支的上游所用的那个远程；推送地址单独配置与否，直接看下面
    的 PUSH 行即可，头部不再重复标注。
    """
    endpoints: list[ui.Control] = [
        *(widgets.remote_endpoint(url, pushing=False) for url in remote.all_fetch_urls),
        *(widgets.remote_endpoint(url, pushing=True) for url in remote.all_push_urls),
    ]
    return widgets.flat_panel(
        Column(
            spacing=SPACE["2"],
            tight=True,
            controls=[
                Row(
                    spacing=T.INLINE_GAP,
                    vertical_alignment=CrossAxisAlignment.CENTER,
                    controls=[
                        Icon(
                            Icons.CLOUD_OUTLINED,
                            size=T.ICON_SM,
                            color=T.tone_style(Tone.PRIMARY if tracked else Tone.NEUTRAL).accent,
                        ),
                        T.text(
                            remote.name,
                            level=T.TextLevel.BODY,
                            weight=FontWeight.W_600,
                            max_lines=1,
                            overflow=TextOverflow.ELLIPSIS,
                        ),
                        *(
                            [widgets.pill("当前上游", tone=Tone.INFO, dense=True)]
                            if tracked
                            else []
                        ),
                        Container(expand=True),
                        widgets.icon_action(
                            Icons.EDIT_OUTLINED, "编辑远程", lambda _: vm.start_edit(remote)
                        ),
                        widgets.icon_action(
                            Icons.DELETE_OUTLINE,
                            "删除远程",
                            lambda _: vm.ask_delete(remote),
                            tone=Tone.DANGER,
                        ),
                    ],
                ),
                Column(
                    spacing=SPACE["1"],
                    tight=True,
                    controls=endpoints
                    or [widgets.muted("这个远程没有可显示的地址", size=11)],
                ),
            ],
        ),
        padding=SPACE["3"],
    )


def _compare_card(state: PullState, vm: PullViewModel) -> ui.Control:
    """提交对照：左本地、右远程，两边同样的行高逐行对齐。"""
    comparison = state.comparison
    if comparison is None:
        if state.loading:
            return widgets.surface(content=widgets.busy_block("正在抓取并对照远程提交…"))
        # 没有远程时给一行说明就够：一大块空态会把真正该做的事（先配远程）盖住
        if not state.remotes:
            return widgets.surface(
                content=widgets.hint_row(
                    Icons.INFO_OUTLINE,
                    "配置远程之后，这里会左右并排列出远端与本地最近的提交",
                    tone=Tone.NEUTRAL,
                )
            )
        return widgets.surface(
            content=widgets.empty_state(
                Icons.COMPARE_ARROWS,
                "还没有对照数据",
                "选中左侧项目，或点「重新探测」再试一次",
            )
        )
    if comparison.error:
        return widgets.surface(
            content=widgets.hint_row(Icons.ERROR_OUTLINE, comparison.error, tone=Tone.WARNING)
        )

    rows = _compare_rows(comparison)

    return widgets.surface(
        content=Column(
            spacing=T.FIELD_GAP,
            tight=True,
            controls=[
                Row(
                    spacing=SPACE["2"],
                    vertical_alignment=CrossAxisAlignment.CENTER,
                    controls=[
                        T.text("提交对照", level=T.TextLevel.TITLE, weight=FontWeight.W_600),
                        *_summary_pills(comparison),
                        Container(expand=True),
                        widgets.muted("两侧按时间对齐，只标注差异提交", size=11),
                    ],
                ),
                Row(
                    spacing=T.GRID_GUTTER,
                    vertical_alignment=CrossAxisAlignment.START,
                    controls=[
                        Container(expand=True, content=_local_column(comparison, rows)),
                        widgets.divider(vertical=True),
                        Container(
                            expand=True,
                            content=_remote_column(state, vm, comparison, rows),
                        ),
                    ],
                ),
            ],
        )
    )


def _summary_pills(comparison: RemoteComparison) -> list[ui.Control]:
    """一句话说清两边差多少：完全一致 / 远程领先 / 本地领先 / 远程没有这个分支。"""
    if comparison.in_sync:
        return [widgets.pill("完全一致", tone=Tone.SUCCESS, icon=Icons.CHECK_CIRCLE, dense=True)]
    pills: list[ui.Control] = []
    if comparison.behind:
        pills.append(
            widgets.pill(
                f"远程领先 {comparison.behind}",
                tone=Tone.WARNING,
                icon=Icons.DOWNLOAD,
                dense=True,
            )
        )
    if comparison.ahead:
        pills.append(
            widgets.pill(
                f"本地领先 {comparison.ahead}", tone=Tone.INFO, icon=Icons.UPLOAD, dense=True
            )
        )
    if not pills:
        pills.append(widgets.pill("远程无此分支", tone=Tone.NEUTRAL, dense=True))
    return pills


class _CompareRow(NamedTuple):
    """对照表的一行：左右两边各自可能有、也可能没有（缺的一侧留空占行）。"""

    left: Commit | None
    right: Commit | None


def _compare_rows(comparison: RemoteComparison) -> list[_CompareRow]:
    """把两侧的提交按时间合并成一张表，同一条提交落在同一行。

    这是"左右对应"的关键：两条列表各排各的，共有提交会因为一侧多出的提交而错位，
    看着像两份不相干的记录。合并后，共有提交在左右两栏处于同一行，只有差异提交
    才占半行（对面留空）。
    """
    if not comparison.remote_exists:
        return [_CompareRow(commit, None) for commit in comparison.local_commits]

    local = {commit.commit_hash: commit for commit in comparison.local_commits}
    remote = {commit.commit_hash: commit for commit in comparison.remote_commits}
    ordered = sorted(
        {**local, **remote}.values(),
        key=lambda commit: (commit.committed_at, commit.commit_hash),
        reverse=True,
    )
    return [
        _CompareRow(local.get(commit.commit_hash), remote.get(commit.commit_hash))
        for commit in ordered
    ]


def _local_column(comparison: RemoteComparison, rows: list[_CompareRow]) -> ui.Control:
    return Column(
        spacing=SPACE["2"],
        tight=True,
        controls=[
            Row(
                spacing=SPACE["2"],
                vertical_alignment=CrossAxisAlignment.CENTER,
                controls=[
                    widgets.muted("本地", size=11),
                    Tag(
                        comparison.branch or "—",
                        role="primary",
                        icon=Icons.ALT_ROUTE,
                        dense=True,
                    ),
                    Container(expand=True),
                    widgets.muted(f"{len(comparison.local_commits)} 条", size=11),
                ],
            ),
            *[_local_cell(row, comparison) for row in rows],
        ],
    )


def _remote_column(
    state: PullState, vm: PullViewModel, comparison: RemoteComparison, rows: list[_CompareRow]
) -> ui.Control:
    if not comparison.remote_exists:
        return Column(
            spacing=SPACE["2"],
            tight=True,
            controls=[
                _remote_header(state, vm),
                widgets.empty_state(
                    Icons.CLOUD_OFF,
                    f"{comparison.remote} 上没有 {comparison.branch} 分支",
                    "换一个远程对照，或先在该远程建好同名分支",
                ),
            ],
        )
    return Column(
        spacing=SPACE["2"],
        tight=True,
        controls=[
            _remote_header(state, vm, f"{len(comparison.remote_commits)} 条"),
            *[_remote_cell(row, comparison) for row in rows],
        ],
    )


def _remote_header(state: PullState, vm: PullViewModel, note: str = "") -> ui.Control:
    """远程侧的标题行：选哪个远程在这里选，整个对照与拉取都跟着它走。"""
    if not state.remotes:
        return Row(
            spacing=SPACE["2"],
            vertical_alignment=CrossAxisAlignment.CENTER,
            controls=[widgets.muted("远程", size=11), widgets.muted("未配置远程仓库", size=11)],
        )
    return Row(
        spacing=SPACE["2"],
        vertical_alignment=CrossAxisAlignment.CENTER,
        controls=[
            widgets.muted("远程", size=11),
            ui.SelectBox(
                value=state.remote_name,
                options=[
                    ui.SelectOption(key=remote.name, text=remote.name)
                    for remote in state.remotes
                ],
                editable=False,
                width=150,
                on_change=lambda e: vm.select_remote(widgets.event_value(e) or ""),
            ).ui(),
            Container(expand=True),
            *([widgets.muted(note, size=11)] if note else []),
        ],
    )


def _local_cell(row: _CompareRow, comparison: RemoteComparison) -> ui.Control:
    return _commit_row(row.left, comparison) if row.left else _spacer()


def _remote_cell(row: _CompareRow, comparison: RemoteComparison) -> ui.Control:
    return _commit_row(row.right, comparison) if row.right else _spacer()


def _spacer() -> Container:
    """对面没有这条提交：留一个与提交行等高的空位，两栏才不会各自上下错动。"""
    return Container(height=_COMMIT_ROW_HEIGHT)


def _commit_row(commit: Commit, comparison: RemoteComparison) -> ui.Control:
    side = comparison.side_of(commit.commit_hash)
    return Container(
        height=_COMMIT_ROW_HEIGHT,
        padding=Padding.symmetric(horizontal=SPACE["2"]),
        border_radius=T.RADIUS_SM,
        content=Row(
            spacing=T.FIELD_GAP,
            vertical_alignment=CrossAxisAlignment.CENTER,
            controls=[
                T.text(
                    commit.short_hash,
                    level=T.TextLevel.CAPTION,
                    color=T.MUTED_TEXT,
                    width=62,
                ),
                Text(
                    commit.message,
                    size=12,
                    expand=True,
                    max_lines=1,
                    overflow=TextOverflow.ELLIPSIS,
                    tooltip=commit.message,
                ),
                *(
                    [widgets.pill(side.label, tone=_SIDE_TONES[side], dense=True)]
                    if side in _SIDE_TONES
                    else []
                ),
                widgets.muted(format_relative(commit.committed_at), size=11),
            ],
        ),
    )


def _pull_bar(state: PullState, vm: PullViewModel, page: ui.Page) -> ui.Control:
    """底部：一行"现在为什么能拉 / 不能拉" + 唯一的拉取入口。钉在右栏底部。"""
    text, tone = _pull_hint(state)
    return widgets.surface(
        content=Row(
            spacing=T.GRID_GUTTER,
            vertical_alignment=CrossAxisAlignment.CENTER,
            controls=[
                Container(
                    expand=True,
                    content=widgets.hint_row(T.tone_style(tone).icon, text, tone=tone),
                ),
                widgets.filled(
                    _pull_label(state),
                    icon=Icons.DOWNLOAD,
                    disabled=not state.can_pull,
                    tooltip=f"把 {state.remote_ref} 合并进本地 {state.branch}"
                    if state.remote_ref
                    else "把远程分支合并进本地同名分支",
                    on_click=lambda _: page.run_task(vm.pull),
                ),
            ],
        )
    )


def _pull_label(state: PullState) -> str:
    if state.pulling:
        return "拉取中…"
    if state.can_pull:
        return f"拉取 {state.remote_ref}"
    return "已是最新" if state.comparison and state.comparison.in_sync else "拉取"


def _pull_hint(state: PullState) -> tuple[str, Tone]:
    """底部提示：说清"这一步现在能不能做、为什么"。纯函数，可脱离界面断言。"""
    if state.pulling:
        return ("正在把远程提交合并进本地，请稍候…", Tone.INFO)
    # 刚拉完的那条结论排在最前：浮层只活 3 秒，失败原因得在界面上留一份
    if state.result is not None:
        return (state.result.detail, state.result.tone)
    if not state.remotes:
        return ("这个仓库还没有配置远程仓库，先在「远程仓库」里添加一个", Tone.WARNING)
    if state.error:
        return (state.error, Tone.DANGER)
    if state.warning:
        return (state.warning, Tone.WARNING)

    comparison = state.comparison
    if comparison is None:
        return ("选择项目后会自动抓取远程，并对照两边最新的提交", Tone.NEUTRAL)
    if comparison.error:
        return (comparison.error, Tone.WARNING)
    if not comparison.remote_exists:
        return (
            f"{comparison.remote} 上没有 {comparison.branch} 分支，没有可拉取的内容",
            Tone.WARNING,
        )
    # 先回答"要不要拉"：已经一致时，工作区脏不脏都不影响结论，
    # 把未提交改动摆在前头会让人以为拉不动是因为它。
    if not comparison.behind and not comparison.diverged:
        return (f"本地与 {comparison.remote_ref} 已经一致，无需拉取", Tone.SUCCESS)
    if state.status.changes:
        return (
            f"工作区还有 {len(state.status.changes)} 个未提交的改动，拉取可能被 git 拒绝",
            Tone.WARNING,
        )
    if comparison.diverged:
        return (
            f"本地与远程各有新提交（本地 {comparison.ahead} / 远程 {comparison.behind}），"
            "拉取会生成一次合并提交",
            Tone.WARNING,
        )
    return (
        f"远程有 {comparison.behind} 条新提交，将合并进本地 {comparison.branch}",
        Tone.INFO,
    )
