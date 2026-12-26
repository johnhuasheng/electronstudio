"""电力电子计算器（理想元件、连续导通模式）。"""
from __future__ import annotations

import numpy as np

from ..core.units import fmt
from .engine import Calc, Ctx, Input

CAT = "电力电子"
OUT: list[Calc] = []


def add(*a, **k) -> None:
    OUT.append(Calc(*a, **k))


def _dcdc_inputs(ui, uo, io, lab="输出电压 Uo"):
    return [Input("Ui", "输入电压 Ui", ui, "V", sym="U_{i}"), Input("Uo", lab, uo, "V", sym="U_{o}"), Input("Io", "输出电流 Io", io, "A", sym="I_{o}"),
            Input("fs", "开关频率 fs", 100e3, "Hz", sym="f_{s}"), Input("r", "电感电流纹波率 ΔI/I", 30.0, "%", 1, 200, sym="r"),
            Input("dU", "允许输出纹波（峰峰值）", 0.05, "V", sym=r"\Delta U_{o}")]


def _il(c: Ctx, on: float, off: float):
    """电感电流稳态波形。"""
    T, D, lo = 1 / c["fs"], c["D"], c["IL"] - c["dI"] / 2
    ph = np.array([0, D, 1])
    y = np.array([lo, lo + c["dI"], lo])
    t = np.concatenate([(k + ph) * T for k in range(3)])
    c.curve("时间 (s)", "电感电流 (A)", "s", "A", [("iL", t, np.tile(y, 3)), ("平均值", t[[0, -1]], np.array([c["IL"]] * 2))], title="电感电流波形（连续导通）")
    if lo < 0:
        c.warn("纹波率超过 200%，电感电流断续，本计算不再适用。")


DC_NOTES = ["按理想器件、稳态、连续导通模式（CCM）推导，未计开关损耗、二极管压降和线圈电阻，实际占空比会略大。",
            "电感饱和电流应大于电感峰值电流并留 20% 以上余量。", "电容只计容量引起的纹波；实际常由 ESR 决定，应另加 ESR × ΔI。"]


def _buck(c: Ctx):
    if c["Uo"] >= c["Ui"]:
        raise ValueError("降压电路要求输出电压低于输入电压")
    c.step("D", "Uo/Ui", "", "占空比", "D")
    c.step("IL", "Io", "A", "电感平均电流", "I_{L}", main=False)
    c.step("dI", "r/100*IL", "A", "电感纹波电流（峰峰值）", r"\Delta I_{L}")
    c.step("L", "(Ui-Uo)*D/(dI*fs)", "H", "所需电感", "L")
    c.step("C", "dI/(8*fs*dU)", "F", "所需输出电容", "C")
    c.step("Ipk", "IL+dI/2", "A", "电感峰值电流", "I_{pk}")
    c.step("Icr", "dI/2", "A", "保持连续导通的最小负载电流", "I_{o,min}", main=False)
    c.step("Us", "Ui", "V", "开关管与二极管承受电压", "U_{DS}", main=False)
    _il(c, 0, 0)


def _out(s, p, c, neg=False):
    a, b = ((13, 6), (13, 0)) if neg else ((13, 0), (13, 6))
    s.C("C", a, b, c["C"] if c else None, polar=True)
    s.R("RL", (17, 0), (17, 6), p["Uo"] / p["Io"])
    s.wire((12, 0), (19.5, 0))
    s.wire((0, 6), (17, 6))
    s.term((19.5, 0), "−Uo" if neg else "Uo")
    s.gnd((0, 6))
    s.V("Ui", (0, 0), (0, 6), p["Ui"])


def _buck_draw(s, p, c=None):
    _out(s, p, c)
    s.nmos("Q", 4, 0, rot=1)
    s.wire((0, 0), (3, 0))
    s.wire((4, 1), (4, 2))
    s.term((4, 2), "PWM", "b")
    s.wire((5, 0), (8, 0))
    s.D("D", (7, 6), (7, 0))
    s.L("L", (8, 0), (12, 0), c["L"] if c else None)


add("buck", "Buck 降压电路", CAT, _dcdc_inputs(12.0, 5.0, 2.0), _buck, _buck_draw, DC_NOTES + ["图中 N 沟道管为高侧开关，需要自举或隔离驱动。"], "降压 DCDC step-down")


def _boost(c: Ctx):
    if c["Uo"] <= c["Ui"]:
        raise ValueError("升压电路要求输出电压高于输入电压")
    c.step("D", "1-Ui/Uo", "", "占空比", "D")
    c.step("IL", "Io/(1-D)", "A", "电感平均电流（等于输入电流）", "I_{L}")
    c.step("dI", "r/100*IL", "A", "电感纹波电流（峰峰值）", r"\Delta I_{L}")
    c.step("L", "Ui*D/(dI*fs)", "H", "所需电感", "L")
    c.step("C", "Io*D/(fs*dU)", "F", "所需输出电容", "C")
    c.step("Ipk", "IL+dI/2", "A", "电感与开关管峰值电流", "I_{pk}")
    c.step("Us", "Uo", "V", "开关管与二极管承受电压", "U_{DS}", main=False)
    if c["D"] > 0.8:
        c.warn("占空比超过 80%，实际受线圈电阻和开关损耗限制，可能无法达到该升压比。")
    _il(c, 0, 0)


def _boost_draw(s, p, c=None):
    _out(s, p, c)
    s.wire((0, 0), (1, 0))
    s.L("L", (1, 0), (5, 0), c["L"] if c else None)
    s.wire((5, 0), (8, 0))
    s.nmos("Q", 7, 3)
    s.wire((7, 0), (7, 2))
    s.wire((7, 4), (7, 6))
    s.wire((6, 3), (5, 3))
    s.term((5, 3), "PWM", "l")
    s.D("D", (8, 0), (12, 0))


add("boost", "Boost 升压电路", CAT, _dcdc_inputs(5.0, 12.0, 0.5), _boost, _boost_draw, DC_NOTES + ["输出不能空载或短路：短路时电流会经电感和二极管直接流过，应另加保护。"], "升压 DCDC step-up")


def _bb(c: Ctx):
    c.step("D", "Uo/(Ui+Uo)", "", "占空比（Uo 取绝对值）", "D")
    c.step("IL", "Io/(1-D)", "A", "电感平均电流", "I_{L}")
    c.step("Iin", "D*IL", "A", "输入平均电流", "I_{i}", main=False)
    c.step("dI", "r/100*IL", "A", "电感纹波电流（峰峰值）", r"\Delta I_{L}")
    c.step("L", "Ui*D/(dI*fs)", "H", "所需电感", "L")
    c.step("C", "Io*D/(fs*dU)", "F", "所需输出电容", "C")
    c.step("Ipk", "IL+dI/2", "A", "电感与开关管峰值电流", "I_{pk}")
    c.step("Us", "Ui+Uo", "V", "开关管与二极管承受电压", "U_{DS}")
    _il(c, 0, 0)


def _bb_draw(s, p, c=None):
    _out(s, p, c, True)
    s.nmos("Q", 4, 0, rot=1)
    s.wire((0, 0), (3, 0))
    s.wire((4, 1), (4, 2))
    s.term((4, 2), "PWM", "b")
    s.wire((5, 0), (8, 0))
    s.L("L", (7, 0), (7, 6), c["L"] if c else None)
    s.D("D", (12, 0), (8, 0))


add("buckboost", "Buck-Boost 升降压电路", CAT, _dcdc_inputs(12.0, 15.0, 0.5, "输出电压绝对值 |Uo|"), _bb, _bb_draw, DC_NOTES + ["该拓扑输出极性与输入相反（负压输出），输出电容正极接地。"], "反极性 升降压 inverting")

# ---- 整流 ----
S2 = 2 ** 0.5


def _bridge(s, tops, bots, kind, xs, H, left=()):
    for x, t, b in zip(xs, tops, bots):
        sd = -1 if x in left else 1
        s.D(t, (x, 3), (x, 0), kind=kind, side=sd)
        s.D(b, (x, H), (x, H - 3), kind=kind, side=sd)
        s.wire((x, 3), (x, H - 3))


def _load(s, p, x0, x, H, c):
    s.wire((x0, 0), (x, 0))
    s.wire((x0, H), (x, H))
    if p["load"] == "L":
        m = H / 2
        s.L("Ld", (x, 0), (x, m), label="很大")
        s.R("Rd", (x, m), (x, H), p["R"])
    else:
        s.R("Rd", (x, 0), (x, H), p["R"])
    if p["load"] == "C":
        s.C("C", (x - 3, 0), (x - 3, H), p["C"], polar=True, side=-1)


def _wave1(U2: float, a: float, load: str, n: int = 2000):
    """单相桥 ud(θ)，θ∈[0, 2π)（一个完整电源周期，弧度）。"""
    th = np.linspace(0, 2 * np.pi, n, endpoint=False)
    ph = th % np.pi
    s = S2 * U2 * np.sin(ph)
    if load == "L":
        return th, np.where(ph >= a, s, -s)                   # 电感续流，延续到下一次换相
    return th, np.where(ph >= a, s, 0.0)


def _rect1(c: Ctx):
    k = c["load"]
    if k == "C":
        c.step("Up", "sqrt(2)*U2", "V", "空载（峰值）输出电压", "U_{p}")
        c.step("Ud", "1.2*U2", "V", "带载平均电压（工程经验值）", "U_{d}")
        c.step("Id", "Ud/R", "A", "负载平均电流", "I_{d}")
        c.step("dU", "Id/(2*f*C)", "V", "纹波峰峰值估算", r"\Delta U")
        c.step("x", "R*C*2*f", "", "RC 与半周期之比（应为 3 至 5 以上）", r"\frac{RC}{T/2}")
        if c["x"] < 3:
            c.warn("RC 不足 3 倍半周期，1.2·U2 的经验公式不成立，实际电压会更低。")
        c.step("Udrm", "sqrt(2)*U2", "V", "二极管最大反向电压", "U_{RM}")
        from scipy.optimize import brentq
        th = np.linspace(0, 4 * np.pi, 4000)
        v = S2 * c["U2"] * np.abs(np.sin(th))
        w = 2 * np.pi * c["f"] * c["R"] * c["C"]
        d = np.pi - np.arctan(w)                              # 二极管关断角
        vd = S2 * c["U2"] * np.sin(d)
        g = lambda x: abs(np.sin(x)) * S2 * c["U2"] - vd * np.exp(-(x - d) / w)  # noqa: E731
        on = brentq(g, np.pi, 1.5 * np.pi)
        ph = (th - d) % np.pi
        y = np.where(ph < on - d, vd * np.exp(-ph / w), v)
        c.step_num = float(y[:-1].mean())
        c.text("按指数放电模型的平均电压", fmt(c.step_num, "V"))
        c.curve("时间 (s)", "电压 (V)", "s", "V", [("输出电压", th / (2 * np.pi * c["f"]), y), ("整流前 |u2|", th / (2 * np.pi * c["f"]), v)], title="电容滤波输出波形（理想二极管、零源阻抗）")
        c.warn("上电瞬间电容相当于短路，应核对整流桥的浪涌电流能力。")
        return
    if k == "R":
        c.step("Ud", "2*sqrt(2)/pi*U2*(1+cosd(a))/2", "V", "输出平均电压", "U_{d}")
        lim = 180
    else:
        c.step("Ud", "2*sqrt(2)/pi*U2*cosd(a)", "V", "输出平均电压", "U_{d}")
        lim = 90
        if c["a"] > 90:
            raise ValueError("大电感负载在 α > 90° 时平均电压为负（有源逆变），无源负载不能稳定工作")
    c.step("Id", "Ud/R", "A", "负载平均电流", "I_{d}")
    c.step("It", "Id/2", "A", "每只管子的平均电流", "I_{T}")
    c.step("Udrm", "sqrt(2)*U2", "V", "管子最大反向电压", "U_{RM}")
    th, y = _wave1(c["U2"], np.radians(c["a"]), k)
    t = np.concatenate([th, th + 2 * np.pi]) / (2 * np.pi * c["f"])
    c.curve("时间 (s)", "输出电压 ud (V)", "s", "V", [("ud", t, np.tile(y, 2)), ("平均值 Ud", t[[0, -1]], np.array([c["Ud"]] * 2))], title="输出电压波形")
    x = np.linspace(0, lim, 181)
    y = .9003 * c["U2"] * ((1 + np.cos(np.radians(x))) / 2 if k == "R" else np.cos(np.radians(x)))
    c.curve("触发角 α (°)", "平均电压 Ud (V)", "°", "V", [("Ud(α)", x, y)], marks=[(c["a"], c["Ud"], "当前")], title="移相控制特性")


def _rect1_draw(s, p, c=None):
    th = p["load"] != "C" and p["a"] > 0
    k, n = ("SCR", "VT") if th else ("D", "VD")
    _bridge(s, [n + "1", n + "3"], [n + "4", n + "2"], k, [5, 9], 9, (5,))
    s.AC("u2", (0, 4.5), (0, 11), p["U2"])
    s.wire((0, 4.5), (5, 4.5))
    s.wire((9, 4.5), (7, 4.5), (7, 11), (0, 11))
    _load(s, p, 5, 16, 9, c)
    s.text(16.2, -0.7, "+", color="accent")
    s.text(16.2, 9.7, "−", color="accent")


_a = Input("a", "触发角 α（0 即二极管整流）", 0.0, "°", 0, 180, sym=r"\alpha", positive=False, when=lambda p: p["load"] != "C")
add("rect1", "单相桥式整流", CAT, [Input("load", "负载", "R", kind="choice", items=[("电阻负载", "R"), ("大电感负载", "L"), ("二极管整流 + 电容滤波", "C")]), Input("U2", "交流输入有效值 U2", 220.0, "V"), _a,
                             Input("R", "负载电阻 Rd", 50.0, "Ω", sym="R_{d}"), Input("f", "电源频率 f", 50.0, "Hz", sym="f"), Input("C", "滤波电容 C", 1000e-6, "F", sym="C", when=lambda p: p["load"] == "C")],
    _rect1, _rect1_draw, ["忽略管压降与变压器漏感；每个导通回路实际有两只管子的压降。", "2√2/π ≈ 0.9。大电感负载假定电流连续且平直。", "管子耐压一般取最大反向电压的 2 至 3 倍。",
                          "本图未画隔离变压器；直接接市电时输出端对地带电，调试必须隔离。"], "桥式整流 可控整流 晶闸管")


def _wave3(U: float, a: float, load: str, n: int = 6000):
    """三相桥 ud(θ)；θ=0 为 uab 的 60° 处（自然换相点）。"""
    th = np.linspace(0, 2 * np.pi, n, endpoint=False)
    ph = (th - a) % (np.pi / 3)
    y = 6 ** .5 * U * np.sin(np.pi / 3 + a + ph)
    return th, np.maximum(y, 0) if load == "R" else y


def _rect3(c: Ctx):
    k = c["load"]
    if k == "R" and c["a"] > 60:
        if c["a"] >= 120:
            raise ValueError("电阻负载时移相范围为 0° 至 120°")
        c.step("Ud", "3*sqrt(6)/pi*U2*(1+cosd(60+a))", "V", "输出平均电压（α > 60°，电流断续）", "U_{d}")
    else:
        if c["a"] > 90:
            raise ValueError("大电感负载在 α > 90° 时进入有源逆变，无源负载不能稳定工作")
        c.step("Ud", "3*sqrt(6)/pi*U2*cosd(a)", "V", "输出平均电压", "U_{d}")
    c.step("Id", "Ud/R", "A", "负载平均电流", "I_{d}")
    c.step("It", "Id/3", "A", "每只管子的平均电流", "I_{T}")
    if k == "L":
        c.step("I2", "sqrt(2/3)*Id", "A", "变压器二次侧线电流有效值", "I_{2}")
    c.step("Udrm", "sqrt(6)*U2", "V", "管子最大反向电压", "U_{RM}")
    th, y = _wave3(c["U2"], np.radians(c["a"]), k)
    c.curve("时间 (s)", "输出电压 ud (V)", "s", "V", [("ud", th / (2 * np.pi * c["f"]), y), ("平均值 Ud", np.array([0, 1 / c["f"]]), np.array([c["Ud"]] * 2))], title="输出电压波形（每周期 6 个脉波）")
    x = np.linspace(0, 120 if k == "R" else 90, 181)
    r = np.radians(x)
    v = 2.3391 * c["U2"] * np.where((x <= 60) | (k == "L"), np.cos(r), 1 + np.cos(np.pi / 3 + r))
    c.curve("触发角 α (°)", "平均电压 Ud (V)", "°", "V", [("Ud(α)", x, v)], marks=[(c["a"], c["Ud"], "当前")], title="移相控制特性")


def _rect3_draw(s, p, c=None):
    k, n = ("SCR", "VT") if p["a"] > 0 else ("D", "VD")
    ys = (4, 7, 10)
    _bridge(s, [n + "1", n + "3", n + "5"], [n + "4", n + "6", n + "2"], k, [7, 11, 15], 14)
    for y, x, q in zip(ys, (7, 11, 15), "abc"):
        s.AC("u" + q, (3.5, y), (0, y), side=1)
        s.wire((3.5, y), (x, y))
    s.wire((0, 4), (0, 10))
    s.text(-0.6, 7, "N", color="accent")
    _load(s, p, 7, 20, 14, c)
    s.text(20.2, -0.7, "+", color="accent")
    s.text(20.2, 14.7, "−", color="accent")


add("rect3", "三相桥式整流", CAT, [Input("load", "负载", "R", kind="choice", items=[("电阻负载", "R"), ("大电感负载", "L")]), Input("U2", "相电压有效值 U2", 220.0, "V"),
                             Input("a", "触发角 α（0 即二极管整流）", 0.0, "°", 0, 120, sym=r"\alpha", positive=False), Input("R", "负载电阻 Rd", 50.0, "Ω", sym="R_{d}"), Input("f", "电源频率 f", 50.0, "Hz", sym="f")],
    _rect3, _rect3_draw, ["U2 是相电压；若已知线电压，应先除以 √3。380 V 线电压对应 220 V 相电压。", "3√6/π ≈ 2.34。α 从自然换相点算起。", "忽略管压降和换相重叠角。"], "三相整流 六脉波")


def _pwm(c: Ctx):
    c.step("T", "tH+tL", "s", "周期", "T")
    c.step("f", "1/T", "Hz", "频率", "f")
    c.step("D", "tH/T", "", "占空比", "D")
    c.step("Uav", "D*UH+(1-D)*UL", "V", "平均值", "U_{av}")
    c.step("Urms", "sqrt(D*UH**2+(1-D)*UL**2)", "V", "有效值", "U_{rms}")
    c.step("P", "Urms**2/R", "W", "电阻负载平均功率", "P")
    T = c["T"]
    t = np.concatenate([[k * T, k * T + c["tH"], k * T + c["tH"], (k + 1) * T] for k in range(3)])
    y = np.tile([c["UH"], c["UH"], c["UL"], c["UL"]], 3)
    c.curve("时间 (s)", "电压 (V)", "s", "V", [("PWM", t, y), ("平均值", t[[0, -1]], np.array([c["Uav"]] * 2))], title="PWM 波形")


def _pwm_draw(s, p, c=None):
    s.V("Us", (0, 0), (0, 8), p["UH"])
    s.R("RL", (6, 0), (6, 4), p["R"])
    s.nmos("Q", 6, 5.5)
    s.wire((6, 4), (6, 4.5))
    s.wire((6, 6.5), (6, 8))
    s.wire((0, 0), (6, 0))
    s.wire((0, 8), (6, 8))
    s.wire((5, 5.5), (4, 5.5))
    s.term((4, 5.5), "PWM", "l")
    s.gnd((0, 8))


add("pwmduty", "PWM 占空比", CAT, [Input("tH", "高电平时间 tH", 50e-6, "s", sym="t_{H}"), Input("tL", "低电平时间 tL", 50e-6, "s", sym="t_{L}"), Input("UH", "高电平电压", 12.0, "V", sym="U_{H}"),
                              Input("UL", "低电平电压", 0.0, "V", -1e4, 1e4, sym="U_{L}", positive=False), Input("R", "负载电阻", 10.0, "Ω", sym="R")], _pwm, _pwm_draw,
    ["电机等感性负载主要响应平均电压，发热负载（电阻丝、灯）由有效值决定。", "感性负载必须在负载两端并联续流二极管。", "图中负载电压在管子导通时为高电平。"], "脉宽调制 平均值 有效值")
