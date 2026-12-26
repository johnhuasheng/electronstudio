"""内置案例工程。每个案例对应一个虚拟设备，也可连接运行同名固件示例的真实 STM32。"""
from __future__ import annotations

from .model import new_item as I
from .model import new_project

CN = "未连接硬件时可选择对应的虚拟设备运行，画面会标注“模拟”。"
G, R, Y, B, V = "#3fb768", "#e5605a", "#e0a43a", "#3d8bf2", "#c58af9"


def _p(name, dev, note, items, w=1100, h=640):
    p = new_project(name, w, h)
    p.update(device=dev, note=note + CN)
    p["items"] = [I("text", 24, 14, w=600, h=36, text=name, size=18, bold=True), *items]
    return p


def scale():
    k = 1 / 420
    return _p("STM32 电子秤", "hx711", "串口上报 raw、net 原始码，net 以上电首个读数或去皮时的码值为零。换算系数 k 来自传感器标定，更换传感器后请重新标定。", [
        I("num", 24, 64, w=520, h=190, title="净重", var="net", k=k, unit="g", dec=1, alarm=True, alo=-50, ahi=5000),
        I("gauge", 570, 60, w=250, h=250, title="量程占用", var="net", k=k / 50, unit="%", dec=1, lo=0, hi=100, alarm=True, alo=-5, ahi=95),
        I("num", 24, 270, w=250, h=80, title="原始码值", var="raw", unit="", dec=0, color=V), I("led", 300, 265, w=100, h=90, title="有载荷", var="net", op=">", th=4200, color=G),
        I("led", 430, 265, w=100, h=90, title="超载", var="net", op=">", th=2100000, color=R, blink=True), I("button", 850, 80, w=210, h=60, title="去皮", cmd="TARE"),
        I("text", 850, 160, w=230, h=28, text="以下按钮仅用于虚拟设备", size=10, color=Y),
        *[I("button", 850 + 108 * (i % 2), 192 + 52 * (i // 2), w=102, h=44, title=f"放 {g} g" if g else "取下砝码", cmd=f"LOAD={g}", color="#5b6675") for i, g in enumerate((0, 100, 500, 1000, 2000, 5000))],
        I("line", 24, 370, w=1050, h=250, title="原始码值变化（去皮后）", vars="net", span=60)])


def climate():
    return _p("温湿度监控", "dht", "串口上报 JSON：temp、humi、fan、led。", [
        I("thermo", 24, 64, w=120, h=320, title="温度", var="temp", unit="°C", lo=0, hi=50, alarm=True, alo=5, ahi=35), I("gauge", 170, 64, w=250, h=250, title="湿度", var="humi", unit="%RH", dec=1, color="#22d3ee"),
        I("num", 440, 64, w=230, h=100, title="温度", var="temp", unit="°C", dec=2, color=R), I("num", 440, 180, w=230, h=100, title="湿度", var="humi", unit="%RH", dec=1, color="#22d3ee"),
        I("switch", 700, 64, w=170, h=76, title="风扇", var="fan", on="FAN=1", off="FAN=0"), I("switch", 700, 156, w=170, h=76, title="照明", var="led", on="LED=1", off="LED=0", color=Y),
        I("led", 900, 64, w=110, h=90, title="高温报警", var="temp", op=">", th=30, color=R, blink=True), I("table", 700, 250, w=370, h=134, title="当前数据"),
        I("line", 24, 404, w=520, h=216, title="温度趋势 (°C)", vars="temp", span=120), I("line", 556, 404, w=520, h=216, title="湿度趋势 (%RH)", vars="humi", span=120)])


def motor():
    return _p("直流电机控制", "motor", "串口上报 sp、pv、out、run。命令 SP、PWM、RUN、STOP。", [
        I("gauge", 24, 64, w=290, h=290, title="转速", var="pv", unit="r/min", dec=0, lo=0, hi=3000, alarm=True, alo=-100, ahi=2700), I("bar", 340, 64, w=330, h=80, title="PWM 占空比", var="out", unit="%", dec=1, color=Y),
        I("num", 340, 160, w=160, h=90, title="设定转速", var="sp", unit="r/min", dec=0), I("num", 510, 160, w=160, h=90, title="实际转速", var="pv", unit="r/min", dec=0, color=G), I("led", 340, 262, w=100, h=92, title="运行", var="run", op=">=", th=1),
        I("slider", 700, 64, w=370, h=90, title="设定转速", lo=0, hi=2500, step=50, cmd="SP={v:.0f}", unit="r/min"), I("slider", 700, 166, w=370, h=90, title="开环占空比（直接给定 PWM）", lo=0, hi=100, step=1, cmd="PWM={v:.0f}", unit="%", color=Y),
        I("button", 700, 276, w=175, h=70, title="启动", cmd="RUN=1", color=G, confirm=True), I("button", 895, 276, w=175, h=70, title="停止", cmd="STOP", color=R),
        I("line", 24, 374, w=1050, h=246, title="转速 (r/min)", vars="sp, pv", span=15)])


def car():
    return _p("智能小车监控", "car", "串口上报 left、right、dist、yaw、bat。方向按钮为点动：按下运动，松开停止。", [
        I("gauge", 24, 64, w=200, h=200, title="左轮", var="left", unit="cm/s", lo=-100, hi=100, dec=1), I("gauge", 240, 64, w=200, h=200, title="右轮", var="right", unit="cm/s", lo=-100, hi=100, dec=1, color=G),
        I("gauge", 456, 64, w=200, h=200, title="航向", var="yaw", unit="°", lo=0, hi=360, dec=0, color=V), I("bar", 24, 284, w=310, h=76, title="前方距离", var="dist", unit="cm", lo=0, hi=200, color="#22d3ee", alarm=True, alo=30, ahi=400),
        I("bar", 346, 284, w=310, h=76, title="电池电压", var="bat", unit="V", lo=6, hi=8.4, dec=2, color=G, alarm=True, alo=6.8, ahi=9), I("led", 680, 270, w=100, h=90, title="障碍物", var="dist", op="<", th=30, color=R, blink=True),
        I("button", 840, 70, w=100, h=60, title="前进", cmd="SPEED=60", rel="STOP"), I("button", 730, 138, w=100, h=60, title="左转", cmd="TURN=20", rel="STOP"), I("button", 840, 138, w=100, h=60, title="停止", cmd="STOP", color=R),
        I("button", 950, 138, w=100, h=60, title="右转", cmd="TURN=-20", rel="STOP"), I("button", 840, 206, w=100, h=60, title="后退", cmd="SPEED=-60", rel="STOP"), I("slider", 800, 280, w=270, h=80, title="巡航速度", lo=-100, hi=100, step=5, cmd="SPEED={v:.0f}", unit="cm/s"),
        I("line", 24, 380, w=520, h=240, title="轮速 (cm/s)", vars="left, right", span=20), I("line", 556, 380, w=520, h=240, title="距离 (cm)", vars="dist", span=20)])


def pid():
    return _p("PID 参数调节", "motor", "在线修改 KP、KI、KD，观察阶跃响应。需要指标分析和多组对比时，请使用“PID 调参助手”。", [
        I("line", 24, 64, w=730, h=340, title="设定值与实际值", vars="sp, pv", span=10), I("line", 24, 416, w=730, h=200, title="控制输出 (%)", vars="out", span=10),
        I("input", 780, 64, w=290, h=64, title="KP", lo=0, hi=10, cmd="KP={v}", dec=4), I("input", 780, 138, w=290, h=64, title="KI", lo=0, hi=50, cmd="KI={v}", dec=4), I("input", 780, 212, w=290, h=64, title="KD", lo=0, hi=10, cmd="KD={v}", dec=5),
        I("knob", 780, 290, w=140, h=150, title="设定值", lo=0, hi=2500, step=100, cmd="SP={v:.0f}", unit="r/min"), I("knob", 930, 290, w=140, h=150, title="输出限幅", lo=10, hi=100, step=5, cmd="LIM={v:.0f}", unit="%", color=Y),
        I("num", 780, 454, w=140, h=76, title="实际值", var="pv", dec=0, color=G), I("led", 950, 450, w=100, h=84, title="运行", var="run", op=">=", th=1),
        I("button", 780, 546, w=140, h=66, title="启动", cmd="RUN=1", color=G, confirm=True), I("button", 930, 546, w=140, h=66, title="停止", cmd="STOP", color=R)])


def adc():
    C = ("#f5d90a", "#22d3ee", "#5be37d", "#c58af9", "#ff9f43", "#ff6b81", "#7aa2ff", "#b8e04a")
    return _p("多通道 ADC 采集", "adc8", "串口上报 8 路电压 adc0–adc7（V）。高速波形请使用虚拟示波器。", [
        *[I("num", 24 + 132 * i, 64, w=126, h=80, title=f"通道 {i}", var=f"adc{i}", unit="V", dec=3, color=C[i]) for i in range(8)],
        *[I("bar", 24 + 132 * i, 152, w=126, h=56, title="", var=f"adc{i}", unit="V", dec=2, lo=0, hi=3.3, color=C[i]) for i in range(8)],
        I("wave", 24, 222, w=690, h=398, title="波形（最近 300 点）", vars=",".join(f"adc{i}" for i in range(4)), n=300, auto=False, lo=0, hi=3.3), I("table", 730, 222, w=346, h=398, title="统计", dec=3)])


CASES = {"STM32 电子秤": scale, "温湿度监控": climate, "直流电机控制": motor, "智能小车监控": car, "PID 参数调节": pid, "多通道 ADC 采集": adc}
