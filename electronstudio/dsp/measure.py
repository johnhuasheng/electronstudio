"""示波器自动测量。

设计原则：每个量要么可靠，要么为 ``None`` 并附原因。绝不返回看似合理的错误数。
判据（可在说明书“测量可靠性”一节查到）：
- 周期类：至少 2 个完整周期，周期离散度 < 15 %，每周期 ≥ 5 点；
- 占空比：每周期 ≥ 20 点；
- 上升/下降时间：10 %–90 % 沿上至少落 2 个采样点，否则只能说“小于若干”；
- 相位差：两通道频率一致（±1 %），且均可靠；
- 时间轴不可信（未设置 ADC 采样率）时，所有时间量不可用。
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .trigger import schmitt_edges

NAMES = {
    "max": "最大值", "min": "最小值", "mean": "平均值", "vpp": "峰峰值", "rms": "有效值", "acrms": "交流有效值",
    "freq": "频率", "period": "周期", "duty": "占空比", "rise": "上升时间", "fall": "下降时间", "phase": "相位差",
    "top": "顶端值", "base": "底端值", "count": "周期数",
}
TIME_KEYS = ("freq", "period", "duty", "rise", "fall", "phase", "count")
MIN_PTS_PER_PERIOD = 5
MIN_PTS_DUTY = 20


@dataclass
class Measurement:
    values: dict[str, float | None] = field(default_factory=dict)
    why: dict[str, str] = field(default_factory=dict)
    rising: np.ndarray = field(default_factory=lambda: np.empty(0))
    falling: np.ndarray = field(default_factory=lambda: np.empty(0))

    def no(self, keys, reason: str) -> None:
        for k in ([keys] if isinstance(keys, str) else keys):
            self.values[k] = None
            self.why[k] = reason


def top_base(x: np.ndarray) -> tuple[float, float]:
    """直方图法求顶端/底端值（IEEE 181 思路）；无明显平台时退化为最大/最小值。"""
    lo, hi = float(x.min()), float(x.max())
    if hi <= lo:
        return hi, lo
    h, e = np.histogram(x, bins=100, range=(lo, hi))
    n = x.size

    def plateau(seg: slice, default: float) -> float:
        hh = h[seg]
        k = int(hh.argmax())
        a, b = max(0, k - 1), min(len(hh), k + 2)
        # 平台判据：众数附近 3 % 高度内聚集了该半区 40 % 以上的点
        if hh[a:b].sum() >= 0.4 * hh.sum() and hh.sum() > 0.05 * n:
            s0 = seg.start
            return float(x[(x >= e[s0 + a]) & (x <= e[s0 + b])].mean())
        return default
    return plateau(slice(60, 100), hi), plateau(slice(0, 40), lo)


def _noise_sigma(x: np.ndarray) -> float:
    """用二阶差分的中位数估计宽带噪声，对平滑信号和阶跃都不敏感。"""
    if x.size < 8:
        return 0.0
    d = x[2:] - 2 * x[1:-1] + x[:-2]
    return float(np.median(np.abs(d)) / 0.6745 / np.sqrt(6))


def _too_fast(x: np.ndarray) -> str:
    """能量集中在接近奈奎斯特频率处时返回原因，否则返回空串。

    正弦的二阶差分与自身有效值之比为 4·sin²(π·f/fs)，每周期 5 点时为 1.38。
    迟滞比较在这种信号上会漏掉翻转，从而给出偏低的假频率，因此必须先排除。
    """
    d = x[2:] - 2 * x[1:-1] + x[:-2]
    s = x.std()
    if d.size < 8 or s == 0 or np.sqrt(np.mean(d * d)) < 1.35 * s:
        return ""
    y = x[:4096] - x[:4096].mean()
    p = np.abs(np.fft.rfft(y * np.hanning(y.size))) ** 2
    k = int(p.argmax())
    if p[max(0, k - 2):k + 3].sum() > 0.4 * p.sum() and k > 0:
        return f"采样不足：每周期仅约 {y.size / k:.1f} 点（需 ≥{MIN_PTS_PER_PERIOD}），且可能存在混叠"
    return "噪声占主导或脉冲过窄，无法可靠识别周期"


def measure(x: np.ndarray, fs: float, time_ok: bool = True) -> Measurement:
    m = Measurement()
    x = np.asarray(x, dtype=np.float64)
    if np.isnan(x).any():
        x = x[np.isfinite(x)]
        time_ok = False
        nan_reason = "数据中有缺失值"
    else:
        nan_reason = "未设置 ADC 采样率，时间轴仅按到达时间估计"
    if x.size < 2:
        m.no(NAMES, "数据不足")
        return m
    v = m.values
    v["max"], v["min"] = float(x.max()), float(x.min())
    v["mean"], v["vpp"] = float(x.mean()), float(x.max() - x.min())
    v["rms"] = float(np.sqrt(np.mean(x * x)))
    v["acrms"] = float(x.std())
    top, base = top_base(x)
    v["top"], v["base"] = top, base
    m.no("phase", "需要选择参考通道")
    if not time_ok or fs <= 0:
        m.no(TIME_KEYS, nan_reason)
        return m
    amp = top - base
    sigma = _noise_sigma(x)
    if amp <= 0 or amp < 1e-6 * max(abs(top), abs(base), 1e-30):
        m.no(TIME_KEYS, "直流信号，无周期")
        return m
    hyst = max(0.2 * amp, min(6 * sigma, 0.6 * amp))
    up, dn, _ = schmitt_edges(x, (top + base) / 2, hyst)
    m.rising, m.falling = up, dn
    e = up if up.size >= dn.size else dn
    why = _too_fast(x)
    if why:
        m.no(TIME_KEYS, why)
        return m
    if e.size < 3:
        m.no(("freq", "period", "duty", "count"), "屏幕内不足 2 个完整周期，请增大时基")
    else:
        p = np.diff(e)
        per = float((e[-1] - e[0]) / (e.size - 1))
        if per < MIN_PTS_PER_PERIOD:
            m.no(("freq", "period", "duty", "count"), f"采样不足：每周期仅 {per:.1f} 点（需 ≥{MIN_PTS_PER_PERIOD}）")
        elif p.std() > 0.15 * per + 0.5:
            m.no(("freq", "period", "duty", "count"), "信号非周期或含多个频率分量，周期不稳定")
        else:
            v["period"], v["freq"], v["count"] = per / fs, fs / per, float(e.size - 1)
            a, b = int(np.ceil(e[0])), int(np.floor(e[-1])) + 1
            seg = x[a:b]                      # 平均值/有效值按整周期计算，避免截断误差
            if seg.size >= 2 * MIN_PTS_PER_PERIOD:
                v["mean"] = float(seg.mean())
                v["rms"] = float(np.sqrt(np.mean(seg * seg)))
                v["acrms"] = float(seg.std())
            if per < MIN_PTS_DUTY:
                m.no("duty", f"每周期仅 {per:.1f} 点，占空比分辨率不足（需 ≥{MIN_PTS_DUTY}）")
            else:
                k = np.searchsorted(dn, up)
                ok = k < dn.size
                hi = dn[k[ok]] - up[ok]
                hi = hi[hi < per * 1.05]
                if len(hi) >= 2:
                    v["duty"] = float(np.mean(hi) / per * 100)
                else:
                    m.no("duty", "有效高电平脉冲不足")
    for k in ("mean", "base", "top"):         # 相对峰值小于百万分之一的残差视为 0
        if v.get(k) is not None and abs(v[k]) < 1e-6 * max(abs(v["max"]), abs(v["min"])):
            v[k] = 0.0
    for key, edges, rising in (("rise", up, True), ("fall", dn, False)):
        t, reason = _transition(x, edges, top, base, rising, fs)
        if t is None:
            m.no(key, reason)
        else:
            v[key] = t
    return m


def _transition(x, edges, top, base, rising, fs):
    if edges.size == 0:
        return None, "屏幕内没有完整的" + ("上升沿" if rising else "下降沿")
    amp = top - base
    y = (x - base) / amp if rising else (top - x) / amp      # 统一成上升沿
    out, coarse = [], 0
    if edges.size > 16:                       # 均匀取 16 个沿求中位数
        edges = edges[np.linspace(0, edges.size - 1, 16).astype(int)]
    low, high = np.nonzero(y <= 0.1)[0], np.nonzero(y >= 0.9)[0]
    ia = np.searchsorted(low, np.floor(edges), side="right") - 1
    ib = np.searchsorted(high, np.floor(edges) + 1)
    for j in range(edges.size):
        if ia[j] < 0 or ib[j] >= high.size:
            continue
        a, b = int(low[ia[j]]), int(high[ib[j]])
        seg = y[a:b + 1]
        inside = int(((seg > 0.1) & (seg < 0.9)).sum())
        if inside < 2:
            coarse += 1
            continue
        lo = a + int(np.nonzero(seg <= 0.1)[0][-1])
        hi = a + int(np.nonzero(seg >= 0.9)[0][0])
        if hi <= lo:
            continue
        t10 = lo + (0.1 - y[lo]) / (y[lo + 1] - y[lo])
        t90 = hi - 1 + (0.9 - y[hi - 1]) / (y[hi] - y[hi - 1])
        out.append(t90 - t10)
    if coarse and coarse >= len(out):
        return None, f"沿过快：短于 {2e6 / fs:.3g} µs，采样率不足以测量"
    if not out:
        return None, "没有完整的 10 %–90 % 过渡沿"
    return float(np.median(out) / fs), ""


def phase(ref: np.ndarray, x: np.ndarray, fs: float, mref: Measurement, mx: Measurement) -> tuple[float | None, str]:
    """x 相对 ref 的相位差（°，超前为正，范围 ±180）。

    取整周期做单频 DFT，比较基波相角，因此对直流偏置与谐波不敏感。
    """
    f1, f2 = mref.values.get("freq"), mx.values.get("freq")
    if not f1 or not f2:
        return None, "两通道频率均可靠时才能计算相位差"
    if abs(f1 - f2) > 0.01 * f1:
        return None, "两通道频率不一致"
    e = mref.rising if mref.rising.size >= mref.falling.size else mref.falling
    a, b = int(np.round(e[0])), int(np.round(e[-1]))
    f = (e.size - 1) / (e[-1] - e[0])
    k = np.arange(a, min(b, x.size, ref.size))
    if k.size < 2 * MIN_PTS_PER_PERIOD:
        return None, "数据不足"
    w = np.exp(-2j * np.pi * f * k)
    r, s = np.asarray(ref, float)[k], np.asarray(x, float)[k]
    R, S = ((r - r.mean()) * w).sum(), ((s - s.mean()) * w).sum()
    if abs(R) == 0 or abs(S) == 0:
        return None, "基波分量为零"
    return float(np.degrees(np.angle(S / R))), ""
