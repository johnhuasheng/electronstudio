"""计算器、工具箱、网络、Modbus 页面。"""
import os
import socket
import sys

import numpy as np
import pytest

from electronstudio.calc import CALCS
from electronstudio.io import modbus as M


@pytest.fixture(scope="module")
def win(qapp):
    from electronstudio.app import create_app
    create_app()
    from electronstudio.ui.mainwindow import MainWindow
    w = MainWindow()
    w.resize(1500, 900)
    w.show()
    yield w
    w.close()


def test_every_calculator_page(win, qapp):
    p = win.open_page("calc")
    for c in CALCS:
        p.open(c.id)
        assert p.ctx is not None and p.l_err.text() == "" and p.sch.s is not None
        assert p.tabs.count() == len(p.ctx.curves)
        qapp.processEvents()


def test_calc_interaction(win, qtbot, tmp_path):
    p = win.open_page("calc")
    p.open("ohm")
    p._reset()
    p.w["U"].setText("10 V")
    p.w["U"].editingFinished.emit()
    assert p.ctx["I"] == pytest.approx(.01)
    p.w["R"].setText("2.2k")
    p.w["R"].editingFinished.emit()
    assert p.ctx["I"] == pytest.approx(10 / 2200)
    p.w["solve"].setCurrentIndex(2)
    qtbot.waitUntil(lambda: "R" not in p.w and "I" in p.w, timeout=1000)
    p.w["U"].set_value(0)
    p._set("U", 0.0)
    assert p.ctx is None and "大于 0" in p.l_err.text()
    p._reset()
    for e in ("csv", "svg", "png"):
        f = tmp_path / f"a.{e}"
        p.export(str(f))
        assert f.stat().st_size > 50
    p.e_find.setText("滤波")
    assert not p.items["rclp"].isHidden() and p.items["ohm"].isHidden()
    p.e_find.setText("")
    d = p.dump()
    p.open("buck")
    p.restore(d)
    assert p.calc.id == "ohm"


def test_tools_all(win):
    p = win.open_page("tools")
    for i in range(9):
        p.li.setCurrentRow(i)
        assert p.st.currentWidget() is p.made[i] and p.made[i].err.text() == ""
    b = p.made[0]
    b._typed("FF", 16)
    assert b.e[10].text() == "255"
    b._flip(8)
    assert b.v == 511
    p._link(9)
    assert win.open_page("calc").calc.id == "timer"


def test_net_loopback(win, qtbot):
    from electronstudio.ui.widgets import set_combo
    p = win.open_page("net")
    a = p.tabs.widget(0)
    set_combo(a.c_kind, "tcps")
    set_combo(a.c_bind, "127.0.0.1")
    a.s_lport.setValue(0)
    a.toggle()
    qtbot.waitUntil(lambda: a.conn and a.conn.is_open, timeout=3000)
    b = p.new_session()
    b.e_host.setText("127.0.0.1")
    b.s_rport.setValue(a.conn.transport.port)
    b.toggle()
    qtbot.waitUntil(lambda: b.conn and b.conn.is_open and bool(a.conn.transport.clients), timeout=3000)
    b._do_send("hello", False)
    qtbot.waitUntil(lambda: b"hello" in a.term.raw_rx(), timeout=3000)
    a._do_send("AA 55", True)
    qtbot.waitUntil(lambda: b"\xaa\x55" in b.term.raw_rx(), timeout=3000)
    assert win.open_page("serial").tabs.count() >= 1       # 网络连接不会混入串口页
    for i in (1, 0):
        p.close_session(i)


def test_modbus_page_tcp(win, qtbot):
    p = win.open_page("modbus")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    p.s_sport.setValue(port)
    p.toggle_slave()
    p.s_port.setValue(port)
    p.toggle()
    qtbot.waitUntil(lambda: p.m.connected, timeout=4000)
    p.c_type.setCurrentText("float32 CDAB")
    p.s_n.setValue(4)
    p.read()
    qtbot.waitUntil(lambda: p.t.rowCount() == 4, timeout=3000)
    p.t.item(0, 2).setText("3.14")
    qtbot.waitUntil(lambda: p.t.item(0, 2).text() == "3.14" and p.vals[0] == 0xF5C3, timeout=3000)
    assert "模拟从站" in p.l_msg.text()
    n = p.bad
    p.s_unit.setValue(9)
    p.s_to.setValue(100)
    p.m.call(("x",), "read_holding_registers", 65530, count=100, device_id=1)
    qtbot.waitUntil(lambda: p.bad > n, timeout=5000)
    assert "非法数据地址" in p.l_msg.text()
    p.toggle()
    p.toggle_slave()


def client_checks(c):
    assert c.connect()
    assert not c.write_registers(10, [1, 2, 65535]).isError()
    assert c.read_holding_registers(10, count=3).registers == [1, 2, 65535]
    assert not c.write_register(5, 77).isError()
    assert c.read_holding_registers(5, count=1).registers == [77]
    assert not c.write_coils(3, [True, False, True]).isError()
    assert not c.write_coil(4, True).isError()
    assert c.read_coils(3, count=3).bits[:3] == [True, True, True]
    assert c.read_input_registers(7, count=1).registers == [1234]
    assert c.read_discrete_inputs(0, count=9).bits[8]
    c.close()


def _slave():
    s = M.Slave(1)
    s.ir[7] = 1234
    s.di[8] = 1
    return s


def test_slave_tcp_interop():
    from pymodbus.client import ModbusTcpClient
    s = _slave()
    port = s.start_tcp("127.0.0.1", 0)
    client_checks(ModbusTcpClient("127.0.0.1", port=port, timeout=2))
    s.stop()


@pytest.mark.skipif(sys.platform == "win32", reason="需要伪终端")
def test_slave_rtu_interop():
    import threading
    from pymodbus.client import ModbusSerialClient
    import select
    import tty
    a, sa = os.openpty()
    b, sb = os.openpty()
    for f in (a, sa, b, sb):
        tty.setraw(f)
    run = [True]

    def pump():
        while run[0]:
            for f in select.select([a, b], [], [], .05)[0]:
                os.write(b if f == a else a, os.read(f, 1024))
    th = threading.Thread(target=pump, daemon=True)
    th.start()
    s = _slave()
    s.start_rtu(os.ttyname(sa), 115200)
    client_checks(ModbusSerialClient(os.ttyname(sb), baudrate=115200, timeout=2))
    s.stop()
    run[0] = False
    th.join()


@pytest.mark.parametrize("t,s", [("uint16", "65535"), ("int16", "-5"), ("hex", "0x1F2E"), ("uint32 ABCD", "305419896"), ("int32 CDAB", "-100000"), ("float32 ABCD", "3.14"), ("float32 BADC", "-0.5"), ("float32 DCBA", "1024")])
def test_modbus_types_roundtrip(t, s):
    assert M.decode(M.encode(s, t), t)[0] == s


def test_modbus_known_encoding():
    assert M.encode("1", "float32 ABCD") == [0x3F80, 0] and M.encode("1", "float32 CDAB") == [0, 0x3F80]
    with pytest.raises(ValueError):
        M.encode("70000", "uint16")


def test_slave_exceptions():
    s = M.Slave()
    assert s.handle(bytes([3, 0xFF, 0xFF, 0, 2])) == bytes([0x83, 2]) and s.handle(bytes([3, 0, 0, 0, 0])) == bytes([0x83, 3])
    assert s.handle(bytes([0x2B, 0])) == bytes([0xAB, 1]) and s.handle(b"\x03\x00") == bytes([0x83, 3])
    assert np.all(s.hr == 0)
