"""Modbus 调试：主站（RTU / TCP / RTU over TCP）与从站模拟。"""
from __future__ import annotations

import csv
import time

import numpy as np
from PySide6.QtCore import QSignalBlocker, Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QComboBox, QLineEdit, QPlainTextEdit, QTabWidget, QVBoxLayout, QWidget

from ..core import logbus
from ..io import modbus as M
from ..io.link import watcher
from ..ui import theme
from ..ui.widgets import (ModulePage, SimBadge, ask_save, button, check, combo, error, group, label, panel, put, row, spin, table)

log = logbus.get("modbus")
BAUD = [1200, 2400, 4800, 9600, 19200, 38400, 57600, 115200]


class PortCombo(QComboBox):
    """可编辑的串口下拉框，随插拔刷新。"""

    def __init__(self):
        super().__init__()
        self.setEditable(True)
        self.setMinimumContentsLength(8)
        self.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        watcher().changed.connect(self._fill)
        self._fill(watcher().ports)

    def _fill(self, ports) -> None:
        t = self.port()
        with QSignalBlocker(self):
            self.clear()
            for d, s in ports:
                self.addItem(f"{d}  {s}" if s and s != "n/a" else d, d)
            if t:
                i = self.findData(t)
                self.setCurrentIndex(i) if i >= 0 else self.setEditText(t)

    def port(self) -> str:
        i = self.currentIndex()
        return self.itemData(i) if i >= 0 and self.itemText(i) == self.currentText() else self.currentText().strip()


class ModbusPage(ModulePage):
    def __init__(self) -> None:
        super().__init__()
        self.m = M.Master()
        self.m.result.connect(self._result)
        self.m.frame.connect(self._frame)
        self.m.state.connect(self._state)
        self.slave: M.Slave | None = None
        self.vals: list[int] = []
        self._shown = (0, "hr")
        self.ok = self.bad = 0
        self.poll = QTimer(self)
        self.poll.timeout.connect(lambda: self.m.pending() == 0 and self.read())
        # 主站
        self.c_area = combo(M.AREAS, self._area)
        self.s_addr, self.s_n, self.s_unit = spin(0, 65535, 0), spin(1, 125, 10), spin(0, 247, 1)
        self.c_type = combo(M.TYPES, self._show)
        self.s_poll = spin(20, 60000, 500, lambda: self.poll.setInterval(self.s_poll.value()), " ms", 100)
        self.k_poll = check("轮询", self._poll)
        self.b_read = button("读取", self.read, "refresh", "primary")
        self.t = table(["地址（协议）", "PLC 地址", "数值", "十六进制"], 0, True)
        self.t.setFont(theme.mono(9.5))
        self.t.itemChanged.connect(self._edited)
        self.l_msg = label("未连接", "muted")
        self.l_stat = label("", "muted")
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(2000)
        self.log.setFont(theme.mono(9))
        w = QWidget()
        l = QVBoxLayout(w)
        l.setContentsMargins(6, 6, 6, 4)
        l.addWidget(row("数据区", self.c_area, "起始地址", self.s_addr, "数量", self.s_n, "从站号", self.s_unit, "格式", self.c_type, None))
        l.addWidget(row(self.b_read, self.k_poll, self.s_poll, button("导出 CSV…", self._export, "export"), None, self.l_msg))
        l.addWidget(self.t, 1)
        l.addWidget(row(label("双击“数值”列可写入（保持寄存器用功能码 06/16，线圈用 05）", "muted"), None, self.l_stat))
        # 从站
        self.c_sarea = combo([(a.split("（")[0], k) for a, k in M.AREAS], self._slave_show)
        self.s_saddr = spin(0, 65535 - 63, 0, self._slave_show)
        self.c_stype = combo(M.TYPES, self._slave_show)
        self.ts = table(["地址", "数值", "十六进制"], 32, True)
        self.ts.setFont(theme.mono(9.5))
        self.ts.itemChanged.connect(self._slave_edit)
        self.badge = SimBadge()
        self.l_slave = label("从站未启动。它在本机模拟一台 Modbus 设备，用于没有硬件时测试主站或联调上位机。", "muted", True)
        s = QWidget()
        l = QVBoxLayout(s)
        l.setContentsMargins(6, 6, 6, 4)
        l.addWidget(row("数据区", self.c_sarea, "起始地址", self.s_saddr, "格式", self.c_stype, None, self.badge))
        l.addWidget(self.l_slave)
        l.addWidget(self.ts, 1)
        self.tabs = QTabWidget()
        self.tabs.addTab(w, "主站")
        self.tabs.addTab(s, "从站模拟")
        self.setCentralWidget(self.tabs)
        self.st = QTimer(self)
        self.st.timeout.connect(self._slave_tick)
        a = self.add_dock("主站连接", self._link_panel(), name="link")
        b = self.add_dock("从站设置", self._slave_panel(), name="slave")
        self.tabifyDockWidget(a, b)
        a.raise_()
        self.setTabPosition(Qt.DockWidgetArea.RightDockWidgetArea, QTabWidget.TabPosition.North)
        self.tabs.currentChanged.connect(lambda i: (b if i else a).raise_())
        f = QWidget()
        l = QVBoxLayout(f)
        l.setContentsMargins(6, 4, 6, 6)
        l.addWidget(self.log)
        l.addWidget(row(button("清空", self.log.clear, "clear"), button("复制", lambda: QGuiApplication.clipboard().setText(self.log.toPlainText()), "copy"), None))
        d = self.add_dock("报文", f, Qt.DockWidgetArea.BottomDockWidgetArea, "frames")
        self.resizeDocks([a], [310], Qt.Orientation.Horizontal)
        self.resizeDocks([d], [200], Qt.Orientation.Vertical)
        self._kind()
        self._area()

    # ---- 面板 ----
    def _link_panel(self) -> QWidget:
        self.c_kind = combo([("Modbus TCP", "tcp"), ("Modbus RTU（串口）", "rtu"), ("RTU over TCP（透传）", "rtutcp")], self._kind)
        self.e_host, self.s_port = QLineEdit("127.0.0.1"), spin(1, 65535, 502)
        self.c_com, self.c_baud, self.c_par, self.c_stop = PortCombo(), combo(BAUD, None, 9600, True), combo([("无", "N"), ("偶", "E"), ("奇", "O")]), combo([1, 2])
        self.s_to, self.s_re = spin(50, 20000, 1000, None, " ms", 100), spin(0, 10, 1, None, " 次")
        self.g_net = group("网络", ("地址", self.e_host), ("端口", self.s_port))
        self.g_com = group("串口", ("端口", self.c_com), ("波特率", self.c_baud), ("校验", self.c_par), ("停止位", self.c_stop))
        self.b_conn = button("连接", self.toggle, "plug", "primary")
        self.e_w = QLineEdit()
        self.e_w.setPlaceholderText("例如 100, 200, 300")
        self.s_wa = spin(0, 65535, 0)
        self.c_wt = combo([("寄存器（功能码 16）", "hr"), ("线圈（功能码 15）", "co")])
        return panel(group("方式", self.c_kind), self.g_net, self.g_com, group("通信", ("超时", self.s_to), ("重试", self.s_re)), self.b_conn,
                     group("批量写入", self.c_wt, ("起始地址", self.s_wa), self.e_w, button("写入", self._write_many, "send")), width=290)

    def _slave_panel(self) -> QWidget:
        self.c_sk = combo([("Modbus TCP", "tcp"), ("Modbus RTU（串口）", "rtu")], self._skind)
        self.c_sbind = combo([("仅本机", "127.0.0.1"), ("所有网卡", "0.0.0.0")])
        self.s_sport, self.s_sunit = spin(1, 65535, 1502), spin(1, 247, 1)
        self.c_scom, self.c_sbaud = PortCombo(), combo(BAUD, None, 9600, True)
        self.g_stcp = group("网络", ("监听地址", self.c_sbind), ("端口", self.s_sport))
        self.g_scom = group("串口", ("端口", self.c_scom), ("波特率", self.c_sbaud))
        self.k_dyn = check("输入寄存器自动变化（模拟温度、电压等）", None, True)
        self.b_slave = button("启动从站", self.toggle_slave, "play", "primary")
        self.g_scom.hide()
        return panel(group("方式", self.c_sk), self.g_stcp, self.g_scom, group("从站", ("从站号", self.s_sunit), self.k_dyn), self.b_slave,
                     label("自动变化时，输入寄存器 0 为模拟温度（0.1 °C），1 为模拟电压（mV），2 为秒计数，10–11 为 float32 ABCD 正弦波。", "muted", True), width=290)

    def _skind(self) -> None:
        r = self.c_sk.currentData() == "rtu"
        self.g_scom.setVisible(r)
        self.g_stcp.setVisible(not r)

    def _kind(self) -> None:
        r = self.c_kind.currentData() == "rtu"
        self.g_com.setVisible(r)
        self.g_net.setVisible(not r)

    def _area(self) -> None:
        bit = self.c_area.currentData() in ("co", "di")
        self.s_n.setMaximum(2000 if bit else 125)
        self.c_type.setEnabled(not bit)

    # ---- 主站 ----
    def toggle(self) -> None:
        if self.m.connected:
            self.k_poll.setChecked(False)
            self.m.close()
            self._state(False, "已断开")
            return
        try:
            baud = int(self.c_baud.currentText())
        except ValueError:
            error(self, "波特率无效")
            return
        k = M.Link(self.c_kind.currentData(), self.e_host.text().strip(), self.s_port.value(), self.c_com.port(), baud, self.c_par.currentData(), self.c_stop.currentData(),
                   self.s_to.value() / 1000, self.s_re.value())
        if k.kind == "rtu" and not k.com:
            error(self, "请选择串口")
            return
        self.l_msg.setText("正在连接…")
        self.b_conn.setEnabled(False)
        self.m.open(k)

    def _state(self, on: bool, s: str) -> None:
        self.b_conn.setEnabled(True)
        self.b_conn.setText("断开" if on else "连接")
        self.b_conn.setProperty("kind", "danger" if on else "primary")
        self.b_conn.style().unpolish(self.b_conn)
        self.b_conn.style().polish(self.b_conn)
        for g in (self.g_net, self.g_com, self.c_kind):
            g.setEnabled(not on)
        self.l_msg.setText(f"已连接 {s}" if on else s)
        if not on:
            self.k_poll.setChecked(False)

    def _need(self) -> bool:
        if not self.m.connected:
            self.l_msg.setText("请先连接从站")
        return self.m.connected

    def read(self) -> None:
        if not self._need():
            return
        a, n = self.s_addr.value(), self.s_n.value()
        if a + n > 65536:
            self.l_msg.setText("地址范围超出 65535")
            return
        self.m.read(("read", self.c_area.currentData(), a, n), self.c_area.currentData(), a, n, self.s_unit.value())

    def _poll(self, on: bool) -> None:
        if on and self._need():
            self.poll.start(self.s_poll.value())
        else:
            self.poll.stop()
            if on:
                self.k_poll.setChecked(False)

    def _result(self, r) -> None:
        tag, data, err, dt = r
        if err:
            self.bad += 1
            self.l_msg.setText(err)
        else:
            self.ok += 1
            if tag[0] == "read":
                _, area, a, n = tag
                self.vals = [int(v) for v in data.bits[:n]] if area in ("co", "di") else list(data.registers)
                self._shown = (a, area)
                self._show()
                sim = self.slave and self.c_kind.currentData() == "tcp" and self.e_host.text().strip() in ("127.0.0.1", "localhost") and self.slave.where.endswith(f":{self.s_port.value()}")
                self.l_msg.setText(f"{'[模拟从站] ' if sim else ''}读取成功　{dt * 1000:.1f} ms")
            else:
                self.l_msg.setText(f"写入成功　{dt * 1000:.1f} ms")
                self.read()
        self.l_stat.setText(f"成功 {self.ok}　失败 {self.bad}")

    def _show(self) -> None:
        a, area = self._shown
        bit = area in ("co", "di")
        t = self.t
        txt = [str(v) for v in self.vals] if bit else M.decode(self.vals, self.c_type.currentText())
        base = {"hr": 40001, "ir": 30001, "co": 1, "di": 10001}[area]
        with QSignalBlocker(t):
            if t.rowCount() != len(txt):
                t.setRowCount(len(txt))
            for i, s in enumerate(txt):
                put(t, i, 0, a + i)
                put(t, i, 1, f"{base + a + i:05d}" if a + i < 9999 else "—")
                put(t, i, 2, s)
                put(t, i, 3, "" if bit else f"0x{self.vals[i]:04X}")
                for c in (0, 1, 3):
                    t.item(i, c).setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
                ed = area in ("hr", "co") and s != "↑"
                f = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
                t.item(i, 2).setFlags(f | Qt.ItemFlag.ItemIsEditable if ed else f)

    def _edited(self, it) -> None:
        a, area = self._shown
        i, s = it.row(), it.text()
        try:
            if area == "co":
                if s.strip() not in ("0", "1"):
                    raise ValueError("线圈只能写 0 或 1")
                if self._need():
                    self.m.call(("write",), "write_coil", a + i, s.strip() == "1", device_id=self.s_unit.value())
            else:
                v = M.encode(s, self.c_type.currentText())
                if self._need():
                    if len(v) == 1:
                        self.m.call(("write",), "write_register", a + i, v[0], device_id=self.s_unit.value())
                    else:
                        self.m.call(("write",), "write_registers", a + i, v, device_id=self.s_unit.value())
        except ValueError as e:
            self.l_msg.setText(f"输入无效：{e}")
        QTimer.singleShot(0, self._show)

    def _write_many(self) -> None:
        if not self._need():
            return
        try:
            v = [int(x, 0) for x in self.e_w.text().replace("，", ",").replace(",", " ").split()]
            co = self.c_wt.currentData() == "co"
            if not v or any(not 0 <= x <= (1 if co else 65535) for x in v) or len(v) > (1968 if co else 123):
                raise ValueError
        except ValueError:
            error(self, "请输入 0–65535 的整数（线圈为 0 或 1），以逗号或空格分隔，寄存器最多 123 个。")
            return
        self.m.call(("write",), "write_coils" if co else "write_registers", self.s_wa.value(), [bool(x) for x in v] if co else v, device_id=self.s_unit.value())

    def _frame(self, t: float, tx: bool, b: bytes) -> None:
        self.log.appendPlainText(f"{time.strftime('%H:%M:%S', time.localtime(t))}.{int(t * 1000) % 1000:03d}  {'发' if tx else '收'}  {b.hex(' ').upper()}")

    def _export(self) -> None:
        if not self.vals:
            return
        f = ask_save(self, "导出", "modbus.csv", "CSV 文件 (*.csv)")
        if f:
            with open(f, "w", newline="", encoding="utf-8-sig") as fh:
                w = csv.writer(fh)
                w.writerow(["地址", "PLC 地址", "数值", "十六进制"])
                w.writerows([[self.t.item(r, c).text() for c in range(4)] for r in range(self.t.rowCount())])

    # ---- 从站 ----
    def toggle_slave(self) -> None:
        if self.slave:
            self.slave.stop()
            self.slave = None
            self.st.stop()
            self.l_slave.setText("从站已停止")
        else:
            s = M.Slave(self.s_sunit.value())
            try:
                if self.c_sk.currentData() == "tcp":
                    s.start_tcp(self.c_sbind.currentData(), self.s_sport.value())
                else:
                    s.start_rtu(self.c_scom.port(), int(self.c_sbaud.currentText()))
            except (OSError, ValueError) as e:
                error(self, f"从站启动失败：{e}")
                return
            self.slave = s
            self._t0 = time.monotonic()
            self.st.start(200)
            self._slave_tick()
            log.info("Modbus 从站模拟已启动：%s", s.where)
        on = self.slave is not None
        self.badge.set(True if on else None, "模拟从站")
        self.b_slave.setText("停止从站" if on else "启动从站")
        for g in (self.g_stcp, self.g_scom, self.c_sk, self.s_sunit):
            g.setEnabled(not on)

    def _slave_tick(self) -> None:
        s = self.slave
        if not s:
            return
        if self.k_dyn.isChecked():
            t = time.monotonic() - self._t0
            with s.lock:
                s.ir[0] = int(250 + 30 * np.sin(t / 10))
                s.ir[1] = int(3300 + 50 * np.sin(t / 3))
                s.ir[2] = int(t) & 0xFFFF
                s.ir[10:12] = M.encode(str(float(np.sin(t))), "float32 ABCD")
        self.l_slave.setText(f"运行于 {s.where}，从站号 {s.unit}，已应答 {s.count} 次请求")
        if self.tabs.currentIndex() == 1:
            self._slave_show()

    def _slave_show(self) -> None:
        t = self.ts
        if not self.slave:
            return
        k, a = self.c_sarea.currentData(), self.s_saddr.value()
        v = [int(x) for x in getattr(self.slave, k)[a:a + 32]]
        txt = [str(x) for x in v] if k in ("co", "di") else M.decode(v, self.c_stype.currentText())
        with QSignalBlocker(t):
            for i, x in enumerate(txt):
                put(t, i, 0, a + i)
                if not (t.state() == t.State.EditingState and t.currentRow() == i):
                    put(t, i, 1, x)
                put(t, i, 2, "" if k in ("co", "di") else f"0x{v[i]:04X}")

    def _slave_edit(self, it) -> None:
        if not self.slave or it.column() != 1:
            return
        k, a = self.c_sarea.currentData(), self.s_saddr.value() + it.row()
        try:
            v = [int(it.text()) & 1] if k in ("co", "di") else M.encode(it.text(), self.c_stype.currentText())
            with self.slave.lock:
                getattr(self.slave, k)[a:a + len(v)] = v
        except ValueError as e:
            self.l_slave.setText(f"输入无效：{e}")
        QTimer.singleShot(0, self._slave_show)

    def save_state(self) -> dict:
        return {"kind": self.c_kind.currentData(), "host": self.e_host.text(), "port": self.s_port.value(), "addr": self.s_addr.value(), "n": self.s_n.value(), "unit": self.s_unit.value(),
                "area": self.c_area.currentIndex(), "type": self.c_type.currentIndex(), "sport": self.s_sport.value()}

    def load_state(self, d: dict) -> None:
        if d:
            from ..ui.widgets import set_combo
            set_combo(self.c_kind, d["kind"])
            self.e_host.setText(d["host"])
            self.c_area.setCurrentIndex(d["area"])
            self.c_type.setCurrentIndex(d["type"])
            for w, k in ((self.s_port, "port"), (self.s_addr, "addr"), (self.s_n, "n"), (self.s_unit, "unit"), (self.s_sport, "sport")):
                w.setValue(d[k])

    def shutdown(self) -> None:
        self.poll.stop()
        self.m.close()
        if self.slave:
            self.slave.stop()
