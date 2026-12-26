"""日志总线：统一 logging，并转发到界面日志面板与滚动日志文件。"""
from __future__ import annotations

import logging
import logging.handlers
import sys

from PySide6.QtCore import QObject, Signal

from . import paths


class _Bus(QObject):
    record = Signal(int, str, str, float)  # level, logger, message, 时间戳


class _QtHandler(logging.Handler):
    def __init__(self, bus: _Bus):
        super().__init__()
        self.bus = bus

    def emit(self, rec: logging.LogRecord) -> None:
        try:
            self.bus.record.emit(rec.levelno, rec.name, self.format(rec), rec.created)
        except RuntimeError:  # 退出阶段 Qt 对象已销毁
            pass


_bus: _Bus | None = None


def bus() -> _Bus:
    global _bus
    if _bus is None:
        _bus = _Bus()
    return _bus


def setup() -> None:
    root = logging.getLogger("es")
    if root.handlers:
        return
    root.setLevel(logging.DEBUG)
    qh = _QtHandler(bus())
    qh.setLevel(logging.INFO)
    qh.setFormatter(logging.Formatter("%(message)s"))
    root.addHandler(qh)
    fh = logging.handlers.RotatingFileHandler(
        paths.sub_dir("logs") / "electronstudio.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root.addHandler(fh)

    def hook(tp, val, tb):
        root.error("未处理的异常：%s: %s", tp.__name__, val, exc_info=(tp, val, tb))
        sys.__excepthook__(tp, val, tb)

    sys.excepthook = hook


def get(name: str) -> logging.Logger:
    return logging.getLogger("es." + name)
