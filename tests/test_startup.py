"""启动计时与日志汇总测试。

只验证纯 Python 的计时逻辑，不触碰真实日志文件，避免测试污染用户数据。
"""

from __future__ import annotations

import logging
import time

from cstos.startup import StartupTimer


def test_startup_timer_records_stages_and_summary(caplog) -> None:
    """阶段耗时被逐条记录，并在汇总中以 JSON 输出。"""
    timer = StartupTimer()

    with timer.stage("import_ui"):
        time.sleep(0.003)
    timer.record("manual_stage", 1.25)

    with caplog.at_level(logging.INFO, logger="cstos.startup"):
        summary = timer.summary("startup.test")

    stages = summary["stages"]
    assert isinstance(stages, list)
    assert [stage["name"] for stage in stages] == ["import_ui", "manual_stage"]
    assert stages[0]["duration_ms"] >= 2.0
    assert stages[1]["duration_ms"] == 1.25
    assert summary["total_ms"] >= stages[0]["duration_ms"]
    assert "startup.test" in caplog.text
    assert '"total_ms"' in caplog.text
