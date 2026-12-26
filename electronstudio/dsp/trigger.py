"""边沿检测：施密特（迟滞）比较 + 亚采样插值。"""
from __future__ import annotations

import numpy as np


def schmitt_edges(x: np.ndarray, level: float, hyst: float, state: int = 0):
    """返回 (上升沿位置, 下降沿位置, 末状态)。

    位置为 float 样本序号，由越过 ``level`` 的两点线性插值得到。
    信号必须穿过 level±hyst/2 整个迟滞带才算一次有效翻转，噪声不会重复触发。
    ``state``：进入前的状态（1 高，-1 低，0 未知），用于跨数据块连续检测。
    """
    x = np.asarray(x, dtype=np.float64)
    n = x.shape[0]
    empty = np.empty(0)
    if n < 1:
        return empty, empty, state
    s = np.zeros(n, dtype=np.int8)
    s[x >= level + hyst / 2] = 1
    s[x <= level - hyst / 2] = -1
    if hyst <= 0:
        s = np.where(x >= level, 1, -1).astype(np.int8)
    idx = np.nonzero(s)[0]
    if idx.size == 0:
        return empty, empty, state
    v = s[idx]
    prev = np.empty_like(v)
    prev[1:] = v[:-1]
    prev[0] = state if state else v[0]
    up, dn = idx[(prev == -1) & (v == 1)], idx[(prev == 1) & (v == -1)]

    def refine(at: np.ndarray, rising: bool) -> np.ndarray:
        if at.size == 0:
            return empty
        above = x >= level
        cr = (~above[:-1] & above[1:]) if rising else (above[:-1] & ~above[1:])
        c = np.nonzero(cr)[0]                 # 过 level 发生在 c 与 c+1 之间
        if c.size == 0:
            return at.astype(np.float64)
        k = np.searchsorted(c, at - 1, side="right") - 1
        out = at.astype(np.float64)
        good = k >= 0
        i = c[np.maximum(k, 0)]
        d = x[i + 1] - x[i]
        frac = np.where(d != 0, (level - x[i]) / np.where(d == 0, 1, d), 0.0)
        return np.where(good, i + frac, out)

    return refine(up, True), refine(dn, False), int(v[-1])
