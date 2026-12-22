"""音频 › 格式转换页：输入选择、转换参数、异步执行与结果列表。

页面分三段卡片（输入 → 参数 → 计划与结果），每段只读取视图模型的状态、
把交互转成视图模型调用。文件 / 文件夹 / 输出目录都走系统原生对话框
（:class:`ui.FileDialog`，由视图 ``await`` 后把结果回喂给视图模型）。

转换是异步的：点「开始转换」后用 ``page.run_task`` 调度 ``vm.start``，
进度与每个文件的状态由视图模型逐项通知刷新；「取消」取消同一个任务。
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import ui

from cstos.models import (
    AAC_CBR_BITRATE,
    AAC_CUTOFF_HZ,
    AAC_VBR_QUALITY,
    AUDIO_SOURCE_FORMATS,
    AUDIO_TARGET_FORMATS,
    COVER_QUALITY_MAX,
    COVER_QUALITY_MIN,
    BitrateMode,
    ConversionTask,
    InputMode,
    TaskState,
)
from cstos.view.contexts import use_container
from cstos.view.design import (
    CONTENT_PADDING,
    FONT_BODY,
    FONT_HEADLINE,
    FONT_SMALL,
    LG,
    MD,
    RADIUS_FULL,
    RADIUS_LG,
    RADIUS_MD,
    SM,
    TOOL_CONTENT_MAX_WIDTH,
    XL,
    XS,
    Palette,
)
from cstos.view.hooks import use_palette, use_view_model
from cstos.view.icons import resolve_icon
from cstos.view.widgets.buttons import (
    primary_button,
    secondary_button,
    text_button,
)
from cstos.view.widgets.cards import hairline, section_card, tag
from cstos.view.widgets.fields import form_field
from cstos.viewmodel.audio_conversion import AudioConversionViewModel, format_size

_FIELD_LABEL_WIDTH = 104
"""表单左侧标签列宽（与 SelectBox 默认标签列观感一致）。"""
_FILE_ROW_HEIGHT = 38
_FILE_LIST_MAX_HEIGHT = _FILE_ROW_HEIGHT * 4
_TASK_ROW_HEIGHT = 58
_TASK_LIST_MAX_HEIGHT = _TASK_ROW_HEIGHT * 7
_PROGRESS_WIDTH = 200

_COVER_NOTE = (
    "封面统一转码为标准 4:2:0 baseline JPEG（{codec}），长边等比缩到最多 1000px，"
    "再标记为专辑封面（attached_pic）：输出一定带封面，Windows / macOS / iOS 与车载设备都能显示；"
    "源文件没有封面或小于 1000px 时自动保留原样。"
)
"""封面处理说明（``{codec}`` 会替换为实际编码参数）。"""

_BITRATE_NOTES: dict[BitrateMode, str] = {
    BitrateMode.CBR: (
        "AAC-LC · twoloop 双循环最优编码 · 恒定 {bitrate}（-b:a {bitrate}）· "
        "截止 {cutoff} Hz（-cutoff {cutoff}）。"
    ),
    BitrateMode.VBR: (
        "AAC-LC · twoloop 双循环最优编码 · 可变码率（-q:a {quality:g}，平均约 160–200 kbps，"
        "音质与体积更均衡）· 截止 {cutoff} Hz（-cutoff {cutoff}）。"
    ),
}
"""码率策略 → 一句话说明。"""

_BITRATE_UNSUPPORTED_NOTE = (
    "当前输出格式（{format}）使用固定编码参数，码率策略仅对 M4A（AAC）生效。"
)
"""目标格式不支持码率策略时的说明。"""

_COVER_UNSUPPORTED_NOTE = "当前输出格式（{format}）不支持封面：封面不写入（-vn），其余参数照常生效。"
"""目标格式不支持封面时的说明。"""

_PRESET_NOTES: dict[str, str] = {
    "m4a": "M4A 预设：原生 AAC（AAC-LC · twoloop）—— 听感接近无损，体积通常只有 FLAC 的四分之一左右，并保留封面与标签。",
    "mp3": "MP3 预设：LAME VBR q2（约 190 kbps）—— 兼容性最好，几乎所有播放器都能打开。",
    "flac": "FLAC 预设：无损压缩（压缩级别 5）—— 音质与源文件一致，体积通常大于 M4A。",
    "wav": "WAV 预设：PCM 16-bit 无损 —— 体积最大；WAV 容器不支持封面，因此不写入封面。",
}


# ── 纯展示小件 ──────────────────────────────────────────────


def _group_heading(
    palette: Palette,
    *,
    icon: str,
    text: str,
    trailing: ui.Control | None = None,
) -> ui.Row:
    """参数分组的小标题：图标 + 名称（+ 可选尾部标签）。"""
    controls: list[ui.Control] = [
        ui.Icon(resolve_icon(icon), size=16, color=palette.muted),
        ui.Text(
            text,
            size=FONT_SMALL,
            weight=ui.FontWeight.W_600,
            color=palette.muted,
        ),
    ]
    if trailing is not None:
        controls.append(trailing)
    return ui.Row(
        controls,
        spacing=SM,
        vertical_alignment=ui.CrossAxisAlignment.CENTER,
    )


def _cover_note(vm: AudioConversionViewModel) -> str:
    """封面处理的一句话说明（不支持的格式给出明确原因）。"""
    if not vm.cover_controls_enabled:
        return _COVER_UNSUPPORTED_NOTE.format(format=vm.target_format.upper())
    codec = f"-c:v mjpeg -q:v {vm.cover_quality} -pix_fmt yuvj420p"
    return _COVER_NOTE.format(codec=codec)


def _bitrate_note(vm: AudioConversionViewModel) -> str:
    """码率策略的一句话说明（不支持的格式给出明确原因）。"""
    if not vm.bitrate_mode_enabled:
        return _BITRATE_UNSUPPORTED_NOTE.format(format=vm.target_format.upper())
    return _BITRATE_NOTES[vm.bitrate_mode].format(
        bitrate=AAC_CBR_BITRATE,
        quality=AAC_VBR_QUALITY,
        cutoff=AAC_CUTOFF_HZ,
    )


def _output_hint(vm: AudioConversionViewModel) -> str:
    """输出位置的一句话说明（随「保存至输入文件夹」与实际目标目录变化）。"""
    if not vm.output_ready:
        return (
            "未指定输出目录：点击「选择目录…」或直接填写路径；"
            "文件夹输入会在该目录下保留原有子目录结构。"
        )
    return f"输出到：{vm.output_target_text}；文件夹输入时保留原有子目录结构。"


def _hint(palette: Palette, text: str, *, icon: str = "INFO_OUTLINE") -> ui.Row:
    """带图标的辅助说明行。"""
    return ui.Row(
        [
            ui.Icon(resolve_icon(icon), size=14, color=palette.muted),
            ui.Text(text, size=FONT_SMALL, color=palette.muted, expand=True),
        ],
        spacing=SM,
        vertical_alignment=ui.CrossAxisAlignment.CENTER,
    )


def _banner(palette: Palette, text: str, *, danger: bool = False) -> ui.Container:
    """提示条：危险提示用危险色，其余用次要文字色；底色取前景色 8% 的淡底。"""
    color = palette.danger if danger else palette.muted
    icon = "ERROR_OUTLINE" if danger else "INFO_OUTLINE"
    return ui.Container(
        bgcolor=ui.Colors.with_opacity(0.08, color),
        border_radius=RADIUS_MD,
        padding=ui.Padding.symmetric(horizontal=MD, vertical=SM),
        content=ui.Row(
            [
                ui.Icon(resolve_icon(icon), size=16, color=color),
                ui.Text(text, size=FONT_SMALL, color=color, expand=True),
            ],
            spacing=SM,
            vertical_alignment=ui.CrossAxisAlignment.CENTER,
        ),
    )


def _preset_note(target_format: str) -> str:
    """当前输出格式的编码预设说明。"""
    return _PRESET_NOTES.get(target_format, "")


def _safe_size(path: Path) -> int:
    """读取文件字节数；文件不可读时按 0 处理。"""
    try:
        return path.stat().st_size
    except OSError:
        return 0


def _state_visual(
    state: TaskState, palette: Palette
) -> tuple[str, ui.IconData, str]:
    """任务状态 → (中文标签, 图标, 语义色)。"""
    if state is TaskState.RUNNING:
        return "转换中", resolve_icon("AUTORENEW"), palette.accent
    if state is TaskState.DONE:
        return "已完成", resolve_icon("CHECK_CIRCLE"), palette.success
    if state is TaskState.FAILED:
        return "失败", resolve_icon("ERROR_OUTLINE"), palette.danger
    if state is TaskState.SKIPPED:
        return "已跳过", resolve_icon("REMOVE_CIRCLE_OUTLINE"), palette.muted
    if state is TaskState.CANCELLED:
        return "已取消", resolve_icon("CANCEL_OUTLINED"), palette.muted
    return "待转换", resolve_icon("SCHEDULE"), palette.muted


def _file_row(
    path: Path,
    palette: Palette,
    on_remove: Callable[[Path], None],
) -> ui.Container:
    """已选文件行：类型图标 + 文件名 + 体积 + 移除按钮。"""
    return ui.Container(
        height=_FILE_ROW_HEIGHT,
        padding=ui.Padding.symmetric(horizontal=XS),
        content=ui.Row(
            [
                ui.Icon(
                    ui.Icons.AUDIO_FILE_OUTLINED, size=16, color=palette.muted
                ),
                ui.Text(
                    path.name,
                    size=FONT_BODY,
                    color=palette.text,
                    no_wrap=True,
                    overflow=ui.TextOverflow.ELLIPSIS,
                    expand=True,
                    tooltip=str(path),
                ),
                ui.Text(
                    format_size(_safe_size(path)),
                    size=FONT_SMALL,
                    color=palette.muted,
                    no_wrap=True,
                ),
                ui.IconButton(
                    icon=ui.Icons.CLOSE,
                    icon_size=14,
                    icon_color=palette.muted,
                    width=28,
                    height=28,
                    tooltip="移除",
                    on_click=lambda _: on_remove(path),
                ),
            ],
            spacing=SM,
            vertical_alignment=ui.CrossAxisAlignment.CENTER,
        ),
    )


def _task_row(task: ConversionTask, palette: Palette) -> ui.Container:
    """计划 / 结果行：状态图标 + 源文件名 + 输出位置与说明 + 状态标签。"""
    label, icon, color = _state_visual(task.state, palette)
    detail = f"→ {task.output}"
    if task.note:
        detail = f"{detail} · {task.note}"
    failed = task.state is TaskState.FAILED
    return ui.Container(
        height=_TASK_ROW_HEIGHT,
        padding=ui.Padding.symmetric(horizontal=XS),
        content=ui.Row(
            [
                ui.Container(
                    width=24,
                    height=24,
                    alignment=ui.Alignment.CENTER,
                    content=ui.Icon(icon, size=18, color=color),
                ),
                ui.Column(
                    [
                        ui.Text(
                            task.source.name,
                            size=FONT_BODY,
                            weight=ui.FontWeight.W_500,
                            color=palette.text,
                            no_wrap=True,
                            overflow=ui.TextOverflow.ELLIPSIS,
                            tooltip=str(task.source),
                        ),
                        ui.Text(
                            detail,
                            size=FONT_SMALL,
                            color=palette.danger if failed else palette.muted,
                            no_wrap=True,
                            overflow=ui.TextOverflow.ELLIPSIS,
                            tooltip=detail,
                        ),
                    ],
                    spacing=2,
                    expand=True,
                ),
                tag(palette, label, color=color),
            ],
            spacing=SM,
            vertical_alignment=ui.CrossAxisAlignment.CENTER,
        ),
    )


def _summary_text(vm: AudioConversionViewModel) -> str:
    """批次结束后的统计摘要：完成 / 失败 / 跳过 / 取消 / 用时。"""
    parts = [f"完成 {vm.done_count}"]
    if vm.failed_count:
        parts.append(f"失败 {vm.failed_count}")
    if vm.skipped_count:
        parts.append(f"跳过 {vm.skipped_count}")
    if vm.cancelled_count:
        parts.append(f"取消 {vm.cancelled_count}")
    parts.append(f"用时 {vm.elapsed:.1f} 秒")
    return " · ".join(parts)


def _mono_text(text: str, palette: Palette) -> ui.Text:
    """等宽字体文本（命令行预览），可选中复制。"""
    return ui.Text(
        text,
        size=FONT_SMALL,
        color=palette.text,
        selectable=True,
        font_family=ui.core.monospace_family(),
        font_family_fallback=ui.core.monospace_font_fallback(),
    )


# ── 页面 ────────────────────────────────────────────────────


@ui.component
def AudioConvertView() -> ui.Control:
    """音频 › 格式转换页。

    Returns:
        可滚动的表单页容器。
    """
    palette = use_palette()
    vm = use_view_model(use_container().audio_conversion)
    dialog = ui.use_ref(ui.FileDialog).current
    task_holder = ui.use_ref(None)
    page = ui.context.page

    # ── 系统对话框（原生选择，结果回喂视图模型）──────────────

    async def choose_files() -> None:
        """选择音频文件（多选，按当前待转换格式过滤）。"""
        try:
            picked = await dialog.pick_files(
                title=f"选择 .{vm.source_format} 音频文件",
                extensions=[vm.source_format],
                multiple=True,
            )
        except ui.FileDialogError as error:
            vm.report_problem(f"无法打开文件选择框：{error}")
            return
        if picked:
            vm.set_files(picked)

    async def choose_folder() -> None:
        """选择要扫描的音频文件夹。"""
        try:
            folder = await dialog.pick_directory(title="选择音频文件夹")
        except ui.FileDialogError as error:
            vm.report_problem(f"无法打开文件夹选择框：{error}")
            return
        if folder is not None:
            vm.set_folder(folder)

    async def choose_output_dir() -> None:
        """选择输出目录。"""
        try:
            folder = await dialog.pick_directory(title="选择输出目录")
        except ui.FileDialogError as error:
            vm.report_problem(f"无法打开文件夹选择框：{error}")
            return
        if folder is not None:
            vm.set_output_dir(str(folder))

    # ── 同步交互 ────────────────────────────────────────────

    def switch_bitrate_mode(event: ui.ControlEvent) -> None:
        """码率策略分段按钮：CBR 192 kbps / VBR 均衡。"""
        selected = event.control.selected or set()
        if selected:
            vm.set_bitrate_mode(BitrateMode(next(iter(selected))))

    def switch_mode(event: ui.ControlEvent) -> None:
        """输入方式分段按钮：文件 / 文件夹。"""
        selected = event.control.selected or set()
        if selected:
            vm.set_input_mode(InputMode(next(iter(selected))))

    def change_source_format(event: ui.ControlEvent) -> None:
        """待转换格式下拉。"""
        value = event.control.value
        if value:
            vm.set_source_format(str(value))

    def change_target_format(event: ui.ControlEvent) -> None:
        """输出格式下拉。"""
        value = event.control.value
        if value:
            vm.set_target_format(str(value))

    def start_conversion() -> None:
        """点击「开始转换」：把异步批处理交给事件循环调度。"""
        task_holder.current = page.run_task(vm.start)

    def cancel_conversion(_: ui.ControlEvent) -> None:
        """点击「取消」（cs-ui Button 会把事件传进来）：取消正在运行的批处理任务。"""
        task = task_holder.current
        if task is not None and not task.done():
            task.cancel()

    def clear_output_dir() -> None:
        """清空自定义输出路径（之后需重新选择目录或勾选「保存至输入文件夹」）。"""
        vm.set_output_dir("")

    # ── 派生状态 ────────────────────────────────────────────

    tasks = vm.tasks
    files_mode = vm.input_mode is InputMode.FILES

    # ── 标题 ────────────────────────────────────────────────

    heading = ui.Row(
        [
            ui.Container(
                width=52,
                height=52,
                border_radius=RADIUS_LG,
                bgcolor=palette.accent_soft,
                alignment=ui.Alignment.CENTER,
                content=ui.Icon(
                    resolve_icon("AUDIO_FILE_OUTLINED"),
                    size=26,
                    color=palette.accent,
                ),
            ),
            ui.Column(
                [
                    ui.Row(
                        [
                            ui.Text(
                                "格式转换",
                                size=FONT_HEADLINE,
                                weight=ui.FontWeight.W_700,
                                color=palette.text,
                            ),
                            tag(
                                palette,
                                "音频",
                                color=palette.accent,
                                background=palette.accent_soft,
                            ),
                        ],
                        spacing=SM,
                        vertical_alignment=ui.CrossAxisAlignment.CENTER,
                    ),
                    ui.Text(
                        "把 FLAC、WAV 等音频转为 M4A / MP3 等格式 · 本地 FFmpeg 处理，保留封面与元数据",
                        size=FONT_SMALL,
                        color=palette.muted,
                    ),
                ],
                spacing=XS,
                expand=True,
            ),
        ],
        spacing=MD,
        vertical_alignment=ui.CrossAxisAlignment.CENTER,
    )

    # ── 1 · 输入 ────────────────────────────────────────────

    mode_row: list[ui.Control] = [
        ui.SegmentedButton(
            segments=[
                ui.Segment(value=InputMode.FILES.value, label="文件"),
                ui.Segment(value=InputMode.FOLDER.value, label="文件夹"),
            ],
            selected={vm.input_mode.value},
            allow_empty_selection=False,
            disabled=vm.is_running,
            on_change=switch_mode,
        ),
        ui.Container(expand=True),
    ]
    if files_mode and vm.files:
        mode_row.append(text_button(palette, "清空", vm.clear_files))
    mode_row.append(
        secondary_button(
            palette,
            "选择文件…" if files_mode else "选择文件夹…",
            choose_files if files_mode else choose_folder,
            icon=resolve_icon("DESCRIPTION_OUTLINED" if files_mode else "FOLDER_OPEN"),
            disabled=vm.is_running,
        )
    )
    input_controls: list[ui.Control] = [
        ui.Row(mode_row, spacing=SM, vertical_alignment=ui.CrossAxisAlignment.CENTER)
    ]
    if files_mode:
        if vm.files:
            input_controls.append(
                ui.Container(
                    border=ui.Border.all(1, palette.border),
                    border_radius=RADIUS_MD,
                    padding=ui.Padding.symmetric(horizontal=SM, vertical=XS),
                    content=ui.Column(
                        [
                            _file_row(path, palette, vm.remove_file)
                            for path in vm.files
                        ],
                        spacing=0,
                        scroll=ui.ScrollMode.AUTO,
                        height=min(
                            len(vm.files) * _FILE_ROW_HEIGHT, _FILE_LIST_MAX_HEIGHT
                        ),
                    ),
                )
            )
        else:
            input_controls.append(
                _hint(
                    palette,
                    f"尚未选择文件 · 可一次多选 .{vm.source_format} 文件",
                )
            )
    elif vm.folder is None:
        input_controls.append(
            _hint(
                palette,
                f"尚未选择文件夹 · 将递归扫描其中所有 .{vm.source_format} 文件",
            )
        )
    else:
        folder = vm.folder
        count = vm.folder_count
        input_controls.append(
            ui.Container(
                padding=ui.Padding.symmetric(horizontal=SM, vertical=SM),
                bgcolor=palette.field,
                border_radius=RADIUS_MD,
                content=ui.Row(
                    [
                        ui.Icon(
                            resolve_icon("FOLDER_OPEN"),
                            size=18,
                            color=palette.accent,
                        ),
                        ui.Column(
                            [
                                ui.Text(
                                    folder.name,
                                    size=FONT_BODY,
                                    weight=ui.FontWeight.W_500,
                                    color=palette.text,
                                ),
                                ui.Text(
                                    str(folder),
                                    size=FONT_SMALL,
                                    color=palette.muted,
                                    no_wrap=True,
                                    overflow=ui.TextOverflow.ELLIPSIS,
                                    tooltip=str(folder),
                                ),
                            ],
                            spacing=2,
                            expand=True,
                        ),
                        tag(
                            palette,
                            f"{count} 个 .{vm.source_format} 文件",
                            color=palette.accent if count else None,
                            background=palette.accent_soft if count else None,
                        ),
                    ],
                    spacing=SM,
                    vertical_alignment=ui.CrossAxisAlignment.CENTER,
                ),
            )
        )
    input_controls.append(hairline(palette))
    save_to_input = vm.save_to_input_folder
    custom_output_disabled = vm.is_running or save_to_input
    output_row: list[ui.Control] = [
        ui.Text(
            "输出路径：",
            size=FONT_BODY,
            weight=ui.FontWeight.W_500,
            color=palette.muted,
            width=_FIELD_LABEL_WIDTH,
            text_align=ui.TextAlign.END,
            no_wrap=True,
        ),
        form_field(
            palette,
            value="" if save_to_input else vm.output_dir,
            on_change=vm.set_output_dir,
            hint="输出到源文件所在目录" if save_to_input else "选择或填写输出目录",
            height=36,
            expand=True,
            disabled=custom_output_disabled,
        ),
        secondary_button(
            palette,
            "选择目录…",
            choose_output_dir,
            icon=resolve_icon("FOLDER_OPEN"),
            disabled=custom_output_disabled,
        ),
    ]
    if vm.output_dir and not save_to_input:
        output_row.append(text_button(palette, "清除", clear_output_dir))
    input_controls.append(
        ui.Row(
            output_row,
            spacing=SM,
            vertical_alignment=ui.CrossAxisAlignment.CENTER,
        )
    )
    input_controls.append(
        ui.Row(
            [
                ui.Container(width=_FIELD_LABEL_WIDTH),
                ui.Container(
                    expand=True,
                    content=ui.Switch(
                        label="保存至输入文件夹",
                        description=(
                            "开启后忽略自定义输出路径，直接输出到源文件所在目录。"
                        ),
                        value=save_to_input,
                        is_vertical=True,
                        disabled=vm.is_running,
                        on_toggle=vm.set_save_to_input_folder,
                    ).ui(),
                ),
            ],
            spacing=SM,
            vertical_alignment=ui.CrossAxisAlignment.START,
        )
    )
    input_controls.append(_hint(palette, _output_hint(vm)))
    input_card = section_card(
        palette,
        index=1,
        title="输入",
        hint="选择要转换的文件或文件夹，以及输出位置。",
        controls=input_controls,
    )

    # ── 2 · 转换参数 ────────────────────────────────────────

    cover_enabled = vm.cover_controls_enabled
    cover_tag = (
        tag(palette, "保证写入", color=palette.accent, background=palette.accent_soft)
        if cover_enabled
        else None
    )
    cover_quality_input = ui.NumberInput(
        label="封面质量等级",
        label_width=_FIELD_LABEL_WIDTH,
        value=vm.cover_quality,
        min=COVER_QUALITY_MIN,
        max=COVER_QUALITY_MAX,
        step=1,
        width=120,
        disabled=vm.is_running or not cover_enabled,
        on_change=vm.set_cover_quality,
    ).ui()
    params_card = section_card(
        palette,
        index=2,
        title="转换参数",
        hint="默认值面向 FLAC → M4A：较小体积下保留较高音质，并保证封面写入。",
        controls=[
            _group_heading(palette, icon="SYNC_ALT", text="格式"),
            ui.Row(
                [
                    ui.SelectBox(
                        label="待转换格式",
                        label_width=_FIELD_LABEL_WIDTH,
                        options=list(AUDIO_SOURCE_FORMATS),
                        value=vm.source_format,
                        width=150,
                        editable=False,
                        disabled=vm.is_running,
                        on_change=change_source_format,
                    ).ui(),
                    ui.SelectBox(
                        label="输出格式",
                        label_width=92,
                        options=list(AUDIO_TARGET_FORMATS),
                        value=vm.target_format,
                        width=150,
                        editable=False,
                        disabled=vm.is_running,
                        on_change=change_target_format,
                    ).ui(),
                ],
                spacing=XL,
                run_spacing=MD,
                wrap=True,
                vertical_alignment=ui.CrossAxisAlignment.CENTER,
            ),
            _hint(palette, _preset_note(vm.target_format)),
            hairline(palette),
            _group_heading(palette, icon="GRAPHIC_EQ", text="音频"),
            ui.SegmentedButton(
                segments=[
                    ui.Segment(value=BitrateMode.CBR.value, label="CBR 192 kbps"),
                    ui.Segment(value=BitrateMode.VBR.value, label="VBR 均衡"),
                ],
                selected={vm.bitrate_mode.value},
                allow_empty_selection=False,
                disabled=vm.is_running or not vm.bitrate_mode_enabled,
                on_change=switch_bitrate_mode,
            ),
            _hint(palette, _bitrate_note(vm)),
            hairline(palette),
            _group_heading(
                palette, icon="IMAGE_OUTLINED", text="封面", trailing=cover_tag
            ),
            cover_quality_input,
            _hint(palette, _cover_note(vm)),
            hairline(palette),
            _group_heading(palette, icon="OUTPUT", text="输出"),
            ui.Row(
                [
                    ui.Container(
                        expand=True,
                        content=ui.Switch(
                            label="自动覆盖输出文件",
                            description="关闭时遇到同名文件直接跳过，不覆盖已有结果。",
                            value=vm.overwrite,
                            is_vertical=True,
                            disabled=vm.is_running,
                            on_toggle=vm.set_overwrite,
                        ).ui(),
                    ),
                    ui.Container(
                        expand=True,
                        content=ui.Switch(
                            label="元数据前置",
                            description="把元数据移到文件开头（-movflags +faststart），本地与网络播放启动更快；仅 M4A 生效。",
                            value=vm.faststart,
                            is_vertical=True,
                            disabled=vm.is_running or not vm.faststart_enabled,
                            on_toggle=vm.set_faststart,
                        ).ui(),
                    ),
                ],
                spacing=XL,
                vertical_alignment=ui.CrossAxisAlignment.START,
            ),
        ],
    )

    # ── 3 · 操作区 ──────────────────────────────────────────

    action_row: list[ui.Control] = [
        primary_button(
            palette,
            "开始转换",
            start_conversion,
            disabled=vm.is_running or not tasks,
        )
    ]
    if vm.is_running:
        action_row.append(
            ui.Button(
                "取消",
                icon=ui.Icons.STOP_CIRCLE_OUTLINED,
                plain=True,
                on_click=cancel_conversion,
            )
        )
    status_block: list[ui.Control] = []
    if vm.is_running or vm.has_result:
        status_block.append(
            ui.Container(
                width=_PROGRESS_WIDTH,
                content=ui.ProgressBar(
                    progress=vm.progress,
                    color=(
                        palette.accent
                        if vm.is_running or vm.failed_count == 0
                        else palette.danger
                    ),
                    height=6,
                    border_radius=RADIUS_FULL,
                    bgcolor=ui.Colors.with_opacity(0.12, palette.accent),
                ),
            )
        )
        status_text = (
            f"正在转换 {vm.resolved_count} / {vm.actionable_count}"
            if vm.is_running
            else _summary_text(vm)
        )
        status_block.append(
            ui.Text(status_text, size=FONT_SMALL, color=palette.muted)
        )
    action_row.append(ui.Container(expand=True))
    action_row += status_block
    controls: list[ui.Control] = [
        heading,
        *(
            [_banner(palette, "未检测到 FFmpeg：请安装并加入 PATH，或设置环境变量 CSTOS_FFMPEG 后重启应用。", danger=True)]
            if vm.ffmpeg_path is None
            else []
        ),
        input_card,
        params_card,
        *([_banner(palette, vm.error, danger=True)] if vm.error else []),
        ui.Row(
            action_row,
            spacing=MD,
            vertical_alignment=ui.CrossAxisAlignment.CENTER,
        ),
    ]

    # ── 4 · 计划与结果 ──────────────────────────────────────

    plan_controls: list[ui.Control] = []
    if tasks:
        plan_controls.append(
            ui.Row(
                [
                    tag(
                        palette,
                        f"共 {vm.total_count} 个文件",
                        color=palette.accent,
                        background=palette.accent_soft,
                    ),
                    ui.Text(
                        f"输出到：{vm.output_target_text}",
                        size=FONT_SMALL,
                        color=palette.muted,
                        no_wrap=True,
                        overflow=ui.TextOverflow.ELLIPSIS,
                        expand=True,
                        tooltip=vm.output_target_text,
                    ),
                ],
                spacing=SM,
                vertical_alignment=ui.CrossAxisAlignment.CENTER,
            )
        )
        plan_controls.append(
            ui.Column(
                [_task_row(task, palette) for task in tasks],
                spacing=0,
                scroll=ui.ScrollMode.AUTO,
                height=min(
                    len(tasks) * _TASK_ROW_HEIGHT, _TASK_LIST_MAX_HEIGHT
                ),
            )
        )
    else:
        plan_controls.append(_hint(palette, vm.empty_plan_hint))
    plan_controls.append(hairline(palette))
    plan_controls.append(
        ui.Column(
            [
                ui.Text(
                    "将执行的命令（首个文件）",
                    size=FONT_SMALL,
                    weight=ui.FontWeight.W_600,
                    color=palette.muted,
                ),
                ui.Container(
                    bgcolor=palette.field,
                    border_radius=RADIUS_MD,
                    padding=ui.Padding.symmetric(horizontal=MD, vertical=SM),
                    content=_mono_text(vm.command_preview(), palette),
                ),
            ],
            spacing=SM,
            horizontal_alignment=ui.CrossAxisAlignment.STRETCH,
        )
    )
    controls.append(
        section_card(
            palette,
            index=3,
            title="转换计划与结果",
            hint="开始前即可核对输出位置与将执行的 FFmpeg 参数；转换时逐项更新状态。",
            controls=plan_controls,
        )
    )

    return ui.Container(
        expand=True,
        bgcolor=palette.canvas,
        padding=ui.Padding.all(CONTENT_PADDING),
        content=ui.Column(
            [
                ui.Column(
                    controls,
                    width=TOOL_CONTENT_MAX_WIDTH,
                    spacing=LG,
                    horizontal_alignment=ui.CrossAxisAlignment.STRETCH,
                )
            ],
            scroll=ui.ScrollMode.AUTO,
            expand=True,
            horizontal_alignment=ui.CrossAxisAlignment.CENTER,
        ),
    )


__all__ = ["AudioConvertView"]