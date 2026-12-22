"""音频格式转换的领域数据：可选格式、参数集合、任务与结果。

只描述「有哪些格式、默认参数是什么、一个任务长什么样」，
不含 FFmpeg 参数构造（属于业务层）也不做任何 IO。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

AUDIO_SOURCE_FORMATS: tuple[str, ...] = (
    "flac",
    "wav",
    "aiff",
    "ape",
    "alac",
    "wv",
    "m4a",
    "mp3",
    "ogg",
    "opus",
    "aac",
    "wma",
)
"""「待转换格式」可选值：用于筛选可选文件与扫描文件夹。"""

AUDIO_TARGET_FORMATS: tuple[str, ...] = ("m4a", "mp3", "flac", "wav")
"""「输出格式」可选值：每一种在业务层都有对应的编码预设。"""

AUDIO_DEFAULT_SOURCE = "flac"
"""默认待转换格式：FLAC（无损，体积大）。"""

AUDIO_DEFAULT_TARGET = "m4a"
"""默认输出格式：M4A（AAC 高音质、小体积）。"""

COVER_QUALITY_MIN = 3
COVER_QUALITY_MAX = 5
DEFAULT_COVER_QUALITY = 4
"""封面 JPEG 质量（FFmpeg ``-q:v``）：3–5 为自定义范围，数值越小画质越高；默认 4 视觉无损、体积最优。"""

COVER_MAX_SIDE = 1000
"""封面长边上限（像素）：等比缩放，小于该尺寸则保留原图。"""

AAC_CBR_BITRATE = "192k"
"""AAC 恒定码率（CBR）策略的码率：192 kbps（可选，默认是 VBR 均衡）。"""

AAC_VBR_QUALITY = 1.1
"""AAC 可变码率（VBR）的质量刻度（FFmpeg 原生 AAC 的 ``-q:a``，实测平均约 160–200 kbps）。

注意：原生 AAC 编码器的 ``-q:a`` 刻度与 LAME 不同（合理区间约 0.1–2），
``-q:a 3.5`` 实测约 390 kbps，并不落在「160–200 kbps」目标区间。
"""

AAC_CUTOFF_HZ = 20000
"""AAC 截止频率（Hz）：限制在人耳听觉上限 20 kHz，把码率集中到可听频段。"""


class BitrateMode(StrEnum):
    """AAC 码率策略（仅 M4A 目标生效，二选一）。"""

    CBR = "cbr"
    """恒定码率 192 kbps：``-b:a 192k``，音质与体积可预期。"""

    VBR = "vbr"
    """可变码率（默认）：``-q:a 1.1``（平均约 160–200 kbps），音质与体积更均衡。"""


@dataclass(frozen=True, slots=True)
class AudioConversionOptions:
    """一次音频转换的全部参数。

    默认值即「FLAC → M4A，小体积高音质，保证封面写入」预设：AAC（码率默认 VBR 均衡，
    平均约 160–200 kbps），封面统一转为标准 4:2:0 JPEG 并标记为专辑封面，元数据前置。

    封面没有开关：只要目标容器支持（WAV 不支持），就一律把源封面转码为
    标准 4:2:0 baseline JPEG 并标记为专辑封面（源文件没有封面时自动跳过）。
    三条联动规则（由业务层落实）：

    * 码率策略只对 M4A（AAC）生效：VBR ``-q:a``（默认）/ CBR ``-b:a 192k``；
    * 封面质量等级只影响 JPEG 封面的 ``-q:v``（自定义范围 3–5）；
    * 元数据前置只对 M4A 容器生效。

    Attributes:
        source_format: 待转换格式（决定文件夹扫描的扩展名）。
        target_format: 输出格式（决定编码预设与输出扩展名）。
        output_dir: 输出目录；空串表示输出到源文件所在目录（界面上「保存至输入文件夹」
            勾选时即传空串）。
        overwrite: 是否自动覆盖已存在的输出文件。
        faststart: 是否把元数据前置（``+faststart``，仅 M4A）。
        bitrate_mode: AAC 码率策略（默认 :attr:`BitrateMode.VBR`）。
        cover_quality: 封面 JPEG 质量（3–5，越小画质越高；默认 4）。
    """

    source_format: str = AUDIO_DEFAULT_SOURCE
    target_format: str = AUDIO_DEFAULT_TARGET
    output_dir: str = ""
    overwrite: bool = False
    faststart: bool = True
    bitrate_mode: BitrateMode = BitrateMode.VBR
    cover_quality: int = DEFAULT_COVER_QUALITY


class InputMode(StrEnum):
    """输入方式：挑文件，还是扫描整个文件夹。"""

    FILES = "files"
    FOLDER = "folder"


class TaskState(StrEnum):
    """单个转换任务的生命周期状态。"""

    WAITING = "waiting"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    SKIPPED = "skipped"
    CANCELLED = "cancelled"


class RunState(StrEnum):
    """一批转换任务的运行状态。"""

    IDLE = "idle"
    RUNNING = "running"
    DONE = "done"
    CANCELLED = "cancelled"


@dataclass(slots=True)
class ConversionTask:
    """一个转换任务：源文件、输出文件与当前状态。

    Attributes:
        source: 源音频文件（绝对路径）。
        output: 目标输出文件（绝对路径）。
        state: 当前状态。
        note: 补充说明：跳过原因、失败原因或成功后的体积变化。
    """

    source: Path
    output: Path
    state: TaskState = TaskState.WAITING
    note: str = ""


@dataclass(frozen=True, slots=True)
class ConversionOutcome:
    """单个任务执行完的结果。

    Attributes:
        ok: 是否成功产出输出文件。
        error: 失败原因（一行可展示的文本）；成功时为空串。
        output_size: 输出文件字节数；失败时为 0。
        cover_written: 封面写入的校验结果：``True`` 输出里检测到封面；
            ``False`` 要求写封面但输出里没有；``None`` 不适用（不写封面或不支持）。
    """

    ok: bool
    error: str = ""
    output_size: int = 0
    cover_written: bool | None = None


__all__ = [
    "AAC_CBR_BITRATE",
    "AAC_CUTOFF_HZ",
    "AAC_VBR_QUALITY",
    "AUDIO_DEFAULT_SOURCE",
    "AUDIO_DEFAULT_TARGET",
    "AUDIO_SOURCE_FORMATS",
    "AUDIO_TARGET_FORMATS",
    "COVER_MAX_SIDE",
    "COVER_QUALITY_MAX",
    "COVER_QUALITY_MIN",
    "DEFAULT_COVER_QUALITY",
    "AudioConversionOptions",
    "BitrateMode",
    "ConversionOutcome",
    "ConversionTask",
    "InputMode",
    "RunState",
    "TaskState",
]