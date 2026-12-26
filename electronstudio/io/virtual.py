"""虚拟下位机：没有硬件时用于测试全部功能。所有输出都会在界面标注“模拟”。

命令协议与 firmware/ 中的 STM32 示例一致：一行一条，``KEY=VALUE`` 或 ``CMD``，
以换行结束；应答行以 ``#`` 开头。
"""
from __future__ import annotations

import json
import math

import numpy as np

from ..control.pid import PID, PIDParams, Plant
from .parsers import Field, ParserConfig, build_frame


class VirtualDevice:
    key = ""
    title = ""
    desc = ""
    baud = 115200
    rate = 0.0                  # 每秒数据行数（ADC 采样率）
    parser = ParserConfig("none")

    def __init__(self) -> None:
        self.n = 0              # 已产生的采样数
        self._due = 0.0
        self._rx = bytearray()
        self._out = bytearray()
        self.rng = np.random.default_rng(20240501)

    def tick(self, dt: float) -> bytes:
        self._due += dt * self.rate
        k = int(self._due)
        self._due -= k
        if k:
            self._out += self.produce(k)
            self.n += k
        r = bytes(self._out)
        self._out.clear()
        return r

    def produce(self, k: int) -> bytes:
        return b""

    def on_rx(self, data: bytes) -> None:
        self._rx += data
        while (i := self._rx.find(b"\n")) >= 0:
            ln = bytes(self._rx[:i]).decode("utf-8", "replace").strip()
            del self._rx[:i + 1]
            if ln:
                key, _, val = ln.partition("=")
                try:
                    ok = self.command(key.strip().upper(), val.strip())
                except ValueError:
                    ok = False
                self._out += f"# {'OK' if ok else 'ERR'} {ln}\r\n".encode()
        if len(self._rx) > 4096:
            self._rx.clear()

    def command(self, key: str, val: str) -> bool:
        return False


class Echo(VirtualDevice):
    key, title, desc = "echo", "回环测试", "原样返回收到的全部字节"

    def on_rx(self, data: bytes) -> None:
        self._out += data


class CsvWave(VirtualDevice):
    key, title, desc = "csv", "四通道波形（CSV 文本）", "500 Hz 采样：5 Hz 正弦、10 Hz 方波、2 Hz 三角、带噪正弦"
    baud, rate = 230400, 500.0          # 每行约 26 字节，115200 不够用
    parser = ParserConfig("csv", names=["ch1", "ch2", "ch3", "ch4"])

    def produce(self, k: int) -> bytes:
        t = (self.n + np.arange(k)) / self.rate
        a = 1.65 + 1.2 * np.sin(2 * np.pi * 5 * t)
        b = np.where((t * 10) % 1 < 0.5, 3.3, 0.0)
        c = 3.3 * np.abs(2 * ((t * 2) % 1) - 1)
        d = 1.65 + 0.8 * np.sin(2 * np.pi * 7 * t + 1) + self.rng.normal(0, 0.03, k)
        return "".join(f"{p:.4f},{q:.4f},{r:.4f},{s:.4f}\r\n" for p, q, r, s in zip(a, b, c, d)).encode()


class BinaryAdc(VirtualDevice):
    key, title = "adcbin", "高速四通道 ADC（二进制帧）"
    desc = "10 kSa/s × 4 通道 12 位 ADC，AA 55 帧头 + 长度 + CRC16，对应 firmware/adc_scope 示例"
    baud, rate = 921600, 10000.0
    parser = ParserConfig("framed", header="AA 55", length_mode="u8", check="crc16_modbus", repeat=True,
                          fields=[Field(f"ch{i + 1}", "u16", "little", 3.3 / 4096) for i in range(4)])

    def __init__(self) -> None:
        super().__init__()
        self._pend = np.empty((4, 0))

    def produce(self, k: int) -> bytes:
        t = (self.n + np.arange(k)) / self.rate
        s = 2 * np.pi
        x = np.stack([
            1.65 + 1.0 * np.sin(s * 100 * t),
            np.where((t * 50) % 1 < 0.3, 3.0, 0.2),
            1.65 + 1.0 * np.sin(s * 100 * t - np.pi / 3) + 0.15 * np.sin(s * 300 * t),
            1.65 + 0.6 * np.sin(s * 440 * t)]) + self.rng.normal(0, 0.004, (4, k))
        codes = np.clip(np.rint(x * 4096 / 3.3), 0, 4095) * 3.3 / 4096
        self._pend = np.concatenate((self._pend, codes), axis=1)
        out = b""
        while self._pend.shape[1] >= 25:            # 每帧 25 组 = 200 字节载荷
            out += build_frame(self.parser, self._pend[:, :25])
            self._pend = self._pend[:, 25:]
        return out


class TempHumi(VirtualDevice):
    key, title, desc = "dht", "温湿度节点（JSON）", "每秒 5 条，支持 FAN=0/1、LED=0/1 控制"
    rate = 5.0
    parser = ParserConfig("json")

    def __init__(self) -> None:
        super().__init__()
        self.temp, self.humi, self.fan, self.led = 26.0, 55.0, 0, 0

    def produce(self, k: int) -> bytes:
        out = ""
        for i in range(k):
            t = (self.n + i) / self.rate
            goal = (24.0 if self.fan else 29.0) + 1.5 * math.sin(t / 40)
            self.temp += (goal - self.temp) * 0.01
            self.humi += (62 - 0.6 * (self.temp - 20) - self.humi) * 0.02
            out += json.dumps({"temp": round(self.temp + self.rng.normal(0, .03), 2),
                               "humi": round(self.humi + self.rng.normal(0, .1), 1),
                               "fan": self.fan, "led": self.led}) + "\r\n"
        return out.encode()

    def command(self, key: str, val: str) -> bool:
        if key in ("FAN", "LED"):
            setattr(self, key.lower(), int(float(val) > 0))
            return True
        return False


class Hx711Scale(VirtualDevice):
    """5 kg 悬臂梁 + HX711（增益 128）。灵敏度约 420 LSB/g，零点偏移 84213。"""
    key, title = "hx711", "HX711 电子秤（5 kg）"
    desc = "10 Hz 原始码值；LOAD=克 模拟放置砝码，TARE 去皮，对应 firmware/hx711_scale 示例"
    rate = 10.0
    parser = ParserConfig("kv")
    SENS, ZERO = 420.0, 84213.0

    def __init__(self) -> None:
        super().__init__()
        self.load = self.actual = 0.0
        self.creep = 0.0
        self.tare: float | None = None                     # 上电后的首个读数作为初始皮重
        self.zero, self.k = 0.0, 0.0                       # 由上位机写入的标定系数

    def true_raw(self, g: float) -> float:
        return self.ZERO + self.SENS * g * (1 + 2e-8 * (g - 2500) * 1.0)

    def produce(self, k: int) -> bytes:
        out = ""
        for i in range(k):
            self.actual += (self.load - self.actual) * 0.75
            self.creep += (self.actual * 2e-4 - self.creep) * 0.005
            t = (self.n + i) / self.rate
            raw = self.true_raw(self.actual + self.creep) + 60 * math.sin(t / 90) + self.rng.normal(0, 45)
            raw = max(-8388608, min(8388607, round(raw)))
            self.last = raw
            if self.tare is None:
                self.tare = raw
            w = f",w:{(raw - self.zero) / self.k:.1f}" if self.k else ""
            out += f"raw:{raw},net:{raw - self.tare:.0f}{w}\r\n"
        return out.encode()

    def command(self, key: str, val: str) -> bool:
        if key == "LOAD":
            v = float(val)
            if not 0 <= v <= 6000:
                return False
            self.load = v
        elif key == "TARE":
            self.tare = self.last
        elif key == "ZERO":
            self.zero = self.tare = float(val)
        elif key == "K" and math.isfinite(float(val)) and float(val) != 0:
            self.k = float(val)
        else:
            return False
        return True


class MotorPid(VirtualDevice):
    key, title = "motor", "直流电机 PID 控制器"
    desc = "50 Hz 上报 sp/pv/out；KP= KI= KD= SP= LIM= RUN=0/1 PWM= 可控，1 s 无 HB 心跳自动停机"
    rate = 50.0
    parser = ParserConfig("kv")
    TIMEOUT = 1.0

    def __init__(self) -> None:
        super().__init__()
        self.plant = Plant("motor", 1 / self.rate)
        self.p = PIDParams(0.05, 0.2, 0.0)
        self.pid = PID(self.p, 1 / self.rate)
        self.sp, self.run, self.pwm, self.dir = 1000.0, 0, None, 1
        self.hb: float | None = None

    def produce(self, k: int) -> bytes:
        out = ""
        for _ in range(k):
            pv = self.plant.y
            if self.hb is not None:
                self.hb += 1 / self.rate
                if self.hb > self.TIMEOUT and self.run:
                    self.run = 0
                    out += "# STOP TIMEOUT\r\n"
            if not self.run:
                u = 0.0
                self.pid.reset()
            elif self.pwm is not None:
                u = min(self.p.out_max, max(0.0, self.pwm))
            else:
                u = self.pid.step(self.sp, pv)
            self.plant.step(u)
            out += f"sp:{self.sp:.1f},pv:{pv + self.rng.normal(0, 2):.1f},out:{u:.2f},run:{self.run}\r\n"
        return out.encode()

    def command(self, key: str, val: str) -> bool:
        if key == "HB":
            self.hb = 0.0
            return True
        if key == "STOP":
            self.run = 0
            return True
        v = float(val)
        if not math.isfinite(v):
            return False
        if key in ("KP", "KI", "KD") and v >= 0:
            setattr(self.p, key.lower(), v)
        elif key == "SP":
            self.sp, self.pwm = max(0.0, min(3000.0, v)), None
        elif key == "LIM" and 0 < v <= 100:
            self.p.out_max = v
        elif key == "PWM":
            self.pwm = v
        elif key == "RUN":
            self.run = int(v > 0)
            if self.hb is not None:
                self.hb = 0.0
        else:
            return False
        return True


class SmartCar(VirtualDevice):
    key, title = "car", "智能小车"
    desc = "20 Hz 上报左右轮速、超声波距离、航向、电池电压；SPEED= TURN= STOP 可控"
    rate = 20.0
    parser = ParserConfig("kv")

    def __init__(self) -> None:
        super().__init__()
        self.v = self.w = 0.0
        self.left = self.right = self.yaw = 0.0
        self.pos, self.bat = 0.0, 8.2

    def produce(self, k: int) -> bytes:
        out, dt = "", 1 / self.rate
        for _ in range(k):
            self.left += (self.v - self.w - self.left) * 0.15
            self.right += (self.v + self.w - self.right) * 0.15
            self.pos += (self.left + self.right) / 2 * dt
            self.yaw = (self.yaw + (self.right - self.left) / 15 * dt * 57.3) % 360
            self.bat = max(6.4, self.bat - (abs(self.left) + abs(self.right) + 5) * 1e-8)
            dist = 100 + 80 * math.cos(self.pos / 60)
            out += (f"left:{self.left + self.rng.normal(0, .1):.1f},right:{self.right + self.rng.normal(0, .1):.1f},"
                    f"dist:{dist + self.rng.normal(0, .3):.1f},yaw:{self.yaw:.1f},bat:{self.bat:.2f}\r\n")
        return out.encode()

    def command(self, key: str, val: str) -> bool:
        if key == "STOP":
            self.v = self.w = 0.0
        elif key == "SPEED":
            self.v = max(-100.0, min(100.0, float(val)))
        elif key == "TURN":
            self.w = max(-50.0, min(50.0, float(val)))
        else:
            return False
        return True


class Adc8(VirtualDevice):
    key, title, desc = "adc8", "八通道 ADC（文本）", "50 Hz 采样，8 路电压，单位 V"
    rate = 50.0
    parser = ParserConfig("csv", names=[f"adc{i}" for i in range(8)])

    def produce(self, k: int) -> bytes:
        t = (self.n + np.arange(k)) / self.rate
        ch = [1.65 + (0.3 + 0.15 * i) * np.sin(2 * np.pi * (0.2 + 0.15 * i) * t + i) for i in range(8)]
        x = np.clip(np.stack(ch) + self.rng.normal(0, 0.003, (8, k)), 0, 3.3)
        x = np.rint(x / 3.3 * 4095) * 3.3 / 4095
        return "".join(",".join(f"{v:.3f}" for v in row) + "\r\n" for row in x.T).encode()


DEVICES: dict[str, type[VirtualDevice]] = {c.key: c for c in
                                           (CsvWave, BinaryAdc, Hx711Scale, MotorPid, TempHumi, SmartCar, Adc8, Echo)}
