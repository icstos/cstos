"""音频格式转换视图模型。

持有表单参数、转换计划（每个源文件 → 输出文件及其状态）与批量运行状态。
转换计划在输入或参数变化时重建：已有的输出会被预先标记为「跳过」，让用户在
点「开始」之前就看到会发生什么。真正的转换由 :meth:`start` 异步执行，
视图通过 ``page.run_task(vm.start)`` 调度，并通过取消该任务来中止。

本层是纯 Python：不引用任何 UI 组件，也不操作页面。
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Sequence
from pathlib import Path

from cstos.models import (
    AUDIO_DEFAULT_SOURCE,
    AUDIO_DEFAULT_TARGET,
    COVER_QUALITY_MAX,
    COVER_QUALITY_MIN,
    DEFAULT_COVER_QUALITY,
    AudioConversionOptions,
    BitrateMode,
    ConversionOutcome,
    ConversionTask,
    InputMode,
    RunState,
    TaskState,
)
from cstos.service.audio_conversion import (
    AudioConversionService,
    normalize_format,
    supports_bitrate_mode,
    supports_cover,
    supports_faststart,
)
from cstos.viewmodel.base import ViewModel

_MISSING_FFMPEG = (
    "未检测到 FFmpeg：请安装 FFmpeg 并加入 PATH，或设置环境变量 CSTOS_FFMPEG。"
)


def format_size(size: int) -> str:
    """字节数 → 人类可读体积（1024 进位，如 ``12.4 MB``）。

    Args:
        size: 字节数。

    Returns:
        带单位的体积文本。
    """
    value = float(max(size, 0))
    if value < 1024:
        return f"{int(value)} B"
    for unit in ("KB", "MB", "GB"):
        value /= 1024
        if value < 1024 or unit == "GB":
            return f"{value:.1f} {unit}"
    return f"{value:.1f} GB"


class AudioConversionViewModel(ViewModel):
    """音频 › 格式转换页的状态与行为。

    Args:
        service: 音频转换业务服务。
    """

    def __init__(self, service: AudioConversionService) -> None:
        super().__init__()
        self._service = service
        # ── 表单参数（默认值即 FLAC → M4A 高品质小体积、保证封面写入预设）──
        self._source_format = AUDIO_DEFAULT_SOURCE
        self._target_format = AUDIO_DEFAULT_TARGET
        self._save_to_input_folder = True
        self._output_dir = ""
        self._overwrite = False
        self._faststart = True
        self._bitrate_mode = BitrateMode.VBR
        self._cover_quality = DEFAULT_COVER_QUALITY
        # ── 输入来源 ──
        self._input_mode = InputMode.FILES
        self._files: list[Path] = []
        self._folder: Path | None = None
        self._folder_sources: tuple[Path, ...] = ()
        # ── 计划与运行状态 ──
        self._tasks: list[ConversionTask] = []
        self._run_state = RunState.IDLE
        self._error = ""
        self._elapsed = 0.0

    # ── 只读状态 ────────────────────────────────────────────

    @property
    def source_format(self) -> str:
        """待转换格式（文件夹扫描与文件筛选使用的扩展名）。"""
        return self._source_format

    @property
    def target_format(self) -> str:
        """输出格式。"""
        return self._target_format

    @property
    def output_dir(self) -> str:
        """自定义输出路径文本；「保存至输入文件夹」开启时不生效。"""
        return self._output_dir

    @property
    def save_to_input_folder(self) -> bool:
        """是否「保存至输入文件夹」（默认开启）：输出到源文件所在目录。"""
        return self._save_to_input_folder

    @property
    def overwrite(self) -> bool:
        """是否自动覆盖已存在的输出文件。"""
        return self._overwrite

    @property
    def faststart(self) -> bool:
        """是否把元数据前置。"""
        return self._faststart

    @property
    def bitrate_mode(self) -> BitrateMode:
        """AAC 码率策略：VBR 均衡（默认）/ CBR 192 kbps。"""
        return self._bitrate_mode

    @property
    def cover_quality(self) -> int:
        """封面 JPEG 质量（3–5，越小画质越高）。"""
        return self._cover_quality

    @property
    def input_mode(self) -> InputMode:
        """当前输入方式：文件 / 文件夹。"""
        return self._input_mode

    @property
    def files(self) -> tuple[Path, ...]:
        """已选择的文件。"""
        return tuple(self._files)

    @property
    def folder(self) -> Path | None:
        """已选择的文件夹；未选择为 ``None``。"""
        return self._folder

    @property
    def folder_count(self) -> int:
        """文件夹中扫描到的待转换文件数。"""
        return len(self._folder_sources)

    @property
    def tasks(self) -> tuple[ConversionTask, ...]:
        """转换计划 / 结果列表（只读视图）。"""
        return tuple(self._tasks)

    @property
    def run_state(self) -> RunState:
        """批次运行状态。"""
        return self._run_state

    @property
    def is_running(self) -> bool:
        """是否正在转换。"""
        return self._run_state is RunState.RUNNING

    @property
    def has_result(self) -> bool:
        """本批次是否已结束（完成或取消）。"""
        return self._run_state in (RunState.DONE, RunState.CANCELLED)

    @property
    def error(self) -> str:
        """最近一次表单校验或对话框失败提示；无提示为空串。"""
        return self._error

    @property
    def elapsed(self) -> float:
        """本批次已用时间（秒）。"""
        return self._elapsed

    @property
    def ffmpeg_path(self) -> str | None:
        """本机 FFmpeg 路径；未检测到为 ``None``。"""
        return self._service.ffmpeg_path

    @property
    def options(self) -> AudioConversionOptions:
        """当前表单对应的不可变参数集合。"""
        return AudioConversionOptions(
            source_format=self._source_format,
            target_format=self._target_format,
            output_dir="" if self._save_to_input_folder else self._output_dir,
            overwrite=self._overwrite,
            faststart=self._faststart,
            bitrate_mode=self._bitrate_mode,
            cover_quality=self._cover_quality,
        )

    # ── 联动可编辑性（视图据此禁用不生效的控件）──────────────

    @property
    def bitrate_mode_enabled(self) -> bool:
        """「码率策略」是否可用：仅 M4A（AAC）目标可切换 CBR / VBR。"""
        return supports_bitrate_mode(self._target_format)

    @property
    def cover_controls_enabled(self) -> bool:
        """封面处理是否可用：目标格式需支持封面（WAV 不支持）。"""
        return supports_cover(self._target_format)

    @property
    def faststart_enabled(self) -> bool:
        """「元数据前置」是否可用：仅 M4A 容器支持。"""
        return supports_faststart(self._target_format)

    # ── 统计 ────────────────────────────────────────────────

    def _count(self, state: TaskState) -> int:
        return sum(1 for task in self._tasks if task.state is state)

    @property
    def total_count(self) -> int:
        """计划中的任务总数。"""
        return len(self._tasks)

    @property
    def done_count(self) -> int:
        """转换成功的文件数。"""
        return self._count(TaskState.DONE)

    @property
    def failed_count(self) -> int:
        """转换失败的文件数。"""
        return self._count(TaskState.FAILED)

    @property
    def skipped_count(self) -> int:
        """计划阶段即被跳过的文件数。"""
        return self._count(TaskState.SKIPPED)

    @property
    def cancelled_count(self) -> int:
        """因取消而未处理的文件数。"""
        return self._count(TaskState.CANCELLED)

    @property
    def actionable_count(self) -> int:
        """真正需要执行的任务数（不含计划阶段就跳过的）。"""
        return self.total_count - self.skipped_count

    @property
    def resolved_count(self) -> int:
        """已出结果的任务数（完成 + 失败 + 取消）。"""
        return self.done_count + self.failed_count + self.cancelled_count

    @property
    def progress(self) -> float:
        """可执行任务的完成比例（0–1）；无可执行任务时为 0。"""
        if self.actionable_count <= 0:
            return 0.0
        return min(1.0, self.resolved_count / self.actionable_count)

    @property
    def output_ready(self) -> bool:
        """输出位置是否已确定：「保存至输入文件夹」开启，或已给出输出目录。"""
        return self._save_to_input_folder or self._output_directory() is not None

    @property
    def output_target_text(self) -> str:
        """输出位置的人类可读描述（实际输出目录，或「源文件所在目录」）。"""
        if self._save_to_input_folder:
            if self._input_mode is InputMode.FOLDER and self._folder is not None:
                return f"{self._folder}（输入文件夹）"
            return "源文件所在目录（输入文件夹）"
        directory = self._output_directory()
        return str(directory) if directory is not None else "未指定输出路径"

    @property
    def empty_plan_hint(self) -> str:
        """转换计划为空时的引导文案（区分「未选输入」与「未指定输出目录」）。"""
        if not self.output_ready:
            return (
                "未勾选「保存至输入文件夹」：请先选择或填写输出路径，"
                "转换计划会立即出现在这里。"
            )
        return "选择文件或文件夹后，这里会列出每个文件的输出位置与转换结果。"

    # ── 表单变更 ────────────────────────────────────────────

    def set_source_format(self, value: str) -> None:
        """切换待转换格式；文件夹输入会按新格式重新扫描，已选文件按扩展名过滤。"""
        fmt = normalize_format(value)
        if self.is_running or fmt == self._source_format:
            return
        self._source_format = fmt
        if self._input_mode is InputMode.FOLDER and self._folder is not None:
            self._folder_sources = self._service.scan(self._folder, fmt)
        suffix = f".{fmt}"
        self._files = [path for path in self._files if path.suffix.lower() == suffix]
        self._replan()
        self.notify()

    def set_target_format(self, value: str) -> None:
        """切换输出格式。"""
        fmt = normalize_format(value)
        if self.is_running or fmt == self._target_format:
            return
        self._target_format = fmt
        self._replan()
        self.notify()

    def set_save_to_input_folder(self, value: bool) -> None:
        """切换「保存至输入文件夹」：开启时输出到源文件所在目录，忽略自定义路径。"""
        if self.is_running or bool(value) == self._save_to_input_folder:
            return
        self._save_to_input_folder = bool(value)
        self._replan()
        self.notify()

    def set_output_dir(self, text: str) -> None:
        """修改自定义输出路径；填写了路径即视为不再「保存至输入文件夹」。"""
        if self.is_running:
            return
        typed_directory = bool(text.strip())
        switched = typed_directory and self._save_to_input_folder
        if text == self._output_dir and not switched:
            return
        self._output_dir = text
        if switched:
            self._save_to_input_folder = False
        self._replan()
        self.notify()

    def set_overwrite(self, value: bool) -> None:
        """切换「自动覆盖输出文件」。"""
        if self.is_running or bool(value) == self._overwrite:
            return
        self._overwrite = bool(value)
        self._replan()
        self.notify()

    def set_faststart(self, value: bool) -> None:
        """切换「元数据前置」。"""
        if self.is_running or bool(value) == self._faststart:
            return
        self._faststart = bool(value)
        self._replan()
        self.notify()

    def set_bitrate_mode(self, mode: BitrateMode) -> None:
        """切换 AAC 码率策略：VBR 均衡（默认）/ CBR 192 kbps。"""
        if self.is_running or mode is self._bitrate_mode:
            return
        self._bitrate_mode = mode
        self._replan()
        self.notify()

    def set_cover_quality(self, value: float | None) -> None:
        """设置封面质量：None 回落默认值，数值收敛到 3–5 的整数。"""
        if self.is_running:
            return
        quality = (
            DEFAULT_COVER_QUALITY
            if value is None
            else min(COVER_QUALITY_MAX, max(COVER_QUALITY_MIN, int(value)))
        )
        if quality == self._cover_quality:
            return
        self._cover_quality = quality
        self._replan()
        self.notify()

    def set_input_mode(self, mode: InputMode) -> None:
        """在「文件 / 文件夹」两种输入方式间切换（各自的已选结果保留）。"""
        if self.is_running or mode is self._input_mode:
            return
        self._input_mode = mode
        self._replan()
        self.notify()

    # ── 输入选择 ────────────────────────────────────────────

    def set_files(self, paths: Sequence[str | Path]) -> None:
        """替换已选文件列表（去重，保留选择顺序），并切到「文件」方式。"""
        if self.is_running:
            return
        resolved: list[Path] = []
        seen: set[Path] = set()
        for raw in paths:
            path = Path(raw).expanduser().resolve()
            if path not in seen:
                seen.add(path)
                resolved.append(path)
        if resolved == self._files and self._input_mode is InputMode.FILES:
            return
        self._files = resolved
        self._input_mode = InputMode.FILES
        self._replan()
        self.notify()

    def remove_file(self, path: Path) -> None:
        """从已选文件里移除一个。"""
        if self.is_running or path not in self._files:
            return
        self._files = [item for item in self._files if item != path]
        self._replan()
        self.notify()

    def clear_files(self) -> None:
        """清空已选文件。"""
        if self.is_running or not self._files:
            return
        self._files = []
        self._replan()
        self.notify()

    def set_folder(self, folder: str | Path | None) -> None:
        """选择（或清除）要扫描的文件夹，按当前待转换格式立即扫描。"""
        if self.is_running:
            return
        resolved = Path(folder).expanduser().resolve() if folder else None
        if resolved == self._folder and self._input_mode is InputMode.FOLDER:
            return
        self._folder = resolved
        self._input_mode = InputMode.FOLDER
        self._folder_sources = (
            self._service.scan(resolved, self._source_format) if resolved else ()
        )
        self._replan()
        self.notify()

    def report_problem(self, message: str) -> None:
        """展示一条由视图层捕获的提示（如系统文件对话框打开失败）。"""
        self._error = message
        self.notify()

    # ── 计划 ────────────────────────────────────────────────

    def command_preview(self) -> str:
        """当前参数下的命令行预览：取首个任务的文件，未选文件时用示例文件名。"""
        if self._tasks:
            source, output = self._tasks[0].source, self._tasks[0].output
        else:
            source = Path(f"输入.{self._source_format}")
            output = Path(f"输入.{self._target_format}")
        return self._service.command_preview(source, output, self.options)

    def _sources(self) -> tuple[Path, ...]:
        """当前输入方式下的源文件列表。"""
        if self._input_mode is InputMode.FOLDER:
            return self._folder_sources
        return tuple(self._files)

    def _output_directory(self) -> Path | None:
        """生效的输出目录绝对路径；「保存至输入文件夹」或未填写时为 ``None``。"""
        if self._save_to_input_folder:
            return None
        text = self._output_dir.strip().strip('"').strip("'")
        if not text:
            return None
        directory = Path(text).expanduser()
        return directory if directory.is_absolute() else Path.cwd() / directory

    def _replan(self) -> None:
        """按当前输入与参数重建任务列表（重置为计划态）。

        会在启动前就判定并标注三类跳过：输出与源文件相同、同一批次内输出路径
        冲突、目标已存在且未开启覆盖。
        """
        self._run_state = RunState.IDLE
        self._elapsed = 0.0
        self._error = ""
        if not self.output_ready:
            self._tasks = []  # 未指定输出目录：不给出自相矛盾的计划
            return
        options = self.options
        root = self._folder if self._input_mode is InputMode.FOLDER else None
        tasks: list[ConversionTask] = []
        claimed: set[Path] = set()
        for source in self._sources():
            output = self._service.resolve_output(source, options, root=root)
            note = ""
            if output == source:
                note = "输出与源文件相同"
            elif output in claimed:
                note = "与前面的文件输出到同一路径"
            elif output.exists() and not options.overwrite:
                note = "目标已存在，未开启覆盖"
            if note:
                tasks.append(
                    ConversionTask(
                        source=source,
                        output=output,
                        state=TaskState.SKIPPED,
                        note=note,
                    )
                )
            else:
                tasks.append(ConversionTask(source=source, output=output))
            claimed.add(output)
        self._tasks = tasks

    # ── 异步执行 ────────────────────────────────────────────

    def _validate(self) -> str:
        """开始前的检查；返回空串表示可以开始。"""
        if not self._service.available:
            return _MISSING_FFMPEG
        sources = self._sources()
        if not sources:
            if self._input_mode is InputMode.FOLDER:
                return f"所选文件夹中没有 .{self._source_format} 音频文件。"
            return "请先选择要转换的音频文件。"
        missing = next((path for path in sources if not path.is_file()), None)
        if missing is not None:
            return f"源文件不存在或已被移动：{missing.name}"
        if not self.output_ready:
            return "请先选择或填写输出路径，或勾选「保存至输入文件夹」。"
        directory = self._output_directory()
        if directory is not None and directory.exists() and not directory.is_dir():
            return f"输出路径不是文件夹：{directory}"
        return ""

    async def start(self) -> None:
        """异步执行全部待转换任务；由视图用 ``page.run_task`` 调度。

        校验失败时只设置 :attr:`error` 并返回。任务被取消时把未完成的任务
        标记为「已取消」，状态落到 :attr:`RunState.CANCELLED`。
        """
        if self.is_running:
            return
        self._error = self._validate()
        if self._error:
            self.notify()
            return
        if not any(task.state is TaskState.WAITING for task in self._tasks):
            self._error = "没有可转换的任务：目标均已存在或与源文件相同。"
            self.notify()
            return
        directory = self._output_directory()
        if directory is not None:
            try:
                directory.mkdir(parents=True, exist_ok=True)
            except OSError as error:
                self._error = f"无法创建输出目录：{error}"
                self.notify()
                return

        self._run_state = RunState.RUNNING
        self._elapsed = 0.0
        started_at = time.perf_counter()
        options = self.options
        try:
            for task in self._tasks:
                if task.state is not TaskState.WAITING:
                    continue
                task.state = TaskState.RUNNING
                task.note = ""
                self.notify()
                try:
                    outcome = await self._service.convert(
                        task.source, task.output, options
                    )
                except Exception as error:  # noqa: BLE001 —— 单任务异常不能拖垮整批
                    task.state = TaskState.FAILED
                    task.note = f"转换异常：{error}"
                    self.notify()
                    continue
                if outcome.ok:
                    task.state = TaskState.DONE
                    task.note = self._done_note(task, outcome)
                else:
                    task.state = TaskState.FAILED
                    task.note = outcome.error or "转换失败"
                self.notify()
        except asyncio.CancelledError:
            for task in self._tasks:
                if task.state in (TaskState.WAITING, TaskState.RUNNING):
                    task.state = TaskState.CANCELLED
                    task.note = "已取消"
            self._elapsed = time.perf_counter() - started_at
            self._run_state = RunState.CANCELLED
            self.notify()
            return
        self._elapsed = time.perf_counter() - started_at
        self._run_state = RunState.DONE
        self.notify()

    @staticmethod
    def _done_note(task: ConversionTask, outcome: ConversionOutcome) -> str:
        """成功任务的说明：体积变化 + 封面校验结果。

        封面校验（:attr:`ConversionOutcome.cover_written`）是对输出文件的实际检查：
        要求写封面且确实写入时标注「封面 ✓」，要求写却没检出时明确提醒。
        """
        try:
            source_size = task.source.stat().st_size
        except OSError:
            source_size = 0
        output_size = outcome.output_size
        if output_size <= 0:
            parts = ["已完成"]
        elif source_size > output_size:
            saved = 1 - output_size / source_size
            parts = [f"{format_size(output_size)}，比源文件小 {saved:.0%}"]
        else:
            parts = [format_size(output_size)]
        if outcome.cover_written is True:
            parts.append("封面 ✓")
        elif outcome.cover_written is False:
            parts.append("未检出封面")
        return " · ".join(parts)


__all__ = ["AudioConversionViewModel", "format_size"]