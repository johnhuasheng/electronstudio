"""显示降采样。

峰值（min/max）抽取：每个像素列保留最小值与最大值，窄脉冲不会在缩小时间轴时丢失。
分箱边界与绝对采样序号对齐，滚动显示时波形不会闪烁。
"""
from __future__ import annotations

import numpy as np


def minmax(x: np.ndarray, start: int, max_bins: int) -> tuple[np.ndarray, np.ndarray]:
    """对一维 ``x``（首点绝对序号 ``start``）做峰值抽取。

    返回 (绝对序号 float64, 值)。点数不多时原样返回。
    """
    n = x.shape[0]
    if n <= 2 * max_bins or max_bins < 1:
        return np.arange(start, start + n, dtype=np.float64), x
    k = -(-n // max_bins)
    if k >= 100:                             # 箱宽取两位有效数字，窗口长度微变时分箱不抖动
        q = 10 ** (len(str(k)) - 2)
        k = -(-k // q) * q
    head = (-start) % k                      # 对齐到 k 的整数倍
    idx_parts, val_parts = [], []

    def tail(seg: np.ndarray, s: int) -> None:
        if seg.shape[0]:
            i, j = int(seg.argmin()), int(seg.argmax())
            a, b = (i, j) if i <= j else (j, i)
            idx_parts.append(np.array([s + a, s + b], dtype=np.float64))
            val_parts.append(np.array([seg[a], seg[b]], dtype=x.dtype))

    tail(x[:head], start)
    m = (n - head) // k
    if m:
        body = x[head:head + m * k].reshape(m, k)
        lo, hi = body.argmin(axis=1), body.argmax(axis=1)
        a, b = np.minimum(lo, hi), np.maximum(lo, hi)
        rows = np.arange(m)
        base = start + head + rows * k
        idx = np.empty(2 * m, dtype=np.float64)
        val = np.empty(2 * m, dtype=x.dtype)
        idx[0::2], idx[1::2] = base + a, base + b
        val[0::2], val[1::2] = body[rows, a], body[rows, b]
        idx_parts.append(idx)
        val_parts.append(val)
    tail(x[head + m * k:], start + head + m * k)
    return np.concatenate(idx_parts), np.concatenate(val_parts)
