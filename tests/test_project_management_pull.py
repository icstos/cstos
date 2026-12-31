"""拉取页的契约：git 输出的解析、远程名校验、视图模型的取舍，以及底部提示。

这些都不需要 Flet 会话，也不需要真仓库：解析与校验是纯函数，视图模型只依赖
:class:`~cstos.service.project_management.pull_service.PullService` 的接口形状，用一个假实现就能走完
"换项目 → 探测 → 拉取"全流程。
"""

from __future__ import annotations

import asyncio
from datetime import datetime

from cstos.infra.project_management.git_cli import (
    GitCli,
    _parse_counts,
    _parse_remote_v,
    _pull_summary,
)
from cstos.models.project_management.dtos import (
    Change,
    CommandResult,
    Commit,
    GitStatus,
    Project,
    PullOutcome,
    PullSnapshot,
    Remote,
    RemoteComparison,
)
from cstos.models.project_management.enums import CommitSide, RemoteMode, Tone
from cstos.models.project_management.remote_urls import (
    PUSH_PLATFORMS,
    RepoIdentity,
    parse_repo_identity,
    platform_push_url,
)
from cstos.models.project_management.settings import GitSettings
from cstos.service.project_management.pull_service import (
    remote_name_issue,
    remote_url_issue,
)
from cstos.view.project_management.pull import _compare_rows, _pull_hint
from cstos.viewmodel.project_management.pull_vm import (
    PullState,
    PullViewModel,
    RemoteDraft,
)


def project(project_id: int = 1, *, behind: int = 0, has_remote: bool = True) -> Project:
    now = datetime.now()
    return Project(
        id=project_id,
        name=f"demo-{project_id}",
        local_path=f"/tmp/demo-{project_id}",
        created_at=now,
        updated_at=now,
        has_remote=has_remote,
        branch="main",
        behind=behind,
    )


def commit(tag: str, *, minute: int = 0) -> Commit:
    """提交时间逐条递增：对照表按时间排序，同一条提交才有确定的先后关系。"""
    return Commit(
        commit_hash=tag * 8,
        message=f"提交 {tag}",
        committed_at=datetime(2026, 12, 1, 10, minute),
    )


def comparison(**overrides: object) -> RemoteComparison:
    base: dict[str, object] = {
        "branch": "main",
        "remote": "origin",
        "remote_ref": "origin/main",
        "remote_exists": True,
        "ahead": 1,
        "behind": 2,
        "local_commits": (commit("b", minute=2), commit("a")),
        "remote_commits": (commit("c", minute=4), commit("b", minute=2)),
        "local_only": frozenset({"a" * 8}),
        "remote_only": frozenset({"c" * 8}),
    }
    base.update(overrides)
    return RemoteComparison(**base)  # type: ignore[arg-type]


# --------------------------------------------------------------------------- git 解析
def test_parse_remote_v_merges_fetch_and_push_lines() -> None:
    remotes = _parse_remote_v(
        "origin\thttps://example.com/a.git (fetch)\n"
        "origin\thttps://example.com/a.git (push)\n"
        "mirror\thttps://example.com/b.git (fetch)\n"
        "mirror\tgit@example.com:b.git (push)\n"
    )

    assert [remote.name for remote in remotes] == ["origin", "mirror"]
    assert remotes[0].pushes_elsewhere is False
    assert remotes[1].push_url == "git@example.com:b.git"
    assert remotes[1].pushes_elsewhere is True


def test_parse_remote_v_keeps_urls_with_spaces() -> None:
    """本地路径形式的远程地址带空格，不能按空白切分。"""
    remotes = _parse_remote_v("local\tD:/My Repos/a (fetch)\nlocal\tD:/My Repos/a (push)\n")

    assert remotes == [Remote(name="local", url="D:/My Repos/a")]


def test_parse_remote_v_keeps_every_push_url_in_order() -> None:
    """``git remote -v`` 的多条 push 行必须全部保留，不能后来者覆盖前者。"""
    remotes = _parse_remote_v(
        "origin\thttps://example.com/a.git (fetch)\n"
        "origin\thttps://push1.example.com/a.git (push)\n"
        "origin\thttps://push2.example.com/a.git (push)\n"
        "backup\tgit@example.com:b.git (fetch)\n"
        "backup\tgit@example.com:b.git (push)\n"
    )

    origin, backup = remotes
    assert origin.all_fetch_urls == ("https://example.com/a.git",)
    assert origin.all_push_urls == (
        "https://push1.example.com/a.git",
        "https://push2.example.com/a.git",
    )
    assert origin.push_url == "https://push1.example.com/a.git"
    assert origin.has_custom_push is True
    assert origin.pushes_elsewhere is True

    # fetch 与 push 同址的常规远程：两个列表都回退到抓取地址，对象仍是默认形态
    assert backup == Remote(name="backup", url="git@example.com:b.git")
    assert backup.all_fetch_urls == ("git@example.com:b.git",)
    assert backup.all_push_urls == ("git@example.com:b.git",)
    assert backup.has_custom_push is False
    assert backup.pushes_elsewhere is False


def test_parse_remote_v_keeps_extra_fetch_lines() -> None:
    """异常的配置里可能会有多条 fetch 行，同样一条不丢。"""
    remotes = _parse_remote_v(
        "origin\thttps://a.example.com/x.git (fetch)\n"
        "origin\thttps://b.example.com/x.git (fetch)\n"
        "origin\thttps://push.example.com/x.git (push)\n"
    )

    origin = remotes[0]
    assert origin.url == "https://a.example.com/x.git"
    assert origin.all_fetch_urls == (
        "https://a.example.com/x.git",
        "https://b.example.com/x.git",
    )
    assert origin.all_push_urls == ("https://push.example.com/x.git",)


def test_parse_counts_reads_left_right() -> None:
    assert _parse_counts("3\t7") == (3, 7)
    assert _parse_counts("") == (0, 0)
    assert _parse_counts("不是数字") == (0, 0)


def result(*, ok: bool, stdout: str = "", stderr: str = "") -> CommandResult:
    return CommandResult(
        argv=("git", "pull"),
        cwd=None,
        returncode=0 if ok else 1,
        stdout=stdout,
        stderr=stderr,
        seconds=0.1,
    )


def test_pull_summary_translates_git_output() -> None:
    ok, detail = _pull_summary(
        result(ok=True, stdout="Already up to date."), ref="origin/main", branch="main"
    )
    assert ok is True and "已是最新" in detail

    ok, detail = _pull_summary(
        result(ok=True, stdout="Updating a..b\nFast-forward"), ref="origin/main", branch="main"
    )
    assert ok is True and "快进" in detail

    ok, detail = _pull_summary(
        result(ok=False, stderr="error: Your local changes would be overwritten"),
        ref="origin/main",
        branch="main",
    )
    assert ok is False and "未提交" in detail

    ok, detail = _pull_summary(
        result(ok=False, stdout="CONFLICT (content): Merge conflict in main.py"),
        ref="origin/main",
        branch="main",
    )
    assert ok is False and "冲突" in detail

    ok, detail = _pull_summary(
        result(ok=False, stderr="fatal: couldn't find remote ref main"),
        ref="origin/main",
        branch="main",
    )
    assert ok is False and "不存在" in detail


# --------------------------------------------------------------------------- 校验
def test_remote_name_and_url_rules() -> None:
    assert remote_name_issue("origin") is None
    assert remote_name_issue("up-stream_2") is None
    assert remote_name_issue("") is not None
    assert remote_name_issue("bad name") is not None
    assert remote_name_issue("-flag") is not None

    assert remote_url_issue("https://example.com/a.git") is None
    assert remote_url_issue("D:/Repos/a") is None
    assert remote_url_issue("") is not None
    assert remote_url_issue("https://example.com/a b.git") is not None


# --------------------------------------------------------------------------- 派生读数
def test_comparison_sides_and_flags() -> None:
    item = comparison()

    assert item.side_of("a" * 8) is CommitSide.LOCAL
    assert item.side_of("c" * 8) is CommitSide.REMOTE
    assert item.side_of("b" * 8) is CommitSide.BOTH
    assert item.diverged is True
    assert item.can_fast_forward is False
    assert item.in_sync is False
    assert comparison(ahead=0, behind=3).can_fast_forward is True
    assert comparison(ahead=0, behind=0, local_only=frozenset()).in_sync is True


def test_compare_rows_aligns_shared_commits_on_the_same_row() -> None:
    """同一条提交必须落在左右两栏的同一行；差异提交占半行，对面留空。"""
    pairs = [
        (row.left.commit_hash if row.left else None, row.right.commit_hash if row.right else None)
        for row in _compare_rows(comparison())
    ]

    assert pairs == [(None, "c" * 8), ("b" * 8, "b" * 8), ("a" * 8, None)]


def test_compare_rows_without_remote_lists_local_only() -> None:
    rows = _compare_rows(comparison(remote_exists=False, remote_commits=()))

    assert [row.right for row in rows] == [None, None]
    assert [row.left.commit_hash for row in rows if row.left] == ["b" * 8, "a" * 8]


# --------------------------------------------------------------------------- 视图模型
class FakePullService:
    """足够让"探测 → 拉取 → 增删改远程"走完的假服务。"""

    def __init__(self) -> None:
        self.remotes = (Remote(name="origin", url="https://github.com/icstos/cs-skills.git"),)
        self.pulled: list[tuple[str, str]] = []
        self.added: list[tuple[str, str, tuple[str, ...]]] = []
        self.appended: list[tuple[str, tuple[str, ...]]] = []
        self.updated: list[tuple[str, str, str, tuple[str, ...] | None]] = []

    async def inspect(self, project_id: int, *, remote: str = "") -> PullSnapshot:
        return PullSnapshot(
            status=GitStatus(branch="main", upstream="origin/main", behind=2),
            remotes=self.remotes,
            remote="origin",
            comparison=comparison(),
        )

    async def pull(self, project_id: int, *, remote: str, branch: str) -> PullOutcome:
        self.pulled.append((remote, branch))
        return PullOutcome(ok=True, detail="已从 origin/main 快进拉取到 main")

    async def add_remote(
        self,
        project_id: int,
        *,
        name: str,
        url: str,
        push_urls: tuple[str, ...] = (),
    ) -> None:
        self.added.append((name, url, push_urls))

    async def add_push_urls(
        self,
        project_id: int,
        *,
        name: str,
        push_urls: tuple[str, ...],
    ) -> None:
        self.appended.append((name, push_urls))

    async def update_remote(
        self,
        project_id: int,
        *,
        original: str,
        name: str,
        url: str,
        push_urls: tuple[str, ...] | None = None,
    ) -> None:
        self.updated.append((original, name, url, push_urls))


async def _count(bucket: list[int]) -> None:
    bucket.append(1)


def test_vm_probes_and_pulls() -> None:
    service = FakePullService()
    changes: list[int] = []
    vm = PullViewModel(service, on_changed=lambda: _count(changes))  # type: ignore[arg-type]
    vm.sync(projects=(project(),))

    assert vm.state.selected_id == 1
    asyncio.run(vm.load())
    assert vm.state.can_pull is True
    assert vm.state.remote_name == "origin"
    assert vm.state.remote_ref == "origin/main"
    assert vm.state.behind == 2

    asyncio.run(vm.pull())
    assert service.pulled == [("origin", "main")]
    assert vm.state.result is not None and vm.state.result.tone is Tone.SUCCESS
    assert changes == [1]  # 拉取成功后通知外壳重读台账


def test_vm_prefers_the_project_that_has_remote_updates() -> None:
    vm = PullViewModel(FakePullService())
    vm.sync(projects=(project(1), project(2, behind=3)))

    assert vm.state.selected_id == 2


def test_vm_behind_of_uses_live_value_only_for_selection() -> None:
    vm = PullViewModel(FakePullService())
    vm.sync(projects=(project(1), project(2, behind=5)))
    asyncio.run(vm.load())

    assert vm.state.behind_of(project(2, behind=5)) == 2  # 选中且已探测 → 实时值
    assert vm.state.behind_of(project(1, behind=7)) == 7  # 未探测 → 台账缓存


def test_vm_selecting_remote_clears_stale_comparison() -> None:
    vm = PullViewModel(FakePullService())
    vm.sync(projects=(project(),))
    asyncio.run(vm.load())

    vm.select_remote("mirror")

    assert vm.state.selected_remote == "mirror"
    assert vm.state.comparison is None
    assert vm.state.can_pull is False


def test_vm_adds_remote_through_draft() -> None:
    service = FakePullService()
    vm = PullViewModel(service)
    vm.sync(projects=(project(),))

    vm.start_add()
    draft = vm.state.draft
    assert draft is not None and draft.can_save is False
    vm.change_remote_name("origin")
    vm.change_remote_url("https://example.com/a.git")
    draft = vm.state.draft
    assert draft is not None and draft.can_save is True
    asyncio.run(vm.save_remote())

    assert service.added == [("origin", "https://example.com/a.git", ())]
    assert vm.state.draft is None


# --------------------------------------------------------------------------- 远程配置：常规 vs 仅push
def test_remote_mode_parse_accepts_label_and_value() -> None:
    assert RemoteMode.parse(RemoteMode.PUSH_ONLY.label) is RemoteMode.PUSH_ONLY
    assert RemoteMode.parse(RemoteMode.PUSH_ONLY.value) is RemoteMode.PUSH_ONLY
    assert RemoteMode.parse(RemoteMode.REGULAR.label) is RemoteMode.REGULAR
    assert RemoteMode.parse(None) is RemoteMode.REGULAR
    assert RemoteMode.PUSH_ONLY.label == "仅push"


def test_parse_repo_identity_reads_account_and_repo_from_fetch_urls() -> None:
    expected = RepoIdentity(account="icstos", repo="cs-skills.git")
    assert parse_repo_identity("https://github.com/icstos/cs-skills.git") == expected
    assert parse_repo_identity("git@github.com:icstos/cs-skills.git") == expected
    assert parse_repo_identity("ssh://git@github.com:22/icstos/cs-skills.git") == expected
    assert parse_repo_identity("https://gitee.com/icstos/cs-skills.git/") == expected
    # 凭据、查询串会被去掉；仓库后缀原样保留（没有 .git 也不擅自补）
    assert parse_repo_identity("https://token@github.com/icstos/cs-skills?tab=readme") == RepoIdentity(
        account="icstos", repo="cs-skills"
    )
    # 本地路径、file://、缺少帐号或仓库的地址无法解析
    assert parse_repo_identity("D:/My Repos/cs-skills") is None
    assert parse_repo_identity("/home/shawn/repo") is None
    assert parse_repo_identity("file:///D:/Repos/a") is None
    assert parse_repo_identity("https://github.com/cs-skills.git") is None
    assert parse_repo_identity("") is None


def test_platform_push_url_fills_platform_into_template() -> None:
    identity = parse_repo_identity("https://github.com/icstos/cs-skills.git")
    assert identity is not None
    assert PUSH_PLATFORMS == ("gitee.com", "gitcode.com", "github.com")
    assert platform_push_url("gitee.com", identity) == "git@gitee.com:icstos/cs-skills.git"
    assert platform_push_url("gitcode.com", identity) == "git@gitcode.com:icstos/cs-skills.git"
    assert platform_push_url("github.com", identity) == "git@github.com:icstos/cs-skills.git"


def test_push_only_draft_generates_push_urls_from_platforms() -> None:
    """新增「仅push」只选已有远程与平台，推送地址由拉取地址的帐号 / 仓库自动生成。"""
    existing = Remote(name="origin", url="https://github.com/icstos/cs-skills.git")
    draft = RemoteDraft(mode=RemoteMode.PUSH_ONLY, name="origin", current=existing)
    assert draft.appends_push is True
    assert draft.needs_fetch_url is False  # 不显示也不校验抓取地址
    assert draft.identity == RepoIdentity(account="icstos", repo="cs-skills.git")
    assert draft.platforms_issue is not None  # 还没勾选平台
    assert draft.can_save is False
    assert draft.command_preview == (
        "git remote set-url --add --push origin <推送地址>",
    )

    draft = draft.with_fields(platforms=("gitee.com", "github.com"))
    assert draft.push_urls == (
        "git@gitee.com:icstos/cs-skills.git",
        "git@github.com:icstos/cs-skills.git",
    )
    assert draft.can_save is True
    assert draft.command_preview == (
        "git remote set-url --add --push origin git@gitee.com:icstos/cs-skills.git",
        "git remote set-url --add --push origin git@github.com:icstos/cs-skills.git",
    )
    # 不支持的平台被挡下
    assert draft.with_fields(platforms=("bitbucket.org",)).platforms_issue is not None
    # 拉取地址是本地路径 / 非标准形式时解析不出帐号与仓库，不能保存
    local = Remote(name="origin", url="D:/My Repos/cs-skills")
    bad = draft.with_fields(current=local, platforms=("github.com",))
    assert bad.identity is None
    assert bad.platforms_issue is not None
    assert bad.push_urls == ()
    assert bad.can_save is False
    assert RemoteDraft(mode=RemoteMode.PUSH_ONLY).name_issue is not None


def test_regular_add_rejects_existing_name_while_push_only_accepts_it() -> None:
    vm = PullViewModel(FakePullService())
    vm.sync(projects=(project(),))
    asyncio.run(vm.load())

    vm.start_add()
    vm.change_remote_name("origin")
    draft = vm.state.draft
    assert draft is not None and draft.can_save is False
    assert draft.name_issue is not None and "仅push" in draft.name_issue

    vm.change_remote_mode(RemoteMode.PUSH_ONLY)
    draft = vm.state.draft
    assert draft is not None and draft.appends_push is True
    assert draft.needs_fetch_url is False
    assert draft.name == "origin" and draft.current is not None
    assert draft.can_save is False  # 还缺推送平台
    vm.toggle_remote_platform("github.com")
    draft = vm.state.draft
    assert draft is not None and draft.can_save is True
    assert draft.command_preview == (
        "git remote set-url --add --push origin git@github.com:icstos/cs-skills.git",
    )

    # 切回常规：下拉选中的已有远程名自动清空，方便重新输入一个不冲突的新名字
    vm.change_remote_mode(RemoteMode.REGULAR)
    draft = vm.state.draft
    assert draft is not None and draft.name == "" and draft.current is None


def test_vm_push_only_multi_platform_generates_and_appends_addresses() -> None:
    service = FakePullService()
    service.remotes = (
        Remote(name="backup", url="https://gitee.com/icstos/other.git"),
        Remote(name="origin", url="https://github.com/icstos/cs-skills.git"),
    )
    vm = PullViewModel(service)
    vm.sync(projects=(project(),))
    asyncio.run(vm.load())

    vm.start_add(RemoteMode.PUSH_ONLY)
    draft = vm.state.draft
    assert draft is not None and draft.name == "origin" and draft.current is not None
    assert draft.needs_fetch_url is False  # 不显示抓取地址输入框
    assert draft.can_save is False  # 还没勾选平台

    # 点击顺序不同，生成顺序仍按平台固定顺序（gitee → gitcode → github）
    vm.toggle_remote_platform("github.com")
    vm.toggle_remote_platform("gitee.com")
    draft = vm.state.draft
    assert draft is not None and draft.platforms == ("gitee.com", "github.com")
    assert draft.push_urls == (
        "git@gitee.com:icstos/cs-skills.git",
        "git@github.com:icstos/cs-skills.git",
    )
    assert draft.can_save is True

    vm.change_remote_name("backup")  # 下拉框改选另一个已有远程，地址跟着它重新生成
    draft = vm.state.draft
    assert draft is not None and draft.push_urls == (
        "git@gitee.com:icstos/other.git",
        "git@github.com:icstos/other.git",
    )
    vm.toggle_remote_platform("gitee.com")  # 取消勾选 gitee，只留 github
    asyncio.run(vm.save_remote())

    assert service.appended == [("backup", ("git@github.com:icstos/other.git",))]
    assert service.added == []
    assert vm.state.draft is None


def test_vm_push_only_add_without_existing_remote_cannot_save() -> None:
    service = FakePullService()
    service.remotes = ()
    vm = PullViewModel(service)
    vm.sync(projects=(project(),))

    vm.start_add(RemoteMode.PUSH_ONLY)
    draft = vm.state.draft
    assert draft is not None
    assert draft.name == "" and draft.current is None
    assert draft.can_save is False
    vm.toggle_remote_platform("github.com")
    assert vm.state.draft is not None and vm.state.draft.can_save is False
    assert vm.state.draft.push_urls == ()


def test_vm_edit_remote_syncs_and_clears_push_urls() -> None:
    service = FakePullService()
    remote = Remote(
        name="origin",
        url="https://example.com/a.git",
        push_urls=("https://p1.example.com/a.git", "https://p2.example.com/a.git"),
    )
    vm = PullViewModel(service)
    vm.sync(projects=(project(),))

    vm.start_edit(remote)
    draft = vm.state.draft
    assert draft is not None and draft.mode is RemoteMode.PUSH_ONLY
    assert draft.push_text == "https://p1.example.com/a.git\nhttps://p2.example.com/a.git"
    assert draft.can_save is True
    assert draft.command_preview == ()  # 什么都没改：保存不会动任何配置

    vm.change_remote_push_text("https://p1.example.com/a.git\n")
    asyncio.run(vm.save_remote())
    assert service.updated[-1] == (
        "origin",
        "origin",
        "https://example.com/a.git",
        ("https://p1.example.com/a.git",),
    )

    vm.start_edit(remote)
    vm.change_remote_mode(RemoteMode.REGULAR)
    draft = vm.state.draft
    assert draft is not None
    assert draft.command_preview == ("git config --unset-all remote.origin.pushurl",)
    asyncio.run(vm.save_remote())
    assert service.updated[-1] == ("origin", "origin", "https://example.com/a.git", ())


# --------------------------------------------------------------------------- GitCli 命令
class RecordingRunner:
    """记录 git 子命令并按需返回 ``remote.<name>.pushurl`` 的假命令执行器。"""

    def __init__(self, *, pushurls: tuple[str, ...] = ()) -> None:
        self.calls: list[tuple[str, ...]] = []
        self.pushurls = pushurls

    async def run(
        self,
        argv: object,
        *,
        cwd: str | None = None,
        timeout: float | None = None,
        env: object = None,
        on_line: object = None,
    ) -> CommandResult:
        args = tuple(str(arg) for arg in argv)  # type: ignore[union-attr]
        self.calls.append(args)
        stdout = ""
        returncode = 0
        if args[1:4] == ("config", "--local", "--get-all"):
            stdout = "\n".join(self.pushurls)
            returncode = 0 if self.pushurls else 1
        return CommandResult(
            argv=args,
            cwd=cwd,
            returncode=returncode,
            stdout=stdout,
            stderr="",
            seconds=0.0,
        )


def _git(runner: RecordingRunner) -> GitCli:
    return GitCli(runner, GitSettings(executable="git"))  # type: ignore[arg-type]


def test_git_cli_remote_add_push_only_uses_set_url_add_push() -> None:
    runner = RecordingRunner()
    asyncio.run(
        _git(runner).remote_add(
            "/repo",
            name="fork",
            url="https://fetch.example.com/a.git",
            push_urls=("https://p1.example.com/a.git", "https://p2.example.com/a.git"),
        )
    )

    assert runner.calls == [
        ("git", "remote", "add", "fork", "https://fetch.example.com/a.git"),
        ("git", "remote", "set-url", "--add", "--push", "fork", "https://p1.example.com/a.git"),
        ("git", "remote", "set-url", "--add", "--push", "fork", "https://p2.example.com/a.git"),
    ]


def test_git_cli_remote_update_syncs_push_urls_in_order() -> None:
    runner = RecordingRunner(pushurls=("https://old1.example.com/a.git",))
    asyncio.run(
        _git(runner).remote_update(
            "/repo",
            original="origin",
            name="upstream",
            url="https://new.example.com/a.git",
            push_urls=("https://p1.example.com/a.git", "https://p2.example.com/a.git"),
        )
    )

    assert runner.calls == [
        ("git", "remote", "rename", "origin", "upstream"),
        ("git", "remote", "set-url", "upstream", "https://new.example.com/a.git"),
        ("git", "config", "--local", "--get-all", "remote.upstream.pushurl"),
        ("git", "config", "--local", "--unset-all", "remote.upstream.pushurl"),
        ("git", "remote", "set-url", "--add", "--push", "upstream", "https://p1.example.com/a.git"),
        ("git", "remote", "set-url", "--add", "--push", "upstream", "https://p2.example.com/a.git"),
    ]


def test_git_cli_remote_update_skips_untouched_or_cleared_push_urls() -> None:
    unchanged = RecordingRunner(pushurls=("https://p1.example.com/a.git",))
    asyncio.run(
        _git(unchanged).remote_update(
            "/repo",
            original="origin",
            name="origin",
            url="https://a.example.com/a.git",
            push_urls=("https://p1.example.com/a.git",),
        )
    )
    assert unchanged.calls == [
        ("git", "remote", "set-url", "origin", "https://a.example.com/a.git"),
        ("git", "config", "--local", "--get-all", "remote.origin.pushurl"),
    ]

    cleared = RecordingRunner(pushurls=("https://p1.example.com/a.git",))
    asyncio.run(
        _git(cleared).remote_update(
            "/repo",
            original="origin",
            name="origin",
            url="https://a.example.com/a.git",
            push_urls=(),
        )
    )
    assert cleared.calls[-1] == (
        "git",
        "config",
        "--local",
        "--unset-all",
        "remote.origin.pushurl",
    )


# --------------------------------------------------------------------------- 底部提示
def test_pull_hint_explains_every_brake() -> None:
    """每一种"不能拉 / 拉了会怎样"都要有具体说法，而不是只灭掉按钮。"""
    remotes = (Remote(name="origin", url="https://example.com/a.git"),)

    hint, tone = _pull_hint(PullState())
    assert tone is Tone.WARNING and "还没有配置远程仓库" in hint

    hint, tone = _pull_hint(PullState(remotes=remotes, comparison=comparison(ahead=0, behind=2)))
    assert tone is Tone.INFO and "2 条新提交" in hint

    hint, tone = _pull_hint(PullState(remotes=remotes, comparison=comparison(ahead=2, behind=3)))
    assert tone is Tone.WARNING and "合并提交" in hint

    hint, tone = _pull_hint(
        PullState(
            status=GitStatus(changes=(Change("M ", "main.py"),)),
            remotes=remotes,
            comparison=comparison(ahead=0, behind=1),
        )
    )
    assert tone is Tone.WARNING and "未提交" in hint

    hint, tone = _pull_hint(
        PullState(
            remotes=remotes,
            comparison=comparison(ahead=0, behind=0, local_only=frozenset()),
        )
    )
    assert tone is Tone.SUCCESS and "已经一致" in hint

    # 已经一致时，工作区脏不脏都不影响结论：别让"未提交改动"抢了"无需拉取"的话
    hint, tone = _pull_hint(
        PullState(
            status=GitStatus(changes=(Change("M ", "main.py"),)),
            remotes=remotes,
            comparison=comparison(ahead=0, behind=0, local_only=frozenset()),
        )
    )
    assert tone is Tone.SUCCESS and "已经一致" in hint

    hint, tone = _pull_hint(
        PullState(remotes=remotes, comparison=comparison(remote_exists=False, ahead=0, behind=0))
    )
    assert tone is Tone.WARNING and "没有 main 分支" in hint


def test_pull_hint_keeps_the_last_result_visible() -> None:
    """浮层只活 3 秒：拉取结论必须留在底部那一行，失败原因更得留住。"""
    from cstos.viewmodel.project_management.pull_vm import PullResult

    hint, tone = _pull_hint(
        PullState(
            remotes=(Remote(name="origin", url="u"),),
            result=PullResult("拉取失败：冲突", Tone.DANGER),
        )
    )

    assert hint == "拉取失败：冲突"
    assert tone is Tone.DANGER
