"""模拟电子计算器。"""
from __future__ import annotations

import numpy as np

from ..core.units import fmt
from .engine import Calc, Ctx, Input

CAT = "模拟电子"
OUT: list[Calc] = []
PI2 = 2 * np.pi


def add(*a, **k) -> None:
    OUT.append(Calc(*a, **k))


VCC = Input("Vcc", "运放电源 ±Vcc", 12.0, "V", sym="V_{CC}")
GBW = Input("GBW", "增益带宽积 GBW", 1e6, "Hz")
OPA_NOTES = ["按理想运放推导（虚短、虚断），仅在线性区成立。", "实际输出摆幅低于电源电压，普通运放（如 LM358）距正电源约 1.5 V，轨到轨运放接近电源。",
             "闭环带宽约为 GBW 除以噪声增益，信号频率应远低于该值。"]


def _transfer(c: Ctx, k: float, u: float, off: float = 0.0, name: str = "Ui"):
    v = c["Vcc"]
    m = max(abs(u) * 1.5, 1.3 * v / max(abs(k), 1e-9))
    x = np.linspace(-m, m, 401)
    c.curve(f"{name} (V)", "Uo (V)", "V", "V", [("传输特性（限幅于 ±Vcc）", x, np.clip(k * x + off, -v, v))], marks=[(u, float(np.clip(k * u + off, -v, v)), "工作点")], title="传输特性")
    if abs(c["Uo"]) > v:
        c.warn(f"计算输出 {fmt(c['Uo'], 'V')} 超出电源电压，运放已饱和，实际输出会被限制在约 ±{v:g} V 以内。")
    elif abs(c["Uo"]) > v - 1.5:
        c.warn("输出距电源轨不足 1.5 V，非轨到轨运放可能已经饱和。")


def _amp(s, fb: str = "R", fbn: str = "Rf", fbv=None):
    """公共部分：运放、反馈支路、输出端。反相端节点在 (5,3)。"""
    s.opamp("A1", 8, 4)
    s.wire((5, 3), (6, 3))
    s.wire((5, 3), (5, 0), (6, 0))
    s.two(fb, fbn, (6, 0), (10, 0), fbv)
    s.wire((10, 0), (11, 0), (11, 4))
    s.wire((10, 4), (13, 4))
    s.term((13, 4), "Uo")


def _inv(c: Ctx):
    c.step("Av", "-Rf/R1", "", "电压增益", "A_{v}")
    c.step("Uo", "Av*Ui", "V", "输出电压", "U_{o}")
    c.step("Rin", "R1", "Ω", "输入电阻", "R_{in}")
    c.step("Rb", "R1*Rf/(R1+Rf)", "Ω", "平衡电阻 R'", "R'", main=False)
    c.step("f", "GBW/(1+Rf/R1)", "Hz", "估算闭环带宽", "f_{-3dB}")
    _transfer(c, c["Av"], c["Ui"])


def _inv_draw(s, p, c=None):
    _amp(s, "R", "Rf", p["Rf"])
    s.R("R1", (1, 3), (5, 3), p["R1"])
    s.wire((0, 3), (1, 3))
    s.term((0, 3), "Ui", "l")
    s.wire((6, 5), (5, 5))
    s.R("R'", (5, 5), (5, 9), c["Rb"] if c else None, side=-1)
    s.gnd((5, 9))


add("inv", "反相比例运放", CAT, [Input("Ui", "输入电压 Ui", 0.5, "V", -1e3, 1e3, positive=False), Input("R1", "输入电阻 R1", 10e3, "Ω"), Input("Rf", "反馈电阻 Rf", 100e3, "Ω"), VCC, GBW],
    _inv, _inv_draw, OPA_NOTES + ["平衡电阻 R' 用于抵消输入偏置电流引起的失调，FET 输入运放可直接接地。"], "反相放大器 inverting")


def _noninv(c: Ctx):
    c.step("Av", "1+Rf/R1", "", "电压增益", "A_{v}")
    c.step("Uo", "Av*Ui", "V", "输出电压", "U_{o}")
    c.step("f", "GBW/Av", "Hz", "估算闭环带宽", "f_{-3dB}")
    _transfer(c, c["Av"], c["Ui"])


def _noninv_draw(s, p, c=None):
    _amp(s, "R", "Rf", p["Rf"])
    s.R("R1", (1, 3), (5, 3), p["R1"])
    s.gnd((1, 3))
    s.wire((6, 5), (4, 5))
    s.term((4, 5), "Ui", "l")


add("noninv", "同相比例运放", CAT, [Input("Ui", "输入电压 Ui", 0.5, "V", -1e3, 1e3, positive=False), Input("R1", "接地电阻 R1", 10e3, "Ω"), Input("Rf", "反馈电阻 Rf", 90e3, "Ω"), VCC, GBW],
    _noninv, _noninv_draw, OPA_NOTES + ["输入电阻极高，适合高内阻信号源；共模电压等于输入电压，须在运放允许范围内。"], "同相放大器 non-inverting")


def _diff(c: Ctx):
    c.step("Up", "U2*R3/(R2+R3)", "V", "同相端电压", "U_{+}", main=False)
    c.step("Uo", "Up*(1+Rf/R1)-U1*Rf/R1", "V", "输出电压", "U_{o}")
    c.step("Ad", "Rf/R1", "", "匹配时的差模增益", "A_{d}")
    c.step("Acm", "R3/(R2+R3)*(1+Rf/R1)-Rf/R1", "", "共模增益（理想匹配为 0）", "A_{cm}")
    if abs(c["Acm"]) < 1e-12:
        c.text("匹配情况", "R1/Rf = R2/R3，完全匹配，Uo = (Rf/R1)·(U2 − U1)")
    else:
        c.step("CMRR", "20*lg(Ad/abs(Acm))", "dB", "电阻失配决定的共模抑制比", "CMRR")
        c.warn("电阻不匹配，共模信号会出现在输出端。")
    k = c["R3"] / (c["R2"] + c["R3"]) * (1 + c["Rf"] / c["R1"])
    _transfer(c, k, c["U2"], -c["U1"] * c["Ad"], "U2")


def _diff_draw(s, p, c=None):
    _amp(s, "R", "Rf", p["Rf"])
    s.R("R1", (1, 3), (5, 3), p["R1"])
    s.R("R2", (1, 5), (5, 5), p["R2"], side=-1)
    for y, n in ((3, "U1"), (5, "U2")):
        s.wire((0, y), (1, y))
        s.term((0, y), n, "l")
    s.wire((5, 5), (6, 5))
    s.R("R3", (5, 5), (5, 9), p["R3"])
    s.gnd((5, 9))


add("diff", "差分放大器", CAT, [Input("U1", "反相侧输入 U1", 1.0, "V", -1e3, 1e3, positive=False), Input("U2", "同相侧输入 U2", 1.2, "V", -1e3, 1e3, positive=False), Input("R1", "R1", 10e3, "Ω"),
                           Input("Rf", "反馈电阻 Rf", 100e3, "Ω"), Input("R2", "R2", 10e3, "Ω"), Input("R3", "R3", 100e3, "Ω"), VCC], _diff, _diff_draw,
    OPA_NOTES[:2] + ["共模抑制比取决于电阻匹配：1% 电阻在单位增益时最差只有约 34 dB，精密测量应使用仪用放大器。"], "减法器 差动 CMRR")


def _logf(f0: float, d: float = 2, n: int = 400):
    return np.logspace(np.log10(f0) - d, np.log10(f0) + d, n)


def _bode(c: Ctx, f, H, f0: float, extra: str = "fc"):
    m = 20 * np.log10(np.abs(H))
    c.curve("频率 (Hz)", "增益 (dB)", "Hz", "dB", [("幅频", f, m)], logx=True, marks=[(f0, float(np.interp(f0, f, m)), extra)], title="幅频特性")
    c.curve("频率 (Hz)", "相位 (°)", "Hz", "°", [("相频", f, np.degrees(np.unwrap(np.angle(H))))], logx=True, title="相频特性")


def _integ(c: Ctx):
    c.step("k", "-Ui/(R*C)", "V/s", "输出变化率（直流输入）", r"\frac{dU_{o}}{dt}")
    c.step("ts", "Vcc/abs(k)", "s", "从 0 积分到饱和的时间", "t_{sat}")
    c.step("fu", "1/(2*pi*R*C)", "Hz", "增益为 1 的频率", "f_{u}")
    if c["Rf"] > 0:
        c.step("fL", "1/(2*pi*Rf*C)", "Hz", "开始具有积分作用的频率", "f_{L}")
        c.step("Adc", "-Rf/R", "", "直流增益", "A_{dc}")
        c.step("G", "Rf/R/sqrt(1+(f/fL)**2)", "", "频率 f 处的增益幅值", "|A|")
        if c["f"] < 10 * c["fL"]:
            c.warn("信号频率低于 10·fL，积分误差较大。")
    else:
        c.step("G", "1/(2*pi*f*R*C)", "", "频率 f 处的增益幅值", "|A|")
        c.warn("没有直流反馈电阻 Rf，失调电压会使实际输出逐渐漂移到饱和。")
    f = _logf(c["fu"])
    w = PI2 * f
    zf = 1 / (1j * w * c["C"])
    if c["Rf"] > 0:
        zf = 1 / (1 / c["Rf"] + 1j * w * c["C"])
    _bode(c, f, -zf / c["R"], c["fu"], "fu")


def _integ_draw(s, p, c=None):
    _amp(s, "C", "C", p["C"])
    s.R("R", (1, 3), (5, 3), p["R"])
    s.wire((0, 3), (1, 3))
    s.term((0, 3), "Ui", "l")
    if p["Rf"] > 0:
        s.wire((5, 0), (5, -3.2), (6, -3.2))
        s.R("Rf", (6, -3.2), (10, -3.2), p["Rf"])
        s.wire((10, -3.2), (11, -3.2), (11, 0))
    s.wire((6, 5), (5, 5), (5, 6))
    s.gnd((5, 6))


add("integ", "积分电路", CAT, [Input("Ui", "直流输入 Ui", 1.0, "V", -1e3, 1e3), Input("R", "电阻 R", 10e3, "Ω", sym="R"), Input("C", "电容 C", 100e-9, "F", sym="C"),
                         Input("Rf", "直流反馈电阻 Rf（0 表示无）", 1e6, "Ω", positive=False), Input("f", "信号频率 f", 1e3, "Hz", sym="f"), VCC], _integ, _integ_draw,
    ["实际电路应在电容两端并联 Rf，防止失调电压积分到饱和。", "方波输入时输出为三角波，峰峰值为 U·T/(2RC)。", "应选低漏电、低介质吸收的薄膜或 C0G 电容。"], "积分器 integrator")


def _deriv(c: Ctx):
    c.step("fu", "1/(2*pi*R*C)", "Hz", "增益为 1 的频率", "f_{u}")
    if c["Rs"] > 0:
        c.step("fH", "1/(2*pi*Rs*C)", "Hz", "微分作用的上限频率", "f_{H}")
        c.step("G", "(f/fu)/sqrt(1+(f/fH)**2)", "", "频率 f 处的增益幅值", "|A|")
        c.step("Gm", "R/Rs", "", "高频增益上限", "A_{max}")
        if c["f"] > c["fH"] / 10:
            c.warn("信号频率高于 fH/10，微分误差较大。")
    else:
        c.step("G", "2*pi*f*R*C", "", "频率 f 处的增益幅值", "|A|")
        c.warn("没有串联电阻 Rs，高频噪声会被大幅放大，电路可能自激。")
    c.step("Uo", "G*Um", "V", "正弦输入时的输出峰值", "U_{om}")
    if c["Uo"] > c["Vcc"]:
        c.warn("输出峰值超过电源电压，波形会削顶。")
    f = _logf(c["fu"])
    zi = c["Rs"] + 1 / (1j * PI2 * f * c["C"])
    _bode(c, f, -c["R"] / zi, c["fu"], "fu")


def _deriv_draw(s, p, c=None):
    _amp(s, "R", "R", p["R"])
    if p["Rs"] > 0:
        s.R("Rs", (-2.5, 3), (1.5, 3), p["Rs"])
        s.C("C", (1.5, 3), (5, 3), p["C"])
        s.wire((-3.5, 3), (-2.5, 3))
        s.term((-3.5, 3), "Ui", "l")
    else:
        s.C("C", (1, 3), (5, 3), p["C"])
        s.wire((0, 3), (1, 3))
        s.term((0, 3), "Ui", "l")
    s.wire((6, 5), (5, 5), (5, 6))
    s.gnd((5, 6))


add("deriv", "微分电路", CAT, [Input("Um", "正弦输入峰值 Um", 0.1, "V"), Input("f", "信号频率 f", 1e3, "Hz", sym="f"), Input("R", "反馈电阻 R", 100e3, "Ω", sym="R"), Input("C", "输入电容 C", 10e-9, "F", sym="C"),
                         Input("Rs", "串联电阻 Rs（0 表示无）", 470.0, "Ω", positive=False), VCC], _deriv, _deriv_draw,
    ["理想关系为 Uo = −RC·dUi/dt，仅在 f 远低于 fH 时成立。", "必须串联 Rs 限制高频增益，以保证稳定并抑制噪声。"], "微分器 differentiator")


def _rc(lp: bool):
    def run(c: Ctx):
        c.step("tau", "R*C", "s", "时间常数", r"\tau")
        c.step("fc", "1/(2*pi*R*C)", "Hz", "截止频率（−3 dB）", "f_{c}")
        c.step("A", "1/sqrt(1+(f/fc)**2)" if lp else "1/sqrt(1+(fc/f)**2)", "", "频率 f 处的增益", "|A|")
        c.step("AdB", "20*lg(A)", "dB", "以分贝表示", "A_{dB}")
        c.step("ph", "-deg(atan(f/fc))" if lp else "deg(atan(fc/f))", "°", "相移", r"\varphi")
        c.step("Uo", "A*Ui", "V", "输出幅值", "U_{o}")
        f = _logf(c["fc"])
        x = 1j * f / c["fc"]
        _bode(c, f, 1 / (1 + x) if lp else x / (1 + x), c["fc"])
        t = np.linspace(0, 6 * c["tau"], 200)
        c.curve("时间 (s)", "输出 / 输入", "s", "", [("阶跃响应", t, 1 - np.exp(-t / c["tau"]) if lp else np.exp(-t / c["tau"]))], title="阶跃响应")

    def draw(s, p, c=None):
        s.AC("Ui", (0, 0), (0, 5), p["Ui"])
        s.wire((0, 0), (2, 0))
        s.two("R" if lp else "C", "R" if lp else "C", (2, 0), (6, 0), p["R"] if lp else p["C"])
        s.two("C" if lp else "R", "C" if lp else "R", (7, 0), (7, 5), p["C"] if lp else p["R"])
        s.wire((6, 0), (10, 0))
        s.wire((0, 5), (7, 5))
        s.term((10, 0), "Uo")
        s.gnd((0, 5))
    n = "低通" if lp else "高通"
    add("rclp" if lp else "rchp", f"RC {n}滤波", CAT, [Input("Ui", "输入幅值 Ui", 1.0, "V"), Input("f", "信号频率 f", 1e3, "Hz", sym="f"), Input("R", "电阻 R", 1.6e3 if lp else 10e3, "Ω", sym="R"),
                                                   Input("C", "电容 C", 100e-9 if lp else 10e-9, "F", sym="C")], run, draw,
        [f"一阶{n}，阻带衰减斜率 20 dB/十倍频。", "公式假定信号源内阻为 0、负载为开路；负载电阻应至少为 R 的 10 倍。",
         "用作 ADC 抗混叠时，一阶滤波衰减有限，应使采样率远高于信号带宽。" if lp else "可用于隔直，此时 fc 应低于信号最低频率的 1/10。"], f"{n} 滤波器 截止频率")


_rc(True)
_rc(False)


def _rlc(c: Ctx):
    ser = c["mode"] == "s"
    c.step("f0", "1/(2*pi*sqrt(L*C))", "Hz", "谐振频率", "f_{0}")
    c.step("Z0", "sqrt(L/C)", "Ω", "特性阻抗", r"\rho")
    c.step("Q", "Z0/R" if ser else "R/Z0", "", "品质因数", "Q")
    c.step("BW", "f0/Q", "Hz", "通频带", "BW")
    c.step("f1", "f0*(sqrt(1+1/(4*Q**2))-1/(2*Q))", "Hz", "下半功率频率", "f_{1}", main=False)
    c.step("f2", "f0*(sqrt(1+1/(4*Q**2))+1/(2*Q))", "Hz", "上半功率频率", "f_{2}", main=False)
    f = np.logspace(np.log10(c["f0"]) - 1, np.log10(c["f0"]) + 1, 1201)
    x = f / c["f0"] - c["f0"] / f
    g = 1 / np.sqrt(1 + (c["Q"] * x) ** 2)
    c.curve("频率 (Hz)", "归一化" + ("电流 I/I0" if ser else "电压 U/U0"), "Hz", "", [("谐振曲线", f, g)], logx=True,
            marks=[(c["f1"], 2 ** -.5, "f1"), (c["f0"], 1, "f0"), (c["f2"], 2 ** -.5, "f2")], title="谐振曲线")
    z = c["R"] / g if ser else c["R"] * g
    c.curve("频率 (Hz)", "阻抗 |Z| (Ω)", "Hz", "Ω", [("|Z|", f, z)], logx=True, logy=True, title="阻抗特性")
    if c["Q"] < 0.5:
        c.text("状态", "Q < 0.5，过阻尼，没有明显谐振峰")
    if ser and c["Q"] > 10:
        c.warn(f"谐振时 L、C 两端电压约为电源的 {c['Q']:.3g} 倍，注意元件耐压。")


def _rlc_draw(s, p, c=None):
    if p["mode"] == "s":
        s.AC("Us", (0, 0), (0, 5))
        s.wire((0, 0), (1, 0))
        s.R("R", (1, 0), (5, 0), p["R"])
        s.L("L", (5, 0), (9, 0), p["L"])
        s.wire((9, 0), (10, 0))
        s.C("C", (10, 0), (10, 5), p["C"])
        s.wire((0, 5), (10, 5))
        s.gnd((0, 5))
    else:
        s.I("Is", (0, 0), (0, 5))
        s.R("R", (4, 0), (4, 5), p["R"])
        s.L("L", (8, 0), (8, 5), p["L"])
        s.C("C", (12, 0), (12, 5), p["C"])
        s.wire((0, 0), (12, 0))
        s.wire((0, 5), (12, 5))
        s.gnd((0, 5))


add("rlc", "RLC 谐振", CAT, [Input("mode", "连接方式", "s", kind="choice", items=[("串联谐振", "s"), ("并联谐振", "p")]), Input("R", "电阻 R", 10.0, "Ω", sym="R"), Input("L", "电感 L", 100e-6, "H", sym="L"),
                         Input("C", "电容 C", 1e-9, "F", sym="C")], _rlc, _rlc_draw,
    ["串联时 R 包含电感线圈电阻和电源内阻；并联时 R 为与 LC 并联的等效电阻。", "串联谐振时阻抗最小且等于 R，并联谐振时阻抗最大且等于 R。", "实际频率受电感分布电容和元件误差影响。"], "谐振频率 品质因数 LC")


def _555(c: Ctx):
    v = c["Vcc"]
    if c["mode"] == "a":
        c.step("tH", "ln(2)*(RA+RB)*C", "s", "输出高电平时间", "t_{H}")
        c.step("tL", "ln(2)*RB*C", "s", "输出低电平时间", "t_{L}")
        c.step("T", "tH+tL", "s", "周期", "T")
        c.step("f", "1/T", "Hz", "频率", "f")
        c.step("D", "tH/T*100", "%", "占空比", "D")
        T, tH = c["T"], c["tH"]
        t = np.linspace(0, 3 * T, 900)
        ph = t % T
        t1, t2 = (c["RA"] + c["RB"]) * c["C"], c["RB"] * c["C"]
        vc = np.where(ph < tH, v - 2 * v / 3 * np.exp(-ph / t1), 2 * v / 3 * np.exp(-(ph - tH) / t2))
        c.curve("时间 (s)", "电压 (V)", "s", "V", [("电容电压", t, vc), ("输出（理想）", t, np.where(ph < tH, v, 0))], title="稳态波形")
        if c["RA"] < 1e3:
            c.warn("RA 小于 1 kΩ 时，放电管（7 脚）电流可能过大。")
    else:
        c.step("tw", "ln(3)*RA*C", "s", "输出脉冲宽度", "t_{w}")
        w = c["tw"]
        t = np.linspace(-0.3 * w, 1.7 * w, 600)
        vc = np.where((t >= 0) & (t < w), v * (1 - np.exp(-t / (c["RA"] * c["C"]))), 0)
        c.curve("时间 (s)", "电压 (V)", "s", "V", [("电容电压", t, vc), ("输出（理想）", t, np.where((t >= 0) & (t < w), v, 0))], title="触发后的波形")
    if not 4.5 <= v <= 16:
        c.warn("NE555 的电源范围为 4.5–16 V；更低电压应选用 CMOS 型（TLC555、LMC555）。")


def _555_draw(s, p, c=None):
    s.ic("U1", 6, 2, 6, 7, {"DIS": ("L", 1.5), "THR": ("L", 3.5), "TRI": ("L", 5.0), "RST": ("T", 2.0), "VCC": ("T", 4.0), "OUT": ("R", 2.0), "CV": ("R", 5.0), "GND": ("B", 3.0)}, "555")
    s.wire((2, -1), (10, -1))
    s.wire((8, -1), (8, 1))
    s.wire((10, -1), (10, 1))
    s.term((6, -1), f"VCC {p['Vcc']:g} V", "t")
    s.gnd((9, 10))
    s.wire((13, 4), (14.5, 4))
    s.term((14.5, 4), "OUT")
    s.C("C5", (13, 7), (13, 10), 10e-9)
    s.gnd((13, 10))
    s.R("RA", (2, -1), (2, 3.5), p["RA"], side=-1)
    s.wire((2, 3.5), (5, 3.5))
    if p["mode"] == "a":
        s.R("RB", (2, 3.5), (2, 7), p["RB"], side=-1)
        s.wire((2, 7), (5, 7))
        s.wire((4, 7), (4, 5.5), (5, 5.5))
        s.C("C", (2, 7), (2, 10), p["C"], side=-1)
        s.gnd((2, 10))
    else:
        s.wire((4, 3.5), (4, 5.5), (5, 5.5))
        s.C("C", (2, 3.5), (2, 7), p["C"], side=-1)
        s.gnd((2, 7))
        s.wire((5, 7), (4, 7), (4, 9))
        s.term((4, 9), "触发", "b")


add("ne555", "555 定时器", CAT, [Input("mode", "工作方式", "a", kind="choice", items=[("无稳态（多谐振荡）", "a"), ("单稳态（定时）", "m")]), Input("RA", "电阻 RA", 10e3, "Ω", sym="R_{A}"),
                             Input("RB", "电阻 RB", 68e3, "Ω", sym="R_{B}", when=lambda p: p["mode"] == "a"), Input("C", "电容 C", 10e-9, "F", sym="C"), VCC.__class__("Vcc", "电源电压 VCC", 5.0, "V", sym="V_{CC}")],
    _555, _555_draw, ["阈值为 VCC/3 和 2VCC/3，因此周期与电源电压无关。", "标准接法占空比恒大于 50%；需要更低占空比时，可在 RB 两端并联二极管。",
                      "单稳态的触发脉冲必须短于输出脉宽，且低于 VCC/3。", "OUT 高电平实际约为 VCC − 1.5 V（双极型）。"], "NE555 振荡器 单稳态")
