"""示波器数据源：模拟信号、设备连接（串口/虚拟/网络）、文件。"""
from __future__ import annotations

import threading
import time

import numpy as np

from ..core import logbus
from ..dsp.siggen import Signal, synth
from ..io.datafile import Waveform
from ..io.link import Connection
from .engine import ScopeEngine

log = logbus.get("scope")


class SimSource:
    """按真实时间推进的软件信号源，相位在数据块之间连续。"""

    def __init__(self, eng: ScopeEngine, signals: list[Signal], fs: float, block: float = 0.015):
        self.eng, self.signals, self.fs, self.block = eng, list(signals), float(fs), block
        self._stop = threading.Event()
        self._t: threading.Thread | None = None
        self.n = 0
        self.late = 0

    def start(self) -> None:
        if self._t and self._t.is_alive():
            return
        self._stop.clear()
        self._t = threading.Thread(target=self._run, daemon=True, name="scope-sim")
        self._t.start()

    def _run(self) -> None:
        rng = np.random.default_rng()
        t0, n0 = time.perf_counter(), self.n
        while not self._stop.wait(self.block):
            due = n0 + int((time.perf_counter() - t0) * self.fs)
            k = due - self.n
            if k <= 0:
                continue
            cap = int(self.fs * 0.25) + 1
            if k > cap:                        # 计算机来不及生成：跳过并记录，不伪装成连续数据
                self.late += k - cap
                self.n += k - cap
                k = cap
            t = (self.n + np.arange(k)) / self.fs
            sig = self.signals
            try:
                self.eng.append(np.stack([synth(s, t, rng) for s in sig]))
            except ValueError as e:
                log.error("模拟信号生成失败：%s", e)
                return
            self.n += k

    def stop(self) -> None:
        self._stop.set()
        if self._t:
            self._t.join(2)
            self._t = None


class ConnSource:
    """从设备连接的解析结果中取若干变量作为通道。"""

    def __init__(self, eng: ScopeEngine, conn: Connection, names: list[str]):
        self.eng, self.conn, self.names = eng, conn, list(names)

    def _sink(self, b) -> None:
        pos = {n: i for i, n in enumerate(b.names)}
        out = np.full((len(self.names), b.data.shape[1]), np.nan, dtype=np.float32)
        for i, n in enumerate(self.names):
            if n in pos:
                out[i] = b.data[pos[n]]
        self.eng.append(out)

    def start(self) -> None:
        self.conn.add_sink(self._sink)

    def stop(self) -> None:
        self.conn.remove_sink(self._sink)


class FileSource:
    """按原始采样率回放文件数据。"""

    def __init__(self, eng: ScopeEngine, wf: Waveform, loop: bool = True, speed: float = 1.0):
        self.eng, self.wf, self.loop, self.speed = eng, wf, loop, speed
        self._stop = threading.Event()
        self._t: threading.Thread | None = None
        self.pos = 0

    def start(self) -> None:
        if self._t and self._t.is_alive():
            return
        self._stop.clear()
        self._t = threading.Thread(target=self._run, daemon=True, name="scope-file")
        self._t.start()

    def _run(self) -> None:
        d = self.wf.data.astype(np.float32)
        n, last, frac = d.shape[1], time.perf_counter(), 0.0
        while not self._stop.wait(0.015):
            now = time.perf_counter()
            frac += (now - last) * self.wf.fs * self.speed
            last = now
            k = int(frac)
            frac -= k
            while k > 0 and not self._stop.is_set():
                m = min(k, n - self.pos)
                self.eng.append(d[:, self.pos:self.pos + m])
                self.pos += m
                k -= m
                if self.pos >= n:
                    self.pos = 0
                    if not self.loop:
                        log.info("文件回放结束")
                        return

    def stop(self) -> None:
        self._stop.set()
        if self._t:
            self._t.join(2)
            self._t = None


class StaticSource:
    """整段载入、不随时间推进的数据（打开文件后直接浏览）。"""

    def start(self) -> None: ...
    def stop(self) -> None: ...
