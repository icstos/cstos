"""音频 › 文件重命名视图模型。

持有文件夹、逐行改名项（当前名称 / 建议名 / 可编辑的新名 / 状态）与扫描、应用
状态。扫描时按标签与命名规则生成建议名；用户可逐行修改；每次修改后整体重算每行
状态（待重命名 / 无改动 / 冲突）；点「确认重命名」才真正写入文件名。

本层是纯 Python：不引用任何 UI 组件，也不操作页面。
"""

from __future__ import annotations

import asyncio
import os
import time
from collections.abc import Mapping
from pathlib import Path

from cstos.models.audio_rename import (
    AudioTags,
    RenameItem,
    RenameResult,
    RenameState,
)
from cstos.service.audio_rename import (
    AudioRenameService,
    propose_name,
    validate_new_name,
)
from cstos.viewmodel.base import ViewModel

_MISSING_FFPROBE = (
    "未检测到 ffprobe：请安装 FFmpeg（含 ffprobe）并加入 PATH，"
    "或设置环境变量 CSTOS_FFPROBE。"
)
_PROGRESS_NOTIFY_INTERVAL = 0.15
"""读取标签时进度通知的最小间隔（秒）：上百个文件时避免每读一个就整页重绘。"""

_WORK_STATES: frozenset[RenameState] = frozenset(
    {RenameState.PENDING, RenameState.FAILED}
)
"""需要写入文件名的状态：待重命名，以及上次失败待重试的。"""


class AudioRenameViewModel(ViewModel):
    """音频 › 文件重命名页的状态与行为。

    Args:
        service: 音频重命名业务服务。
    """

    def __init__(self, service: AudioRenameService) -> None:
        super().__init__()
        self._service = service
        self._folder: Path | None = None
        self._items: list[RenameItem] = []
        self._scanning = False
        self._applying = False
        self._error = ""
        self._report_text = ""
        self._report_failed = False
        self._progress = (0, 0)
        self._filter: RenameState | None = None
        self._pinned: set[int] = set()

    # ── 只读状态 ────────────────────────────────────────────

    @property
    def folder(self) -> Path | None:
        """已选择的文件夹；未选择为 ``None``。"""
        return self._folder

    @property
    def items(self) -> tuple[RenameItem, ...]:
        """逐行改名项（只读视图，含全部行）。"""
        return tuple(self._items)

    @property
    def filter_state(self) -> RenameState | None:
        """当前筛选：``None`` 为「总计」（显示全部）；否则只显示该状态的行。"""
        return self._filter

    @property
    def visible_rows(self) -> tuple[tuple[int, RenameItem], ...]:
        """当前筛选下要显示的行：``(行号, 改名项)``。

        行号是 :attr:`items` 中的原始下标（供 :meth:`set_new_name` 定位）。
        筛选按行的**当前状态**匹配；正在编辑的行即使暂时变为冲突，也保留在
        当前筛选里（:attr:`_pinned`），避免输入过程中整行从列表里消失。
        """
        if self._filter is None:
            return tuple(enumerate(self._items))
        return tuple(
            (index, item)
            for index, item in enumerate(self._items)
            if item.state is self._filter or index in self._pinned
        )

    @property
    def filter_active(self) -> bool:
        """是否正在筛选（非「总计」）。"""
        return self._filter is not None

    def set_filter(self, state: RenameState | None) -> None:
        """切换筛选：再点一次当前筛选标签回到「总计」。

        Args:
            state: 要只看的状态；``None`` 表示显示全部。
        """
        target = None if self._filter is state else state
        if target is self._filter:
            return
        self._filter = target
        self._pinned.clear()
        self.notify()

    @property
    def scanning(self) -> bool:
        """是否正在扫描并读取标签。"""
        return self._scanning

    @property
    def applying(self) -> bool:
        """是否正在写入文件名。"""
        return self._applying

    @property
    def busy(self) -> bool:
        """扫描或应用进行中：此期间禁止改表单。"""
        return self._scanning or self._applying

    @property
    def error(self) -> str:
        """最近一次校验或对话框失败提示；无提示为空串。"""
        return self._error

    @property
    def report_text(self) -> str:
        """最近一次确认的结果摘要；无结果为空串。"""
        return self._report_text

    @property
    def report_failed(self) -> bool:
        """最近一次确认是否有失败项。"""
        return self._report_failed

    @property
    def probe_path(self) -> str | None:
        """本机 ffprobe 路径；未检测到为 ``None``。"""
        return self._service.probe_path

    @property
    def available(self) -> bool:
        """本机是否可用（能找到 ffprobe）。"""
        return self._service.available

    @property
    def scan_done(self) -> int:
        """已读取标签的文件数。"""
        return self._progress[0]

    @property
    def scan_total(self) -> int:
        """待读取标签的文件数。"""
        return self._progress[1]

    @property
    def scan_progress(self) -> float:
        """读取标签的进度（0–1）；没有可读文件时为 0。"""
        total = self._progress[1]
        if total <= 0:
            return 0.0
        return min(1.0, self._progress[0] / total)

    # ── 统计 ────────────────────────────────────────────────

    def _count(self, *states: RenameState) -> int:
        return sum(1 for item in self._items if item.state in states)

    @property
    def total_count(self) -> int:
        """扫描到的音频文件数。"""
        return len(self._items)

    @property
    def pending_count(self) -> int:
        """待重命名的行数。"""
        return self._count(RenameState.PENDING)

    @property
    def unchanged_count(self) -> int:
        """新名称与当前名称相同（无需改动）的行数。"""
        return self._count(RenameState.UNCHANGED)

    @property
    def conflict_count(self) -> int:
        """名称非法或冲突（不会执行）的行数。"""
        return self._count(RenameState.CONFLICT)

    @property
    def failed_count(self) -> int:
        """上次确认失败（可重试）的行数。"""
        return self._count(RenameState.FAILED)

    @property
    def done_count(self) -> int:
        """上次确认成功改名的行数。"""
        return self._count(RenameState.DONE)

    @property
    def work_count(self) -> int:
        """本次确认会写入文件名的行数（待重命名 + 失败待重试）。"""
        return self._count(*_WORK_STATES)

    @property
    def has_edits(self) -> bool:
        """是否有被人工修改过的行（用于展示「恢复全部建议」）。"""
        return any(item.edited for item in self._items)

    @property
    def can_apply(self) -> bool:
        """「确认重命名」是否可点：有待办行且当前不忙。"""
        return self.work_count > 0 and not self.busy

    @property
    def plan(self) -> tuple[tuple[Path, str], ...]:
        """本次确认要执行的改名计划：``(源文件, 新文件名)`` 元组。"""
        return tuple(
            (item.source, item.new_name)
            for item in self._items
            if item.state in _WORK_STATES
        )

    @property
    def empty_hint(self) -> str:
        """列表为空时的引导文案（区分「未选文件夹」与「文件夹为空」）。"""
        if self._folder is None:
            return "选择文件夹后，这里会按行列出每个音频文件的当前名称与建议的新名称。"
        if self._scanning:
            return "正在扫描文件夹…"
        return "该文件夹内没有音频文件。"

    # ── 扫描 ────────────────────────────────────────────────

    async def scan(self, folder: str | Path) -> None:
        """扫描文件夹并读取全部音频文件的标签，生成逐行建议名。

        Args:
            folder: 要扫描的文件夹路径。
        """
        if self.busy:
            return
        target = Path(folder).expanduser().resolve()
        self._folder = target
        self._items = []
        self._filter = None
        self._pinned.clear()
        self._error = ""
        self._report_text = ""
        self._report_failed = False
        if not self._service.available:
            self._error = _MISSING_FFPROBE
            self.notify()
            return
        if not target.is_dir():
            self._error = f"文件夹不存在：{target}"
            self.notify()
            return

        paths = self._service.scan(target)
        self._scanning = True
        self._progress = (0, len(paths))
        self.notify()
        last_notified = time.monotonic()

        def on_progress(done: int, total: int) -> None:
            """读取标签的进度回调：按时间节流通知，读完那一刻一定通知。"""
            nonlocal last_notified
            self._progress = (done, total)
            now = time.monotonic()
            if now - last_notified >= _PROGRESS_NOTIFY_INTERVAL or done >= total:
                last_notified = now
                self.notify()

        try:
            tags = await self._service.read_tags(paths, progress=on_progress)
        except asyncio.CancelledError:
            self._scanning = False
            self.notify()
            raise
        self._items = [self._build_item(path, tags[path]) for path in paths]
        self._scanning = False
        self._refresh_states()
        self.notify()

    @staticmethod
    def _build_item(path: Path, tags: AudioTags) -> RenameItem:
        """按标签与命名规则生成一行改名项。"""
        suggestion = propose_name(tags, path.suffix)
        if suggestion:
            return RenameItem(source=path, suggestion=suggestion, new_name=suggestion)
        hint = f"标签不可用：{tags.error}" if tags.error else "缺少歌手或歌名标签"
        return RenameItem(
            source=path, suggestion=path.name, new_name=path.name, hint=hint
        )

    # ── 行状态判定 ──────────────────────────────────────────

    def _refresh_states(self) -> None:
        """按当前文件名 / 新名称整体重算每一行的状态（一次遍历 + 每行一次存在性检查）。"""
        claims: dict[str, int] = {}
        for item in self._items:
            if validate_new_name(item.new_name, suffix=item.source.suffix):
                continue
            if item.new_name == item.current_name:
                continue
            key = os.path.normcase(str(item.source.with_name(item.new_name)))
            claims[key] = claims.get(key, 0) + 1
        for item in self._items:
            item.state, item.note = self._classify(item, claims)

    @staticmethod
    def _classify(
        item: RenameItem, claims: Mapping[str, int]
    ) -> tuple[RenameState, str]:
        """判定一行的状态与原因。

        Args:
            item: 改名项。
            claims: 目标路径（规范化后）→ 占用它的行数。

        Returns:
            状态与原因文案。
        """
        error = validate_new_name(item.new_name, suffix=item.source.suffix)
        if error:
            return RenameState.CONFLICT, error
        if item.new_name == item.current_name:
            return RenameState.UNCHANGED, ""
        target = item.source.with_name(item.new_name)
        if claims.get(os.path.normcase(str(target)), 0) > 1:
            return RenameState.CONFLICT, "与其它文件的新名称相同"
        same_file = os.path.normcase(str(target)) == os.path.normcase(str(item.source))
        if not same_file and target.exists():
            return RenameState.CONFLICT, "目标文件已存在"
        return RenameState.PENDING, ""

    # ── 人工修改 ────────────────────────────────────────────

    def set_new_name(self, index: int, text: str) -> None:
        """人工修改某一行的新名称；随即重算全部行状态并清掉上一次的结果摘要。

        Args:
            index: 行号（与 :attr:`items` 对应）。
            text: 新的文件名文本。
        """
        if self.busy or not 0 <= index < len(self._items):
            return
        self._apply_text(index, text)

    def reset_suggestion(self, index: int) -> None:
        """把某一行恢复为命名规则给出的建议名。

        Args:
            index: 行号。
        """
        if self.busy or not 0 <= index < len(self._items):
            return
        self._apply_text(index, self._items[index].suggestion)

    def reset_all(self) -> None:
        """把所有被人工修改过的行恢复为建议名。"""
        if self.busy or not any(item.edited for item in self._items):
            return
        for index, item in enumerate(self._items):
            item.new_name = item.suggestion
        self._pinned.clear()
        self._report_text = ""
        self._report_failed = False
        self._refresh_states()
        self.notify()

    def _apply_text(self, index: int, text: str) -> None:
        """把第 ``index`` 行的新名称设为 ``text`` 并重算状态。"""
        item = self._items[index]
        if text == item.new_name:
            return
        if self._filter is not None and (
            item.state is self._filter or index in self._pinned
        ):
            self._pinned.add(index)  # 编辑中的行不因暂时冲突而从筛选里消失
        item.new_name = text
        self._report_text = ""
        self._report_failed = False
        self._refresh_states()
        self.notify()

    def report_problem(self, message: str) -> None:
        """展示一条由视图层捕获的提示（如系统文件夹对话框打开失败）。"""
        self._error = message
        self.notify()

    # ── 确认 ────────────────────────────────────────────────

    async def apply(self) -> None:
        """确认：把列表中待重命名 / 失败的行写入文件名。

        成功的行改为指向新路径并标记「已重命名」；失败的行保留原名并标注原因，
        可再次确认重试。
        """
        if not self.can_apply:
            return
        self._applying = True
        self._error = ""
        self.notify()
        try:
            results = await self._service.rename(self.plan)
        except Exception as error:  # noqa: BLE001 —— 文件系统异常不能把页面打挂
            self._applying = False
            self._error = f"重命名失败：{error}"
            self.notify()
            return
        self._applying = False
        self._settle(results)
        self._pinned.clear()
        if self._filter is not None and not any(
            item.state is self._filter for item in self._items
        ):
            self._filter = None  # 筛选下已无匹配行（如待重命名已全部完成）：回到「总计」
        self.notify()

    def _settle(self, results: list[RenameResult]) -> None:
        """把改名结果写回各行并生成结果摘要。"""
        by_source = {result.source: result for result in results}
        renamed = 0
        failed = 0
        for item in self._items:
            result = by_source.get(item.source)
            if result is None:
                continue
            if result.ok:
                item.source = result.target
                item.suggestion = item.new_name
                item.state = RenameState.DONE
                item.note = ""
                item.hint = ""
                renamed += 1
            else:
                item.state = RenameState.FAILED
                item.note = result.error or "重命名失败"
                failed += 1
        self._report_failed = failed > 0
        if failed:
            self._report_text = (
                f"已重命名 {renamed} 个文件，失败 {failed} 个（原因见对应行），可再次确认重试。"
            )
        else:
            self._report_text = f"已重命名 {renamed} 个文件。"


__all__ = ["AudioRenameViewModel"]