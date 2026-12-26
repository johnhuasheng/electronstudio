"""频谱分析。

归一化约定（N 点，窗 w，X = FFT(x·w)）：
- 幅度谱 |X| / Σw，单边谱除直流与奈奎斯特外乘 2，单位为信号单位（峰值）。Σw 即相干增益 × N，
  因此落在谱线上的正弦幅值与窗无关；
- 功率谱密度 |X|² / (fs·Σw²)，单边乘 2，单位 V²/Hz，对频率积分等于信号均方值；
- 谐波与噪声功率在主瓣宽度内按 Σ|X|²/(N·Σw²) 能量求和，频率未落在谱线上时也准确。
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from scipy.signal import get_window

WINDOWS = {"boxcar": "矩形窗", "hann": "Hann 窗", "hamming": "Hamming 窗", "blackman": "Blackman 窗", "flattop": "Flat Top 窗"}
LOBE = {"boxcar": 1, "hann": 2, "hamming": 2, "blackman": 3, "flattop": 5}       # 主瓣半宽（谱线）
_cache: dict[tuple[str, int], np.ndarray] = {}


def window(name: str, n: int) -> np.ndarray:
    if name not in WINDOWS:
        raise ValueError(f"未知窗函数：{name}")
    k = (name, n)
    if k not in _cache:
        if len(_cache) > 24:
            _cache.clear()
        _cache[k] = get_window(name, n, fftbins=True)
    return _cache[k]


def window_info(name: str, n: int = 4096) -> dict[str, float]:
    w = window(name, n)
    cg = w.mean()
    return {"相干增益": float(cg), "等效噪声带宽(谱线)": float(n * (w * w).sum() / w.sum() ** 2)}


@dataclass
class Spectrum:
    f: np.ndarray
    amp: np.ndarray                 # 幅值（峰值）；双边谱为 |c_k|
    phase: np.ndarray               # 度；幅度过低处为 NaN
    psd: np.ndarray                 # V²/Hz
    df: float
    fs: float
    n: int
    window: str
    two_sided: bool = False
    mean: float = 0.0


def spectrum(x: np.ndarray, fs: float, win: str = "hann", two_sided: bool = False, detrend: bool = False, nfft: int = 0) -> Spectrum:
    """单帧频谱。nfft>N 时补零，只加密谱线，不提高分辨率。"""
    x = np.asarray(x, dtype=np.float64)
    n = x.size
    if n < 8:
        raise ValueError("数据点不足 8 个")
    if fs <= 0:
        raise ValueError("采样率必须为正")
    if not np.isfinite(x).all():
        raise ValueError("数据中含有缺失值，无法做 FFT")
    m = float(x.mean())
    w = window(win, n)
    L = max(n, nfft)
    y = (x - m if detrend else x) * w
    if two_sided:
        X = np.fft.fftshift(np.fft.fft(y, L))
        f = np.fft.fftshift(np.fft.fftfreq(L, 1 / fs))
        k = 1.0
    else:
        X, f = np.fft.rfft(y, L), np.fft.rfftfreq(L, 1 / fs)
        k = np.full(f.size, 2.0)
        k[0] = 1.0
        if L % 2 == 0:
            k[-1] = 1.0
    mag = np.abs(X)
    amp = mag / w.sum() * k
    psd = mag ** 2 / (fs * (w * w).sum()) * k
    ph = np.degrees(np.angle(X))
    ph = np.where(amp > max(amp.max() * 1e-3, 1e-15), ph, np.nan)     # 低于 −60 dB 的谱线相位没有意义
    return Spectrum(f, amp, ph, psd, fs / L, fs, n, win, two_sided, m)


def welch(x: np.ndarray, fs: float, win: str, nseg: int, overlap: float = 0.5) -> tuple[np.ndarray, np.ndarray, int]:
    """分段平均功率谱密度 → (频率, PSD, 平均段数)。"""
    x = np.asarray(x, float)
    nseg = min(nseg, x.size)
    step = max(1, int(nseg * (1 - overlap)))
    acc, k = 0.0, 0
    for i in range(0, x.size - nseg + 1, step):
        s = spectrum(x[i:i + nseg], fs, win)
        acc, k = acc + s.psd, k + 1
    return s.f, acc / k, k


@dataclass
class Harmonic:
    order: int
    freq: float
    amp: float | None               # 峰值
    rel_db: float | None            # 相对基波 dBc
    percent: float | None
    note: str = ""


@dataclass
class HarmonicResult:
    ok: bool = False
    reason: str = ""
    f0: float | None = None
    a0: float | None = None         # 基波峰值
    phase0: float | None = None
    harmonics: list[Harmonic] = field(default_factory=list)
    thd: float | None = None        # %
    thd_db: float | None = None
    snr: float | None = None        # dB，不含谐波
    sinad: float | None = None
    enob: float | None = None
    sfdr: float | None = None
    notes: list[str] = field(default_factory=list)


def _residual_power(x: np.ndarray, fs: float, f0: float, orders: list[int]) -> tuple[float, float]:
    """用 f0 的若干次谐波对 x 做最小二乘拟合并迭代修正 f0，返回 (修正后的频率, 残差均方)。"""
    x = x[:65536]                                                 # 残差估计用 64k 点已足够，控制耗时
    n = x.size
    t = (np.arange(n) - (n - 1) / 2) / fs                          # 以中点为原点，降低频率与相位的耦合
    f, best = f0, (f0, np.inf)
    for _ in range(6):
        cols = [np.ones(n)]
        for h in orders:
            a = 2 * np.pi * h * f * t
            cols += [np.cos(a), np.sin(a)]
        A = np.stack(cols, axis=1)
        c, *_ = np.linalg.lstsq(A.T @ A, A.T @ x, rcond=None)
        res = x - A @ c
        pw = float(np.mean(res * res)) * n / max(1, n - A.shape[1])
        if pw < best[1]:
            best = (f, pw)
        # 对频率的导数方向做一步 Gauss-Newton
        d = np.zeros(n)
        for i, h in enumerate(orders):
            d += 2 * np.pi * h * t * (-c[1 + 2 * i] * A[:, 2 + 2 * i] + c[2 + 2 * i] * A[:, 1 + 2 * i])
        d -= A @ np.linalg.lstsq(A.T @ A, A.T @ d, rcond=None)[0]
        dd = float(d @ d)
        step = float(d @ res) / dd if dd > 0 else 0.0
        if abs(step) > fs / n:
            break
        f += step
        if abs(step) < 1e-10 * f:
            break
    return best


def analyze_harmonics(x: np.ndarray, fs: float, win: str = "hann", orders: int = 10, f_hint: float = 0.0) -> HarmonicResult:
    """基波、谐波、THD、SNR。单频周期信号有效；条件不满足时 ok=False 并说明原因。

    THD = sqrt(ΣV_h²)/V_1，h = 2…orders 且低于奈奎斯特频率；
    SNR = 基波功率 / 残差功率。残差由正弦最小二乘拟合（IEEE 1057 思路）扣除直流、基波和
    谐波后得到，不受窗函数旁瓣泄漏限制。
    """
    r = HarmonicResult()
    x = np.asarray(x, float)
    n = x.size
    if n < 64:
        r.reason = "数据点不足 64 个"
        return r
    if not np.isfinite(x).all():
        r.reason = "数据中含有缺失值"
        return r
    x = x - x.mean()
    ac = float(np.mean(x * x))
    if ac < 1e-24:
        r.reason = "没有交流分量"
        return r
    w = window(win, n)
    P = np.abs(np.fft.rfft(x * w)) ** 2 / (n * (w * w).sum())     # 每条谱线的功率
    P[1:] *= 2
    if n % 2 == 0:
        P[-1] /= 2
    df, hw = fs / n, LOBE[win] + 1
    lo = LOBE[win] + 1
    if f_hint > 0:
        c = int(round(f_hint / df))
        a, b = max(lo, int(c * 0.9) - 2), min(P.size, int(c * 1.1) + 3)
        if a >= b:
            r.reason = "指定的基波频率超出分析范围"
            return r
        k0 = a + int(P[a:b].argmax())
    else:
        k0 = lo + int(P[lo:].argmax())
    if k0 <= 2 * hw:
        r.reason = f"基波周期数不足（约 {k0} 个），请增加 FFT 点数或降低采样率"
        return r
    if k0 + hw >= P.size:
        r.reason = "最强谱线贴近奈奎斯特频率，采样率不足"
        return r

    def band(k: int) -> tuple[int, int]:
        return max(0, k - hw), min(P.size, k + hw + 1)

    def refine(k: int) -> float:
        """Hann 类窗下用能量重心估计真实频率（单位：谱线）。"""
        a, b = band(k)
        s = P[a:b]
        return float((np.arange(a, b) * s).sum() / s.sum())
    a, b = band(k0)
    p1 = float(P[a:b].sum())
    if p1 < 0.2 * P[lo:].sum() or P[k0] < 30 * np.median(P[1:]):
        r.reason = "没有明显的单一主频（宽带噪声或多频信号），谐波分析不适用"
        return r
    kf = refine(k0)
    r.ok, r.f0, r.a0 = True, kf * df, float(np.sqrt(2 * p1))
    t = np.arange(n) / fs
    e = np.exp(-2j * np.pi * r.f0 * t)
    r.phase0 = float((np.degrees(np.angle((x * w * e).sum())) + 90 + 180) % 360 - 180)      # 以 sin 为基准
    used = np.zeros(P.size, bool)
    used[:lo] = True
    used[a:b] = True
    r.harmonics.append(Harmonic(1, r.f0, r.a0, 0.0, 100.0))
    ph = 0.0
    med = float(np.median(P[1:]))
    for h in range(2, orders + 1):
        fh = h * r.f0
        kh = int(round(h * kf))
        if kh + hw >= P.size:
            r.harmonics.append(Harmonic(h, fh, None, None, None, "高于奈奎斯特频率，无法测量"))
            continue
        a, b = band(kh)
        if used[a:b].any():
            r.harmonics.append(Harmonic(h, fh, None, None, None, "与相邻谱线重叠，分辨率不足"))
            continue
        used[a:b] = True
        pk = max(0.0, float(P[a:b].sum()) - med * (b - a))        # 扣除噪声底
        ph += pk
        amp = float(np.sqrt(2 * pk))
        rel = 10 * np.log10(pk / p1) if pk > 0 else None
        r.harmonics.append(Harmonic(h, fh, amp, None if rel is None else float(rel), amp / r.a0 * 100,
                                    "" if pk > 6 * med * (b - a) else "接近噪声底"))
    if len([h for h in r.harmonics if h.order > 1 and h.amp is not None]) == 0:
        r.notes.append("奈奎斯特频率以内没有可测谐波，THD 不可用")
    else:
        r.thd = float(np.sqrt(ph / p1) * 100)
        r.thd_db = float(10 * np.log10(ph / p1)) if ph > 0 else None
        lost = [h.order for h in r.harmonics if h.amp is None]
        if lost:
            r.notes.append(f"第 {lost[0]} 次及以上谐波未计入 THD")
    orders_in = [h.order for h in r.harmonics if h.amp is not None]
    f_fit, pn = _residual_power(x, fs, r.f0, orders_in)
    r.f0 = f_fit
    if pn > 1e-30 * p1:
        r.snr = float(10 * np.log10(p1 / pn))
        r.sinad = float(10 * np.log10(p1 / (pn + ph)))
        r.enob = (r.sinad - 1.76) / 6.02
    if P.size > 8 * hw:                                           # SFDR：先扣除直流与基波再找最大杂散，避免把窗泄漏当成杂散
        t = (np.arange(n) - (n - 1) / 2) / fs
        A = np.stack([np.ones(n), np.cos(2 * np.pi * f_fit * t), np.sin(2 * np.pi * f_fit * t)], axis=1)
        res = x - A @ np.linalg.lstsq(A.T @ A, A.T @ x, rcond=None)[0]
        q = 2 * np.abs(np.fft.rfft(res * w)) ** 2 / w.sum() ** 2
        spur, a1 = float(q[1:].max()), 2 * float((A[:, 1:] @ np.linalg.lstsq(A.T @ A, A.T @ x, rcond=None)[0][1:]).var()) / 2
        if spur > 1e-24 * a1:
            r.sfdr = float(10 * np.log10(a1 / spur))
    r.notes.append("若信号含高于奈奎斯特频率的分量，会折叠到带内并计入结果；硬件端应有抗混叠滤波")
    return r


def stft(x: np.ndarray, fs: float, win: str, nseg: int, overlap: float = 0.75, max_cols: int = 2000):
    """短时傅里叶变换 → (时间, 频率, 幅度[频率, 时间])。列数过多时自动增大步长。"""
    x = np.asarray(x, float)
    if x.size < nseg:
        raise ValueError("数据长度小于窗长")
    step = max(1, int(round(nseg * (1 - overlap))))
    if (x.size - nseg) // step + 1 > max_cols:
        step = -(-(x.size - nseg) // (max_cols - 1))
    s = np.lib.stride_tricks.sliding_window_view(x, nseg)[::step]
    w = window(win, nseg)
    A = np.abs(np.fft.rfft(s * w, axis=1)) / w.sum()
    A[:, 1:] *= 2
    if nseg % 2 == 0:
        A[:, -1] /= 2
    t = (np.arange(A.shape[0]) * step + nseg / 2) / fs
    return t, np.fft.rfftfreq(nseg, 1 / fs), A.T


def to_db(a: np.ndarray, ref: float = 1.0, floor: float = -200.0) -> np.ndarray:
    with np.errstate(divide="ignore"):
        return np.maximum(20 * np.log10(np.asarray(a) / ref), floor)


def alias_of(f: float, fs: float) -> float:
    """频率 f 以 fs 采样后出现的位置。"""
    return abs(f - round(f / fs) * fs)
