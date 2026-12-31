"""远程地址的口径与派生：从拉取地址里认出帐号与仓库，再换到目标托管平台。

「仅push」新增时，用户勾选的是平台而不是手填地址：先看所选远程的抓取地址
（``https://github.com/icstos/cs-skills.git`` / ``git@github.com:icstos/cs-skills.git``
等），取出其中的帐号与仓库信息，再按 ``git@<平台>:<帐号>/<仓库>`` 拼出推送地址。
解析与拼接都是纯函数，界面、视图模型与测试共用同一套规则，不存在两套口径。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urlsplit

__all__ = [
    "PUSH_PLATFORMS",
    "RepoIdentity",
    "parse_repo_identity",
    "platform_push_url",
]

#: 「仅push」可多选的托管平台；顺序即界面展示顺序与生成推送地址的顺序
PUSH_PLATFORMS: tuple[str, ...] = ("gitee.com", "gitcode.com", "github.com")

#: Windows 盘符路径（``D:/...``、``D:\\...``）不是托管地址，先从候选里排除
_DRIVE_PATH = re.compile(r"^[A-Za-z]:[\\/]")


@dataclass(frozen=True, slots=True)
class RepoIdentity:
    """远程地址里的帐号与仓库信息（例如 ``帐号=icstos``、``仓库=cs-skills.git``）。"""

    account: str
    repo: str

    @property
    def path(self) -> str:
        """``帐号/仓库`` 组成的路径，原样保留仓库后缀（如 ``.git``）与多级命名空间。"""
        return f"{self.account}/{self.repo}"


def parse_repo_identity(url: str) -> RepoIdentity | None:
    """从拉取地址里提取帐号与仓库信息；认不出来（本地路径等）返回 ``None``。

    支持 ``https://host/帐号/仓库.git``、``ssh://git@host[:port]/帐号/仓库.git``
    与 ``git@host:帐号/仓库.git`` 几类常见写法。本地路径、``file://``、缺少
    帐号或仓库的地址都不算，宁可挡住也不拼出错误的推送地址。
    """
    path = _remote_path(url.strip())
    if path is None:
        return None
    parts = [part for part in path.split("/") if part]
    if len(parts) < 2:
        return None
    # 最后一个路径段是仓库，前面的全是帐号 / 命名空间（两级地址时就是单纯的帐号）
    return RepoIdentity(account="/".join(parts[:-1]), repo=parts[-1])


def platform_push_url(platform: str, identity: RepoIdentity) -> str:
    """按平台拼出仅push 的 SSH 地址：``git@<平台>:<帐号>/<仓库>``。"""
    return f"git@{platform}:{identity.path}"


def _remote_path(text: str) -> str | None:
    """取出远程地址里的仓库路径（去掉协议、主机、端口、凭据与查询串）。"""
    if not text or _DRIVE_PATH.match(text):
        return None
    if "://" in text:
        parsed = urlsplit(text)
        if parsed.scheme.lower() == "file" or not parsed.netloc:
            return None
        return parsed.path
    # scp 风格：git@github.com:icstos/cs-skills.git（主机里必须有点号，避免把 a:b 当远程）
    if ":" in text:
        host_part, _, path = text.partition(":")
        if not host_part or "/" in host_part or "\\" in host_part:
            return None
        host = host_part.rsplit("@", 1)[-1]
        if "." not in host:
            return None
        return path
    return None
