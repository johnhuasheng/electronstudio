"""从设备采集一个标定读数：取连续 N 个样本，剔除粗大误差后求平均，并给出稳定性判断。"""
from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass

import numpy as np
from PySide6.QtCore import QObject, QTimer, Signal


@dataclass
class Reading:
    mean: float
    std: float
    n: int
    rejected: int
    drift: float            # 前后半段均值差
    simulated: bool

    @property
    def stable(self) -> bool:
        """前后半段均值差不超过其标准误差的 4 倍，视为已稳定。"""
        return abs(self.drift) <= 4 * self.std * 2 / max(1, self.n) ** .5 + 1e-12 * abs(self.mean)


def reduce(y: np.ndarray, simulated: bool = False) -> Reading:
    y = np.asarray(y, float)
    med = np.median(y)
    mad = np.median(np.abs(y - med)) * 1.4826
    k = np.abs(y - med) <= 5 * mad if mad > 0 else np.ones(len(y), bool)
    z = y[k]
    h = len(z) // 2
    return Reading(float(z.mean()), float(z.std(ddof=1)) if len(z) > 1 else 0.0, len(z), int((~k).sum()), float(z[h:].mean() - z[:h].mean()) if h else 0.0, simulated)


class Collector(QObject):
    done = Signal(object)
    failed = Signal(str)
    progress = Signal(int, int)
    value = Signal(float)              # 实时值

    def __init__(self, parent=None):
        super().__init__(parent)
        self.conn, self.var = None, ""
        self.need = 0
        self.buf: list[float] = []
        self.recent: deque[float] = deque(maxlen=50)
        self.t_rx = 0.0
        self.tm = QTimer(self)
        self.tm.timeout.connect(self._watch)

    def bind(self, conn, var: str = "") -> None:
        if self.need:
            self.cancel("设备已切换，采集取消")
        if self.conn is not None:
            try:
                self.conn.samples.disconnect(self._rx)
            except (RuntimeError, TypeError):
                pass
        self.conn, self.var = conn, var
        self.recent.clear()
        if conn is not None:
            conn.samples.connect(self._rx)

    def start(self, n: int, skip: int = 0) -> None:
        if self.conn is None or not self.conn.is_open:
            raise ValueError("设备未连接")
        if not self.var:
            raise ValueError("请选择要采集的变量")
        self.buf, self.need, self.skip = [], max(1, n), skip
        self.t_rx = time.monotonic()
        self.tm.start(200)

    def cancel(self, why: str = "") -> None:
        self.need = 0
        self.tm.stop()
        if why:
            self.failed.emit(why)

    def _watch(self) -> None:
        if self.need and (not self.conn.is_open or time.monotonic() - self.t_rx > 3):
            self.cancel(f"超过 3 s 未收到变量“{self.var}”，采集取消")

    def _rx(self, batches) -> None:
        for b in batches:
            if self.var not in b.names:
                continue
            y = b.data[b.names.index(self.var)]
            y = y[np.isfinite(y)]
            if not y.size:
                continue
            self.t_rx = time.monotonic()
            self.recent.extend(y.tolist())
            self.value.emit(float(y[-1]))
            if self.need:
                if self.skip:
                    k = min(self.skip, y.size)
                    self.skip -= k
                    y = y[k:]
                self.buf.extend(y.tolist())
                self.progress.emit(min(len(self.buf), self.need), self.need)
                if len(self.buf) >= self.need:
                    r = reduce(np.array(self.buf[:self.need]), self.conn.is_sim)
                    self.need = 0
                    self.tm.stop()
                    self.done.emit(r)

    def noise(self) -> tuple[float, float] | None:
        """最近样本的均值与标准差。"""
        if len(self.recent) < 5:
            return None
        a = np.array(self.recent)[-20:]
        return float(a.mean()), float(a.std(ddof=1))
