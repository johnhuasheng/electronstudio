"""示波器采集引擎（与界面无关，可单独测试）。

数据流：数据源线程 → ``append`` → 环形缓冲 → 界面定时调用 ``tick`` 取一帧。
触发检测对每个新采样点恰好扫描一次，界面刷新再慢也不会漏掉单次触发。
"""
from __future__ import annotations

import time
from collections import deque
from dataclasses import asdict, dataclass

import numpy as np
from PySide6.QtCore import QObject, Signal

from ..core.ringbuffer import RingBuffer
from ..dsp.trigger import schmitt_edges

MAX_CH = 16
H_DIVS, V_DIVS = 10, 8
ROLL_TDIV = 0.1              # 自动模式下时基 ≥100 ms/格 时转为滚动显示
HISTORY_BYTES = 64 << 20
HISTORY_FRAMES = 200


@dataclass
class ChannelCfg:
    name: str = "CH1"
    color: str = "#F5D90A"
    visible: bool = True
    vdiv: float = 1.0
    pos: float = 0.0          # 零电平在屏幕上的位置（格，向上为正）
    scale: float = 1.0        # 实际值 = 原始值×scale + bias
    bias: float = 0.0
    unit: str = "V"
    ac: bool = False          # 软件交流耦合：减去屏幕内平均值
    invert: bool = False

    def convert(self, raw: np.ndarray) -> np.ndarray:
        k = -self.scale if self.invert else self.scale
        b = -self.bias if self.invert else self.bias
        return raw * np.float32(k) + np.float32(b)

    def to_raw(self, v: float) -> float:
        k = -self.scale if self.invert else self.scale
        b = -self.bias if self.invert else self.bias
        return (v - b) / k if k else 0.0

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Trigger:
    mode: str = "auto"        # auto / normal / single / roll
    source: int = 0
    slope: str = "rise"       # rise / fall / both
    level: float = 0.0        # 实际单位
    hyst: float = 0.0         # 0 = 自动（0.3 格）
    holdoff: float = 0.0      # s


@dataclass
class Frame:
    start: int                # 首个样本的绝对序号
    data: np.ndarray          # 原始值 (通道, n)
    anchor: float             # t=0 对应的绝对序号（触发点）
    fs: float
    triggered: bool
    t: float = 0.0            # 墙钟时间
    roll: bool = False

    def time(self) -> np.ndarray:
        return (self.start + np.arange(self.data.shape[1]) - self.anchor) / self.fs


class ScopeEngine(QObject):
    configured = Signal()
    stateChanged = Signal(str)          # stop / run / single

    def __init__(self) -> None:
        super().__init__()
        self.channels: list[ChannelCfg] = [ChannelCfg()]
        self.trigger = Trigger()
        self.state = "stop"
        self.history: deque[Frame] = deque()
        self._hist_bytes = 0
        self.source = None
        self.source_text = "未选择信号源"
        self.is_sim, self.time_ok, self.fs = False, True, 1000.0
        self.auto_roll = True
        self.ring = RingBuffer(1, 1000)
        self.frame: Frame | None = None
        self.trig_count = 0
        self._reset_scan()
        self._arr_t0, self._arr_n0, self.arrival_rate = time.monotonic(), 0, 0.0
        self._received = 0

    # ---- 配置 ----
    def configure(self, names: list[str], fs: float, depth: int = 1_000_000, sim: bool = False, time_ok: bool = True,
                  text: str = "", colors: list[str] | None = None, units: list[str] | None = None) -> None:
        n = len(names)
        if not 1 <= n <= MAX_CH:
            raise ValueError(f"通道数必须为 1–{MAX_CH}")
        if fs <= 0:
            raise ValueError("采样率必须为正")
        old = self.channels
        chans = []
        for i, nm in enumerate(names):
            c = old[i] if i < len(old) else ChannelCfg()
            c = ChannelCfg(**asdict(c))
            c.name = nm
            if colors and i >= len(old) or colors and i == 0 and len(old) == 1 and self.source is None:
                c.color = colors[i % len(colors)]
            if units:
                c.unit = units[i]
            chans.append(c)
        ring = RingBuffer(n, max(1000, int(depth)))
        self.channels, self.fs, self.is_sim, self.time_ok, self.source_text = chans, float(fs), sim, time_ok, text
        self.ring = ring
        self.trigger.source = min(self.trigger.source, n - 1)
        self.clear_history()
        self.frame = None
        self._reset_scan()
        self.configured.emit()

    def _reset_scan(self) -> None:
        self._scan = self.ring.total if hasattr(self, "ring") else 0
        self._st = 0
        self._pend: deque[float] = deque()
        self._last_trig = -1e18
        self._last_disp = time.monotonic()

    def clear_history(self) -> None:
        self.history.clear()
        self._hist_bytes = 0

    def set_source(self, src) -> None:
        """切换数据源；旧数据源先停止并释放。"""
        if self.source is not None:
            self.source.stop()
        self.source = src

    # ---- 运行控制 ----
    @property
    def running(self) -> bool:
        return self.state != "stop"

    def _set(self, s: str) -> None:
        if s != self.state:
            self.state = s
            self.stateChanged.emit(s)

    def run(self, single: bool = False) -> None:
        if self.source is None:
            return
        if not self.running or single:
            self.ring.clear()
            self._reset_scan()
            self._received = self._arr_n0 = 0
            self._arr_t0 = time.monotonic()
        self.trig_count = 0
        self._set("single" if single else "run")
        if self.source is not None:
            self.source.start()

    def stop(self) -> None:
        self._set("stop")

    def shutdown(self) -> None:
        self.stop()
        self.set_source(None)

    # ---- 数据写入（数据源线程） ----
    def append(self, block: np.ndarray) -> None:
        self._received += block.shape[1]
        if self.running and block.shape[0] == self.ring.channels:
            self.ring.append(block)

    def _update_rate(self) -> None:
        now = time.monotonic()
        dt = now - self._arr_t0
        if dt >= 1.0:
            self.arrival_rate = (self._received - self._arr_n0) / dt
            self._arr_t0, self._arr_n0 = now, self._received

    # ---- 触发 ----
    def _hyst_raw(self, c: ChannelCfg) -> float:
        h = self.trigger.hyst or 0.3 * c.vdiv
        return abs(h / c.scale) if c.scale else 0.0

    def _scan_new(self) -> None:
        c = self.channels[self.trigger.source]
        total = self.ring.total
        # 重叠 1 点，保证跨块沿的插值正确
        s, d = self.ring.read(max(0, self._scan - 1), total)
        if self._scan < self.ring.oldest:
            self._st = 0                      # 界面停顿过久导致漏扫，重新建立状态
        self._scan = total
        x = d[self.trigger.source]
        if x.size < 2:
            return
        up, dn, self._st = schmitt_edges(x, c.to_raw(self.trigger.level), self._hyst_raw(c), self._st)
        flip = (c.scale < 0) != c.invert
        slope = self.trigger.slope
        if slope == "both":
            e = np.sort(np.concatenate((up, dn)))
        else:
            e = up if (slope == "rise") != flip else dn
        for k in (e + s):
            if (k - self._last_trig) >= max(1.0, self.trigger.holdoff * self.fs):
                self._pend.append(float(k))
                self._last_trig = float(k)
                self.trig_count += 1
        while len(self._pend) > 200_000:
            self._pend.popleft()

    def tick(self, tdiv: float, delay: float) -> Frame | None:
        """推进采集并返回当前应显示的帧。delay：屏幕中心相对触发点的时间。"""
        self._update_rate()
        if not self.running:
            return self.frame
        ring, fs = self.ring, self.fs
        total = ring.total
        mode = "single" if self.state == "single" else self.trigger.mode
        half = H_DIVS / 2 * tdiv
        if mode == "roll" or (mode == "auto" and self.auto_roll and tdiv >= ROLL_TDIV):
            self._scan, self._st = total, 0
            self._pend.clear()
            if total:
                s, d = ring.read(total - int(2 * half * fs) - 2, total)
                self.frame = Frame(s, d, float(total - 1), fs, False, time.time(), roll=True)
            return self.frame
        self._scan_new()
        lo, hi = (delay - half) * fs, (delay + half) * fs
        oldest = ring.oldest
        ready: list[float] = []
        while self._pend:
            k = self._pend[0]
            if k + lo < oldest:                # 预触发数据不足或已被覆盖
                self._pend.popleft()
            elif k + hi <= total - 1:
                ready.append(self._pend.popleft())
            else:
                break
        now = time.monotonic()
        if ready:
            picks = [ready[0]] if mode == "single" else self._thin(ready, hi - lo)
            for k in picks:
                self.frame = self._grab(k, lo, hi, True)
                self._store(self.frame)
            self._last_disp = now
            if mode == "single":
                self._set("stop")
        elif mode == "auto" and now - self._last_disp > max(0.15, 2.5 * tdiv * H_DIVS) and total > 1:
            self.frame = self._grab(total - 1 - max(hi, 0), lo, hi, False)
        return self.frame

    def _thin(self, ready: list[float], width: float) -> list[float]:
        """历史只保存互不重叠的帧，每次最多 8 帧，最后一帧用于显示。"""
        out: list[float] = []
        for k in ready:
            if not out or k - out[-1] >= width:
                out.append(k)
        if out[-1] != ready[-1]:
            out[-1] = ready[-1]
        return out[-8:]

    def _grab(self, k: float, lo: float, hi: float, trig: bool) -> Frame:
        s, d = self.ring.read(int(np.floor(k + lo)) - 16, int(np.ceil(k + hi)) + 17)   # 边缘多取 16 点供插值
        return Frame(s, d, k, self.fs, trig, time.time())

    def _store(self, f: Frame) -> None:
        if f.data.nbytes > HISTORY_BYTES // 4:
            return
        self.history.append(f)
        self._hist_bytes += f.data.nbytes
        while self.history and (self._hist_bytes > HISTORY_BYTES or len(self.history) > HISTORY_FRAMES):
            self._hist_bytes -= self.history.popleft().data.nbytes

    # ---- 停止后的自由浏览 ----
    def view(self, tdiv: float, delay: float, base: Frame | None = None) -> Frame | None:
        """停止状态下按任意时基/位置取数；base 给定时只在该历史帧内浏览。"""
        f = base or self.frame
        if f is None or base is not None:
            return f
        half = H_DIVS / 2 * tdiv * self.fs
        c = f.anchor + delay * self.fs
        s, d = self.ring.read(int(np.floor(c - half)) - 16, int(np.ceil(c + half)) + 17)
        return Frame(s, d, f.anchor, self.fs, f.triggered, f.t, f.roll)

    def auto_setup(self) -> tuple[float, float] | None:
        """自动设置：依据最近数据给出各通道档位，返回 (时基, 触发电平)。"""
        from ..core.units import seq125
        from ..dsp.measure import measure
        n = min(len(self.ring), 200_000)
        if n < 16:
            return None
        _, d = self.ring.latest(n)
        vis = [i for i, c in enumerate(self.channels) if c.visible]
        steps = seq125(-6, 6)
        tdiv = None
        slots = max(1, len(vis))
        for j, i in enumerate(vis):
            c = self.channels[i]
            x = c.convert(d[i])
            lo, hi = float(np.nanmin(x)), float(np.nanmax(x))
            span = hi - lo
            room = V_DIVS / slots * 0.8
            if span > 0:
                c.vdiv = next((s for s in steps if s >= span / room), steps[-1])
            mid = 0.0 if c.ac else (hi + lo) / 2
            c.pos = V_DIVS / 2 - V_DIVS / slots * (j + 0.5) - mid / c.vdiv
            if tdiv is None and span > 0:
                m = measure(x[-min(n, 200_000):], self.fs, True)
                per = m.values.get("period")
                if per:
                    self.trigger.source = i
                    self.trigger.level = float((m.values["top"] + m.values["base"]) / 2)
                    ts = seq125(-9, 1)
                    tdiv = next((s for s in ts if s * H_DIVS >= 3 * per), ts[-1])
        if tdiv is None:
            return None
        return tdiv, self.trigger.level


_eng: ScopeEngine | None = None


def engine() -> ScopeEngine:
    """全局唯一采集引擎：示波器与频谱仪共享同一份数据。"""
    global _eng
    if _eng is None:
        _eng = ScopeEngine()
    return _eng
