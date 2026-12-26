"""设备连接层：真实 pyserial 路径（用 pty 伪终端）、虚拟设备、TCP、UDP、重连。"""
import os
import socket
import sys
import time

import numpy as np
import pytest

from electronstudio.io.link import Connection, SerialTransport, TcpClientTransport, TcpServerTransport, UdpTransport, VirtualTransport
from electronstudio.io.parsers import ParserConfig
from electronstudio.io.virtual import DEVICES


def collect(c):
    got = {"rx": b"", "batches": []}
    c.received.connect(lambda ch: got.__setitem__("rx", got["rx"] + b"".join(x[1] for x in ch)))
    c.samples.connect(lambda b: got["batches"].extend(b))
    return got


@pytest.mark.skipif(sys.platform == "win32", reason="伪终端仅类 Unix 可用")
def test_real_serial_path_over_pty(qtbot):
    m, s = os.openpty()
    import tty
    tty.setraw(m)
    c = Connection(SerialTransport(os.ttyname(s), 115200), "pty", ParserConfig("csv"))
    got = collect(c)
    c.open()
    qtbot.waitUntil(lambda: c.is_open, timeout=3000)
    assert not c.is_sim
    os.write(m, b"1,2\r\n3,4\r\n")
    qtbot.waitUntil(lambda: c.rows == 2 and bool(got["batches"]), timeout=3000)
    assert c.last_values == {"ch1": 3.0, "ch2": 4.0} and got["rx"] == b"1,2\r\n3,4\r\n"
    assert c.send(b"hello")
    assert os.read(m, 100) == b"hello"
    qtbot.waitUntil(lambda: c.tx_bytes == 5, timeout=2000)
    c.close()
    assert c.state == "closed" and not c._threads
    os.close(m)
    os.close(s)


@pytest.mark.skipif(sys.platform == "win32", reason="伪终端仅类 Unix 可用")
def test_unplug_then_auto_reconnect(qtbot, tmp_path):
    """用符号链接模拟同名串口拔出后重新插入。"""
    link = tmp_path / "ttyX"
    m, s = os.openpty()
    os.symlink(os.ttyname(s), link)
    c = Connection(SerialTransport(str(link)), "usb")
    c.open()
    qtbot.waitUntil(lambda: c.is_open, timeout=3000)
    os.unlink(link)
    os.close(s)
    os.close(m)
    qtbot.waitUntil(lambda: c.state == "lost", timeout=4000)
    m2, s2 = os.openpty()
    os.symlink(os.ttyname(s2), link)
    qtbot.waitUntil(lambda: c.is_open, timeout=6000)
    c.close()
    os.close(m2)
    os.close(s2)


def test_open_missing_port_reports_error(qtbot):
    c = Connection(SerialTransport("/dev/does-not-exist"), "x")
    with qtbot.waitSignal(c.errorText, timeout=3000) as sig:
        c.open()
    assert "打开失败" in sig.args[0]
    qtbot.waitUntil(lambda: c.state == "closed", timeout=1000)
    assert c.send(b"1") is False


@pytest.mark.parametrize("key", [k for k in DEVICES if k != "echo"])
def test_virtual_devices_parse_cleanly(key):
    d = DEVICES[key]()
    from electronstudio.io.parsers import FrameParser
    p = FrameParser(d.parser)
    n, bytes_ = 0, 0
    for _ in range(400):
        raw = d.tick(0.01)
        bytes_ += len(raw)
        b = p.feed(raw)
        if b is not None:
            n += b.data.shape[1]
            assert np.isfinite(b.data).all()
    assert p.bad == 0 and n == pytest.approx(d.rate * 4, rel=0.03, abs=2)
    assert bytes_ / 4 < d.baud / 10 * 0.95, "默认波特率必须装得下数据量"


def test_virtual_commands_and_watchdog():
    d = DEVICES["motor"]()
    d.on_rx(b"HB\nSP=1500\nRUN=1\n")
    out = b"".join(d.tick(0.02) for _ in range(40))
    assert b"# OK SP=1500" in out and d.run == 1
    out = b"".join(d.tick(0.02) for _ in range(40))        # 心跳中断
    assert b"TIMEOUT" in out and d.run == 0
    s = DEVICES["hx711"]()
    s.on_rx(b"LOAD=1000\nLOAD=99999\n")
    out = b"".join(s.tick(0.1) for _ in range(60))
    assert b"# ERR LOAD=99999" in out
    assert (s.last - s.ZERO) / s.SENS == pytest.approx(1000, abs=1)


def test_virtual_serial_echo_and_file(qtbot):
    c = Connection(VirtualTransport("echo", 2_000_000), "echo")
    got = collect(c)
    c.open()
    qtbot.waitUntil(lambda: c.is_open, timeout=2000)
    data = bytes(range(256)) * 100
    prog = []
    c.progress.connect(lambda a, b: prog.append((a, b)))
    c.send_file(data, 1000)
    qtbot.waitUntil(lambda: len(got["rx"]) == len(data), timeout=5000)
    assert got["rx"] == data and prog[-1] == (len(data), len(data))
    c.close()


def test_tcp_client_server(qtbot):
    srv = Connection(TcpServerTransport("127.0.0.1", 0), "srv")
    a = collect(srv)
    srv.open()
    qtbot.waitUntil(lambda: srv.is_open, timeout=2000)
    cl = Connection(TcpClientTransport("127.0.0.1", srv.transport.port), "cl", ParserConfig("json"))
    b = collect(cl)
    cl.open()
    qtbot.waitUntil(lambda: cl.is_open and bool(srv.transport.clients), timeout=2000)
    cl.send(b"ping")
    qtbot.waitUntil(lambda: a["rx"] == b"ping", timeout=2000)
    srv.send(b'{"v":1.5}\n')
    qtbot.waitUntil(lambda: bool(b["batches"]), timeout=2000)
    assert cl.last_values == {"v": 1.5}
    srv.close()
    qtbot.waitUntil(lambda: cl.state == "lost", timeout=2000)
    cl.close()


def test_udp(qtbot):
    peer = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    peer.bind(("127.0.0.1", 0))
    peer.settimeout(2)
    c = Connection(UdpTransport(0, "127.0.0.1", peer.getsockname()[1], "127.0.0.1"), "udp")
    got = []
    c.received.connect(got.extend)
    c.open()
    qtbot.waitUntil(lambda: c.is_open, timeout=2000)
    c.send(b"hi")
    d, addr = peer.recvfrom(100)
    assert d == b"hi"
    peer.sendto(b"yo", addr)
    qtbot.waitUntil(lambda: bool(got), timeout=2000)
    assert got[0][1] == b"yo" and got[0][2] == "127.0.0.1:%d" % peer.getsockname()[1]
    c.close()
    peer.close()


def test_ui_backpressure_is_bounded(qtbot):
    """界面线程长时间不处理事件时，待显示队列不会无限增长。"""
    from electronstudio.io import link
    c = Connection(VirtualTransport("echo", 2_000_000), "e")
    old, link.MAX_UI_BYTES = link.MAX_UI_BYTES, 2000
    try:
        c.open()
        t = time.time()
        while not c.is_open and time.time() - t < 2:
            time.sleep(0.01)
        for _ in range(50):
            c.send(b"x" * 1000)
        time.sleep(0.8)
        assert c._ui_bytes <= 2000 + 65536 and c.ui_dropped > 0
    finally:
        link.MAX_UI_BYTES = old
        c.close()
