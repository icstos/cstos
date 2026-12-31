"""拉取视图模型：选项目、选远程、探测对照、拉取，以及远程的增删改。

状态全部是冻结数据，派生读数（``can_pull`` / ``diverged`` / ``remote_name``）都是
纯计算 —— 界面只负责画，测试不用起 Flet 也能断言"这一刻该不该让用户按拉取"。

一处刻意的不对称：:meth:`PullViewModel.load` **不**回写 ``selected_remote``。
远程名由服务端兜底（上游 → origin），如果这里回写，视图的加载 effect 会看到依赖
变化再跑一遍，白白多抓一次网络。界面读 ``remote_name`` 派生值即可。
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field, replace

from cstos.models.project_management.concurrency import gather_limited
from cstos.models.project_management.dtos import (
    GitStatus,
    Project,
    PullSnapshot,
    Remote,
    RemoteComparison,
)
from cstos.models.project_management.enums import RemoteMode, Tone
from cstos.models.project_management.remote_urls import (
    PUSH_PLATFORMS,
    RepoIdentity,
    parse_repo_identity,
    platform_push_url,
)
from cstos.models.project_management.settings import GitSettings
from cstos.service.project_management.pull_service import (
    PullService,
    remote_name_issue,
    remote_url_issue,
)
from cstos.viewmodel.project_management.base import ViewModel

logger = logging.getLogger(__name__)

__all__ = [
    "PullProbe",
    "PullResult",
    "PullState",
    "PullViewModel",
    "RemoteDraft",
    "RemoteMode",
    "probe_summary",
    "pull_probe_of",
]

#: 还没探测过的仓库状态。GitStatus 是冻结对象，可以安全共享一份空实例。
_NO_STATUS = GitStatus()


@dataclass(frozen=True, slots=True)
class PullProbe:
    """左栏某个项目的一键探测结论（由 :func:`pull_probe_of` 从快照折算）。

    ``probing=True`` 表示仍在抓取中；``issue`` 非空表示探测 / 抓取失败，
    原因可作悬停提示；``has_remote`` / ``remote_exists`` 区分"没配远程"与
    "远程没有同名分支"这两种正常但无法对照的状态。
    """

    probing: bool = False
    behind: int = 0
    ahead: int = 0
    has_remote: bool = True
    remote_exists: bool = True
    issue: str = ""

    @property
    def synced(self) -> bool:
        """探测成功、有远程且两边完全一致——界面据此显示绿色的勾。"""
        return (
            not self.probing
            and not self.issue
            and self.has_remote
            and self.remote_exists
            and not self.behind
            and not self.ahead
        )


def pull_probe_of(snapshot: PullSnapshot) -> PullProbe:
    """把一次探测快照折算成左栏一行可显示的结论（纯函数，可脱离界面断言）。

    本地状态读取失败、抓取失败（``warning`` 非空）与对照出错都不算"无差异"：
    对照可能过期，宁可提示失败，也不能给出误导性的绿色勾。
    """
    if snapshot.status.error:
        return PullProbe(issue=snapshot.status.error)
    if snapshot.warning:
        return PullProbe(issue=snapshot.warning)
    if not snapshot.remotes:
        return PullProbe(has_remote=False)
    comparison = snapshot.comparison
    if comparison is None:
        return PullProbe(issue="没有可对照的远程分支")
    if comparison.error:
        return PullProbe(issue=comparison.error)
    return PullProbe(
        behind=comparison.behind,
        ahead=comparison.ahead,
        remote_exists=comparison.remote_exists,
    )


def probe_summary(probes: Mapping[int, PullProbe]) -> tuple[str, Tone]:
    """把一批探测结论压成一句话与语气，供完成后的浮层提示（纯函数）。"""
    done = [probe for probe in probes.values() if not probe.probing]
    updates = sum(1 for probe in done if not probe.issue and probe.behind > 0)
    synced = sum(1 for probe in done if probe.synced)
    ahead_only = sum(
        1 for probe in done if not probe.issue and probe.ahead > 0 and not probe.behind
    )
    skipped = sum(
        1
        for probe in done
        if not probe.issue and (not probe.has_remote or not probe.remote_exists)
    )
    failed = sum(1 for probe in done if probe.issue)
    parts = [f"{updates} 个有远程更新", f"{synced} 个无差异"]
    if ahead_only:
        parts.append(f"{ahead_only} 个本地领先")
    if skipped:
        parts.append(f"{skipped} 个无法对照")
    if failed:
        parts.append(f"{failed} 个失败")
    tone = Tone.WARNING if failed else Tone.SUCCESS
    return "探测完成：" + "，".join(parts), tone


@dataclass(frozen=True, slots=True)
class PullResult:
    """最近一次拉取的结果。浮层只活 3 秒，结论得在界面上留一份。"""

    detail: str
    tone: Tone


@dataclass(frozen=True, slots=True)
class RemoteDraft:
    """新增 / 编辑远程的表单草稿。校验、命令预览都是纯函数，输入过程中就能看到结论。

    两种配置方式在「添加远程」里对应两条固定路径（与 :class:`~cstos.infra.project_management.git_cli.GitCli`
    的实现一一对应）：

    * ``REGULAR``（常规）：一个地址同时用于抓取与推送 → ``git remote add <名称> <地址>``；
    * ``PUSH_ONLY``（仅push）：给**已有远程**追加只用于推送的地址。远程名从已有远程下拉选，
      推送地址由勾选的平台（gitee.com / gitcode.com / github.com）与所选远程拉取地址里的
      帐号、仓库信息自动拼出：``git@<平台>:<帐号>/<仓库>``，再逐条执行
      ``git remote set-url --add --push <名称> <推送地址>``，不改动原有抓取配置。

    编辑已有远程时两种方式都可切换：常规只维护抓取地址（清掉显式推送地址）；仅push
    同时维护抓取地址与一组推送地址（每行一条，整体替换）。
    """

    #: 编辑时的原名字；空串表示新增
    original: str = ""
    name: str = ""
    mode: RemoteMode = RemoteMode.REGULAR
    #: 常规：抓取与推送共用地址；仅push（编辑时）：抓取地址
    url: str = ""
    #: 仅push 的推送地址原文（仅编辑时使用，每行一条）
    push_text: str = ""
    #: 仅push 新增时勾选的平台（按 :data:`PUSH_PLATFORMS` 顺序存放）
    platforms: tuple[str, ...] = ()
    #: 编辑时的原配置；新增时是下拉选中的已有远程（供取拉取地址、校验与命令预览）
    current: Remote | None = None
    error: str | None = None
    saving: bool = False

    @property
    def is_edit(self) -> bool:
        return bool(self.original)

    @property
    def appends_push(self) -> bool:
        """新增时选「仅push」：给已有远程追加推送地址，不新建远程。"""
        return not self.is_edit and self.mode is RemoteMode.PUSH_ONLY

    @property
    def needs_fetch_url(self) -> bool:
        """本次表单是否需要填写（或修改）抓取地址。

        仅push 的新增只选平台，不显示抓取地址；编辑时两种方式都涉及抓取地址。
        """
        return self.is_edit or self.mode is RemoteMode.REGULAR

    @property
    def identity(self) -> RepoIdentity | None:
        """仅push 新增：从所选远程的拉取地址里解析出的帐号与仓库信息。"""
        if self.current is None:
            return None
        return parse_repo_identity(self.current.url)

    @property
    def push_urls(self) -> tuple[str, ...]:
        """本次保存会追加 / 写入的推送地址。

        * 新增「仅push」：按勾选平台与拉取地址里的帐号、仓库自动生成
          ``git@<平台>:<帐号>/<仓库>``（顺序跟 :data:`PUSH_PLATFORMS` 一致）；
        * 编辑「仅push」：按行拆出的手填推送地址（去首尾空白与空行，保持输入顺序）。
        """
        if self.appends_push:
            identity = self.identity
            if identity is None:
                return ()
            return tuple(
                platform_push_url(platform, identity)
                for platform in PUSH_PLATFORMS
                if platform in self.platforms
            )
        return tuple(line.strip() for line in self.push_text.splitlines() if line.strip())

    @property
    def name_issue(self) -> str | None:
        if not self.is_edit and self.mode is RemoteMode.PUSH_ONLY:
            if not self.name.strip():
                return "请先选择一个已有远程（没有的话先用「常规」创建一个）"
            if self.current is None:
                return f"不存在名为「{self.name.strip()}」的远程，无法追加推送地址"
            return None
        issue = remote_name_issue(self.name)
        if issue is not None:
            return issue
        if not self.is_edit and self.mode is RemoteMode.REGULAR and self.current is not None:
            return (
                f"已存在名为「{self.name.strip()}」的远程；要给它追加推送地址请选「仅push」，"
                "或直接编辑它"
            )
        return None

    @property
    def url_issue(self) -> str | None:
        if not self.needs_fetch_url:
            return None
        return remote_url_issue(self.url)

    @property
    def platforms_issue(self) -> str | None:
        """新增「仅push」时平台选择的问题；其他情况恒为 ``None``。"""
        if not self.appends_push:
            return None
        if self.current is not None and self.identity is None:
            return "无法从该远程的拉取地址解析出帐号与仓库信息，不能按平台生成推送地址"
        if not self.platforms:
            return "请至少勾选一个推送平台"
        unknown = next(
            (platform for platform in self.platforms if platform not in PUSH_PLATFORMS), ""
        )
        if unknown:
            return f"不支持的平台：{unknown}"
        return None

    @property
    def push_urls_issue(self) -> str | None:
        if self.mode is not RemoteMode.PUSH_ONLY:
            return None
        if self.appends_push:
            return self.platforms_issue
        urls = self.push_urls
        if not urls:
            return "请至少填写一个推送地址（每行一个）"
        seen: set[str] = set()
        for index, url in enumerate(urls, start=1):
            issue = remote_url_issue(url)
            if issue is not None:
                return f"第 {index} 条推送地址：{issue}" if len(urls) > 1 else issue
            if url in seen:
                return f"推送地址重复：{url}"
            seen.add(url)
        return None

    @property
    def can_save(self) -> bool:
        return (
            not self.name_issue
            and not self.url_issue
            and not self.push_urls_issue
            and not self.saving
        )

    @property
    def command_preview(self) -> tuple[str, ...]:
        """这次保存会执行的 git 命令（与 GitCli 的步骤一一对应，供对话框预览）。

        还没有填完的字段用 ``<占位>`` 标出；编辑时没有任何改动则返回空元组。
        """
        name = self.name.strip() or "<远程名称>"
        if self.appends_push:
            urls = self.push_urls or ("<推送地址>",)
            return tuple(
                f"git remote set-url --add --push {name} {url}" for url in urls
            )
        if self.is_edit and self.current is not None:
            return self._edit_commands(name, self.current)
        fetch = self.url.strip() or "<远程地址>"
        return (f"git remote add {name} {fetch}",)

    def _edit_commands(self, name: str, current: Remote) -> tuple[str, ...]:
        """编辑模式下的命令预览：只列出与 ``current`` 相比真正会改动的步骤。"""
        commands: list[str] = []
        if name != self.original:
            commands.append(f"git remote rename {self.original} {name}")
        fetch = self.url.strip()
        if fetch and fetch != current.url:
            commands.append(f"git remote set-url {name} {fetch}")
        desired = (
            (self.push_urls or ("<推送地址>",))
            if self.mode is RemoteMode.PUSH_ONLY
            else ()
        )
        if desired != current.push_urls:
            if current.push_urls:
                commands.append(f"git config --unset-all remote.{name}.pushurl")
            commands.extend(
                f"git remote set-url --add --push {name} {url}" for url in desired
            )
        return tuple(commands)

    def with_fields(self, **changes: object) -> RemoteDraft:
        return replace(self, **changes)


def _saved_notice(draft: RemoteDraft) -> str:
    """保存成功后的浮层提示：说清是新增、更新还是给已有远程追加了推送地址。"""
    if draft.appends_push:
        return f"已为远程 {draft.name.strip()} 追加 {len(draft.push_urls)} 个推送地址"
    return "远程已更新" if draft.is_edit else "远程已添加"


@dataclass(frozen=True, slots=True)
class PullState:
    """拉取页签的全部状态。"""

    projects: tuple[Project, ...] = ()
    selected_id: int | None = None
    remotes: tuple[Remote, ...] = ()
    #: 用户显式选过的远程名；空串交给服务端按上游 / origin 兜底
    selected_remote: str = ""
    status: GitStatus = _NO_STATUS
    comparison: RemoteComparison | None = None
    #: "对照可能过期"的说明（抓取失败时才有）
    warning: str = ""
    loading: bool = False
    pulling: bool = False
    error: str | None = None
    result: PullResult | None = None
    draft: RemoteDraft | None = None
    pending_delete: Remote | None = None
    #: 一键探测结果（project_id → 结论）；没探测过的项目不在表里
    probes: dict[int, PullProbe] = field(default_factory=dict)

    # ------------------------------------------------------------------ 派生
    @property
    def selected(self) -> Project | None:
        return next((p for p in self.projects if p.id == self.selected_id), None)

    @property
    def has_remote(self) -> bool:
        return bool(self.remotes)

    @property
    def branch(self) -> str:
        return self.status.branch or (self.comparison.branch if self.comparison else "")

    @property
    def remote_name(self) -> str:
        """当前对照用的远程名：以对照结果为准，没有结果时退回用户选择 / 台账上游。"""
        if self.comparison is not None and self.comparison.remote:
            return self.comparison.remote
        return self.selected_remote

    @property
    def remote_ref(self) -> str:
        if self.comparison is not None and self.comparison.remote_ref:
            return self.comparison.remote_ref
        return f"{self.remote_name}/{self.branch}" if self.remote_name and self.branch else ""

    @property
    def ahead(self) -> int:
        return self.comparison.ahead if self.comparison is not None else self.status.ahead

    @property
    def behind(self) -> int:
        return self.comparison.behind if self.comparison is not None else self.status.behind

    @property
    def diverged(self) -> bool:
        return bool(self.ahead and self.behind)

    @property
    def busy(self) -> bool:
        return self.loading or self.pulling or self.probing_all

    @property
    def probing_all(self) -> bool:
        """是否有「一键探测」正在进行（仍有项目在抓取中）。"""
        return any(probe.probing for probe in self.probes.values())

    @property
    def probe_progress(self) -> tuple[int, int]:
        """(已完成, 总数)：只统计当前项目列表里的条目，供按钮显示「探测中 3/8」。"""
        ids = {project.id for project in self.projects}
        entries = [probe for pid, probe in self.probes.items() if pid in ids]
        return sum(1 for probe in entries if not probe.probing), len(entries)

    @property
    def can_probe_all(self) -> bool:
        """「一键探测」此刻是否可触发：有项目，且没有探测 / 拉取在跑。"""
        return bool(self.projects) and not self.busy

    @property
    def can_pull(self) -> bool:
        comparison = self.comparison
        return bool(
            comparison is not None
            and comparison.remote_exists
            and comparison.behind > 0
            and not self.busy
        )

    def behind_of(self, project: Project) -> int:
        """左栏某个项目该显示的"远程领先"数。

        优先级：一键探测 / 选中探测的实时结果 → 选中项目的对照 → 台账缓存值。
        逐个项目都去抓一次远程在列表上是灾难，因此未探测的项目沿用缓存值。
        """
        probe = self.probes.get(project.id)
        if probe is not None and not probe.probing and not probe.issue:
            return probe.behind
        if project.id == self.selected_id and self.comparison is not None:
            return self.comparison.behind
        return project.behind


class PullViewModel(ViewModel[PullState]):
    """拉取页签的状态与命令。"""

    def __init__(
        self,
        service: PullService,
        *,
        on_changed: Callable[[], Awaitable[None]] | None = None,
        probe_concurrency: int | None = None,
    ) -> None:
        super().__init__(PullState())
        self._service = service
        # 拉取会改写仓库状态，台账里的分支/领先落后要重新读一遍
        self._on_changed = on_changed
        # 一键探测的并发上限：默认复用仓库批量刷新的设置，不一次拉起几十个 git 子进程
        self._probe_concurrency = max(1, probe_concurrency or GitSettings().concurrency)

    # ------------------------------------------------------------------ 同步
    def sync(self, *, projects: tuple[Project, ...]) -> None:
        """接收 App 下发的项目列表，并在必要时重新选中一个项目。

        优先落在"远程有更新"的项目上：打开拉取页的意图通常就是把它拉下来。
        已移除项目的探测结论随之丢弃。
        """
        if self.state.projects == projects:
            return
        ids = {project.id for project in projects}
        probes = {pid: probe for pid, probe in self.state.probes.items() if pid in ids}
        self.update(projects=projects, probes=probes)

        if not projects:
            self.update(selected_id=None, remotes=(), comparison=None, status=GitStatus())
            return
        if any(project.id == self.state.selected_id for project in projects):
            return
        preferred = next(
            (p for p in projects if p.behind),
            next((p for p in projects if p.has_remote), projects[0]),
        )
        self._reset_selection(preferred.id)

    def _reset_selection(self, project_id: int | None) -> None:
        self.update(
            selected_id=project_id,
            remotes=(),
            selected_remote="",
            comparison=None,
            status=_NO_STATUS,
            warning="",
            error=None,
            result=None,
        )

    # ------------------------------------------------------------------ 选择
    def choose(self, project: Project) -> None:
        """换项目：只改选中项，探测由视图的加载 effect 触发（一处入口，不重复抓取）。"""
        if project.id == self.state.selected_id:
            return
        self._reset_selection(project.id)

    def select_remote(self, name: str) -> None:
        if name == self.state.selected_remote:
            return
        self.update(selected_remote=name, comparison=None, warning="", error=None)

    # ------------------------------------------------------------------ 探测
    async def load(self) -> None:
        """抓取并与本地对照。网络慢，因此全程带 loading，界面不会看起来"没反应"。"""
        project = self.state.selected
        if project is None:
            self.update(loading=False, remotes=(), comparison=None)
            return
        pending = self.state.probes.get(project.id)
        if pending is not None and pending.probing:
            # 一键探测正在抓这个仓库：不重复发起同一次抓取；
            # 它完成时会经 ``_record_probe`` 直接把结果写进右栏并收起 loading。
            self.update(loading=True, error=None)
            return

        self.update(loading=True, error=None)
        try:
            snapshot = await self._service.inspect(project.id, remote=self.state.selected_remote)
        except (ValueError, RuntimeError) as exc:
            logger.warning("探测远程失败（项目「%s」）：%s", project.name, exc)
            self.update(
                loading=False,
                error=str(exc),
                comparison=None,
                probes={**self.state.probes, project.id: PullProbe(issue=str(exc))},
            )
            return

        self.update(
            loading=False,
            remotes=snapshot.remotes,
            status=snapshot.status,
            comparison=snapshot.comparison,
            warning=snapshot.warning,
            probes={**self.state.probes, project.id: pull_probe_of(snapshot)},
        )

    async def probe_all(self) -> None:
        """一键探测：并发抓取并对照全部项目，每完成一个就更新左栏那一行。

        单个项目失败只记在它自己那一行，不中断其余项目；并发上限与仓库
        批量刷新一致，避免一次拉起几十个 git 子进程。探测期间
        :attr:`PullState.can_probe_all` 为假 —— 按钮禁用、拉取与单项重新探测
        暂停，同一个仓库不会被并发抓取。
        """
        if not self.state.can_probe_all:
            return
        projects = self.state.projects
        self.update(probes={project.id: PullProbe(probing=True) for project in projects})

        async def probe_one(project: Project) -> None:
            remote = self.state.selected_remote if project.id == self.state.selected_id else ""
            try:
                snapshot = await self._service.inspect(project.id, remote=remote)
            except Exception as exc:  # noqa: BLE001 - 单项失败只落在自己那一行，不能卡住整批
                logger.warning("一键探测失败（项目「%s」）：%s", project.name, exc)
                self._record_probe(project.id, PullProbe(issue=str(exc) or type(exc).__name__))
                return
            self._record_probe(project.id, pull_probe_of(snapshot), snapshot=snapshot)

        await gather_limited(projects, probe_one, limit=self._probe_concurrency)
        message, tone = probe_summary(self.state.probes)
        self.announce(message, tone)
        if self._on_changed is not None:
            # 探测结果已落库：请外壳重读台账，项目一览与状态栏的读数同步刷新
            await self._on_changed()

    def _record_probe(
        self,
        project_id: int,
        probe: PullProbe,
        *,
        snapshot: PullSnapshot | None = None,
    ) -> None:
        """写入一个项目的探测结论并通知界面（每完成一个就重绘一次左栏）。

        若它正是当前选中的项目，右栏的对照 / 远程 / 摘要一并刷新 ——
        左栏那一行与右栏详情永远来自同一次探测。项目已从台账移除时丢弃迟到结果。
        """
        if project_id not in {project.id for project in self.state.projects}:
            return
        changes: dict[str, object] = {"probes": {**self.state.probes, project_id: probe}}
        if project_id == self.state.selected_id:
            changes["loading"] = False
            if snapshot is not None:
                changes.update(
                    remotes=snapshot.remotes,
                    status=snapshot.status,
                    comparison=snapshot.comparison,
                    warning=snapshot.warning,
                    error=None,
                )
            else:
                changes.update(error=probe.issue, comparison=None)
        self.update(**changes)

    # ------------------------------------------------------------------ 拉取
    async def pull(self) -> None:
        """拉取选中的远程分支。

        不在本地先拦"工作区有改动"：git 自己的判断比我们准 —— 改动与远程提交
        不相干时拉取可以正常完成。拦不住的结论（冲突、被拒）由 git 给出，
        :func:`~cstos.infra.project_management.git_cli._pull_summary` 已经把它压成人话。
        """
        project = self.state.selected
        comparison = self.state.comparison
        if project is None or comparison is None or not self.state.can_pull:
            return

        self.update(pulling=True, result=None)
        try:
            outcome = await self._service.pull(
                project.id, remote=comparison.remote, branch=comparison.branch
            )
        except (ValueError, RuntimeError) as exc:
            logger.warning(
                "拉取失败（项目「%s」，%s）：%s",
                project.name,
                comparison.remote_ref,
                exc,
            )
            self.update(pulling=False, result=PullResult(str(exc), Tone.DANGER))
            self.announce(str(exc), Tone.DANGER)
            return

        tone = Tone.SUCCESS if outcome.ok else Tone.DANGER
        self.update(pulling=False, result=PullResult(outcome.detail, tone))
        self.announce(outcome.detail, tone)
        await self.load()
        if outcome.ok and self._on_changed is not None:
            await self._on_changed()

    # ------------------------------------------------------------------ 远程表单
    def _remote_by_name(self, name: str) -> Remote | None:
        """在当前项目已加载的远程里按名字查一条；查不到返回 ``None``。"""
        target = name.strip()
        return next((remote for remote in self.state.remotes if remote.name == target), None)

    def _default_push_target(self) -> Remote | None:
        """「仅push」新增默认选中哪个已有远程：``origin`` 优先，否则第一个。"""
        remotes = self.state.remotes
        preferred = next((remote for remote in remotes if remote.name == "origin"), None)
        return preferred or (remotes[0] if remotes else None)

    def start_add(self, mode: RemoteMode = RemoteMode.REGULAR) -> None:
        """打开新增表单：常规从空白开始；仅push 默认选中一个已有远程作为追加目标。"""
        draft = RemoteDraft(mode=mode)
        if mode is RemoteMode.PUSH_ONLY:
            target = self._default_push_target()
            if target is not None:
                draft = draft.with_fields(name=target.name, current=target)
        self.update(draft=draft)

    def start_edit(self, remote: Remote) -> None:
        """以现有配置为草稿：显式配过推送地址的远程进入「仅push」，否则是常规。"""
        self.update(
            draft=RemoteDraft(
                original=remote.name,
                name=remote.name,
                mode=RemoteMode.PUSH_ONLY if remote.has_custom_push else RemoteMode.REGULAR,
                url=remote.url,
                push_text="\n".join(remote.push_urls),
                current=remote,
            )
        )

    def close_form(self) -> None:
        self.update(draft=None)

    def _patch_draft(self, **changes: object) -> None:
        draft = self.state.draft
        if draft is None:
            return
        self.update(draft=draft.with_fields(**changes))

    def change_remote_name(self, name: str) -> None:
        """改远程名：新增时顺带查这个名字是不是已有远程（下拉选择与冲突校验共用）。"""
        draft = self.state.draft
        if draft is None:
            return
        current = draft.current if draft.is_edit else self._remote_by_name(name)
        self.update(draft=draft.with_fields(name=name, current=current, error=None))

    def change_remote_mode(self, mode: RemoteMode) -> None:
        """切换常规 / 仅push。

        新增时两种模式的「名字」语义不同：仅push 只能从已有远程里选，切过去若当前名字
        不是已有远程就自动选中默认目标；切回常规时把下拉选中的已有远程名清空，让用户
        重新填一个不冲突的新名字。编辑时只换配置方式，字段值原样保留。
        """
        draft = self.state.draft
        if draft is None or draft.mode is mode:
            return
        if draft.is_edit:
            self._patch_draft(mode=mode, error=None)
            return
        name, current = draft.name, draft.current
        if mode is RemoteMode.PUSH_ONLY:
            if current is None:
                target = self._default_push_target()
                name = target.name if target is not None else ""
                current = target
        elif current is not None and name.strip() == current.name:
            name, current = "", None
        self.update(draft=draft.with_fields(mode=mode, name=name, current=current, error=None))

    def change_remote_url(self, url: str) -> None:
        self._patch_draft(url=url, error=None)

    def change_remote_push_text(self, text: str) -> None:
        self._patch_draft(push_text=text, error=None)

    def toggle_remote_platform(self, platform: str) -> None:
        """新增「仅push」：勾选 / 取消一个推送平台，选中项按平台固定顺序归一。"""
        draft = self.state.draft
        if draft is None or platform not in PUSH_PLATFORMS:
            return
        selected = set(draft.platforms)
        if platform in selected:
            selected.discard(platform)
        else:
            selected.add(platform)
        ordered = tuple(item for item in PUSH_PLATFORMS if item in selected)
        self._patch_draft(platforms=ordered, error=None)

    async def save_remote(self) -> None:
        draft = self.state.draft
        project = self.state.selected
        if draft is None or project is None or not draft.can_save:
            return

        self._patch_draft(saving=True, error=None)
        try:
            if draft.appends_push:
                await self._service.add_push_urls(
                    project.id, name=draft.name.strip(), push_urls=draft.push_urls
                )
            elif draft.is_edit:
                await self._service.update_remote(
                    project.id,
                    original=draft.original,
                    name=draft.name,
                    url=draft.url,
                    push_urls=draft.push_urls if draft.mode is RemoteMode.PUSH_ONLY else (),
                )
            else:
                await self._service.add_remote(
                    project.id,
                    name=draft.name,
                    url=draft.url,
                    push_urls=draft.push_urls if draft.mode is RemoteMode.PUSH_ONLY else (),
                )
        except (ValueError, RuntimeError) as exc:
            logger.warning("保存远程失败（项目「%s」，%s）：%s", project.name, draft.name, exc)
            self._patch_draft(saving=False, error=str(exc))
            return

        self.update(draft=None)
        self.announce(_saved_notice(draft))
        await self._reload()

    # ------------------------------------------------------------------ 删除远程
    def ask_delete(self, remote: Remote) -> None:
        self.update(pending_delete=remote)

    def cancel_delete(self) -> None:
        self.update(pending_delete=None)

    async def confirm_delete(self) -> None:
        remote = self.state.pending_delete
        project = self.state.selected
        if remote is None or project is None:
            return
        try:
            await self._service.remove_remote(project.id, name=remote.name)
        except (ValueError, RuntimeError) as exc:
            logger.warning("删除远程失败（项目「%s」，%s）：%s", project.name, remote.name, exc)
            self.update(pending_delete=None)
            self.announce(str(exc), Tone.DANGER)
            return

        # 删掉的正是当前对照的远程时，把选择清空，让服务端按上游重新兜底
        changes: dict[str, object] = {"pending_delete": None}
        if self.state.selected_remote == remote.name:
            changes["selected_remote"] = ""
        self.update(**changes)
        self.announce(f"已删除远程 {remote.name}")
        await self._reload()

    async def _reload(self) -> None:
        """远程清单变了：重新探测一次，并让外壳重读台账（``has_remote`` 会变）。"""
        await self.load()
        if self._on_changed is not None:
            await self._on_changed()
