"""对话框构件：接收状态、返回 ``ui.AlertDialog``，由视图通过 ``use_dialog`` 渲染。

回调只把意图报给视图模型；外观统一走 :func:`cstos.view.project_management.widgets.confirm_dialog`
或同一套头部结构。
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import ui

from cstos.models.project_management.dtos import Project, Remote
from cstos.models.project_management.enums import Permission, RemoteMode, Tone
from cstos.models.project_management.remote_urls import PUSH_PLATFORMS
from cstos.view.project_management import design as T
from cstos.view.project_management import widgets
from cstos.view.project_management.ui_exports import (
    SPACE,
    Alignment,
    Column,
    Container,
    CrossAxisAlignment,
    FontWeight,
    FormRow,
    Icon,
    Icons,
    Row,
    SegmentedButton,
    SelectBox,
    TextField,
)
from cstos.viewmodel.project_management.build_vm import ArchiveFailure
from cstos.viewmodel.project_management.projects_vm import ProjectDraft
from cstos.viewmodel.project_management.pull_vm import RemoteDraft

__all__ = [
    "archive_failed_dialog",
    "delete_project_dialog",
    "project_form_dialog",
    "remote_delete_dialog",
    "remote_form_dialog",
]

_PERMISSION_HINT = "公开项目会在报表中标注为可共享；私有项目仅本机可见。"
# 空态与"核验中"共用一句话：两种情况都成立，用户继续输入时也不会看到误导性的报错
_PATH_PENDING_HINT = "粘贴路径后会自动核验是否为 Git 仓库"


def _dialog_title(icon: str, title_text: str, subtitle: str, *, tone: Tone = Tone.PRIMARY) -> Row:
    """对话框统一的头部：语义色圆角图标 + 标题 + 副标题。"""
    style = T.tone_style(tone)
    return Row(
        spacing=T.FIELD_GAP,
        vertical_alignment=CrossAxisAlignment.CENTER,
        controls=[
            Container(
                width=36,
                height=36,
                border_radius=T.RADIUS_MD,
                bgcolor=style.container,
                alignment=Alignment.CENTER,
                content=Icon(icon, size=T.ICON_MD, color=style.accent),
            ),
            Column(
                spacing=0,
                tight=True,
                expand=True,
                controls=[
                    T.text(
                        title_text,
                        level=T.TextLevel.TITLE,
                        weight=FontWeight.W_600,
                    ),
                    widgets.muted(subtitle, size=12, max_lines=2),
                ],
            ),
        ],
    )


def _path_hint(draft: ProjectDraft) -> ui.Control:
    """路径输入框下的状态行：给粘贴进来的路径一个即时反馈。"""
    text = draft.local_path.strip()
    if not text or draft.checked_text != text:
        return widgets.hint_row(Icons.CONTENT_PASTE, _PATH_PENDING_HINT, tone=Tone.NEUTRAL)
    if draft.path_issue is None:
        return widgets.hint_row(Icons.CHECK_CIRCLE_OUTLINE, "已识别到 Git 仓库", tone=Tone.SUCCESS)
    return widgets.hint_row(Icons.FOLDER_OFF, draft.path_issue, tone=Tone.WARNING)


def project_form_dialog(
    *,
    draft: ProjectDraft,
    on_name: Callable[[str], None],
    on_permission: Callable[[Permission], None],
    on_path_change: Callable[[str], None],
    on_path_commit: Callable[[], None],
    on_paste_path: Callable[..., Any],
    on_pick_path: Callable[..., Any],
    on_cancel: Callable[..., Any],
    on_save: Callable[[], None],
) -> ui.AlertDialog:
    """新增 / 编辑项目。"""
    can_save = draft.can_save

    def submit_path(_: object = None) -> None:
        """路径框里回车：先整理输入，再按需保存。"""
        on_path_commit()
        if can_save:
            on_save()

    return ui.AlertDialog(
        modal=True,
        title=_dialog_title(
            Icons.EDIT_OUTLINED if draft.is_edit else Icons.ADD,
            "编辑项目" if draft.is_edit else "添加项目",
            "修改配置后会自动重新探测仓库状态"
            if draft.is_edit
            else "粘贴路径或选择一个本地 Git 仓库纳入管理",
        ),
        content=Column(
            width=T.DIALOG_WIDTH,
            tight=True,
            spacing=T.FIELD_GAP,
            controls=[
                # 每一行都是「左标签 + 右控件」：三个字段的标签右边缘、控件左边缘
                # 各自对齐成一条竖线。做法统一交给 cs-ui 的 FormRow —— 标签宽度、
                # 冒号、必填星号、说明缩进都在那一处定死。
                FormRow(
                    label="项目名称",
                    required=True,
                    control=TextField(
                        key="project-name",
                        hint_text="例如：my-project",
                        value=draft.name,
                        autofocus=True,
                        dense=True,
                        on_change=lambda e: on_name(widgets.event_value(e) or ""),
                        on_submit=lambda _: on_save() if can_save else None,
                    ),
                ),
                FormRow(
                    label="本地路径",
                    required=True,
                    control=Row(
                        spacing=SPACE["2"],
                        vertical_alignment=CrossAxisAlignment.CENTER,
                        controls=[
                            TextField(
                                key="project-path",
                                value=draft.local_path,
                                expand=True,
                                dense=True,
                                prefix_icon=Icons.FOLDER_OUTLINED,
                                hint_text=r"D:\Projects\my-repo",
                                # 输入途中只清理明显的粘贴痕迹（见视图模型 change_path）
                                on_change=lambda e: on_path_change(widgets.event_value(e) or ""),
                                # 失焦事件不携带文本，整理以草稿里的当前值为准
                                on_blur=lambda _: on_path_commit(),
                                on_submit=submit_path,
                            ),
                            widgets.icon_action(
                                Icons.CONTENT_PASTE,
                                "从剪贴板粘贴路径",
                                on_paste_path,
                                tone=Tone.PRIMARY,
                                disabled=draft.saving,
                            ),
                            widgets.outlined(
                                "浏览",
                                icon=Icons.FOLDER_OPEN,
                                on_click=on_pick_path,
                                disabled=draft.saving,
                            ),
                        ],
                    ),
                    hint=_path_hint(draft),
                ),
                FormRow(
                    label="可见性",
                    control=SelectBox(
                        value=draft.permission.value,
                        options=[
                            ui.SelectOption(
                                key=Permission.PUBLIC.value, text=Permission.PUBLIC.label
                            ),
                            ui.SelectOption(
                                key=Permission.PRIVATE.value, text=Permission.PRIVATE.label
                            ),
                        ],
                        editable=False,
                        # None = 吃掉标签右边的全部宽度，不写死 480
                        width=None,
                        on_change=lambda e: on_permission(Permission.parse(widgets.event_value(e))),
                    ).ui(),
                    hint=widgets.hint_row(Icons.INFO_OUTLINE, _PERMISSION_HINT),
                ),
                *([widgets.inline_error(draft.error)] if draft.error else []),
            ],
        ),
        actions=[
            widgets.text_btn("取消", on_click=on_cancel, disabled=draft.saving),
            widgets.filled(
                "保存中…" if draft.saving else "保存",
                icon=Icons.SAVE,
                on_click=on_save,
                disabled=not can_save,
            ),
        ],
    )


def delete_project_dialog(
    *,
    project: Project,
    on_confirm: Callable[..., Any],
    on_cancel: Callable[..., Any],
) -> ui.AlertDialog:
    return widgets.confirm_dialog(
        title_text="删除项目",
        message=f"确定要从列表中移除「{project.name}」吗？",
        confirm_label="删除",
        on_confirm=on_confirm,
        on_cancel=on_cancel,
        extra=widgets.flat_panel(
            Column(
                spacing=SPACE["1"],
                tight=True,
                controls=[
                    widgets.muted("仅移除台账记录，不会删除本地仓库或远程仓库。", max_lines=2),
                    widgets.muted(project.local_path, size=11, max_lines=2),
                ],
            )
        ),
    )


# --------------------------------------------------------------------------- 远程
_REMOTE_URL_HINT = "支持 https://、git@host:group/repo.git、file:// 与本地路径"


def _segmented_value(event: object) -> str:
    """取分段控件本次选中项的文字：优先事件载荷，拿不到再退回控件自身的 ``selected``。"""
    data = widgets.event_value(event)
    if isinstance(data, (list, tuple, set, frozenset)):
        return str(next(iter(data), ""))
    if isinstance(data, str) and data.strip():
        # 极少数通道会把列表序列化成 ``["仅push"]`` 这样的文本，顺手剥掉外壳
        return data.strip().strip("[]\"'")
    selected = getattr(getattr(event, "control", None), "selected", None) or ()
    return str(next(iter(selected), ""))


def _mode_hint(draft: RemoteDraft, *, has_remote: bool) -> str:
    """配置方式下的一句话：说清当前方式下会怎么改 git 配置。"""
    if draft.mode is RemoteMode.REGULAR:
        if draft.is_edit:
            return "抓取（fetch）与推送（push）共用同一个地址；切到「仅push」可单独配置推送地址"
        return "抓取（fetch）与推送（push）共用同一个地址：一条 git remote add 就配好"
    if draft.is_edit:
        return "抓取仍用上面的地址；推送只发往下面的推送地址，保存后替换原有的推送地址"
    if not has_remote:
        return "还没有可追加的远程：先用「常规」创建一个远程，再回来追加仅push 地址"
    if draft.name.strip():
        return (
            f"给已有远程「{draft.name.strip()}」按所选平台追加只用于推送的地址"
            "（git remote set-url --add --push），原有配置保持不变"
        )
    return "选择一个已有远程，再勾选平台给它追加只用于推送的地址"


def _remote_name_field(
    draft: RemoteDraft,
    on_name: Callable[[str], None],
    on_save: Callable[[], None],
    can_save: bool,
) -> FormRow:
    """常规新增 / 编辑时的远程名称输入框。"""
    return FormRow(
        label="远程名称",
        required=True,
        control=TextField(
            key="remote-name",
            value=draft.name,
            autofocus=True,
            dense=True,
            hint_text="例如：origin",
            on_change=lambda e: on_name(str(widgets.event_value(e) or "")),
            on_submit=lambda _: on_save() if can_save else None,
        ),
    )


def _push_target_fields(
    draft: RemoteDraft,
    existing_names: tuple[str, ...],
    on_name: Callable[[str], None],
) -> list[ui.Control]:
    """新增「仅push」的远程名称：只能从已有远程里下拉选择，一个都没有时给出引导。"""
    if not existing_names:
        return [
            FormRow(
                label="远程名称",
                control=widgets.hint_row(
                    Icons.CLOUD_OFF,
                    "还没有已配置的远程，请先切回「常规」创建一个",
                    tone=Tone.WARNING,
                ),
            )
        ]
    controls: list[ui.Control] = [
        FormRow(
            label="远程名称",
            required=True,
            control=SelectBox(
                value=draft.name or None,
                options=[ui.SelectOption(key=name, text=name) for name in existing_names],
                editable=False,
                width=None,
                on_change=lambda e: on_name(str(widgets.event_value(e) or "")),
            ).ui(),
            hint=widgets.hint_row(
                Icons.INFO_OUTLINE,
                "只能给已有远程追加推送地址；要新建远程请选「常规」",
                tone=Tone.NEUTRAL,
            ),
        )
    ]
    issue = draft.name_issue if draft.name.strip() else None
    if issue:
        controls.append(widgets.inline_error(issue))
    return controls


def _fetch_url_field(
    draft: RemoteDraft,
    on_url: Callable[[str], None],
    on_save: Callable[[], None],
    can_save: bool,
) -> FormRow:
    """抓取地址输入框：常规叫「远程地址」，仅push（编辑时）叫「抓取地址」。"""
    return FormRow(
        label="远程地址" if draft.mode is RemoteMode.REGULAR else "抓取地址",
        required=True,
        control=TextField(
            key="remote-url",
            value=draft.url,
            dense=True,
            prefix_icon=Icons.LINK,
            hint_text="https://github.com/owner/repo.git",
            on_change=lambda e: on_url(str(widgets.event_value(e) or "")),
            on_submit=lambda _: on_save() if can_save else None,
        ),
        hint=widgets.hint_row(Icons.INFO_OUTLINE, _REMOTE_URL_HINT, tone=Tone.NEUTRAL),
    )


def _platform_hint(draft: RemoteDraft) -> ui.Control:
    """平台多选下的说明：展示从拉取地址识别出的帐号 / 仓库，认不出来就给出原因。"""
    if not draft.name.strip() or draft.current is None:
        return widgets.hint_row(
            Icons.INFO_OUTLINE,
            "先从上方选择要给哪个已有远程追加推送地址",
            tone=Tone.NEUTRAL,
        )
    identity = draft.identity
    if identity is None:
        return widgets.hint_row(
            Icons.WARNING_AMBER_ROUNDED,
            "该远程的拉取地址不是标准的 帐号/仓库 形式，无法按平台生成推送地址",
            tone=Tone.WARNING,
        )
    return widgets.hint_row(
        Icons.INFO_OUTLINE,
        f"从拉取地址识别到帐号 {identity.account}、仓库 {identity.repo}；"
        "至少勾选一个平台，地址将按 git@<平台>:<帐号>/<仓库> 自动生成",
        tone=Tone.NEUTRAL,
    )


def _platform_picker_field(draft: RemoteDraft, on_platform: Callable[[str], None]) -> FormRow:
    """新增「仅push」的推送平台多选：gitee.com / gitcode.com / github.com 独立开合。"""
    chips = [
        widgets.multi_choice_chip(
            platform,
            selected=platform in draft.platforms,
            on_click=lambda _, target=platform: on_platform(target),
        )
        for platform in PUSH_PLATFORMS
    ]
    return FormRow(
        label="推送平台",
        required=True,
        label_align=CrossAxisAlignment.START,
        control=Row(
            spacing=SPACE["2"],
            run_spacing=SPACE["1"],
            wrap=True,
            vertical_alignment=CrossAxisAlignment.CENTER,
            controls=chips,
        ),
        hint=_platform_hint(draft),
    )


def _generated_push_urls_field(draft: RemoteDraft) -> FormRow:
    """把按平台生成出来的推送地址实时列出来（只读、等宽、可选中复制）。"""
    urls = draft.push_urls
    if urls:
        content: ui.Control = Column(
            spacing=SPACE["1"],
            tight=True,
            controls=[widgets.remote_endpoint(url, pushing=True) for url in urls],
        )
    else:
        content = widgets.hint_row(
            Icons.INFO_OUTLINE,
            "勾选平台后自动生成推送地址"
            if draft.identity is not None
            else "暂无可生成的推送地址",
            tone=Tone.NEUTRAL,
        )
    return FormRow(
        label="推送地址",
        label_align=CrossAxisAlignment.START,
        control=content,
    )


def _push_urls_field(draft: RemoteDraft, on_push: Callable[[str], None]) -> FormRow:
    """编辑「仅push」远程时的推送地址组：每行一条，保存时整体替换。"""
    return FormRow(
        label="推送地址",
        required=True,
        label_align=CrossAxisAlignment.START,
        control=TextField(
            key="remote-push-urls",
            value=draft.push_text,
            dense=True,
            multiline=True,
            min_lines=1,
            max_lines=4,
            hint_text="每行一个，例如 git@github.com:owner/repo.git",
            on_change=lambda e: on_push(str(widgets.event_value(e) or "")),
        ),
        hint=widgets.hint_row(
            Icons.INFO_OUTLINE,
            "每行一个推送地址；保存后按这份列表整体替换原有的推送地址配置",
            tone=Tone.NEUTRAL,
        ),
    )


def remote_form_dialog(
    *,
    draft: RemoteDraft,
    existing_names: tuple[str, ...] = (),
    on_name: Callable[[str], None],
    on_mode: Callable[[RemoteMode], None],
    on_url: Callable[[str], None],
    on_push: Callable[[str], None],
    on_platform: Callable[[str], None],
    on_cancel: Callable[..., Any],
    on_save: Callable[[], None],
) -> ui.AlertDialog:
    """新增 / 编辑远程：先选「常规」或「仅push」，再按方式给出对应字段。

    * 常规：远程名称 + 远程地址（抓取与推送共用）；
    * 仅push（新增）：远程名称从已有远程里下拉选择 + 推送平台多选
      （gitee.com / gitcode.com / github.com），推送地址由所选远程拉取地址里的
      帐号、仓库信息按 ``git@<平台>:<帐号>/<仓库>`` 自动生成，不显示抓取地址字段；
    * 编辑时两种方式都可切换，仅push 额外维护一组推送地址（每行一条）。

    校验规则来自视图模型的纯函数，输入过程中就能看到结论；命令预览与后端
    实际执行的步骤同源，用户保存前就知道这条配置会在 git 里留下什么。
    """
    can_save = draft.can_save
    editing = draft.is_edit
    push_only = draft.mode is RemoteMode.PUSH_ONLY
    # 空的输入框先别报错：用户还没开始填，标红只会像是"一打开就错了"
    name_issue = draft.name_issue if draft.name.strip() else None
    url_issue = draft.url_issue if draft.url.strip() else None
    push_issue = draft.push_urls_issue if draft.push_text.strip() else None
    platform_issue: str | None = None
    if not editing and push_only:
        if draft.current is not None and draft.identity is None:
            platform_issue = draft.push_urls_issue
        elif draft.platforms:
            platform_issue = draft.platforms_issue

    # 「先选择常规还是仅push」：配置方式永远是最上面第一项
    fields: list[ui.Control] = [
        FormRow(
            label="配置方式",
            control=SegmentedButton(
                key="remote-mode",
                options=[RemoteMode.REGULAR.label, RemoteMode.PUSH_ONLY.label],
                selected={draft.mode.label},
                allow_empty_selection=False,
                disabled=draft.saving,
                on_change=lambda e: on_mode(RemoteMode.parse(_segmented_value(e))),
            ),
            hint=widgets.hint_row(
                Icons.INFO_OUTLINE,
                _mode_hint(draft, has_remote=bool(existing_names)),
                tone=Tone.NEUTRAL,
            ),
        )
    ]

    if not editing and push_only:
        # 仅push 新增：名称下拉选已有远程，平台多选，地址自动生成，没有任何抓取地址字段
        fields.extend(_push_target_fields(draft, existing_names, on_name))
        fields.append(_platform_picker_field(draft, on_platform))
        if platform_issue:
            fields.append(widgets.inline_error(platform_issue))
        fields.append(_generated_push_urls_field(draft))
    else:
        fields.append(_remote_name_field(draft, on_name, on_save, can_save))
        if name_issue:
            fields.append(widgets.inline_error(name_issue))
        fields.append(_fetch_url_field(draft, on_url, on_save, can_save))
        if url_issue:
            fields.append(widgets.inline_error(url_issue))
        if push_only:  # 仅编辑时可达：新增的仅push 走上面的分支
            fields.append(_push_urls_field(draft, on_push))
            if push_issue:
                fields.append(widgets.inline_error(push_issue))

    commands = draft.command_preview
    fields.append(
        Column(
            spacing=SPACE["1"],
            tight=True,
            controls=[
                T.text(
                    "将执行的 Git 命令",
                    level=T.TextLevel.CAPTION,
                    color=T.MUTED_TEXT,
                    weight=FontWeight.W_600,
                ),
                *(
                    [widgets.command_steps(commands)]
                    if commands
                    else [
                        widgets.flat_panel(
                            widgets.hint_row(
                                Icons.CHECK_CIRCLE_OUTLINE,
                                "配置没有改动，保存不会修改任何远程设置",
                                tone=Tone.NEUTRAL,
                            )
                        )
                    ]
                ),
            ],
        )
    )
    if draft.error:
        fields.append(widgets.inline_error(draft.error))

    return ui.AlertDialog(
        modal=True,
        scrollable=True,
        title=_dialog_title(
            Icons.EDIT_OUTLINED if editing else Icons.ADD_LINK,
            "编辑远程" if editing else "添加远程",
            "改名会连同上游跟踪一起改；配置方式决定地址怎么用"
            if editing
            else "先选配置方式：常规新建远程，仅push 给已有远程追加推送地址",
        ),
        content=Column(
            width=T.DIALOG_WIDTH,
            tight=True,
            spacing=T.FIELD_GAP,
            controls=fields,
        ),
        actions=[
            widgets.text_btn("取消", on_click=on_cancel, disabled=draft.saving),
            widgets.filled(
                "保存中…" if draft.saving else "保存",
                icon=Icons.SAVE,
                on_click=lambda _: on_save(),
                disabled=not can_save,
            ),
        ],
    )


def remote_delete_dialog(*, remote: Remote, on_confirm: Callable[..., Any], on_cancel: Callable[..., Any]) -> ui.AlertDialog:
    """删除远程：完整列出这个远程的抓取 / 推送地址，说清"删的是什么、不删什么"。"""
    endpoints: list[ui.Control] = [
        widgets.remote_endpoint(url, pushing=False) for url in remote.all_fetch_urls
    ] + [widgets.remote_endpoint(url, pushing=True) for url in remote.all_push_urls]
    return widgets.confirm_dialog(
        title_text="删除远程",
        message=f"确定要删除远程「{remote.name}」吗？",
        confirm_label="删除",
        on_confirm=on_confirm,
        on_cancel=on_cancel,
        extra=widgets.flat_panel(
            Column(
                spacing=SPACE["1"],
                tight=True,
                controls=[
                    *endpoints,
                    widgets.muted(
                        "只删掉 .git/config 里的这条远程配置：本地提交、工作区文件与"
                        "远程仓库本身都不受影响。",
                        max_lines=2,
                    ),
                ],
            )
        ),
    )


# --------------------------------------------------------------------------- 打包
def archive_failed_dialog(
    *,
    failure: ArchiveFailure,
    on_retry: Callable[..., Any],
    on_close: Callable[..., Any],
) -> ui.AlertDialog:
    """旧产物移不进历史版本（多半是目录里的程序还在运行）。"""
    return ui.AlertDialog(
        modal=True,
        title=_dialog_title(
            Icons.FOLDER_OFF,
            "旧版本移动失败",
            "产物目录可能正被其他程序占用",
            tone=Tone.DANGER,
        ),
        content=Column(
            width=T.DIALOG_WIDTH,
            tight=True,
            spacing=T.FIELD_GAP,
            controls=[
                T.text(failure.reason, level=T.TextLevel.BODY),
                widgets.flat_panel(
                    Column(
                        spacing=SPACE["1"],
                        tight=True,
                        controls=[
                            widgets.muted(failure.path, size=11, max_lines=2),
                            *(
                                [widgets.muted(f"目标：{failure.target}", size=11, max_lines=2)]
                                if failure.target
                                else []
                            ),
                        ],
                    )
                ),
                widgets.hint_row(
                    Icons.LIGHTBULB_OUTLINE,
                    "旧版本还没动过，产物目录保持原样。最常见的原因是这个目录里的程序还在"
                    "运行（或者资源管理器正停在里面）：关掉它后点「重试」即可，也可以手动"
                    "把目录拖进「历史版本」文件夹再打包。",
                    tone=Tone.WARNING,
                ),
            ],
        ),
        actions=[
            widgets.text_btn("取消", on_click=on_close),
            widgets.filled("重试", icon=Icons.RESTART_ALT, on_click=on_retry),
        ],
    )
