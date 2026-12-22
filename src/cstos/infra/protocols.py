"""基础设施层对外暴露的抽象接口。

业务层（service）**只依赖本模块中的 Protocol**，不感知 TOML、SQLite、
JSON 或任何具体技术实现；具体实现位于同包的各个 ``*_store`` / ``*_repository``
模块中，由组合根负责装配。这样替换存储介质（例如改用 PostgreSQL 或云端
配置中心）时，业务代码无需改动。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from cstos.models import AppSettings, Item, Message, Module, User
from cstos.models.session import AuthSession


class SettingsStore(Protocol):
    """应用配置的持久化接口。"""

    def load(self) -> AppSettings:
        """读取配置；文件缺失或损坏时返回默认配置。"""
        ...

    def save(self, settings: AppSettings) -> None:
        """把配置写入持久化介质。"""
        ...

    def reload(self) -> AppSettings:
        """丢弃缓存，强制从持久化介质重新读取。"""
        ...


class PasswordHasher(Protocol):
    """密码哈希接口。"""

    def hash_password(self, password: str) -> str:
        """生成不可逆的密码哈希。"""
        ...

    def verify_password(self, password: str, stored_hash: str) -> bool:
        """校验明文密码与已存哈希是否匹配。"""
        ...


class SessionStore(Protocol):
    """登录状态持久化接口。"""

    def load(self) -> AuthSession | None:
        """读取已保存的登录状态；不存在或损坏时返回 ``None``。"""
        ...

    def save(self, session: AuthSession) -> None:
        """保存登录状态。"""
        ...

    def clear(self) -> None:
        """清除登录状态。"""
        ...


class WorkspaceRepository(Protocol):
    """工作区数据（模块 / 条目 / 消息）访问接口。"""

    def list_modules(self) -> tuple[Module, ...]:
        """按排序返回全部功能模块。"""
        ...

    def list_items(self, module_id: str) -> list[Item]:
        """返回模块下未隐藏的条目，置顶优先。"""
        ...

    def unread_total(self, module_id: str) -> int:
        """返回模块下未读消息总数（侧栏角标用）。"""
        ...

    def get_item(self, item_id: str) -> Item | None:
        """按 ID 取单个条目。"""
        ...

    def list_messages(self, item_id: str) -> list[Message]:
        """按顺序返回条目的全部消息。"""
        ...

    def add_message(self, item_id: str, role: str, text: str) -> Message:
        """追加一条消息并返回它。"""
        ...

    def update_item(self, item_id: str, **changes: object) -> Item | None:
        """更新条目字段并返回更新后的条目。"""
        ...

    def search_items(self, query: str) -> list[Item]:
        """跨模块搜索条目；查询为空时返回全部。"""
        ...

    def delete_item(self, item_id: str) -> bool:
        """删除条目，返回是否删除成功。"""
        ...


class UserRepository(Protocol):
    """用户账号访问接口。"""

    def find_by_username(self, username: str) -> User | None:
        """按用户名查找用户。"""
        ...

    def get(self, user_id: int) -> User | None:
        """按主键查找用户。"""
        ...

    def create(self, username: str, password_hash: str) -> User:
        """创建用户并返回它。"""
        ...

    def update_password_hash(self, user_id: int, password_hash: str) -> None:
        """更新指定用户的密码哈希。"""
        ...


@dataclass(frozen=True, slots=True)
class CommandResult:
    """外部命令行程序的一次执行结果。

    Attributes:
        returncode: 进程退出码；0 表示成功。
        stderr: 标准错误输出（已解码文本），失败原因通常在这里。
        stdout: 标准输出（已解码文本）；只有需要解析结果的探测类程序（如 ffprobe）
            才会填充。
    """

    returncode: int
    stderr: str = ""
    stdout: str = ""

    @property
    def ok(self) -> bool:
        """是否成功退出。"""
        return self.returncode == 0


class MediaConverter(Protocol):
    """本地媒体处理命令行程序（FFmpeg）的调用接口。

    业务层只依赖本协议：参数怎么拼是业务规则，怎么起进程、怎么回收输出
    是基础设施细节。
    """

    @property
    def executable(self) -> str | None:
        """可执行文件路径；本机未安装时返回 ``None``。"""
        ...

    async def run(self, arguments: Sequence[str]) -> CommandResult:
        """以给定参数异步执行一次转换。

        取消（``asyncio.CancelledError``）时必须先终止子进程再把取消向上传播。

        Args:
            arguments: 不含可执行文件的完整参数列表。

        Returns:
            退出码与标准错误输出。
        """
        ...


class MediaProbe(Protocol):
    """本地媒体元数据探测程序（ffprobe）的调用接口。

    与 :class:`MediaConverter` 同形的窄接口：业务层负责拼参数、解析结果，
    基础设施负责找到程序并收回输出。
    """

    @property
    def executable(self) -> str | None:
        """可执行文件路径；本机未安装时返回 ``None``。"""
        ...

    async def run(self, arguments: Sequence[str]) -> CommandResult:
        """以给定参数异步执行一次探测。

        取消（``asyncio.CancelledError``）时必须先终止子进程再把取消向上传播。

        Args:
            arguments: 不含可执行文件的完整参数列表。

        Returns:
            退出码、标准错误输出与标准输出（JSON 文本等）。
        """
        ...
