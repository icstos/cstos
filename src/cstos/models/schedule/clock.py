"""时间约定：持久化时间戳统一使用带 UTC 时区的当前时刻。"""
from __future__ import annotations

from datetime import UTC, datetime

__all__ = ["utc_now"]


def utc_now() -> datetime:
    """返回带 UTC 时区的当前时间。"""
    return datetime.now(UTC)
