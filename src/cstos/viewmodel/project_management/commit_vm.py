"""提交视图模型：选择项目、实时探测、提交并（可选）推送。

推送开关跟随最新探测结果回正；台账里的 ``has_remote`` 是缓存值，订阅它会锁死开关。
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field

from cstos.models.project_management.concurrency import gather_limited
from cstos.models.project_management.dtos import Change, ChangeKind, GitStatus, Project
from cstos.models.project_management.enums import Tone
from cstos.models.project_management.settings import GitSettings
from cstos.service.project_management.commit_service import CommitService
from cstos.viewmodel.project_management.base import ViewModel

logger = logging.getLogger(__name__)

__all__ = [
    "ChangeSummary",
    "CommitProbe",
    "CommitResult",
    "CommitState",
    "CommitViewModel",
    "commit_probe_of",
    "probe_summary",
]


@dataclass(frozen=True, slots=True)
class CommitProbe:
    """左栏某个项目的一键探测结论（由 :func:`commit_probe_of` 从工作区状态折算）。"""

    probing: bool = False
    changed: int = 0
    issue: str = ""

    @property
    def clean(self) -> bool:
        """探测成功且工作区干净——界面据此显示绿色的勾。"""
        return not self.probing and not self.issue and self.changed == 0


def commit_probe_of(status: GitStatus) -> CommitProbe:
    """把一次工作区预览折算成左栏一行的结论（纯函数，可脱离界面断言）。"""
    if status.error:
        return CommitProbe(issue=status.error)
    return CommitProbe(changed=status.change_count)


def probe_summary(probes: Mapping[int, CommitProbe]) -> tuple[str, Tone]:
    """把一批探测结论压成一句话与语气，供完成后的浮层提示（纯函数）。"""
    done = [probe for probe in probes.values() if not probe.probing]
    changed = sum(1 for probe in done if not probe.issue and probe.changed > 0)
    clean = sum(1 for probe in done if probe.clean)
    failed = sum(1 for probe in done if probe.issue)
    parts = [f"{changed} 个有变更", f"{clean} 个无差异"]
    if failed:
        parts.append(f"{failed} 个失败")
    tone = Tone.WARNING if failed else Tone.SUCCESS
    return "探测完成：" + "，".join(parts), tone


@dataclass(frozen=True, slots=True)
class ChangeSummary:
    """待提交变更按类型聚合后的一行读数。"""

    kind: ChangeKind
    count: int

    @property
    def label(self) -> str:
        return f"{self.kind.label} {self.count}"


@dataclass(frozen=True, slots=True)
class CommitResult:
    """最近一次提交 / 推送的结果。

    浮层只活 3 秒，推送失败的原文可能很长，所以在面板里留一份。
    """

    detail: str
    tone: Tone


@dataclass(frozen=True, slots=True)
class CommitState:
    """提交页的全部状态。"""

    projects: tuple[Project, ...] = ()
    selected_id: int | None = None
    message: str = ""
    #: 用户是否手动拨过推送开关：没拨过就让开关跟随最新探测结果
    push: bool = True
    push_touched: bool = False
    preview: GitStatus | None = None
    preview_error: str | None = None
    loading_preview: bool = False
    committing: bool = False
    result: CommitResult | None = None
    #: 一键探测结果（project_id → 结论）；没探测过的项目不在表里
    probes: dict[int, CommitProbe] = field(default_factory=dict)

    # ------------------------------------------------------------------ 派生
    @property
    def selected(self) -> Project | None:
        return next((p for p in self.projects if p.id == self.selected_id), None)

    @property
    def has_remote(self) -> bool:
        """是否配置了远程仓库，**以实时探测为准**，缓存值可能已过期。"""
        if self.preview is not None:
            return self.preview.has_remote
        return bool(self.selected and self.selected.has_remote)

    @property
    def will_push(self) -> bool:
        return self.push and self.has_remote

    @property
    def changes(self) -> tuple[Change, ...]:
        return self.preview.changes if self.preview else ()

    @property
    def can_submit(self) -> bool:
        return bool(self.message.strip()) and not self.committing and bool(self.changes)

    @property
    def probing_all(self) -> bool:
        """是否有「一键探测」正在进行（仍有项目在预览中）。"""
        return any(probe.probing for probe in self.probes.values())

    @property
    def probe_progress(self) -> tuple[int, int]:
        """(已完成, 总数)：只统计当前项目列表里的条目，供按钮显示「探测中 3/8」。"""
        ids = {project.id for project in self.projects}
        entries = [probe for pid, probe in self.probes.items() if pid in ids]
        return sum(1 for probe in entries if not probe.probing), len(entries)

    @property
    def can_probe_all(self) -> bool:
        """「一键探测」此刻是否可触发：有项目，且没有预览 / 提交在跑。"""
        return bool(self.projects) and not (
            self.probing_all or self.loading_preview or self.committing
        )

    @property
    def summaries(self) -> tuple[ChangeSummary, ...]:
        """按类型聚合的变更概览，数量多的排前面。"""
        counts: dict[ChangeKind, int] = {}
        for change in self.changes:
            counts[change.kind] = counts.get(change.kind, 0) + 1
        return tuple(
            ChangeSummary(kind, count)
            for kind, count in sorted(
                counts.items(), key=lambda item: item[1], reverse=True
            )
        )

    @property
    def change_count(self) -> int:
        """变更文件数：探测结果优先，其次退回台账里的缓存值。"""
        if self.preview is not None:
            return self.preview.change_count
        return self.selected.changed_files if self.selected else 0

    def changed_files_of(self, project: Project) -> int:
        """左栏某个项目当前该显示的待提交文件数。

        优先级：一键探测 / 选中预览的实时结果 → 选中项目的预览 → 台账缓存值。
        ``Project.changed_files`` 只在「刷新 / 提交」时落库，探测之后它必然是旧的。
        """
        probe = self.probes.get(project.id)
        if probe is not None and not probe.probing and not probe.issue:
            return probe.changed
        if self.preview is not None and project.id == self.selected_id:
            return self.preview.change_count
        return project.changed_files


class CommitViewModel(ViewModel[CommitState]):
    """提交页的状态与命令。"""

    def __init__(
        self,
        service: CommitService,
        *,
        on_changed: Callable[[], Awaitable[None]] | None = None,
        probe_concurrency: int | None = None,
    ) -> None:
        super().__init__(CommitState())
        self._service = service
        # 提交会改写台账里缓存的变更数，全局项目列表据此重新读取一次，
        # 否则「项目一览」与侧栏统计会一直停在提交前的数字上。
        self._on_changed = on_changed
        # 一键探测的并发上限：默认复用仓库批量刷新的设置
        self._probe_concurrency = max(1, probe_concurrency or GitSettings().concurrency)

    # ------------------------------------------------------------------ 同步
    def sync(self, *, projects: tuple[Project, ...]) -> None:
        """接收 App 下发的项目列表，并在必要时重新选中一个项目。

        系统会优先选中"有本地变更"的项目 —— 打开提交页的意图通常就是提交它。
        已移除项目的探测结论随之丢弃。
        """
        if self.state.projects == projects:
            return
        ids = {project.id for project in projects}
        probes = {pid: probe for pid, probe in self.state.probes.items() if pid in ids}
        self.update(projects=projects, probes=probes)

        if not projects:
            self.update(selected_id=None, preview=None)
            return
        if any(project.id == self.state.selected_id for project in projects):
            return
        preferred = next((p for p in projects if p.has_local_changes), projects[0])
        self._select(preferred.id)

    # ------------------------------------------------------------------ 选择
    def _select(self, project_id: int) -> None:
        self.update(
            selected_id=project_id,
            push_touched=False,
            push=self._has_remote_of(project_id),
            preview=None,
            preview_error=None,
            result=None,
        )

    def _has_remote_of(self, project_id: int) -> bool:
        project = next((p for p in self.state.projects if p.id == project_id), None)
        return bool(project and project.has_remote)

    def choose(self, project: Project) -> None:
        """换项目：只改选中项。探测由视图的加载 effect 接续，一处入口只探测一次。"""
        if project.id == self.state.selected_id:
            return
        self._select(project.id)

    def toggle_push(self, value: bool) -> None:
        self.update(push=value, push_touched=True)

    def set_message(self, text: str) -> None:
        self.update(message=text)

    # ------------------------------------------------------------------ 预览
    async def load_preview(self) -> None:
        project_id = self.state.selected_id
        if project_id is None:
            self.update(preview=None)
            return
        self.update(loading_preview=True)
        try:
            status = await self._service.preview(project_id)
        except (ValueError, RuntimeError) as exc:
            logger.warning("预览提交内容失败（project_id=%s）：%s", project_id, exc)
            self.update(
                loading_preview=False,
                preview=None,
                preview_error=str(exc),
                probes=self._with_probe(project_id, CommitProbe(issue=str(exc))),
            )
            return
        changes: dict[str, object] = {
            "loading_preview": False,
            "preview": status,
            "preview_error": None,
            "probes": self._with_probe(project_id, commit_probe_of(status)),
        }
        if not self.state.push_touched:
            changes["push"] = status.has_remote
        self.update(**changes)

    async def probe_all(self) -> None:
        """一键探测：并发预览全部项目的工作区，每完成一个就更新左栏那一行。

        单个项目失败只记在它自己那一行，不中断其余项目；探测期间
        :attr:`CommitState.can_probe_all` 为假，按钮禁用，避免重复触发。
        """
        if not self.state.can_probe_all:
            return
        projects = self.state.projects
        self.update(probes={project.id: CommitProbe(probing=True) for project in projects})

        async def probe_one(project: Project) -> None:
            try:
                status = await self._service.preview(project.id)
            except Exception as exc:  # noqa: BLE001 - 单项失败只落在自己那一行，不能卡住整批
                logger.warning("一键探测失败（项目「%s」）：%s", project.name, exc)
                self._record_probe(project.id, CommitProbe(issue=str(exc) or type(exc).__name__))
                return
            self._record_probe(project.id, commit_probe_of(status), status=status)

        await gather_limited(projects, probe_one, limit=self._probe_concurrency)
        message, tone = probe_summary(self.state.probes)
        self.announce(message, tone)

    def _with_probe(self, project_id: int, probe: CommitProbe) -> dict[int, CommitProbe]:
        """返回带上本次结论的探测表；批量探测仍在跑该项目时不覆盖进行中状态。"""
        current = self.state.probes.get(project_id)
        if current is not None and current.probing:
            return self.state.probes
        return {**self.state.probes, project_id: probe}

    def _record_probe(
        self,
        project_id: int,
        probe: CommitProbe,
        *,
        status: GitStatus | None = None,
    ) -> None:
        """写入一个项目的探测结论并通知界面（每完成一个就重绘一次左栏）。

        若它正是当前选中的项目，右栏的预览与推送开关一并刷新 ——
        左栏那一行与右栏详情永远来自同一次探测。项目已从台账移除时丢弃迟到结果。
        """
        if project_id not in {project.id for project in self.state.projects}:
            return
        changes: dict[str, object] = {"probes": {**self.state.probes, project_id: probe}}
        if project_id == self.state.selected_id:
            changes["loading_preview"] = False
            if status is not None:
                changes.update(preview=status, preview_error=None)
                if not self.state.push_touched:
                    changes["push"] = status.has_remote
            else:
                changes.update(preview=None, preview_error=probe.issue)
        self.update(**changes)

    # ------------------------------------------------------------------ 提交
    async def submit(self) -> None:
        project = self.state.selected
        if project is None:
            self.announce("请先选择要提交的项目", Tone.WARNING)
            return
        if not self.state.message.strip():
            self.announce("请填写提交说明", Tone.WARNING)
            return

        push = self.state.will_push
        self.update(committing=True, result=None)
        try:
            outcome = await self._service.commit(
                project.id, self.state.message, push=push
            )
        except (ValueError, RuntimeError) as exc:
            logger.warning(
                "提交失败（项目「%s」，push=%s）：%s", project.name, push, exc
            )
            detail = str(exc)
            self.update(committing=False, result=CommitResult(detail, Tone.DANGER))
            self.announce(detail, Tone.DANGER)
            return

        tone = Tone.SUCCESS if outcome.pushed or not push else Tone.WARNING
        self.update(
            committing=False, message="", result=CommitResult(outcome.detail, tone)
        )
        self.announce(outcome.detail, tone)
        await self.load_preview()
        if self._on_changed is not None:
            await self._on_changed()
