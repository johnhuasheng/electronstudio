"""多通道环形缓冲区。

用单调递增的“绝对采样序号”寻址，读者无需关心回绕；float32 存储，
内存占用固定为 通道数 × 深度 × 4 字节，连续采集不会增长。
"""
from __future__ import annotations

import threading

import numpy as np


class RingBuffer:
    def __init__(self, channels: int, capacity: int):
        if channels < 1 or capacity < 2:
            raise ValueError("通道数和深度必须为正")
        self.channels = int(channels)
        self.capacity = int(capacity)
        self._buf = np.zeros((self.channels, self.capacity), dtype=np.float32)
        self._total = 0
        self.lock = threading.RLock()

    @property
    def total(self) -> int:
        """累计写入的采样数（绝对序号的上界，开区间）。"""
        return self._total

    @property
    def oldest(self) -> int:
        return max(0, self._total - self.capacity)

    @property
    def nbytes(self) -> int:
        return self._buf.nbytes

    def __len__(self) -> int:
        return min(self._total, self.capacity)

    def clear(self) -> None:
        with self.lock:
            self._total = 0

    def append(self, block: np.ndarray) -> None:
        """block 形状为 (通道数, n)。"""
        block = np.asarray(block, dtype=np.float32)
        if block.ndim == 1:
            block = block[None, :]
        if block.shape[0] != self.channels:
            raise ValueError(f"通道数不匹配：{block.shape[0]} != {self.channels}")
        n = block.shape[1]
        if n == 0:
            return
        with self.lock:
            skip = max(0, n - self.capacity)
            src = block[:, skip:]
            start = (self._total + skip) % self.capacity
            m = src.shape[1]
            first = min(m, self.capacity - start)
            self._buf[:, start:start + first] = src[:, :first]
            if first < m:
                self._buf[:, : m - first] = src[:, first:]
            self._total += n

    def read(self, start: int, stop: int) -> tuple[int, np.ndarray]:
        """读取绝对区间 [start, stop)，自动裁剪到有效范围，返回 (实际起点, 数据拷贝)。"""
        with self.lock:
            a = max(int(start), self.oldest)
            b = min(int(stop), self._total)
            if b <= a:
                return a, np.empty((self.channels, 0), dtype=np.float32)
            i, j = a % self.capacity, (b - 1) % self.capacity + 1
            if i < j:
                return a, self._buf[:, i:j].copy()
            return a, np.concatenate((self._buf[:, i:], self._buf[:, :j]), axis=1)

    def latest(self, n: int) -> tuple[int, np.ndarray]:
        with self.lock:
            return self.read(self._total - n, self._total)
