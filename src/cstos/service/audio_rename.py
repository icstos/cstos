"""音频文件重命名：命名规则、标签读取与安全的批量改名。

分两层：

* **纯函数**（:func:`sanitize_component` / :func:`propose_name` /
  :func:`validate_new_name` / :func:`scan_audio_files` / :func:`parse_tags`）——
  输入确定、输出确定，可直接单元测试与人工复算；
* **服务**（:class:`AudioRenameService`）—— 只依赖 :class:`~infra.protocols.MediaProbe`
  抽象，负责并发读取标签与两阶段批量改名（:func:`apply_renames`）。

命名规则：``歌手-歌名.后缀``（例：``0199.司南-冬眠.m4a`` → ``司南-冬眠.m4a``）。
歌手与歌名取自音频内嵌标签（ffprobe 读取的 ``artist`` / ``title``）；任一缺失时
不给出建议，保留原文件名。规则只给出**建议**，是否应用由用户逐行确认。
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import uuid
from collections.abc import Callable, Sequence
from pathlib import Path

from cstos.infra.protocols import MediaProbe
from cstos.models.audio_rename import AudioTags, RenameResult
from cstos.models.media import AUDIO_SOURCE_FORMATS

NAME_SEPARATOR = "-"
"""歌手与歌名之间的连接符：``歌手-歌名.后缀``。"""

MAX_PARALLEL_READS = 6
"""并发读取标签的 ffprobe 进程上限：再多收益很小，反而抢 CPU / 句柄。"""

_AUDIO_SUFFIXES: frozenset[str] = frozenset(f".{fmt}" for fmt in AUDIO_SOURCE_FORMATS)
"""可被扫描的音频扩展名（小写、含点）。"""

_ILLEGAL_CHARS: frozenset[str] = frozenset('<>:"/\\|?*')
"""Windows 文件名不允许出现的字符。"""

_WHITESPACE_RUN = re.compile(r"\s+")
"""连续空白（含全角空格以外的各类空白）：折叠成单个普通空格。"""

_PROBE_ARGUMENTS: tuple[str, ...] = (
    "-v",
    "error",
    "-show_entries",
    "format_tags=title,artist",
    "-of",
    "json",
)
"""读取容器级标签的 ffprobe 参数（末尾追加文件路径）。"""


# ── 纯函数：扫描、命名与校验 ────────────────────────────────


def scan_audio_files(folder: Path) -> tuple[Path, ...]:
    """递归扫描文件夹内的全部音频文件（绝对路径，按路径不区分大小写排序）。

    Args:
        folder: 要扫描的文件夹。

    Returns:
        音频文件路径元组；文件夹不存在时为空元组。
    """
    root = folder.expanduser()
    if not root.is_dir():
        return ()
    files = [
        path
        for path in root.resolve().rglob("*")
        if path.is_file() and path.suffix.lower() in _AUDIO_SUFFIXES
    ]
    return tuple(sorted(files, key=lambda path: str(path).casefold()))


def sanitize_component(text: str) -> str:
    """清理名称片段：非法字符与控制字符换成空格，空白折叠，去掉首尾空白与点。

    Windows 文件名不允许 ``< > : " / \\ | ? *`` 与控制字符，也不允许以空格或点
    结尾，因此标签里带这些内容时要先清理，避免生成放不进文件系统的名字。

    Args:
        text: 原始片段（如歌手名）。

    Returns:
        可安全用于文件名的片段；全是非法内容时返回空串。
    """
    translated = "".join(
        " " if char in _ILLEGAL_CHARS or ord(char) < 32 else char for char in text
    )
    collapsed = _WHITESPACE_RUN.sub(" ", translated).strip()
    return collapsed.strip(" .")


def propose_name(tags: AudioTags, suffix: str) -> str:
    """按「歌手-歌名.后缀」给出建议文件名。

    歌手与歌名任一缺失（或标签读取失败）时不给建议，返回空串 —— 由调用方保留
    原文件名，绝不猜。

    Args:
        tags: 文件标签。
        suffix: 原文件扩展名（含点，如 ``.m4a``）。

    Returns:
        建议的新文件名；没有建议时为空串。
    """
    if not tags.complete:
        return ""
    artist = sanitize_component(tags.artist)
    title = sanitize_component(tags.title)
    if not artist or not title:
        return ""
    return f"{artist}{NAME_SEPARATOR}{title}{suffix}"


def validate_new_name(name: str, *, suffix: str) -> str:
    """校验新文件名（可人工修改后的值）；返回错误文案，空串表示合法。

    规则：非空、首尾无空白、不含路径分隔符与非法字符、扩展名与原文件一致
    （本工具只改名字，不换格式）。

    Args:
        name: 新文件名（不含目录）。
        suffix: 原文件扩展名（含点，如 ``.m4a``）。

    Returns:
        错误文案；合法时为空串。
    """
    if not name:
        return "新名称不能为空"
    if name != name.strip():
        return "名称首尾不能有空白"
    if any(char in _ILLEGAL_CHARS or ord(char) < 32 for char in name):
        return '名称不能包含 \\ / : * ? " < > | 等非法字符'
    if Path(name).suffix.lower() != suffix.lower():
        return f"扩展名需保持为 {suffix}"
    if not Path(name).stem.strip(" ."):
        return "新名称不能为空"
    return ""


def repair_mojibake(text: str) -> str:
    """修复「GBK 字节被当成 Latin-1」的乱码标签（老中文 MP3 的常见问题）。

    FFmpeg 按 ID3 声明的编码（常被错写成 ISO-8859-1）把字节逐字转成 UTF-8，
    于是「音频怪物」会变成「ÒôÆµ¹ÖÎï」。这里把文本按 Latin-1 还原回字节，
    再用 GB2312 解码：GB2312 只含常用简体汉字与中文标点，像「Björk」这类正常
    的拉丁字母标签通常直接解码失败而原样保留，不会误伤。

    Args:
        text: 标签原文。

    Returns:
        修复后的文本；不像这种乱码、或修复结果不是中文时原样返回。
    """
    try:
        raw = text.encode("latin-1")
    except UnicodeEncodeError:
        return text  # 含 Latin-1 之外的字符（含正常中文）→ 不是这种乱码
    if not any(byte >= 0x80 for byte in raw):
        return text  # 纯 ASCII 无需修复
    try:
        repaired = raw.decode("gb2312")
    except UnicodeDecodeError:
        return text
    return repaired if any(_is_cjk(char) for char in repaired) else text


def _is_cjk(char: str) -> bool:
    """是否属于中日韩文字或中文标点（用于判断乱码修复结果是否可信）。"""
    return "一" <= char <= "鿿" or "　" <= char <= "〿"


def parse_tags(payload: str) -> AudioTags:
    """解析 ``ffprobe -of json`` 的标签输出，取歌手与歌名。

    Args:
        payload: ffprobe 输出的 JSON 文本。

    Returns:
        歌手 / 歌名标签（已修复常见的中文乱码）；输出不是合法 JSON 时返回带
        ``error`` 的空标签。
    """
    try:
        data = json.loads(payload or "{}")
    except json.JSONDecodeError:
        return AudioTags(error="无法解析 ffprobe 输出")
    raw = data.get("format", {}).get("tags", {}) if isinstance(data, dict) else {}
    if not isinstance(raw, dict):
        return AudioTags()
    tags = {str(key).lower(): str(value).strip() for key, value in raw.items()}
    artist = repair_mojibake(tags.get("artist", ""))
    title = repair_mojibake(tags.get("title", ""))
    if "�" in artist or "�" in title:
        return AudioTags(error="标签文字编码损坏")
    return AudioTags(artist=artist, title=title)


# ── 纯函数：两阶段改名 ──────────────────────────────────────


_MAX_ERROR_LENGTH = 48
"""失败原因的展示上限（字符）。"""


def _short_detail(text: str) -> str:
    """把 ffprobe 的错误输出压成一行短句：去掉「[模块 @ 地址]」前缀并截断过长内容。"""
    line = next((row.strip() for row in text.splitlines() if row.strip()), "")
    if "] " in line:
        line = line.split("] ", 1)[1]
    if len(line) > _MAX_ERROR_LENGTH:
        return line[: _MAX_ERROR_LENGTH - 1] + "…"
    return line


def _reason(error: OSError) -> str:
    """把 ``OSError`` 收敛成一行可展示的原因。"""
    return error.strerror or str(error)


def _restore(temporary: Path, source: Path) -> str:
    """把临时文件挪回原名；成功返回空串，失败返回原因。"""
    try:
        os.rename(temporary, source)
    except OSError as error:
        return _reason(error)
    return ""


def _scratch_path(source: Path) -> Path:
    """为两阶段改名挑一个同目录、同扩展名的临时名（保证不与现有文件重名）。"""
    while True:
        token = uuid.uuid4().hex[:8]
        candidate = source.with_name(f"{source.stem}.{token}.renaming{source.suffix}")
        if not candidate.exists():
            return candidate


def apply_renames(entries: Sequence[tuple[Path, Path]]) -> list[RenameResult]:
    """两阶段批量改名：源文件 → 同目录临时名 → 目标名。

    先全部挪到临时名，再逐个落到目标名，因此支持「互换 / 链式」改名
    （A→B、B→A 不会互相覆盖）；第二阶段失败时把该文件挪回原名。
    调用方负责先排除目标已存在的冲突项（校验见视图模型的状态判定）。

    Args:
        entries: ``(源路径, 目标路径)`` 列表。

    Returns:
        与 ``entries`` 一一对应的结果（顺序一致）。
    """
    results: list[RenameResult | None] = [None] * len(entries)
    staged: list[tuple[int, Path, Path, Path]] = []

    for index, (source, target) in enumerate(entries):
        temporary = _scratch_path(source)
        try:
            os.rename(source, temporary)
        except OSError as error:
            results[index] = RenameResult(
                source, target, ok=False, error=_reason(error)
            )
            continue
        staged.append((index, temporary, source, target))

    for index, temporary, source, target in staged:
        try:
            os.rename(temporary, target)
        except OSError as error:
            rollback = _restore(temporary, source)
            note = _reason(error)
            if rollback:
                note = f"{note}；未能恢复原名：{rollback}"
            results[index] = RenameResult(source, target, ok=False, error=note)
        else:
            results[index] = RenameResult(source, target, ok=True)

    return [result for result in results if result is not None]


# ── 业务服务 ────────────────────────────────────────────────


class AudioRenameService:
    """音频文件重命名的业务服务。

    Args:
        probe: 标签探测程序（ffprobe）抽象。
    """

    def __init__(self, probe: MediaProbe) -> None:
        self._probe = probe

    @property
    def probe_path(self) -> str | None:
        """ffprobe 可执行文件路径；未安装为 ``None``。"""
        return self._probe.executable

    @property
    def available(self) -> bool:
        """本机是否可用（能找到 ffprobe）。"""
        return self._probe.executable is not None

    def scan(self, folder: Path) -> tuple[Path, ...]:
        """递归扫描文件夹内的音频文件（见 :func:`scan_audio_files`）。"""
        return scan_audio_files(folder)

    async def read_tags(
        self,
        paths: Sequence[Path],
        *,
        progress: Callable[[int, int], None] | None = None,
    ) -> dict[Path, AudioTags]:
        """并发读取一批音频文件的歌手 / 歌名标签。

        Args:
            paths: 音频文件路径列表。
            progress: 进度回调 ``(已完成数, 总数)``；每读完一个文件调用一次。

        Returns:
            路径 → 标签；读取失败的文件返回带 ``error`` 的空标签。
        """
        if not paths:
            return {}
        gate = asyncio.Semaphore(MAX_PARALLEL_READS)
        total = len(paths)
        finished = 0

        async def read_one(path: Path) -> AudioTags:
            nonlocal finished
            async with gate:
                tags = await self._read_one(path)
            finished += 1
            if progress is not None:
                progress(finished, total)
            return tags

        results = await asyncio.gather(*(read_one(path) for path in paths))
        return dict(zip(paths, results, strict=True))

    async def _read_one(self, path: Path) -> AudioTags:
        """读取单个文件的标签；失败原因收敛在返回值里。"""
        result = await self._probe.run((*_PROBE_ARGUMENTS, str(path)))
        if not result.ok:
            return AudioTags(error=_short_detail(result.stderr) or "ffprobe 读取失败")
        return parse_tags(result.stdout)

    async def rename(self, plan: Sequence[tuple[Path, str]]) -> list[RenameResult]:
        """按计划批量改名（文件操作放在工作线程里执行，不阻塞事件循环）。

        Args:
            plan: ``(源文件, 新文件名)`` 列表；新文件名与原名相同的项自动跳过。

        Returns:
            每个参与改名的文件一条结果；计划为空时返回空列表。
        """
        entries = [
            (source, source.with_name(name))
            for source, name in plan
            if name != source.name
        ]
        if not entries:
            return []
        return await asyncio.to_thread(apply_renames, entries)


__all__ = [
    "MAX_PARALLEL_READS",
    "NAME_SEPARATOR",
    "AudioRenameService",
    "apply_renames",
    "parse_tags",
    "propose_name",
    "repair_mojibake",
    "sanitize_component",
    "scan_audio_files",
    "validate_new_name",
]