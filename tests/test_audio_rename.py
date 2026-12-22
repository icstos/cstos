"""音频文件重命名的可复算契约。

覆盖四层：
* 纯函数：命名规则、名称校验、扫描、标签解析（含 GBK 乱码修复）；
* 文件操作：两阶段改名的正常路径 / 互换链式 / 失败回滚；
* 服务：并发读取标签、按计划改名；
* 视图模型：扫描、状态判定（冲突 / 无改动 / 待重命名）、人工修改、确认与结果摘要。
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping, Sequence
from pathlib import Path

from cstos.infra.protocols import CommandResult
from cstos.models import (
    AUDIO_RENAME_KEY,
    AudioTags,
    RenameResult,
    RenameState,
    find_tool,
    menu_key_for_location,
    tool_route,
)
from cstos.service.audio_rename import (
    AudioRenameService,
    apply_renames,
    parse_tags,
    propose_name,
    repair_mojibake,
    sanitize_component,
    scan_audio_files,
    validate_new_name,
)
from cstos.viewmodel.audio_rename import AudioRenameViewModel

EXAMPLE_SOURCE = "0199.司南-冬眠.m4a"
EXAMPLE_TARGET = "司南-冬眠.m4a"


# ── 测试替身 ────────────────────────────────────────────────


class FakeProbe:
    """可编程的 MediaProbe 替身。

    Args:
        tags: 路径（字符串）→ (歌手, 歌名)。
        errors: 路径 → 错误输出（模拟 ffprobe 失败）。
        raw: 路径 → 原始 stdout（模拟异常输出 / 乱码）。
        executable: 是否模拟已找到 ffprobe（``None`` 表示未安装）。
    """

    def __init__(
        self,
        tags: Mapping[str, tuple[str, str]] | None = None,
        *,
        errors: Mapping[str, str] | None = None,
        raw: Mapping[str, str] | None = None,
        executable: str | None = "/usr/bin/ffprobe",
    ) -> None:
        self._tags = dict(tags or {})
        self._errors = dict(errors or {})
        self._raw = dict(raw or {})
        self._executable = executable
        self.calls: list[tuple[str, ...]] = []

    @property
    def executable(self) -> str | None:
        return self._executable

    async def run(self, arguments: Sequence[str]) -> CommandResult:
        self.calls.append(tuple(arguments))
        key = str(arguments[-1])
        if key in self._errors:
            return CommandResult(returncode=1, stderr=self._errors[key])
        if key in self._raw:
            return CommandResult(returncode=0, stdout=self._raw[key])
        artist, title = self._tags.get(key, ("", ""))
        payload = {"format": {"tags": {"artist": artist, "title": title}}}
        return CommandResult(returncode=0, stdout=json.dumps(payload, ensure_ascii=False))


def make_audio(path: Path, size: int = 64) -> Path:
    """在临时目录里造一个占位音频文件。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    return path


def new_vm(
    tags: Mapping[str, tuple[str, str]] | None = None, **kwargs: object
) -> tuple[AudioRenameViewModel, FakeProbe]:
    probe = FakeProbe(tags, **kwargs)  # type: ignore[arg-type]
    return AudioRenameViewModel(AudioRenameService(probe)), probe


# ── 纯函数：命名规则与校验 ──────────────────────────────────


class TestProposeName:
    def test_artist_and_title_become_artist_dash_title(self) -> None:
        tags = AudioTags(artist="司南", title="冬眠")
        assert propose_name(tags, ".m4a") == "司南-冬眠.m4a"

    def test_example_from_requirements(self) -> None:
        """0199.司南-冬眠.m4a → 司南-冬眠.m4a。"""
        tags = AudioTags(artist="司南", title="冬眠")
        assert propose_name(tags, Path(EXAMPLE_SOURCE).suffix) == EXAMPLE_TARGET

    def test_missing_parts_give_no_suggestion(self) -> None:
        assert propose_name(AudioTags(artist="司南"), ".m4a") == ""
        assert propose_name(AudioTags(title="冬眠"), ".m4a") == ""
        assert propose_name(AudioTags(), ".m4a") == ""
        assert propose_name(AudioTags(error="读不出来"), ".m4a") == ""

    def test_illegal_characters_are_sanitized(self) -> None:
        tags = AudioTags(artist="AC/DC", title='Back: "Live"?')
        assert propose_name(tags, ".flac") == "AC DC-Back Live.flac"

    def test_whitespace_collapsed_and_tail_trimmed(self) -> None:
        tags = AudioTags(artist="  司南  ", title="冬眠。。。 ")
        assert propose_name(tags, ".m4a") == "司南-冬眠。。。.m4a"
        assert sanitize_component("  A \t B  ") == "A B"
        assert sanitize_component("歌名...") == "歌名"


class TestValidateNewName:
    def test_valid_name_passes(self) -> None:
        assert validate_new_name("司南-冬眠.m4a", suffix=".m4a") == ""

    def test_empty_is_rejected(self) -> None:
        assert validate_new_name("", suffix=".m4a") == "新名称不能为空"
        assert validate_new_name("   ", suffix=".m4a") != ""

    def test_whitespace_edges_are_rejected(self) -> None:
        assert "空白" in validate_new_name(" 司南.m4a", suffix=".m4a")

    def test_illegal_characters_are_rejected(self) -> None:
        for bad in ("a/b.m4a", "a\\b.m4a", 'a:b.m4a', "a*b.m4a", "a?b.m4a"):
            assert "非法字符" in validate_new_name(bad, suffix=".m4a"), bad

    def test_suffix_must_be_kept(self) -> None:
        assert "扩展名" in validate_new_name("司南-冬眠.mp3", suffix=".m4a")

    def test_name_without_stem_is_rejected(self) -> None:
        assert validate_new_name(".m4a", suffix=".m4a") != ""


class TestScanAudioFiles:
    def test_recursive_and_sorted(self, tmp_path: Path) -> None:
        make_audio(tmp_path / "b.flac")
        make_audio(tmp_path / "Album" / "a.m4a")
        make_audio(tmp_path / "Album" / "c.mp3")
        (tmp_path / "notes.txt").write_text("x", encoding="utf-8")
        found = scan_audio_files(tmp_path)
        # 按完整路径排序：Album 目录里的文件排在根目录前面
        assert [path.name for path in found] == ["a.m4a", "c.mp3", "b.flac"]
        assert all(path.is_absolute() for path in found)

    def test_missing_folder_is_empty(self, tmp_path: Path) -> None:
        assert scan_audio_files(tmp_path / "missing") == ()


class TestParseTags:
    def test_reads_artist_and_title(self) -> None:
        payload = json.dumps({"format": {"tags": {"artist": "司南", "title": "冬眠"}}})
        assert parse_tags(payload) == AudioTags(artist="司南", title="冬眠")

    def test_keys_are_case_insensitive(self) -> None:
        payload = json.dumps({"format": {"tags": {"ARTIST": "F4", "TITLE": "流星雨"}}})
        assert parse_tags(payload) == AudioTags(artist="F4", title="流星雨")

    def test_invalid_json_is_an_error(self) -> None:
        assert parse_tags("{not json").error == "无法解析 ffprobe 输出"

    def test_replacement_characters_mark_tag_as_damaged(self) -> None:
        payload = json.dumps({"format": {"tags": {"artist": "HITA \ufffd\ufffd", "title": "歌"}}})
        tags = parse_tags(payload)
        assert tags.error == "标签文字编码损坏"
        assert propose_name(tags, ".mp3") == ""


class TestRepairMojibake:
    def test_gbk_bytes_read_as_latin1_are_repaired(self) -> None:
        # 「音频怪物」「笔墨稠」被 FFmpeg 按 Latin-1 解成 UTF-8 的样子
        assert repair_mojibake("ÒôÆµ¹ÖÎï") == "音频怪物"
        assert repair_mojibake("±ÊÄ«³í") == "笔墨稠"

    def test_normal_chinese_is_untouched(self) -> None:
        assert repair_mojibake("司南") == "司南"

    def test_plain_ascii_is_untouched(self) -> None:
        assert repair_mojibake("HITA") == "HITA"

    def test_latin_names_are_untouched(self) -> None:
        for name in ("Björk", "Café", "Señor", "Ångström"):
            assert repair_mojibake(name) == name

    def test_mixed_artist_is_repaired(self) -> None:
        assert repair_mojibake("HITA ÓïÐÄ") == "HITA 语心"


# ── 文件操作：两阶段改名 ────────────────────────────────────


class TestApplyRenames:
    def test_simple_renames(self, tmp_path: Path) -> None:
        first = make_audio(tmp_path / "0199.司南-冬眠.m4a")
        second = make_audio(tmp_path / "0200.王茗-大眠.m4a")
        results = apply_renames(
            [
                (first, tmp_path / EXAMPLE_TARGET),
                (second, tmp_path / "王茗-大眠.m4a"),
            ]
        )
        assert [result.ok for result in results] == [True, True]
        assert (tmp_path / EXAMPLE_TARGET).exists()
        assert (tmp_path / "王茗-大眠.m4a").exists()
        assert not first.exists()
        assert results[0].target == tmp_path / EXAMPLE_TARGET

    def test_swap_works_without_clobbering(self, tmp_path: Path) -> None:
        """A→B 且 B→A：两阶段改名不会互相覆盖。"""
        a = make_audio(tmp_path / "a.m4a", 10)
        b = make_audio(tmp_path / "b.m4a", 20)
        results = apply_renames([(a, b), (b, a)])
        assert [result.ok for result in results] == [True, True]
        assert a.read_bytes() == b"x" * 20
        assert b.read_bytes() == b"x" * 10

    def test_chain_rename_works(self, tmp_path: Path) -> None:
        """A→B、B→C 的链式改名也能正确落地。"""
        a = make_audio(tmp_path / "a.m4a", 10)
        b = make_audio(tmp_path / "b.m4a", 20)
        results = apply_renames([(a, tmp_path / "b.m4a"), (b, tmp_path / "c.m4a")])
        assert [result.ok for result in results] == [True, True]
        assert (tmp_path / "b.m4a").read_bytes() == b"x" * 10
        assert (tmp_path / "c.m4a").read_bytes() == b"x" * 20

    def test_failure_restores_original_name(self, tmp_path: Path) -> None:
        """目标路径被同名目录占住：改名失败，源文件恢复原名，不留临时文件。"""
        source = make_audio(tmp_path / "song.m4a")
        blocked = tmp_path / "blocked.m4a"
        blocked.mkdir()
        results = apply_renames([(source, blocked)])
        assert len(results) == 1
        assert results[0].ok is False
        assert results[0].error
        assert source.exists()
        assert [path.name for path in tmp_path.iterdir() if path.is_file()] == ["song.m4a"]

    def test_missing_source_is_reported(self, tmp_path: Path) -> None:
        results = apply_renames([(tmp_path / "missing.m4a", tmp_path / "new.m4a")])
        assert results[0].ok is False
        assert results[0].error

    def test_case_only_rename(self, tmp_path: Path) -> None:
        source = make_audio(tmp_path / "Song.m4a")
        results = apply_renames([(source, tmp_path / "song.m4a")])
        assert results[0].ok is True
        assert [path.name for path in tmp_path.iterdir()] == ["song.m4a"]


# ── 服务 ────────────────────────────────────────────────────


class TestService:
    def test_available_follows_probe(self) -> None:
        assert AudioRenameService(FakeProbe()).available is True
        assert AudioRenameService(FakeProbe(executable=None)).available is False

    def test_read_tags_collects_results_and_errors(self, tmp_path: Path) -> None:
        good = make_audio(tmp_path / "good.flac")
        bad = make_audio(tmp_path / "bad.flac")
        probe = FakeProbe(
            {str(good): ("司南", "冬眠")},
            errors={str(bad): "Invalid data found"},
        )
        service = AudioRenameService(probe)
        progress: list[tuple[int, int]] = []
        tags = asyncio.run(
            service.read_tags([good, bad], progress=lambda done, total: progress.append((done, total)))
        )
        assert tags[good] == AudioTags(artist="司南", title="冬眠")
        assert tags[bad].error == "Invalid data found"
        assert progress == [(1, 2), (2, 2)]
        assert probe.calls[0][-1] == str(good)

    def test_probe_error_is_shortened_to_one_line(self, tmp_path: Path) -> None:
        broken = make_audio(tmp_path / "broken.m4a")
        probe = FakeProbe(
            errors={
                str(broken): "[mov,mp4,m4a,3gp,3g2,mj2 @ 0000012] moov atom not found\n"
            }
        )
        tags = asyncio.run(AudioRenameService(probe).read_tags([broken]))
        assert tags[broken].error == "moov atom not found"

    def test_overlong_probe_error_is_truncated(self, tmp_path: Path) -> None:
        broken = make_audio(tmp_path / "broken.m4a")
        probe = FakeProbe(errors={str(broken): "x" * 200})
        tags = asyncio.run(AudioRenameService(probe).read_tags([broken]))
        assert len(tags[broken].error) == 48
        assert tags[broken].error.endswith("…")

    def test_read_tags_without_paths_is_empty(self) -> None:
        service = AudioRenameService(FakeProbe())
        assert asyncio.run(service.read_tags([])) == {}

    def test_rename_skips_unchanged_names(self, tmp_path: Path) -> None:
        source = make_audio(tmp_path / "keep.m4a")
        service = AudioRenameService(FakeProbe())
        assert asyncio.run(service.rename([(source, "keep.m4a")])) == []
        assert source.exists()

    def test_rename_applies_plan(self, tmp_path: Path) -> None:
        source = make_audio(tmp_path / "0199.司南-冬眠.m4a")
        service = AudioRenameService(FakeProbe())
        results = asyncio.run(service.rename([(source, EXAMPLE_TARGET)]))
        assert [result.ok for result in results] == [True]
        assert (tmp_path / EXAMPLE_TARGET).exists()


# ── 视图模型 ────────────────────────────────────────────────


class TestViewModelScan:
    def test_scan_builds_suggestions_per_file(self, tmp_path: Path) -> None:
        first = make_audio(tmp_path / "0199.司南-冬眠.m4a")
        second = make_audio(tmp_path / "cover.flac")
        vm, _ = new_vm({str(first): ("司南", "冬眠")})
        asyncio.run(vm.scan(tmp_path))

        assert vm.total_count == 2
        assert vm.folder == tmp_path.resolve()
        items = {item.current_name: item for item in vm.items}
        assert items[first.name].new_name == EXAMPLE_TARGET
        assert items[first.name].state is RenameState.PENDING
        assert items[second.name].new_name == second.name
        assert items[second.name].state is RenameState.UNCHANGED
        assert items[second.name].hint == "缺少歌手或歌名标签"
        assert vm.pending_count == 1
        assert vm.unchanged_count == 1
        assert vm.scan_done == vm.scan_total == 2
        assert vm.scan_progress == 1.0

    def test_scan_recurses_and_keeps_same_name_in_different_folders(
        self, tmp_path: Path
    ) -> None:
        first = make_audio(tmp_path / "A" / "01.flac")
        second = make_audio(tmp_path / "B" / "01.flac")
        vm, _ = new_vm(
            {
                str(first): ("司南", "冬眠"),
                str(second): ("司南", "冬眠"),
            }
        )
        asyncio.run(vm.scan(tmp_path))
        assert vm.total_count == 2
        assert vm.conflict_count == 0
        assert vm.pending_count == 2
        targets = {item.new_name for item in vm.items}
        assert targets == {"司南-冬眠.flac"}

    def test_missing_folder_sets_error(self, tmp_path: Path) -> None:
        vm, _ = new_vm()
        asyncio.run(vm.scan(tmp_path / "missing"))
        assert "文件夹不存在" in vm.error
        assert vm.items == ()

    def test_missing_ffprobe_sets_error_before_scanning(self, tmp_path: Path) -> None:
        make_audio(tmp_path / "a.m4a")
        vm, probe = new_vm(executable=None)
        asyncio.run(vm.scan(tmp_path))
        assert "ffprobe" in vm.error
        assert vm.items == ()
        assert probe.calls == []

    def test_empty_folder_hint(self, tmp_path: Path) -> None:
        vm, _ = new_vm()
        assert "选择文件夹" in vm.empty_hint
        asyncio.run(vm.scan(tmp_path))
        assert vm.empty_hint == "该文件夹内没有音频文件。"

    def test_damaged_tag_tag_suggests_nothing(self, tmp_path: Path) -> None:
        source = make_audio(tmp_path / "song.mp3")
        raw = json.dumps({"format": {"tags": {"artist": "HITA \ufffd\ufffd", "title": "歌"}}})
        vm, _ = new_vm(raw={str(source): raw})
        asyncio.run(vm.scan(tmp_path))
        item = vm.items[0]
        assert item.new_name == source.name
        assert item.state is RenameState.UNCHANGED
        assert "编码损坏" in item.hint

    def test_mojibake_tags_are_repaired(self, tmp_path: Path) -> None:
        source = make_audio(tmp_path / "001-sing--音频怪物 - 笔墨稠.mp3")
        raw = json.dumps(
            {"format": {"tags": {"artist": "ÒôÆµ¹ÖÎï", "title": "±ÊÄ«³í"}}}
        )
        vm, _ = new_vm(raw={str(source): raw})
        asyncio.run(vm.scan(tmp_path))
        assert vm.items[0].new_name == "音频怪物-笔墨稠.mp3"


class TestViewModelConflicts:
    def test_duplicate_targets_are_conflicts(self, tmp_path: Path) -> None:
        first = make_audio(tmp_path / "我会好好的.m4a")
        second = make_audio(tmp_path / "王心凌 - 我会好好的.m4a")
        vm, _ = new_vm(
            {
                str(first): ("王心凌", "我会好好的"),
                str(second): ("王心凌", "我会好好的"),
            }
        )
        asyncio.run(vm.scan(tmp_path))
        assert vm.conflict_count == 2
        assert vm.pending_count == 0
        assert all("相同" in item.note for item in vm.items)
        assert vm.plan == ()

    def test_existing_target_file_is_conflict(self, tmp_path: Path) -> None:
        make_audio(tmp_path / EXAMPLE_TARGET)
        source = make_audio(tmp_path / EXAMPLE_SOURCE)
        vm, _ = new_vm({str(source): ("司南", "冬眠")})
        asyncio.run(vm.scan(tmp_path))
        items = {item.current_name: item for item in vm.items}
        changed = items[EXAMPLE_SOURCE]
        assert changed.state is RenameState.CONFLICT
        assert changed.note == "目标文件已存在"

    def test_invalid_edited_name_is_conflict(self, tmp_path: Path) -> None:
        source = make_audio(tmp_path / EXAMPLE_SOURCE)
        vm, _ = new_vm({str(source): ("司南", "冬眠")})
        asyncio.run(vm.scan(tmp_path))
        vm.set_new_name(0, "坏名字.mp3")
        assert vm.items[0].state is RenameState.CONFLICT
        assert "扩展名" in vm.items[0].note
        assert vm.plan == ()

    def test_unchanged_name_is_not_a_conflict(self, tmp_path: Path) -> None:
        source = make_audio(tmp_path / EXAMPLE_SOURCE)
        vm, _ = new_vm({str(source): ("司南", "冬眠")})
        asyncio.run(vm.scan(tmp_path))
        vm.set_new_name(0, EXAMPLE_SOURCE)
        assert vm.items[0].state is RenameState.UNCHANGED
        assert vm.work_count == 0
        assert vm.can_apply is False


class TestViewModelEditing:
    def test_edit_updates_state_and_can_apply(self, tmp_path: Path) -> None:
        source = make_audio(tmp_path / EXAMPLE_SOURCE)
        vm, _ = new_vm({str(source): ("司南", "冬眠")})
        asyncio.run(vm.scan(tmp_path))
        assert vm.can_apply is True

        vm.set_new_name(0, "司南-冬眠(现场版).m4a")
        item = vm.items[0]
        assert item.edited is True
        assert item.state is RenameState.PENDING
        assert vm.has_edits is True
        assert vm.plan == ((source.resolve(), "司南-冬眠(现场版).m4a"),)

        vm.reset_suggestion(0)
        assert vm.items[0].new_name == EXAMPLE_TARGET
        assert vm.items[0].edited is False

    def test_reset_all_restores_every_edited_row(self, tmp_path: Path) -> None:
        first = make_audio(tmp_path / EXAMPLE_SOURCE)
        second = make_audio(tmp_path / "0200.王茗-大眠.m4a")
        vm, _ = new_vm(
            {
                str(first): ("司南", "冬眠"),
                str(second): ("王茗", "大眠"),
            }
        )
        asyncio.run(vm.scan(tmp_path))
        vm.set_new_name(0, "x.m4a")
        vm.set_new_name(1, "y.m4a")
        assert vm.has_edits is True
        vm.reset_all()
        assert [item.new_name for item in vm.items] == [EXAMPLE_TARGET, "王茗-大眠.m4a"]
        assert vm.has_edits is False

    def test_out_of_range_index_is_ignored(self, tmp_path: Path) -> None:
        source = make_audio(tmp_path / EXAMPLE_SOURCE)
        vm, _ = new_vm({str(source): ("司南", "冬眠")})
        asyncio.run(vm.scan(tmp_path))
        vm.set_new_name(99, "x.m4a")
        vm.reset_suggestion(-1)
        assert vm.items[0].new_name == EXAMPLE_TARGET


class TestViewModelApply:
    def test_apply_renames_files_and_reports(self, tmp_path: Path) -> None:
        first = make_audio(tmp_path / EXAMPLE_SOURCE)
        second = make_audio(tmp_path / "0200.王茗-大眠.m4a")
        vm, _ = new_vm(
            {
                str(first): ("司南", "冬眠"),
                str(second): ("王茗", "大眠"),
            }
        )
        asyncio.run(vm.scan(tmp_path))
        assert vm.work_count == 2
        asyncio.run(vm.apply())

        assert (tmp_path / EXAMPLE_TARGET).exists()
        assert (tmp_path / "王茗-大眠.m4a").exists()
        assert not first.exists()
        assert all(item.state is RenameState.DONE for item in vm.items)
        assert all(item.note == "" for item in vm.items)
        assert vm.done_count == 2
        assert vm.report_text == "已重命名 2 个文件。"
        assert vm.report_failed is False
        assert vm.can_apply is False
        assert [item.current_name for item in vm.items] == [EXAMPLE_TARGET, "王茗-大眠.m4a"]

    def test_apply_uses_edited_name(self, tmp_path: Path) -> None:
        source = make_audio(tmp_path / EXAMPLE_SOURCE)
        vm, _ = new_vm({str(source): ("司南", "冬眠")})
        asyncio.run(vm.scan(tmp_path))
        vm.set_new_name(0, "司南-冬眠(现场版).m4a")
        asyncio.run(vm.apply())
        assert (tmp_path / "司南-冬眠(现场版).m4a").exists()

    def test_apply_ignores_conflict_rows(self, tmp_path: Path) -> None:
        make_audio(tmp_path / EXAMPLE_TARGET)
        source = make_audio(tmp_path / EXAMPLE_SOURCE)
        other = make_audio(tmp_path / "0200.王茗-大眠.m4a")
        vm, _ = new_vm(
            {
                str(source): ("司南", "冬眠"),
                str(other): ("王茗", "大眠"),
            }
        )
        asyncio.run(vm.scan(tmp_path))
        assert vm.work_count == 1
        asyncio.run(vm.apply())
        assert source.exists()  # 冲突行保持原名
        assert (tmp_path / "王茗-大眠.m4a").exists()
        assert vm.report_text == "已重命名 1 个文件。"

    def test_apply_failure_is_reported_and_retryable(self, tmp_path: Path) -> None:
        """改名失败的行标为「失败」并说明原因，仍可再次确认重试。"""
        source = make_audio(tmp_path / EXAMPLE_SOURCE)
        probe = FakeProbe({str(source): ("司南", "冬眠")})
        service = AudioRenameService(probe)
        real_rename = service.rename

        async def failing(plan: Sequence[tuple[Path, str]]) -> list[RenameResult]:
            return [
                RenameResult(source, source.with_name(name), ok=False, error="拒绝访问")
                for source, name in plan
            ]

        service.rename = failing  # type: ignore[method-assign]
        vm = AudioRenameViewModel(service)
        asyncio.run(vm.scan(tmp_path))
        asyncio.run(vm.apply())

        assert vm.items[0].state is RenameState.FAILED
        assert vm.items[0].note == "拒绝访问"
        assert vm.failed_count == 1
        assert vm.report_failed is True
        assert "失败 1 个" in vm.report_text
        assert vm.work_count == 1  # 仍算待办：可再次确认重试
        assert vm.can_apply is True
        assert source.exists()

        service.rename = real_rename  # type: ignore[method-assign]
        asyncio.run(vm.apply())
        assert vm.items[0].state is RenameState.DONE
        assert (tmp_path / EXAMPLE_TARGET).exists()
        assert vm.report_failed is False

    def test_error_and_report_are_cleared_by_edit(self, tmp_path: Path) -> None:
        source = make_audio(tmp_path / EXAMPLE_SOURCE)
        vm, _ = new_vm({str(source): ("司南", "冬眠")})
        asyncio.run(vm.scan(tmp_path))
        asyncio.run(vm.apply())
        assert vm.report_text
        vm.set_new_name(0, "新名字.m4a")
        assert vm.report_text == ""
        assert vm.items[0].state is RenameState.PENDING


def _mixed_vm(tmp_path: Path) -> tuple[AudioRenameViewModel, FakeProbe]:
    """四行混合场景（按扫描顺序）：

    0. 待重命名（有标签，建议名不同）
    1. 冲突（建议名指向已存在的文件）
    2. 无改动（无标签，保留原名）
    3. 无改动（那个已存在的同名文件本身）
    """
    pending = make_audio(tmp_path / EXAMPLE_SOURCE)
    make_audio(tmp_path / "无标签.m4a")
    conflict = make_audio(tmp_path / "0201.蒋雪儿-莫问归期.m4a")
    (tmp_path / "蒋雪儿-莫问归期.m4a").write_bytes(b"taken")
    vm, probe = new_vm(
        {
            str(pending): ("司南", "冬眠"),
            str(conflict): ("蒋雪儿", "莫问归期"),
        }
    )
    asyncio.run(vm.scan(tmp_path))
    return vm, probe


class TestViewModelFilter:
    """统计标签即筛选器：点了只看对应状态的行，数字就是行数。"""

    def test_default_shows_every_row(self, tmp_path: Path) -> None:
        vm, _ = _mixed_vm(tmp_path)
        assert vm.filter_state is None
        assert vm.filter_active is False
        assert [index for index, _ in vm.visible_rows] == [0, 1, 2, 3]
        assert len(vm.visible_rows) == vm.total_count == 4

    def test_filter_pending_shows_only_pending_rows(self, tmp_path: Path) -> None:
        vm, _ = _mixed_vm(tmp_path)
        vm.set_filter(RenameState.PENDING)
        assert vm.filter_state is RenameState.PENDING
        assert vm.filter_active is True
        assert len(vm.visible_rows) == vm.pending_count == 1
        index, item = vm.visible_rows[0]
        assert index == 0
        assert item.current_name == EXAMPLE_SOURCE
        assert item.state is RenameState.PENDING

    def test_filter_unchanged_keeps_original_index(self, tmp_path: Path) -> None:
        vm, _ = _mixed_vm(tmp_path)
        vm.set_filter(RenameState.UNCHANGED)
        assert len(vm.visible_rows) == vm.unchanged_count == 2
        assert [(index, item.current_name) for index, item in vm.visible_rows] == [
            (2, "无标签.m4a"),
            (3, "蒋雪儿-莫问归期.m4a"),
        ]

    def test_clicking_active_filter_again_returns_to_all(self, tmp_path: Path) -> None:
        vm, _ = _mixed_vm(tmp_path)
        vm.set_filter(RenameState.PENDING)
        vm.set_filter(RenameState.PENDING)
        assert vm.filter_state is None
        assert len(vm.visible_rows) == 4

    def test_switch_between_filters(self, tmp_path: Path) -> None:
        vm, _ = _mixed_vm(tmp_path)
        vm.set_filter(RenameState.PENDING)
        vm.set_filter(RenameState.CONFLICT)
        assert [item.state for _, item in vm.visible_rows] == [RenameState.CONFLICT]
        vm.set_filter(None)
        assert vm.filter_state is None

    def test_edit_uses_original_index_and_row_stays_visible(self, tmp_path: Path) -> None:
        """筛选「待重命名」时编辑成非法名称：行仍留在筛选里（不因中途冲突消失）。"""
        vm, _ = _mixed_vm(tmp_path)
        vm.set_filter(RenameState.PENDING)
        index, _ = vm.visible_rows[0]
        vm.set_new_name(index, "冬眠")  # 中途缺扩展名 → 冲突
        assert vm.items[0].state is RenameState.CONFLICT
        assert [row_index for row_index, _ in vm.visible_rows] == [0]
        vm.set_new_name(0, "司南-冬眠(现场版).m4a")
        assert vm.items[0].state is RenameState.PENDING
        assert len(vm.visible_rows) == 1

    def test_row_edited_into_pending_joins_the_pending_filter(self, tmp_path: Path) -> None:
        """筛选按实时状态匹配：把「无改动」行改成合法新名，它变成待重命名并出现在筛选里。"""
        vm, _ = _mixed_vm(tmp_path)
        vm.set_filter(RenameState.PENDING)
        vm.set_new_name(2, "无标签-新名字.m4a")
        assert vm.items[2].state is RenameState.PENDING
        assert [row_index for row_index, _ in vm.visible_rows] == [0, 2]
        assert len(vm.visible_rows) == vm.pending_count == 2

    def test_switching_filter_clears_pinned_rows(self, tmp_path: Path) -> None:
        vm, _ = _mixed_vm(tmp_path)
        vm.set_filter(RenameState.PENDING)
        vm.set_new_name(0, "")  # 编辑中 → 冲突，被钉在「待重命名」筛选里
        assert len(vm.visible_rows) == 1
        vm.set_filter(RenameState.UNCHANGED)
        vm.set_filter(RenameState.PENDING)
        assert vm.visible_rows == ()

    def test_apply_under_filter_falls_back_to_all_when_nothing_matches(
        self, tmp_path: Path
    ) -> None:
        vm, _ = _mixed_vm(tmp_path)
        vm.set_filter(RenameState.PENDING)
        asyncio.run(vm.apply())
        assert vm.done_count == 1
        assert vm.filter_state is None
        assert len(vm.visible_rows) == vm.total_count == 4

    def test_rescan_clears_filter(self, tmp_path: Path) -> None:
        vm, _ = _mixed_vm(tmp_path)
        vm.set_filter(RenameState.PENDING)
        asyncio.run(vm.scan(tmp_path))
        assert vm.filter_state is None

    def test_reset_all_clears_pinned_rows(self, tmp_path: Path) -> None:
        vm, _ = _mixed_vm(tmp_path)
        vm.set_filter(RenameState.PENDING)
        vm.set_new_name(0, "改名.m4a")
        vm.set_new_name(0, "")  # 冲突，钉住
        assert len(vm.visible_rows) == 1
        vm.reset_all()
        assert vm.items[0].state is RenameState.PENDING
        assert len(vm.visible_rows) == 1


class TestRenameToolCatalog:
    def test_audio_rename_is_registered_under_audio(self) -> None:
        entry = find_tool(AUDIO_RENAME_KEY)
        assert entry is not None
        assert entry.category == "audio"
        assert entry.label == "文件重命名"
        assert entry.available is True
        assert tool_route(AUDIO_RENAME_KEY) == "/tools/audio-rename"
        assert menu_key_for_location("/tools/audio-rename") == AUDIO_RENAME_KEY