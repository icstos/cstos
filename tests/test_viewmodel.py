"""视图模型与业务行为的单元测试。

全部为纯 Python 断言，不启动 UI —— 这正是分层带来的可测性：
状态与业务逻辑可以脱离 Flet 独立验证。
"""

from __future__ import annotations

import json

import pytest
from sqlalchemy import text
from sqlmodel import SQLModel, select

from cstos.infra.database import SqliteDatabase
from cstos.infra.seed import (
    DEFAULT_PASSWORD,
    DEFAULT_USERNAME,
    ensure_modules,
    seed_catalog,
)
from cstos.models import Item, Module, ModuleId
from cstos.viewmodel import (
    ChatDetailViewModel,
    ListPanelViewModel,
    LoginViewModel,
    RegisterViewModel,
    SearchOverlayViewModel,
    ThemeState,
)

# ── 模块 ────────────────────────────────────────────────────


def test_legacy_database_gains_project_module(tmp_path) -> None:
    """既有数据库只补齐新模块，重复执行不会产生重复记录。"""
    database = SqliteDatabase(f"sqlite:///{tmp_path / 'legacy.db'}")
    SQLModel.metadata.create_all(database.engine)
    with database.session() as session:
        seed_catalog(session)
        session.commit()
        legacy = session.get(Module, ModuleId.PROJECT_MANAGEMENT)
        assert legacy is not None
        session.delete(legacy)
        session.commit()

    ensure_modules(database)
    ensure_modules(database)

    with database.session() as session:
        ids = [module.id for module in session.exec(select(Module))]
    assert ids.count(ModuleId.PROJECT_MANAGEMENT) == 1


def test_legacy_database_renames_schedule_module(tmp_path) -> None:
    """既有库里的旧 ID 与旧名（待办事项 / 任务管理）迁移为「日程管理」，且幂等。"""
    database = SqliteDatabase(f"sqlite:///{tmp_path / 'rename.db'}")
    SQLModel.metadata.create_all(database.engine)
    with database.session() as session:
        seed_catalog(session)
        legacy = session.get(Module, ModuleId.SCHEDULE)
        assert legacy is not None
        # 模拟上一版落库的模块行：ID 为 todo、名称仍是「任务管理」、图标是旧勾选圆
        legacy.id = "todo"
        legacy.label = "任务管理"
        legacy.icon = "CHECK_CIRCLE_OUTLINE"
        legacy.icon_filled = "CHECK_CIRCLE"
        session.commit()

    ensure_modules(database)
    ensure_modules(database)

    with database.session() as session:
        migrated = session.get(Module, ModuleId.SCHEDULE)
        assert migrated is not None
        assert migrated.label == "日程管理"
        assert migrated.icon == "EDIT_CALENDAR_OUTLINED"
        assert migrated.icon_filled == "EDIT_CALENDAR"
        assert migrated.sort_order == 4
        assert session.get(Module, "todo") is None


def test_legacy_module_items_follow_id_migration(tmp_path) -> None:
    """旧 ID 下若挂有条目，迁移后条目改挂新 ID 且不丢失。"""
    database = SqliteDatabase(f"sqlite:///{tmp_path / 'item.db'}")
    SQLModel.metadata.create_all(database.engine)
    with database.session() as session:
        seed_catalog(session)
        legacy = session.get(Module, ModuleId.SCHEDULE)
        assert legacy is not None
        legacy.id = "todo"
        session.add(Item(id="legacy-note", module_id="todo", name="旧条目"))
        session.commit()

    ensure_modules(database)

    with database.session() as session:
        item = session.get(Item, "legacy-note")
        assert item is not None
        assert item.module_id == ModuleId.SCHEDULE
        assert session.get(Module, "todo") is None


def test_custom_module_label_is_preserved(tmp_path) -> None:
    """用户自定义过名称时不覆盖，迁移只认精确的历史旧名。"""
    from cstos.infra.seed import rename_label

    assert rename_label(ModuleId.SCHEDULE, "待办事项", "日程管理") == "日程管理"
    assert rename_label(ModuleId.SCHEDULE, "任务管理", "日程管理") == "日程管理"
    assert rename_label(ModuleId.SCHEDULE, "我的清单", "日程管理") == "我的清单"
    assert rename_label(ModuleId.CHAT, "任务管理", "聊天") == "任务管理"

    database = SqliteDatabase(f"sqlite:///{tmp_path / 'custom.db'}")
    SQLModel.metadata.create_all(database.engine)
    with database.session() as session:
        seed_catalog(session)
        custom = session.get(Module, ModuleId.SCHEDULE)
        assert custom is not None
        custom.label = "我的清单"
        session.commit()

    ensure_modules(database)

    with database.session() as session:
        kept = session.get(Module, ModuleId.SCHEDULE)
        assert kept is not None
        assert kept.label == "我的清单"


# ── 未读计数 ────────────────────────────────────────────────


class TestUnreadCount:
    def test_mark_unread_writes_badge_count(self, container) -> None:
        """右键「标为未读」后，角标有数字可显示。"""
        service = container.workspace_service
        service.mark_unread("zhang")

        item = service.get_item("zhang")
        assert item is not None
        assert item.unread_count == 1
        assert item.unread_badge_count == 1

    def test_mark_read_clears_badge_count(self, container) -> None:
        """查看后清未读：标记与计数同时归零。"""
        service = container.workspace_service
        service.mark_unread("zhang", count=5)
        service.mark_read("zhang")

        item = service.get_item("zhang")
        assert item is not None
        assert item.is_unread is False
        assert item.unread_count == 0
        assert item.unread_badge_count == 0

    def test_nav_rail_totals_all_chat_unread(self, container) -> None:
        """侧栏角标是聊天未读消息总和，并随服务写入即时更新。"""
        service = container.workspace_service
        service.mark_unread("zhang", count=2)
        service.mark_unread("li", count=3)

        assert container.nav_rail.chat_unread_total == 5

        service.mark_read("zhang")
        assert container.nav_rail.chat_unread_total == 3

    def test_nav_rail_total_ignores_hidden_items(self, container) -> None:
        """隐藏的会话不再计入侧栏角标。"""
        service = container.workspace_service
        service.mark_unread("zhang", count=4)
        assert container.nav_rail.chat_unread_total == 4

        service.hide_item("zhang")
        assert container.nav_rail.chat_unread_total == 0

    def test_badge_count_falls_back_and_respects_read_flag(self) -> None:
        """旧数据只有未读标记时按 1 条算；已读一律不显示。"""
        item = Item(id="legacy", module_id="chat", name="旧", is_unread=True)
        assert item.unread_badge_count == 1

        item.unread_count = 7
        assert item.unread_badge_count == 7

        item.is_unread = False
        assert item.unread_badge_count == 0

    def test_legacy_database_gains_unread_count(self, tmp_path) -> None:
        """老库补列后，已标未读的条目自动补成 1 条，已有计数不被覆盖。"""
        database = SqliteDatabase(f"sqlite:///{tmp_path / 'unread_legacy.db'}")
        with database.engine.begin() as connection:
            connection.execute(
                text(
                    "CREATE TABLE module (id VARCHAR NOT NULL PRIMARY KEY, "
                    "label VARCHAR NOT NULL, icon VARCHAR NOT NULL, "
                    "icon_filled VARCHAR NOT NULL, sort_order INTEGER NOT NULL)"
                )
            )
            connection.execute(
                text(
                    "CREATE TABLE item (id VARCHAR NOT NULL PRIMARY KEY, "
                    "module_id VARCHAR NOT NULL, name VARCHAR NOT NULL, "
                    "subtitle VARCHAR NOT NULL, preview VARCHAR NOT NULL, "
                    "time VARCHAR NOT NULL, color VARCHAR NOT NULL, "
                    "detail_title VARCHAR NOT NULL, detail_body VARCHAR NOT NULL, "
                    "is_unread BOOLEAN DEFAULT 0, is_pinned BOOLEAN DEFAULT 0, "
                    "is_hidden BOOLEAN DEFAULT 0)"
                )
            )
            connection.execute(
                text(
                    "INSERT INTO module VALUES ('chat', '聊天', 'chat', 'chat', 0)"
                )
            )
            connection.execute(
                text(
                    "INSERT INTO item (id, module_id, name, subtitle, preview, time, "
                    "color, detail_title, detail_body, is_unread) "
                    "VALUES ('legacy', 'chat', '旧', '', '', '', '#fff', '', '', 1)"
                )
            )

        database.initialize(lambda session: None)
        database.initialize(lambda session: None)  # 幂等

        with database.session() as session:
            item = session.get(Item, "legacy")
            assert item is not None
            assert item.unread_count == 1


# ── 认证 ────────────────────────────────────────────────────


class TestAuth:
    def test_login_success_returns_default_route(self, container) -> None:
        vm = LoginViewModel(container.auth_service, container.workspace_service)
        vm.set_username(DEFAULT_USERNAME)
        vm.set_password(DEFAULT_PASSWORD)

        route = vm.submit()

        assert route is not None and route.startswith("/chat/")
        assert vm.error == ""

    def test_login_failure_sets_error(self, container) -> None:
        vm = LoginViewModel(container.auth_service, container.workspace_service)
        vm.set_username(DEFAULT_USERNAME)
        vm.set_password("wrong-password")

        assert vm.submit() is None
        assert vm.error == "用户名或密码错误"

    def test_register_rejects_empty_then_mismatch(self, container) -> None:
        vm = RegisterViewModel(container.auth_service, container.workspace_service)

        assert vm.submit() is None
        assert vm.error == "用户名和密码不能为空"

        vm.set_username("newbie")
        vm.set_password("secret")
        vm.set_confirm("different")
        assert vm.submit() is None
        assert vm.error == "两次输入的密码不一致"

    def test_register_then_duplicate(self, container) -> None:
        vm = RegisterViewModel(container.auth_service, container.workspace_service)
        vm.set_username("newbie")
        vm.set_password("secret")
        vm.set_confirm("secret")

        assert vm.submit() is not None

        dup = RegisterViewModel(container.auth_service, container.workspace_service)
        dup.set_username("newbie")
        dup.set_password("secret")
        dup.set_confirm("secret")
        assert dup.submit() is None
        assert dup.error == "用户名已存在"

    def test_change_password_flow(self, container) -> None:
        login = LoginViewModel(container.auth_service, container.workspace_service)
        login.set_username(DEFAULT_USERNAME)
        login.set_password(DEFAULT_PASSWORD)
        login.submit()

        vm = container.change_password
        vm.set_old_password("wrong")
        vm.set_new_password("brand-new")
        vm.set_confirm("brand-new")
        vm.submit()
        assert vm.error == "旧密码错误"

        vm.set_old_password(DEFAULT_PASSWORD)
        vm.submit()
        assert vm.error == ""
        assert vm.message == "密码修改成功"
        # 成功后输入框被清空
        assert vm.old_password == "" and vm.new_password == ""

        # 新密码确实生效
        again = LoginViewModel(container.auth_service, container.workspace_service)
        again.set_username(DEFAULT_USERNAME)
        again.set_password("brand-new")
        assert again.submit() is not None

    def test_logout_clears_session(self, container) -> None:
        login = LoginViewModel(container.auth_service, container.workspace_service)
        login.set_username(DEFAULT_USERNAME)
        login.set_password(DEFAULT_PASSWORD)
        login.submit()

        assert container.auth_service.current_session() is not None
        route = container.settings.logout()
        assert route == "/login"
        assert container.auth_service.current_session() is None

    def test_session_is_cached_until_explicit_refresh(
        self, container, tmp_path
    ) -> None:
        """会话文件只在首次读取，refresh() 后才重新加载。"""
        service = container.auth_service
        assert service.current_session() is None

        session_file = tmp_path / "auth.json"
        session_file.write_text(
            json.dumps(
                {"user_id": 1, "username": "admin", "avatar_color": "#3b7cff"}
            ),
            encoding="utf-8",
        )

        assert service.current_session() is None
        refreshed = service.refresh()
        assert refreshed is not None and refreshed.username == "admin"


# ── 列表 ────────────────────────────────────────────────────


class TestListPanel:
    @pytest.fixture
    def vm(self, container) -> ListPanelViewModel:
        return ListPanelViewModel(
            container.workspace_service, container.settings_service
        )

    def test_sync_route_loads_items_and_redirects(self, vm) -> None:
        target = vm.sync_route("/chat")

        assert target is not None and target.startswith("/chat/")
        assert vm.items  # 已载入条目

    def test_sync_route_resets_search(self, vm) -> None:
        vm.sync_route("/chat/zhang")
        vm.set_query("李")
        assert len(vm.items) == 1

        vm.sync_route("/chat/li")
        assert vm.query == ""

    def test_search_filters_by_name_and_preview(self, vm) -> None:
        vm.sync_route("/chat/zhang")

        vm.set_query("张三")
        assert [item.name for item in vm.items] == ["张三"]

        vm.set_query("不存在的关键词")
        assert vm.items == ()

    def test_resize_is_clamped(self, vm) -> None:
        layout = container_layout(vm)
        start = vm.width

        vm.resize_by(10_000)
        assert vm.width == layout.list_max

        vm.resize_by(-10_000)
        assert vm.width == layout.list_min

        vm.resize_by(0)
        assert vm.width != start or layout.list_min == layout.list_max

    def test_open_clears_unread_and_returns_route(self, vm, container) -> None:
        """点击行即清未读，重复点击当前行也不会留下数字。"""
        vm.sync_route("/chat/zhang")
        container.workspace_service.mark_unread("zhang")
        vm.refresh()
        assert next(i for i in vm.items if i.id == "zhang").unread_badge_count == 1

        assert vm.open("zhang") == "/chat/zhang"
        assert next(i for i in vm.items if i.id == "zhang").unread_badge_count == 0

    def test_toggle_pin_changes_order(self, vm) -> None:
        vm.sync_route("/chat/zhang")
        before = [item.id for item in vm.items]

        vm.activate("toggle_pin", before[0])
        vm.sync_route("/chat/zhang")
        assert vm.items[0].is_pinned is True

    def test_hide_selected_item_returns_next_route(self, vm) -> None:
        vm.sync_route("/chat/zhang")
        selected = vm.selected_item_id

        target = vm.activate("hide", selected)

        assert target is not None
        assert selected not in [item.id for item in vm.items]

    def test_delete_non_selected_item_keeps_route(self, vm) -> None:
        vm.sync_route("/chat/zhang")
        other = next(i.id for i in vm.items if i.id != vm.selected_item_id)

        assert vm.activate("delete", other) is None
        assert other not in [item.id for item in vm.items]


def container_layout(vm: ListPanelViewModel):
    """读取视图模型使用的布局配置（用于断言区间）。"""
    return vm._settings.layout()


# ── 会话与搜索 ──────────────────────────────────────────────


class TestShellAndSearch:
    def test_unauthenticated_requires_login(self, container) -> None:
        assert container.shell.guard_route() == "/login"

    def test_search_results_only_when_open(self, container) -> None:
        vm: SearchOverlayViewModel = container.search_overlay
        assert vm.results == ()

        vm.open()
        vm.set_query("张三")
        names = [item.name for item in vm.results]
        # 搜索同时匹配名称与预览：产品部的预览里也含「张三」
        assert "张三" in names
        assert "产品部" in names

        vm.close()
        assert vm.results == () and vm.query == ""


# ── 聊天与主题 ──────────────────────────────────────────────


class TestChatAndTheme:
    def test_loading_chat_clears_unread(self, container) -> None:
        """经路由打开会话也算已查看，角标数字随之消除。"""
        service = container.workspace_service
        service.mark_unread("zhang", count=3)
        vm: ChatDetailViewModel = container.chat_detail

        vm.load("zhang")
        assert vm.item is not None and vm.item.unread_badge_count == 0

        # 右键刚标为未读、又点开同一会话：路由没变也要清除
        service.mark_unread("zhang", count=2)
        vm.load("zhang")
        assert vm.item is not None and vm.item.unread_badge_count == 0

    def test_send_message_appends_and_clears_draft(self, container) -> None:
        vm: ChatDetailViewModel = container.chat_detail
        vm.load("zhang")
        before = len(vm.messages)

        vm.set_draft("  新消息内容  ")
        vm.send()

        assert len(vm.messages) == before + 1
        assert vm.messages[-1].text == "新消息内容"
        assert vm.draft == ""

    def test_send_blank_is_ignored(self, container) -> None:
        vm: ChatDetailViewModel = container.chat_detail
        vm.load("zhang")
        before = len(vm.messages)

        vm.set_draft("   ")
        vm.send()

        assert len(vm.messages) == before

    def test_theme_apply_notifies_subscribers(self, container) -> None:
        theme: ThemeState = container.theme
        calls: list[int] = []
        theme.subscribe(lambda: calls.append(1))

        theme.apply_colors({"accent": "#123456"})

        assert calls == [1]
        assert theme.colors.accent == "#123456"
        # 已持久化：重新读取仍然生效
        assert container.settings_service.reload().colors.accent == "#123456"
