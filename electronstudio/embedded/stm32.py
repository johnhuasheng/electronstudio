"""STM32 定时器、串口、编码器等参数计算。"""
from __future__ import annotations

import math


def timer_for_rate(clk: float, rate: float, bits: int = 16) -> tuple[int, int, float]:
    """求最接近目标更新频率的 (PSC, ARR, 实际频率)。

    f = clk / ((PSC+1)(ARR+1))；误差相同时取最小 PSC，使 ARR（占空比分辨率）最大。
    """
    if clk <= 0 or rate <= 0:
        raise ValueError("时钟与目标频率必须为正")
    top = 1 << bits
    total = clk / rate
    if total < 2:
        raise ValueError("目标频率过高：定时器每周期至少需要 2 个计数")
    if total > 65536 * top:
        raise ValueError("目标频率过低，超出 PSC×ARR 的最大分频")
    best = None
    p0 = max(1, math.ceil(total / top))
    for p in range(p0, min(65536, p0 + 4000) + 1):
        a = round(total / p)
        if a < 2:
            break
        a = min(a, top)
        real = clk / (p * a)
        err = abs(real - rate)
        if best is None or err < best[0] * (1 - 1e-9) - 1e-15 * rate:
            best = (err, p, a, real)
            if err == 0:
                break
    _, p, a, real = best
    return p - 1, a - 1, real
