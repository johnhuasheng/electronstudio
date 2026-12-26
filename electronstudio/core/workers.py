"""后台计算：把耗时函数放入线程池，回调回到界面线程执行。

所有任务共用一个桥接对象传回结果。不要为每个任务创建信号对象：回调闭包引用任务、
任务又引用信号，这种循环经过 Qt 内部，Python 垃圾回收看不到，会造成持续泄漏。
"""
from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

import shiboken6
from PySide6.QtCore import QObject, Qt, Signal

from . import logbus

log = logbus.get("worker")
_pool: ThreadPoolExecutor | None = None
_bridge: "_Bridge | None" = None


class _Bridge(QObject):
    finished = Signal(object, object)          # 回调, 参数

    def __init__(self) -> None:
        super().__init__()
        self.finished.connect(self._call, Qt.ConnectionType.QueuedConnection)

    def _call(self, cb, v) -> None:
        owner = getattr(cb, "__self__", None)
        if isinstance(owner, QObject) and not shiboken6.isValid(owner):
            return                              # 页面已关闭
        cb(v)


def _run(fn, args, kw, done, fail) -> None:
    try:
        r = fn(*args, **kw)
    except Exception as e:  # noqa: BLE001 —— 统一上报给界面
        log.debug("后台任务失败", exc_info=True)
        cb, r = fail, str(e) if isinstance(e, ValueError) else f"{type(e).__name__}: {e}"
    else:
        cb = done
    if cb is not None:
        try:
            _bridge.finished.emit(cb, r)
        except RuntimeError:                    # 程序正在退出
            pass


def run_async(fn: Callable, *args: Any, done: Callable | None = None,
              fail: Callable[[str], None] | None = None, **kw: Any) -> None:
    """在线程池执行 ``fn``，``done(结果)`` 或 ``fail(原因)`` 在界面线程执行。须从界面线程调用。"""
    global _pool, _bridge
    if _bridge is None:
        _bridge = _Bridge()
        _pool = ThreadPoolExecutor(max(2, min(8, os.cpu_count() or 2)), "worker")
    _pool.submit(_run, fn, args, kw, done, fail or (lambda m: log.error("后台任务失败：%s", m)))


class LatestOnly:
    """实时分析用：上一帧未算完时丢弃中间请求，只保留最新一次，避免积压。"""

    def __init__(self, fn: Callable, done: Callable, fail: Callable[[str], None] | None = None):
        self.fn, self.done, self.fail = fn, done, fail
        self._busy = False
        self._next: tuple | None = None

    def submit(self, *args: Any, **kw: Any) -> None:
        if self._busy:
            self._next = (args, kw)
            return
        self._busy = True
        run_async(self.fn, *args, done=self._ok, fail=self._err, **kw)

    def _after(self) -> None:
        self._busy = False
        if self._next is not None:
            a, k = self._next
            self._next = None
            self.submit(*a, **k)

    def _ok(self, r) -> None:
        try:
            self._deliver(self.done, r)
        finally:
            self._after()

    def _err(self, m: str) -> None:
        try:
            if self.fail:
                self._deliver(self.fail, m)
        finally:
            self._after()

    @staticmethod
    def _deliver(cb, v) -> None:
        owner = getattr(cb, "__self__", None)
        if not isinstance(owner, QObject) or shiboken6.isValid(owner):
            cb(v)
