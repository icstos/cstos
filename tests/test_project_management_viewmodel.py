"""项目管理视图模型与宿主响应机制、异步收尾的契约。

视图模型继承宿主 :class:`~cstos.models.reactive.Observable`：状态变化触发无参
通知，视图经 ``use_view_model`` 订阅后重渲染；一次性提示通过 ``announce`` 发布。
"""

from __future__ import annotations

import asyncio
from datetime import datetime

from cstos.models.project_management.dtos import (
    Change,
    CommitOutcome,
    GitStatus,
    Project,
)
from cstos.models.project_management.enums import Tone
from cstos.viewmodel.project_management.base import ViewModel
from cstos.viewmodel.project_management.commit_vm import CommitState, CommitViewModel


def test_update_notifies_host_observable_subscribers() -> None:
    vm = ViewModel(CommitState())
    seen: list[int] = []
    unsubscribe = vm.subscribe(lambda: seen.append(1))

    vm.update(message="提交说明")

    assert vm.state.message == "提交说明"
    assert seen == [1]
    unsubscribe()
    vm.update(message="第二次")
    assert seen == [1]


def test_announce_sets_notice_and_claims_once() -> None:
    vm = ViewModel(CommitState())
    seen: list[object] = []
    vm.subscribe(lambda: seen.append(vm.notice))

    vm.announce("提交完成", Tone.INFO)

    assert vm.notify is not None  # 继承宿主 Observable 的无参通知
    assert vm.notice is not None
    assert vm.notice.message == "提交完成"
    assert vm.notice.tone is Tone.INFO
    assert seen[-1] is vm.notice
    first = vm.claim_notice()
    assert first is vm.notice
    assert vm.claim_notice() is None


def test_subscriber_error_propagates() -> None:
    vm = ViewModel(CommitState())

    def broken() -> None:
        raise RuntimeError("订阅者自己坏了")

    vm.subscribe(broken)

    try:
        vm.update(message="x")
    except RuntimeError as exc:
        assert "订阅者自己坏了" in str(exc)
    else:
        raise AssertionError("订阅者异常应继续向外传播")


class FakeCommitService:
    """足够让 ``submit()`` 走完的提交服务。"""

    async def preview(self, project_id: int) -> GitStatus:
        return GitStatus(changes=(Change("M ", "main.py"),), has_local_changes=True)

    async def commit(
        self, project_id: int, message: str, *, push: bool = True
    ) -> CommitOutcome:
        return CommitOutcome(committed=True, pushed=False, detail="提交成功")


def test_submit_updates_state_and_notifies() -> None:
    now = datetime.now()
    project = Project(
        id=1, name="demo", local_path="/tmp/demo", created_at=now, updated_at=now
    )
    vm = CommitViewModel(FakeCommitService())  # type: ignore[arg-type]
    vm.sync(projects=(project,))
    vm.set_message("提交说明")
    notifications: list[int] = []
    vm.subscribe(lambda: notifications.append(1))

    asyncio.run(vm.submit())

    assert notifications
    assert vm.state.committing is False
    assert vm.state.result is not None
    assert vm.state.result.detail == "提交成功"


def test_update_survives_destroyed_session_subscriber() -> None:
    """后台任务收尾时界面会话可能已回收：失效订阅者不能打断状态更新。"""
    vm = ViewModel(CommitState())

    def stale() -> None:
        raise RuntimeError("An attempt to fetch destroyed session.")

    vm.subscribe(stale)

    vm.update(message="提交说明")
    vm.announce("提交完成")

    assert vm.state.message == "提交说明"
    assert vm.notice is not None
