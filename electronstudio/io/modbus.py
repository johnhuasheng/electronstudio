"""Modbus：主站（pymodbus 客户端，后台线程串行执行）与从站模拟（RTU / TCP）。"""
from __future__ import annotations

import queue
import socket
import struct
import threading
import time
from dataclasses import dataclass

import numpy as np
from PySide6.QtCore import QObject, Signal

from ..core import logbus
from .parsers import crc16_modbus

log = logbus.get("modbus")
EXC = {1: "非法功能码", 2: "非法数据地址", 3: "非法数据值", 4: "从站设备故障", 5: "确认（处理中）", 6: "从站忙", 8: "存储奇偶校验错误", 10: "网关路径不可用", 11: "网关目标设备无响应"}
AREAS = [("保持寄存器（4x，功能码 03）", "hr"), ("输入寄存器（3x，功能码 04）", "ir"), ("线圈（0x，功能码 01）", "co"), ("离散输入（1x，功能码 02）", "di")]
TYPES = ["uint16", "int16", "hex", "bin", "uint32 ABCD", "uint32 CDAB", "int32 ABCD", "int32 CDAB", "float32 ABCD", "float32 CDAB", "float32 BADC", "float32 DCBA"]


def width(t: str) -> int:
    return 2 if "32" in t else 1


def _reorder(b: bytes, o: str) -> bytes:
    return bytes(b[{"A": 0, "B": 1, "C": 2, "D": 3}[c]] for c in o)


def decode(regs: list[int], t: str) -> list[str]:
    """寄存器 → 每个寄存器对应的显示文本；32 位类型在首个寄存器显示。"""
    if width(t) == 1:
        f = {"uint16": str, "int16": lambda v: str(v - 65536 if v > 32767 else v), "hex": lambda v: f"0x{v:04X}", "bin": lambda v: f"{v:016b}"}[t]
        return [f(v) for v in regs]
    k, o = t.split()
    out = []
    for i in range(0, len(regs), 2):
        if i + 1 >= len(regs):
            out.append("（缺少低位寄存器）")
            break
        v = struct.unpack({"uint32": ">I", "int32": ">i", "float32": ">f"}[k], _reorder(struct.pack(">HH", regs[i], regs[i + 1]), o))[0]
        out += [f"{v:.7g}" if k == "float32" else str(v), "↑"]
    return out


def encode(text: str, t: str) -> list[int]:
    """文本 → 寄存器值。"""
    s = text.strip()
    if width(t) == 1:
        v = int(s, 16) if t == "hex" else int(s.replace("_", ""), 2) if t == "bin" else int(s, 0)
        if not (-32768 if t == "int16" else 0) <= v <= (32767 if t == "int16" else 65535):
            raise ValueError(f"数值超出 {t} 范围")
        return [v & 0xFFFF]
    k, o = t.split()
    try:
        b = struct.pack({"uint32": ">I", "int32": ">i", "float32": ">f"}[k], float(s) if k == "float32" else int(s, 0))
    except struct.error:
        raise ValueError(f"数值超出 {k} 范围") from None
    inv = bytearray(4)
    for i, c in enumerate(o):
        inv["ABCD".index(c)] = b[i]
    return list(struct.unpack(">HH", bytes(inv)))


@dataclass
class Link:
    kind: str = "tcp"                       # tcp / rtu / rtutcp
    host: str = "127.0.0.1"
    port: int = 502
    com: str = ""
    baud: int = 9600
    parity: str = "N"
    stop: int = 1
    timeout: float = 1.0
    retries: int = 1


class Master(QObject):
    """所有请求在同一后台线程里依次执行，界面不会阻塞。"""
    result = Signal(object)                 # (标识, 数据或 None, 错误文本, 耗时秒)
    frame = Signal(float, bool, bytes)      # 时间, 是否发送, 报文
    state = Signal(bool, str)

    def __init__(self) -> None:
        super().__init__()
        self.q: queue.Queue = queue.Queue()
        self.cli = None
        self.connected = False
        self._thr: threading.Thread | None = None

    def _trace(self, tx: bool, b: bytes) -> bytes:
        if b:
            self.frame.emit(time.time(), tx, bytes(b))
        return b

    def open(self, k: Link) -> None:
        self.close()
        self.q = queue.Queue()
        self._thr = threading.Thread(target=self._run, args=(k, self.q), daemon=True, name="modbus-master")
        self._thr.start()

    def _run(self, k: Link, q: queue.Queue) -> None:
        from pymodbus import FramerType
        from pymodbus.client import ModbusSerialClient, ModbusTcpClient
        com = dict(timeout=k.timeout, retries=k.retries, trace_packet=self._trace)
        try:
            if k.kind == "rtu":
                c = ModbusSerialClient(k.com, baudrate=k.baud, parity=k.parity, stopbits=k.stop, **com)
            else:
                c = ModbusTcpClient(k.host, port=k.port, framer=FramerType.RTU if k.kind == "rtutcp" else FramerType.SOCKET, **com)
            ok = c.connect()
        except Exception as e:                                # noqa: BLE001 驱动可能抛出多种异常
            ok, c = False, None
            log.warning("Modbus 连接异常：%s", e)
        where = k.com if k.kind == "rtu" else f"{k.host}:{k.port}"
        if not ok:
            self.state.emit(False, f"无法连接 {where}")
            return
        self.connected = True
        self.state.emit(True, where)
        while True:
            job = q.get()
            if job is None:
                break
            tag, fn, a, kw = job
            t0 = time.perf_counter()
            data, err = None, ""
            try:
                if not c.connected and not c.connect():
                    raise ConnectionError("连接已断开")
                r = getattr(c, fn)(*a, **kw)
                if r.isError():
                    err = f"从站返回异常 {r.exception_code}：{EXC.get(r.exception_code, '未知')}" if hasattr(r, "exception_code") else str(r)
                else:
                    data = r
            except Exception as e:                            # noqa: BLE001
                m = str(e)
                err = "从站无响应（超时）" if "No response" in m or "timed out" in m.lower() else m
            self.result.emit((tag, data, err, time.perf_counter() - t0))
        self.connected = False
        c.close()

    def close(self) -> None:
        if self._thr:
            self.q.put(None)
            self._thr = None
        self.connected = False

    def call(self, tag, fn: str, *a, **kw) -> None:
        self.q.put((tag, fn, a, kw))

    def pending(self) -> int:
        return self.q.qsize()

    def read(self, tag, area: str, addr: int, n: int, unit: int) -> None:
        f = {"hr": "read_holding_registers", "ir": "read_input_registers", "co": "read_coils", "di": "read_discrete_inputs"}[area]
        self.call(tag, f, addr, count=n, device_id=unit)


class Slave:
    """从站模拟：四个数据区各 65536 点。handle() 只处理 PDU，与传输方式无关。"""

    def __init__(self, unit: int = 1):
        self.unit = unit
        self.hr = np.zeros(65536, np.uint16)
        self.ir = np.zeros(65536, np.uint16)
        self.co = np.zeros(65536, np.uint8)
        self.di = np.zeros(65536, np.uint8)
        self.lock = threading.Lock()
        self.count = 0
        self.stop_ev = threading.Event()
        self._srv: socket.socket | None = None
        self._ser = None
        self.where = ""

    def handle(self, pdu: bytes) -> bytes:
        f = pdu[0]
        try:
            with self.lock:
                return bytes([f]) + self._do(f, pdu[1:])
        except IndexError:
            return bytes([f | 0x80, 2])
        except (ValueError, struct.error):
            return bytes([f | 0x80, 3])
        except NotImplementedError:
            return bytes([f | 0x80, 1])

    def _do(self, f: int, d: bytes) -> bytes:
        if f in (1, 2, 3, 4):
            a, n = struct.unpack(">HH", d[:4])
            if not 1 <= n <= (2000 if f < 3 else 125):
                raise ValueError
            if a + n > 65536:
                raise IndexError
            if f < 3:
                b = np.packbits((self.co if f == 1 else self.di)[a:a + n], bitorder="little").tobytes()
            else:
                b = (self.hr if f == 3 else self.ir)[a:a + n].astype(">u2").tobytes()
            return bytes([len(b)]) + b
        if f == 5:
            a, v = struct.unpack(">HH", d[:4])
            if v not in (0, 0xFF00):
                raise ValueError
            self.co[a] = v == 0xFF00
            return d[:4]
        if f == 6:
            a, v = struct.unpack(">HH", d[:4])
            self.hr[a] = v
            return d[:4]
        if f in (15, 16):
            a, n, k = struct.unpack(">HHB", d[:5])
            if a + n > 65536:
                raise IndexError
            b = d[5:5 + k]
            if n < 1 or k != (2 * n if f == 16 else (n + 7) // 8) or len(b) != k:
                raise ValueError
            if f == 16:
                self.hr[a:a + n] = np.frombuffer(b, ">u2")
            else:
                self.co[a:a + n] = np.unpackbits(np.frombuffer(b, np.uint8), bitorder="little")[:n]
            return d[:4]
        raise NotImplementedError

    # ---- TCP ----
    def start_tcp(self, host: str, port: int) -> int:
        s = socket.create_server((host, port))
        s.settimeout(.2)
        self._srv, self.where = s, f"{host}:{s.getsockname()[1]}"
        threading.Thread(target=self._accept, daemon=True, name="modbus-slave").start()
        return s.getsockname()[1]

    def _accept(self) -> None:
        while not self.stop_ev.is_set():
            try:
                c, _ = self._srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._serve, args=(c,), daemon=True).start()
        self._srv.close()

    def _serve(self, c: socket.socket) -> None:
        c.settimeout(.2)
        buf = b""
        with c:
            while not self.stop_ev.is_set():
                try:
                    d = c.recv(4096)
                except socket.timeout:
                    continue
                except OSError:
                    return
                if not d:
                    return
                buf += d
                while len(buf) >= 8:
                    tid, pid, n, u = struct.unpack(">HHHB", buf[:7])
                    if pid or not 2 <= n <= 260:
                        return                                # 非 Modbus TCP 数据，断开
                    if len(buf) < 6 + n:
                        break
                    pdu, buf = buf[7:6 + n], buf[6 + n:]
                    if u in (self.unit, 0, 255):
                        r = self.handle(pdu)
                        self.count += 1
                        try:
                            c.sendall(struct.pack(">HHHB", tid, 0, len(r) + 1, u) + r)
                        except OSError:
                            return

    # ---- RTU ----
    def start_rtu(self, com: str, baud: int, parity: str = "N", stop: int = 1) -> None:
        import serial
        self._ser = serial.Serial(com, baud, parity=parity, stopbits=stop, timeout=0.02)
        self.where = f"{com} @ {baud}"
        threading.Thread(target=self._rtu, args=(max(.005, 40 / baud),), daemon=True, name="modbus-slave").start()

    def _rtu(self, gap: float) -> None:
        buf, last = b"", time.monotonic()
        while not self.stop_ev.is_set():
            try:
                d = self._ser.read(256)
            except OSError as e:
                log.warning("Modbus 从站串口断开：%s", e)
                break
            now = time.monotonic()
            if d:
                buf, last = buf + d, now
            n = rtu_length(buf)
            if n and len(buf) >= n:
                f, buf = buf[:n], buf[n:]
                if crc16_modbus(f[:-2]) == int.from_bytes(f[-2:], "little") and f[0] in (self.unit, 0):
                    r = bytes([f[0]]) + self.handle(f[1:-2])
                    self.count += 1
                    if f[0]:                                  # 广播不应答
                        self._ser.write(r + crc16_modbus(r).to_bytes(2, "little"))
            elif buf and now - last > max(gap, .05):          # 帧间超时：丢弃残帧
                buf = b""
        self._ser.close()

    def stop(self) -> None:
        self.stop_ev.set()


def rtu_length(b: bytes) -> int:
    """RTU 请求帧长度（含 CRC）；信息不足时返回 0。"""
    if len(b) < 2:
        return 0
    if b[1] in (15, 16):
        return 9 + b[6] if len(b) > 6 else 0
    return 8
