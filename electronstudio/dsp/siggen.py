"""信号合成：波形定义、数学表达式、各种导出格式。全部为软件计算结果。"""
from __future__ import annotations

import ast
from dataclasses import asdict, dataclass, field

import numpy as np

SHAPES = {"sine": "正弦波", "square": "方波", "triangle": "三角波", "saw": "锯齿波", "pwm": "PWM 波", "pulse": "脉冲信号",
          "noise": "白噪声", "sweep": "扫频信号", "multi": "多频叠加", "expr": "自定义表达式", "dc": "直流"}


@dataclass
class Signal:
    shape: str = "sine"
    freq: float = 1000.0
    amp: float = 1.0            # 峰值幅度（峰峰值的一半）；PWM/脉冲的高低电平为 偏置±幅值
    offset: float = 0.0
    phase: float = 0.0          # 度
    duty: float = 50.0          # %
    noise: float = 0.0          # 叠加白噪声标准差
    f_end: float = 5000.0       # 扫频终止频率
    sweep_time: float = 0.1
    log_sweep: bool = False
    width: float = 1e-4         # 脉冲宽度 s
    edge: float = 0.0           # 脉冲/PWM 上升下降时间 s（0–100 %）
    tones: list = field(default_factory=lambda: [[1000.0, 1.0, 0.0], [3000.0, 0.333, 0.0]])  # [频率, 幅值, 相位°]
    expr: str = "sin(2*pi*f*t) * exp(-20*t)"

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Signal":
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})

    def max_freq(self) -> float:
        """用于混叠提示的最高基频分量。"""
        if self.shape == "sweep":
            return max(self.freq, self.f_end)
        if self.shape == "multi":
            return max((t[0] for t in self.tones if t[1]), default=0.0)
        return 0.0 if self.shape in ("dc", "noise", "expr") else self.freq


_FUNCS = {n: getattr(np, n) for n in ("sin", "cos", "tan", "exp", "sqrt", "abs", "tanh", "sinh", "cosh", "floor", "ceil",
                                      "sign", "arctan", "arcsin", "arccos", "log10", "log2", "sinc", "where", "minimum", "maximum", "mod")}
_FUNCS.update(ln=np.log, log=np.log, atan=np.arctan, asin=np.arcsin, acos=np.arccos, min=np.minimum, max=np.maximum,
              square=lambda p: np.where(np.mod(p, 2 * np.pi) < np.pi, 1.0, -1.0),
              saw=lambda p: 2 * np.mod(p / (2 * np.pi), 1) - 1,
              step=lambda p: np.where(np.asarray(p) >= 0, 1.0, 0.0))
_OK = (ast.Expression, ast.BinOp, ast.UnaryOp, ast.Call, ast.Name, ast.Constant, ast.Load, ast.Add, ast.Sub, ast.Mult, ast.Div,
       ast.Pow, ast.Mod, ast.USub, ast.UAdd, ast.Compare, ast.Lt, ast.Gt, ast.LtE, ast.GtE, ast.Eq, ast.NotEq)


def eval_expr(expr: str, variables: dict) -> np.ndarray:
    """安全求值：只允许算术、比较和白名单函数；``^`` 视为乘方。"""
    if len(expr) > 1000:
        raise ValueError("表达式过长")
    try:
        tree = ast.parse(expr.strip().replace("^", "**"), mode="eval")
    except SyntaxError:
        raise ValueError("表达式语法错误") from None
    names = {**_FUNCS, "pi": np.pi, "e": np.e, **variables}

    def ev(n):
        if not isinstance(n, _OK):
            raise ValueError(f"不支持的语法：{type(n).__name__}")
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.Constant):
            if not isinstance(n.value, (int, float)) or isinstance(n.value, bool):
                raise ValueError("只允许数值常量")
            return float(n.value)
        if isinstance(n, ast.Name):
            if n.id not in names or callable(names[n.id]):
                raise ValueError(f"未知变量：{n.id}")
            return names[n.id]
        if isinstance(n, ast.Call):
            if not isinstance(n.func, ast.Name) or not callable(names.get(n.func.id)) or n.keywords:
                raise ValueError("未知函数：" + getattr(n.func, "id", "?"))
            return names[n.func.id](*[ev(a) for a in n.args])
        if isinstance(n, ast.UnaryOp):
            v = ev(n.operand)
            return -v if isinstance(n.op, ast.USub) else v
        if isinstance(n, ast.Compare):
            if len(n.ops) != 1:
                raise ValueError("不支持连续比较")
            a, b = ev(n.left), ev(n.comparators[0])
            f = {ast.Lt: np.less, ast.Gt: np.greater, ast.LtE: np.less_equal, ast.GtE: np.greater_equal,
                 ast.Eq: np.equal, ast.NotEq: np.not_equal}[type(n.ops[0])]
            return np.asarray(f(a, b), dtype=float)
        a, b = ev(n.left), ev(n.right)
        f = {ast.Add: np.add, ast.Sub: np.subtract, ast.Mult: np.multiply, ast.Div: np.divide,
             ast.Pow: np.power, ast.Mod: np.mod}[type(n.op)]
        return f(a, b)
    with np.errstate(all="ignore"):
        try:
            r = ev(tree)
        except TypeError:
            raise ValueError("函数参数个数错误") from None
    return np.asarray(r, dtype=np.float64)


def synth(sig: Signal, t: np.ndarray, rng: np.random.Generator | None = None) -> np.ndarray:
    """在时刻 t 上求值；对同一时间轴分块调用结果连续。"""
    s, t = sig, np.asarray(t, dtype=np.float64)
    ph = s.phase / 360.0
    cyc = np.mod(s.freq * t + ph, 1.0)
    d = min(100.0, max(0.0, s.duty)) / 100
    if s.shape == "sine":
        y = np.sin(2 * np.pi * (s.freq * t + ph))
    elif s.shape == "square":
        y = np.where(cyc < d, 1.0, -1.0)
    elif s.shape == "triangle":                     # duty 作为对称度，50% 为标准三角波
        d = min(max(d, 1e-9), 1 - 1e-9)
        c = np.mod(cyc + d / 2, 1.0)                # 相位 0 处从零点上升，与正弦对齐
        y = np.where(c < d, 2 * c / d - 1, 1 - 2 * (c - d) / (1 - d))
    elif s.shape == "saw":
        y = 2 * np.mod(cyc + 0.5, 1.0) - 1
    elif s.shape in ("pwm", "pulse"):
        w = d if s.shape == "pwm" else min(1.0, s.width * s.freq)
        e = s.edge * s.freq
        if e <= 0:
            y = np.where(cyc < w, 1.0, -1.0)
        else:
            up = np.clip(cyc / e, 0, 1)
            y = 2 * np.where(cyc < w, up, np.clip(1 - (cyc - w) / e, 0, 1)) - 1
    elif s.shape == "noise":
        y = (rng or np.random.default_rng()).normal(0, 1, t.shape)
    elif s.shape == "sweep":
        T = max(s.sweep_time, 1e-9)
        tt = np.mod(t, T)
        if s.log_sweep:
            if s.freq <= 0 or s.f_end <= 0:
                raise ValueError("对数扫频要求起止频率为正")
            k = np.log(s.f_end / s.freq) / T
            c = s.freq * tt if abs(k) < 1e-15 else s.freq * (np.exp(k * tt) - 1) / k
        else:
            c = s.freq * tt + (s.f_end - s.freq) * tt * tt / (2 * T)
        y = np.sin(2 * np.pi * (c + ph))
    elif s.shape == "multi":
        y = np.zeros_like(t)
        for f, a, p in s.tones:
            y += a * np.sin(2 * np.pi * f * t + np.radians(p))
    elif s.shape == "expr":
        y = np.broadcast_to(eval_expr(s.expr, {"t": t, "f": s.freq, "A": s.amp, "phi": np.radians(s.phase)}), t.shape)
    elif s.shape == "dc":
        y = np.zeros_like(t)
    else:
        raise ValueError(f"未知波形：{s.shape}")
    y = y * s.amp + s.offset
    if s.noise > 0:
        y = y + (rng or np.random.default_rng()).normal(0, s.noise, t.shape)
    return y


def generate(sig: Signal, fs: float, duration: float, max_points: int = 20_000_000) -> tuple[np.ndarray, np.ndarray]:
    if fs <= 0 or duration <= 0:
        raise ValueError("采样率和持续时间必须为正")
    n = int(round(fs * duration))
    if n < 1:
        raise ValueError("持续时间不足一个采样点")
    if n > max_points:
        raise ValueError(f"点数 {n} 过多（上限 {max_points}）")
    t = np.arange(n) / fs
    return t, synth(sig, t, np.random.default_rng(1))


def one_period_codes(sig: Signal, points: int, bits: int, vref: float, right_align: bool = True) -> tuple[np.ndarray, int]:
    """DAC 查找表：把一个周期映射为 DAC 码值。返回 (码值, 被限幅的点数)。

    码值 = round(V / Vref × (2^bits − 1))，超出 0…满量程的点限幅并计数。
    """
    if not 2 <= points <= 65536:
        raise ValueError("点数范围 2–65536")
    if vref <= 0:
        raise ValueError("Vref 必须为正")
    T = sig.sweep_time if sig.shape == "sweep" else 1 / sig.freq if sig.freq > 0 else 1.0
    v = synth(sig, np.arange(points) * T / points, np.random.default_rng(1))
    full = (1 << bits) - 1
    c = np.rint(v / vref * full)
    if not np.isfinite(c).all():
        raise ValueError("波形含无效值（NaN/Inf），无法生成查找表")
    clipped = int(((c < 0) | (c > full)).sum())
    c = np.clip(c, 0, full).astype(np.int64)
    return (c if right_align else c << 4), clipped


def _fmt_rows(vals, per: int, f) -> str:
    return ",\n".join("    " + ", ".join(f(v) for v in vals[i:i + per]) for i in range(0, len(vals), per))


def to_c_array(vals: np.ndarray, name: str, comment: str) -> str:
    if np.issubdtype(np.asarray(vals).dtype, np.integer):
        ty, f, per = ("uint16_t" if vals.max() < 65536 else "uint32_t"), (lambda v: f"{int(v):5d}"), 12
    else:
        ty, f, per = "float", (lambda v: f"{float(v):.7g}" + ("f" if any(c in f"{float(v):.7g}" for c in ".e") else ".0f")), 8
    up = name.upper()
    return (f"/* {comment} */\n#include <stdint.h>\n\n#define {up}_LEN {len(vals)}u\n\n"
            f"const {ty} {name}[{up}_LEN] = {{\n{_fmt_rows(vals, per, f)}\n}};\n")


def to_py_array(vals: np.ndarray, name: str, fs: float, comment: str) -> str:
    return (f"# {comment}\nimport numpy as np\n\n{name}_fs = {fs!r}\n{name} = np.array([\n"
            f"{_fmt_rows(vals, 8, lambda v: repr(float(v)))}\n])\n")


def stm32_dac_source(codes: np.ndarray, freq: float, tim_clk: float, name: str, comment: str) -> tuple[str, float]:
    """生成 HAL 查找表与定时器触发 DMA 配置。返回 (代码, 实际输出频率)。"""
    from ..embedded.stm32 import timer_for_rate
    rate = freq * len(codes)
    psc, arr, real = timer_for_rate(tim_clk, rate, 16)
    actual = real / len(codes)
    table = to_c_array(codes, name, comment)
    up = name.upper()
    return table + f"""
/* DAC 通道1（PA4）+ TIM6 触发 + DMA 循环输出（以 STM32F103 HAL 为例）
 * 定时器时钟 {tim_clk / 1e6:g} MHz，PSC={psc}，ARR={arr}
 * 实际更新率 {real:.6g} Hz，实际输出频率 {actual:.6g} Hz（目标 {freq:g} Hz）
 * CubeMX：DAC Trigger = TIM6 TRGO，DMA = Circular / Half Word，TIM6 TRGO = Update Event */
extern DAC_HandleTypeDef hdac;
extern TIM_HandleTypeDef htim6;

void {name}_start(void)
{{
    __HAL_TIM_SET_PRESCALER(&htim6, {psc}u);
    __HAL_TIM_SET_AUTORELOAD(&htim6, {arr}u);
    HAL_DAC_Start_DMA(&hdac, DAC_CHANNEL_1, (uint32_t *){name}, {up}_LEN, DAC_ALIGN_12B_R);
    HAL_TIM_Base_Start(&htim6);
}}
""", actual
