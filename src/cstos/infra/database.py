"""SQLite 数据库连接、建表与结构迁移。

只负责「连接与结构」，不含任何业务查询——数据访问由
:mod:`infra.workspace_repository` 与 :mod:`infra.user_repository` 承担。
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import event, text
from sqlalchemy.engine import Engine
from sqlmodel import Session, SQLModel, create_engine, select

from cstos.models import Module

logger = logging.getLogger(__name__)

_SQLITE_PREFIX = "sqlite:///"

# 为既有 Item 表补齐后加的列。先查表结构再补缺失列，避免每次启动
# 都执行必然失败的 ALTER TABLE 并吞掉异常。
_ITEM_COLUMNS: tuple[tuple[str, str], ...] = (
    ("is_unread", "BOOLEAN DEFAULT FALSE"),
    ("unread_count", "INTEGER DEFAULT 0"),
    ("is_pinned", "BOOLEAN DEFAULT FALSE"),
    ("is_hidden", "BOOLEAN DEFAULT FALSE"),
)

# 旧库和新种子数据可能只有 is_unread 而没有计数；启动时补一条，
# 让角标有数字可显示。条件带 unread_count = 0，故不会覆盖已有的计数。
_BACKFILL_UNREAD_COUNT = """
    UPDATE item
    SET unread_count = 1
    WHERE is_unread = 1 AND COALESCE(unread_count, 0) = 0
"""

#: 历史表名 → 现行表名：改名不丢数据，在建表前把旧表原样改名（幂等）。
_LEGACY_TABLES: tuple[tuple[str, str], ...] = (("tasks", "schedules"),)

#: 日程表旧版「分类」枚举值：迁移为「项目」后不再有意义，统一清空为未指定。
_SCHEDULE_LEGACY_CATEGORY_VALUES: tuple[str, ...] = ("work", "study", "life")
#: 旧版分类列可能留下的索引名（表改名不会跟着改索引名，两种都要收）。
_LEGACY_CATEGORY_INDEXES: tuple[str, ...] = ("ix_schedules_category", "ix_tasks_category")


def rename_legacy_tables(engine: Engine) -> tuple[tuple[str, str], ...]:
    """把历史表名原样改名为现行表名（幂等），返回实际发生的改名。

    只在「旧表存在、新表不存在」时执行 ``ALTER TABLE ... RENAME TO``：
    数据、列与索引整体保留，随后 ``create_all`` 看到新表已存在便跳过，
    不会建出一张空表把旧数据晾在一边。独立装配仓储（不经过宿主初始化）
    时也调用它，两条路径都能把既有数据带过来。

    Args:
        engine: 已配置的 SQLAlchemy 引擎。

    Returns:
        实际发生的 ``(旧表名, 新表名)`` 元组；没有可迁移的表时为空。
    """
    renamed: list[tuple[str, str]] = []
    with engine.begin() as connection:
        existing = {
            row[0]
            for row in connection.execute(
                text("SELECT name FROM sqlite_master WHERE type = 'table'")
            )
        }
        for old, new in _LEGACY_TABLES:
            if old in existing and new not in existing:
                connection.execute(text(f'ALTER TABLE "{old}" RENAME TO "{new}"'))
                renamed.append((old, new))
    for old, new in renamed:
        logger.info("数据表已迁移: %s → %s", old, new)
    return tuple(renamed)


def migrate_schedule_project_column(engine: Engine) -> bool:
    """把日程表的旧 ``category`` 列原地迁移为 ``project`` 列（幂等）。

    只在 ``schedules`` 表存在、且仍是旧列名 ``category`` 时执行：
    ``ALTER TABLE ... RENAME COLUMN`` 保留其余列数据，旧分类值（工作 / 学习 / 生活）
    清空为未指定 —— 它们不是项目名，留着会让界面显示一个不存在的项目。
    独立装配日程仓储（不经过宿主初始化）时也调用它，两条路径都能完成升级。

    Args:
        engine: 已配置的 SQLAlchemy 引擎。

    Returns:
        确实执行了迁移返回 ``True``；表不存在或已是新结构返回 ``False``。
    """
    with engine.begin() as connection:
        existing = {
            row[0]
            for row in connection.execute(
                text("SELECT name FROM sqlite_master WHERE type = 'table'")
            )
        }
        if "schedules" not in existing:
            return False
        columns = {
            row[1]
            for row in connection.execute(text('PRAGMA table_info("schedules")'))
        }
        if "project" in columns or "category" not in columns:
            return False
        connection.execute(
            text('ALTER TABLE "schedules" RENAME COLUMN "category" TO "project"')
        )
        for index_name in _LEGACY_CATEGORY_INDEXES:
            connection.execute(text(f'DROP INDEX IF EXISTS "{index_name}"'))
        connection.execute(
            text('CREATE INDEX IF NOT EXISTS "ix_schedules_project" ON "schedules" ("project")')
        )
        placeholders = ", ".join(f"'{value}'" for value in _SCHEDULE_LEGACY_CATEGORY_VALUES)
        connection.execute(
            text(f'UPDATE "schedules" SET "project" = \'\' WHERE "project" IN ({placeholders})')
        )
    logger.info("schedules 表列已迁移: category → project（旧分类值已清空）")
    return True


class SqliteDatabase:
    """数据库门面：持有引擎单例并提供会话。

    Args:
        url: SQLAlchemy 连接串，例如 ``sqlite:///data/cstos.db``。
    """

    def __init__(self, url: str) -> None:
        self._url = url
        self._engine: Engine | None = None

    @property
    def engine(self) -> Engine:
        """惰性创建并返回引擎单例。

        对 SQLite 会先确保数据库文件所在目录存在。
        """
        if self._engine is None:
            if self._url.startswith(_SQLITE_PREFIX):
                db_path = Path(self._url.removeprefix(_SQLITE_PREFIX))
                db_path.parent.mkdir(parents=True, exist_ok=True)
            self._engine = create_engine(
                self._url, connect_args={"check_same_thread": False}
            )
            if self._url.startswith(_SQLITE_PREFIX):
                event.listen(self._engine, "connect", _configure_sqlite)
        return self._engine

    def session(self) -> Session:
        """创建一个新的数据库会话。

        Returns:
            调用方负责关闭的 :class:`~sqlmodel.Session`（可直接用作上下文管理器）。
        """
        return Session(self.engine, expire_on_commit=False)

    @contextmanager
    def transaction(self) -> Iterator[Session]:
        """事务边界：正常退出提交，异常回滚，最后一定关闭。

        供新仓储统一使用；既有仓储仍可显式 ``session.commit()``。
        """
        session = Session(self.engine, expire_on_commit=False)
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def initialize(self, seeder: Callable[[Session], None]) -> None:
        """建表、迁移结构，并在库为空时执行种子填充。

        Args:
            seeder: 数据库为空时调用的种子填充回调。
        """
        rename_legacy_tables(self.engine)
        migrate_schedule_project_column(self.engine)
        SQLModel.metadata.create_all(self.engine)
        self._migrate_item_columns()
        with self.session() as session:
            if session.exec(select(Module)).first():
                return
            seeder(session)
            session.commit()

    def _migrate_item_columns(self) -> None:
        """为既有 Item 表补齐后加的列并回填未读计数（幂等）。

        一次性读取 ``PRAGMA table_info(item)`` 得到现有列，只对缺失列执行
        ``ALTER TABLE``。相比「先执行再吞异常」更省启动时间，也不会把
        预期内的错误混进日志。最后把只有 ``is_unread`` 的旧记录补成 1 条，
        已有计数不被覆盖。
        """
        with self.engine.connect() as connection:
            existing = {
                row[1] for row in connection.execute(text("PRAGMA table_info(item)"))
            }
            added: list[str] = []
            for name, definition in _ITEM_COLUMNS:
                if name in existing:
                    continue
                connection.execute(
                    text(f"ALTER TABLE item ADD COLUMN {name} {definition}")
                )
                added.append(name)
            backfilled = connection.execute(
                text(_BACKFILL_UNREAD_COUNT)
            ).rowcount or 0
            if added or backfilled:
                connection.commit()
            if added:
                logger.info("item 表已补齐列: %s", ", ".join(added))


def _configure_sqlite(dbapi_connection: object, _record: object) -> None:
    """为每个 SQLite 连接启用 WAL、外键约束与忙等待。

    后台线程池与异步任务会并发读写同一个库，WAL + busy_timeout 让读不阻塞写；
    外键约束保证提交记录随项目一起清理。
    """
    cursor = dbapi_connection.cursor()  # type: ignore[attr-defined]
    try:
        for pragma in (
            "PRAGMA journal_mode=WAL",
            "PRAGMA synchronous=NORMAL",
            "PRAGMA foreign_keys=ON",
            "PRAGMA busy_timeout=5000",
        ):
            cursor.execute(pragma)
    finally:
        cursor.close()
