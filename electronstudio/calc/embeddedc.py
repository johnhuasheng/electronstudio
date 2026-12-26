"""嵌入式计算器。"""
from __future__ import annotations

import math

import numpy as np

from ..core.units import fmt
from ..embedded.stm32 import timer_for_rate
from .engine import Calc, Ctx, Input

CAT = "嵌入式"
OUT: list[Calc] = []


def add(*a, **k) -> None:
    OUT.append(Calc(*a, **k))


BITS = Input("n", "分辨率", 12, kind="choice", items=[(f"{b} 位", b) for b in (6, 8, 10, 12, 14, 16, 18, 20, 24)], sym="n")


def _adc(c: Ctx):
    c.step("LSB", "Vref/2**n", "V", "分辨率（1 LSB）", "LSB")
    if c["mode"] == "v":
        if c["Ui"] > c["Vref"]:
            raise ValueError("输入电压高于参考电压，超出量程，可能损坏引脚")
        c.step("N", "min(floor(Ui/LSB),2**n-1)", "", "转换结果（十进制）", "N", digits=9)
        c.text("转换结果（十六进制）", f"0x{int(c['N']):X}")
        c.step("Ur", "N*LSB", "V", "由结果还原的电压", "U'")
        c.step("e", "Ui-Ur", "V", "量化误差", r"\varepsilon", main=False)
    else:
        if c["Nin"] >= 2 ** c["n"]:
            raise ValueError(f"读数超出 {c['n']} 位范围（最大 {2 ** c['n'] - 1}）")
        c.step("Ur", "Nin*LSB", "V", "对应电压", "U")
    c.step("SNR", "6.02*n+1.76", "dB", "理想信噪比", "SNR", main=False)
    u = c["Ur"]
    k0 = max(0, int(u / c["LSB"]) - 4)
    ks = np.arange(k0, min(k0 + 9, 2 ** c["n"]))
    x = np.repeat(np.append(ks, ks[-1] + 1), 2)[1:-1] * c["LSB"]
    c.curve("输入电压 (V)", "输出码", "V", "", [("转换特性（局部）", x, np.repeat(ks, 2))], title="工作点附近的量化特性")


def _adc_draw(s, p, c=None):
    s.ic("U1", 6, 0, 7, 6, {"VREF+": ("L", 1.0), "ADC_IN": ("L", 4.0), "GND": ("B", 3.5)}, "STM32")
    s.V("Vref", (0, 1), (0, 7), p["Vref"])
    s.wire((0, 1), (5, 1))
    s.wire((3.5, 4), (5, 4))
    s.term((3.5, 4), "Ui", "l")
    s.wire((0, 7), (9.5, 7))
    s.gnd((9.5, 7))


add("adc", "ADC 分辨率", CAT, [Input("mode", "求解", "v", kind="choice", items=[("由电压求读数", "v"), ("由读数求电压", "n")]), BITS, Input("Vref", "参考电压 Vref", 3.3, "V", sym="V_{ref}"),
                          Input("Ui", "输入电压 Ui", 1.5, "V", positive=False, when=lambda p: p["mode"] == "v"), Input("Nin", "ADC 读数", 2048, "", 0, 2 ** 24, sym="N", kind="int", positive=False, when=lambda p: p["mode"] == "n")],
    _adc, _adc_draw, ["按 LSB = Vref / 2^n 计算。部分资料用 2^n − 1 作分母，12 位时两者相差约 0.024%。", "实际有效位数受噪声、参考电压精度和非线性限制，STM32F1 内部 ADC 通常约 10 至 10.5 位。",
                      "输入不得超过 VDDA；信号源内阻过大时应延长采样时间。"], "模数转换 量化")


def _dac(c: Ctx):
    c.step("LSB", "Vref/(2**n-1)", "V", "每个码的电压", "LSB")
    if c["mode"] == "v":
        if c["Uo"] > c["Vref"]:
            raise ValueError("目标电压高于参考电压，DAC 无法输出")
        c.step("N", "round(Uo/LSB)", "", "DAC 数据（十进制）", "N", digits=9)
        c.text("DAC 数据（十六进制）", f"0x{int(c['N']):X}")
        c.step("Ua", "N*LSB", "V", "实际输出电压", "U_{o}'")
        c.step("e", "Ua-Uo", "V", "量化误差", r"\varepsilon", main=False)
    else:
        if c["Nin"] >= 2 ** c["n"]:
            raise ValueError(f"数据超出 {c['n']} 位范围（最大 {2 ** c['n'] - 1}）")
        c.step("Ua", "Nin*LSB", "V", "输出电压", "U_{o}")
    m = 2 ** c["n"] - 1
    c.curve("DAC 数据", "输出电压 (V)", "", "V", [("理想", [0, m], [0, c["Vref"]])], marks=[(c["Ua"] / c["LSB"], c["Ua"], "当前")], title="转换特性")
    if c["Ua"] < 0.2 or c["Ua"] > c["Vref"] - 0.2:
        c.warn("STM32 开启输出缓冲时，距地和 VREF+ 各约 0.2 V 的范围内线性较差；需要满摆幅时应关闭缓冲并外接运放。")


def _dac_draw(s, p, c=None):
    s.ic("U1", 5, 0, 9, 6, {"VREF+": ("L", 1.0), "DAC_OUT": ("R", 4.5), "GND": ("B", 3.5)}, "STM32")
    s.V("Vref", (1, 1), (1, 7), p["Vref"])
    s.wire((1, 1), (4, 1))
    s.wire((1, 7), (8.5, 7))
    s.gnd((8.5, 7))
    s.wire((15, 4.5), (20, 4.5))
    s.R("RL", (18, 4.5), (18, 8), label="≥ 5 kΩ")
    s.gnd((18, 8))
    s.term((20, 4.5), "Uo")


add("dac", "DAC 输出", CAT, [Input("mode", "求解", "v", kind="choice", items=[("由电压求数据", "v"), ("由数据求电压", "n")]), BITS, Input("Vref", "参考电压 Vref", 3.3, "V", sym="V_{ref}"),
                          Input("Uo", "目标电压 Uo", 1.65, "V", sym="U_{o}", positive=False, when=lambda p: p["mode"] == "v"),
                          Input("Nin", "DAC 数据", 2048, "", 0, 2 ** 24, sym="N", kind="int", positive=False, when=lambda p: p["mode"] == "n")], _dac, _dac_draw,
    ["按 STM32 参考手册的公式 Uo = Vref × DOR / (2^n − 1) 计算。", "STM32F103C8T6 没有 DAC，F103RC 及以上型号才有（PA4、PA5）。", "输出缓冲开启时负载电阻不应小于 5 kΩ。"], "数模转换")


def _saw(c: Ctx, arr: int, tc: float, ccr: int | None = None):
    T = (arr + 1) * tc
    t = np.concatenate([[k * T, (k + 1) * T, (k + 1) * T] for k in range(3)])
    ser = [("CNT", t, np.tile([0, arr, 0], 3))]
    if ccr is not None:
        ser.append(("CCR", t[[0, -1]], np.array([ccr, ccr])))
        tt = np.concatenate([[k * T, k * T + ccr * tc, k * T + ccr * tc, (k + 1) * T] for k in range(3)])
        ser.append(("PWM 输出（示意高度）", tt, np.tile([1.15 * arr, 1.15 * arr, 0, 0], 3)))
    c.curve("时间 (s)", "计数值", "s", "", ser, title="计数器波形（向上计数）")


def _tim(c: Ctx):
    psc, arr, _ = timer_for_rate(c["clk"], c["ft"], c["bits"])
    c.text("寄存器设置", f"PSC = {psc}　ARR = {arr}")
    c.const("PSC", psc, "PSC")
    c.const("ARR", arr, "ARR")
    c.step("fc", "clk/(PSC+1)", "Hz", "计数频率", "f_{CNT}")
    c.step("f", "clk/((PSC+1)*(ARR+1))", "Hz", "实际更新频率", "f_{UEV}", digits=7)
    c.step("T", "1/f", "s", "更新周期", "T")
    c.step("e", "(f-ft)/ft*1e6", "ppm", "频率误差", r"\delta")
    if abs(c["e"]) > 100:
        c.warn("在整数分频下无法精确得到目标频率，可换用更高的定时器时钟。")
    _saw(c, arr, 1 / c["fc"])


def _tim_draw(s, p, c=None):
    v = (lambda k: str(int(c[k]))) if c else (lambda k: "?")
    s.text(-0.3, 1.5, "TIMxCLK", "r", "accent")
    s.arrow((0, 1.5), (2, 1.5))
    s.block(2, 0, 5, 3, "预分频器", f"÷({v('PSC')}+1)")
    s.arrow((7, 1.5), (9, 1.5))
    s.block(9, 0, 5, 3, "计数器 CNT", f"0 … {v('ARR')}")
    s.block(9, 5, 5, 2.4, "自动重装载", f"ARR = {v('ARR')}")
    s.arrow((11.5, 5), (11.5, 3))
    s.arrow((14, 1.5), (16.5, 1.5))
    s.text(16.8, 1.5, "更新事件 UEV", "l", "accent")
    if c:
        s.text(16.8, 2.6, fmt(c["f"], "Hz"), "l", "muted")
        s.text(8, -0.8, fmt(c["fc"], "Hz"), color="muted", size=.85)
        s.text(-0.3, 2.6, fmt(p["clk"], "Hz"), "r", "muted")


_clk = Input("clk", "定时器时钟", 72e6, "Hz", sym="f_{TIM}")
_bits = Input("bits", "计数器位数", 16, kind="choice", items=[("16 位", 16), ("32 位（TIM2/TIM5，F4 等）", 32)])
add("timer", "STM32 定时器配置", CAT, [_clk, Input("ft", "目标更新频率", 1000.0, "Hz", sym="f_{0}"), _bits], _tim, _tim_draw,
    ["自动选取误差最小的组合；误差相同时取较小的 PSC，使 ARR 最大、分辨率最高。", "APB 预分频不为 1 时，定时器时钟是 APB 时钟的 2 倍。F103 在 72 MHz 主频下，所有定时器时钟均为 72 MHz。",
     "向上计数模式；中央对齐模式的频率减半。"], "TIM PSC ARR 定时中断")


def _pwmt(c: Ctx):
    if c["mode"] == "auto":
        psc, arr, _ = timer_for_rate(c["clk"], c["ft"], c["bits"])
        c.const("PSC", psc, "PSC")
        c.const("ARR", arr, "ARR")
        c.step("CCR", "round(Dt/100*(ARR+1))", "", "比较寄存器", "CCR", digits=9)
        c.text("寄存器设置", f"PSC = {psc}　ARR = {arr}　CCR = {c['CCR']}")
    elif c["CCR"] > c["ARR"] + 1:
        raise ValueError("CCR 大于 ARR + 1，输出恒为有效电平")
    c.step("f", "clk/((PSC+1)*(ARR+1))", "Hz", "PWM 频率", "f_{PWM}", digits=7)
    c.step("D", "CCR/(ARR+1)*100", "%", "占空比", "D")
    c.step("tH", "CCR*(PSC+1)/clk", "s", "高电平时间", "t_{H}")
    c.step("res", "100/(ARR+1)", "%", "占空比分辨率", r"\Delta D")
    c.step("nb", "log2(ARR+1)", "位", "等效分辨率", "N", main=False)
    if c["ARR"] < 99:
        c.warn("占空比分辨率低于 1%，应降低 PWM 频率或提高定时器时钟。")
    _saw(c, int(c["ARR"]), (c["PSC"] + 1) / c["clk"], int(c["CCR"]))


def _pwmt_draw(s, p, c=None):
    v = (lambda k: str(int(c[k]))) if c else (lambda k: "?")
    s.block(0, 0, 5, 3, "预分频器", f"÷({v('PSC')}+1)")
    s.arrow((5, 1.5), (7, 1.5))
    s.block(7, 0, 5, 3, "计数器 CNT", f"0 … {v('ARR')}")
    s.arrow((12, 1.5), (14, 1.5))
    s.block(14, 0, 5, 3, "比较器", "CNT < CCR")
    s.block(14, 5, 5, 2.4, "比较寄存器", f"CCR = {v('CCR')}")
    s.arrow((16.5, 5), (16.5, 3))
    s.arrow((19, 1.5), (21, 1.5))
    s.text(21.3, 1.5, "CHx", "l", "accent")
    s.block(7, 5, 5, 2.4, "自动重装载", f"ARR = {v('ARR')}")
    s.arrow((9.5, 5), (9.5, 3))
    s.arrow((-2, 1.5), (0, 1.5))
    s.text(-2.3, 1.5, fmt(p["clk"], "Hz"), "r", "accent")


_m = lambda p: p["mode"] == "man"  # noqa: E731
add("pwmt", "PWM 频率与占空比", CAT, [Input("mode", "方式", "auto", kind="choice", items=[("由频率和占空比求寄存器", "auto"), ("由寄存器求频率和占空比", "man")]), _clk,
                                 Input("ft", "目标频率", 20e3, "Hz", sym="f_{0}", when=lambda p: not _m(p)), Input("Dt", "目标占空比", 35.0, "%", 0, 100, sym="D_{0}", positive=False, when=lambda p: not _m(p)),
                                 Input("bits", "计数器位数", 16, kind="choice", items=_bits.items, when=lambda p: not _m(p)),
                                 Input("PSC", "PSC", 0, "", 0, 65535, sym="PSC", kind="int", positive=False, when=_m), Input("ARR", "ARR", 3599, "", 1, 2 ** 32 - 1, sym="ARR", kind="int", when=_m),
                                 Input("CCR", "CCR", 1260, "", 0, 2 ** 32, sym="CCR", kind="int", positive=False, when=_m)], _pwmt, _pwmt_draw,
    ["PWM 模式 1、向上计数、高电平有效：CNT < CCR 时输出高电平。", "电机驱动常用 10–20 kHz，舵机为 50 Hz（高电平 0.5–2.5 ms）。", "运行中修改 CCR 应开启预装载（OCxPE），避免出现毛刺。"], "TIM CCR 占空比 舵机")


def _baud(c: Ctx):
    o = c["over"]
    c.step("DIV", "clk/(over*baud)", "", "分频系数", "USARTDIV", digits=7)
    if c["DIV"] < 1:
        raise ValueError("波特率过高：分频系数小于 1")
    k = round(c["clk"] / c["baud"])                          # 以 1/16（或 1/8）为单位取整后的总分频
    if k > 0xFFFF * (1 if o == 16 else 1):
        raise ValueError("波特率过低：分频系数超出寄存器范围")
    c.const("K", k, "K")
    man, frac = divmod(k, o)
    brr = (man << 4) | frac
    c.text("BRR 寄存器", f"0x{brr:04X}（整数部分 {man}，小数部分 {frac}/{o}）")
    c.step("Br", "clk/K", "bit/s", "实际波特率", "Baud'", digits=7)
    c.step("e", "(Br-baud)/baud*100", "%", "波特率误差", r"\delta")
    c.const("nb", 1 + c["data"] + (0 if c["par"] == "N" else 1) + c["stop"], "n")
    c.step("tb", "1/Br", "s", "每位时间", "t_{b}", main=False)
    c.step("tf", "nb/Br", "s", "每帧时间", "t_{f}")
    c.step("thr", "Br/nb", "B/s", "最大吞吐率", "R")
    if abs(c["e"]) > 2:
        c.warn("波特率误差超过 2%，收发双方累计误差可能导致误码。")
    bits = [1, 0] + [(0x55 >> i) & 1 for i in range(c["data"])]
    if c["par"] != "N":
        n1 = sum(bits[2:])
        bits.append((n1 & 1) if c["par"] == "E" else 1 - (n1 & 1))
    bits += [1] * math.ceil(c["stop"]) + [1]
    t = np.repeat(np.arange(len(bits) + 1), 2)[1:-1] * c["tb"]
    c.curve("时间 (s)", "TX 电平", "s", "", [("数据 0x55", t, np.repeat(bits, 2))], title="一帧数据的波形（0x55，低位在前）")


def _baud_draw(s, p, c=None):
    s.ic("U1", 0, 0, 6, 6, {"TX": ("R", 1.0), "RX": ("R", 3.0), "GND": ("R", 5.0)}, "STM32")
    s.ic("U2", 13, 0, 6, 6, {"RXD": ("L", 1.0), "TXD": ("L", 3.0), "GND ": ("L", 5.0)}, "串口设备")
    s.wire((7, 1), (12, 1))
    s.wire((7, 3), (12, 3))
    s.wire((7, 5), (12, 5))
    s.gnd((9.5, 5))
    s.line([(8.5, .5), (10.5, .5)], "accent", True)
    s.line([(10.5, 2.5), (8.5, 2.5)], "accent", True)


add("baud", "串口波特率", CAT, [Input("clk", "USART 时钟", 72e6, "Hz", sym="f_{CK}"), Input("baud", "目标波特率", 115200.0, "bit/s", sym="Baud"),
                          Input("over", "过采样", 16, kind="choice", items=[("16 倍（F1 固定）", 16), ("8 倍（F4 等可选）", 8)], sym="n_{os}"), Input("data", "数据位", 8, kind="choice", items=[("7", 7), ("8", 8), ("9", 9)]),
                          Input("par", "校验", "N", kind="choice", items=[("无", "N"), ("奇", "O"), ("偶", "E")]), Input("stop", "停止位", 1.0, kind="choice", items=[("1", 1.0), ("1.5", 1.5), ("2", 2.0)])], _baud, _baud_draw,
    ["USART1 挂在 APB2（F103 为 72 MHz），USART2/3 挂在 APB1（36 MHz）。", "收发双方的合计误差建议小于 2%。", "TX 与 RX 交叉连接并且必须共地；3.3 V 与 5 V 器件相连时应核对引脚是否耐 5 V。"], "BRR UART 波特率误差")


def _enc(c: Ctx):
    c.step("Nr", "PPR*mul*g", "", "输出轴每转计数", "N_{r}", digits=9)
    c.step("n", "dN/Nr/Ts*60", "r/min", "输出轴转速", "n")
    c.step("w", "n*2*pi/60", "rad/s", "角速度", r"\omega", main=False)
    c.step("dn", "60/(Nr*Ts)", "r/min", "测速分辨率", r"\Delta n")
    c.step("fe", "abs(dN)/Ts/mul", "Hz", "编码器单相脉冲频率", "f_{A}", main=False)
    if c["d"] > 0:
        c.step("v", "pi*d*n/60", "m/s", "轮子线速度", "v")
    if abs(c["dN"]) < 20:
        c.warn("采样周期内计数过少，M 法误差大。可延长采样周期，低速时改用 T 法（测脉冲周期）。")
    if abs(c["dN"]) > 32767:
        c.warn("计数超过 16 位有符号范围，应缩短采样周期或使用 32 位定时器。")
    x = np.linspace(0, 2 * abs(c["dN"]) + 1, 50)
    c.curve("每周期计数", "转速 (r/min)", "", "r/min", [("n", x, x / c["Nr"] / c["Ts"] * 60)], marks=[(abs(c["dN"]), abs(c["n"]), "当前")], title="计数与转速")


def _enc_draw(s, p, c=None):
    s.block(0, 0, 4.5, 4, "电机", f"减速比 {p['g']:g}")
    s.line([(4.5, 2), (6, 2)], "wire", w=3)
    s.block(6, 0, 4.5, 4, "编码器", f"{p['PPR']:g} 线")
    for y, k in ((1, "A 相"), (3, "B 相")):
        s.arrow((10.5, y), (15.5, y))
        s.text(13, y - .5, k, color="muted", size=.85)
    s.block(15.5, 0, 6, 4, "TIMx 编码器模式", f"{p['mul']} 倍频")
    for k, (y, o) in enumerate(((6.2, 0), (8.2, .5))):
        pts = [(1, y + 1)]
        for i in range(8):
            x = 2 + o + 2 * i
            pts += [(x, y + 1), (x, y), (x + 1, y), (x + 1, y + 1)]
        s.line(pts + [(19, y + 1)], "accent" if k == 0 else "ok")
        s.text(.6, y + .5, "AB"[k], "r")
    s.text(19.4, 7.7, "A 超前 B 90° 为正转", "l", "muted", .85)


add("encoder", "编码器测速", CAT, [Input("PPR", "编码器线数（每转脉冲数）", 13, "线", 1, 1e6, sym="PPR", kind="int"), Input("mul", "倍频", 4, kind="choice", items=[("1 倍频", 1), ("2 倍频", 2), ("4 倍频", 4)], sym="m"),
                             Input("g", "减速比", 30.0, "", 0.001, 1e5, sym="i"), Input("Ts", "采样周期", 0.01, "s", sym="T_{s}"), Input("dN", "周期内计数变化", 52, "", -1e9, 1e9, sym=r"\Delta N", kind="int", positive=False),
                             Input("d", "轮径（0 表示不计算）", 0.065, "m", sym="d", positive=False)], _enc, _enc_draw,
    ["采用 M 法测速：固定时间内计数。", "编码器装在电机轴上时，减速比填齿轮箱减速比；装在输出轴上时填 1。", "计数差应按有符号 16 位整数计算，这样计数器溢出时结果仍正确。"], "测速 M法 霍尔")


def _step(c: Ctx):
    c.step("Nr", "360/a*m*g", "", "负载每转脉冲数", "N_{r}", digits=9)
    c.step("f", "n*Nr/60", "Hz", "匀速脉冲频率", "f")
    c.step("res", "360/Nr", "°", "每脉冲角度", r"\theta_{p}")
    if c["lead"] > 0:
        c.step("mm", "lead/Nr", "m", "每脉冲位移", "s_{p}")
        c.step("v", "n*lead/60", "m/s", "直线速度", "v")
    c.step("acc", "f/ta", "Hz/s", "脉冲加速度", r"\alpha", main=False)
    c.step("Na", "f*ta/2", "", "加速段脉冲数", "N_{a}")
    if c["f"] > 200e3:
        c.warn("脉冲频率超过 200 kHz，多数驱动器（如 A4988、TB6600）无法可靠响应，应减小细分。")
    if c["n"] * c["g"] > 1000:
        c.warn("电机轴转速超过 1000 r/min，步进电机力矩会明显下降，可能丢步。")
    t = np.array([0, c["ta"], 3 * c["ta"], 4 * c["ta"]])
    c.curve("时间 (s)", "脉冲频率 (Hz)", "s", "Hz", [("梯形加减速", t, np.array([0, c["f"], c["f"], 0]))], title="梯形加减速曲线（匀速段长度为示意）")


def _step_draw(s, p, c=None):
    s.ic("U1", 0, 0, 5, 7, {"PUL": ("R", 1.0), "DIR": ("R", 3.0), "GND": ("R", 6.0)}, "STM32")
    s.ic("U2", 9, 0, 6, 7, {"STEP": ("L", 1.0), "DIR ": ("L", 3.0), "GND ": ("L", 6.0), "A+": ("R", 1.0), "A-": ("R", 2.6), "B+": ("R", 4.4), "B-": ("R", 6.0)}, "驱动器")
    s.wire((6, 1), (8, 1))
    s.wire((6, 3), (8, 3))
    s.wire((6, 6), (8, 6))
    s.gnd((7, 6))
    s.L("La", (18, 1), (18, 2.6), label="A 相")
    s.L("Lb", (18, 4.4), (18, 6), label="B 相")
    for y in (1, 2.6, 4.4, 6):
        s.wire((16, y), (18, y))


add("stepper", "步进电机脉冲", CAT, [Input("n", "负载目标转速", 120.0, "r/min", sym="n"), Input("a", "步距角", 1.8, "°", 0.01, 90, sym=r"\theta"), Input("m", "细分", 16, kind="choice", items=[(f"{k} 细分" if k > 1 else "整步", k) for k in (1, 2, 4, 8, 16, 32, 64, 128, 256)], sym="m"),
                               Input("g", "减速比", 1.0, "", 0.001, 1e4, sym="i"), Input("lead", "丝杠导程或带轮周长（0 表示不计算）", 0.008, "m", sym="p", positive=False), Input("ta", "加速时间", 0.2, "s", sym="t_{a}")], _step, _step_draw,
    ["1.8° 步距角对应 200 步/转。", "细分提高平稳性，但不等于提高绝对精度。", "启动频率应低于电机的空载启动频率，否则必须加减速。"], "步进 细分 脉冲频率")
