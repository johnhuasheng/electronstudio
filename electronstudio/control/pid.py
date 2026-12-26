"""离散 PID、被控对象模型与阶跃响应指标。

被控对象以连续状态空间给出，按零阶保持（ZOH）精确离散化，
因此仿真结果不受积分步长误差影响，可与解析解直接对照。
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass

import numpy as np
from scipy.linalg import expm


@dataclass
class PIDParams:
    kp: float = 1.0
    ki: float = 0.0
    kd: float = 0.0
    out_min: float = 0.0
    out_max: float = 100.0
    d_filter: float = 0.1      # 微分低通系数 α：D 滤波时间常数 = α·Kd/Kp，0 表示不滤波

    def validate(self) -> None:
        for n in ("kp", "ki", "kd", "out_min", "out_max", "d_filter"):
            if not np.isfinite(getattr(self, n)):
                raise ValueError(f"{n} 不是有效数值")
        if self.out_min >= self.out_max:
            raise ValueError("输出下限必须小于上限")


class PID:
    """并联式 u = Kp·e + Ki·∫e dt − Kd·d(PV)/dt。

    微分作用在测量值上（避免设定值突变引起的微分冲击）；
    积分抗饱和采用条件积分：输出饱和且误差会加深饱和时停止积分。
    """

    def __init__(self, p: PIDParams, ts: float):
        p.validate()
        self.p, self.ts = p, ts
        self.reset()

    def reset(self) -> None:
        self.i = 0.0
        self.d = 0.0
        self.last_pv: float | None = None

    def step(self, sp: float, pv: float) -> float:
        p, ts = self.p, self.ts
        e = sp - pv
        raw_d = 0.0 if self.last_pv is None else -(pv - self.last_pv) / ts
        self.last_pv = pv
        tf = p.d_filter * p.kd / p.kp if p.kp > 0 else 0.0
        a = ts / (tf + ts)
        self.d += a * (raw_d - self.d)
        i_new = self.i + p.ki * e * ts
        u = p.kp * e + i_new + p.kd * self.d
        if (u > p.out_max and e > 0) or (u < p.out_min and e < 0):
            u = p.kp * e + self.i + p.kd * self.d
        else:
            self.i = i_new
        return min(p.out_max, max(p.out_min, u))


@dataclass(frozen=True)
class PlantSpec:
    key: str
    title: str
    unit: str
    out_unit: str
    tf: str                    # 传递函数说明
    ambient: float             # 输出初值（环境值）
    setpoint: float
    duration: float
    ts: float
    out_min: float
    out_max: float
    pid: tuple[float, float, float]
    note: str


PLANTS: dict[str, PlantSpec] = {s.key: s for s in [
    PlantSpec("motor", "直流电机速度控制", "r/min", "%", "G(s) = 30 / [(0.25s+1)(0.02s+1)]", 0, 1500, 3, 0.01, 0, 100,
              (0.08, 0.35, 0.0008), "输入为 PWM 占空比，输出为转速；含机电与电磁两个时间常数。"),
    PlantSpec("temp", "温度控制（加热炉）", "°C", "%", "G(s) = 1.5·e^(−3s) / (60s+1)", 25, 80, 400, 0.5, 0, 100,
              (8.0, 0.12, 10.0), "一阶惯性加 3 s 纯滞后，环境温度 25 °C；只能加热不能主动制冷。"),
    PlantSpec("position", "位置控制（伺服）", "°", "%", "G(s) = 9 / [s(0.08s+1)]", 0, 90, 3, 0.005, -100, 100,
              (1.2, 0.0, 0.05), "电压到转角含一个积分环节，纯比例控制即可无静差。"),
    PlantSpec("second", "标准二阶系统", "", "", "G(s) = ωn² / (s²+2ζωn·s+ωn²)，ωn=6，ζ=0.4", 0, 1, 5, 0.005, -50, 50,
              (2.0, 6.0, 0.4), "教学用标准二阶环节，便于和解析公式对照。"),
]}


class Plant:
    def __init__(self, key: str, ts: float):
        self.spec = PLANTS[key]
        dead = 0.0
        if key == "motor":
            t1, t2, k = 0.25, 0.02, 30.0
            A = np.array([[-1 / t1, 1 / t1], [0, -1 / t2]])
            B, C = np.array([[0.0], [k / t2]]), np.array([1.0, 0.0])
        elif key == "temp":
            A, B, C, dead = np.array([[-1 / 60]]), np.array([[1.5 / 60]]), np.array([1.0]), 3.0
        elif key == "position":
            A, B, C = np.array([[0, 1.0], [0, -1 / 0.08]]), np.array([[0.0], [9 / 0.08]]), np.array([1.0, 0.0])
        else:
            w, z = 6.0, 0.4
            A, B, C = np.array([[0, 1.0], [-w * w, -2 * z * w]]), np.array([[0.0], [w * w]]), np.array([1.0, 0.0])
        n = A.shape[0]
        M = np.zeros((n + 1, n + 1))
        M[:n, :n], M[:n, n:] = A, B
        E = expm(M * ts)
        self.Ad, self.Bd, self.C = E[:n, :n], E[:n, n], C
        self._delay = deque([0.0] * int(round(dead / ts)))
        self.x = np.zeros(n)

    @property
    def y(self) -> float:
        return float(self.C @ self.x) + self.spec.ambient

    def step(self, u: float) -> float:
        if self._delay:
            self._delay.append(u)
            u = self._delay.popleft()
        self.x = self.Ad @ self.x + self.Bd * u
        return self.y


@dataclass
class SimResult:
    t: np.ndarray
    sp: np.ndarray
    pv: np.ndarray
    out: np.ndarray


def simulate(key: str, p: PIDParams, setpoint: float, duration: float, ts: float,
             noise: float = 0.0, seed: int = 0, disturbance: float = 0.0, dist_time: float = 0.0) -> SimResult:
    """闭环阶跃仿真。noise 为测量噪声标准差；disturbance 为叠加在控制量上的扰动。"""
    if ts <= 0 or duration <= ts:
        raise ValueError("采样周期与仿真时长必须为正，且时长大于周期")
    n = int(round(duration / ts)) + 1
    if n > 500_000:
        raise ValueError("仿真点数过多，请增大采样周期或缩短时长")
    plant, pid = Plant(key, ts), PID(p, ts)
    rng = np.random.default_rng(seed)
    w = rng.normal(0, noise, n) if noise > 0 else np.zeros(n)
    pv, out = np.empty(n), np.empty(n)
    y = plant.y
    for k in range(n):
        pv[k] = y
        out[k] = pid.step(setpoint, y + w[k])
        y = plant.step(out[k] + (disturbance if disturbance and k * ts >= dist_time else 0.0))
    return SimResult(np.arange(n) * ts, np.full(n, float(setpoint)), pv + w, out)


@dataclass
class StepMetrics:
    overshoot: float | None = None       # %
    rise_time: float | None = None       # s，10%→90%
    settling_time: float | None = None   # s，进入并保持在 ±band 内
    steady_error: float | None = None    # 设定值 − 末段均值
    peak: float | None = None
    peak_time: float | None = None
    iae: float | None = None
    notes: tuple[str, ...] = ()


def step_metrics(t: np.ndarray, pv: np.ndarray, setpoint: float, band: float = 0.02) -> StepMetrics:
    """由阶跃响应计算性能指标；数据不足以判断时对应项为 None 并给出原因。"""
    t, pv = np.asarray(t, float), np.asarray(pv, float)
    notes: list[str] = []
    m = StepMetrics()
    if len(t) < 20:
        return StepMetrics(notes=("数据点不足 20 个，无法分析",))
    y0 = float(pv[0])
    step = setpoint - y0
    if abs(step) < 1e-12:
        return StepMetrics(notes=("设定值与初值相同，不构成阶跃",))
    t = t - t[0]
    z = (pv - y0) / step                       # 归一化：0 → 1
    tail = z[int(len(z) * 0.9):]
    e = setpoint - pv
    m.iae = float(np.trapezoid(np.abs(e), t))
    k = int(np.argmax(z))
    m.peak, m.peak_time = float(pv[k]), float(t[k])
    m.overshoot = max(0.0, (float(z[k]) - 1) * 100)

    def cross(level: float) -> float | None:
        idx = np.nonzero(z >= level)[0]
        if not len(idx) or idx[0] == 0:
            return None
        i = idx[0]
        return float(t[i - 1] + (level - z[i - 1]) / (z[i] - z[i - 1]) * (t[i] - t[i - 1]))

    a, b = cross(0.1), cross(0.9)
    if a is not None and b is not None:
        m.rise_time = b - a
    else:
        notes.append("响应未达到目标的 90%，上升时间不可用")
    outside = np.nonzero(np.abs(z - 1) > band)[0]
    if len(outside) == 0:
        m.settling_time = 0.0
    elif outside[-1] < len(z) * 0.95:
        m.settling_time = float(t[outside[-1] + 1])
    else:
        notes.append(f"记录时间内未稳定在 ±{band * 100:g}% 误差带内，调节时间不可用")
    h = len(tail) // 2
    drift = abs(float(tail[h:].mean() - tail[:h].mean())) if h else 1.0
    if float(tail.max() - tail.min()) <= max(4 * band, 0.05) and drift < 0.01:
        m.steady_error = float(setpoint - pv[int(len(pv) * 0.9):].mean())
    else:
        notes.append("末段仍在变化，稳态误差不可用")
    m.notes = tuple(notes)
    return m
