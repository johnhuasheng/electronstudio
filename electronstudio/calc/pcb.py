"""PCB 计算器。"""
from __future__ import annotations

import numpy as np

from ..core.units import fmt
from .engine import Calc, Ctx, Input

CAT = "PCB"
OUT: list[Calc] = []


def add(*a, **k) -> None:
    OUT.append(Calc(*a, **k))


OZ = Input("oz", "铜厚", 1.0, kind="choice", items=[("0.5 oz（17.5 µm）", .5), ("1 oz（35 µm）", 1.0), ("2 oz（70 µm）", 2.0), ("3 oz（105 µm）", 3.0)], sym="n_{oz}")
LEN = Input("l", "走线长度", 0.1, "m", sym="l")
WID = Input("w", "走线宽度", 1e-3, "m", sym="w")
TMP = Input("T", "铜箔温度", 25.0, "°C", -55, 200, sym="T", positive=False)


def _rho(c: Ctx):
    c.const("rho0", 1.724e-8, r"\rho_{20}")
    c.const("al", 0.00393, r"\alpha")
    c.step("rho", "rho0*(1+al*(T-20))", "Ω·m", f"{c['T']:g} °C 时的铜电阻率", r"\rho", main=False)


def _w_ipc(i, dT, k, oz):
    return (np.asarray(i) / (k * dT ** .44)) ** (1 / .725) / (1.378 * oz) * 2.54e-5


def _trace(c: Ctx):
    c.const("k", 0.048 if c["layer"] == "o" else 0.024, "k")
    c.step("A", "(I/(k*dT**0.44))**(1/0.725)", "mil²", "所需截面积", "A")
    c.step("h", "1.378*oz", "mil", "铜箔厚度", "h", main=False)
    c.step("wm", "A/h", "mil", "最小线宽（密耳）", "w_{mil}")
    c.step("w", "wm*2.54e-5", "m", "最小线宽", "w")
    c.text("建议线宽", f"不小于 {fmt(c['w'] * 1.3, 'm', 3)}（留约 30% 余量）")
    if c["I"] > 35 or c["w"] > 10.2e-3:
        c.warn("超出 IPC-2221 曲线的数据范围（35 A、约 10 mm 线宽），结果仅供参考。可加厚铜箔、多层并联或开窗镀锡。")
    if not 10 <= c["dT"] <= 100:
        c.warn("温升超出 IPC-2221 曲线的 10–100 °C 范围。")
    x = np.linspace(c["I"] * .05, c["I"] * 2, 100)
    c.curve("电流 (A)", "线宽 (m)", "A", "m", [("外层", x, _w_ipc(x, c["dT"], .048, c["oz"])), ("内层", x, _w_ipc(x, c["dT"], .024, c["oz"]))], marks=[(c["I"], c["w"], "当前")], title="线宽与电流（同一温升）")


def _xsec(s, p, w=None, inner=False):
    """走线截面图。"""
    s.rect(0, 2, 16, 3, "board", "muted")
    y = 3.2 if inner else 1.2
    s.rect(5, y, 6, .8, "copper", "muted")
    s.text(1, 4.3, "FR-4 基板", "l", "#ffffff", .85)
    s.dim((5, 1.3 if inner else y - .7), (11, 1.3 if inner else y - .7), "w" + (f" = {fmt(w, 'm', 3)}" if w else ""), .55)
    s.line([(11.2, y), (12.4, y)], "muted", dash=True)
    s.line([(11.2, y + .8), (12.4, y + .8)], "muted", dash=True)
    s.text(12.6, y + .4, f"h = {35 * p['oz']:g} µm", "l", "text" if not inner else "#ffffff", .85)


add("trace", "走线宽度估算", CAT, [Input("I", "电流 I", 2.0, "A", sym="I"), Input("dT", "允许温升", 10.0, "°C", 1, 200, sym=r"\Delta T"), OZ,
                              Input("layer", "位置", "o", kind="choice", items=[("外层（空气散热）", "o"), ("内层", "i")])], _trace, lambda s, p, c=None: _xsec(s, p, c["w"] if c else None, p["layer"] == "i"),
    ["采用 IPC-2221 经验公式 I = k·ΔT^0.44·A^0.725，式中 A 的单位为 mil²。", "未考虑相邻走线发热、大面积铺铜和强迫风冷；精确设计应参照 IPC-2152 或热仿真。", "长走线还应核对压降。"], "IPC-2221 载流 线宽")


def _plan(s, p, c=None, src=False):
    """走线俯视图。"""
    s.rect(0, 0, 18, 5, "board", "muted")
    s.rect(3, 1.9, 12, 1.2, "copper", None)
    for x in (3, 15):
        s.circle(x, 2.5, 1.0, "copper", None)
        s.circle(x, 2.5, .4, "bg", None)
    s.dim((3, 5.8), (15, 5.8), f"l = {fmt(p['l'], 'm', 3)}", -.65)
    s.line([(9, .9), (9, 1.8)], "#ffffff", True)
    s.line([(9, 4.1), (9, 3.2)], "#ffffff", True)
    s.text(9.4, .9, f"w = {fmt(p['w'], 'm', 3)}", "l", "#ffffff", .85)
    if src:
        s.line([(-2.5, 2.5), (-.3, 2.5)], "accent", True)
        s.text(-1.4, 1.8, f"I = {fmt(p['I'], 'A', 3)}", color="accent", size=.85)


def _cu(c: Ctx):
    _rho(c)
    c.step("h", "35e-6*oz", "m", "铜箔厚度", "h", main=False)
    c.step("R", "rho*l/(w*h)", "Ω", "走线电阻", "R")
    c.step("Rs", "rho/h", "Ω", "方块电阻", "R_{sq}")
    c.step("sq", "l/w", "", "方块数", "N_{sq}", main=False)
    x = np.linspace(-40, 125, 50)
    c.curve("温度 (°C)", "电阻 (Ω)", "°C", "Ω", [("R(T)", x, c["R"] * (1 + .00393 * (x - 20)) / (1 + .00393 * (c["T"] - 20)))], marks=[(c["T"], c["R"], "当前")], title="电阻随温度变化")


CU_NOTES = ["铜电阻率取 20 °C 时 1.724×10⁻⁸ Ω·m，温度系数 0.00393 /K。", "按直流计算；高频时趋肤效应会使电阻增大（1 MHz 时铜的趋肤深度约 66 µm）。", "蚀刻公差和电镀会使实际铜厚偏差 10%–20%。"]
add("copper", "铜箔电阻", CAT, [LEN, WID, OZ, TMP], _cu, _plan, CU_NOTES, "走线电阻 方块电阻")


def _via(c: Ctx):
    _rho(c)
    c.step("A", "pi*((d/2+t)**2-(d/2)**2)", "m²", "孔壁铜截面积", "A", main=False)
    c.step("R", "rho*H/A", "Ω", "单个过孔电阻", "R_{via}")
    c.step("Rn", "R/N", "Ω", "N 个并联", "R_{N}")
    c.step("dU", "I*Rn", "V", "总压降", r"\Delta U")
    c.step("P", "I**2*Rn", "W", "总功耗", "P")
    c.const("k", .048, "k")
    c.step("Am", "A/(2.54e-5)**2", "mil²", "孔壁铜截面积（密耳）", "A_{mil}", main=False)
    c.step("Imax", "N*k*10**0.44*Am**0.725", "A", "温升 10 °C 的估算载流（合计）", "I_{max}")
    if c["I"] > c["Imax"]:
        c.warn("电流超过 10 °C 温升的估算载流，应增加过孔数量或孔径。")
    n = np.arange(1, 21)
    c.curve("过孔数量", "总电阻 (Ω)", "个", "Ω", [("R", n, c["R"] / n)], marks=[(c["N"], c["Rn"], "当前")] if c["N"] <= 20 else [], title="并联过孔数量与电阻")


def _via_draw(s, p, c=None):
    s.rect(0, 1, 16, 6, "board", "muted")
    for y in (.4, 7):
        s.rect(3.5, y, 9, .6, "copper", None)
    s.rect(6, .4, 4, 7.2, "copper", None)
    s.rect(6.6, .4, 2.8, 7.2, "bg", None)
    s.dim((6.6, -.5), (9.4, -.5), f"d = {fmt(p['d'], 'm', 3)}", .6)
    s.dim((17, 1), (17, 7), f"H = {fmt(p['H'], 'm', 3)}", .5)
    s.line([(3.6, 4), (5.9, 4)], "#ffffff", True)
    s.text(3.4, 4, f"t = {fmt(p['t'], 'm', 3)}", "r", "#ffffff", .8)


add("via", "过孔电阻", CAT, [Input("d", "成品孔径", 0.3e-3, "m", sym="d"), Input("t", "孔壁铜厚", 25e-6, "m", sym="t"), Input("H", "板厚", 1.6e-3, "m", sym="H"), Input("N", "并联数量", 1, "个", 1, 1000, sym="N", kind="int"),
                       Input("I", "总电流", 1.0, "A", sym="I"), TMP], _via, _via_draw, CU_NOTES[:2] + ["孔壁铜厚常见为 18–25 µm。", "载流按 IPC-2221 外层公式和孔壁截面积估算，仅供参考。", "并联过孔的电流不会完全均分，应留余量。"], "过孔 载流")


def _drop(c: Ctx):
    _rho(c)
    c.step("h", "35e-6*oz", "m", "铜箔厚度", "h", main=False)
    c.const("m", c["trip"], "m")
    c.step("R", "m*rho*l/(w*h)", "Ω", "回路走线电阻", "R")
    c.step("dU", "I*R", "V", "压降", r"\Delta U")
    c.step("P", "I**2*R", "W", "走线功耗", "P")
    c.step("pc", "dU/Us*100", "%", "占电源电压比例", r"\delta")
    c.step("Ul", "Us-dU", "V", "负载端电压", "U_{L}")
    if c["pc"] > 3:
        c.warn("压降超过电源电压的 3%，建议加宽走线、加厚铜箔或缩短距离。")
    j = c["I"] / (c["w"] * c["h"]) * 1e-6
    if j > 35:
        c.warn(f"电流密度 {j:.0f} A/mm²，偏高，请用“走线宽度估算”核对温升。")
    x = np.linspace(.3, 3, 100) * c["w"]
    c.curve("线宽 (m)", "压降 (V)", "m", "V", [("ΔU", x, c["dU"] * c["w"] / x)], marks=[(c["w"], c["dU"], "当前")], title="压降与线宽")


add("drop", "走线压降", CAT, [Input("Us", "电源电压", 5.0, "V", sym="U_{s}"), Input("I", "电流", 1.0, "A", sym="I"), LEN, WID, OZ, Input("trip", "计入", 2, kind="choice", items=[("去程与回程（相同走线）", 2), ("仅去程（回程为大面积地）", 1)]), TMP],
    _drop, lambda s, p, c=None: _plan(s, p, c, True), CU_NOTES, "线损 电压降")
