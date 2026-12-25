"""flet 1.2.0 / cs-ui 1.2.0 适配护栏：不让已移除的旧 API 与弃用写法悄悄回流。

四组断言：

1. **依赖下限**：``pyproject.toml`` 声明 ``cs-ui>=1.2.0,<1.3``，与 cs-ui 的
   ``ui.version.FLET_MIN``（flet 1.2.0 正式版基线）对齐；
2. **键盘事件键名**：flet 1.2 的 ``KeyboardEvent.key`` 是 ``ui.KeyboardKey``
   枚举（成员与自己的字符串值相等），全局快捷键按枚举成员判断；
3. **悬停载荷归一**：flet 1.2 的 ``on_hover`` 载荷可能是布尔值也可能是
   ``"true"`` 字符串，视图统一走 :func:`cstos.view.hooks.hover_entered`，
   不再直接比较字符串；
4. **输入框边框 API**：flet 1.2 弃用了 ``TextField.border_radius`` /
   ``border_color`` / ``border_width`` / ``focused_border_*`` 与
   ``InputBorder.OUTLINE`` 旧成员（1.3.0 删除），边框只能走
   ``border=ui.outline_input(...)`` / ``ui.NoInputBorder()``；
   旧 ``dropdownm2`` / ``ui.dropdown.Option`` 也不再使用。
"""

from __future__ import annotations

import ast
import types
from pathlib import Path

import pytest
from ui import ft

from cstos.view.hooks import hover_entered
from cstos.view.shell import is_dismiss_key, is_search_shortcut

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src" / "cstos"

#: flet 1.2 起弃用（1.3.0 删除）的 FormFieldControl 边框字段。
_DEPRECATED_BORDER_KWARGS = frozenset(
    {
        "border_radius",
        "border_color",
        "border_width",
        "focused_border_color",
        "focused_border_width",
    }
)
#: flet 1.2 起弃用的 InputBorder 旧枚举成员（改由 OutlineInputBorder 等类表达）。
_LEGACY_INPUT_BORDER_MEMBERS = (
    "InputBorder.OUTLINE",
    "InputBorder.UNDERLINE",
    "InputBorder.NONE",
)
#: 旧下拉选项写法：cs-ui 1.2 的 SelectBox 不再接受 dropdownm2.Option。
_LEGACY_DROPDOWN_MARKERS = ("dropdownm2.Option", "ui.dropdown.Option")


def test_pyproject_pins_cs_ui_v1_2_0() -> None:
    """依赖声明使用 cs-ui 1.2.0 正式下限（不再是 0.1.1 / 1.2.0.dev0）。"""
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert '"cs-ui>=1.2.0,<1.3"' in pyproject
    assert "1.2.0.dev0" not in pyproject
    assert "cs-ui>=0.1.1" not in pyproject


def _key_event(key: object, **mods: bool) -> types.SimpleNamespace:
    return types.SimpleNamespace(
        key=key,
        ctrl=mods.get("ctrl", False),
        shift=mods.get("shift", False),
        alt=mods.get("alt", False),
        meta=mods.get("meta", False),
    )


def test_search_shortcut_accepts_keyboard_key_enum() -> None:
    """Ctrl+Shift+F 按 KeyboardKey 枚举命中；缺修饰键或换键不误触。"""
    assert is_search_shortcut(_key_event(ft.KeyboardKey.F, ctrl=True, shift=True))
    # 枚举成员与自己的字符串值相等，历史字符串形态仍然兼容。
    assert is_search_shortcut(_key_event(str(ft.KeyboardKey.F), ctrl=True, shift=True))
    assert not is_search_shortcut(_key_event(ft.KeyboardKey.F, ctrl=True))
    assert not is_search_shortcut(_key_event(ft.KeyboardKey.G, ctrl=True, shift=True))


def test_dismiss_key_accepts_keyboard_key_enum() -> None:
    """Esc 关闭弹窗按 KeyboardKey.ESCAPE 判断，不依赖全小写字符串。"""
    assert is_dismiss_key(_key_event(ft.KeyboardKey.ESCAPE))
    assert not is_dismiss_key(_key_event(ft.KeyboardKey.ENTER))


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        (True, True),
        ("true", True),
        ("TRUE", True),
        (" 1 ", True),
        ("yes", True),
        (False, False),
        ("false", False),
        ("", False),
        (None, False),
    ],
)
def test_hover_payload_normalization(payload: object, expected: bool) -> None:
    """悬停载荷的布尔 / 字符串两种形态归一到同一个布尔结果。"""
    assert hover_entered(payload) is expected


def _static_offenders() -> list[str]:
    """扫描源码，返回仍在使用已弃用 / 已移除写法的位置。"""
    offenders: list[str] = []
    for path in SRC.rglob("*.py"):
        if "__pycache__" in path.parts:
            continue
        text = path.read_text(encoding="utf-8")
        relative = path.relative_to(SRC)
        for member in _LEGACY_INPUT_BORDER_MEMBERS:
            if member in text:
                offenders.append(f"{relative}: {member}")
        for marker in _LEGACY_DROPDOWN_MARKERS:
            if marker in text:
                offenders.append(f"{relative}: {marker}")
        tree = ast.parse(text, filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Compare):
                left = node.left
                if isinstance(left, ast.Attribute) and left.attr == "data":
                    for comparator in node.comparators:
                        if (
                            isinstance(comparator, ast.Constant)
                            and comparator.value in ("true", "false")
                        ):
                            offenders.append(
                                f"{relative}:{node.lineno}: 直接比较 event.data 字符串"
                            )
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            name = (
                func.attr
                if isinstance(func, ast.Attribute)
                else (func.id if isinstance(func, ast.Name) else "")
            )
            if name not in ("TextField", "Dropdown"):
                continue
            for kw in node.keywords:
                if kw.arg in _DEPRECATED_BORDER_KWARGS:
                    offenders.append(
                        f"{relative}:{node.lineno}: {name}(..., {kw.arg}=...)"
                    )
    return offenders


def test_no_deprecated_flet_api_in_source() -> None:
    """边框 / 下拉 / 悬停判断不再使用 flet 1.2 弃用或已移除的 API。"""
    offenders = _static_offenders()
    assert not offenders, "仍在用 flet 1.2 弃用 / 已移除写法：\n" + "\n".join(offenders)