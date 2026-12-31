"""「一键探测」契约：并发逐项探测、逐行结果、绿色的勾与视图角标。

覆盖三层且都不需要真仓库 / Flet 会话：

* 纯折算函数：``pull_probe_of`` / ``commit_probe_of`` 把探测快照折成左栏结论，
  ``probe_summary`` 给出完成后的摘要文案与语气；
* 视图模型：``probe_all`` 每完成一个项目就更新状态并通知界面，单项失败不拖垮其余，
  并发不超过上限，选中的项目同步刷新右栏详情；
* 视图构件：左侧列表顶部的「一键探测」按钮（进度 / 禁用）与逐行角标（加载环 /
  差异标签 / 绿色的勾 / 探测失败）。
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import datetime

from ui import ft
from ui_render import materialize

from cstos.models.project_management.dtos import (
    Change,
    GitStatus,
    Project,
    PullSnapshot,
    Remote,
    RemoteComparison,
)
from cstos.models.project_management.enums import Tone
from cstos.view.project_management import widgets
from cstos.view.project_management.commit import _probe_badge as commit_badge
from cstos.view.project_management.commit import _project_badges as commit_badges
from cstos.view.project_management.design import tone_style
from cstos.view.project_management.pull import _probe_badge as pull_badge
from cstos.view.project_management.pull import _project_badges as pull_badges
from cstos.viewmodel.project_management.commit_vm import (
    CommitProbe,
    CommitState,
    CommitViewModel,
    commit_probe_of,
)
from cstos.viewmodel.project_management.commit_vm import (
    probe_summary as commit_summary,
)
from cstos.viewmodel.project_management.pull_vm import (
    PullProbe,
    PullState,
    PullViewModel,
    pull_probe_of,
)
from cstos.viewmodel.project_management.pull_vm import (
    probe_summary as pull_summary,
)


def make_project(project_id: int, **overrides: object) -> Project:
    now = datetime(2026, 12, 30, 10, 0)
    base: dict[str, object] = {
        "id": project_id,
        "name": f"demo-{project_id}",
        "local_path": f"/tmp/demo-{project_id}",
        "created_at": now,
        "updated_at": now,
        "branch": "main",
        "has_remote": True,
    }
    base.update(overrides)
    return Project(**base)  # type: ignore[arg-type]


def snapshot(
    *,
    behind: int = 0,
    ahead: int = 0,
    remote_exists: bool = True,
    has_remote: bool = True,
    warning: str = "",
    status_error: str = "",
    comparison_error: str = "",
) -> PullSnapshot:
    status = GitStatus(branch="main", upstream="origin/main", error=status_error)
    if not has_remote:
        return PullSnapshot(status=status)
    remotes = (Remote(name="origin", url="https://example.com/a.git"),)
    comparison = RemoteComparison(
        branch="main",
        remote="origin",
        remote_ref="origin/main",
        remote_exists=remote_exists,
        ahead=ahead,
        behind=behind,
        error=comparison_error,
    )
    return PullSnapshot(
        status=status,
        remotes=remotes,
        remote="origin",
        comparison=comparison,
        warning=warning,
    )


async def wait_until(predicate: Callable[[], bool], *, timeout: float = 2.0) -> None:
    """等待异步任务把条件变为真（轮询事件循环，避免依赖内部调度顺序）。"""
    deadline = asyncio.get_running_loop().time() + timeout
    while not predicate():
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError("等待条件超时")
        await asyncio.sleep(0.005)


# --------------------------------------------------------------------------- 纯函数：拉取
def test_pull_probe_of_distinguishes_synced_and_differences() -> None:
    assert pull_probe_of(snapshot()).synced is True

    behind = pull_probe_of(snapshot(behind=3))
    assert (behind.behind, behind.ahead, behind.synced) == (3, 0, False)

    ahead = pull_probe_of(snapshot(ahead=2))
    assert (ahead.behind, ahead.ahead, ahead.synced) == (0, 2, False)

    diverged = pull_probe_of(snapshot(ahead=1, behind=2))
    assert (diverged.behind, diverged.ahead) == (2, 1)

    no_remote = pull_probe_of(snapshot(has_remote=False))
    assert no_remote.has_remote is False and no_remote.synced is False

    missing = pull_probe_of(snapshot(remote_exists=False))
    assert missing.remote_exists is False and missing.synced is False


def test_pull_probe_of_never_marks_failures_as_synced() -> None:
    """抓取失败 / 状态读取失败 / 对照出错都不能给绿色的勾。"""
    warning = pull_probe_of(snapshot(warning="无法连接远程 origin：timeout"))
    assert warning.issue == "无法连接远程 origin：timeout" and warning.synced is False

    status_error = pull_probe_of(snapshot(status_error="fatal: not a git repository"))
    assert status_error.issue == "fatal: not a git repository"

    comparison_error = pull_probe_of(snapshot(comparison_error="当前处于游离 HEAD"))
    assert comparison_error.issue == "当前处于游离 HEAD"


def test_pull_probe_summary_counts_and_tone() -> None:
    probes = {
        1: PullProbe(behind=2),
        2: PullProbe(),
        3: PullProbe(ahead=1),
        4: PullProbe(has_remote=False),
        5: PullProbe(issue="抓取失败"),
        6: PullProbe(probing=True),
    }
    text, tone = pull_summary(probes)
    assert (
        text
        == "探测完成：1 个有远程更新，1 个无差异，1 个本地领先，1 个无法对照，1 个失败"
    )
    assert tone is Tone.WARNING

    ok_text, ok_tone = pull_summary({1: PullProbe(), 2: PullProbe(behind=1)})
    assert ok_text == "探测完成：1 个有远程更新，1 个无差异"
    assert ok_tone is Tone.SUCCESS


# --------------------------------------------------------------------------- 纯函数：提交
def test_commit_probe_of_reads_change_count_or_issue() -> None:
    dirty = commit_probe_of(
        GitStatus(changes=(Change("M ", "a.py"), Change("??", "b.py")))
    )
    assert dirty.changed == 2 and dirty.clean is False and dirty.issue == ""

    clean = commit_probe_of(GitStatus(branch="main"))
    assert clean.changed == 0 and clean.clean is True

    broken = commit_probe_of(GitStatus(error="fatal: bad object"))
    assert broken.issue == "fatal: bad object" and broken.clean is False


def test_commit_probe_summary_counts_and_tone() -> None:
    text, tone = commit_summary(
        {1: CommitProbe(changed=3), 2: CommitProbe(), 3: CommitProbe(issue="权限不足")}
    )
    assert text == "探测完成：1 个有变更，1 个无差异，1 个失败"
    assert tone is Tone.WARNING

    ok_text, ok_tone = commit_summary({1: CommitProbe(), 2: CommitProbe()})
    assert ok_text == "探测完成：0 个有变更，2 个无差异"
    assert ok_tone is Tone.SUCCESS


# --------------------------------------------------------------------------- 拉取 VM
class GatedPullService:
    """按项目放行的假拉取服务：用于验证"每完成一个就更新一行"。"""

    def __init__(
        self,
        results: dict[int, PullSnapshot | Exception],
        *,
        gates: dict[int, asyncio.Event] | None = None,
    ) -> None:
        self.results = results
        self.gates = gates or {}
        self.started: list[int] = []
        self.calls: list[tuple[int, str]] = []
        self.active = 0
        self.max_active = 0

    async def inspect(self, project_id: int, *, remote: str = "") -> PullSnapshot:
        self.calls.append((project_id, remote))
        self.started.append(project_id)
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        try:
            gate = self.gates.get(project_id)
            if gate is not None:
                await gate.wait()
            outcome = self.results[project_id]
            if isinstance(outcome, Exception):
                raise outcome
            return outcome
        finally:
            self.active -= 1

    async def pull(self, project_id: int, *, remote: str, branch: str) -> object:
        raise AssertionError("本测试不应触发拉取")


def test_pull_probe_all_updates_each_row_as_it_finishes() -> None:
    async def scenario() -> None:
        gates = {1: asyncio.Event(), 2: asyncio.Event(), 3: asyncio.Event()}
        service = GatedPullService(
            {
                1: snapshot(behind=2, ahead=1),
                2: snapshot(),
                3: ValueError("仓库不存在或已被删除"),
            },
            gates=gates,
        )
        vm = PullViewModel(service, probe_concurrency=3)  # type: ignore[arg-type]
        vm.sync(projects=(make_project(1), make_project(2), make_project(3)))
        seen: list[dict[int, PullProbe]] = []
        vm.subscribe(lambda: seen.append(dict(vm.state.probes)))

        task = asyncio.create_task(vm.probe_all())
        await wait_until(lambda: len(service.started) == 3)

        assert vm.state.probing_all is True
        assert vm.state.can_probe_all is False
        assert vm.state.probe_progress == (0, 3)
        assert all(probe.probing for probe in vm.state.probes.values())

        gates[2].set()  # 只有 2 号完成：其余仍在探测
        await wait_until(lambda: not vm.state.probes[2].probing)
        assert vm.state.probes[2].synced is True
        assert vm.state.probes[1].probing is True and vm.state.probes[3].probing is True
        assert vm.state.probe_progress == (1, 3)

        gates[1].set()
        await wait_until(lambda: not vm.state.probes[1].probing)
        assert (vm.state.probes[1].behind, vm.state.probes[1].ahead) == (2, 1)
        assert vm.state.probe_progress == (2, 3)

        gates[3].set()
        await task

        assert vm.state.probing_all is False
        assert vm.state.can_probe_all is True
        assert vm.state.probe_progress == (3, 3)
        assert vm.state.probes[3].issue == "仓库不存在或已被删除"
        # 每完成一个都通知过界面：通知序列里能看到逐步完成的过程
        done_counts = [
            sum(1 for probe in item.values() if not probe.probing) for item in seen
        ]
        assert 1 in done_counts and 2 in done_counts and done_counts[-1] == 3
        assert seen[-1][1].behind == 2
        assert vm.notice is not None and "1 个失败" in vm.notice.message
        assert vm.notice.tone is Tone.WARNING

    asyncio.run(scenario())


def test_pull_probe_all_refreshes_selected_panel_from_same_snapshot() -> None:
    """选中项目的探测结果同时刷新右栏（对照 / 远程 / 摘要），两处读数一致。"""

    async def scenario() -> None:
        service = GatedPullService({1: snapshot(), 2: snapshot(behind=3)})
        vm = PullViewModel(service)  # type: ignore[arg-type]
        vm.sync(projects=(make_project(1), make_project(2, behind=5)))
        assert vm.state.selected_id == 2  # 优先落在台账显示"有更新"的项目

        await vm.probe_all()

        assert vm.state.probes[1].synced is True
        assert vm.state.probes[2].behind == 3
        # 右栏跟着 2 号的最新快照走
        assert vm.state.comparison is not None and vm.state.comparison.behind == 3
        assert vm.state.remotes == (
            Remote(name="origin", url="https://example.com/a.git"),
        )
        assert vm.state.warning == "" and vm.state.error is None
        assert vm.state.loading is False
        assert vm.state.can_pull is True
        # 选中项目用所选远程，其余用各自的跟踪远程（空串 = 自动）
        assert dict(service.calls) == {1: "", 2: ""}

    asyncio.run(scenario())


def test_pull_probe_all_uses_selected_remote_only_for_selected() -> None:
    async def scenario() -> None:
        service = GatedPullService({1: snapshot(), 2: snapshot()})
        vm = PullViewModel(service)  # type: ignore[arg-type]
        vm.sync(projects=(make_project(1), make_project(2)))
        vm.select_remote("mirror")
        await vm.probe_all()
        assert dict(service.calls) == {1: "mirror", 2: ""}

    asyncio.run(scenario())


def test_pull_probe_all_respects_concurrency_limit() -> None:
    async def scenario() -> None:
        projects = tuple(make_project(index) for index in range(1, 6))

        class SlowService:
            def __init__(self) -> None:
                self.active = 0
                self.max_active = 0

            async def inspect(
                self, project_id: int, *, remote: str = ""
            ) -> PullSnapshot:
                self.active += 1
                self.max_active = max(self.max_active, self.active)
                try:
                    await asyncio.sleep(0.01)
                    return snapshot()
                finally:
                    self.active -= 1

        service = SlowService()
        vm = PullViewModel(service, probe_concurrency=2)  # type: ignore[arg-type]
        vm.sync(projects=projects)
        await vm.probe_all()

        assert service.max_active == 2
        assert all(probe.synced for probe in vm.state.probes.values())
        assert len(vm.state.probes) == 5

    asyncio.run(scenario())


def test_pull_load_reuses_inflight_batch_probe_and_records_selected_probe() -> None:
    """批量探测进行中切换项目不再重复抓取；结果回来时收起 loading。"""

    async def scenario() -> None:
        gate = asyncio.Event()
        service = GatedPullService({1: snapshot(behind=1)}, gates={1: gate})
        vm = PullViewModel(service)  # type: ignore[arg-type]
        vm.sync(projects=(make_project(1),))

        batch = asyncio.create_task(vm.probe_all())
        await wait_until(lambda: service.started == [1])

        await vm.load()  # 直接返回，不再发起第二次抓取
        assert service.calls == [(1, "")]
        assert vm.state.loading is True

        gate.set()
        await wait_until(lambda: not vm.state.loading)
        await batch
        assert service.calls == [(1, "")]
        assert vm.state.comparison is not None and vm.state.comparison.behind == 1
        assert vm.state.probes[1].behind == 1

    asyncio.run(scenario())


def test_pull_sync_prunes_probes_of_removed_projects() -> None:
    async def scenario() -> None:
        service = GatedPullService({1: snapshot(), 2: snapshot(behind=4)})
        vm = PullViewModel(service)  # type: ignore[arg-type]
        vm.sync(projects=(make_project(1), make_project(2)))
        await vm.probe_all()
        assert set(vm.state.probes) == {1, 2}

        vm.sync(projects=(make_project(1),))
        assert set(vm.state.probes) == {1}

    asyncio.run(scenario())


def test_pull_behind_of_prefers_fresh_probe_over_ledger_cache() -> None:
    probes = {
        1: PullProbe(behind=4),
        2: PullProbe(probing=True),
        3: PullProbe(issue="x"),
    }
    state = PullState(
        projects=(
            make_project(1, behind=9),
            make_project(2, behind=8),
            make_project(3, behind=7),
        ),
        selected_id=None,
        probes=probes,
    )
    assert state.behind_of(make_project(1, behind=9)) == 4  # 探测结果优先
    assert state.behind_of(make_project(2, behind=8)) == 8  # 探测中 → 台账缓存
    assert state.behind_of(make_project(3, behind=7)) == 7  # 失败 → 台账缓存
    assert state.probe_progress == (2, 3)
    assert state.probing_all is True
    assert state.can_probe_all is False


# --------------------------------------------------------------------------- 提交 VM
class GatedCommitService:
    """按项目放行的假提交服务：``preview`` 可门控，便于验证逐行更新。"""

    def __init__(
        self,
        results: dict[int, GitStatus | Exception],
        *,
        gates: dict[int, asyncio.Event] | None = None,
    ) -> None:
        self.results = results
        self.gates = gates or {}
        self.started: list[int] = []
        self.calls: list[int] = []
        self.active = 0
        self.max_active = 0

    async def preview(self, project_id: int) -> GitStatus:
        self.calls.append(project_id)
        self.started.append(project_id)
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        try:
            gate = self.gates.get(project_id)
            if gate is not None:
                await gate.wait()
            outcome = self.results[project_id]
            if isinstance(outcome, Exception):
                raise outcome
            return outcome
        finally:
            self.active -= 1

    async def commit(self, *args: object, **kwargs: object) -> object:
        raise AssertionError("本测试不应触发提交")


def test_commit_probe_all_updates_each_row_and_selected_preview() -> None:
    async def scenario() -> None:
        gates = {1: asyncio.Event(), 2: asyncio.Event(), 3: asyncio.Event()}
        service = GatedCommitService(
            {
                1: GitStatus(
                    changes=(Change("M ", "a.py"),),
                    has_local_changes=True,
                    has_remote=True,
                ),
                2: GitStatus(branch="main", has_remote=True),
                3: TimeoutError("git 探测超时"),
            },
            gates=gates,
        )
        vm = CommitViewModel(service, probe_concurrency=3)  # type: ignore[arg-type]
        vm.sync(projects=(make_project(1), make_project(2), make_project(3)))
        assert vm.state.selected_id == 1

        task = asyncio.create_task(vm.probe_all())
        await wait_until(lambda: len(service.started) == 3)
        assert vm.state.probing_all is True
        assert vm.state.can_probe_all is False
        assert vm.state.probe_progress == (0, 3)
        assert vm.state.can_submit is False  # 没有提交说明，且仍在探测

        gates[2].set()
        await wait_until(lambda: not vm.state.probes[2].probing)
        assert vm.state.probes[2].clean is True
        assert vm.state.probes[1].probing is True
        assert vm.state.probe_progress == (1, 3)

        gates[1].set()
        await wait_until(lambda: not vm.state.probes[1].probing)
        # 选中的 1 号完成：右栏预览一并刷新
        assert vm.state.preview is not None and vm.state.change_count == 1
        assert vm.state.probe_progress == (2, 3)

        gates[3].set()
        await task

        assert vm.state.probes[3].issue == "git 探测超时"
        assert vm.state.probing_all is False
        assert vm.state.can_probe_all is True
        assert vm.notice is not None and "1 个失败" in vm.notice.message
        assert vm.notice.tone is Tone.WARNING

    asyncio.run(scenario())


def test_commit_probe_all_isolates_failures_and_counts_clean_projects() -> None:
    async def scenario() -> None:
        service = GatedCommitService(
            {
                1: GitStatus(),
                2: GitStatus(changes=(Change("M ", "x.py"),)),
                3: GitStatus(error="fatal: bad object"),
            }
        )
        vm = CommitViewModel(service)  # type: ignore[arg-type]
        vm.sync(projects=(make_project(1), make_project(2), make_project(3)))
        await vm.probe_all()

        assert vm.state.probes[1].clean is True
        assert vm.state.probes[2].changed == 1
        assert vm.state.probes[3].issue == "fatal: bad object"
        message, tone = commit_summary(vm.state.probes)
        assert message == "探测完成：1 个有变更，1 个无差异，1 个失败"
        assert tone is Tone.WARNING

    asyncio.run(scenario())


def test_commit_probe_all_respects_concurrency_and_rejects_overlap() -> None:
    async def scenario() -> None:
        class SlowService:
            def __init__(self) -> None:
                self.active = 0
                self.max_active = 0

            async def preview(self, project_id: int) -> GitStatus:
                self.active += 1
                self.max_active = max(self.max_active, self.active)
                try:
                    await asyncio.sleep(0.01)
                    return GitStatus()
                finally:
                    self.active -= 1

        service = SlowService()
        vm = CommitViewModel(service, probe_concurrency=2)  # type: ignore[arg-type]
        vm.sync(projects=tuple(make_project(index) for index in range(1, 6)))
        first = asyncio.create_task(vm.probe_all())
        await wait_until(lambda: vm.state.probing_all is True)
        await vm.probe_all()  # 探测中再次触发：直接忽略，不重启一批
        await first

        assert service.max_active == 2
        assert all(probe.clean for probe in vm.state.probes.values())
        assert len(vm.state.probes) == 5

    asyncio.run(scenario())


def test_commit_changed_files_of_prefers_fresh_probe_then_preview_then_cache() -> None:
    state = CommitState(
        projects=(
            make_project(1, changed_files=9),
            make_project(2, changed_files=8),
            make_project(3, changed_files=7),
        ),
        selected_id=2,
        preview=GitStatus(changes=(Change("M ", "a.py"),)),
        probes={1: CommitProbe(changed=4), 3: CommitProbe(issue="失败")},
    )
    assert state.changed_files_of(state.projects[0]) == 4  # 一键探测结果优先
    assert state.changed_files_of(state.projects[1]) == 1  # 选中项目用实时预览
    assert state.changed_files_of(state.projects[2]) == 7  # 探测失败 → 台账缓存


def test_commit_load_preview_records_probe_and_sync_prunes() -> None:
    async def scenario() -> None:
        service = GatedCommitService(
            {1: GitStatus(changes=(Change("M ", "a.py"),)), 2: GitStatus()}
        )
        vm = CommitViewModel(service)  # type: ignore[arg-type]
        vm.sync(projects=(make_project(1), make_project(2)))
        await vm.load_preview()
        assert vm.state.probes[1].changed == 1

        vm.sync(projects=(make_project(2),))
        assert vm.state.probes == {}
        assert vm.state.loading_preview is False

    asyncio.run(scenario())


# --------------------------------------------------------------------------- 视图构件
def test_probe_all_button_shows_progress_and_disables_while_running() -> None:
    calls: list[str] = []
    idle = materialize(
        widgets.probe_all_button(
            probing=False,
            done=0,
            total=0,
            enabled=True,
            tooltip="探测全部",
            on_click=lambda _event: calls.append("idle"),
        )
    )
    assert idle.content == "一键探测"
    assert idle.disabled is False
    assert idle.icon == ft.Icons.RADAR
    idle.on_click(None)
    assert calls == ["idle"]

    running = materialize(
        widgets.probe_all_button(
            probing=True,
            done=2,
            total=8,
            enabled=False,
            tooltip="正在探测",
            on_click=lambda _event: calls.append("running"),
        )
    )
    assert running.content == "探测中 2/8"
    assert running.disabled is True


def test_probe_ok_is_a_green_check_with_tooltip() -> None:
    control = widgets.probe_ok("与远程一致，无差异")
    assert isinstance(control, ft.Icon)
    assert control.icon == ft.Icons.CHECK_CIRCLE
    assert control.color == tone_style(Tone.SUCCESS).accent
    assert control.tooltip == "与远程一致，无差异"


def test_probe_failed_is_a_warning_tag_carrying_the_reason() -> None:
    # cs-ui 1.2.2 起 ui.Tag 返回随主题重绘的 themed 节点；展开后是 Container。
    control = materialize(widgets.probe_failed("无法连接远程 origin：timeout"))
    assert isinstance(control, ft.Container)
    assert control.tooltip == "无法连接远程 origin：timeout"


def _texts(control: object) -> list[str]:
    """收集控件树中的文字（Tag 的文字放在深层 Row→Text 里）。"""
    found: list[str] = []
    stack = [materialize(control)]
    while stack:
        node = stack.pop()
        if node is None or isinstance(node, (str, int, float, bool)):
            continue
        value = getattr(node, "text", None) or getattr(node, "value", None)
        if isinstance(value, str) and value:
            found.append(value)
        for attr in ("controls", "content"):
            child = getattr(node, attr, None)
            if isinstance(child, (list, tuple)):
                stack.extend(child)
            elif child is not None:
                stack.append(child)
    return found


def test_pull_probe_badges_map_every_outcome() -> None:
    synced = pull_badge(PullProbe())
    assert isinstance(synced, ft.Icon) and synced.icon == ft.Icons.CHECK_CIRCLE

    behind = pull_badge(PullProbe(behind=2))
    assert "远程 +2" in _texts(behind)

    ahead = pull_badge(PullProbe(ahead=1))
    assert "本地 +1" in _texts(ahead)

    no_remote = pull_badge(PullProbe(has_remote=False))
    assert "无远程" in _texts(no_remote)

    missing = pull_badge(PullProbe(remote_exists=False))
    assert "远程无分支" in _texts(missing)

    failed = materialize(pull_badge(PullProbe(issue="抓取失败")))
    assert "探测失败" in _texts(failed)
    assert failed.tooltip == "抓取失败"


def test_commit_probe_badges_map_every_outcome() -> None:
    clean = commit_badge(CommitProbe())
    assert isinstance(clean, ft.Icon) and clean.icon == ft.Icons.CHECK_CIRCLE

    dirty = materialize(commit_badge(CommitProbe(changed=3)))
    assert "3" in _texts(dirty)
    assert dirty.tooltip == "3 个待提交文件"

    failed = materialize(commit_badge(CommitProbe(issue="权限不足")))
    assert "探测失败" in _texts(failed)
    assert failed.tooltip == "权限不足"


def test_project_badges_show_spinner_while_probing_and_result_after() -> None:
    project = make_project(1)

    pull_state = PullState(projects=(project,), probes={1: PullProbe(probing=True)})
    badges = pull_badges(project, pull_state)
    assert len(badges) == 1 and isinstance(badges[0], ft.ProgressRing)

    pull_state = PullState(projects=(project,), probes={1: PullProbe()})
    badges = pull_badges(project, pull_state)
    assert len(badges) == 1 and isinstance(badges[0], ft.Icon)

    commit_state = CommitState(
        projects=(project,), probes={1: CommitProbe(probing=True)}
    )
    badges = commit_badges(project, commit_state)
    assert len(badges) == 1 and isinstance(badges[0], ft.ProgressRing)

    commit_state = CommitState(projects=(project,), probes={1: CommitProbe()})
    badges = commit_badges(project, commit_state)
    assert len(badges) == 1 and isinstance(badges[0], ft.Icon)


def test_pull_probe_of_status_error_wins_over_missing_remote() -> None:
    """状态读取失败优先于"无远程"：不能被当成没配远程而给出中性结论。"""
    probe = pull_probe_of(
        snapshot(status_error="fatal: not a git repository", has_remote=False)
    )
    assert probe.issue == "fatal: not a git repository"
    assert probe.synced is False
