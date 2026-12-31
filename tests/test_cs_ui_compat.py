"""cs-ui 1.2.2 适配护栏：页面级主题会话、themed 节点与浅色语义色。

三组断言：

1. ``configure_page`` 把主题配置写进**页面会话**（``UiSession``），而不是只在
   页面上下文缺失时落到默认会话 —— cs-ui 1.2.2 起 ``ThemeProvider`` 为每个
   页面新建会话，写错对象会表现为「设置里的主色 / 浅色模式不生效」；
2. cs-ui 1.2.2 起 ``Button`` / ``Tag`` / ``MetricCard`` / ``ProgressBar`` /
   ``StatusBar`` 返回 themed 节点工厂，源码中的返回类型标注必须写
   ``ui.Control``，不能把工厂函数当类用；
3. 应用固定浅色主题：模块级语义色常量必须显式 ``mode="light"``，避免在无页面
   上下文的导入期 / 单测里回落到默认会话的深色档色值。
"""

from __future__ import annotations

import ast
import types
from pathlib import Path

import ui
from ui.core.session import session_for

from cstos.bootstrap import configure_page
from cstos.models import ColorSettings
from cstos.models.project_management.enums import Tone

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src" / "cstos"

_SEMANTIC_HELPERS = frozenset(
    {"semantic_text", "semantic", "on_semantic", "accent_text", "accent_soft"}
)
_THEMED_FACTORIES = frozenset(
    {"Button", "Tag", "MetricCard", "ProgressBar", "StatusBar"}
)


def _fake_page() -> types.SimpleNamespace:
    """最小页面替身：只需要 header 配置与根视图样式会写到的字段。"""
    return types.SimpleNamespace(
        title="",
        window=types.SimpleNamespace(),
        views=[types.SimpleNamespace()],
    )


def test_configure_page_writes_theme_into_page_session(container) -> None:
    """主题配置落到页面自己的 UiSession，页面主题与会话状态一致。"""
    page = _fake_page()

    configure_page(page, container)

    session = session_for(page)
    colors = container.settings_service.colors()
    assert session.theme.mode == "light"
    assert session.theme.primary == colors.accent


def test_themed_factories_are_not_used_as_type_annotations() -> None:
    """返回 themed 节点的工厂函数不能出现在类型注解里（应标注 ui.Control）。"""
    offenders: list[str] = []
    for path in sorted(SRC.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            annotations: list[ast.expr] = []
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                annotations.extend(
                    arg.annotation
                    for arg in (
                        node.args.posonlyargs
                        + node.args.args
                        + node.args.kwonlyargs
                    )
                    if arg.annotation is not None
                )
                if node.returns is not None:
                    annotations.append(node.returns)
            elif isinstance(node, ast.AnnAssign) and node.annotation is not None:
                annotations.append(node.annotation)
            for annotation in annotations:
                text = ast.unparse(annotation)
                tail = text.rsplit(".", 1)[-1].strip("[]'\" ")
                if tail in _THEMED_FACTORIES:
                    offenders.append(
                        f"{path.relative_to(SRC)}:{getattr(node, 'lineno', 0)}: {text}"
                    )
    assert not offenders, "工厂函数被当作类型注解：\n" + "\n".join(offenders)


def test_module_level_semantic_colors_pin_light_mode() -> None:
    """导入期定格的语义色常量必须显式指定浅色档，不依赖当前页面上下文。"""
    offenders: list[str] = []
    for path in sorted(SRC.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for stmt in tree.body:
            if not isinstance(stmt, ast.Assign | ast.AnnAssign):
                continue
            if stmt.value is None:
                continue
            for node in ast.walk(stmt.value):
                if not (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and isinstance(node.func.value, ast.Name)
                    and node.func.value.id == "ui"
                    and node.func.attr in _SEMANTIC_HELPERS
                ):
                    continue
                mode = next(
                    (kw.value for kw in node.keywords if kw.arg == "mode"),
                    None,
                )
                if not (
                    isinstance(mode, ast.Constant) and mode.value == "light"
                ):
                    offenders.append(
                        f"{path.relative_to(SRC)}:{stmt.lineno}: "
                        f"ui.{node.func.attr} 缺少 mode=\"light\""
                    )
    assert not offenders, "模块级语义色未固定浅色档：\n" + "\n".join(offenders)


def test_palette_and_tone_style_pin_light_semantic_tokens() -> None:
    """色板与项目管理的语义色取浅色档，与固定的浅色主题一致。"""
    from cstos.view.design import Palette
    from cstos.view.project_management.design import tone_style
    from cstos.view.schedule import design as schedule_design

    palette = Palette.of(ColorSettings())
    assert palette.danger == ui.semantic_text("danger", mode="light")
    assert palette.success == ui.semantic_text("success", mode="light")
    assert tone_style(Tone.DANGER).accent == ui.accent_text("danger", mode="light")
    assert schedule_design.SUCCESS_TEXT == ui.semantic_text("success", mode="light")
