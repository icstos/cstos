"""音频 › 文件重命名页：选文件夹 → 左右对照 → 确认写入。

页面分三段卡片（选择文件夹 → 名称对照 → 确认），每段只读取视图模型的状态、
把交互转成视图模型调用。文件夹走系统原生对话框（:class:`ui.FileDialog`，由视图
``await`` 后把结果回喂给视图模型）。

对照列表用 ``ListView``（按视口懒构建 + 固定行高）：文件夹里常有上千个音频，
一次铺满会让首屏变慢。每行左侧是当前文件名，右侧是可编辑的新文件名，最右是
状态标签（待重命名 / 无改动 / 冲突 / 已重命名 / 失败）。

确认与扫描都是异步的：``page.run_task`` 调度视图模型的 ``scan`` / ``apply``。
"""

from __future__ import annotations

from collections.abc import Callable

import ui

from cstos.models import RenameItem, RenameState
from cstos.view.contexts import use_container
from cstos.view.design import (
    CONTENT_PADDING,
    FONT_BODY,
    FONT_CAPTION,
    FONT_HEADLINE,
    FONT_SMALL,
    LG,
    MD,
    RADIUS_FULL,
    RADIUS_LG,
    RADIUS_MD,
    SM,
    TOOL_CONTENT_MAX_WIDTH,
    XS,
    Palette,
)
from cstos.view.hooks import use_palette, use_view_model
from cstos.view.icons import resolve_icon
from cstos.view.widgets.buttons import primary_button, secondary_button, text_button
from cstos.view.widgets.cards import filter_chip, hairline, section_card, tag
from cstos.view.widgets.fields import form_field
from cstos.viewmodel.audio_rename import AudioRenameViewModel

_ARROW_SIZE = 16
_ROW_HEIGHT = 64
"""对照列表的行高（等于 ``ListView.item_extent``：固定行高才能按视口懒加载）。"""
_LIST_MAX_ROWS = 9
"""对照列表最多显示的高度（行数）：再多就滚动。"""
_FIELD_HEIGHT = 34
_STATUS_WIDTH = 88
"""状态标签列的固定宽度：各行标签对齐，表头也能对齐。"""


# ── 纯展示小件 ──────────────────────────────────────────────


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
    return ui.Container(
        bgcolor=ui.Colors.with_opacity(0.08, color),
        border_radius=RADIUS_MD,
        padding=ui.Padding.symmetric(horizontal=MD, vertical=SM),
        content=ui.Row(
            [
                ui.Icon(
                    resolve_icon("ERROR_OUTLINE" if danger else "INFO_OUTLINE"),
                    size=16,
                    color=color,
                ),
                ui.Text(text, size=FONT_SMALL, color=color, expand=True),
            ],
            spacing=SM,
            vertical_alignment=ui.CrossAxisAlignment.CENTER,
        ),
    )


def _state_visual(state: RenameState, palette: Palette) -> tuple[str, str]:
    """行状态 → (中文标签, 语义色)。"""
    if state is RenameState.PENDING:
        return "待重命名", palette.accent
    if state is RenameState.DONE:
        return "已重命名", palette.success
    if state is RenameState.FAILED:
        return "失败", palette.danger
    if state is RenameState.CONFLICT:
        return "冲突", palette.danger
    return "无改动", palette.muted


def _column_label(palette: Palette, text: str) -> ui.Text:
    """表头列名：小号、次要色。"""
    return ui.Text(text, size=FONT_CAPTION, color=palette.muted, no_wrap=True, expand=True)


def _table_header(palette: Palette) -> ui.Row:
    """对照列表的表头：当前名称 → 新名称 → 状态（与行布局同列对齐）。"""
    return ui.Row(
        [
            _column_label(palette, "当前名称"),
            ui.Container(width=_ARROW_SIZE),
            _column_label(palette, "新名称（可直接修改）"),
            ui.Container(width=_STATUS_WIDTH),
        ],
        spacing=SM,
        vertical_alignment=ui.CrossAxisAlignment.CENTER,
    )


def _name_row(
    item: RenameItem,
    index: int,
    *,
    palette: Palette,
    on_edit: Callable[[int, str], None],
    disabled: bool,
) -> ui.Container:
    """一行对照：当前名称 → 可编辑的新名称 → 状态标签（+ 原因说明）。

    Args:
        item: 该行的改名项。
        index: 行号（回调时用来定位）。
        palette: 当前色板。
        on_edit: 新名称被修改的回调 ``(行号, 文本)``。
        disabled: 扫描或写入进行中时禁用输入框。

    Returns:
        固定高度的行容器。
    """
    label, color = _state_visual(item.state, palette)
    detail = item.note or item.hint or ("已手动修改" if item.edited else "")
    detail_color = (
        palette.danger
        if item.state in (RenameState.CONFLICT, RenameState.FAILED)
        else palette.muted
    )
    return ui.Container(
        height=_ROW_HEIGHT,
        padding=ui.Padding.symmetric(horizontal=XS, vertical=XS),
        content=ui.Column(
            [
                ui.Row(
                    [
                        ui.Text(
                            item.current_name,
                            size=FONT_BODY,
                            color=(
                                palette.muted
                                if item.state is RenameState.UNCHANGED
                                else palette.text
                            ),
                            no_wrap=True,
                            overflow=ui.TextOverflow.ELLIPSIS,
                            expand=True,
                            tooltip=str(item.source),
                        ),
                        ui.Icon(
                            resolve_icon("ARROW_FORWARD"),
                            size=_ARROW_SIZE,
                            color=palette.muted,
                        ),
                        ui.Container(
                            expand=True,
                            content=form_field(
                                palette,
                                value=item.new_name,
                                on_change=lambda text, row=index: on_edit(row, text),
                                height=_FIELD_HEIGHT,
                                disabled=disabled,
                            ),
                        ),
                        ui.Container(
                            width=_STATUS_WIDTH,
                            alignment=ui.Alignment.CENTER_LEFT,
                            content=tag(palette, label, color=color),
                        ),
                    ],
                    spacing=SM,
                    vertical_alignment=ui.CrossAxisAlignment.CENTER,
                ),
                ui.Text(
                    detail or " ",
                    size=FONT_CAPTION,
                    color=detail_color,
                    no_wrap=True,
                    overflow=ui.TextOverflow.ELLIPSIS,
                    tooltip=detail or None,
                ),
            ],
            spacing=2,
        ),
    )


def _summary_row(palette: Palette, vm: AudioRenameViewModel) -> ui.Row:
    """列表上方的统计标签行：每个标签都可点，点了只看对应状态的行。

    标签上的数字就是该筛选下会显示的行数（例如「待重命名 20」→ 只显示 20 行）；
    再点一次当前标签（或「显示全部」）回到「总计」。
    """

    def chip(
        state: RenameState | None,
        label: str,
        count: int,
        *,
        color: str | None = None,
    ) -> ui.Container:
        """一个可点的筛选标签；``state=None`` 是「总计」。"""
        active = vm.filter_state is state
        return filter_chip(
            palette,
            f"{label} {count}",
            active=active,
            color=color,
            on_click=lambda: vm.set_filter(state),
            tooltip="点击返回「总计」" if active else f"只看「{label}」",
        )

    chips: list[ui.Control] = [
        chip(None, "总计", vm.total_count, color=palette.accent),
        chip(RenameState.PENDING, "待重命名", vm.pending_count, color=palette.accent),
        chip(RenameState.UNCHANGED, "无改动", vm.unchanged_count),
    ]
    if vm.done_count:
        chips.append(
            chip(RenameState.DONE, "已重命名", vm.done_count, color=palette.success)
        )
    if vm.failed_count:
        chips.append(
            chip(RenameState.FAILED, "失败", vm.failed_count, color=palette.danger)
        )
    if vm.conflict_count:
        chips.append(
            chip(RenameState.CONFLICT, "冲突", vm.conflict_count, color=palette.danger)
        )
    row: list[ui.Control] = [
        ui.Row(
            chips,
            spacing=SM,
            run_spacing=SM,
            wrap=True,
            vertical_alignment=ui.CrossAxisAlignment.CENTER,
            expand=True,
        )
    ]
    if vm.filter_active:
        row.append(
            text_button(
                palette,
                "显示全部",
                lambda: vm.set_filter(None),
                color=palette.accent,
            )
        )
    if vm.has_edits:
        row.append(
            text_button(palette, "恢复全部建议", vm.reset_all, color=palette.accent)
        )
    return ui.Row(
        row,
        spacing=SM,
        vertical_alignment=ui.CrossAxisAlignment.CENTER,
    )


# ── 页面 ────────────────────────────────────────────────────


@ui.component
def AudioRenameView() -> ui.Control:
    """音频 › 文件重命名页。

    Returns:
        可滚动的页面容器。
    """
    palette = use_palette()
    vm = use_view_model(use_container().audio_rename)
    dialog = ui.use_ref(ui.FileDialog).current
    task_holder = ui.use_ref(None)
    page = ui.context.page

    # ── 异步动作（原生对话框 + 扫描 / 写入调度）─────────────

    async def choose_folder() -> None:
        """系统文件夹选择框：选完后异步扫描并读取标签。"""
        try:
            folder = await dialog.pick_directory(title="选择音频文件夹")
        except ui.FileDialogError as error:
            vm.report_problem(f"无法打开文件夹选择框：{error}")
            return
        if folder is not None:
            task_holder.current = page.run_task(vm.scan, folder)

    def confirm_rename() -> None:
        """点击「确认重命名」：把异步写入交给事件循环调度。"""
        task_holder.current = page.run_task(vm.apply)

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
                    resolve_icon("DRIVE_FILE_RENAME_OUTLINE"),
                    size=26,
                    color=palette.accent,
                ),
            ),
            ui.Column(
                [
                    ui.Row(
                        [
                            ui.Text(
                                "文件重命名",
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
                        "按「歌手-歌名.后缀」批量重命名音频文件 · 左右对照、可逐行修改，确认后才写入文件名",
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

    # ── 1 · 选择文件夹 ──────────────────────────────────────

    folder_picked = vm.folder is not None
    folder_controls: list[ui.Control] = [
        ui.Row(
            [
                secondary_button(
                    palette,
                    "选择文件夹…",
                    choose_folder,
                    icon=resolve_icon("FOLDER_OPEN"),
                    disabled=vm.busy,
                ),
                ui.Row(
                    [
                        ui.Icon(
                            resolve_icon("FOLDER_OUTLINED"),
                            size=16,
                            color=palette.accent if folder_picked else palette.muted,
                        ),
                        ui.Text(
                            str(vm.folder) if folder_picked else "尚未选择文件夹",
                            size=FONT_SMALL,
                            color=palette.text if folder_picked else palette.muted,
                            no_wrap=True,
                            overflow=ui.TextOverflow.ELLIPSIS,
                            tooltip=str(vm.folder) if folder_picked else None,
                            expand=True,
                        ),
                    ],
                    spacing=XS,
                    vertical_alignment=ui.CrossAxisAlignment.CENTER,
                    expand=True,
                ),
            ],
            spacing=SM,
            vertical_alignment=ui.CrossAxisAlignment.CENTER,
        )
    ]
    if vm.scanning:
        folder_controls.append(
            ui.Row(
                [
                    ui.Container(
                        width=200,
                        content=ui.ProgressBar(
                            progress=vm.scan_progress,
                            color=palette.accent,
                            height=6,
                            border_radius=RADIUS_FULL,
                            bgcolor=ui.Colors.with_opacity(0.12, palette.accent),
                        ),
                    ),
                    ui.Text(
                        f"正在读取标签 {vm.scan_done} / {vm.scan_total}",
                        size=FONT_SMALL,
                        color=palette.muted,
                    ),
                ],
                spacing=SM,
                vertical_alignment=ui.CrossAxisAlignment.CENTER,
            )
        )
    elif vm.total_count:
        folder_controls.append(
            tag(
                palette,
                f"共 {vm.total_count} 个音频文件",
                color=palette.accent,
                background=palette.accent_soft,
            )
        )
    folder_controls.append(
        _hint(
            palette,
            "递归扫描文件夹内全部音频文件，按标签里的歌手与歌名生成「歌手-歌名.后缀」建议名；"
            "缺少标签的文件保留原名。",
        )
    )
    folder_card = section_card(
        palette,
        index=1,
        title="选择文件夹",
        hint="选好后立即扫描并读取标签，不改动任何文件。",
        controls=folder_controls,
    )

    # ── 2 · 名称对照 ────────────────────────────────────────

    items = vm.items
    rows = vm.visible_rows
    compare_controls: list[ui.Control] = []
    if items:
        compare_controls.append(_summary_row(palette, vm))
        compare_controls.append(hairline(palette))
        compare_controls.append(_table_header(palette))
        if rows:
            compare_controls.append(
                ui.ListView(
                    controls=[
                        _name_row(
                            item,
                            index,
                            palette=palette,
                            on_edit=vm.set_new_name,
                            disabled=vm.busy,
                        )
                        for index, item in rows
                    ],
                    height=min(
                        len(rows) * _ROW_HEIGHT, _ROW_HEIGHT * _LIST_MAX_ROWS
                    ),
                    item_extent=_ROW_HEIGHT,
                )
            )
        elif vm.filter_state is not None:
            label = _state_visual(vm.filter_state, palette)[0]
            compare_controls.append(
                _hint(
                    palette,
                    f"当前筛选「{label}」下没有文件：点击「总计」或「显示全部」查看全部。",
                )
            )
        compare_controls.append(hairline(palette))
    else:
        compare_controls.append(_hint(palette, vm.empty_hint))
    compare_card = section_card(
        palette,
        index=2,
        title="名称对照",
        hint="左侧为当前名称，右侧为建议的新名称；右侧可直接修改。点击上方统计标签只看对应状态的行。",
        controls=compare_controls,
    )

    # ── 3 · 确认 ────────────────────────────────────────────

    confirm_row: list[ui.Control] = [
        primary_button(
            palette,
            f"确认重命名（{vm.work_count}）",
            confirm_rename,
            disabled=not vm.can_apply,
        )
    ]
    if vm.applying:
        confirm_row.append(
            ui.Text("正在写入文件名…", size=FONT_SMALL, color=palette.muted)
        )
    elif vm.work_count:
        confirm_row.append(
            ui.Text(
                "确认后立即按右侧名称写入文件名；「冲突」行不会执行。",
                size=FONT_SMALL,
                color=palette.muted,
            )
        )
    else:
        confirm_row.append(
            ui.Text(
                "没有待重命名的行：修改右侧名称或重新选择文件夹。",
                size=FONT_SMALL,
                color=palette.muted,
            )
        )
    confirm_card = section_card(
        palette,
        index=3,
        title="确认",
        hint="只处理状态为「待重命名」的行，其余行保持不变。",
        controls=[
            ui.Row(
                confirm_row,
                spacing=MD,
                vertical_alignment=ui.CrossAxisAlignment.CENTER,
            )
        ],
    )

    controls: list[ui.Control] = [
        *(
            [
                _banner(
                    palette,
                    "未检测到 ffprobe：请安装 FFmpeg（含 ffprobe）并加入 PATH，"
                    "或设置环境变量 CSTOS_FFPROBE 后重启应用。",
                    danger=True,
                )
            ]
            if not vm.available
            else []
        ),
        heading,
        folder_card,
        compare_card,
        confirm_card,
        *([_banner(palette, vm.report_text, danger=vm.report_failed)] if vm.report_text else []),
        *([_banner(palette, vm.error, danger=True)] if vm.error else []),
    ]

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


__all__ = ["AudioRenameView"]