"""HX711 电子秤：码值 → 重量换算、去皮、滤波、稳定与超载判断。"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass

import numpy as np

ADC_MAX, ADC_MIN = 8388607, -8388608


@dataclass
class ScaleConfig:
    zero: float = 0.0              # 空秤码值
    sens: float = 0.0              # 灵敏度 LSB/g；0 表示尚未标定
    capacity: float = 5000.0       # 量程 g
    division: float = 0.1          # 显示分度 g
    average: int = 8               # 滑动平均点数
    stable_range: float = 1.0      # 稳定判据：窗口内极差不超过该值 (g)
    stable_n: int = 8
    source: str = ""               # 标定来源说明
    simulated: bool = False


@dataclass
class Weight:
    raw: float
    gross: float | None            # 毛重
    net: float | None              # 净重（去皮后，已按分度取整）
    stable: bool
    state: str                     # ok / uncal / over / under / fault


class Scale:
    def __init__(self, cfg: ScaleConfig | None = None):
        self.cfg = cfg or ScaleConfig()
        self.tare = 0.0
        self.reset()

    def reset(self) -> None:
        self.raw: deque[float] = deque(maxlen=max(self.cfg.average, 200))
        self.win: deque[float] = deque(maxlen=max(2, self.cfg.stable_n))
        self.g: float | None = None

    @property
    def calibrated(self) -> bool:
        return self.cfg.sens != 0 and np.isfinite(self.cfg.sens)

    def feed(self, raw: float) -> Weight:
        """三点中值去除毛刺，再滑动平均；载荷突变时清空平均窗口以加快响应。"""
        self.raw.append(raw)
        if raw >= ADC_MAX or raw <= ADC_MIN:
            return Weight(raw, None, None, False, "fault")
        if not self.calibrated:
            return Weight(raw, None, None, False, "uncal")
        c = self.cfg
        a = [v for v in self.raw]
        last = float(np.median(a[-3:]))
        if self.g is not None and abs(last - self._avg) > abs(c.sens) * max(10 * c.stable_range, c.capacity * .004):
            self.raw = deque(a[-3:], maxlen=self.raw.maxlen)
        m = np.array(self.raw)[-c.average:]
        if len(m) >= 5:
            q = np.sort(m)[1:-1]
            self._avg = float(q.mean())
        else:
            self._avg = float(np.median(m))
        self.g = (self._avg - c.zero) / c.sens
        self.win.append(self.g)
        st = len(self.win) == self.win.maxlen and max(self.win) - min(self.win) <= c.stable_range
        net = self.g - self.tare
        if c.division > 0:
            net = round(net / c.division) * c.division
        s = "over" if self.g > c.capacity * 1.01 else "under" if self.g < -.02 * c.capacity else "ok"
        return Weight(raw, self.g, net + 0.0, st, s)

    def set_tare(self) -> None:
        if self.g is None:
            raise ValueError("还没有有效重量，不能去皮")
        self.tare = self.g

    def clear_tare(self) -> None:
        self.tare = 0.0

    def set_zero(self) -> float:
        """用最近码值作为新的空秤零点。返回零点变化量。"""
        n = min(len(self.raw), max(5, self.cfg.average))
        if n < 5:
            raise ValueError("样本不足 5 个，请稍候再试")
        z = float(np.median(np.array(self.raw)[-n:]))
        d = z - self.cfg.zero
        self.cfg.zero, self.tare = z, 0.0
        self.win.clear()
        return d


def two_point(raw0: float, raw1: float, mass: float) -> tuple[float, float]:
    """空秤 + 一个标准砝码 → (零点, 灵敏度)。"""
    if not mass > 0:
        raise ValueError("砝码质量必须大于 0")
    if abs(raw1 - raw0) < 100:
        raise ValueError("加载前后码值几乎没有变化，请检查接线或砝码")
    return raw0, (raw1 - raw0) / mass


def raw_to_mv(raw: float, gain: int = 128, avdd: float = 5.0) -> float:
    """HX711 差分输入电压 (mV)：满幅为 ±0.5·AVDD/增益，对应 ±2²³。"""
    return raw / 2 ** 23 * .5 * avdd / gain * 1000
