"""音频格式转换：把表单参数翻译为 FFmpeg 参数，并异步批量执行。

分成两层：

* **纯函数**（:func:`build_arguments` / :func:`resolve_output` / :func:`scan_sources`
  / :func:`format_arguments`）—— 输入确定、输出确定，可直接单元测试与人工复算；
* **服务**（:class:`AudioConversionService`）—— 只依赖
  :class:`~infra.protocols.MediaConverter` 抽象，负责调度单个任务的执行、
  把失败收敛成一行原因，并保证失败/取消时不留下残缺输出。
"""

from __future__ import annotations

import asyncio
import os
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from cstos.infra.protocols import CommandResult, MediaConverter
from cstos.models.media import (
    AAC_CBR_BITRATE,
    AAC_CUTOFF_HZ,
    AAC_VBR_QUALITY,
    COVER_MAX_SIDE,
    AudioConversionOptions,
    BitrateMode,
    ConversionOutcome,
)

_FALLBACK_EXECUTABLE = "ffmpeg"
_MAX_ERROR_LENGTH = 200

_AAC_ENCODER: tuple[str, ...] = (
    "-c:a",
    "aac",
    "-profile:a",
    "aac_low",
    "-aac_coder",
    "twoloop",
)
"""原生 FFmpeg AAC 编码器的最优配置：AAC-LC 规格 + 双循环最优编码。"""

_OTHER_ENCODERS: dict[str, tuple[str, ...]] = {
    # LAME VBR q2：约 190 kbps 的可变码率，兼容性最好
    "mp3": ("-c:a", "libmp3lame", "-q:a", "2"),
    # 无损压缩，压缩级别取默认的 5
    "flac": ("-c:a", "flac"),
    # 未压缩 PCM
    "wav": ("-c:a", "pcm_s16le"),
}
"""M4A（AAC）以外目标的固定音频编码参数。"""

_COVER_SCALE_FILTER = (
    f"scale='min({COVER_MAX_SIDE},iw)':'min({COVER_MAX_SIDE},ih)'"
    ":force_original_aspect_ratio=decrease"
)
"""封面缩放滤镜：长边最大 1000px，等比缩小，小于该尺寸则保持原样。"""


@dataclass(frozen=True, slots=True)
class _FormatPreset:
    """目标格式的容器能力。

    Attributes:
        supports_cover: 容器能否携带封面（视频流）；不能时输出加 ``-vn``。
        supports_faststart: 是否支持 ``-movflags +faststart``（仅 MP4 系容器）。
        supports_bitrate_mode: 是否支持在「CBR 192k / VBR 均衡」间切换（仅 AAC）。
    """

    supports_cover: bool = True
    supports_faststart: bool = False
    supports_bitrate_mode: bool = False


_PRESETS: dict[str, _FormatPreset] = {
    "m4a": _FormatPreset(
        supports_cover=True, supports_faststart=True, supports_bitrate_mode=True
    ),
    "mp3": _FormatPreset(),
    "flac": _FormatPreset(),
    # WAV 容器不支持封面流
    "wav": _FormatPreset(supports_cover=False),
}


def normalize_format(value: str) -> str:
    """格式名归一：去空白、去前导点、转小写（``" .M4A "`` → ``"m4a"``）。

    Args:
        value: 用户或配置给出的格式名。

    Returns:
        归一后的格式名。
    """
    return value.strip().lstrip(".").lower()


def supports_cover(target_format: str) -> bool:
    """该输出格式是否支持封面。

    Args:
        target_format: 输出格式。

    Returns:
        支持返回 ``True``。
    """
    return _PRESETS[normalize_format(target_format)].supports_cover


def supports_faststart(target_format: str) -> bool:
    """该输出格式是否支持元数据前置（``+faststart``）。

    Args:
        target_format: 输出格式。

    Returns:
        支持返回 ``True``（当前仅 M4A）。
    """
    return _PRESETS[normalize_format(target_format)].supports_faststart


def supports_bitrate_mode(target_format: str) -> bool:
    """该输出格式是否支持切换 AAC 码率策略（当前仅 M4A）。

    Args:
        target_format: 输出格式。

    Returns:
        支持返回 ``True``。
    """
    return _PRESETS[normalize_format(target_format)].supports_bitrate_mode


def _audio_arguments(options: AudioConversionOptions) -> tuple[str, ...]:
    """按目标格式与码率策略给出音频编码参数。

    * M4A：原生 AAC 编码器 ``-c:a aac -profile:a aac_low -aac_coder twoloop``；
      码率默认 VBR ``-q:a 1.1``（实测平均约 160–200 kbps），可切到 CBR ``-b:a 192k``；
      再统一加 ``-cutoff 20000`` 把码率集中到 20 kHz 可听频段。
    * 其余格式（MP3 / FLAC / WAV）：固定编码参数，不随码率策略变化。
    """
    target = normalize_format(options.target_format)
    if target != "m4a":
        return _OTHER_ENCODERS[target]
    if options.bitrate_mode is BitrateMode.VBR:
        rate: tuple[str, ...] = ("-q:a", f"{AAC_VBR_QUALITY:g}")
    else:
        rate = ("-b:a", AAC_CBR_BITRATE)
    return (*_AAC_ENCODER, *rate, "-cutoff", str(AAC_CUTOFF_HZ))


def _cover_arguments(options: AudioConversionOptions) -> tuple[str, ...]:
    """封面的编码、缩放与标记参数（调用方保证此时目标容器支持封面）。

    * ``-c:v mjpeg -q:v N``：把源封面统一转码为 JPEG（M4A 标准兼容封面格式），
      质量默认 4（自定义范围 3–5，越小画质越高）；
    * ``-pix_fmt yuvj420p`` + ``-vf scale=…``：强制标准 4:2:0 像素格式（解决车载 /
      老设备兼容问题，顺带避开 MJPG 编码器 4:4:4 写出 1×2 采样因子、Apple 解码器
      拒绘的坑），并把长边等比缩到最多 1000px（小于则保持原图）；
    * ``-disposition:v:0 attached_pic``：把封面流标记为专辑附件图（缺失该标记时
      M4A 播放器不会把封面当成专辑封面显示）。
    """
    return (
        "-c:v",
        "mjpeg",
        "-q:v",
        str(options.cover_quality),
        "-pix_fmt",
        "yuvj420p",
        "-vf",
        _COVER_SCALE_FILTER,
        "-disposition:v:0",
        "attached_pic",
    )


def build_arguments(
    source: Path,
    output: Path,
    options: AudioConversionOptions,
) -> tuple[str, ...]:
    """构造一次转换的 FFmpeg 参数（不含可执行文件路径）。

    参数形状（以默认的 FLAC → M4A 为例）::

        -hide_banner -loglevel error -nostdin -n -i in.flac
        -map 0:a:0 -map_metadata 0 -c:a aac -profile:a aac_low
        -aac_coder twoloop -b:a 192k -cutoff 20000
        -map 0:v:0? -c:v mjpeg -q:v 4 -pix_fmt yuvj420p
        -vf "scale='min(1000,iw)':'min(1000,ih)':force_original_aspect_ratio=decrease"
        -disposition:v:0 attached_pic -movflags +faststart -threads 0 out.m4a

    要点：

    * ``-map 0:a:0`` 取第一条音频流；``-map 0:v:0?`` 的问号表示「没有封面流也不报错」；
    * 只要目标容器支持封面，就一律把源封面转成标准 4:2:0 JPEG 并标记为专辑封面
      （WAV 不支持封面，只加 ``-vn``）；
    * ``-map_metadata 0`` 显式带上源文件的标签（标题/歌手/专辑等）；
    * ``-threads 0`` 让 FFmpeg 自动用满全部 CPU 核心；``-nostdin`` 防止后台进程抢占终端输入。

    返回的是 **argv 列表**（不经过 shell），所以路径不加引号：中文、空格、特殊字符
    都能原样到达 FFmpeg；给用户看的命令行文本由 :func:`format_arguments` 负责加双引号。

    Args:
        source: 源音频文件。
        output: 输出文件（扩展名决定封装格式）。
        options: 转换参数。

    Returns:
        可直接交给 FFmpeg 的参数元组。
    """
    preset = _PRESETS[normalize_format(options.target_format)]
    arguments: list[str] = ["-hide_banner", "-loglevel", "error", "-nostdin"]
    arguments.append("-y" if options.overwrite else "-n")
    arguments += ["-i", str(source), "-map", "0:a:0", "-map_metadata", "0"]
    arguments += list(_audio_arguments(options))
    if preset.supports_cover:
        arguments += ["-map", "0:v:0?", *_cover_arguments(options)]
    else:
        arguments.append("-vn")
    if preset.supports_faststart and options.faststart:
        arguments += ["-movflags", "+faststart"]
    arguments += ["-threads", "0", str(output)]
    return tuple(arguments)


_SHELL_SPECIALS = frozenset(" \t\n\"'()&|<>^,;%!")
"""需要加双引号包裹的字符集合：空白、引号、括号、通配与重定向符等。"""


def _quote_path(path: str) -> str:
    """路径一律用双引号包裹（内部双引号按 shell 规则转义），兼容中文、空格与特殊字符。"""
    return '"' + path.replace('"', '\\"') + '"'


def _quote_token(token: str) -> str:
    """按需用双引号包裹一个普通参数；含空白、括号、引号等特殊字符时才加。"""
    if token and not any(char in _SHELL_SPECIALS for char in token):
        return token
    return '"' + token.replace('"', '\\"') + '"'


def format_arguments(arguments: Sequence[str]) -> str:
    """把参数列表渲染成一行可直接粘贴到命令行执行的文本。

    输入（``-i`` 之后的那个参数）与输出（最后一个参数）是路径，**一律用双引号
    包裹**，兼容中文、空格与特殊字符；其余参数仅在含空白、括号、引号等特殊字符时
    才加引号。

    Args:
        arguments: 含可执行文件名在内的参数列表。

    Returns:
        一行命令行文本。
    """
    tokens: list[str] = []
    last = len(arguments) - 1
    for index, argument in enumerate(arguments):
        is_path = last > 0 and (index == last or arguments[index - 1] == "-i")
        if is_path:
            tokens.append(_quote_path(argument))
        elif index == 0:
            tokens.append(argument if argument else '""')
        else:
            tokens.append(_quote_token(argument))
    return " ".join(tokens)


def _mp4_moov_bytes(data: bytes) -> bytes:
    """取出 MP4 顶层 ``moov`` 盒子的内容（不含头部）；找不到或文件不完整时返回空。"""
    offset, length = 0, len(data)
    while offset + 8 <= length:
        size = int.from_bytes(data[offset : offset + 4], "big")
        kind = data[offset + 4 : offset + 8]
        header = 8
        if size == 1:  # 64 位扩展长度
            if offset + 16 > length:
                return b""
            size = int.from_bytes(data[offset + 8 : offset + 16], "big")
            header = 16
        elif size == 0:  # 一直到文件尾
            size = length - offset
        if size < header:
            return b""
        if kind == b"moov":
            return data[offset + header : offset + size]
        offset += size
    return b""


def _id3v2_payload(data: bytes) -> bytes:
    """取出 MP3 开头 ID3v2 标签的载荷（不含 10 字节头）；没有标签时返回空。"""
    if len(data) < 10 or data[:3] != b"ID3":
        return b""
    size = (
        ((data[6] & 0x7F) << 21)
        | ((data[7] & 0x7F) << 14)
        | ((data[8] & 0x7F) << 7)
        | (data[9] & 0x7F)
    )
    return data[10 : 10 + size]


def _flac_has_picture(data: bytes) -> bool:
    """FLAC 元数据块里是否存在 PICTURE（类型 6）块。"""
    if data[:4] != b"fLaC":
        return False
    offset, length = 4, len(data)
    while offset + 4 <= length:
        header = data[offset]
        kind, size = header & 0x7F, int.from_bytes(data[offset + 1 : offset + 4], "big")
        if kind == 6 and size > 0:
            return True
        offset += 4 + size
        if header & 0x80:
            break
    return False


def has_embedded_cover(path: Path) -> bool:
    """文件是否真的带内嵌封面（只读文件本身，不调用外部程序）。

    约定：判定依据是**容器里实际存在的封面数据**，而非命令行参数：

    * MP4/M4A：``moov`` 里的 ``covr`` 原子（iTunes 风格专辑封面）；
    * MP3：开头 ID3v2 标签里的 ``APIC`` 帧；
    * FLAC：元数据块里的 ``PICTURE``（类型 6）；
    * 其它容器（如 WAV）不支持封面，一律返回 ``False``。

    文件不存在、不可读或结构不完整时返回 ``False``。
    """
    try:
        data = path.read_bytes()
    except OSError:
        return False
    suffix = path.suffix.lower()
    if suffix in {".m4a", ".mp4", ".m4b", ".mov"}:
        return b"covr" in _mp4_moov_bytes(data)
    if suffix == ".mp3":
        return b"APIC" in _id3v2_payload(data)
    if suffix == ".flac":
        return _flac_has_picture(data)
    return False



def scan_sources(folder: Path, source_format: str) -> tuple[Path, ...]:
    """递归扫描文件夹中指定扩展名的音频文件。

    扩展名不区分大小写；结果按路径排序，保证多次扫描顺序一致。

    Args:
        folder: 要扫描的文件夹。
        source_format: 待转换格式（扩展名，不带点）。

    Returns:
        命中文件的绝对路径元组；文件夹不存在时为空。
    """
    suffix = f".{normalize_format(source_format)}"
    if not folder.is_dir():
        return ()
    matches = (
        path.resolve()
        for path in folder.rglob("*")
        if path.is_file() and path.suffix.lower() == suffix
    )
    return tuple(sorted(matches))


def resolve_output(
    source: Path,
    options: AudioConversionOptions,
    *,
    root: Path | None = None,
) -> Path:
    """推导输出文件路径。

    * 未指定输出目录：与源文件同目录、同名，仅更换扩展名；
    * 指定输出目录 + 文件输入（``root`` 为 ``None``）：平铺到输出目录；
    * 指定输出目录 + 文件夹输入：在输出目录下保留相对子目录结构，
      避免多张专辑的同名曲目互相覆盖。

    Args:
        source: 源音频文件。
        options: 转换参数（使用 ``output_dir`` 与 ``target_format``）。
        root: 文件夹输入的根目录；文件输入传 ``None``。

    Returns:
        规范化的绝对输出路径。
    """
    filename = source.with_suffix(f".{normalize_format(options.target_format)}").name
    directory = options.output_dir.strip().strip('"').strip("'")
    if not directory:
        return source.with_name(filename)
    output_root = Path(directory).expanduser()
    if not output_root.is_absolute():
        output_root = Path.cwd() / output_root
    output_root = output_root.resolve()
    if root is None:
        return output_root / filename
    try:
        relative_dir = source.relative_to(root).parent
    except ValueError:
        relative_dir = Path()
    return output_root / relative_dir / filename


def _temporary_output(output: Path) -> Path:
    """同目录的临时输出路径。

    保留目标扩展名，FFmpeg 才能按扩展名选择封装格式；写入成功后再原子替换到
    最终路径，因此失败或取消不会留下残缺文件，也不会误伤已存在的同名文件。
    """
    token = uuid.uuid4().hex[:8]
    return output.with_name(f"{output.stem}.{token}.tmp{output.suffix}")


def _remove_file(path: Path) -> None:
    """尽力删除临时文件；删不掉也不影响主流程。"""
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def _short(text: str) -> str:
    """截断为单行短文本，避免超长报错撑破界面。"""
    line = " ".join(text.split())
    if len(line) <= _MAX_ERROR_LENGTH:
        return line
    return line[: _MAX_ERROR_LENGTH - 1] + "…"


def _describe_failure(result: CommandResult) -> str:
    """把 FFmpeg 的退出结果收敛成一行可展示的失败原因。"""
    lines = [line.strip() for line in result.stderr.splitlines() if line.strip()]
    if not lines:
        return f"FFmpeg 执行失败（退出码 {result.returncode}）"
    return _short(lines[-1])


class AudioConversionService:
    """音频转换用例：执行单个转换任务并汇总成 :class:`ConversionOutcome`。

    Args:
        converter: 本地媒体转换程序（FFmpeg）接口。
    """

    def __init__(self, converter: MediaConverter) -> None:
        self._converter = converter

    @property
    def ffmpeg_path(self) -> str | None:
        """本机 FFmpeg 路径；未检测到为 ``None``。"""
        return self._converter.executable

    @property
    def available(self) -> bool:
        """本机是否可用 FFmpeg。"""
        return self._converter.executable is not None

    def scan(self, folder: Path, source_format: str) -> tuple[Path, ...]:
        """扫描文件夹中指定格式的音频文件（见 :func:`scan_sources`）。"""
        return scan_sources(folder, source_format)

    def resolve_output(
        self,
        source: Path,
        options: AudioConversionOptions,
        *,
        root: Path | None = None,
    ) -> Path:
        """推导输出路径（见 :func:`resolve_output`）。"""
        return resolve_output(source, options, root=root)

    def command_preview(
        self,
        source: Path,
        output: Path,
        options: AudioConversionOptions,
    ) -> str:
        """当前参数下的完整命令行（含 FFmpeg 可执行文件名），供界面展示与核对。"""
        executable = self._converter.executable or _FALLBACK_EXECUTABLE
        return format_arguments((executable, *build_arguments(source, output, options)))

    async def convert(
        self,
        source: Path,
        output: Path,
        options: AudioConversionOptions,
    ) -> ConversionOutcome:
        """转换单个文件。

        输出先写入同目录临时文件，成功后再原子替换到目标路径：

        * 失败或取消时只清理临时文件，不会损坏已存在的同名输出；
        * ``overwrite=False`` 且目标已存在时直接返回失败，不启动 FFmpeg
          （FFmpeg 的 ``-n`` 遇到已存在文件会以退出码 0 直接退出，不能靠它判断）。

        ``asyncio.CancelledError`` 表示用户取消：清理临时文件后原样向上抛出。

        Args:
            source: 源音频文件。
            output: 目标输出文件。
            options: 转换参数。

        Returns:
            执行结果；业务失败（含 FFmpeg 缺失、非零退出）收敛在返回值里。
        """
        if not options.overwrite and output.exists():
            return ConversionOutcome(ok=False, error="目标文件已存在，未开启自动覆盖")
        temporary = _temporary_output(output)
        arguments = build_arguments(source, temporary, options)
        try:
            result = await self._converter.run(arguments)
        except asyncio.CancelledError:
            _remove_file(temporary)
            raise
        except OSError as error:
            _remove_file(temporary)
            return ConversionOutcome(ok=False, error=_short(str(error)))
        if not result.ok:
            _remove_file(temporary)
            return ConversionOutcome(ok=False, error=_describe_failure(result))
        try:
            if output.exists() and not options.overwrite:
                _remove_file(temporary)
                return ConversionOutcome(ok=False, error="目标文件已存在，未开启自动覆盖")
            os.replace(temporary, output)
            output_size = output.stat().st_size
        except OSError as error:
            _remove_file(temporary)
            return ConversionOutcome(ok=False, error=f"写入输出文件失败：{_short(str(error))}")
        preset = _PRESETS[normalize_format(options.target_format)]
        cover_written: bool | None = None
        if preset.supports_cover:
            cover_written = has_embedded_cover(output)
        return ConversionOutcome(
            ok=True, output_size=output_size, cover_written=cover_written
        )


__all__ = [
    "AudioConversionService",
    "build_arguments",
    "format_arguments",
    "has_embedded_cover",
    "normalize_format",
    "resolve_output",
    "scan_sources",
    "supports_bitrate_mode",
    "supports_cover",
    "supports_faststart",
]