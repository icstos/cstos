"""后台任务领域规则、持久化、异步调度与视图模型事件回归。"""

from __future__ import annotations

import asyncio
import logging
import sys
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from cstos.infra.database import SqliteDatabase
from cstos.infra.schedule import (
    ApschedulerGateway,
    SqliteBackgroundRepository,
    SqliteScheduleRepository,
)
from cstos.models.schedule.background import (
    BackgroundEvent,
    BackgroundEventKind,
    BackgroundJobDraft,
    BackgroundRun,
    JobScheduleSpec,
    build_script_command,
    default_run_at,
    next_occurrence,
    split_script_args,
)
from cstos.models.schedule.enums import (
    IntervalUnit,
    JobKind,
    JobScheduleKind,
    RunStatus,
    Section,
)
from cstos.models.schedule.errors import InvalidJobError
from cstos.service.schedule import BackgroundServiceImpl, ScheduleServiceImpl
from cstos.service.schedule.background_service import clean_draft
from cstos.viewmodel.schedule import ScheduleViewModelImpl


def _database(tmp_path: Path, name: str) -> SqliteDatabase:
    """在临时路径上创建宿主数据库门面。"""
    return SqliteDatabase(f"sqlite:///{(tmp_path / name).as_posix()}")


async def _wait_for(predicate: Callable[[], bool], timeout: float = 4.0) -> bool:
    """轮询等待条件成立（避免把测试绑死在固定 sleep 时长上）。"""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        if predicate():
            return True
        await asyncio.sleep(0.05)
    return predicate()


def test_pure_schedule_rules_and_draft_cleanup() -> None:
    """调度规则、脚本命令与草稿校验。"""
    now = datetime(2026, 12, 18, 12, 0, 0)
    spec = JobScheduleSpec(
        kind=JobScheduleKind.INTERVAL,
        interval_value=5,
        interval_unit=IntervalUnit.MINUTES,
    )
    assert spec.interval_seconds == 300
    assert next_occurrence(spec, now) == now + timedelta(minutes=5)
    daily = JobScheduleSpec(
        kind=JobScheduleKind.DAILY, daily_time=datetime(2026, 12, 18, 9, 30).time()
    )
    assert next_occurrence(daily, now) == datetime(2026, 12, 19, 9, 30)
    once = JobScheduleSpec(kind=JobScheduleKind.ONCE, run_at=now + timedelta(minutes=5))
    assert next_occurrence(once, now) == now + timedelta(minutes=5)
    assert default_run_at(now) == now + timedelta(minutes=5)
    assert split_script_args('--name "hello world" --v 2') == [
        "--name",
        "hello world",
        "--v",
        "2",
    ]
    py_cmd = build_script_command("demo.py", "--x 1")
    assert py_cmd[:2] == [sys.executable, "demo.py"]
    assert py_cmd[2:] == ["--x", "1"]

    invalid = [
        BackgroundJobDraft(name=" ", message="m"),
        BackgroundJobDraft(name="n", message="  "),
        BackgroundJobDraft(name="n", kind=JobKind.SCRIPT.value),
        BackgroundJobDraft(name="n", message="m", interval_value=0),
        BackgroundJobDraft(
            name="n",
            message="m",
            schedule_kind=JobScheduleKind.ONCE.value,
            run_at=now - timedelta(seconds=1),
        ),
        BackgroundJobDraft(
            name="n",
            kind=JobKind.REFRESH.value,
            schedule_kind=JobScheduleKind.DAILY.value,
            daily_time=now.time(),
        ),
    ]
    for draft in invalid:
        with pytest.raises(InvalidJobError):
            clean_draft(draft, now=now)

    cleaned = clean_draft(
        BackgroundJobDraft(
            name=" 喝水提醒 ",
            message="  起来喝口水  ",
            schedule_kind=JobScheduleKind.INTERVAL.value,
            interval_value=15,
            interval_unit=IntervalUnit.SECONDS.value,
        ),
        now=now,
    )
    assert (cleaned.name, cleaned.message, cleaned.interval_unit) == (
        "喝水提醒",
        "起来喝口水",
        "seconds",
    )


def test_background_repository_on_shared_database(tmp_path: Path) -> None:
    """持久化：表建在宿主数据库里，增删改查与运行记录级联删除。"""
    database = _database(tmp_path, "background.db")
    repo = SqliteBackgroundRepository(database)
    repo.initialize()
    job = repo.create_job(
        BackgroundJobDraft(
            name="持久化任务",
            message="hello",
            schedule_kind=JobScheduleKind.INTERVAL.value,
            interval_value=30,
            interval_unit=IntervalUnit.SECONDS.value,
        )
    )
    assert isinstance(job.id, int)
    assert [item.name for item in repo.list_jobs()] == ["持久化任务"]
    updated = repo.update_job(
        job.id or 0, {"paused": True, "last_message": "最近一次"}
    )
    assert updated is not None
    assert (updated.paused, updated.last_message) == (True, "最近一次")

    stamp = datetime.now().astimezone()
    repo.create_run(
        BackgroundRun(
            job_id=job.id or 0,
            job_name=job.name,
            status=RunStatus.SUCCESS.value,
            message="完成",
            started_at=stamp,
            finished_at=stamp,
        )
    )
    assert repo.list_runs(job.id or 0)[0].message == "完成"
    assert len(repo.list_runs()) == 1
    assert repo.delete_job(job.id or 0) is True
    assert repo.list_runs() == []
    assert repo.delete_job(999) is False


def test_background_service_scheduling_execution_and_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """调度与执行：间隔通知、脚本成功/失败、周期刷新、暂停恢复与关闭清理。"""
    monkeypatch.setattr(logging.getLogger("cstos.service.schedule.background_service"), "level", logging.CRITICAL)
    database = _database(tmp_path, "scheduler.db")

    async def scenario() -> None:
        repo = SqliteBackgroundRepository(database)
        gateway = ApschedulerGateway()
        service = BackgroundServiceImpl(repo, gateway)
        events: list[BackgroundEvent] = []
        service.bind_listener(events.append)
        refreshed: list[int] = []
        service.set_refresh_action(
            lambda: (refreshed.append(1), "已刷新 3 条任务")[1]
        )
        service.initialize()
        service.start(asyncio.get_running_loop())
        assert service.ready is True

        notify_job = service.add_job(
            BackgroundJobDraft(
                name="间隔提醒",
                kind=JobKind.NOTIFY.value,
                schedule_kind=JobScheduleKind.INTERVAL.value,
                interval_value=1,
                interval_unit=IntervalUnit.SECONDS.value,
                message="该喝水啦",
            )
        )
        assert service.next_run(notify_job.id or 0) is not None
        assert await _wait_for(lambda: len(service.list_runs(notify_job.id or 0)) >= 1)
        run = service.list_runs(notify_job.id or 0)[0]
        assert (run.status, run.message) == (RunStatus.SUCCESS.value, "该喝水啦")
        kinds = [event.kind for event in events]
        assert BackgroundEventKind.STARTED in kinds
        assert BackgroundEventKind.PROGRESS in kinds
        assert BackgroundEventKind.SUCCEEDED in kinds

        good_script = tmp_path / "hello.py"
        good_script.write_text(
            "import sys\nprint('hello', sys.argv[1] if len(sys.argv) > 1 else '', flush=True)\n",
            encoding="utf-8",
        )
        script_job = service.add_job(
            BackgroundJobDraft(
                name="健康检查脚本",
                kind=JobKind.SCRIPT.value,
                schedule_kind=JobScheduleKind.DAILY.value,
                daily_time=datetime.now().time().replace(microsecond=0),
                script_path=str(good_script),
                script_args="world",
            )
        )
        assert service.run_now(script_job.id or 0) is True
        assert await _wait_for(
            lambda: len(service.list_runs(script_job.id or 0)) >= 1, 5.0
        )
        script_run = service.list_runs(script_job.id or 0)[0]
        assert script_run.status == RunStatus.SUCCESS.value
        assert "hello world" in script_run.message
        assert "hello world" in script_run.output

        bad_script = tmp_path / "fail.py"
        bad_script.write_text(
            "import sys\nprint('boom line')\nsys.exit(2)\n", encoding="utf-8"
        )
        bad_job = service.add_job(
            BackgroundJobDraft(
                name="会失败的脚本",
                kind=JobKind.SCRIPT.value,
                schedule_kind=JobScheduleKind.INTERVAL.value,
                interval_value=1,
                interval_unit=IntervalUnit.HOURS.value,
                script_path=str(bad_script),
            )
        )
        service.run_now(bad_job.id or 0)
        assert await _wait_for(
            lambda: len(service.list_runs(bad_job.id or 0)) >= 1, 5.0
        )
        bad_run = service.list_runs(bad_job.id or 0)[0]
        assert bad_run.status == RunStatus.FAILED.value
        assert "2" in bad_run.message
        assert "boom line" in bad_run.output

        refresh_job = service.add_job(
            BackgroundJobDraft(
                name="周期刷新",
                kind=JobKind.REFRESH.value,
                schedule_kind=JobScheduleKind.INTERVAL.value,
                interval_value=1,
                interval_unit=IntervalUnit.SECONDS.value,
            )
        )
        assert await _wait_for(
            lambda: len(service.list_runs(refresh_job.id or 0)) >= 1, 5.0
        )
        assert refreshed
        assert service.list_runs(refresh_job.id or 0)[0].message == "已刷新 3 条任务"

        paused = service.pause_job(notify_job.id or 0)
        assert paused is not None and paused.paused is True
        assert service.next_run(notify_job.id or 0) is None
        resumed = service.resume_job(notify_job.id or 0)
        assert resumed is not None and resumed.paused is False
        assert service.next_run(notify_job.id or 0) is not None
        assert service.delete_job(script_job.id or 0) is True
        assert service.get_job(script_job.id or 0) is None
        assert service.list_runs(script_job.id or 0) == []
        assert service.delete_job(script_job.id or 0) is False

        service.shutdown()
        service.shutdown()
        await asyncio.sleep(0.1)
        assert gateway.running is False

    asyncio.run(scenario())


def test_background_restore_and_view_model_events(tmp_path: Path) -> None:
    """重启恢复任务；视图模型接收事件、产生提醒并完成生命周期操作。"""
    async def scenario() -> None:
        database = _database(tmp_path, "restore.db")
        gateway = ApschedulerGateway()
        service = BackgroundServiceImpl(SqliteBackgroundRepository(database), gateway)
        service.initialize()
        service.start(asyncio.get_running_loop())
        service.add_job(
            BackgroundJobDraft(
                name="恢复间隔任务",
                kind=JobKind.NOTIFY.value,
                schedule_kind=JobScheduleKind.INTERVAL.value,
                interval_value=10,
                interval_unit=IntervalUnit.MINUTES.value,
                message="恢复我",
            )
        )
        paused_job = service.add_job(
            BackgroundJobDraft(
                name="恢复暂停任务",
                kind=JobKind.NOTIFY.value,
                schedule_kind=JobScheduleKind.INTERVAL.value,
                interval_value=10,
                interval_unit=IntervalUnit.MINUTES.value,
                message="暂停我",
            )
        )
        service.pause_job(paused_job.id or 0)
        SqliteBackgroundRepository(database).create_job(
            BackgroundJobDraft(
                name="错过的单次任务",
                schedule_kind=JobScheduleKind.ONCE.value,
                run_at=datetime.now() - timedelta(minutes=5),
                message="过期",
            )
        )
        service.shutdown()
        await asyncio.sleep(0.1)

        restored_gateway = ApschedulerGateway()
        restored = BackgroundServiceImpl(
            SqliteBackgroundRepository(database), restored_gateway
        )
        restored.initialize()
        restored.start(asyncio.get_running_loop())
        by_name = {job.name: job for job in restored.list_jobs()}
        assert {"恢复间隔任务", "恢复暂停任务"} <= set(by_name)
        assert restored.next_run(by_name["恢复间隔任务"].id or 0) is not None
        assert by_name["恢复暂停任务"].paused is True
        assert restored.next_run(by_name["恢复暂停任务"].id or 0) is None
        missed = by_name["错过的单次任务"]
        assert missed.finished is True
        assert missed.last_status == RunStatus.FAILED.value
        restored.resume_job(by_name["恢复暂停任务"].id or 0)
        assert restored.next_run(by_name["恢复暂停任务"].id or 0) is not None
        restored.shutdown()
        await asyncio.sleep(0.1)

        # 视图模型事件驱动：任务提醒进入队列、状态更新、历史查询与删除。
        schedule_service = ScheduleServiceImpl(SqliteScheduleRepository(database))
        schedule_service.initialize()
        vm_database = _database(tmp_path, "vm.db")
        vm_service = BackgroundServiceImpl(
            SqliteBackgroundRepository(vm_database), ApschedulerGateway()
        )
        vm_service.initialize()
        vm = ScheduleViewModelImpl(schedule_service, background=vm_service)
        vm.bootstrap()
        vm_service.start(asyncio.get_running_loop())
        vm.select_section(Section.BACKGROUND)
        assert vm.view.background.scheduler_ready is True
        vm.create_background_task(
            BackgroundJobDraft(
                name="视图模型提醒",
                kind=JobKind.NOTIFY.value,
                schedule_kind=JobScheduleKind.INTERVAL.value,
                interval_value=1,
                interval_unit=IntervalUnit.SECONDS.value,
                message="到点啦",
            )
        )
        assert len(vm.view.background.jobs) == 1
        assert vm.state.background_form_open is False
        assert await _wait_for(
            lambda: vm.view.background.jobs[0].job.last_status
            == RunStatus.SUCCESS.value,
            5.0,
        )
        alerts = vm.claim_alerts()
        assert alerts and (alerts[0].title, alerts[0].body) == ("视图模型提醒", "到点啦")
        assert vm.claim_alerts() == ()
        row = vm.view.background.jobs[0]
        assert row.next_run_at is not None
        vm.toggle_background_pause(row.job.id or 0)
        assert vm.view.background.paused == 1
        vm.toggle_background_pause(row.job.id or 0)
        vm.open_background_history(row.job.id or 0)
        assert len(vm.view.background.history_runs) >= 1
        vm.close_background_history()
        vm.request_background_delete(row.job.id or 0)
        vm.confirm_background_delete()
        assert vm.view.background.jobs == ()
        vm.shutdown_background()
        await asyncio.sleep(0.1)

    asyncio.run(scenario())
