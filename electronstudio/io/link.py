"""统一的设备连接层：串口、虚拟串口、TCP、UDP。

线程模型：每个连接一个读线程和一个写线程；解析在读线程完成。
高速消费者（示波器）用 ``add_sink`` 在读线程直接取数；界面消费者用 Qt 信号，
信号按约 25 ms 合并，且待处理队列有上限，界面卡顿时不会无限占用内存。
"""
from __future__ import annotations

import queue
import socket
import threading
import time
from collections import deque
from typing import Callable

import serial
from serial.tools import list_ports
from PySide6.QtCore import QObject, Qt, Signal

from ..core import logbus
from .parsers import Batch, FrameParser, ParserConfig
from .virtual import DEVICES

log = logbus.get("io")
FLUSH = 0.025
MAX_UI_BYTES = 16 << 20


class Transport:
    is_sim = False
    capacity: float | None = None       # 链路理论最大字节率
    baud: int | None = None

    def open(self) -> None: ...
    def close(self) -> None: ...
    def read(self) -> tuple[bytes, str]:
        """阻塞不超过约 20 ms；返回 (数据, 来源)。"""
        raise NotImplementedError
    def write(self, data: bytes) -> None: ...
    def describe(self) -> str: return ""
    def ready(self) -> bool:
        """自动重连前检查设备是否已回到系统中。"""
        return True


class SerialTransport(Transport):
    def __init__(self, port: str, baud: int = 115200, bits: int = 8, parity: str = "N", stop: float = 1,
                 rtscts: bool = False, xonxoff: bool = False, dtr: bool = True, rts: bool = True):
        self.port, self.baud, self.bits, self.parity, self.stop = port, int(baud), bits, parity, stop
        self.rtscts, self.xonxoff, self.dtr, self.rts = rtscts, xonxoff, dtr, rts
        self.capacity = baud / (1 + bits + (parity != "N") + stop)
        self._s: serial.Serial | None = None

    def open(self) -> None:
        s = serial.Serial()
        s.port, s.baudrate, s.bytesize, s.parity, s.stopbits = self.port, self.baud, self.bits, self.parity, self.stop
        s.rtscts, s.xonxoff, s.timeout, s.write_timeout = self.rtscts, self.xonxoff, 0.02, 2.0
        s.dtr, s.rts = self.dtr, self.rts
        s.open()
        if hasattr(s, "set_buffer_size"):       # Windows：增大驱动缓冲
            try:
                s.set_buffer_size(rx_size=1 << 18, tx_size=1 << 16)
            except (serial.SerialException, OSError):
                pass
        self._s = s

    def read(self) -> tuple[bytes, str]:
        return self._s.read(max(1, min(65536, self._s.in_waiting))), ""

    def write(self, data: bytes) -> None:
        self._s.write(data)

    def close(self) -> None:
        if self._s:
            self._s.close()
            self._s = None

    def set_lines(self, dtr: bool | None = None, rts: bool | None = None) -> None:
        if dtr is not None:
            self.dtr = dtr
        if rts is not None:
            self.rts = rts
        if self._s:
            self._s.dtr, self._s.rts = self.dtr, self.rts

    def describe(self) -> str:
        return f"{self.port} · {self.baud} {self.bits}{self.parity}{self.stop:g}"

    def ready(self) -> bool:
        if not self.port.upper().startswith("COM"):
            return True
        return any(p.device == self.port for p in list_ports.comports())


class VirtualTransport(Transport):
    """带波特率限速的虚拟串口：速率不足时与真实链路一样发生丢数。"""
    is_sim = True

    def __init__(self, device: str, baud: int | None = None):
        cls = DEVICES[device]
        self.device_key, self.baud = device, int(baud or cls.baud)
        self.capacity = self.baud / 10
        self.dev = None

    def open(self) -> None:
        self.dev = DEVICES[self.device_key]()
        self._last = time.perf_counter()
        self._fifo = bytearray()
        self._credit = 0.0
        self._lk = threading.Lock()
        self.dropped = 0

    def read(self) -> tuple[bytes, str]:
        time.sleep(0.008)
        now = time.perf_counter()
        dt, self._last = min(0.5, now - self._last), now
        with self._lk:
            self._fifo += self.dev.tick(dt)
        limit = max(4096, int(self.capacity * 0.25))
        if len(self._fifo) > limit:
            self.dropped += len(self._fifo) - limit
            del self._fifo[limit:]
        self._credit = min(self._credit + dt * self.capacity, self.capacity * 0.5)
        n = min(len(self._fifo), int(self._credit))
        self._credit -= n
        if not self._fifo:
            self._credit = min(self._credit, 64)
        r = bytes(self._fifo[:n])
        del self._fifo[:n]
        return r, ""

    def write(self, data: bytes) -> None:
        with self._lk:
            self.dev.on_rx(data)

    def describe(self) -> str:
        return f"虚拟串口 · {DEVICES[self.device_key].title} · {self.baud}"


class TcpClientTransport(Transport):
    def __init__(self, host: str, port: int):
        self.host, self.port, self._s = host, int(port), None

    def open(self) -> None:
        self._s = socket.create_connection((self.host, self.port), timeout=3)
        self._s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self._s.settimeout(0.02)

    def read(self) -> tuple[bytes, str]:
        try:
            d = self._s.recv(65536)
        except (TimeoutError, BlockingIOError):
            return b"", ""
        if not d:
            raise ConnectionError("对端已关闭连接")
        return d, ""

    def write(self, data: bytes) -> None:
        view = memoryview(data)
        end = time.monotonic() + 5
        while view:
            try:
                view = view[self._s.send(view):]
            except (TimeoutError, BlockingIOError):
                if time.monotonic() > end:
                    raise

    def close(self) -> None:
        if self._s:
            self._s.close()
            self._s = None

    def describe(self) -> str:
        return f"TCP 客户端 → {self.host}:{self.port}"


class TcpServerTransport(Transport):
    def __init__(self, host: str, port: int):
        self.host, self.port = host, int(port)
        self._srv, self.clients, self._lk = None, {}, threading.Lock()

    def open(self) -> None:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.bind((self.host, self.port))
            s.listen(16)
        except OSError:
            s.close()
            raise
        s.setblocking(False)
        self.port = s.getsockname()[1]
        self._srv = s

    def read(self) -> tuple[bytes, str]:
        import select
        with self._lk:
            socks = {c: a for a, c in self.clients.items()}
        r, _, _ = select.select([self._srv, *socks], [], [], 0.02)
        for s in r:
            if s is self._srv:
                c, addr = s.accept()
                c.settimeout(2.0)
                with self._lk:
                    self.clients[f"{addr[0]}:{addr[1]}"] = c
                log.info("TCP 客户端接入：%s:%s", *addr[:2])
                continue
            try:
                d = s.recv(65536)
            except OSError:
                d = b""
            if d:
                return d, socks[s]
            self._drop(socks[s])
        return b"", ""

    def _drop(self, a: str) -> None:
        with self._lk:
            c = self.clients.pop(a, None)
        if c:
            c.close()
            log.info("TCP 客户端断开：%s", a)

    def write(self, data: bytes) -> None:
        with self._lk:
            items = list(self.clients.items())
        for a, c in items:
            try:
                c.sendall(data)
            except OSError:
                self._drop(a)

    def close(self) -> None:
        for a in list(self.clients):
            self._drop(a)
        if self._srv:
            self._srv.close()
            self._srv = None

    def describe(self) -> str:
        return f"TCP 服务器 {self.host}:{self.port}（{len(self.clients)} 个客户端）"


class UdpTransport(Transport):
    def __init__(self, local_port: int, remote_host: str = "", remote_port: int = 0, bind: str = "0.0.0.0"):
        self.local_port, self.remote, self.bind = int(local_port), (remote_host, int(remote_port)), bind
        self._s = None

    def open(self) -> None:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            s.bind((self.bind, self.local_port))
        except OSError:
            s.close()
            raise
        s.settimeout(0.02)
        self.local_port = s.getsockname()[1]
        self._s = s

    def read(self) -> tuple[bytes, str]:
        try:
            d, a = self._s.recvfrom(65536)
        except (TimeoutError, BlockingIOError, ConnectionResetError):   # Windows 上 ICMP 不可达会触发 reset
            return b"", ""
        return d, f"{a[0]}:{a[1]}"

    def write(self, data: bytes) -> None:
        if not self.remote[0] or not self.remote[1]:
            raise ValueError("未设置 UDP 目标地址")
        self._s.sendto(data, self.remote)

    def close(self) -> None:
        if self._s:
            self._s.close()
            self._s = None

    def describe(self) -> str:
        return f"UDP :{self.local_port} → {self.remote[0] or '未设置'}:{self.remote[1]}"


STATE_CN = {"closed": "已断开", "opening": "连接中", "open": "已连接", "lost": "连接中断，等待重连"}


class Connection(QObject):
    stateChanged = Signal(str)
    received = Signal(object)      # list[(时间, 字节, 来源)]，界面线程
    sent = Signal(object)          # (时间, 字节)
    samples = Signal(object)       # list[Batch]，界面线程
    errorText = Signal(str)
    progress = Signal(int, int)    # 文件发送进度
    _wake = Signal()

    def __init__(self, transport: Transport, name: str, parser: ParserConfig | None = None, auto_reconnect: bool = True):
        super().__init__()
        self.transport, self.name, self.auto_reconnect = transport, name, auto_reconnect
        self.state = "closed"
        self.rx_bytes = self.tx_bytes = self.rows = self.ui_dropped = 0
        self.rx_rate = self.row_rate = self.tx_rate = 0.0
        self.variables: tuple[str, ...] = ()
        self.last_values: dict[str, float] = {}
        self.last_rx = 0.0
        self._sinks: list[Callable[[Batch], None]] = []
        self._lk = threading.Lock()
        self._chunks: deque = deque()
        self._batches: deque = deque()
        self._ui_bytes = 0
        self._pending = False
        self._txq: queue.Queue = queue.Queue(maxsize=4096)
        self._stop = threading.Event()
        self._opened = threading.Event()
        self._threads: list[threading.Thread] = []
        self.set_parser(parser or ParserConfig("none"))
        self._wake.connect(self._flush, Qt.ConnectionType.QueuedConnection)

    # ---- 配置 ----
    @property
    def is_sim(self) -> bool:
        return self.transport.is_sim

    def set_parser(self, cfg: ParserConfig) -> None:
        p = FrameParser(cfg)
        with self._lk:
            self.parser = p
            self.parser_cfg = cfg
        self.variables, self.last_values = (), {}

    def add_sink(self, fn: Callable[[Batch], None]) -> None:
        with self._lk:
            if fn not in self._sinks:
                self._sinks = self._sinks + [fn]

    def remove_sink(self, fn: Callable[[Batch], None]) -> None:
        with self._lk:
            self._sinks = [f for f in self._sinks if f != fn]

    # ---- 生命周期 ----
    def open(self) -> None:
        if self.state != "closed":
            return
        self._stop.clear()
        self._opened.clear()
        while not self._txq.empty():
            self._txq.get_nowait()
        self._set_state("opening")
        self._threads = [threading.Thread(target=self._reader, name=f"rx-{self.name}", daemon=True),
                         threading.Thread(target=self._writer, name=f"tx-{self.name}", daemon=True)]
        for t in self._threads:
            t.start()

    def close(self) -> None:
        if self.state == "closed" and not self._threads:
            return
        self._stop.set()
        for t in self._threads:
            if t is not threading.current_thread():
                t.join(3.5)
        self._threads = []
        self._set_state("closed")

    @property
    def is_open(self) -> bool:
        return self.state == "open"

    def _set_state(self, s: str) -> None:
        if s != self.state:
            self.state = s
            self.stateChanged.emit(s)

    # ---- 发送 ----
    def send(self, data: bytes) -> bool:
        if not self.is_open or not data:
            return False
        try:
            self._txq.put_nowait((bytes(data), None))
            return True
        except queue.Full:
            self.errorText.emit("发送队列已满，数据未发送")
            return False

    def send_file(self, data: bytes, chunk: int = 1024, gap: float = 0.0) -> threading.Event:
        """分块发送；返回可 set() 取消的事件。"""
        cancel = threading.Event()

        def feed():
            n = len(data)
            for i in range(0, n, chunk):
                while not (cancel.is_set() or self._stop.is_set()):
                    try:
                        self._txq.put((data[i:i + chunk], (min(n, i + chunk), n)), timeout=0.2)
                        break
                    except queue.Full:
                        continue
                if cancel.is_set() or self._stop.is_set():
                    self.progress.emit(-1, n)
                    return
                if gap:
                    time.sleep(gap)
        threading.Thread(target=feed, daemon=True, name="tx-file").start()
        return cancel

    # ---- 线程 ----
    def _reader(self) -> None:
        tp = self.transport
        first = True
        while not self._stop.is_set():
            try:
                if not first and not tp.ready():
                    self._stop.wait(0.8)
                    continue
                tp.open()
            except Exception as e:  # noqa: BLE001
                tp.close()
                if first:
                    self.errorText.emit(f"{self.name} 打开失败：{e}")
                    log.error("%s 打开失败：%s", self.name, e)
                    self._stop.set()
                    self._threads = []
                    self._set_state("closed")
                    return
                self._stop.wait(1.0)
                continue
            first = False
            self.parser.reset()
            self._opened.set()
            self._set_state("open")
            log.info("%s 已连接（%s）", self.name, tp.describe())
            err = self._loop()
            self._opened.clear()
            try:
                tp.close()
            except Exception:  # noqa: BLE001 —— 设备已拔出时关闭可能再次报错
                pass
            if self._stop.is_set():
                break
            log.warning("%s 连接中断：%s", self.name, err)
            self.errorText.emit(f"{self.name} 连接中断：{err}")
            if not self.auto_reconnect:
                self._stop.set()
                self._threads = []
                self._set_state("closed")
                return
            self._set_state("lost")
            self._stop.wait(1.0)
        log.info("%s 已关闭", self.name)

    def _loop(self):
        t0 = last = time.monotonic()
        b0, r0, x0 = self.rx_bytes, self.rows, self.tx_bytes
        while not self._stop.is_set():
            try:
                data, src = self.transport.read()
            except Exception as e:  # noqa: BLE001
                return e
            now = time.monotonic()
            if data:
                ts = time.time()
                self.last_rx = now
                self.rx_bytes += len(data)
                with self._lk:
                    parser, sinks = self.parser, self._sinks
                batch = parser.feed(data, ts)
                if batch is not None:
                    self.rows += batch.data.shape[1]
                    self.variables = batch.names
                    for fn in sinks:
                        try:
                            fn(batch)
                        except Exception as e:  # noqa: BLE001
                            log.error("数据消费者异常：%s", e)
                with self._lk:
                    if self._ui_bytes < MAX_UI_BYTES:
                        self._chunks.append((ts, data, src))
                        self._ui_bytes += len(data)
                    else:
                        self.ui_dropped += len(data)
                    if batch is not None and len(self._batches) < 20000:
                        self._batches.append(batch)
            if now - last >= FLUSH:
                last = now
                with self._lk:
                    go = (self._chunks or self._batches) and not self._pending
                    if go:
                        self._pending = True
                if go:
                    self._wake.emit()
            if now - t0 >= 1.0:
                dt = now - t0
                self.rx_rate, self.row_rate = (self.rx_bytes - b0) / dt, (self.rows - r0) / dt
                self.tx_rate = (self.tx_bytes - x0) / dt
                t0, b0, r0, x0 = now, self.rx_bytes, self.rows, self.tx_bytes
        return None

    def _writer(self) -> None:
        while not self._stop.is_set():
            try:
                data, prog = self._txq.get(timeout=0.1)
            except queue.Empty:
                continue
            if not self._opened.is_set():
                continue
            try:
                self.transport.write(data)
            except Exception as e:  # noqa: BLE001
                self.errorText.emit(f"发送失败：{e}")
                continue
            self.tx_bytes += len(data)
            self.sent.emit((time.time(), data))
            if prog:
                self.progress.emit(*prog)

    def _flush(self) -> None:
        with self._lk:
            ch, self._chunks = self._chunks, deque()
            ba, self._batches = self._batches, deque()
            self._ui_bytes, self._pending = 0, False
        if ch:
            self.received.emit(list(ch))
        if ba:
            for b in ba:
                self.last_values.update(zip(b.names, b.data[:, -1].tolist()))
            self.samples.emit(list(ba))


class DeviceHub(QObject):
    """全部连接的登记处，各功能模块共享同一批设备。"""
    changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.items: list[Connection] = []

    def add(self, conn: Connection) -> Connection:
        self.items.append(conn)
        conn.stateChanged.connect(lambda *_: self.changed.emit())
        self.changed.emit()
        return conn

    def create_virtual(self, device: str, name: str | None = None) -> Connection:
        d = DEVICES[device]
        c = Connection(VirtualTransport(device), name or f"[模拟] {d.title}", d.parser)
        return self.add(c)

    def ensure_virtual(self, device: str) -> Connection:
        """返回已存在的同类虚拟设备，没有则新建并打开。"""
        for c in self.items:
            if isinstance(c.transport, VirtualTransport) and c.transport.device_key == device:
                c.open()
                return c
        c = self.create_virtual(device)
        c.open()
        return c

    def remove(self, conn: Connection) -> None:
        conn.close()
        if conn in self.items:
            self.items.remove(conn)
        self.changed.emit()

    def find(self, name: str) -> Connection | None:
        return next((c for c in self.items if c.name == name), None)

    def close_all(self) -> None:
        for c in list(self.items):
            c.close()


class PortWatcher(QObject):
    """后台轮询系统串口，插拔时发出信号（不阻塞界面）。"""
    changed = Signal(object)       # list[(设备名, 描述)]

    def __init__(self) -> None:
        super().__init__()
        self.ports: list[tuple[str, str]] = []
        self._stop = threading.Event()
        self._t: threading.Thread | None = None

    def start(self) -> None:
        if not self._t:
            self._t = threading.Thread(target=self._run, daemon=True, name="port-watch")
            self._t.start()

    def _run(self) -> None:
        first = True
        while not self._stop.is_set():
            try:
                now = sorted((p.device, p.description or "") for p in list_ports.comports())
            except Exception:  # noqa: BLE001
                now = self.ports
            if now != self.ports or first:
                old, self.ports, first = self.ports, now, False
                for d, desc in now:
                    if (d, desc) not in old:
                        log.info("发现串口：%s %s", d, desc)
                for d, _ in old:
                    if d not in {x[0] for x in now}:
                        log.warning("串口已移除：%s", d)
                try:
                    self.changed.emit(now)
                except RuntimeError:
                    return
            self._stop.wait(1.0)

    def stop(self) -> None:
        self._stop.set()
        if self._t:
            self._t.join(2)


_hub: DeviceHub | None = None
_watch: PortWatcher | None = None


def hub() -> DeviceHub:
    global _hub
    if _hub is None:
        _hub = DeviceHub()
    return _hub


def watcher() -> PortWatcher:
    global _watch
    if _watch is None:
        _watch = PortWatcher()
    return _watch
