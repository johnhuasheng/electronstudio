"""基础电路计算器。"""
from __future__ import annotations

import re

import numpy as np

from ..core.units import fmt
from .engine import E12, E24, E96, Calc, Ctx, Input, nearest

CAT = "基础电路"
OUT: list[Calc] = []


def add(*a, **k) -> None:
    OUT.append(Calc(*a, **k))


# ---- 欧姆定律 / 电功率 ----
def _loop(s, p, c=None):
    e = c.env if c else p
    s.V("U", (0, 0), (0, 5), e.get("U"))
    s.R("R", (6, 0), (6, 5), e.get("R"))
    s.wire((0, 0), (6, 0))
    s.wire((0, 5), (6, 5))
    s.gnd((0, 5))
    s.line([(2, -0.5), (4, -0.5)], "accent", True)
    s.text(3, -1.1, "I" + (f" = {fmt(e['I'], 'A')}" if e.get("I") else ""), color="accent", size=0.9)


def _ohm(c: Ctx):
    k = c["solve"]
    {"I": lambda: c.step("I", "U/R", "A", "电流", "I"), "U": lambda: c.step("U", "I*R", "V", "电压", "U"),
     "R": lambda: c.step("R", "U/I", "Ω", "电阻", "R")}[k]()
    c.step("P", "U*I", "W", "电阻功耗", "P")
    if c["P"] > 0.25:
        c.warn(f"功耗 {fmt(c['P'], 'W')} 超过常见 1/4 W 电阻的额定值，应选更大功率的电阻，并留一倍以上余量。")
    r = c["R"]
    u = np.linspace(0, 2 * c["U"], 50)
    c.curve("电压 (V)", "电流 (A)", "V", "A", [("I = U / R", u, u / r)], marks=[(c["U"], c["I"], "工作点")], title="伏安特性")


add("ohm", "欧姆定律", CAT, [
    Input("solve", "求解", "I", kind="choice", items=[("电流 I", "I"), ("电压 U", "U"), ("电阻 R", "R")]),
    Input("U", "电压 U", 5.0, "V", when=lambda p: p["solve"] != "U"), Input("I", "电流 I", 0.005, "A", when=lambda p: p["solve"] != "I"),
    Input("R", "电阻 R", 1000.0, "Ω", when=lambda p: p["solve"] != "R")], _ohm, _loop,
    ["适用于线性电阻及温度基本不变的情况；二极管、灯丝等非线性元件不适用。", "交流电路中 U、I 取有效值，纯电阻负载同样成立。"], "ohm law 电压 电流 电阻")


def _power(c: Ctx):
    k = c["given"]
    if k == "UI":
        c.step("P", "U*I", "W", "功率", "P")
        c.step("R", "U/I", "Ω", "等效电阻", "R")
    elif k == "UR":
        c.step("I", "U/R", "A", "电流", "I")
        c.step("P", "U**2/R", "W", "功率", "P")
    else:
        c.step("U", "I*R", "V", "电压", "U")
        c.step("P", "I**2*R", "W", "功率", "P")
    c.step("W", "P*t", "J", "时间 t 内消耗的电能", "W")
    c.step("Wh", "W/3600", "Wh", "折合瓦时", "W_{h}")
    u = np.linspace(0, 1.5 * c["U"], 80)
    c.curve("电压 (V)", "功率 (W)", "V", "W", [("P = U² / R", u, u * u / c["R"])], marks=[(c["U"], c["P"], "工作点")], title="功率随电压变化")


add("power", "电功率", CAT, [
    Input("given", "已知量", "UR", kind="choice", items=[("电压和电阻", "UR"), ("电压和电流", "UI"), ("电流和电阻", "IR")]),
    Input("U", "电压 U", 12.0, "V", when=lambda p: "U" in p["given"]), Input("I", "电流 I", 0.5, "A", when=lambda p: "I" in p["given"]),
    Input("R", "电阻 R", 24.0, "Ω", when=lambda p: "R" in p["given"]), Input("t", "通电时间 t", 3600.0, "s")], _power, _loop,
    ["直流电路或纯电阻交流电路（U、I 为有效值）适用。", "含电感、电容的交流负载需考虑功率因数：P = U·I·cosφ。"], "功率 瓦 电能")


# ---- 串并联 ----
def _sp(kind: str, sym: str, unit: str, name: str):
    direct = "s" if kind != "C" else "p"             # 直接相加的接法

    def run(c: Ctx):
        v = c["vals"]
        ks = [f"{sym}{i + 1}" for i in range(len(v))]
        for k, x in zip(ks, v):
            c.const(k, x)
        if c["mode"] == direct:
            c.step("Req", "+".join(ks), unit, f"等效{name}", f"{sym}_{{eq}}")
        else:
            c.step("Req", f"1/({'+'.join(f'1/{k}' for k in ks)})", unit, f"等效{name}", f"{sym}_{{eq}}")
        if kind == "R" and c["U"] > 0:
            if c["mode"] == "s":
                i = c.step("I", "U/Req", "A", "总电流", "I")
                for k in ks:
                    c.step("U" + k, f"I*{k}", "V", f"{k} 两端电压", rf"U_{{{k}}}", main=False)
            else:
                c.step("I", "U/Req", "A", "总电流", "I")
                for k in ks:
                    c.step("I" + k, f"U/{k}", "A", f"{k} 支路电流", rf"I_{{{k}}}", main=False)
            c.step("P", "U*I", "W", "总功率", "P")
        if kind != "R":
            c.text("说明", ("电荷量" if kind == "C" else "电流") + ("相同" if c["mode"] == "s" else "按支路分配") if kind == "L" else
                   ("各电容电荷量相同，电压按容量反比分配" if c["mode"] == "s" else "各电容电压相同，电荷量按容量正比分配"))

    def draw(s, p, c=None):
        from .engine import parse_list
        v = p["vals"] if not isinstance(p["vals"], str) else parse_list(p["vals"], unit)
        n = len(v)
        if p["mode"] == "s":
            for i, x in enumerate(v):
                s.two(kind, f"{sym}{i + 1}", (1 + 3.5 * i, 0), (4.5 + 3.5 * i, 0), x)
            s.wire((0, 0), (1, 0))
            s.wire((1 + 3.5 * n, 0), (2 + 3.5 * n, 0))
            s.term((0, 0), "A", "l")
            s.term((2 + 3.5 * n, 0), "B", "r")
        else:
            for i, x in enumerate(v):
                s.two(kind, f"{sym}{i + 1}", (2 + 4 * i, 0), (2 + 4 * i, 4), x)
            X = 2 + 4 * (n - 1)
            for y, t in ((0, "A"), (4, "B")):
                s.wire((0, y), (X, y))
                s.term((0, y), t, "l")
    dv = {"R": "1k, 2.2k, 4.7k", "C": "100n, 220n, 470n", "L": "10u, 22u, 47u"}[kind]
    inp = [Input("mode", "连接方式", "s", kind="choice", items=[("串联", "s"), ("并联", "p")]),
           Input("vals", f"{name}值（逗号分隔，最多 8 个）", dv, unit, kind="list")]
    note = {"R": ["忽略导线电阻和接触电阻。", "若串联后总功耗较大，应分别核对每只电阻的功耗。"],
            "C": ["忽略漏电流与等效串联电阻。", "电容串联用于提高耐压时，应并联均压电阻，否则漏电差异会造成电压分配不均。"],
            "L": ["公式要求各电感之间没有磁耦合（互感 M = 0）。", "若存在互感，两电感顺接为 L1+L2+2M，反接为 L1+L2−2M。"]}[kind]
    if kind == "R":
        inp.append(Input("U", "A、B 间电压（0 表示不计算）", 5.0, "V", positive=False))
    add({"R": "res_sp", "C": "cap_sp", "L": "ind_sp"}[kind], f"{name}串并联", CAT, inp, run, draw, note, "串联 并联 等效")


_sp("R", "R", "Ω", "电阻")
_sp("C", "C", "F", "电容")
_sp("L", "L", "H", "电感")


# ---- 分压 ----
def _div(c: Ctx):
    if c["RL"] > 0:
        c.step("Rp", "1/(1/R2+1/RL)", "Ω", "R2 与负载并联", "R_{2L}", main=False)
        c.step("Uo", "Ui*Rp/(R1+Rp)", "V", "输出电压", "U_{o}")
        c.step("Uo0", "Ui*R2/(R1+R2)", "V", "空载输出电压", "U_{o0}", main=False)
        c.step("dU", "(Uo-Uo0)/Uo0*100", "%", "负载引起的偏差", r"\delta", main=False)
        c.step("I", "Ui/(R1+Rp)", "A", "电源电流", "I")
        if abs(c["dU"]) > 5:
            c.warn("负载使输出电压下降超过 5%。应减小 R1、R2，或在输出端加电压跟随器。")
    else:
        c.step("Uo", "Ui*R2/(R1+R2)", "V", "输出电压", "U_{o}")
        c.step("I", "Ui/(R1+R2)", "A", "分压支路电流", "I")
    c.step("Ro", "R1*R2/(R1+R2)", "Ω", "输出（戴维南）电阻", "R_{o}")
    c.step("P1", "I**2*R1", "W", "R1 功耗", main=False)
    c.step("P2", "Uo**2/R2", "W", "R2 功耗", main=False)
    rl = np.logspace(np.log10(c["Ro"]) - 1, np.log10(c["Ro"]) + 3, 200)
    rp = c["R2"] * rl / (c["R2"] + rl)
    c.curve("负载电阻 (Ω)", "输出电压 (V)", "Ω", "V", [("Uo(RL)", rl, c["Ui"] * rp / (c["R1"] + rp))], logx=True,
            marks=[(c["RL"], c["Uo"], "当前负载")] if c["RL"] > 0 and rl[0] <= c["RL"] <= rl[-1] else [], title="输出电压随负载变化")


def _div_draw(s, p, c=None):
    s.V("Ui", (0, 0), (0, 8), p["Ui"])
    s.R("R1", (5, 0), (5, 4), p["R1"])
    s.R("R2", (5, 4), (5, 8), p["R2"])
    s.wire((0, 0), (5, 0))
    x = 10
    if p["RL"] > 0:
        s.R("RL", (10, 4), (10, 8), p["RL"])
        x = 13
    s.wire((5, 4), (x, 4))
    s.wire((0, 8), (10 if p["RL"] > 0 else 5, 8))
    s.term((x, 4), "Uo")
    s.gnd((5, 8))


add("divider", "分压电路", CAT, [Input("Ui", "输入电压 Ui", 12.0, "V"), Input("R1", "上臂电阻 R1", 10e3, "Ω"), Input("R2", "下臂电阻 R2", 3.3e3, "Ω"),
                             Input("RL", "负载电阻 RL（0 表示空载）", 0.0, "Ω", positive=False)], _div, _div_draw,
    ["适合为高阻输入（如 ADC、比较器）提供电压，不适合给负载供电。", "接入 ADC 时，输出电阻过大会使采样电容充电不足，STM32F1 建议不超过约 10 kΩ 或并联 100 nF 电容。"], "分压器 电压")


# ---- LED ----
def _led(c: Ctx):
    if c["Us"] <= c["n"] * c["Uf"]:
        raise ValueError("电源电压不高于 LED 总压降，LED 无法点亮。请减少串联数量或提高电源电压")
    c.step("R", "(Us-n*Uf)/If", "Ω", "限流电阻理论值", "R")
    r = nearest(c["R"], E24, "up")
    c.const("Rs", r, "R_{std}")
    c.text("E24 标准阻值", fmt(r, "Ω"))
    c.step("Ir", "(Us-n*Uf)/Rs", "A", "采用标准阻值时的电流", "I_{F}'")
    c.step("P", "Ir**2*Rs", "W", "电阻功耗", "P_{R}")
    c.step("eta", "n*Uf/Us*100", "%", "LED 占用的功率比例", r"\eta", main=False)
    if c["P"] > 0.125:
        c.warn(f"电阻功耗 {fmt(c['P'], 'W')}，建议额定功率不低于 {fmt(2 * c['P'], 'W')}。")
    if c["Us"] - c["n"] * c["Uf"] < 0.15 * c["Us"]:
        c.warn("电阻上的压降偏小，电源或 Uf 的微小变化会使电流明显改变，建议改用恒流驱动。")
    u = np.linspace(0, 1.5 * c["Us"], 200)
    c.curve("电源电压 (V)", "LED 电流 (A)", "V", "A", [("If(Us)", u, np.maximum(0, u - c["n"] * c["Uf"]) / r)], marks=[(c["Us"], c["Ir"], "工作点")],
            title="LED 电流随电源电压变化（Uf 视为常数）")


def _led_draw(s, p, c=None):
    n = max(1, min(4, int(p["n"])))
    H = 3 * n + 1
    s.V("Us", (0, 0), (0, H), p["Us"])
    s.R("R", (2, 0), (6, 0), c["Rs"] if c else None)
    s.wire((0, 0), (2, 0))
    s.wire((6, 0), (8, 0), (8, 0.5))
    for i in range(n):
        s.D(f"D{i + 1}", (8, 0.5 + 3 * i), (8, 3.5 + 3 * i), kind="LED", label=fmt(p["Uf"], "V", 3), side=-1)
    s.wire((8, 0.5 + 3 * n), (8, H), (0, H))
    s.gnd((0, H))
    if p["n"] > 4:
        s.text(9.5, H / 2, f"共 {int(p['n'])} 只串联", "l", "muted")


add("led", "LED 限流电阻", CAT, [Input("Us", "电源电压 Us", 5.0, "V"), Input("Uf", "LED 正向压降 Uf", 2.0, "V", hi=100), Input("If", "目标电流 If", 0.01, "A", sym="I_{F}"),
                            Input("n", "串联数量 n", 1, "只", 1, 100, sym="n", kind="int")], _led, _led_draw,
    ["Uf 取数据手册在目标电流下的典型值：红/黄约 1.8–2.2 V，绿/蓝/白约 2.8–3.4 V。", "多个 LED 并联时应各自串联电阻，不要共用一只。", "单片机引脚直接驱动时，应核对引脚的最大灌/拉电流。"],
    "发光二极管 限流")

# ---- 色环 ----
COLORS = [("黑", "#1a1a1a"), ("棕", "#7a4420"), ("红", "#d0312d"), ("橙", "#f08a24"), ("黄", "#f2d43a"), ("绿", "#2e9e4f"), ("蓝", "#2c62c9"), ("紫", "#8548b8"),
          ("灰", "#8a8f98"), ("白", "#f4f4f4"), ("金", "#c9a13b"), ("银", "#b9bec6")]
DIG = [(f"{n} {i}", i) for i, (n, _) in enumerate(COLORS[:10])]
MUL = [(f"{n} ×{'1' if i == 0 else f'10^{i}'}", i) for i, (n, _) in enumerate(COLORS[:10])] + [("金 ×0.1", -1), ("银 ×0.01", -2)]
TOL = [("棕 ±1%", 1.0), ("红 ±2%", 2.0), ("绿 ±0.5%", .5), ("蓝 ±0.25%", .25), ("紫 ±0.1%", .1), ("灰 ±0.05%", .05), ("金 ±5%", 5.0), ("银 ±10%", 10.0)]
TOLC = {1.0: 1, 2.0: 2, .5: 5, .25: 6, .1: 7, .05: 8, 5.0: 10, 10.0: 11}
TCR = [("棕 100 ppm/K", 100), ("红 50 ppm/K", 50), ("橙 15 ppm/K", 15), ("黄 25 ppm/K", 25), ("蓝 10 ppm/K", 10), ("紫 5 ppm/K", 5)]
TCC = {100: 1, 50: 2, 15: 3, 25: 4, 10: 6, 5: 7}


def value_bands(r: float, digits: int) -> tuple[list[int], int] | None:
    """阻值 → (有效数字色, 倍率指数)；不能精确表示时返回 None。"""
    import math
    if r <= 0:
        return None
    e = math.floor(math.log10(r) + 1e-12) - digits + 1
    m = r / 10.0 ** e
    if abs(m - round(m)) > 1e-6 * m or not -2 <= e <= 9:
        return None
    return [int(x) for x in str(int(round(m)))], e


def color_bands(p: dict) -> list[int]:
    """当前参数对应的色环序号列表。"""
    if p["mode"] == "dec":
        n = p["n"]
        b = [p["b1"], p["b2"]] + ([p["b3"]] if n >= 5 else [])
        m, tol = p["mul"], p["tol"]
    else:
        q = value_bands(p["R"], 2)
        q = q if q and p["tolv"] >= 5 else value_bands(p["R"], 3) or q
        if q is None:
            raise ValueError("该阻值不能用 4 环或 5 环精确表示（最多 3 位有效数字）")
        b, m, n, tol = q[0], q[1], len(q[0]) + 2, p["tolv"]
    r = b + [{-1: 10, -2: 11}.get(m, m), TOLC[tol]]
    if p["mode"] == "dec" and n == 6:
        r.append(TCC[p["tc"]])
    return r


def _color(c: Ctx):
    b = color_bands(c.p)
    if c["mode"] == "dec":
        if c["n"] == 4:
            c.step("R", "(10*b1+b2)*10**mul", "Ω", "标称阻值", "R")
        else:
            c.step("R", "(100*b1+10*b2+b3)*10**mul", "Ω", "标称阻值", "R")
        t = c["tol"]
    else:
        c.text("色环顺序", "　".join(COLORS[i][0] for i in b))
        t = c["tolv"]
    c.const("e", t, r"\delta")
    c.step("Rmin", "R*(1-e/100)", "Ω", "允许最小值", "R_{min}", digits=6)
    c.step("Rmax", "R*(1+e/100)", "Ω", "允许最大值", "R_{max}", digits=6)
    if c["mode"] == "dec" and c["R"] > 0:
        ser = E24 + E12 if c["n"] == 4 else E96 + E24
        if abs(nearest(c["R"], ser) / c["R"] - 1) > 1e-3:
            c.warn("该阻值不在 E24/E96 标准系列中，请确认色环读取方向是否正确。")
        if c["n"] == 6:
            c.text("温度系数", f"{c['tc']} ppm/K")


def _color_draw(s, p, c=None):
    b = color_bands(p)
    s.line([(0, 2), (3, 2)], "muted", w=1.8)
    s.line([(15, 2), (18, 2)], "muted", w=1.8)
    s.rect(3, 0.4, 12, 3.2, "#d9c49a", "muted", 1.0)
    n = len(b)
    xs = [4.2 + 1.7 * i for i in range(n)]
    xs[-1 if n < 6 else -2] += 0.7                    # 误差环与前面的环间距更大
    if n == 6:
        xs[-1] += 0.7
    names = {4: ["第1位", "第2位", "倍率", "误差"], 5: ["第1位", "第2位", "第3位", "倍率", "误差"], 6: ["第1位", "第2位", "第3位", "倍率", "误差", "温度系数"]}[n]
    for x, i, t in zip(xs, b, names):
        s.rect(x, 0.4, 0.8, 3.2, COLORS[i][1], None)
        s.text(x + 0.4, 4.6, COLORS[i][0], size=0.95)
        s.text(x + 0.4, 5.6, t, color="muted", size=0.72)
    if c:
        s.text(9, -0.8, f"{fmt(c['R'], 'Ω')}  ±{c.env['e']:g}%", color="accent", size=1.15)


_dec = lambda p: p["mode"] == "dec"  # noqa: E731
add("color", "电阻色环识别", CAT, [
    Input("mode", "方式", "dec", kind="choice", items=[("由色环求阻值", "dec"), ("由阻值求色环", "enc")]),
    Input("n", "环数", 4, kind="choice", items=[("四环", 4), ("五环", 5), ("六环", 6)], when=_dec),
    Input("b1", "第 1 环", 4, kind="choice", items=DIG[1:], when=_dec), Input("b2", "第 2 环", 7, kind="choice", items=DIG, when=_dec),
    Input("b3", "第 3 环", 0, kind="choice", items=DIG, when=lambda p: _dec(p) and p["n"] >= 5),
    Input("mul", "倍率环", 2, kind="choice", items=MUL, when=_dec, sym="k"), Input("tol", "误差环", 5.0, kind="choice", items=TOL, when=_dec),
    Input("tc", "温度系数环", 100, kind="choice", items=TCR, when=lambda p: _dec(p) and p["n"] == 6),
    Input("R", "阻值", 4700.0, "Ω", 0.1, 999e9, when=lambda p: p["mode"] == "enc"),
    Input("tolv", "误差", 5.0, kind="choice", items=[(t.split()[1], v) for t, v in TOL], when=lambda p: p["mode"] == "enc")],
    _color, _color_draw, ["读数从离端部较近、间距较密的一侧开始，误差环通常与其他环间隔更大。", "金、银环只会出现在倍率或误差位置，不会是第 1 环。"], "色环 色码 电阻识别")

# ---- 贴片电阻 ----
EIA = {"Z": -3, "Y": -2, "R": -2, "X": -1, "S": -1, "A": 0, "B": 1, "H": 1, "C": 2, "D": 3, "E": 4, "F": 5}


def _smd(c: Ctx):
    t = c["code"].strip().upper()
    if re.fullmatch(r"0+", t):
        c.const("R", 0.0, "R")
        c.text("识别结果", "0 Ω 跨接电阻")
        return
    if re.fullmatch(r"\d{3,4}", t):
        c.const("m", int(t[:-1]), "m")
        c.const("k", int(t[-1]), "k")
        c.text("编码类型", f"{len(t)} 位数字：前 {len(t) - 1} 位为有效数字 m，末位为 10 的指数 k")
        c.step("R", "m*10**k", "Ω", "阻值", "R")
        c.text("常见误差", "±5%（E24）" if len(t) == 3 else "±1%（E96）")
    elif re.fullmatch(r"\d*R\d*", t) and len(t) >= 2:
        a, b = t.split("R")
        c.const("a", int(a or 0), "a")
        c.const("b", int(b or 0), "b")
        c.const("n", len(b), "n")
        c.text("编码类型", "R 表示小数点位置：a 为整数部分，b 为小数部分，n 为小数位数")
        c.step("R", "a+b/10**n", "Ω", "阻值", "R")
    elif re.fullmatch(r"\d\d[A-Z]", t) and t[2] in EIA and 1 <= int(t[:2]) <= 96:
        i = int(t[:2])
        c.const("m", int(round(E96[i - 1] * 100)), "m")
        c.const("k", EIA[t[2]], "k")
        c.text("编码类型", f"EIA-96：代码 {t[:2]} 对应有效数字 {c['m']}，字母 {t[2]} 对应倍率 10^{EIA[t[2]]}")
        c.step("R", "m*10**k", "Ω", "阻值", "R")
        c.text("常见误差", "±1%")
    else:
        raise ValueError("无法识别该丝印。支持 3 位、4 位数字、R 小数（4R7）和 EIA-96（01C）")


def _smd_draw(s, p, c=None):
    s.rect(0, 0, 10, 5, "#26292e", "muted", 0.1)
    s.rect(0, 0, 1.5, 5, "#c3c7cd", "muted")
    s.rect(8.5, 0, 1.5, 5, "#c3c7cd", "muted")
    s.text(5, 2.5, p["code"].strip().upper(), color="#ffffff", size=2.6)
    if c:
        s.text(5, 6.2, fmt(c["R"], "Ω"), color="accent", size=1.3)


add("smd", "贴片电阻识别", CAT, [Input("code", "丝印", "472", kind="text")], _smd, _smd_draw,
    ["0402 及更小封装通常没有丝印，应测量或查料盘标签。", "同一丝印在不同厂家可能有特殊含义，关键位置请用万用表确认。"], "SMD 丝印 EIA-96")


# ---- 惠斯通电桥 ----
def _wheat(c: Ctx):
    if c["mode"] == "bal":
        c.step("R4", "R2*R3/R1", "Ω", "平衡时的被测电阻 R4", "R_{4}")
    c.step("Ua", "Us*R2/(R1+R2)", "V", "A 点电压", "U_{A}", main=False)
    c.step("Ub", "Us*R4/(R3+R4)", "V", "B 点电压", "U_{B}", main=False)
    c.step("Uab", "Ua-Ub", "V", "电桥输出电压", "U_{AB}")
    c.step("Ro", "R1*R2/(R1+R2)+R3*R4/(R3+R4)", "Ω", "输出电阻", "R_{o}")
    if c["mode"] == "out":
        c.step("Rb", "R2*R3/R1", "Ω", "使电桥平衡所需的 R4", "R_{4,bal}", main=False)
        if abs(c["Uab"]) < 1e-9 * c["Us"]:
            c.text("状态", "电桥平衡")
    r0 = c["R2"] * c["R3"] / c["R1"]
    x = np.linspace(0.5 * r0, 1.5 * r0, 201)
    c.curve("R4 (Ω)", "输出电压 (V)", "Ω", "V", [("精确", x, c["Us"] * (c["R2"] / (c["R1"] + c["R2"]) - x / (c["R3"] + x))),
                                             ("平衡点处的线性近似", x, -c["Us"] * c["R3"] / (c["R3"] + r0) ** 2 * (x - r0))],
            marks=[(c["R4"], c["Uab"], "当前")] if x[0] <= c["R4"] <= x[-1] else [], title="输出电压随 R4 变化")


def _wheat_draw(s, p, c=None):
    s.V("Us", (0, 0), (0, 8), p["Us"])
    r4 = c["R4"] if c else p["R4"]
    for n, x, y, v, sd in (("R1", 5, 0, p["R1"], -1), ("R2", 5, 4, p["R2"], -1), ("R3", 11, 0, p["R3"], 1), ("R4", 11, 4, r4, 1)):
        s.R(n, (x, y), (x, y + 4), v, side=sd)
    s.wire((0, 0), (11, 0))
    s.wire((0, 8), (11, 8))
    s.wire((5, 4), (6.5, 4))
    s.wire((11, 4), (9.5, 4))
    s.term((6.5, 4), "A", "r")
    s.term((9.5, 4), "B", "l")
    s.gnd((0, 8))


add("wheatstone", "惠斯通电桥", CAT, [
    Input("mode", "求解", "out", kind="choice", items=[("输出电压", "out"), ("平衡时的 R4", "bal")]), Input("Us", "电源电压 Us", 5.0, "V"),
    Input("R1", "R1", 1e3, "Ω"), Input("R2", "R2", 1e3, "Ω"), Input("R3", "R3", 1e3, "Ω"), Input("R4", "R4（被测）", 1.01e3, "Ω", when=lambda p: p["mode"] == "out")],
    _wheat, _wheat_draw, ["输出端应接高输入阻抗的仪表或仪用放大器，否则需计入输出电阻的影响。", "输出与 R4 的关系是非线性的，仅在平衡点附近可按线性处理。",
                          "应变片全桥中四个桥臂同时变化，灵敏度约为单臂的 4 倍。"], "电桥 应变片 平衡")
