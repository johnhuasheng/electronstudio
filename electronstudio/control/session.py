"""真实/虚拟设备的 PID 联机会话：参数下发、启停、心跳与各项保护。不依赖具体界面。

安全规则：
1. 真实设备必须先由用户启用控制，否则除 STOP 外的命令一律不发送；
2. 启动前先下发输出限幅，设定值被限制在允许范围内；
3. 运行中每 HB_MS 发送一次心跳，单片机端应在心跳超时后自行停机；
4. 运行中超过 timeout 秒收不到数据、测量值越界或输出超过限幅，立即发送 STOP 并报警；
5. STOP 不受启用状态限制，发送后若设备仍报告运行则重发。
"""
from __future__ import annotations

import time
from dataclasses import asdict, dataclass, fields

import numpy as np
from PySide6.QtCore import QObject, QTimer, Signal

from ..io.parsers import merge

HB_MS = 300


@dataclass
class Protocol:
    """变量映射与命令模板；命令中的 {v} 代表数值，留空表示设备不支持该命令。"""
    sp: str = "sp"
    pv: str = "pv"
    out: str = "out"
    run: str = "run"
    c_kp: str = "KP={v:.6g}"
    c_ki: str = "KI={v:.6g}"
    c_kd: str = "KD={v:.6g}"
    c_sp: str = "SP={v:.6g}"
    c_lim: str = "LIM={v:.6g}"
    c_run: str = "RUN=1"
    c_stop: str = "STOP"
    c_hb: str = "HB"
    eol: str = "\n"

    @classmethod
    def load(cls, d: dict) -> "Protocol":
        ok = {f.name for f in fields(cls)}
        return cls(**{k: str(v) for k, v in d.items() if k in ok})

    def dump(self) -> dict:
        return asdict(self)

    def cmd(self, key: str, v: float | None = None) -> str:
        t = getattr(self, "c_" + key)
        if not t or v is None:
            return t
        if not np.isfinite(v):
            raise ValueError("命令数值无效")
        try:
            return t.format(v=v)
        except (KeyError, IndexError, ValueError) as e:
            raise ValueError(f"命令模板“{t}”无效，请使用 {{v}} 表示数值") from e


@dataclass
class Limits:
    out: float = 100.0
    sp_lo: float = 0.0
    sp_hi: float = 3000.0
    pv_lo: float = -1e9
    pv_hi: float = 1e9
    timeout: float = 1.0


class PidSession(QObject):
    changed = Signal()
    alarm = Signal(str)
    info = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.proto, self.lim = Protocol(), Limits()
        self.conn = None
        self.enabled = False
        self.running = False
        self.t0 = time.monotonic()
        self.last_rx = 0.0
        self.last: dict[str, float] = {}
        self._over = 0
        self._stop_left = 0
        self.log: list[tuple[float, float, float, float]] = []          # t, sp, pv, out
        self.mark: int | None = None                                   # 阶跃起点在 log 中的下标
        self.mark_sp = 0.0
        self._t1 = self._T = None
        self._cnt = 0
        self.tm = QTimer(self)
        self.tm.timeout.connect(self._tick)
        self.tm.start(HB_MS)

    # ---- 连接 ----
    def bind(self, c) -> None:
        if c is self.conn:
            return
        self.stop("切换设备")
        if self.conn is not None:
            for s, f in ((self.conn.samples, self._rx), (self.conn.stateChanged, self._state)):
                try:
                    s.disconnect(f)
                except (RuntimeError, TypeError):
                    pass
        self.conn, self.enabled, self._stop_left = c, False, 0
        self.last.clear()
        self.clear()
        if c is not None:
            c.samples.connect(self._rx)
            c.stateChanged.connect(self._state)
        self.changed.emit()

    def clear(self) -> None:
        self.log.clear()
        self._t1: float | None = None
        self._T: float | None = None
        self._cnt = 0
        self.mark = None
        self.t0 = time.monotonic()

    @property
    def sim(self) -> bool:
        return self.conn is not None and self.conn.is_sim

    @property
    def online(self) -> bool:
        return self.conn is not None and self.conn.is_open

    def can_control(self) -> bool:
        return self.online and (self.sim or self.enabled)

    def _state(self, *_) -> None:
        if self.running and not self.online:
            self._trip("连接断开，已停止。请确认设备端已停机")
        if not self.online:
            self.enabled = False
        self.changed.emit()

    # ---- 命令 ----
    def _send(self, s: str) -> bool:
        return bool(s) and self.online and bool(self.conn.send((s + self.proto.eol).encode()))

    def _need(self) -> None:
        if not self.online:
            raise ValueError("设备未连接")
        if not self.can_control():
            raise ValueError("尚未启用对真实设备的控制")

    def download(self, kp: float, ki: float, kd: float) -> None:
        self._need()
        for v in (kp, ki, kd):
            if not np.isfinite(v) or v < 0:
                raise ValueError("PID 参数必须是非负数值")
        cs = [self.proto.cmd(k, v) for k, v in (("kp", kp), ("ki", ki), ("kd", kd))]
        for c in cs:
            self._send(c)
        self.info.emit("已下发 " + "，".join(c for c in cs if c))

    def set_sp(self, v: float) -> float:
        self._need()
        w = min(self.lim.sp_hi, max(self.lim.sp_lo, v))
        self._send(self.proto.cmd("sp", w))
        if self.running:
            self._mark(w)
        self.info.emit(f"设定值 {w:g}" + ("（已按允许范围限制）" if w != v else ""))
        return w

    def _mark(self, sp: float) -> None:
        self.mark, self.mark_sp = max(0, len(self.log) - 1), sp

    def start(self, kp: float, ki: float, kd: float, sp: float) -> None:
        """依次下发限幅、参数、设定值，再启动。"""
        self._need()
        if not self.proto.c_stop:
            raise ValueError("未配置停止命令，不允许启动")
        if not self.lim.out > 0:
            raise ValueError("输出限幅必须大于 0")
        if time.monotonic() - self.last_rx > self.lim.timeout or self.proto.pv not in self.last:
            raise ValueError(f"未收到测量值“{self.proto.pv}”，不能启动")
        self._stop_left = 0
        self._send(self.proto.cmd("lim", self.lim.out))
        self.download(kp, ki, kd)
        sp = self.set_sp(sp)
        self._send(self.proto.c_hb)
        self._send(self.proto.c_run)
        self.running, self._over = True, 0
        self.t_run = time.monotonic()
        self._mark(sp)
        self.changed.emit()

    def stop(self, why: str = "") -> None:
        """停止命令任何时候都会尝试发送。"""
        was = self.running
        self.running = False
        if self.online and (was or not why):
            self._send(self.proto.c_stop)
            self._stop_left = 5
        if was:
            self.info.emit("已停止" + (f"（{why}）" if why else ""))
        self.changed.emit()

    def _trip(self, why: str) -> None:
        self.stop("保护动作")
        self.alarm.emit(why)

    # ---- 数据 ----
    def _stamp(self, n: int, t1: float) -> list[float]:
        """为一批样本分配时间。

        串口数据成批到达，按到达时刻直接标注会产生阶梯；设备按固定周期上报，
        因此用累计样本数估计周期，再以小比例向到达时刻校正。间断超过 0.3 s 时重新对齐。
        """
        last = self.log[-1][0] if self.log else None
        if last is None or self._t1 is None or t1 - last > .3 + (self._T or 0) * n:
            self._t1, self._cnt, self._T = t1, 0, None
            last = max(t1 - .02, last if last is not None else t1 - .02)
            return (last + (t1 - last) * (np.arange(n) + 1) / n).tolist()
        self._cnt += n
        if t1 - self._t1 > .5:
            self._T = (t1 - self._t1) / self._cnt
        if self._T is None:
            return (last + max(1e-6, t1 - last) * (np.arange(n) + 1) / n).tolist()
        step = max(.5 * self._T, self._T + .1 * (t1 - last - n * self._T) / n)
        return (last + step * (np.arange(n) + 1)).tolist()

    def _rx(self, batches) -> None:
        now = time.monotonic()
        p = self.proto
        for b in merge(batches):
            n = b.data.shape[1]
            if not n or p.pv not in b.names:
                continue
            nan = np.full(n, np.nan)
            sp, pv, out, run = (b.data[b.names.index(k)] if k in b.names else nan for k in (p.sp, p.pv, p.out, p.run))
            self.log.extend(zip(self._stamp(n, now - self.t0), sp.tolist(), pv.tolist(), out.tolist()))
            self.last_rx = now
            for k, a in (("sp", sp), ("pv", pv), ("out", out), ("run", run)):
                ok = a[a == a]
                if ok.size:
                    self.last[getattr(p, k)] = float(ok[-1])
            if self.running:
                self._guard(pv, out, run, now)
        if len(self.log) > 200_000:
            del self.log[:100_000]
            self.mark = None if self.mark is None or self.mark < 100_000 else self.mark - 100_000

    def _guard(self, pv, out, run, now) -> None:
        ok = pv[pv == pv]
        if ok.size and (ok.max() > self.lim.pv_hi or ok.min() < self.lim.pv_lo):
            self._trip(f"测量值 {ok[np.argmax(np.abs(ok))]:g} 超出允许范围，已停止")
            return
        a = np.abs(out[out == out])
        self._over = self._over + 1 if a.size and a[-1] > self.lim.out * 1.02 + 1e-6 else 0
        if self._over and now - self.t_run > .5:
            self._trip(f"设备输出 {a[-1]:g} 超过限幅 {self.lim.out:g}，已停止")
            return
        r = run[run == run]
        if r.size and r[-1] < .5 and now - self.t_run > .6:
            self.running = False
            self.changed.emit()
            self.alarm.emit("设备已自行停机")

    def _tick(self) -> None:
        now = time.monotonic()
        if self.running:
            if now - self.last_rx > self.lim.timeout:
                self._trip(f"超过 {self.lim.timeout:g} s 未收到数据，已发送停止命令")
            else:
                self._send(self.proto.c_hb)
        elif self._stop_left > 0 and self.online:
            self._stop_left -= 1
            if self.last.get(self.proto.run, 0) > .5:
                self._send(self.proto.c_stop)

    def arrays(self, i0: int = 0) -> np.ndarray:
        return np.array(self.log[i0:], float).reshape(-1, 4).T

    def segment(self) -> tuple[np.ndarray, np.ndarray, np.ndarray, float] | None:
        """最近一次阶跃：相对时间、测量值、输出、设定值。"""
        if self.mark is None or len(self.log) - self.mark < 2:
            return None
        t, _, pv, out = self.arrays(self.mark)
        return t - t[0], pv, out, self.mark_sp

    def shutdown(self) -> None:
        self.stop("页面关闭")
        self.tm.stop()
