"""数据库种子数据。

仅在数据库为空时填充演示数据；``ensure_default_user`` 则每次启动都会检查，
确保默认账号存在。所有内容与既有数据**逐字保持一致**，避免用户库中出现
重复或缺失条目。
"""

from __future__ import annotations

from sqlalchemy import update
from sqlmodel import Session, select

from cstos.infra.database import SqliteDatabase
from cstos.infra.protocols import PasswordHasher
from cstos.models import Item, Message, Module, ModuleId, User
from cstos.models.entities import DEFAULT_AVATAR_COLOR

DEFAULT_USERNAME = "admin"
"""默认账号用户名。"""

DEFAULT_PASSWORD = "123456"
"""默认账号密码。"""


LEGACY_MODULE_IDS: dict[str, str] = {
    "todo": ModuleId.SCHEDULE,
}
"""内置模块的历史 ID → 当前 ID，用于既有库改名迁移。

键是**旧的**模块 ID，值是现行的 :class:`ModuleId`。迁移只改 ID 本身，
名称、图标与排序原样沿用，随后由 :func:`ensure_modules` 统一校正。
"""

LEGACY_LABELS: dict[str, frozenset[str]] = {
    ModuleId.SCHEDULE: frozenset({"待办事项", "任务管理"}),
}
"""内置模块的历史显示名 → 当前显示名的来源，用于既有库改名迁移。

键是模块 ID，值是**旧的** label 集合（从早到晚）。用户若自定义过名称
（不命中历史旧名），迁移不会覆盖。
"""


def rename_label(module_id: str, current: str, canonical: str) -> str:
    """返回模块应显示的 label：旧名迁移到新名，其余原样保留。

    Args:
        module_id: 模块 ID（如 :attr:`ModuleId.SCHEDULE`）。
        current: 数据库中当前的 label。
        canonical: 种子里定义的标准 label。

    Returns:
        需要显示的名称。仅当 ``current`` 命中该模块的历史旧名时才迁移。
    """
    return canonical if current in LEGACY_LABELS.get(module_id, frozenset()) else current


def _migrate_legacy_module(session: Session, legacy_id: str, module_id: str) -> bool:
    """把旧 ID 的内置模块行迁到新 ID（保留名称、图标与排序）。

    先插入新 ID 行、再把引用旧 ID 的条目改挂过去，最后删除旧行 ——
    整个顺序满足 ``item.module_id`` 的外键约束，换 ID 不会丢条目。

    Returns:
        确实发生了迁移返回 ``True``；旧行不存在或新行已存在返回 ``False``。
    """
    legacy = session.get(Module, legacy_id)
    if legacy is None or session.get(Module, module_id) is not None:
        return False
    session.add(
        Module(
            id=module_id,
            label=legacy.label,
            icon=legacy.icon,
            icon_filled=legacy.icon_filled,
            sort_order=legacy.sort_order,
        )
    )
    session.flush()
    session.exec(
        update(Item).where(Item.module_id == legacy_id).values(module_id=module_id)
    )
    session.delete(legacy)
    session.flush()
    return True


def _modules() -> list[Module]:
    """内置功能模块。"""
    return [
        Module(
            id=ModuleId.CHAT,
            label="聊天",
            icon="CHAT_BUBBLE_OUTLINE",
            icon_filled="CHAT_BUBBLE",
            sort_order=0,
        ),
        Module(
            id=ModuleId.CONTACTS,
            label="通讯录",
            icon="CONTACTS_OUTLINED",
            icon_filled="CONTACTS",
            sort_order=1,
        ),
        Module(
            id=ModuleId.EMAIL,
            label="邮箱",
            icon="MAIL_OUTLINE",
            icon_filled="MAIL",
            sort_order=2,
        ),
        Module(
            id=ModuleId.PROJECT_MANAGEMENT,
            label="项目管理",
            icon="FOLDER_OUTLINED",
            icon_filled="FOLDER",
            sort_order=3,
        ),
        Module(
            id=ModuleId.SCHEDULE,
            label="日程管理",
            icon="EDIT_CALENDAR_OUTLINED",
            icon_filled="EDIT_CALENDAR",
            sort_order=4,
        ),
        Module(
            id=ModuleId.TOOLS,
            label="工具",
            icon="HANDYMAN_OUTLINED",
            icon_filled="HANDYMAN",
            sort_order=5,
        ),
    ]


def _items() -> list[Item]:
    """演示条目。"""
    return [
        # ── 聊天 ──────────────────────────────────────────
        Item(
            id="zhang",
            module_id="chat",
            name="张三",
            subtitle="产品部 · 经理",
            preview="好的，明天下午三点会议室见",
            time="14:32",
            color="#4a90d9",
        ),
        Item(
            id="li",
            module_id="chat",
            name="李四",
            subtitle="研发部 · 工程师",
            preview="代码已合并到 develop 分支",
            time="11:05",
            color="#50c878",
        ),
        Item(
            id="wang",
            module_id="chat",
            name="王五",
            subtitle="设计部 · UI",
            preview="[图片] 新版首页稿已上传",
            time="昨天",
            color="#e6a23c",
        ),
        Item(
            id="group",
            module_id="chat",
            name="项目 Alpha 组",
            subtitle="8 人",
            preview="赵六: 本周迭代已排期",
            time="昨天",
            color="#9b59b6",
        ),
        # ── 通讯录 ────────────────────────────────────────
        Item(
            id="dept_rd",
            module_id="contacts",
            name="研发部",
            subtitle="24 人",
            preview="李四、王五、周八…",
            color="#3b7cff",
            detail_title="研发部",
            detail_body=(
                "部门成员 24 人\n\n"
                "· 李四 — 高级工程师\n"
                "· 王五 — 前端工程师\n"
                "· 周八 — 测试工程师\n"
                "· …"
            ),
        ),
        Item(
            id="dept_pd",
            module_id="contacts",
            name="产品部",
            subtitle="12 人",
            preview="张三、钱九…",
            color="#50c878",
            detail_title="产品部",
            detail_body="部门成员 12 人\n\n· 张三 — 产品经理\n· 钱九 — 产品助理",
        ),
        Item(
            id="dept_ds",
            module_id="contacts",
            name="设计部",
            subtitle="8 人",
            preview="王五、吴十…",
            color="#e6a23c",
            detail_title="设计部",
            detail_body="部门成员 8 人\n\n· 王五 — UI 设计师\n· 吴十 — 视觉设计师",
        ),
        # ── 邮箱 ──────────────────────────────────────────
        Item(
            id="mail1",
            module_id="email",
            name="系统通知",
            subtitle="noreply@company.com",
            preview="【重要】账号安全提醒",
            time="09:12",
            color="#e74c3c",
            detail_title="【重要】账号安全提醒",
            detail_body=(
                "尊敬的用户：\n\n"
                "检测到您的账号在新设备登录。"
                "如非本人操作，请立即修改密码并联系 IT 支持。\n\n"
                "此致\n安全中心"
            ),
        ),
        Item(
            id="mail2",
            module_id="email",
            name="人力资源部",
            subtitle="hr@company.com",
            preview="2026 年度体检安排",
            time="昨天",
            color="#3b7cff",
            detail_title="2026 年度体检安排",
            detail_body=(
                "各位同事：\n\n"
                "公司年度体检定于 6 月 1 日—6 月 15 日进行，"
                "请登录 OA 预约时段。\n\n人力资源部"
            ),
        ),
        Item(
            id="mail3",
            module_id="email",
            name="行政部",
            subtitle="admin@company.com",
            preview="办公区空调检修通知",
            time="周一",
            color="#50c878",
            detail_title="办公区空调检修通知",
            detail_body=(
                "本周六 9:00—17:00 将进行中央空调检修，"
                "请提前关窗并收好个人物品。\n\n行政部"
            ),
        ),
    ]


_MESSAGES: tuple[tuple[str, str, str, int], ...] = (
    ("zhang", "them", "你好，明天的评审会还照常吗？", 0),
    ("zhang", "me", "是的，三点会议室，我稍后发议程。", 1),
    ("zhang", "them", "好的，明天下午三点会议室见", 2),
    ("li", "them", "PR #128 你看一下？", 0),
    ("li", "me", "正在看，接口部分有个小问题。", 1),
    ("li", "them", "代码已合并到 develop 分支", 2),
    ("wang", "them", "新版首页稿已上传 Figma", 0),
    ("wang", "me", "收到，下午和设计组一起过一遍。", 1),
    ("group", "them", "赵六: 本周迭代已排期", 0),
    ("group", "them", "孙七: 测试环境今晚升级", 1),
    ("group", "me", "收到，我会同步给相关同学。", 2),
)


def seed_catalog(session: Session) -> None:
    """填充演示用模块、条目与聊天消息。

    Args:
        session: 数据库会话。
    """
    session.add_all(_modules())
    session.add_all(_items())
    session.add_all(
        Message(item_id=item_id, role=role, text=text, sort_order=order)
        for item_id, role, text, order in _MESSAGES
    )


def ensure_modules(database: SqliteDatabase) -> None:
    """补齐缺失的内置模块，并迁移改过 ID / 名称的内置模块（幂等）。

    种子数据只在空库执行；新增模块时既有数据库不会自动出现图标。
    这里按 ID 补齐**只插入缺失项**，不覆盖用户已有的排序；历史 ID
    （见 :data:`LEGACY_MODULE_IDS`）就地迁移到现行 ID；名称与图标仅在
    命中 :data:`LEGACY_LABELS` 的历史旧名、或仍是标准名时同步为最新值，
    用户自定义的名称原样保留。
    """
    with database.session() as session:
        for legacy_id, module_id in LEGACY_MODULE_IDS.items():
            _migrate_legacy_module(session, legacy_id, module_id)
        for module in _modules():
            existing = session.exec(
                select(Module).where(Module.id == module.id)
            ).first()
            if existing is None:
                session.add(module)
                continue
            historical = existing.label in LEGACY_LABELS.get(module.id, frozenset())
            if historical or existing.label == module.label:
                existing.label = module.label
                existing.icon = module.icon
                existing.icon_filled = module.icon_filled
        session.commit()


def ensure_default_user(database: SqliteDatabase, hasher: PasswordHasher) -> None:
    """确保默认账号存在（用户表非空时不做任何事）。

    Args:
        database: 数据库门面。
        hasher: 密码哈希器。
    """
    with database.session() as session:
        if session.exec(select(User)).first():
            return
        session.add(
            User(
                username=DEFAULT_USERNAME,
                password_hash=hasher.hash_password(DEFAULT_PASSWORD),
                avatar_color=DEFAULT_AVATAR_COLOR,
            )
        )
        session.commit()


def initialize_database(database: SqliteDatabase, hasher: PasswordHasher) -> None:
    """建表、填充演示数据，并保证默认账号存在。

    Args:
        database: 数据库门面。
        hasher: 密码哈希器。
    """
    database.initialize(seed_catalog)
    ensure_modules(database)
    ensure_default_user(database, hasher)
