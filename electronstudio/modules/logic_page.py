"""逻辑分析仪页面：导入采样文件，解码 UART/SPI/I²C/CAN/PWM，解析 CAN 记录。"""
from __future__ import annotations

import csv

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QInputDialog, QLineEdit, QTableWidget, QTabWidget, QVBoxLayout, QWidget

from ..core import logbus
from ..core.units import fmt
from ..core.workers import run_async
from ..dsp import logic as L
from ..scope.engine import engine
from ..ui import theme
from ..ui.logicview import LogicView
from ..ui.widgets import (FitStack, ModulePage, SimBadge, UnitEdit, ask_open, ask_save, button, check, combo, error, group, label, panel, put, row,
                          spin, table, tool)

log = logbus.get("logic")
PROTO = [("UART", "uart"), ("SPI", "spi"), ("I²C", "i2c"), ("CAN 2.0（引脚电平）", "can"), ("PWM", "pwm")]


class LogicPage(ModulePage):
    def __init__(self) -> None:
        super().__init__()
        self.d: L.LogicData | None = None
        self.decs: list[dict] = []
        self.frames: list[L.CanFrame] = []
        self.view = LogicView()
        self.view.markers.connect(self._marks)
        self.l_info = label("真实高速采集需要逻辑分析仪硬件，请用其软件导出文件后在此打开。普通串口的采样能力不足，不能代替逻辑分析仪。", "muted")
        self.l_mark = label("", "muted")
        self.badge = SimBadge()
        c = QWidget()
        l = QVBoxLayout(c)
        l.setContentsMargins(6, 6, 6, 4)
        l.addWidget(row(button("打开采样文件…", self.open_file, "open", "primary"), button("由示波器通道转换…", self.from_scope, "scope"),
                        button("演示信号", self.load_demo, "logic", tip="软件合成的 UART/SPI/I²C/PWM/CAN 信号"),
                        tool("zoomin", "放大", lambda: self.view.zoom(.5)), tool("zoomout", "缩小", lambda: self.view.zoom(2)),
                        tool("full", "显示全部", self.view.fit), tool("export", "导出为 CSV", self._export), None, self.badge))
        l.addWidget(self.view, 1)
        l.addWidget(row(self.l_info, None, self.l_mark))
        self.setCentralWidget(c)
        a = self.add_dock("协议解码", self._dec_panel(), name="dec")
        b = self.add_dock("触发与测量", self._trig_panel(), name="trg")
        self.tabifyDockWidget(a, b)
        a.raise_()
        self.setTabPosition(Qt.DockWidgetArea.RightDockWidgetArea, QTabWidget.TabPosition.North)
        self.t = table(["时间", "协议", "类型", "内容", "数值"])
        self.t.setFont(theme.mono(9))
        self.t.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.t.cellClicked.connect(lambda r, _: self.view.goto(self._items[r][1].a, self._items[r][1].b))
        self._items: list = []
        self.e_find = QLineEdit()
        self.e_find.setPlaceholderText("筛选内容，例如 0x68、ACK、错")
        self.e_find.textChanged.connect(self._fill)
        self.l_cnt = label("", "muted")
        w = QWidget()
        l = QVBoxLayout(w)
        l.setContentsMargins(6, 6, 6, 6)
        l.addWidget(row(self.e_find, self.l_cnt, button("导出解码结果…", self._export_dec, "export"), stretch=0))
        l.addWidget(self.t, 1)
        d1 = self.add_dock("解码结果", w, Qt.DockWidgetArea.BottomDockWidgetArea, "res")
        d2 = self.add_dock("CAN 记录文件", self._can_panel(), Qt.DockWidgetArea.BottomDockWidgetArea, "can")
        self.tabifyDockWidget(d1, d2)
        d1.raise_()
        self.resizeDocks([d1], [230], Qt.Orientation.Vertical)
        self.resizeDocks([a], [310], Qt.Orientation.Horizontal)
        self._sync_ch()

    # ---- 面板 ----
    def _ch(self, none: bool = False):
        c = combo([])
        c.es_none = none
        self._chs.append(c)
        return c

    def _dec_panel(self) -> QWidget:
        self._chs: list = []
        self.c_p = combo(PROTO, lambda: self.st.setCurrentIndex(self.c_p.currentIndex()))
        self.st = FitStack()
        self.u_ch, self.u_baud = self._ch(), combo([("自动估计", 0)] + [(str(b), b) for b in (9600, 19200, 38400, 57600, 115200, 230400, 460800, 921600, 1000000)], None, 0, True)
        self.u_bits, self.u_par = combo([8, 7, 9, 6, 5]), combo([("无", "N"), ("偶", "E"), ("奇", "O")])
        self.u_stop, self.u_inv, self.u_msb = combo([("1", 1), ("1.5", 1.5), ("2", 2)]), check("反相电平"), check("高位在前")
        self.s_clk, self.s_mosi, self.s_miso, self.s_cs = self._ch(), self._ch(True), self._ch(True), self._ch(True)
        self.s_mode = combo([("模式 0（CPOL=0 CPHA=0）", 0), ("模式 1（CPOL=0 CPHA=1）", 1), ("模式 2（CPOL=1 CPHA=0）", 2), ("模式 3（CPOL=1 CPHA=1）", 3)])
        self.s_bits, self.s_lsb, self.s_csh = spin(4, 32, 8, None, " 位"), check("低位在前"), check("片选高有效")
        self.i_scl, self.i_sda = self._ch(), self._ch()
        self.c_ch, self.c_rate = self._ch(), UnitEdit(500e3, "bit/s", 1e3, 1e6)
        self.c_sp = spin(50, 90, 75, None, " %")
        self.p_ch = self._ch()
        for g in (group("UART", ("数据线", self.u_ch), ("波特率", self.u_baud), ("数据位", self.u_bits), ("校验", self.u_par), ("停止位", self.u_stop), row(self.u_inv, self.u_msb, None)),
                  group("SPI", ("时钟", self.s_clk), ("MOSI", self.s_mosi), ("MISO", self.s_miso), ("片选", self.s_cs), ("模式", self.s_mode), ("字长", self.s_bits), row(self.s_lsb, self.s_csh, None)),
                  group("I²C", ("SCL", self.i_scl), ("SDA", self.i_sda)),
                  group("CAN（收发器 RXD 引脚）", ("信号", self.c_ch), ("波特率", self.c_rate), ("采样点", self.c_sp)),
                  group("PWM", ("信号", self.p_ch))):
            self.st.addWidget(g)
        self.t_dec = table(["已添加的解码器"])
        self.t_dec.setMaximumHeight(130)
        self.l_dec = label("", "warn", True)
        return panel(group("协议", self.c_p), self.st, button("添加解码", self._add, "plus", "primary"), self.l_dec, self.t_dec,
                     row(button("移除所选", self._remove, "trash"), button("全部清除", self._clear_dec), None), width=290)

    def _trig_panel(self) -> QWidget:
        self.t_trig = table(["通道", "条件"])
        self.t_trig.setMinimumHeight(220)
        self.l_trig = label("", "muted", True)
        self.l_stat = label("选择通道后点击统计。", "muted", True, True)
        self.m_ch = self._ch()
        self.e_vih, self.e_vil = UnitEdit(2.0, "V", -1e3, 1e3), UnitEdit(0.8, "V", -1e3, 1e3)
        return panel(group("数字触发：定位满足全部条件的时刻", self.t_trig, row(button("从头查找", lambda: self._find(True), "search"), button("下一个", lambda: self._find(False)), None), self.l_trig),
                     group("脉冲统计", ("通道", self.m_ch), button("统计", self._stat, "calc"), self.l_stat),
                     group("模拟量判定阈值", ("高电平 ≥", self.e_vih), ("低电平 ≤", self.e_vil), label("用于“由示波器通道转换”。介于两者之间时保持原电平。", "muted", True)),
                     label("Ctrl+左键：设置标记 A　右键：设置标记 B\n标记自动吸附边沿，显示时间差。\n悬停波形显示脉宽、周期与占空比。", "muted", True), width=290)

    def _can_panel(self) -> QWidget:
        self.t_can = table(["时间(s)", "总线", "ID", "类型", "DLC", "数据", "方向"])
        self.t_can.setFont(theme.mono(9))
        self.l_can = label("支持 candump 日志（.log）、Vector ASC（.asc）和含 time,id,dlc,data 列的 CSV。", "muted")
        self.e_can = QLineEdit()
        self.e_can.setPlaceholderText("按 ID 筛选，例如 123")
        self.e_can.textChanged.connect(self._fill_can)
        self.t_ids = table(["ID", "帧数", "平均周期", "最近数据"])
        self.t_ids.setFont(theme.mono(9))
        w = QWidget()
        l = QVBoxLayout(w)
        l.setContentsMargins(6, 6, 6, 6)
        l.addWidget(row(button("打开 CAN 记录…", self.open_can, "open"), self.e_can, self.l_can, stretch=2))
        l.addWidget(row(self.t_can, self.t_ids, stretch=0), 1)
        return w

    # ---- 数据 ----
    def _sync_ch(self) -> None:
        names = self.d.names if self.d else []
        for c in self._chs:
            i = c.currentIndex()
            c.clear()
            if c.es_none:
                c.addItem("未使用", None)
            for k, n in enumerate(names):
                c.addItem(f"{k}  {n}", k)
            c.setCurrentIndex(min(max(i, 0), c.count() - 1))
        self.t_trig.setRowCount(len(names))
        for k, n in enumerate(names):
            put(self.t_trig, k, 0, n)
            self.t_trig.setCellWidget(k, 1, combo([("忽略", ""), ("高电平", "1"), ("低电平", "0"), ("上升沿", "r"), ("下降沿", "f"), ("任意沿", "e")]))

    def set_data(self, d: L.LogicData) -> None:
        self.d = d
        self.decs.clear()
        self.view.set_data(d)
        self._sync_ch()
        self._refresh()
        self._guess()
        self.badge.set(d.simulated, None if d.simulated else "采样文件")
        self.l_info.setText(f"{d.source}　{len(d.lines)} 通道　采样率 {fmt(d.fs, 'Sa/s')}　时长 {fmt(d.n / d.fs, 's')}" + ("　" + "；".join(d.notes) if d.notes else ""))

    def _guess(self) -> None:
        """按通道名预选解码器引脚。"""
        def pick(c, *keys):
            for k, n in enumerate(self.d.names):
                if any(x in n.upper() for x in keys):
                    c.setCurrentIndex(c.findData(k))
                    return
        pick(self.u_ch, "UART", "TX", "RX")
        pick(self.s_clk, "SPI_CLK", "SCK", "SCLK", "CLK")
        pick(self.s_mosi, "MOSI", "SDI")
        pick(self.s_miso, "MISO", "SDO")
        pick(self.s_cs, "CS", "NSS", "SS")
        pick(self.i_scl, "SCL")
        pick(self.i_sda, "SDA")
        pick(self.c_ch, "CAN")
        pick(self.p_ch, "PWM")

    def load_demo(self) -> None:
        self.set_data(L.demo())
        for i in range(self.c_p.count()):
            self.c_p.setCurrentIndex(i)
            self._add()

    def open_file(self) -> None:
        f = ask_open(self, "打开逻辑采样文件", "逻辑采样 (*.csv *.txt *.vcd *.sr *.bin *.raw);;所有文件 (*)")
        if not f:
            return
        fs, n = 0.0, 8
        if f.lower().endswith((".bin", ".raw", ".dat")):
            fs, ok = QInputDialog.getDouble(self, "原始二进制", "采样率（Sa/s）", 1e6, 1, 1e10, 0)
            if not ok:
                return
            n, ok = QInputDialog.getInt(self, "原始二进制", "通道数（每采样 1 位，低位为通道 0）", 8, 1, 32)
            if not ok:
                return
        self.l_info.setText("读取中…")

        def bad(m):
            self.l_info.setText("")
            if "填写采样率" in m and not f.lower().endswith((".bin", ".raw", ".dat")):
                r, ok = QInputDialog.getDouble(self, "采样率", "文件没有时间列，请填写采样率（Sa/s）", 1e6, 1, 1e10, 0)
                if ok:
                    run_async(L.load_logic, f, r, done=self.set_data, fail=lambda s: error(self, "读取失败：" + s))
                return
            error(self, "读取失败：" + m)
        run_async(L.load_logic, f, fs, n, done=self.set_data, fail=bad)

    def from_scope(self) -> None:
        e = engine()
        if len(e.ring) < 2:
            error(self, "示波器中还没有数据。请先在示波器中采集或打开波形文件。")
            return
        if not e.time_ok:
            error(self, "示波器时间轴未标定，请先设置 ADC 采样率。")
            return
        s, d = e.ring.read(0, e.ring.total)
        try:
            lines = [L.from_analog(c.convert(x), self.e_vih.value(), self.e_vil.value()) for c, x in zip(e.channels, d)]
        except ValueError as ex:
            error(self, str(ex))
            return
        self.set_data(L.LogicData([c.name for c in e.channels], lines, e.fs, e.is_sim, "示波器通道转换",
                                  [f"阈值 {self.e_vih.value():g} / {self.e_vil.value():g} V"]))

    def _export(self) -> None:
        if self.d:
            f = ask_save(self, "导出逻辑数据", "逻辑数据.csv", "CSV 变化记录 (*.csv)")
            if f:
                run_async(L.save_csv, f, self.d, done=lambda _: log.info("已导出：%s", f))

    # ---- 解码 ----
    def _add(self) -> None:
        if not self.d:
            self.l_dec.setText("请先打开采样文件")
            return
        d, k = self.d, self.c_p.currentData()
        ln = lambda c: None if c.currentData() is None else d.lines[c.currentData()]  # noqa: E731
        self.l_dec.setText("")
        try:
            if k == "uart":
                t = self.u_baud.currentText()
                b = 0 if t == "自动估计" else float(t)
                if not b:
                    b = L.guess_baud(ln(self.u_ch), d.fs)
                    if not b:
                        raise ValueError("边沿太少，无法估计波特率，请手动选择")
                    self.l_dec.setText(f"估计波特率 {b}")
                a = L.decode_uart(ln(self.u_ch), d.fs, b, self.u_bits.currentData(), self.u_par.currentData(), self.u_stop.currentData(),
                                  self.u_inv.isChecked(), self.u_msb.isChecked())
                new = [dict(ch=self.u_ch.currentData(), name=f"UART {b:g}", anns=a)]
            elif k == "spi":
                r = L.decode_spi(ln(self.s_clk), ln(self.s_mosi), ln(self.s_miso), ln(self.s_cs), self.s_mode.currentData(), self.s_bits.value(),
                                 self.s_lsb.isChecked(), self.s_csh.isChecked())
                if not r:
                    raise ValueError("请至少选择 MOSI 或 MISO")
                new = [dict(ch=(self.s_mosi if n == "MOSI" else self.s_miso).currentData(), name=n, anns=a) for n, a in r.items()]
            elif k == "i2c":
                new = [dict(ch=self.i_sda.currentData(), name="I²C", anns=L.decode_i2c(ln(self.i_scl), ln(self.i_sda)))]
            elif k == "can":
                new = [dict(ch=self.c_ch.currentData(), name="CAN", anns=L.decode_can(ln(self.c_ch), d.fs, self.c_rate.value(), self.c_sp.value() / 100))]
            else:
                x = ln(self.p_ch)
                if L.pwm_stats(x, d.fs) is None:
                    raise ValueError("该通道不足 2 个完整周期")
                r, f = x.rising(), x.falling()
                a = []
                for i in range(min(r.size - 1, 50000)):
                    p = r[i + 1] - r[i]
                    h = f[f.searchsorted(r[i])] - r[i]
                    a.append(L.Ann(int(r[i]), int(r[i + 1]), f"{fmt(d.fs / p, 'Hz')} {h / p * 100:.1f}%", "info"))
                new = [dict(ch=self.p_ch.currentData(), name="PWM", anns=a)]
        except (ValueError, TypeError, AttributeError, IndexError) as e:
            self.l_dec.setText(str(e) if isinstance(e, ValueError) else "请检查通道选择")
            return
        if not any(x["anns"] for x in new):
            self.l_dec.setText("没有解码到数据，请检查通道与参数")
            return
        self.decs += new
        self._refresh()

    def _remove(self) -> None:
        r = self.t_dec.currentRow()
        if 0 <= r < len(self.decs):
            self.decs.pop(r)
            self._refresh()

    def _clear_dec(self) -> None:
        self.decs.clear()
        self._refresh()

    def _refresh(self) -> None:
        self.view.set_anns([(x["ch"], x["name"], x["anns"]) for x in self.decs])
        self.t_dec.setRowCount(len(self.decs))
        for i, x in enumerate(self.decs):
            bad = sum(a.kind == "err" for a in x["anns"])
            put(self.t_dec, i, 0, f"{x['name']} · {self.d.names[x['ch']]} · {len(x['anns'])} 项" + (f"，{bad} 个错误" if bad else ""))
        self._fill()

    def _fill(self) -> None:
        q = self.e_find.text().strip().lower()
        it = sorted(((x["name"], a) for x in self.decs if x["name"] != "PWM" for a in x["anns"]), key=lambda z: z[1].a)
        if q:
            it = [z for z in it if q in z[1].text.lower() or q in z[0].lower()]
        self._items = it[:5000]
        cn = {"data": "数据", "addr": "地址/ID", "start": "起始", "stop": "停止", "ack": "应答/校验", "nack": "无应答", "err": "错误", "info": "信息"}
        t = self.t
        t.setUpdatesEnabled(False)
        t.setRowCount(len(self._items))
        for r, (n, a) in enumerate(self._items):
            for c, v in enumerate((fmt(a.a / self.d.fs, "s", 6), n, cn[a.kind], a.text, "" if a.value is None else a.value)):
                put(t, r, c, v, color=theme.cur().err if a.kind == "err" else theme.cur().text)
        t.setUpdatesEnabled(True)
        self.l_cnt.setText(f"{len(it)} 项" + ("（只列出前 5000 项）" if len(it) > 5000 else ""))

    def _export_dec(self) -> None:
        if not self._items:
            return
        f = ask_save(self, "导出解码结果", "解码结果.csv", "CSV 文件 (*.csv)")
        if f:
            with open(f, "w", newline="", encoding="utf-8-sig") as fh:
                w = csv.writer(fh)
                w.writerow(["起始(s)", "结束(s)", "协议", "类型", "内容", "数值", "模拟数据" if self.d.simulated else ""])
                for n, a in self._items:
                    w.writerow([a.a / self.d.fs, a.b / self.d.fs, n, a.kind, a.text, a.value])

    # ---- 触发与测量 ----
    def _find(self, first: bool) -> None:
        if not self.d:
            return
        cond = {r: self.t_trig.cellWidget(r, 1).currentData() for r in range(self.t_trig.rowCount())}
        cond = {k: v for k, v in cond.items() if v}
        cur = self.view.mark["T"]
        t = L.find_pattern(self.d, cond, 0 if first or cur is None else int(cur) + 1)
        if not cond:
            self.l_trig.setText("请至少设置一个条件")
        elif t is None:
            self.l_trig.setText("没有更多匹配")
        else:
            self.view.set_mark("T", float(t))
            self.view.goto(t)
            self.l_trig.setText(f"触发时刻 {fmt(t / self.d.fs, 's', 6)}")

    def _stat(self) -> None:
        if not self.d or self.m_ch.currentData() is None:
            return
        ln = self.d.lines[self.m_ch.currentData()]
        s = L.pwm_stats(ln, self.d.fs)
        txt = f"上升沿 {ln.rising().size} 个，下降沿 {ln.falling().size} 个\n"
        if s is None:
            txt += "不足 2 个完整周期，频率与占空比不可用"
        else:
            txt += (f"频率 {fmt(s['频率'], 'Hz', 5)}（{fmt(s['频率最小'], 'Hz')} – {fmt(s['频率最大'], 'Hz')}）\n周期 {fmt(s['周期'], 's', 5)}\n"
                    f"占空比 {s['占空比']:.2f} %（{s['占空比最小']:.2f} – {s['占空比最大']:.2f} %）\n平均高电平 {fmt(s['高电平'], 's')}\n单周期占空比分辨率 {s['分辨率']:.3g} %")
        self.l_stat.setText(txt)

    def _marks(self) -> None:
        m, fs = self.view.mark, self.d.fs if self.d else 1
        s = "　".join(f"{k} {fmt(m[k] / fs, 's', 6)}" for k in "AB" if m[k] is not None)
        if m["A"] is not None and m["B"] is not None and m["A"] != m["B"]:
            d = abs(m["B"] - m["A"]) / fs
            s += f"　ΔT {fmt(d, 's', 6)}　1/ΔT {fmt(1 / d, 'Hz')}"
        self.l_mark.setText(s)

    # ---- CAN 文件 ----
    def open_can(self, f: str = "") -> None:
        f = f or ask_open(self, "打开 CAN 记录", "CAN 记录 (*.log *.asc *.csv *.txt);;所有文件 (*)")
        if f:
            run_async(L.load_can, f, done=lambda r: self._can(r, f), fail=lambda m: error(self, "读取失败：" + m))

    def _can(self, frames, f) -> None:
        import os
        self.frames = frames
        self.l_can.setText(f"{os.path.basename(f)}　{len(frames)} 帧")
        self._fill_can()
        ids: dict[int, list] = {}
        for x in frames:
            ids.setdefault(x.id, []).append(x)
        self.t_ids.setRowCount(len(ids))
        for r, (i, xs) in enumerate(sorted(ids.items())):
            per = (xs[-1].t - xs[0].t) / (len(xs) - 1) if len(xs) > 1 else None
            for c, v in enumerate((f"0x{i:X}", len(xs), fmt(per, "s") if per else "—", xs[-1].data.hex(" ").upper())):
                put(self.t_ids, r, c, v)

    def _fill_can(self) -> None:
        q = self.e_can.text().strip().upper().removeprefix("0X")
        fr = [x for x in self.frames if not q or f"{x.id:X}".startswith(q)][:5000]
        self.t_can.setRowCount(len(fr))
        for r, x in enumerate(fr):
            for c, v in enumerate((f"{x.t:.6f}", x.bus, f"0x{x.id:X}", ("扩展" if x.ext else "标准") + ("远程" if x.rtr else "数据"), x.dlc,
                                   x.data.hex(" ").upper(), x.direction)):
                put(self.t_can, r, c, v)
