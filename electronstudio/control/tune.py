"""基于仿真模型的 PID 参数寻优。"""
from __future__ import annotations

import numpy as np
from scipy.optimize import minimize

from .pid import PLANTS, PIDParams, simulate


def cost(key: str, p: PIDParams, sp: float, dur: float, ts: float, os_weight: float) -> float:
    """时间加权绝对误差积分（ITAE）+ 超调惩罚 + 控制量抖动惩罚，均归一化。"""
    r = simulate(key, p, sp, dur, ts)
    step = abs(sp - r.pv[0]) or 1.0
    e = np.abs(r.sp - r.pv) / step
    over = max(0.0, float(((r.pv - sp) * np.sign(sp - r.pv[0])).max()) / step)
    chat = float(np.abs(np.diff(r.out)).mean()) / (p.out_max - p.out_min)
    return float((r.t * e).mean() / dur) * 100 + os_weight * over * 10 + chat * 5


def tune(key: str, start: PIDParams, sp: float, dur: float, ts: float, os_weight: float = 3.0) -> PIDParams:
    """在对数坐标上用 Nelder-Mead 搜索。结果只对该仿真模型有效。"""
    ts = max(ts, dur / 600)
    ref = PLANTS[key].pid
    base = np.array([max(v, r * .05, 1e-4) for v, r in zip((start.kp, start.ki, start.kd), ref)])

    def mk(x) -> PIDParams:
        k = base * np.exp(np.clip(x, -6, 5))
        return PIDParams(*(float(v) for v in k), start.out_min, start.out_max, start.d_filter)

    def f(x):
        c = cost(key, mk(x), sp, dur, ts, os_weight)
        return c if np.isfinite(c) else 1e9
    best = min((minimize(f, x0, method="Nelder-Mead", options={"maxfev": 90, "xatol": .02, "fatol": 1e-4,
               "initial_simplex": np.vstack([x0, x0 + np.eye(3) * .7])}) for x0 in (np.zeros(3), np.log(np.maximum(ref, 1e-5) / base))), key=lambda r: r.fun)
    p = mk(best.x)
    return PIDParams(*(float(f"{v:.3g}") for v in (p.kp, p.ki, p.kd)), start.out_min, start.out_max, start.d_filter)
