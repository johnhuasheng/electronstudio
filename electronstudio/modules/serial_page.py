"""串口调试助手：多会话，每个会话对应一个设备连接。"""
from __future__ import annotations

import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QCheckBox, QComboBox, QGridLayout, QInputDialog, QLineEdit, QMenu, QPlainTextEdit, QProgressBar, QSplitter,
                               QStackedWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget)

from ..core import logbus
from ..core.settings import settings
from ..core.units import fmt
from ..io.link import STATE_CN, Connection, SerialTransport, VirtualTransport, hub, watcher
from ..io.parsers import ParserConfig, RowHistory, checksum, hex_to_bytes
from ..io.virtual import DEVICES
from ..ui import theme
from ..ui.parser_editor import CK_CN, ParserEditor
from ..ui.terminal import Terminal
from ..ui.widgets import (ModulePage, SimBadge, ask_open, ask_save, button, check, combo, dspin, error, group, label, panel, put, row,
                          set_combo, spin, table, tool)

log = logbus.get("serial")
BAUDS = [1200, 2400, 4800, 9600, 19200, 38400, 57600, 74880, 115200, 128000, 230400, 256000, 460800, 500000, 921600, 1000000, 1500000, 2000000]
EOLS = [("无", b""), ("\\r\\n", b"\r\n"), ("\\n", b"\n"), ("\\r", b"\r")]


def build_payload(text: str, is_hex: bool, enc: str, eol: bytes, ck: str = "none") -> bytes:
    """按发送设置生成字节流；校验附加在内容之后、行尾之前。"""
    d = hex_to_bytes(text) if is_hex else text.encode(enc)
    return d + checksum(ck, d) + eol if d else b""


class Session(QWidget):
    """一个串口会话。"""
    IDLE = "未连接。选择串口参数后点击“打开”；没有硬件可选择“虚拟串口”。"

    def __init__(self, page: "SerialPage", conn: Connection | None = None, cfg: dict | None = None):
        super().__init__()
        self.page = page
        self.conn: Connection | None = None
        self.log_file = None
        self._cancel = None
        self._cyc = 0
        cfg = cfg or {}
        self.term = Terminal()
        self._build_config(cfg)
        self._build_send(cfg)
        self._build_vars()

        self.find = QLineEdit()
        self.find.setPlaceholderText("搜索，回车下一处")
        self.find.setClearButtonEnabled(True)
        self.find.setFixedWidth(170)
        self.find.returnPressed.connect(self._find)
        self.find.textChanged.connect(lambda s: s or self.term.find_text(""))
        self.filt = QLineEdit()
        self.filt.setPlaceholderText("过滤：只显示匹配的行")
        self.filt.setClearButtonEnabled(True)
        self.filt.setFixedWidth(210)
        self.filt.textChanged.connect(self._filter)
        self.k_re = check("正则", lambda _: self._filter())
        self.l_find = label("", "muted")
        self.b_pause = tool("pause", "暂停显示（后台继续接收）", self.term.set_paused, True)
        self.b_log = tool("log", "实时保存接收数据到文件", self._toggle_log, True)
        self.l_stat = label("", "muted")
        self.badge = SimBadge()
        self.tabs_rx = QTabWidget()
        self.tabs_rx.addTab(self.term, "收发数据")
        self.tabs_rx.addTab(self.w_vars, "解析变量")
        self.tabs_rx.setCornerWidget(row(self.badge, self.find, self.l_find, self.filt, self.k_re, self.b_pause, self.b_log,
                                         tool("save", "保存接收数据…", self._save_rx), tool("clear", "清空显示与缓冲", self._clear),
                                         margins=(0, 0, 4, 2)))
        sp = QSplitter(Qt.Orientation.Vertical)
        sp.addWidget(self.tabs_rx)
        sp.addWidget(self.w_send)
        sp.setStretchFactor(0, 3)
        sp.setStretchFactor(1, 1)
        sp.setSizes([520, 230])
        l = QVBoxLayout(self)
        l.setContentsMargins(6, 6, 6, 4)
        l.addWidget(sp, 1)
        l.addWidget(self.l_stat)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._stats)
        self.timer.start(500)
        self.t_send = QTimer(self)
        self.t_send.setTimerType(Qt.TimerType.PreciseTimer)
        self.t_send.timeout.connect(self._auto_send)
        self.t_cyc = QTimer(self)
        self.t_cyc.setSingleShot(True)
        self.t_cyc.timeout.connect(self._cycle_next)
        watcher().changed.connect(self._ports)
        self._ports(watcher().ports)
        if cfg.get("port"):
            self.c_port.setEditText(cfg["port"]) if self.c_port.findData(cfg["port"]) < 0 else set_combo(self.c_port, cfg["port"])
        if conn:
            self.attach(conn)
        self._state()

    # ---- 配置面板 ----
    def _build_config(self, c: dict) -> None:
        self.c_kind = combo([("真实串口", "real"), ("虚拟串口（模拟）", "virt")], self._kind, c.get("kind", "real"))
        self.c_port = QComboBox()
        self.c_port.setEditable(True)
        self.c_port.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.c_port.setMinimumContentsLength(10)
        self.c_port.currentIndexChanged.connect(lambda _: QTimer.singleShot(0, self, self._port_home))
        self.c_dev = combo([(d.title, k) for k, d in DEVICES.items()], self._dev_changed, c.get("device", "csv"))
        self.l_dev = label("", "muted", True)
        self.c_baud = combo(BAUDS, None, editable=True)
        self.c_baud.setEditText(str(c.get("baud", 115200)))
        self.c_baud.setToolTip("可直接输入任意波特率")
        self.c_bits = combo([8, 7, 6, 5], None, c.get("bits", 8))
        self.c_par = combo([("无", "N"), ("偶校验", "E"), ("奇校验", "O"), ("标记", "M"), ("空格", "S")], None, c.get("parity", "N"))
        self.c_stop = combo([("1", 1), ("1.5", 1.5), ("2", 2)], None, c.get("stop", 1))
        self.c_flow = combo([("无", "none"), ("RTS/CTS", "hw"), ("XON/XOFF", "sw")], None, c.get("flow", "none"))
        self.k_dtr, self.k_rts = check("DTR", self._lines, c.get("dtr", True)), check("RTS", self._lines, c.get("rts", True))
        self.k_auto = check("断线自动重连", lambda v: self.conn and setattr(self.conn, "auto_reconnect", v), c.get("auto", True))
        self.b_open = button("打开", self.toggle, "plug", "primary")
        t = self.term
        self.k_hex = check("HEX 显示", self._disp, c.get("hex", False))
        self.c_enc = combo([("UTF-8", "utf-8"), ("GBK", "gb18030"), ("ASCII / Latin-1", "latin-1")], self._disp, c.get("enc", "utf-8"))
        self.k_stamp = check("时间戳", self._disp, c.get("stamp", True))
        self.k_wrap = check("自动换行", self._disp, c.get("wrap", True))
        self.k_tx = check("显示发送内容", self._disp, c.get("show_tx", True))
        self.k_scroll = check("自动滚动", lambda v: setattr(t, "auto_scroll", v), True)
        self.s_buf = spin(1, 256, c.get("buf", 8), lambda: setattr(t, "max_bytes", self.s_buf.value() << 20), " MB")
        self.s_buf.setToolTip("接收缓冲上限，超出后丢弃最早的数据，内存不会无限增长")
        self.g_real = group("串口参数", ("端口", self.c_port), ("波特率", self.c_baud), ("数据位", self.c_bits), ("校验位", self.c_par),
                            ("停止位", self.c_stop), ("流控", self.c_flow), row(self.k_dtr, self.k_rts, self.k_auto, None))
        self.g_virt = group("虚拟设备", ("设备", self.c_dev), self.l_dev)
        self.parser = ParserEditor()
        if c.get("parser"):
            self.parser.set_config(ParserConfig.from_dict(c["parser"]))
        self.parser.applied.connect(self._apply_parser)
        self.cfg_panel = panel(group("连接", ("类型", self.c_kind)), self.g_real, self.g_virt, self.b_open,
                               group("接收显示", row(self.k_hex, self.k_stamp, self.k_wrap, None), row(self.k_tx, self.k_scroll, None),
                                     ("文本编码", self.c_enc), ("缓冲上限", self.s_buf)), width=300)
        self.parse_panel = panel(self.parser, width=300)
        self._kind()
        self._disp()
        if not c.get("parser"):
            self._dev_changed()

    def _kind(self) -> None:
        v = self.c_kind.currentData() == "virt"
        self.g_real.setVisible(not v)
        self.g_virt.setVisible(v)
        if v and hasattr(self, "parser"):
            self._dev_changed()

    def _dev_changed(self) -> None:
        d = DEVICES[self.c_dev.currentData()]
        self.l_dev.setText(d.desc + "。\n数据由软件生成，界面会标注“模拟”。")
        if hasattr(self, "parser") and self.c_kind.currentData() == "virt":
            self.parser.set_config(d.parser)

    def _ports(self, ports) -> None:
        cur = self.c_port.currentData() or self.c_port.currentText()
        self.c_port.blockSignals(True)
        self.c_port.clear()
        for d, desc in ports:
            self.c_port.addItem(f"{d}  {desc}" if desc and desc != "n/a" else d, d)
        i = self.c_port.findData(cur)
        if i >= 0:
            self.c_port.setCurrentIndex(i)
        elif cur:
            self.c_port.setEditText(str(cur))
        elif not ports:
            self.c_port.lineEdit().setPlaceholderText("未检测到串口")
        self.c_port.blockSignals(False)
        self._port_home()

    def _port_home(self) -> None:
        """从开头显示，保证端口号可见；完整名称放在提示中。"""
        if not self.c_port.lineEdit().hasFocus():
            self.c_port.lineEdit().setCursorPosition(0)
        self.c_port.setToolTip(self.c_port.currentText())

    def _port(self) -> str:
        i = self.c_port.currentIndex()
        if i >= 0 and self.c_port.currentText() == self.c_port.itemText(i):
            return self.c_port.itemData(i)
        return self.c_port.currentText().split()[0] if self.c_port.currentText().strip() else ""

    def _disp(self, *_):
        t = self.term
        t.hex, t.encoding, t.stamp, t.show_tx = self.k_hex.isChecked(), self.c_enc.currentData(), self.k_stamp.isChecked(), self.k_tx.isChecked()
        t.setLineWrapMode(Terminal.LineWrapMode.WidgetWidth if self.k_wrap.isChecked() else Terminal.LineWrapMode.NoWrap)
        t.rerender()

    def _lines(self, *_):
        if self.conn and isinstance(self.conn.transport, SerialTransport) and self.conn.is_open:
            try:
                self.conn.transport.set_lines(self.k_dtr.isChecked(), self.k_rts.isChecked())
            except OSError as e:
                log.warning("设置 DTR/RTS 失败：%s", e)

    # ---- 连接 ----
    def toggle(self) -> None:
        if self.conn and self.conn.state != "closed":
            self.conn.close()
            return
        try:
            cfg = self.parser.config()
        except ValueError as e:
            error(self, f"解析格式有误：{e}")
            return
        try:
            tp, base = self._transport()
        except ValueError as e:
            error(self, str(e))
            return
        old = self.conn
        name, n = base, 2
        while any(c.name == name and c is not old for c in hub().items):
            name, n = f"{base} #{n}", n + 1
        if old is not None and type(old.transport) is type(tp):      # 复用连接对象，其他模块的绑定保持有效
            old.transport, old.name = tp, name
            old.auto_reconnect = self.k_auto.isChecked()
            old.set_parser(cfg)
            hub().changed.emit()
        else:
            if old is not None:
                self.detach()
                hub().remove(old)
            self.attach(hub().add(Connection(tp, name, cfg, self.k_auto.isChecked())))
        self.conn.open()

    def _transport(self):
        """按界面参数创建传输对象 → (传输对象, 连接名)；参数有误抛 ValueError。"""
        if self.c_kind.currentData() == "virt":
            k = self.c_dev.currentData()
            return VirtualTransport(k), f"[模拟] {DEVICES[k].title}"
        port = self._port()
        if not port:
            raise ValueError("请选择串口。没有硬件时可把类型改为“虚拟串口”。")
        try:
            baud = int(self.c_baud.currentText())
        except ValueError:
            baud = 0
        if not 50 <= baud <= 12_000_000:
            raise ValueError("波特率必须是 50–12000000 之间的整数。")
        if any(isinstance(c.transport, SerialTransport) and c.transport.port == port and c.state != "closed" and c is not self.conn for c in hub().items):
            raise ValueError(f"{port} 已在另一个会话中打开。")
        fl = self.c_flow.currentData()
        return SerialTransport(port, baud, self.c_bits.currentData(), self.c_par.currentData(), self.c_stop.currentData(),
                               fl == "hw", fl == "sw", self.k_dtr.isChecked(), self.k_rts.isChecked()), port

    def attach(self, conn: Connection) -> None:
        self.conn = conn
        conn.received.connect(self._rx)
        conn.sent.connect(self._tx)
        conn.samples.connect(self._samples)
        conn.stateChanged.connect(self._state)
        conn.errorText.connect(self._err)
        conn.progress.connect(self._progress)
        if conn.is_sim:
            set_combo(self.c_kind, "virt")
            set_combo(self.c_dev, conn.transport.device_key)
        elif isinstance(conn.transport, SerialTransport):
            self.c_port.setEditText(conn.transport.port)
        self.parser.set_config(conn.parser_cfg)
        self._state()

    def detach(self) -> None:
        c = self.conn
        if c:
            for s, f in ((c.received, self._rx), (c.sent, self._tx), (c.samples, self._samples), (c.stateChanged, self._state),
                         (c.errorText, self._err), (c.progress, self._progress)):
                s.disconnect(f)
            self.conn = None

    def _state(self, *_):
        s = self.conn.state if self.conn else "closed"
        on = s != "closed"
        self.b_open.setText("关闭" if on else "打开")
        self.b_open.setProperty("kind", "danger" if on else "primary")
        self.b_open.style().unpolish(self.b_open)
        self.b_open.style().polish(self.b_open)
        for w in (self.c_kind, self.g_real, self.g_virt):
            w.setEnabled(not on)
        for w in (self.b_send, self.b_file, self.k_timer, self.b_cycle):
            w.setEnabled(s == "open")
        if s != "open":
            self.k_timer.setChecked(False)
            self.t_cyc.stop()
            self.b_cycle.setChecked(False)
        self.badge.set(self.conn.is_sim if self.conn and on else None, None if s == "open" else STATE_CN[s])
        self.page.session_changed(self)

    def title(self) -> str:
        return self.conn.name if self.conn else "未连接"

    def _err(self, m: str) -> None:
        self.l_msg.setText(m)
        log.warning(m) if "打开失败" not in m else None

    # ---- 接收 ----
    def _rx(self, chunks) -> None:
        self.term.add_rx(chunks)
        if self.log_file:
            try:
                self.log_file.write(b"".join(c[1] for c in chunks))
            except OSError as e:
                self.b_log.setChecked(False)
                log.error("实时保存失败：%s", e)

    def _tx(self, x) -> None:
        self.term.add_tx(*x)

    def _toggle_log(self, on: bool) -> None:
        if self.log_file:
            self.log_file.close()
            log.info("接收数据已保存：%s", self.log_file.name)
            self.log_file = None
        if on:
            f = ask_save(self, "实时保存接收数据（原始字节）", f"串口_{time.strftime('%Y%m%d_%H%M%S')}.txt", "文本 (*.txt);;二进制 (*.bin)")
            if f:
                self.log_file = open(f, "ab")
            else:
                self.b_log.setChecked(False)

    def _save_rx(self) -> None:
        f = ask_save(self, "保存接收数据", f"串口_{time.strftime('%Y%m%d_%H%M%S')}.txt",
                     "显示内容 (*.txt);;原始字节 (*.bin);;解析变量 CSV (*.csv)")
        if not f:
            return
        if f.endswith(".bin"):
            data = self.term.raw_rx()
            open(f, "wb").write(data)
        elif f.endswith(".csv"):
            self._export_vars(f)
        else:
            open(f, "w", encoding="utf-8").write(self.term.toPlainText())
        log.info("已保存：%s", f)

    def _clear(self) -> None:
        self.term.clear_all()
        c = self.conn
        if c:
            c.rx_bytes = c.tx_bytes = c.rows = 0
            c.parser.ok = c.parser.bad = 0
        self._hist.clear()
        self._rows.clear()
        self.l_msg.setText("")

    def _find(self) -> None:
        n = self.term.find_text(self.find.text())
        self.l_find.setText(f"{n} 处" if self.find.text() else "")

    def _filter(self, *_):
        self.l_msg.setText(self.term.set_filter(self.filt.text(), self.k_re.isChecked()))

    def _stats(self) -> None:
        c = self.conn
        if not c:
            self.l_stat.setText(self.IDLE)
            return
        p = c.parser
        s = (f"{STATE_CN[c.state]}　{c.transport.describe()}　　接收 {c.rx_bytes:,} 字节（{fmt(c.rx_rate, 'B/s', 3)}）　发送 {c.tx_bytes:,} 字节"
             f"　　缓冲 {self.term.bytes / 1048576:.2f} / {self.s_buf.value()} MB")
        if c.parser_cfg.kind != "none":
            s += f"　　解析 {p.ok:,} 帧 / 错误 {p.bad:,}"
        if c.ui_dropped:
            s += f"　　显示丢弃 {c.ui_dropped:,} 字节"
        self.l_stat.setText(s)

    # ---- 变量 ----
    def _build_vars(self) -> None:
        self.t_vars = table(["变量", "当前值", "最小值", "最大值", "平均值", "计数"])
        self.t_vars.setFont(theme.mono(9.5))
        self._hist: dict[str, list] = {}
        self.l_vars = label("解析成功后在此显示各变量。解析格式在右侧“数据解析”面板设置。", "muted")
        self.w_vars = QWidget()
        l = QVBoxLayout(self.w_vars)
        l.setContentsMargins(6, 6, 6, 6)
        l.addWidget(self.t_vars, 1)
        l.addWidget(row(self.l_vars, None, button("导出 CSV…", lambda: self._export_vars(), "export"),
                        button("在示波器中显示", self._to_scope, "scope")))
        self._rows = RowHistory()
        self._vt = QTimer(self)
        self._vt.timeout.connect(self._show_vars)
        self._vt.start(150)

    def _samples(self, batches) -> None:
        import numpy as np
        for b in batches:
            for n, v in zip(b.names, b.data):
                g = v[np.isfinite(v)]
                if g.size:
                    h = self._hist.setdefault(n, [0.0, float("inf"), float("-inf"), 0.0, 0])
                    h[0], h[1], h[2] = float(g[-1]), min(h[1], float(g.min())), max(h[2], float(g.max()))
                    h[3] += float(g.sum())
                    h[4] += g.size
            self._rows.append(b)

    def _show_vars(self) -> None:
        if not self.t_vars.isVisible() or not self._hist:
            return
        t = self.t_vars
        t.setRowCount(len(self._hist))
        for r, (n, h) in enumerate(self._hist.items()):
            for c, v in enumerate((n, f"{h[0]:.6g}", f"{h[1]:.6g}", f"{h[2]:.6g}", f"{h[3] / h[4]:.6g}", f"{h[4]:,}")):
                put(t, r, c, v, c > 0)
        self.l_vars.setText(f"行速率 {fmt(self.conn.row_rate, '行/s', 3) if self.conn else '—'}　历史 {len(self._rows):,} 行")

    def _export_vars(self, f: str = "") -> None:
        if not self._rows:
            error(self, "还没有解析到数据。")
            return
        f = f or ask_save(self, "导出解析数据", f"变量_{time.strftime('%Y%m%d_%H%M%S')}.csv", "CSV 文件 (*.csv)")
        if not f:
            return
        names = list(self._hist)
        with open(f, "w", encoding="utf-8-sig") as fh:
            fh.write(f"# ElectronStudio simulated={int(bool(self.conn and self.conn.is_sim))} 时间为电脑接收时刻，同一批数据时刻相同\n")
            fh.write("接收时刻," + ",".join(names) + "\n")
            for ns, t, d in self._rows.blocks():
                pos = {n: i for i, n in enumerate(ns)}
                for k, tk in enumerate(t.tolist()):
                    ts = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(tk)) + f".{int(tk % 1 * 1000):03d}"
                    fh.write(ts + "," + ",".join(f"{d[pos[n], k]:.9g}" if n in pos else "" for n in names) + "\n")
        log.info("解析数据已导出：%s", f)

    def _to_scope(self) -> None:
        if not self.conn:
            error(self, "请先打开连接。")
            return
        self.page.main.open_page("scope").use_connection(self.conn)

    def _apply_parser(self, cfg: ParserConfig) -> None:
        self._hist.clear()
        self._rows.clear()
        self.t_vars.setRowCount(0)
        if self.conn:
            self.conn.set_parser(cfg)
            log.info("%s 解析格式已更新", self.conn.name)

    # ---- 发送 ----
    def _build_send(self, c: dict) -> None:
        self.e_send = QPlainTextEdit(c.get("text", ""))
        self.e_send.setPlaceholderText("输入要发送的内容，Ctrl+Enter 发送")
        self.e_send.setFont(theme.mono(9.5))
        self.k_shex = check("HEX 发送", None, c.get("shex", False))
        self.c_eol = combo([(a, b.hex()) for a, b in EOLS], None, c.get("eol", "0d0a"))
        self.c_ck = combo([(v, k) for k, v in CK_CN.items()], None, c.get("ck", "none"))
        self.c_ck.setToolTip("在发送内容末尾自动附加校验")
        self.b_send = button("发送", self.send_text, "send", "primary")
        self.k_timer = QCheckBox("定时发送")
        self.s_int = spin(1, 3_600_000, c.get("interval", 1000), self._reint, " ms")
        self.s_times = spin(0, 1_000_000, 0, None, " 次")
        self.s_times.setSpecialValueText("不限次数")
        self.k_timer.toggled.connect(self._timer_toggle)
        self.l_msg = label("", "warn", True)
        single = QWidget()
        l = QVBoxLayout(single)
        l.setContentsMargins(6, 6, 6, 6)
        l.addWidget(self.e_send, 1)
        l.addWidget(row(self.k_shex, label("行尾", "muted"), self.c_eol, label("附加校验", "muted"), self.c_ck, self.k_timer, self.s_int, self.s_times,
                        self.l_msg, self.b_send, stretch=8))
        # 指令列表
        self.t_cmd = table(["启用", "名称", "内容", "HEX", "延时(ms)", ""], 0, True)
        h = self.t_cmd.horizontalHeader()
        h.setSectionResizeMode(h.ResizeMode.Fixed)
        h.setSectionResizeMode(2, h.ResizeMode.Stretch)
        for i, w in ((0, 46), (1, 130), (3, 46), (4, 82), (5, 66)):
            self.t_cmd.setColumnWidth(i, w)
        for x in c.get("cmds", [{"name": "去皮", "text": "TARE"}, {"name": "启动", "text": "RUN=1"}, {"name": "停止", "text": "STOP"}]):
            self._add_cmd(x)
        self.b_cycle = button("循环发送", self._cycle, "auto", checkable=True)
        self.s_loops = spin(0, 1_000_000, 0, None, " 轮")
        self.s_loops.setSpecialValueText("不限轮数")
        multi = QWidget()
        l = QVBoxLayout(multi)
        l.setContentsMargins(6, 6, 6, 6)
        l.addWidget(self.t_cmd, 1)
        l.addWidget(row(button("添加", lambda: self._add_cmd({}), "plus"), button("删除", self._del_cmd, "trash"),
                        button("导入…", self._import_cmds, "import"), button("导出…", self._export_cmds, "export"), None,
                        label("按顺序发送勾选的指令", "muted"), self.s_loops, self.b_cycle))
        # 快捷按钮
        self.quick: list[dict] = c.get("quick", [{"name": "查询", "text": "?", "hex": False}, {"name": "去皮", "text": "TARE", "hex": False},
                                                 {"name": "心跳", "text": "HB", "hex": False}])
        qw = QWidget()
        self.q_grid = QGridLayout(qw)
        self.q_grid.setContentsMargins(8, 8, 8, 8)
        self.q_grid.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self._fill_quick()
        # 文件
        self.e_file = QLineEdit()
        self.e_file.setPlaceholderText("选择要发送的文件")
        self.s_chunk, self.s_gap = spin(1, 65536, 1024, None, " 字节"), dspin(0, 5000, 0, None, " ms", 1, 1)
        self.pb = QProgressBar()
        self.b_file = button("发送文件", self._send_file, "send", "primary")
        self.b_stopf = button("取消", lambda: self._cancel and self._cancel.set(), "stop")
        self.b_stopf.setEnabled(False)
        fw = QWidget()
        l = QVBoxLayout(fw)
        l.setContentsMargins(8, 8, 8, 8)
        l.addWidget(row(self.e_file, button("选择…", self._pick, "open"), stretch=0))
        l.addWidget(row("每块", self.s_chunk, "块间隔", self.s_gap, self.pb, self.b_file, self.b_stopf, stretch=4))
        l.addStretch(1)
        self.w_send = QTabWidget()
        for w, t in ((single, "单条发送"), (multi, "指令列表"), (qw, "快捷按钮"), (fw, "文件发送")):
            self.w_send.addTab(w, t)
        self.w_send.setMinimumHeight(150)
        self.w_send.currentChanged.connect(lambda _: None)

    def _payload(self, text: str, is_hex: bool) -> bytes:
        eol = bytes.fromhex(self.c_eol.currentData()) if not is_hex else b""
        return build_payload(text, is_hex, self.c_enc.currentData(), eol, self.c_ck.currentData())

    def _do_send(self, text: str, is_hex: bool) -> bool:
        if not self.conn or not self.conn.is_open:
            self.l_msg.setText("未连接，无法发送")
            return False
        try:
            d = self._payload(text, is_hex)
        except (ValueError, UnicodeEncodeError) as e:
            self.l_msg.setText(str(e) if not isinstance(e, UnicodeEncodeError) else "内容含当前编码无法表示的字符")
            return False
        self.l_msg.setText("")
        return self.conn.send(d)

    def send_text(self) -> None:
        self._do_send(self.e_send.toPlainText().replace("\n", "\r\n") if not self.k_shex.isChecked() else self.e_send.toPlainText(), self.k_shex.isChecked())

    def _timer_toggle(self, on: bool) -> None:
        self._sent_n = 0
        if on:
            self.t_send.start(self.s_int.value())
            self._auto_send()
        else:
            self.t_send.stop()

    def _reint(self) -> None:
        if self.t_send.isActive():
            self.t_send.setInterval(self.s_int.value())

    def _auto_send(self) -> None:
        if not self._do_send(self.e_send.toPlainText(), self.k_shex.isChecked()):
            self.k_timer.setChecked(False)
            return
        self._sent_n += 1
        if self.s_times.value() and self._sent_n >= self.s_times.value():
            self.k_timer.setChecked(False)

    def _add_cmd(self, x: dict) -> None:
        r = self.t_cmd.rowCount()
        self.t_cmd.insertRow(r)
        for c, k in ((0, "on"), (3, "hex")):
            it = QTableWidgetItem()
            it.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
            it.setCheckState(Qt.CheckState.Checked if x.get(k, k == "on") else Qt.CheckState.Unchecked)
            self.t_cmd.setItem(r, c, it)
        self.t_cmd.setItem(r, 1, QTableWidgetItem(x.get("name", f"指令{r + 1}")))
        self.t_cmd.setItem(r, 2, QTableWidgetItem(x.get("text", "")))
        self.t_cmd.setItem(r, 4, QTableWidgetItem(str(x.get("delay", 500))))
        b = button("发送")
        b.setStyleSheet("padding:1px 6px;")
        b.clicked.connect(lambda *_: self._send_row(next(i for i in range(self.t_cmd.rowCount()) if self.t_cmd.cellWidget(i, 5) is b)))
        self.t_cmd.setCellWidget(r, 5, b)

    def _del_cmd(self) -> None:
        if self.t_cmd.currentRow() >= 0:
            self.t_cmd.removeRow(self.t_cmd.currentRow())

    def cmds(self) -> list[dict]:
        out = []
        for r in range(self.t_cmd.rowCount()):
            g = lambda c: self.t_cmd.item(r, c).text() if self.t_cmd.item(r, c) else ""  # noqa: E731, B023
            try:
                d = max(0, int(float(g(4))))
            except ValueError:
                d = 500
            out.append({"on": self.t_cmd.item(r, 0).checkState() == Qt.CheckState.Checked, "name": g(1), "text": g(2),
                        "hex": self.t_cmd.item(r, 3).checkState() == Qt.CheckState.Checked, "delay": d})
        return out

    def _send_row(self, r: int) -> bool:
        x = self.cmds()[r]
        return self._do_send(x["text"], x["hex"])

    def _cycle(self, on: bool) -> None:
        self._cyc, self._round = 0, 0
        self.t_cyc.stop()
        if on:
            self._cycle_next()

    def _cycle_next(self) -> None:
        cs = self.cmds()
        idx = [i for i, x in enumerate(cs) if x["on"] and x["text"]]
        if not idx:
            self.b_cycle.setChecked(False)
            self.l_msg.setText("没有勾选的指令")
            return
        if self._cyc >= len(idx):
            self._cyc = 0
            self._round += 1
            if self.s_loops.value() and self._round >= self.s_loops.value():
                self.b_cycle.setChecked(False)
                return
        i = idx[self._cyc]
        self._cyc += 1
        self.t_cmd.selectRow(i)
        if not self._send_row(i):
            self.b_cycle.setChecked(False)
            return
        self.t_cyc.start(max(1, cs[i]["delay"]))

    def _export_cmds(self) -> None:
        f = ask_save(self, "导出指令列表", "指令列表.json", "JSON (*.json)")
        if f:
            from ..core.settings import write_json_atomic
            write_json_atomic(f, self.cmds())

    def _import_cmds(self) -> None:
        f = ask_open(self, "导入指令列表", "JSON (*.json)")
        if f:
            import json
            try:
                xs = json.loads(open(f, encoding="utf-8").read())
                if not isinstance(xs, list) or not all(isinstance(x, dict) for x in xs):
                    raise ValueError("格式不正确")
            except (ValueError, OSError) as e:
                error(self, f"导入失败：{e}")
                return
            for x in xs:
                self._add_cmd(x)

    def _fill_quick(self) -> None:
        while self.q_grid.count():
            self.q_grid.takeAt(0).widget().deleteLater()
        for i, q in enumerate(self.quick):
            b = button(q["name"], lambda x=q: self._do_send(x["text"], x.get("hex", False)), tip=("HEX " if q.get("hex") else "") + q["text"] + "\n右键编辑或删除")
            b.setMinimumWidth(96)
            b.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            b.customContextMenuRequested.connect(lambda _p, k=i, w=b: self._quick_menu(k, w))
            self.q_grid.addWidget(b, i // 8, i % 8)
        self.q_grid.addWidget(button("新建", lambda: self._edit_quick(None), "plus"), len(self.quick) // 8, len(self.quick) % 8)

    def _edit_quick(self, k: int | None) -> None:
        q = self.quick[k] if k is not None else {"name": f"按钮{len(self.quick) + 1}", "text": "", "hex": False}
        name, ok = QInputDialog.getText(self, "快捷按钮", "按钮名称", text=q["name"])
        if not ok or not name.strip():
            return
        text, ok = QInputDialog.getText(self, "快捷按钮", "发送内容（以 HEX: 开头表示十六进制）", text=("HEX:" if q.get("hex") else "") + q["text"])
        if not ok:
            return
        h = text.upper().startswith("HEX:")
        q = {"name": name.strip(), "text": text[4:].strip() if h else text, "hex": h}
        if k is None:
            self.quick.append(q)
        else:
            self.quick[k] = q
        self._fill_quick()

    def _quick_menu(self, k: int, w: QWidget) -> None:
        m = QMenu(self)
        m.addAction("编辑…").triggered.connect(lambda *_: self._edit_quick(k))
        m.addAction("删除").triggered.connect(lambda *_: (self.quick.pop(k), self._fill_quick()))
        m.exec(w.mapToGlobal(w.rect().bottomLeft()))

    def _pick(self) -> None:
        f = ask_open(self, "选择要发送的文件", "所有文件 (*)")
        if f:
            self.e_file.setText(f)

    def _send_file(self) -> None:
        try:
            with open(self.e_file.text(), "rb") as fh:
                d = fh.read(256 << 20)
        except OSError as e:
            error(self, f"无法读取文件：{e}")
            return
        if not d:
            error(self, "文件为空。")
            return
        self.pb.setRange(0, len(d))
        self.pb.setValue(0)
        self.b_stopf.setEnabled(True)
        self.b_file.setEnabled(False)
        self._cancel = self.conn.send_file(d, self.s_chunk.value(), self.s_gap.value() / 1000)

    def _progress(self, a: int, b: int) -> None:
        if a < 0 or a >= b:
            self.b_stopf.setEnabled(False)
            self.b_file.setEnabled(bool(self.conn and self.conn.is_open))
            log.info("文件发送%s", "已取消" if a < 0 else f"完成，共 {b:,} 字节")
        if a >= 0:
            self.pb.setValue(a)

    def dump(self) -> dict:
        try:
            p = self.parser.config().to_dict()
        except ValueError:
            p = None
        return {"kind": self.c_kind.currentData(), "port": self._port(), "device": self.c_dev.currentData(),
                "baud": int(self.c_baud.currentText()) if self.c_baud.currentText().isdigit() else 115200, "bits": self.c_bits.currentData(),
                "parity": self.c_par.currentData(), "stop": self.c_stop.currentData(), "flow": self.c_flow.currentData(),
                "dtr": self.k_dtr.isChecked(), "rts": self.k_rts.isChecked(), "auto": self.k_auto.isChecked(), "hex": self.k_hex.isChecked(),
                "enc": self.c_enc.currentData(), "stamp": self.k_stamp.isChecked(), "wrap": self.k_wrap.isChecked(), "show_tx": self.k_tx.isChecked(),
                "buf": self.s_buf.value(), "parser": p, "text": self.e_send.toPlainText(), "shex": self.k_shex.isChecked(),
                "eol": self.c_eol.currentData(), "ck": self.c_ck.currentData(), "interval": self.s_int.value(), "cmds": self.cmds(), "quick": self.quick}

    def dispose(self) -> None:
        self.timer.stop()
        self.t_send.stop()
        self.t_cyc.stop()
        self._vt.stop()
        if self._cancel:
            self._cancel.set()
        if self.log_file:
            self.log_file.close()
            self.log_file = None
        try:
            watcher().changed.disconnect(self._ports)
        except (RuntimeError, TypeError):
            pass


class SerialPage(ModulePage):
    SESSION = Session
    TYPES = (SerialTransport, VirtualTransport)
    KEY, TITLE = "serial_sessions", "串口"

    def __init__(self) -> None:
        super().__init__()
        self._busy = True
        self.tabs = QTabWidget()
        self.tabs.setTabsClosable(True)
        self.tabs.setMovable(True)
        self.tabs.setDocumentMode(True)
        self.tabs.tabCloseRequested.connect(self.close_session)
        self.tabs.currentChanged.connect(self._cur_changed)
        self.tabs.setCornerWidget(tool("plus", f"新建{self.TITLE}会话（Ctrl+T）", self.new_session))
        self.setCentralWidget(self.tabs)
        self.st_cfg, self.st_parse = QStackedWidget(), QStackedWidget()
        a = self.add_dock("连接与显示", self.st_cfg, name="cfg")
        b = self.add_dock("数据解析", self.st_parse, name="parse")
        self.tabifyDockWidget(a, b)
        a.raise_()
        self.setTabPosition(Qt.DockWidgetArea.RightDockWidgetArea, QTabWidget.TabPosition.North)
        self.resizeDocks([a], [320], Qt.Orientation.Horizontal)
        self.shortcut("Ctrl+T", self.new_session)
        self.shortcut("Ctrl+Return", lambda: self.tabs.currentWidget() and self.tabs.currentWidget().send_text())
        self._busy = False
        for c in hub().items:                       # 接管已存在的串口/虚拟连接
            if isinstance(c.transport, self.TYPES):
                self._add(self.SESSION(self, c))
        hub().changed.connect(self._hub_changed)
        if not self.tabs.count():
            self.new_session()

    def _add(self, s: Session) -> Session:
        self.st_cfg.addWidget(s.cfg_panel)
        self.st_parse.addWidget(s.parse_panel)
        i = self.tabs.addTab(s, s.title())
        self.tabs.setCurrentIndex(i)
        return s

    def new_session(self) -> Session:
        return self._add(self.SESSION(self))

    def sessions(self) -> list[Session]:
        return [self.tabs.widget(i) for i in range(self.tabs.count())]

    def close_session(self, i: int) -> None:
        s = self.tabs.widget(i)
        c = s.conn
        s.detach()
        s.dispose()
        self.tabs.removeTab(i)
        for st, w in ((self.st_cfg, s.cfg_panel), (self.st_parse, s.parse_panel)):
            st.removeWidget(w)
            w.deleteLater()
        s.deleteLater()
        if c:
            hub().remove(c)
        if not self.tabs.count():
            self.new_session()

    def _hub_changed(self) -> None:
        if self._busy:
            return
        have = {s.conn for s in self.sessions()}
        for c in hub().items:                       # 其他模块新启动的虚拟设备
            if c not in have and isinstance(c.transport, self.TYPES):
                blank = next((s for s in self.sessions() if s.conn is None and not s.b_open.isDown()), None)
                if blank and c.is_sim:
                    blank.attach(c)
                elif c.is_sim:
                    self._add(self.SESSION(self, c))
        for s in self.sessions():
            if s.conn is not None and s.conn not in hub().items:
                s.detach()
                s._state()

    def _cur_changed(self, i: int) -> None:
        s = self.tabs.widget(i)
        if s:
            self.st_cfg.setCurrentWidget(s.cfg_panel)
            self.st_parse.setCurrentWidget(s.parse_panel)

    def session_changed(self, s: Session) -> None:
        i = self.tabs.indexOf(s)
        if i >= 0:
            self.tabs.setTabText(i, s.title())
            p = theme.cur()
            st = s.conn.state if s.conn else "closed"
            from PySide6.QtGui import QColor
            self.tabs.tabBar().setTabTextColor(i, QColor(p.err if st == "lost" else p.muted if st != "open" else p.warn if s.conn.is_sim else p.ok))

    def save_state(self) -> dict:
        ss = [s.dump() for s in self.sessions()]
        settings().set(self.KEY, ss, save=False)
        return {"sessions": ss}

    def load_state(self, d: dict) -> None:
        ss = d.get("sessions") or []
        if ss and all(s.conn is None for s in self.sessions()):
            blanks = self.sessions()
            for c in ss:
                self._add(self.SESSION(self, cfg=c))
            for b in blanks:
                self.close_session(self.tabs.indexOf(b))
            self.tabs.setCurrentIndex(0)

    def shutdown(self) -> None:
        hub().changed.disconnect(self._hub_changed)
        for s in self.sessions():
            c = s.conn
            s.detach()
            s.dispose()
            if c:
                hub().remove(c)

