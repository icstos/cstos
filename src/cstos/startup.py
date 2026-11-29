"""启动日志与阶段计时。

目标有两条：

* **可查**：所有启动阶段统一写 ``logs/cstos.log``，同时保留控制台输出；
* **可复算**：阶段耗时以毫秒记录，并在启动完成时输出一条 JSON 汇总，
  便于人工对照或脚本解析。

日志级别可用环境变量 ``CSTOS_LOG_LEVEL`` 覆盖（默认 ``INFO``）；
日志文件位置可用 ``CSTOS_LOG_FILE`` 覆盖。写文件失败时自动退化为仅控制台，
不影响应用启动。
"""

from __future__ import annotations

import json
import logging
import os
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from time import perf_counter

from cstos._paths import project_root

LOGGER_NAME = "cstos.startup"
"""启动日志专用 logger，便于单独过滤。"""

DEFAULT_LOG_FILE = project_root() / "logs" / "cstos.log"
"""默认日志文件路径；``*.log`` 已由 .gitignore 忽略。"""

_MODULE_IMPORTED_AT = perf_counter()
"""本模块首次导入时刻；用于粗略衡量「Python 启动 -> 进入 run()」的开销。"""

_configured = False


def configure_logging() -> logging.Logger:
    """初始化根日志配置，返回启动日志 logger。

    重复调用是安全的；不会重复添加 handler。日志级别优先取
    ``CSTOS_LOG_LEVEL``，无法解析时回退为 ``INFO``。
    """
    global _configured
    logger = logging.getLogger(LOGGER_NAME)
    if _configured:
        return logger

    root = logging.getLogger()
    level = logging.getLevelName(os.getenv("CSTOS_LOG_LEVEL", "INFO").upper())
    root.setLevel(level if isinstance(level, int) else logging.INFO)

    formatter = logging.Formatter(
        fmt="%(asctime)s.%(msecs)03d | %(levelname)-7s | %(name)s | %(message)s",
        datefmt="%H:%M:%S",
    )
    if not root.handlers:
        console = logging.StreamHandler()
        console.setFormatter(formatter)
        root.addHandler(console)

    log_path = os.getenv("CSTOS_LOG_FILE")
    path = Path(log_path) if log_path else DEFAULT_LOG_FILE
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        from logging.handlers import RotatingFileHandler

        file_handler = RotatingFileHandler(
            path, maxBytes=2 * 1024 * 1024, backupCount=3, encoding="utf-8"
        )
        file_handler.setFormatter(formatter)
        root.addHandler(file_handler)
    except OSError as error:
        # 只读安装目录、权限受限等场景下仍要能启动，只是不落盘。
        logger.warning("日志文件不可用，退化为仅控制台输出: %s (%s)", path, error)

    _configured = True
    logger.debug("日志系统就绪 level=%s file=%s", logging.getLevelName(root.level), path)
    return logger


def module_import_elapsed_ms() -> float:
    """返回本模块导入到当前的毫秒数。"""
    return (perf_counter() - _MODULE_IMPORTED_AT) * 1000


@dataclass(frozen=True, slots=True)
class StageRecord:
    """一个启动阶段的计时结果。"""

    name: str
    duration_ms: float


class StartupTimer:
    """按阶段累计启动耗时，并在结束时输出 JSON 汇总。

    计时使用 :func:`time.perf_counter`，不受系统时钟调整影响。
    """

    def __init__(self) -> None:
        self._origin = perf_counter()
        self._records: list[StageRecord] = []

    @contextmanager
    def stage(self, name: str):
        """测量一个代码块的耗时并记录到启动日志。"""
        started = perf_counter()
        try:
            yield
        finally:
            self.record(name, (perf_counter() - started) * 1000)

    def record(self, name: str, duration_ms: float) -> None:
        """记录一个已测好的阶段耗时。"""
        self._records.append(StageRecord(name, round(duration_ms, 2)))
        logging.getLogger(LOGGER_NAME).info(
            "startup.stage name=%s duration_ms=%.2f", name, duration_ms
        )

    def elapsed_ms(self) -> float:
        """从计时器创建到现在的毫秒数。"""
        return (perf_counter() - self._origin) * 1000

    def summary(self, label: str = "startup.ready") -> dict[str, object]:
        """输出并返回一个可机器解析的启动汇总。"""
        payload: dict[str, object] = {
            "total_ms": round(self.elapsed_ms(), 2),
            "stages": [
                {"name": item.name, "duration_ms": item.duration_ms}
                for item in self._records
            ],
        }
        logging.getLogger(LOGGER_NAME).info(
            "%s %s", label, json.dumps(payload, ensure_ascii=False, sort_keys=True)
        )
        return payload


__all__ = [
    "DEFAULT_LOG_FILE",
    "LOGGER_NAME",
    "StartupTimer",
    "configure_logging",
    "module_import_elapsed_ms",
]
