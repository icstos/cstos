"""工具模块（音频格式转换）的可复算契约。

覆盖四层：
* 纯函数：FFmpeg 参数构造、输出路径推导、文件夹扫描；
* 服务：单文件转换的成功 / 失败 / 覆盖 / 取消 / 临时文件清理；
* 视图模型：表单联动、计划预判、异步批处理与取消；
* 真实 FFmpeg 端到端（本机有 ffmpeg / ffprobe 时才跑）。
"""

from __future__ import annotations

import asyncio
import shutil
import subprocess
from collections.abc import Sequence
from pathlib import Path

import pytest

from cstos.infra.protocols import CommandResult
from cstos.models import (
    AUDIO_DEFAULT_SOURCE,
    AUDIO_DEFAULT_TARGET,
    AUDIO_FORMAT_KEY,
    AUDIO_RENAME_KEY,
    COVER_QUALITY_MAX,
    COVER_QUALITY_MIN,
    DEFAULT_COVER_QUALITY,
    TOOLS_OVERVIEW_KEY,
    AudioConversionOptions,
    BitrateMode,
    InputMode,
    Module,
    ModuleId,
    RunState,
    TaskState,
    find_tool,
    menu_key_for_location,
    tool_route,
)
from cstos.models.tools import TOOL_CATEGORIES
from cstos.service.audio_conversion import (
    AudioConversionService,
    build_arguments,
    format_arguments,
    has_embedded_cover,
    normalize_format,
    resolve_output,
    scan_sources,
    supports_bitrate_mode,
    supports_cover,
    supports_faststart,
)
from cstos.viewmodel.audio_conversion import AudioConversionViewModel, format_size

SRC = Path("in.flac")
OUT = Path("out") / "in.m4a"


# ── 测试替身 ────────────────────────────────────────────────


def _fake_box(kind: bytes, payload: bytes = b"") -> bytes:
    """拼一个最小 MP4 盒（4 字节长度 + 4 字节类型 + 内容）。"""
    return (8 + len(payload)).to_bytes(4, "big") + kind + payload


def _fake_output(arguments: Sequence[str], target: Path) -> bytes:
    """模拟 FFmpeg 的输出内容。

    命令行里带 ``attached_pic`` 时，按目标容器的真实布局写入封面标记，
    让 :func:`has_embedded_cover` 的校验能够通过；否则只写音频占位。
    """
    if "attached_pic" not in arguments:
        return b"converted"
    suffix = target.suffix.lower()
    if suffix == ".m4a":
        return _fake_box(b"moov", _fake_box(b"udta", b"meta" + b"covr"))
    if suffix == ".mp3":
        payload = b"TIT2APIC"
        size = len(payload)
        header = b"ID3\x04\x00\x00" + bytes(
            [(size >> 21) & 0x7F, (size >> 14) & 0x7F, (size >> 7) & 0x7F, size & 0x7F]
        )
        return header + payload
    if suffix == ".flac":
        payload = b"PICTURE"
        return b"fLaC" + bytes([0x86]) + len(payload).to_bytes(3, "big") + payload
    return b"converted"


class FakeConverter:
    """可编程的 MediaConverter 替身。

    Args:
        executable: 是否模拟已找到 ffmpeg（``None`` 表示未安装）。
        fail_with: 非空时模拟失败：返回该 stderr 与退出码 1。
        block: 为 ``True`` 时模拟「转换很慢」：写入临时输出后一直等待，直到被取消。
    """

    def __init__(
        self,
        executable: str | None = "/usr/bin/ffmpeg",
        fail_with: str = "",
        block: bool = False,
        raises: Exception | None = None,
    ) -> None:
        self._executable = executable
        self._fail_with = fail_with
        self._block = block
        self._raises = raises
        self.calls: list[tuple[str, ...]] = []
        self.started = asyncio.Event()

    @property
    def executable(self) -> str | None:
        return self._executable

    async def run(self, arguments: Sequence[str]) -> CommandResult:
        self.calls.append(tuple(arguments))
        if self._raises is not None:
            raise self._raises
        if self._executable is None:
            return CommandResult(returncode=-1, stderr="未找到 FFmpeg：请安装 FFmpeg。")
        target = Path(arguments[-1])
        if self._fail_with:
            target.write_bytes(b"partial")  # 模拟 FFmpeg 写到一半留下的残片
            return CommandResult(returncode=1, stderr=self._fail_with)
        target.write_bytes(_fake_output(arguments, target))
        if self._block:
            self.started.set()
            await asyncio.Event().wait()
        return CommandResult(returncode=0)


def make_service(**kwargs: object) -> tuple[AudioConversionService, FakeConverter]:
    converter = FakeConverter(**kwargs)
    return AudioConversionService(converter), converter


def make_source(path: Path, size: int = 2048) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    return path


# ── 纯函数：参数构造 ────────────────────────────────────────


class TestBuildArguments:
    def test_default_preset_is_flac_to_m4a_high_quality(self) -> None:
        """默认参数：AAC-LC/twoloop VBR 均衡 + 封面标准 JPEG(q4, 1000px) + faststart + 全核心。"""
        assert build_arguments(SRC, OUT, AudioConversionOptions()) == (
            "-hide_banner",
            "-loglevel",
            "error",
            "-nostdin",
            "-n",
            "-i",
            "in.flac",
            "-map",
            "0:a:0",
            "-map_metadata",
            "0",
            "-c:a",
            "aac",
            "-profile:a",
            "aac_low",
            "-aac_coder",
            "twoloop",
            "-q:a",
            "1.1",
            "-cutoff",
            "20000",
            "-map",
            "0:v:0?",
            "-c:v",
            "mjpeg",
            "-q:v",
            "4",
            "-pix_fmt",
            "yuvj420p",
            "-vf",
            "scale='min(1000,iw)':'min(1000,ih)':force_original_aspect_ratio=decrease",
            "-disposition:v:0",
            "attached_pic",
            "-movflags",
            "+faststart",
            "-threads",
            "0",
            str(OUT),
        )

    def test_overwrite_switch_maps_to_yes_flag(self) -> None:
        args = build_arguments(SRC, OUT, AudioConversionOptions(overwrite=True))
        assert "-y" in args
        assert "-n" not in args

    def test_cover_is_always_transcoded_to_jpeg_with_quality(self) -> None:
        """封面只有一个方案：mjpeg + yuvj420p + 1000px 缩放，质量进 -q:v，并标记 attached_pic。"""
        args = build_arguments(
            SRC, OUT, AudioConversionOptions(cover_quality=3)
        )
        assert args[args.index("-c:v") + 1] == "mjpeg"
        assert args[args.index("-pix_fmt") + 1] == "yuvj420p"
        assert args[args.index("-q:v") + 1] == "3"
        assert args[args.index("-vf") + 1] == (
            "scale='min(1000,iw)':'min(1000,ih)':force_original_aspect_ratio=decrease"
        )
        assert args[args.index("-disposition:v:0") + 1] == "attached_pic"
        assert args[args.index("-map") + 1] == "0:a:0"
        assert "0:v:0?" in args

    def test_bitrate_mode_vbr_is_the_default(self) -> None:
        """默认码率策略是 VBR 均衡：-q:a 1.1（平均约 160–200 kbps），不带 -b:a。"""
        args = build_arguments(SRC, OUT, AudioConversionOptions())
        assert args[args.index("-q:a") + 1] == "1.1"
        assert "-b:a" not in args
        assert args[args.index("-c:a") + 1] == "aac"
        assert args[args.index("-profile:a") + 1] == "aac_low"
        assert args[args.index("-aac_coder") + 1] == "twoloop"
        assert args[args.index("-cutoff") + 1] == "20000"

    def test_bitrate_mode_cbr_uses_bitrate_flag(self) -> None:
        """CBR 码率策略：-b:a 192k，不再带 -q:a。"""
        args = build_arguments(
            SRC, OUT, AudioConversionOptions(bitrate_mode=BitrateMode.CBR)
        )
        assert args[args.index("-b:a") + 1] == "192k"
        assert "-q:a" not in args

    def test_bitrate_mode_does_not_affect_non_aac_targets(self) -> None:
        """mp3 / flac 用固定编码参数，切换码率策略不影响命令行。"""
        for target, ext in (("mp3", "mp3"), ("flac", "flac"), ("wav", "wav")):
            options = AudioConversionOptions(
                target_format=target, bitrate_mode=BitrateMode.VBR
            )
            args = build_arguments(Path("in.flac"), Path(f"out.{ext}"), options)
            assert "-q:a" not in args or args[args.index("-q:a") + 1] == "2"

    def test_faststart_switch_can_be_disabled(self) -> None:
        args = build_arguments(SRC, OUT, AudioConversionOptions(faststart=False))
        assert "-movflags" not in args

    def test_wav_target_drops_cover_and_faststart(self) -> None:
        """WAV 不支持封面：不映射视频流（-vn），也不加 faststart。"""
        args = build_arguments(
            Path("in.flac"),
            Path("in.wav"),
            AudioConversionOptions(target_format="wav"),
        )
        assert "-vn" in args
        assert "-map" in args and path_arg(args, "-map") == ["0:a:0"]
        assert "-c:v" not in args
        assert "-q:v" not in args
        assert "-disposition:v:0" not in args
        assert "-movflags" not in args
        assert args[args.index("-c:a") + 1] == "pcm_s16le"

    def test_mp3_target_uses_lame_vbr(self) -> None:
        args = build_arguments(
            Path("in.flac"), Path("in.mp3"), AudioConversionOptions(target_format="mp3")
        )
        assert args[args.index("-c:a") + 1] == "libmp3lame"
        assert args[args.index("-q:a") + 1] == "2"
        assert "-movflags" not in args  # 仅 M4A 容器支持

    def test_flac_target_is_lossless(self) -> None:
        args = build_arguments(
            Path("in.wav"), Path("in.flac"), AudioConversionOptions(target_format="flac")
        )
        assert args[args.index("-c:a") + 1] == "flac"

    def test_capability_queries(self) -> None:
        assert supports_cover("m4a") is True
        assert supports_cover("wav") is False
        assert supports_faststart("m4a") is True
        assert supports_faststart("mp3") is False
        assert supports_faststart("flac") is False
        assert supports_bitrate_mode("m4a") is True
        assert supports_bitrate_mode("mp3") is False
        assert supports_bitrate_mode("wav") is False

    def test_normalize_format(self) -> None:
        assert normalize_format(" .M4A ") == "m4a"
        assert normalize_format("FLAC") == "flac"

    def test_format_arguments_always_quotes_input_and_output_paths(self) -> None:
        text = format_arguments(
            ("ffmpeg", "-i", "a b.flac", "-vn", "out.m4a")
        )
        assert text == 'ffmpeg -i "a b.flac" -vn "out.m4a"'

    def test_format_arguments_quotes_chinese_and_special_paths(self) -> None:
        source = r"D:\音乐\曹格 - 上海滩.flac"
        output = r"D:\音乐\out (1).m4a"
        text = format_arguments(("ffmpeg", "-i", source, "-vn", output))
        assert text == f'ffmpeg -i "{source}" -vn "{output}"'
        assert text.endswith(f'"{output}"')

    def test_format_arguments_quotes_filter_argument_with_parentheses(self) -> None:
        args = build_arguments(SRC, OUT, AudioConversionOptions())
        text = format_arguments(("ffmpeg", *args))
        assert (
            "-vf "
            "\"scale='min(1000,iw)':'min(1000,ih)':force_original_aspect_ratio=decrease\""
            in text
        )
        assert "-map 0:v:0?" in text
        assert "-q:a 1.1" in text
        assert '-i "in.flac"' in text
        assert text.endswith(('"out\\in.m4a"', '"out/in.m4a"'))

    def test_format_arguments_leaves_plain_flags_unquoted(self) -> None:
        text = format_arguments(("ffmpeg", "-y", "-i", "in.flac", "-threads", "0", "out.m4a"))
        assert text == 'ffmpeg -y -i "in.flac" -threads 0 "out.m4a"'


def path_arg(args: tuple[str, ...], flag: str) -> list[str]:
    """取出 ``flag`` 后面紧跟的参数值（只用于单值断言）。"""
    return [args[args.index(flag) + 1]]


# ── 纯函数：路径与扫描 ──────────────────────────────────────


class TestResolveOutput:
    def test_without_output_dir_replaces_extension_next_to_source(self, tmp_path: Path) -> None:
        source = tmp_path / "album" / "track.flac"
        output = resolve_output(source, AudioConversionOptions())
        assert output == tmp_path / "album" / "track.m4a"

    def test_file_input_flattens_into_output_dir(self, tmp_path: Path) -> None:
        source = tmp_path / "album" / "track.flac"
        options = AudioConversionOptions(output_dir=str(tmp_path / "converted"))
        assert resolve_output(source, options) == tmp_path / "converted" / "track.m4a"

    def test_folder_input_keeps_relative_subdirectories(self, tmp_path: Path) -> None:
        root = tmp_path / "music"
        source = root / "Artist" / "Album" / "track.flac"
        options = AudioConversionOptions(output_dir=str(tmp_path / "out"))
        output = resolve_output(source, options, root=root)
        assert output == tmp_path / "out" / "Artist" / "Album" / "track.m4a"

    def test_relative_output_dir_resolves_against_cwd(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.chdir(tmp_path)
        source = tmp_path / "track.flac"
        output = resolve_output(source, AudioConversionOptions(output_dir="converted"))
        assert output == tmp_path / "converted" / "track.m4a"

    def test_output_dir_accepts_quoted_path(self, tmp_path: Path) -> None:
        source = tmp_path / "track.flac"
        options = AudioConversionOptions(output_dir=f'"{tmp_path / "out"}"')
        assert resolve_output(source, options) == tmp_path / "out" / "track.m4a"


class TestScanSources:
    def test_recursive_and_case_insensitive(self, tmp_path: Path) -> None:
        (tmp_path / "b.FLAC").write_bytes(b"1")
        (tmp_path / "a.flac").write_bytes(b"1")
        (tmp_path / "sub").mkdir()
        (tmp_path / "sub" / "c.flac").write_bytes(b"1")
        (tmp_path / "d.mp3").write_bytes(b"1")
        found = scan_sources(tmp_path, "flac")
        assert [path.name for path in found] == ["a.flac", "b.FLAC", "c.flac"]
        assert all(path.is_absolute() for path in found)

    def test_missing_folder_returns_empty(self, tmp_path: Path) -> None:
        assert scan_sources(tmp_path / "nope", "flac") == ()


# ── 服务：单文件转换 ────────────────────────────────────────


class TestServiceConvert:
    def test_success_writes_final_file_and_cleans_temp(self, tmp_path: Path) -> None:
        source = make_source(tmp_path / "song.flac", 100)
        output = tmp_path / "song.m4a"
        service, converter = make_service()
        outcome = asyncio.run(service.convert(source, output, AudioConversionOptions()))
        assert outcome.ok is True
        assert outcome.output_size == output.stat().st_size
        assert b"covr" in output.read_bytes()
        assert outcome.cover_written is True
        # 传入 FFmpeg 的是同目录临时文件（保留扩展名），而不是最终目标
        arguments = converter.calls[0]
        temporary = Path(arguments[-1])
        assert temporary != output
        assert temporary.suffix == ".m4a"
        assert temporary.parent == tmp_path
        assert not temporary.exists()
        assert arguments[arguments.index("-i") + 1] == str(source)

    def test_failure_reports_last_stderr_line_and_removes_partial(
        self, tmp_path: Path
    ) -> None:
        source = make_source(tmp_path / "song.flac", 100)
        output = tmp_path / "song.m4a"
        service, _ = make_service(fail_with="line one\nInvalid data found when processing input\n")
        outcome = asyncio.run(service.convert(source, output, AudioConversionOptions()))
        assert outcome.ok is False
        assert outcome.error == "Invalid data found when processing input"
        assert outcome.output_size == 0
        assert not output.exists()
        assert list(tmp_path.glob("*.tmp.m4a")) == []

    def test_missing_ffmpeg_is_reported_as_failure(self, tmp_path: Path) -> None:
        source = make_source(tmp_path / "song.flac", 100)
        service, _ = make_service(executable=None)
        assert service.available is False
        outcome = asyncio.run(
            service.convert(source, tmp_path / "song.m4a", AudioConversionOptions())
        )
        assert outcome.ok is False
        assert "未找到 FFmpeg" in outcome.error
        assert not (tmp_path / "song.m4a").exists()
        assert list(tmp_path.glob("*.tmp.m4a")) == []

    def test_existing_output_is_refused_without_overwrite(self, tmp_path: Path) -> None:
        source = make_source(tmp_path / "song.flac", 100)
        output = tmp_path / "song.m4a"
        output.write_bytes(b"original")
        service, converter = make_service()
        outcome = asyncio.run(service.convert(source, output, AudioConversionOptions()))
        assert outcome.ok is False
        assert "已存在" in outcome.error
        assert converter.calls == []
        assert output.read_bytes() == b"original"

    def test_overwrite_replaces_existing_output_atomically(self, tmp_path: Path) -> None:
        source = make_source(tmp_path / "song.flac", 100)
        output = tmp_path / "song.m4a"
        output.write_bytes(b"original")
        service, _ = make_service()
        outcome = asyncio.run(
            service.convert(source, output, AudioConversionOptions(overwrite=True))
        )
        assert outcome.ok is True
        assert b"covr" in output.read_bytes()
        assert list(tmp_path.glob("*.tmp.m4a")) == []

    def test_failure_preserves_pre_existing_output_when_overwriting(
        self, tmp_path: Path
    ) -> None:
        """即使开启覆盖，失败也只清理临时文件，原有输出保持完好。"""
        source = make_source(tmp_path / "song.flac", 100)
        output = tmp_path / "song.m4a"
        output.write_bytes(b"original")
        service, _ = make_service(fail_with="boom")
        outcome = asyncio.run(
            service.convert(source, output, AudioConversionOptions(overwrite=True))
        )
        assert outcome.ok is False
        assert output.read_bytes() == b"original"
        assert list(tmp_path.glob("*.tmp.m4a")) == []

    def test_cancellation_terminates_and_cleans_temp(self, tmp_path: Path) -> None:
        source = make_source(tmp_path / "song.flac", 100)
        output = tmp_path / "song.m4a"

        async def scenario() -> None:
            service, converter = make_service(block=True)
            task = asyncio.create_task(
                service.convert(source, output, AudioConversionOptions())
            )
            await converter.started.wait()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

        asyncio.run(scenario())
        assert not output.exists()
        assert list(tmp_path.glob("*.tmp.m4a")) == []

    def test_command_preview_shows_full_command(self) -> None:
        service, _ = make_service(executable="ffmpeg")
        preview = service.command_preview(SRC, OUT, AudioConversionOptions())
        assert "ffmpeg -hide_banner -loglevel error -nostdin -n" in preview
        assert '-i "in.flac"' in preview
        assert "-map 0:a:0 -map_metadata 0" in preview
        assert "-c:a aac -profile:a aac_low -aac_coder twoloop -q:a 1.1 -cutoff 20000" in preview
        assert "-c:v mjpeg -q:v 4 -pix_fmt yuvj420p" in preview
        assert "-disposition:v:0 attached_pic" in preview
        assert "-movflags +faststart" in preview
        assert "-threads 0" in preview
        assert '"out' + chr(92) + 'in.m4a"' in preview or '"out/in.m4a"' in preview

    def test_m4a_covr_inside_moov_is_cover(self, tmp_path: Path) -> None:
        path = tmp_path / "out.m4a"
        path.write_bytes(_fake_box(b"moov", _fake_box(b"udta", b"meta" + b"covr")))
        assert has_embedded_cover(path) is True

    def test_m4a_without_covr_is_not_cover(self, tmp_path: Path) -> None:
        path = tmp_path / "out.m4a"
        path.write_bytes(_fake_box(b"moov", _fake_box(b"udta", b"meta")))
        assert has_embedded_cover(path) is False

    def test_covr_outside_moov_does_not_count(self, tmp_path: Path) -> None:
        path = tmp_path / "out.m4a"
        path.write_bytes(_fake_box(b"moov", b"meta") + _fake_box(b"mdat", b"covr"))
        assert has_embedded_cover(path) is False

    def test_moov_after_mdat_is_still_found(self, tmp_path: Path) -> None:
        """非 faststart（moov 在文件尾）时也要能检出封面。"""
        path = tmp_path / "out.m4a"
        path.write_bytes(
            _fake_box(b"mdat", b"audio") + _fake_box(b"moov", _fake_box(b"udta", b"covr"))
        )
        assert has_embedded_cover(path) is True

    def test_moov_with_64_bit_extended_size(self, tmp_path: Path) -> None:
        path = tmp_path / "out.m4a"
        payload = b"covr"
        extended = (
            (1).to_bytes(4, "big")
            + b"moov"
            + (16 + len(payload)).to_bytes(8, "big")
            + payload
        )
        path.write_bytes(extended)
        assert has_embedded_cover(path) is True

    def test_mp3_apic_inside_id3v2(self, tmp_path: Path) -> None:
        path = tmp_path / "out.mp3"
        path.write_bytes(_fake_output(("attached_pic",), path))
        assert has_embedded_cover(path) is True

    def test_mp3_without_apic(self, tmp_path: Path) -> None:
        path = tmp_path / "out.mp3"
        path.write_bytes(_fake_output((), path))
        assert has_embedded_cover(path) is False

    def test_flac_picture_block(self, tmp_path: Path) -> None:
        path = tmp_path / "out.flac"
        path.write_bytes(_fake_output(("attached_pic",), path))
        assert has_embedded_cover(path) is True

    def test_flac_without_picture_block(self, tmp_path: Path) -> None:
        path = tmp_path / "out.flac"
        path.write_bytes(b"fLaC" + bytes([0x84]) + (3).to_bytes(3, "big") + b"abc")
        assert has_embedded_cover(path) is False

    def test_wav_never_has_cover(self, tmp_path: Path) -> None:
        path = tmp_path / "out.wav"
        path.write_bytes(b"RIFF....WAVE")
        assert has_embedded_cover(path) is False

    def test_missing_file_returns_false(self, tmp_path: Path) -> None:
        assert has_embedded_cover(tmp_path / "nope.m4a") is False


class _PlainConverter(FakeConverter):
    """命令行要求写封面、却只产出音频占位的转换器（模拟封面丢失）。"""

    async def run(self, arguments: Sequence[str]) -> CommandResult:
        self.calls.append(tuple(arguments))
        Path(arguments[-1]).write_bytes(b"audio only")
        return CommandResult(returncode=0)


class TestServiceCoverVerification:
    def test_default_mode_reports_cover_written(self, tmp_path: Path) -> None:
        source = make_source(tmp_path / "song.flac", 100)
        output = tmp_path / "song.m4a"
        service, _ = make_service()
        outcome = asyncio.run(service.convert(source, output, AudioConversionOptions()))
        assert outcome.cover_written is True

    def test_target_without_cover_support_is_not_applicable(
        self, tmp_path: Path
    ) -> None:
        source = make_source(tmp_path / "song.flac", 100)
        output = tmp_path / "song.wav"
        service, _ = make_service()
        outcome = asyncio.run(
            service.convert(source, output, AudioConversionOptions(target_format="wav"))
        )
        assert outcome.cover_written is None

    def test_missing_cover_in_output_is_reported_as_false(self, tmp_path: Path) -> None:
        source = make_source(tmp_path / "song.flac", 100)
        output = tmp_path / "song.m4a"
        service = AudioConversionService(_PlainConverter())
        outcome = asyncio.run(service.convert(source, output, AudioConversionOptions()))
        assert outcome.ok is True
        assert outcome.cover_written is False


# ── 视图模型 ────────────────────────────────────────────────


def new_vm(**kwargs: object) -> tuple[AudioConversionViewModel, FakeConverter]:
    service, converter = make_service(**kwargs)
    return AudioConversionViewModel(service), converter


class TestViewModelForm:
    def test_defaults_match_flac_to_m4a_preset(self) -> None:
        vm, _ = new_vm()
        options = vm.options
        assert options.source_format == AUDIO_DEFAULT_SOURCE == "flac"
        assert options.target_format == AUDIO_DEFAULT_TARGET == "m4a"
        assert options.overwrite is False
        assert options.faststart is True
        assert options.bitrate_mode is BitrateMode.VBR
        assert options.cover_quality == DEFAULT_COVER_QUALITY == 4
        # 封面没有开关：参数集合里不再有 cover_mode
        assert not hasattr(options, "cover_mode")
        assert options.output_dir == ""
        assert vm.run_state is RunState.IDLE
        assert vm.tasks == ()

    def test_cover_always_on_when_target_supports_it(self) -> None:
        """封面不再有开关：目标支持即始终转 JPEG 写入，质量等级始终可调。"""
        vm, _ = new_vm()
        assert vm.cover_controls_enabled is True
        assert vm.faststart_enabled is True
        assert not hasattr(vm, "cover_mode")
        assert not hasattr(vm, "set_cover_mode")

    def test_wav_target_disables_cover_and_faststart(self) -> None:
        vm, _ = new_vm()
        vm.set_target_format("wav")
        assert vm.cover_controls_enabled is False
        assert vm.faststart_enabled is False

    def test_cover_quality_is_clamped_and_none_falls_back(self) -> None:
        """封面质量只开放 3–5：越界值被收敛，None 回落默认值 4。"""
        vm, _ = new_vm()
        assert COVER_QUALITY_MIN == 3
        assert COVER_QUALITY_MAX == 5
        vm.set_cover_quality(1)
        assert vm.cover_quality == COVER_QUALITY_MIN
        vm.set_cover_quality(99)
        assert vm.cover_quality == COVER_QUALITY_MAX
        vm.set_cover_quality(None)
        assert vm.cover_quality == DEFAULT_COVER_QUALITY

    def test_bitrate_mode_defaults_to_vbr_and_switches_to_cbr(self) -> None:
        vm, _ = new_vm()
        assert vm.bitrate_mode is BitrateMode.VBR
        assert vm.bitrate_mode_enabled is True
        assert "-q:a 1.1" in vm.command_preview()
        assert "-b:a 192k" not in vm.command_preview()
        vm.set_bitrate_mode(BitrateMode.CBR)
        assert vm.bitrate_mode is BitrateMode.CBR
        assert "-b:a 192k" in vm.command_preview()
        assert "-q:a" not in vm.command_preview()

    def test_bitrate_mode_disabled_for_non_aac_targets(self) -> None:
        vm, _ = new_vm()
        for target in ("mp3", "flac", "wav"):
            vm.set_target_format(target)
            assert vm.bitrate_mode_enabled is False

    def test_preview_command_reflects_parameters(self) -> None:
        vm, _ = new_vm(executable="ffmpeg")
        preview = vm.command_preview()
        assert '-i "输入.flac"' in preview
        assert '"输入.m4a"' in preview
        assert "-c:v mjpeg -q:v 4 -pix_fmt yuvj420p" in preview
        assert "-disposition:v:0 attached_pic" in preview
        assert "-c:v copy" not in preview
        vm.set_cover_quality(3)
        assert "-q:v 3" in vm.command_preview()
        vm.set_bitrate_mode(BitrateMode.CBR)
        assert "-b:a 192k" in vm.command_preview()
        assert "-q:a" not in vm.command_preview()
        vm.set_overwrite(True)
        assert " -y " in vm.command_preview()

    def test_error_cleared_when_form_changes(self, tmp_path: Path) -> None:
        vm, _ = new_vm()
        vm.report_problem("对话框打不开")
        assert vm.error == "对话框打不开"
        vm.set_overwrite(True)
        assert vm.error == ""


class TestViewModelPlan:
    def test_files_plan_marks_existing_outputs_as_skipped(self, tmp_path: Path) -> None:
        first = make_source(tmp_path / "a.flac")
        second = make_source(tmp_path / "b.flac")
        (tmp_path / "b.m4a").write_bytes(b"old")
        vm, _ = new_vm()
        vm.set_files([first, second])
        assert vm.input_mode is InputMode.FILES
        assert [task.state for task in vm.tasks] == [
            TaskState.WAITING,
            TaskState.SKIPPED,
        ]
        assert vm.tasks[1].note == "目标已存在，未开启覆盖"
        assert vm.tasks[0].output == tmp_path / "a.m4a"

        vm.set_overwrite(True)
        assert [task.state for task in vm.tasks] == [
            TaskState.WAITING,
            TaskState.WAITING,
        ]

    def test_output_dir_redirects_all_outputs(self, tmp_path: Path) -> None:
        source = make_source(tmp_path / "music" / "a.flac")
        vm, _ = new_vm()
        vm.set_files([source])
        vm.set_output_dir(str(tmp_path / "converted"))
        assert vm.tasks[0].output == tmp_path / "converted" / "a.m4a"
        assert vm.output_target_text == str(tmp_path / "converted")

    def test_same_output_as_source_is_skipped(self, tmp_path: Path) -> None:
        source = make_source(tmp_path / "a.flac")
        vm, _ = new_vm()
        vm.set_target_format("flac")
        vm.set_files([source])
        assert vm.tasks[0].state is TaskState.SKIPPED
        assert vm.tasks[0].note == "输出与源文件相同"

    def test_duplicate_outputs_are_flagged(self, tmp_path: Path) -> None:
        first = make_source(tmp_path / "one" / "same.flac")
        second = make_source(tmp_path / "two" / "same.flac")
        vm, _ = new_vm()
        vm.set_output_dir(str(tmp_path / "out"))
        vm.set_files([first, second])
        assert vm.tasks[0].state is TaskState.WAITING
        assert vm.tasks[1].state is TaskState.SKIPPED
        assert "同一路径" in vm.tasks[1].note

    def test_set_files_deduplicates(self, tmp_path: Path) -> None:
        source = make_source(tmp_path / "a.flac")
        vm, _ = new_vm()
        vm.set_files([source, source])
        assert len(vm.files) == 1

    def test_remove_and_clear_files(self, tmp_path: Path) -> None:
        first = make_source(tmp_path / "a.flac")
        second = make_source(tmp_path / "b.flac")
        vm, _ = new_vm()
        vm.set_files([first, second])
        vm.remove_file(first)
        assert vm.files == (second,)
        vm.clear_files()
        assert vm.files == ()
        assert vm.tasks == ()

    def test_source_format_filters_selected_files(self, tmp_path: Path) -> None:
        flac = make_source(tmp_path / "a.flac")
        wav = make_source(tmp_path / "b.wav")
        vm, _ = new_vm()
        vm.set_files([flac, wav])
        vm.set_source_format("wav")
        assert vm.files == (wav,)
        assert vm.tasks[0].output.suffix == ".m4a"

    def test_folder_mode_scans_and_preserves_subdirectories(
        self, tmp_path: Path
    ) -> None:
        root = tmp_path / "music"
        make_source(root / "Album1" / "01.flac")
        make_source(root / "Album1" / "02.flac")
        make_source(root / "Album2" / "01.flac")
        make_source(root / "notes.txt")
        vm, _ = new_vm()
        vm.set_folder(root)
        assert vm.input_mode is InputMode.FOLDER
        assert vm.folder == root.resolve()
        assert vm.folder_count == 3
        assert vm.total_count == 3
        vm.set_output_dir(str(tmp_path / "out"))
        assert {task.output.relative_to(tmp_path / "out") for task in vm.tasks} == {
            Path("Album1/01.m4a"),
            Path("Album1/02.m4a"),
            Path("Album2/01.m4a"),
        }

    def test_folder_rescans_when_source_format_changes(self, tmp_path: Path) -> None:
        root = tmp_path / "music"
        make_source(root / "a.flac")
        make_source(root / "b.wav")
        vm, _ = new_vm()
        vm.set_folder(root)
        assert vm.folder_count == 1
        vm.set_source_format("wav")
        assert vm.folder_count == 1
        assert vm.tasks[0].source.name == "b.wav"

    def test_switching_input_mode_keeps_both_selections(self, tmp_path: Path) -> None:
        source = make_source(tmp_path / "a.flac")
        root = tmp_path / "music"
        make_source(root / "b.flac")
        vm, _ = new_vm()
        vm.set_files([source])
        vm.set_folder(root)
        assert vm.total_count == 1 and vm.tasks[0].source.name == "b.flac"
        vm.set_input_mode(InputMode.FILES)
        assert vm.total_count == 1 and vm.tasks[0].source == source.resolve()


class TestSaveToInputFolder:
    """「保存至输入文件夹」勾选：默认开启，与自定义输出路径互斥。"""

    def test_default_on_writes_next_to_each_source(self, tmp_path: Path) -> None:
        source = make_source(tmp_path / "music" / "a.flac")
        vm, _ = new_vm()
        assert vm.save_to_input_folder is True
        vm.set_files([source])
        assert vm.options.output_dir == ""
        assert vm.tasks[0].output == tmp_path / "music" / "a.m4a"
        assert vm.output_target_text == "源文件所在目录（输入文件夹）"

    def test_folder_input_keeps_structure_inside_input_folder(
        self, tmp_path: Path
    ) -> None:
        root = tmp_path / "music"
        make_source(root / "Album1" / "01.flac")
        make_source(root / "Album2" / "01.flac")
        vm, _ = new_vm()
        vm.set_folder(root)
        assert vm.tasks[0].output == root / "Album1" / "01.m4a"
        assert vm.tasks[1].output == root / "Album2" / "01.m4a"
        assert vm.output_target_text == f"{root.resolve()}（输入文件夹）"

    def test_unchecking_without_output_dir_blocks_and_hints(
        self, tmp_path: Path
    ) -> None:
        source = make_source(tmp_path / "a.flac")
        vm, _ = new_vm(executable="ffmpeg")
        vm.set_files([source])
        vm.set_save_to_input_folder(False)
        assert vm.save_to_input_folder is False
        assert vm.tasks == ()  # 不给自相矛盾的计划
        assert "输出路径" in vm.empty_plan_hint
        assert vm.output_target_text == "未指定输出路径"
        asyncio.run(vm.start())
        assert "输出路径" in vm.error

    def test_typing_output_dir_unchecks_save_to_input_folder(
        self, tmp_path: Path
    ) -> None:
        source = make_source(tmp_path / "a.flac")
        custom = tmp_path / "converted"
        vm, _ = new_vm()
        vm.set_files([source])
        vm.set_output_dir(str(custom))
        assert vm.save_to_input_folder is False
        assert vm.options.output_dir == str(custom)
        assert vm.tasks[0].output == custom / "a.m4a"

    def test_rechecking_restores_input_folder_and_keeps_custom_text(
        self, tmp_path: Path
    ) -> None:
        source = make_source(tmp_path / "a.flac")
        custom = tmp_path / "converted"
        vm, _ = new_vm()
        vm.set_files([source])
        vm.set_output_dir(str(custom))
        vm.set_save_to_input_folder(True)
        assert vm.options.output_dir == ""
        assert vm.tasks[0].output == tmp_path / "a.m4a"
        assert vm.output_dir == str(custom)  # 文本保留：再取消勾选可恢复

    def test_clearing_custom_path_requires_choice_again(self, tmp_path: Path) -> None:
        source = make_source(tmp_path / "a.flac")
        vm, _ = new_vm()
        vm.set_files([source])
        vm.set_output_dir(str(tmp_path / "out"))
        vm.set_output_dir("")
        assert vm.save_to_input_folder is False
        assert vm.tasks == ()
        assert "输出路径" in vm.empty_plan_hint

    def test_toggle_is_ignored_while_running(self, tmp_path: Path) -> None:
        source = make_source(tmp_path / "a.flac")

        async def scenario() -> AudioConversionViewModel:
            vm, converter = new_vm(block=True)
            vm.set_files([source])
            task = asyncio.create_task(vm.start())
            await converter.started.wait()
            vm.set_save_to_input_folder(False)
            assert vm.is_running is True
            task.cancel()
            await task
            return vm

        vm = asyncio.run(scenario())
        assert vm.save_to_input_folder is True


class TestViewModelStart:
    def test_start_requires_ffmpeg(self, tmp_path: Path) -> None:
        source = make_source(tmp_path / "a.flac")
        vm, converter = new_vm(executable=None)
        vm.set_files([source])
        asyncio.run(vm.start())
        assert "未检测到 FFmpeg" in vm.error
        assert vm.run_state is RunState.IDLE
        assert converter.calls == []

    def test_start_requires_input(self) -> None:
        vm, _ = new_vm()
        asyncio.run(vm.start())
        assert vm.error == "请先选择要转换的音频文件。"
        assert vm.run_state is RunState.IDLE

    def test_start_reports_empty_folder(self, tmp_path: Path) -> None:
        root = tmp_path / "music"
        make_source(root / "a.mp3")
        vm, _ = new_vm()
        vm.set_folder(root)
        asyncio.run(vm.start())
        assert "没有 .flac 音频文件" in vm.error

    def test_start_refuses_when_nothing_actionable(self, tmp_path: Path) -> None:
        source = make_source(tmp_path / "a.flac")
        (tmp_path / "a.m4a").write_bytes(b"old")
        vm, converter = new_vm()
        vm.set_files([source])
        asyncio.run(vm.start())
        assert "没有可转换的任务" in vm.error
        assert converter.calls == []

    def test_start_reports_missing_source_file(self, tmp_path: Path) -> None:
        source = make_source(tmp_path / "a.flac")
        vm, _ = new_vm()
        vm.set_files([source])
        source.unlink()
        asyncio.run(vm.start())
        assert "源文件不存在" in vm.error

    def test_start_rejects_output_path_that_is_a_file(self, tmp_path: Path) -> None:
        source = make_source(tmp_path / "a.flac")
        blocker = tmp_path / "blocker"
        blocker.write_text("x", encoding="utf-8")
        vm, _ = new_vm()
        vm.set_files([source])
        vm.set_output_dir(str(blocker))
        asyncio.run(vm.start())
        assert "输出路径不是文件夹" in vm.error

    def test_start_converts_all_and_summarizes(self, tmp_path: Path) -> None:
        first = make_source(tmp_path / "a.flac", 200)
        second = make_source(tmp_path / "b.flac", 300)
        skip = make_source(tmp_path / "c.flac", 50)
        (tmp_path / "c.m4a").write_bytes(b"old")
        vm, converter = new_vm()
        vm.set_files([first, second, skip])
        asyncio.run(vm.start())

        assert vm.run_state is RunState.DONE
        assert vm.is_running is False
        assert vm.error == ""
        assert vm.done_count == 2
        assert vm.skipped_count == 1
        assert vm.failed_count == 0
        assert vm.progress == 1.0
        assert len(converter.calls) == 2
        assert [task.state for task in vm.tasks] == [
            TaskState.DONE,
            TaskState.DONE,
            TaskState.SKIPPED,
        ]
        # 成功说明包含输出体积、相对源文件缩小的比例与封面校验结果
        assert "比源文件小" in vm.tasks[0].note
        assert "封面 ✓" in vm.tasks[0].note
        assert (tmp_path / "a.m4a").exists()
        assert (tmp_path / "b.m4a").exists()
        assert (tmp_path / "c.m4a").read_bytes() == b"old"
        assert vm.elapsed >= 0.0

    def test_start_creates_output_directory(self, tmp_path: Path) -> None:
        source = make_source(tmp_path / "a.flac")
        target_dir = tmp_path / "nested" / "converted"
        vm, _ = new_vm()
        vm.set_files([source])
        vm.set_output_dir(str(target_dir))
        asyncio.run(vm.start())
        assert vm.done_count == 1
        assert (target_dir / "a.m4a").exists()

    def test_failed_file_is_marked_with_reason_and_others_continue(
        self, tmp_path: Path
    ) -> None:
        first = make_source(tmp_path / "a.flac")
        second = make_source(tmp_path / "b.flac")
        vm, _ = new_vm(fail_with="Invalid data found")
        vm.set_files([first, second])
        asyncio.run(vm.start())
        assert vm.run_state is RunState.DONE
        assert vm.failed_count == 2
        assert vm.done_count == 0
        assert all(task.note == "Invalid data found" for task in vm.tasks)
        assert not any(tmp_path.glob("*.m4a"))

    def test_unexpected_converter_error_marks_failed_and_continues(
        self, tmp_path: Path
    ) -> None:
        first = make_source(tmp_path / "a.flac")
        vm, _ = new_vm(raises=RuntimeError("进程拉起失败"))
        vm.set_files([first])
        asyncio.run(vm.start())
        assert vm.run_state is RunState.DONE
        assert vm.failed_count == 1
        assert "转换异常" in vm.tasks[0].note
        assert "进程拉起失败" in vm.tasks[0].note

    def test_cancel_marks_unfinished_tasks_cancelled(self, tmp_path: Path) -> None:
        first = make_source(tmp_path / "a.flac")
        second = make_source(tmp_path / "b.flac")

        async def scenario() -> tuple[AudioConversionViewModel, FakeConverter]:
            vm, converter = new_vm(block=True)
            vm.set_files([first, second])
            task = asyncio.create_task(vm.start())
            await converter.started.wait()
            task.cancel()
            await task  # start 自己消化取消并落状态，不向调度方抛异常
            return vm, converter

        vm, converter = asyncio.run(scenario())
        assert vm.run_state is RunState.CANCELLED
        assert vm.is_running is False
        assert [task.state for task in vm.tasks] == [
            TaskState.CANCELLED,
            TaskState.CANCELLED,
        ]
        assert vm.cancelled_count == 2
        assert vm.done_count == 0
        assert len(converter.calls) == 1
        assert not (tmp_path / "a.m4a").exists()

    def test_form_changes_are_ignored_while_running(
        self, tmp_path: Path
    ) -> None:
        source = make_source(tmp_path / "a.flac")

        async def scenario() -> AudioConversionViewModel:
            vm, converter = new_vm(block=True)
            vm.set_files([source])
            task = asyncio.create_task(vm.start())
            await converter.started.wait()
            vm.set_overwrite(True)
            vm.set_target_format("mp3")
            vm.clear_files()
            assert vm.is_running is True
            task.cancel()
            await task
            return vm

        vm = asyncio.run(scenario())
        assert vm.overwrite is False
        assert vm.target_format == "m4a"
        assert vm.files == (source.resolve(),)


# ── 工具目录与模块 ──────────────────────────────────────────


class TestToolCatalog:
    def test_top_level_categories_are_image_audio_video(self) -> None:
        assert [category.key for category in TOOL_CATEGORIES] == [
            "image",
            "audio",
            "video",
        ]
        assert [category.label for category in TOOL_CATEGORIES] == [
            "图片",
            "音频",
            "视频",
        ]
        # 每个分类都有子选项，预留备用
        assert all(category.entries for category in TOOL_CATEGORIES)

    def test_only_audio_tools_are_available(self) -> None:
        available = [
            entry.key for category in TOOL_CATEGORIES for entry in category.entries if entry.available
        ]
        assert available == [AUDIO_FORMAT_KEY, AUDIO_RENAME_KEY]
        assert find_tool(AUDIO_FORMAT_KEY) is not None
        assert find_tool(AUDIO_RENAME_KEY) is not None
        assert find_tool("image-format").available is False  # type: ignore[union-attr]
        assert find_tool("missing") is None

    def test_menu_key_from_location(self) -> None:
        assert menu_key_for_location("/tools") == TOOLS_OVERVIEW_KEY
        assert menu_key_for_location("/tools/") == TOOLS_OVERVIEW_KEY
        assert menu_key_for_location("/tools/audio-format") == AUDIO_FORMAT_KEY
        assert menu_key_for_location("/tools/audio-format?x=1") == AUDIO_FORMAT_KEY
        assert menu_key_for_location("/tools/unknown") == TOOLS_OVERVIEW_KEY
        assert menu_key_for_location("/chat") == TOOLS_OVERVIEW_KEY
        assert menu_key_for_location("/toolsx") == TOOLS_OVERVIEW_KEY

    def test_tool_route(self) -> None:
        assert tool_route(AUDIO_FORMAT_KEY) == "/tools/audio-format"


class TestToolsModule:
    def test_fresh_seed_places_tools_after_schedule(self, container) -> None:
        modules = container.workspace_service.list_modules()
        assert [module.id for module in modules][-2:] == [ModuleId.SCHEDULE, ModuleId.TOOLS]
        tools = modules[-1]
        assert tools.label == "工具"
        assert tools.sort_order == 5

    def test_legacy_database_gains_tools_module(self, tmp_path: Path) -> None:
        from sqlmodel import SQLModel, select

        from cstos.infra.database import SqliteDatabase
        from cstos.infra.seed import ensure_modules, seed_catalog

        database = SqliteDatabase(f"sqlite:///{tmp_path / 'legacy.db'}")
        SQLModel.metadata.create_all(database.engine)
        with database.session() as session:
            seed_catalog(session)
            session.commit()
            legacy = session.get(Module, ModuleId.TOOLS)
            assert legacy is not None
            session.delete(legacy)
            session.commit()

        ensure_modules(database)
        ensure_modules(database)

        with database.session() as session:
            rows = list(session.exec(select(Module).where(Module.id == ModuleId.TOOLS)))
        assert len(rows) == 1
        assert rows[0].label == "工具"


# ── 体积格式化 ──────────────────────────────────────────────


def test_format_size() -> None:
    assert format_size(0) == "0 B"
    assert format_size(512) == "512 B"
    assert format_size(1024) == "1.0 KB"
    assert format_size(1024 * 1024 * 3 // 2) == "1.5 MB"


# ── 真实 FFmpeg 端到端（本机可用时才跑）──────────────────────

_HAS_FFMPEG = shutil.which("ffmpeg") is not None
_HAS_FFPROBE = shutil.which("ffprobe") is not None


def _probe(path: Path) -> list[dict[str, object]]:
    output = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            (
                "stream=codec_type,codec_name,profile,width,height,pix_fmt,bit_rate"
                ":stream_disposition=attached_pic"
            ),
            "-of",
            "json",
            str(path),
        ],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    import json

    return json.loads(output.stdout)["streams"]


def _run_ffmpeg(*arguments: str) -> None:
    """同步执行一次 FFmpeg（仅用于在临时目录里造测试素材）。"""
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *arguments],
        check=True,
        capture_output=True,
    )


def _make_flac(
    folder: Path,
    *,
    cover: str = "",
    metadata: bool = False,
    cover_size: int = 120,
) -> Path:
    """用 FFmpeg 现造一个 3 秒的 FLAC。

    Args:
        folder: 输出目录。
        cover: 封面图片扩展名（``"jpg"`` / ``"png"``）；空串表示不带封面。
        metadata: 是否写入 ``title`` / ``artist`` 标签。
        cover_size: 方形封面的边长（像素）。

    Returns:
        生成的 FLAC 路径。
    """
    tone = folder / "tone.flac"
    _run_ffmpeg(
        "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
        "-ac", "2", "-c:a", "flac", str(tone),
    )
    if not cover:
        return tone
    image = folder / f"cover.{cover}"
    _run_ffmpeg(
        "-f", "lavfi", "-i", f"color=c=blue:s={cover_size}x{cover_size}",
        "-frames:v", "1", str(image),
    )
    tagged = folder / f"cover_{cover}.flac"
    _run_ffmpeg(
        "-i", str(tone), "-i", str(image),
        "-map", "0:a", "-map", "1:v", "-c", "copy",
        "-disposition:v", "attached_pic",
        *(["-metadata", "title=测试曲目", "-metadata", "artist=Loomy"] if metadata else []),
        str(tagged),
    )
    return tagged


def _streams(path: Path, codec_type: str) -> list[dict[str, object]]:
    """按类型筛出 ffprobe 的流信息。"""
    return [stream for stream in _probe(path) if stream["codec_type"] == codec_type]


def _convert(source: Path, output: Path, options: AudioConversionOptions) -> None:
    """用真实 FFmpeg 跑一次转换并断言成功。"""
    service = AudioConversionService(_RealConverter())
    outcome = asyncio.run(service.convert(source, output, options))
    assert outcome.ok is True, outcome.error


def _m4a_cover_bytes(data: bytes) -> bytes:
    """从 M4A 的 ``moov/udta/meta/ilst/covr`` 中取出第一张封面图片的字节。"""
    index = data.find(b"covr")
    if index < 0:
        return b""
    start = index + 4
    size = int.from_bytes(data[start : start + 4], "big")
    # data 子盒：size(4) + 'data'(4) + 类型(4) + 区域(4) + 图片字节
    return data[start + 16 : start + size]


def _jpeg_sampling_factors(data: bytes) -> tuple[int, ...]:
    """读 JPEG SOF 段中各分量的采样因子（Y, Cb, Cr）。"""
    offset = 2
    while offset + 4 <= len(data):
        if data[offset] != 0xFF:
            break
        marker = data[offset + 1]
        if marker == 0xDA:  # SOS：没有 SOF 段
            break
        length = int.from_bytes(data[offset + 2 : offset + 4], "big")
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            components = data[offset + 9]
            return tuple(
                data[offset + 10 + 3 * index + 1] for index in range(components)
            )
        offset += 2 + length
    return ()


@pytest.mark.skipif(not (_HAS_FFMPEG and _HAS_FFPROBE), reason="本机没有 FFmpeg / ffprobe")
class TestRealFfmpeg:
    def test_default_cover_jpeg_is_standard_420_baseline(self, tmp_path: Path) -> None:
        """封面 JPEG 必须是标准 4:2:0 采样（Y 2×2、Cb/Cr 1×1），才能被各平台解码器显示。

        若省略 ``-pix_fmt yuvj420p``，FFmpeg 的 MJPG 编码器会沿用 4:4:4 并写出
        1×2 的采样因子：Apple 系解码器直接拒绘，封面等于没写。
        """
        source = _make_flac(tmp_path, cover="png")
        output = tmp_path / "out.m4a"
        service = AudioConversionService(_RealConverter())
        outcome = asyncio.run(
            service.convert(source, output, AudioConversionOptions())
        )
        assert outcome.ok is True, outcome.error
        assert outcome.cover_written is True
        cover = _m4a_cover_bytes(output.read_bytes())
        assert cover[:2] == b"\xff\xd8"  # JPEG 起始
        assert _jpeg_sampling_factors(cover) == (0x22, 0x11, 0x11)

    def test_default_preset_writes_jpeg_attached_cover_and_metadata(
        self, tmp_path: Path
    ) -> None:
        """默认预设（FLAC → M4A）：AAC 音频 + JPEG 专辑封面 + 元数据，体积更小。"""
        source = _make_flac(tmp_path, cover="jpg", metadata=True)
        output = tmp_path / "out.m4a"
        _convert(source, output, AudioConversionOptions())
        audio = _streams(output, "audio")
        video = _streams(output, "video")
        assert audio and audio[0]["codec_name"] == "aac"
        assert video and video[0]["codec_name"] == "mjpeg"
        assert video[0]["disposition"]["attached_pic"] == 1  # type: ignore[index]
        tags = _format_tags(output)
        assert tags.get("title") == "测试曲目"
        assert tags.get("artist") == "Loomy"

    def test_default_preset_converts_png_cover_to_jpeg(self, tmp_path: Path) -> None:
        """保证封面写入：PNG 源封面在默认预设下也会变成 JPEG 专辑封面。"""
        source = _make_flac(tmp_path, cover="png")
        output = tmp_path / "out.m4a"
        _convert(source, output, AudioConversionOptions())
        video = _streams(output, "video")
        assert len(video) == 1
        assert video[0]["codec_name"] == "mjpeg"
        assert video[0]["disposition"]["attached_pic"] == 1  # type: ignore[index]

    def test_default_audio_is_aac_lc_vbr(self, tmp_path: Path) -> None:
        """默认音频参数：AAC-LC + VBR 均衡（码率随内容浮动，不是固定的 192k）。"""
        source = _make_flac(tmp_path, cover="jpg")
        output = tmp_path / "out.m4a"
        _convert(source, output, AudioConversionOptions())
        audio = _streams(output, "audio")[0]
        assert audio["codec_name"] == "aac"
        assert audio["profile"] == "LC"
        bit_rate = int(audio["bit_rate"])  # type: ignore[arg-type]
        # 纯正弦 3 秒样本在 VBR q1.1 下实测约 110–120 kbps；留足浮动区间
        assert 60_000 <= bit_rate <= 260_000

    def test_cbr_mode_targets_192k(self, tmp_path: Path) -> None:
        """切到 CBR 后回到固定 192 kbps，且仍是 AAC-LC。"""
        source = _make_flac(tmp_path, cover="jpg")
        output = tmp_path / "out_cbr.m4a"
        _convert(source, output, AudioConversionOptions(bitrate_mode=BitrateMode.CBR))
        audio = _streams(output, "audio")[0]
        assert audio["codec_name"] == "aac"
        assert audio["profile"] == "LC"
        bit_rate = int(audio["bit_rate"])  # type: ignore[arg-type]
        assert 170_000 <= bit_rate <= 215_000  # 192k 目标（3 秒短样本略有偏差）

    def test_big_cover_is_scaled_to_1000px_long_side(self, tmp_path: Path) -> None:
        """封面长边超过 1000px 时等比缩到 1000px（1400 → 1000）。"""
        source = _make_flac(tmp_path, cover="png", cover_size=1400)
        output = tmp_path / "out.m4a"
        _convert(source, output, AudioConversionOptions())
        video = _streams(output, "video")[0]
        assert (video["width"], video["height"]) == (1000, 1000)
        assert video["pix_fmt"] == "yuvj420p"

    def test_small_cover_keeps_original_size(self, tmp_path: Path) -> None:
        """封面小于 1000px 时保留原尺寸（120 → 120）。"""
        source = _make_flac(tmp_path, cover="jpg", cover_size=120)
        output = tmp_path / "out.m4a"
        _convert(source, output, AudioConversionOptions())
        video = _streams(output, "video")[0]
        assert (video["width"], video["height"]) == (120, 120)
        assert video["pix_fmt"] == "yuvj420p"

    def test_no_cover_source_converts_fine(self, tmp_path: Path) -> None:
        """源文件没有封面也能正常转换（-map 0:v:0? 的可选映射）。"""
        source = _make_flac(tmp_path)
        output = tmp_path / "out.m4a"
        _convert(source, output, AudioConversionOptions())
        assert [stream["codec_type"] for stream in _probe(output)] == ["audio"]

    def test_wav_target_never_writes_cover(self, tmp_path: Path) -> None:
        source = _make_flac(tmp_path, cover="jpg")
        output = tmp_path / "out.wav"
        _convert(source, output, AudioConversionOptions(target_format="wav"))
        streams = _probe(output)
        assert [stream["codec_type"] for stream in streams] == ["audio"]
        assert streams[0]["codec_name"] == "pcm_s16le"


def _format_tags(path: Path) -> dict[str, str]:
    """读取容器级标签（title / artist）。"""
    import json

    output = subprocess.run(
        [
            "ffprobe", "-v", "error", "-show_entries", "format_tags=title,artist",
            "-of", "json", str(path),
        ],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    tags = json.loads(output.stdout).get("format", {}).get("tags", {})
    return {key.lower(): value for key, value in tags.items()}


class _RealConverter:
    """真实 FFmpeg 的极简适配（与 :class:`~infra.ffmpeg.FfmpegConverter` 等价）。"""

    executable = shutil.which("ffmpeg")

    async def run(self, arguments: Sequence[str]) -> CommandResult:
        process = await asyncio.create_subprocess_exec(
            self.executable or "ffmpeg",
            *arguments,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
        _, stderr = await process.communicate()
        return CommandResult(
            returncode=process.returncode or 0,
            stderr=stderr.decode("utf-8", errors="replace"),
        )