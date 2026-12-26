"""虚拟示波器页面。"""
from __future__ import annotations

import time
from pathlib import Path

import numpy as np
from PySide6.QtCore import QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QFrame, QGridLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QMenu, QSlider, QStackedWidget, QToolButton, QVBoxLayout, QWidget)

from ..core import logbus
from ..core.units import fmt
from ..core.workers import LatestOnly, run_async
from ..dsp.measure import NAMES, measure, phase
from ..dsp.siggen import SHAPES, Signal
from ..io import datafile
from ..scope.engine import MAX_CH, engine
from ..scope.sources import ConnSource, FileSource, SimSource, StaticSource
from ..ui import theme
from ..ui.scopeview import TDIVS, VDIVS, MemoryBar, RefTrace, ScopeView
from ..ui.widgets import (ColorButton, ConnCombo, ModulePage, UnitEdit, ask_open, ask_save, button, check, combo, error, group,
                          label, panel, put, row, set_combo, set_role, spin, table, tool)

log = logbus.get("scope")
MEAS = ["freq", "period", "vpp", "max", "min", "mean", "rms", "acrms", "duty", "rise", "fall", "phase"]
UNIT = {"freq": "Hz", "period": "s", "rise": "s", "fall": "s", "duty": "%", "phase": "°"}
DEFAULT_SIM = [Signal("sine", 1000, 1.5, 0), Signal("square", 500, 1.65, 1.65, duty=30),
               Signal("sine", 1000, 1.0, 0, phase=-60, noise=0.02), Signal("triangle", 250, 1.2)]


def compute_measures(gen: int, raw: np.ndarray, conv: list, fs: float, time_ok: bool, ref: int):
    """后台线程：对屏幕内数据做全部测量。conv 为通道配置快照。"""
    ms, xs = [], []
    for i, c in enumerate(conv):
        if c is None:
            ms.append(None)
            xs.append(None)
            continue
        x = c.convert(raw[i])
        if c.ac:
            x = x - np.nanmean(x)
        ms.append(measure(x, fs, time_ok))
        xs.append(x)
    if ref < len(ms) and ms[ref] is not None:
        for i, m in enumerate(ms):
            if m is None:
                continue
            if i == ref:
                m.no("phase", "参考通道")
            else:
                v, why = phase(xs[ref], xs[i], fs, ms[ref], m)
                if v is None:
                    m.no("phase", why)
                else:
                    m.values["phase"] = v
                    m.why.pop("phase", None)
    return gen, ms


class ScopePage(ModulePage):
    def __init__(self) -> None:
        super().__init__()
        self.eng = engine()
        self.view = ScopeView(self.eng)
        self.mem = MemoryBar(self.view)
        self.hist_frame = None
        self._sim = [Signal.from_dict(s.to_dict()) for s in DEFAULT_SIM]
        self._wf: datafile.Waveform | None = None
        self._loading = False
        self._visible = False
        self._gen = 0
        self._last_meas = 0.0
        self._last_frame_id = None
        self._meas = LatestOnly(compute_measures, self._show_meas, lambda m: log.error("测量失败：%s", m))
        self._full: QWidget | None = None

        self._build_top()
        self.holder = QWidget()
        hl = QVBoxLayout(self.holder)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.setSpacing(0)
        hl.addWidget(self.view, 1)
        hl.addWidget(self.mem)
        c = QWidget()
        l = QVBoxLayout(c)
        l.setContentsMargins(6, 6, 6, 4)
        l.setSpacing(5)
        l.addWidget(self.top)
        l.addWidget(self.holder, 1)
        l.addWidget(self._build_info())
        self.center_layout = l
        self.setCentralWidget(c)

        d1 = self.add_dock("信号源", self._build_source(), name="src")
        d2 = self.add_dock("通道", self._build_channel(), name="chan")
        d3 = self.add_dock("触发与显示", self._build_trigger(), name="trig")
        self.tabifyDockWidget(d1, d2)
        self.tabifyDockWidget(d2, d3)
        d1.raise_()
        self.setTabPosition(Qt.DockWidgetArea.RightDockWidgetArea, self.tabPosition(Qt.DockWidgetArea.RightDockWidgetArea).North)
        dm = self.add_dock("自动测量", self._build_meas(), Qt.DockWidgetArea.BottomDockWidgetArea, "meas")
        dh = self.add_dock("历史波形", self._build_history(), Qt.DockWidgetArea.BottomDockWidgetArea, "hist")
        self.tabifyDockWidget(dm, dh)
        dm.raise_()
        self.resizeDocks([dm], [196], Qt.Orientation.Vertical)
        self.resizeDocks([d1], [312], Qt.Orientation.Horizontal)

        v = self.view
        v.timeChanged.connect(self._time_changed)
        v.channelChanged.connect(lambda i: self._load_channel())
        v.triggerChanged.connect(self._load_trigger)
        v.selected.connect(self.select_channel)
        v.menuRequested.connect(self._menu)
        self.mem.moved.connect(self._mem_moved)
        self.eng.configured.connect(self._configured)
        self.eng.stateChanged.connect(self._state)
        for k, f in {"Space": self.toggle_run, "S": self.single, "A": self.autoset, "C": self._cycle_cursor,
                     "+": lambda: v.zoom_time(-1), "-": lambda: v.zoom_time(1), "Ctrl+E": self.export_data,
                     "Escape": self._leave_full}.items():
            self.shortcut(k, f)

        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self._tick)
        self.info_timer = QTimer(self)
        self.info_timer.timeout.connect(self._info)
        self.info_timer.start(500)
        if self.eng.source is None:
            self.apply_source(start=False)
        else:
            self._configured()
        self._load_trigger()
        self._state(self.eng.state)

    # ---- 顶部工具条 ----
    def _build_top(self) -> None:
        self.b_run = button("运行", self.toggle_run, "play", "primary", "运行 / 停止（空格）")
        self.b_single = button("单次", self.single, "single", tip="等待一次触发后停止（S）")
        self.b_auto = button("自动设置", self.autoset, "auto", tip="根据信号自动选择时基、档位和触发电平（A）")
        self.c_tdiv = combo([(fmt(t, "s", 3) + "/格", t) for t in TDIVS], self._pick_tdiv, 1e-3)
        self.c_cursor = combo([("游标 关", "off"), ("时间游标", "time"), ("电压游标", "volt"), ("时间+电压", "both")], self._pick_cursor, "off")
        self.badge = QLabel()
        self.top = row(self.b_run, self.b_single, self.b_auto, label("时基", "muted"), self.c_tdiv,
                       tool("zoomin", "放大时间轴（+）", lambda: self.view.zoom_time(-1)),
                       tool("zoomout", "缩小时间轴（-）", lambda: self.view.zoom_time(1)),
                       self.c_cursor, None, self.badge,
                       tool("ref", "把当前通道存为参考波形，用于叠加对比", self.save_ref),
                       tool("camera", "保存波形截图（PNG/SVG）", self.export_image),
                       tool("export", "导出波形数据（Ctrl+E）", self.export_data),
                       tool("full", "全屏显示波形（F11，Esc 退出）", self.toggle_full))

    def _build_info(self) -> QWidget:
        self.i_fs, self.i_rate, self.i_link, self.i_fps, self.i_mem = (label(role="muted") for _ in range(5))
        self.i_fs.setToolTip("ADC 采样率：信号在采集端被采样的速率，决定可观测的最高频率（奈奎斯特频率 = 采样率/2）")
        self.i_rate.setToolTip("实际到达：每秒真正收到的采样点数。明显低于 ADC 采样率说明链路丢数或设置有误")
        self.i_link.setToolTip("链路速率：串口/网络的字节速率与上限，和采样率是两回事")
        self.i_fps.setToolTip("界面刷新率：屏幕每秒重绘次数，只影响观感，不影响采集")
        self.i_warn = label(role="warn")
        return row(self.i_fs, self.i_rate, self.i_link, self.i_fps, self.i_mem, self.i_warn, None, margins=(4, 0, 4, 0), spacing=16)

    # ---- 信号源面板 ----
    def _build_source(self) -> QWidget:
        self.c_src = combo([("模拟信号（软件生成）", "sim"), ("设备：串口 / 网络 / 虚拟", "conn"), ("波形文件", "file")], self._src_kind)
        self.stack = QStackedWidget()
        # 模拟
        self.sp_nch = spin(1, MAX_CH, 4, self._sim_count, " 通道")
        self.e_fs = UnitEdit(100e3, "Sa/s", 1, 5e6)
        self.c_simch = combo([], self._load_sim)
        self.c_shape = combo([(v, k) for k, v in SHAPES.items() if k != "multi"], self._sim_edit)
        self.s_freq, self.s_amp = UnitEdit(1000, "Hz", 0, 1e7, self._sim_edit), UnitEdit(1, "V", -1e3, 1e3, self._sim_edit)
        self.s_off, self.s_phase = UnitEdit(0, "V", -1e3, 1e3, self._sim_edit), UnitEdit(0, "°", -360, 360, self._sim_edit)
        self.s_duty, self.s_noise = UnitEdit(50, "%", 0, 100, self._sim_edit), UnitEdit(0, "V", 0, 1e3, self._sim_edit)
        self.s_expr = QLineEdit("sin(2*pi*f*t)*exp(-20*mod(t,0.2))")
        self.s_expr.editingFinished.connect(self._sim_edit)
        self.l_alias = label(role="warn", wrap=True)
        sim = panel(group("采集设置", ("通道数", self.sp_nch), ("采样率", self.e_fs)),
                    group("通道信号", ("通道", self.c_simch), ("波形", self.c_shape), ("频率", self.s_freq), ("幅值", self.s_amp),
                          ("偏置", self.s_off), ("相位", self.s_phase), ("占空比", self.s_duty), ("噪声 σ", self.s_noise),
                          ("表达式", self.s_expr)), self.l_alias, width=280)
        # 设备
        self.c_conn = ConnCombo()
        self.c_conn.picked.connect(lambda _: self._fill_vars(True))
        self.lst = QListWidget()
        self.lst.setMinimumHeight(150)
        self.e_cfs = UnitEdit(1000, "Sa/s", 1e-3, 1e8)
        self.k_unknown = QCheckBox("采样率未知，按到达速率估计")
        self.k_unknown.setToolTip("勾选后横轴仅供参考，频率、周期等时间类测量会显示为不可用")
        self.k_unknown.toggled.connect(lambda v: self.e_cfs.setDisabled(v))
        self.l_conn = label("采样率应填写下位机定时器/ADC 的实际采样率，而不是波特率。", "muted", True)
        conn = panel(group("设备", self.c_conn, row(button("刷新变量", self._fill_vars, "refresh"), None)),
                     group("作为通道的变量（最多 16 个）", self.lst),
                     group("时间轴", ("ADC 采样率", self.e_cfs), self.k_unknown), self.l_conn, width=280)
        # 文件
        self.l_file = label("支持 CSV、TXT、XLSX、WAV、NPY、NPZ、MAT", "muted", True)
        self.e_ffs = UnitEdit(1000, "Sa/s", 1e-6, 1e10)
        self.k_ffs = QCheckBox("手动指定采样率")
        self.e_ffs.setEnabled(False)
        self.k_ffs.toggled.connect(self.e_ffs.setEnabled)
        self.c_fmode = combo([("整段载入，直接浏览", "static"), ("按原速回放（循环）", "loop"), ("按原速回放一次", "once")])
        file = panel(group("文件", button("选择文件…", self._pick_file, "open"), self.l_file),
                     group("读取方式", self.k_ffs, ("采样率", self.e_ffs), ("方式", self.c_fmode)), width=280)
        for w in (sim, conn, file):
            w.setStyleSheet("QScrollArea#panel{border:0}")
            self.stack.addWidget(w)
        self.c_depth = combo([("10 万点", 100_000), ("100 万点", 1_000_000), ("200 万点", 2_000_000), ("500 万点", 5_000_000)], None, 1_000_000)
        self.c_depth.setToolTip("每通道环形缓冲深度，内存占用 = 通道数 × 深度 × 4 字节")
        w = QWidget()
        w.setObjectName("panelBody")
        l = QVBoxLayout(w)
        l.setContentsMargins(0, 8, 0, 8)
        l.addWidget(row(self.c_src, margins=(10, 0, 10, 0), stretch=0))
        l.addWidget(self.stack, 1)
        l.addWidget(row(label("存储深度"), self.c_depth, margins=(10, 0, 10, 0), stretch=1))
        l.addWidget(row(button("应用并开始", lambda: self.apply_source(True), "play", "primary"), margins=(10, 0, 10, 0), stretch=0))
        self._sim_count()
        return w

    def _src_kind(self) -> None:
        self.stack.setCurrentIndex({"sim": 0, "conn": 1, "file": 2}[self.c_src.currentData()])
        if self.c_src.currentData() == "conn":
            self._fill_vars()

    def _sim_count(self) -> None:
        n = self.sp_nch.value()
        while len(self._sim) < n:
            k = len(self._sim)
            self._sim.append(Signal("sine", 200 * (k + 1), 1.0, 0, phase=30 * k))
        i = max(0, self.c_simch.currentIndex())
        self._loading = True
        self.c_simch.clear()
        for k in range(n):
            self.c_simch.addItem(f"CH{k + 1}", k)
        self._loading = False
        self.c_simch.setCurrentIndex(min(i, n - 1))
        self._load_sim()

    def _load_sim(self) -> None:
        if self._loading or self.c_simch.currentIndex() < 0:
            return
        s = self._sim[self.c_simch.currentIndex()]
        self._loading = True
        set_combo(self.c_shape, s.shape)
        for e, v in ((self.s_freq, s.freq), (self.s_amp, s.amp), (self.s_off, s.offset), (self.s_phase, s.phase),
                     (self.s_duty, s.duty), (self.s_noise, s.noise)):
            e.set_value(v)
        self.s_expr.setText(s.expr)
        self._loading = False
        self._sim_enable()

    def _sim_enable(self) -> None:
        k = self.c_shape.currentData()
        self.s_duty.setEnabled(k in ("square", "pwm", "triangle"))
        self.s_expr.setEnabled(k == "expr")
        self.s_freq.setEnabled(k not in ("noise", "dc"))
        self._alias_note()

    def _alias_note(self) -> None:
        fs, bad = self.e_fs.value(), []
        for i, s in enumerate(self._sim[:self.sp_nch.value()]):
            f = s.max_freq()
            if f > fs / 2:
                bad.append(f"CH{i + 1} 频率高于奈奎斯特频率 {fmt(fs / 2, 'Hz')}，屏幕上看到的是混叠假象")
            elif s.shape in ("square", "pwm", "triangle", "saw", "pulse") and f > fs / 20:
                bad.append(f"CH{i + 1} 每周期不足 20 点，波形细节失真")
        self.l_alias.setText("\n".join(bad))

    def _sim_edit(self) -> None:
        if self._loading or self.c_simch.currentIndex() < 0:
            return
        s = self._sim[self.c_simch.currentIndex()]
        s.shape, s.freq, s.amp, s.offset = self.c_shape.currentData(), self.s_freq.value(), self.s_amp.value(), self.s_off.value()
        s.phase, s.duty, s.noise, s.expr = self.s_phase.value(), self.s_duty.value(), self.s_noise.value(), self.s_expr.text()
        self._sim_enable()
        if isinstance(self.eng.source, SimSource):       # 运行中修改立即生效
            self.eng.source.signals = [Signal.from_dict(x.to_dict()) for x in self._sim[:len(self.eng.channels)]]

    def _fill_vars(self, reset: bool = False) -> None:
        c = self.c_conn.conn()
        keep = None if reset else {self.lst.item(i).text(): self.lst.item(i).checkState() for i in range(self.lst.count())}
        names = list(c.variables) if c else []
        if c and not names:
            names = [f.name for f in c.parser_cfg.fields] if c.parser_cfg.kind in ("framed", "fixed", "delim") else list(c.parser_cfg.names)
        self.lst.clear()
        for i, n in enumerate(names):
            it = QListWidgetItem(n)
            it.setCheckState((keep or {}).get(n, Qt.CheckState.Checked if i < 8 else Qt.CheckState.Unchecked))
            self.lst.addItem(it)
        if c is None:
            self.l_conn.setText("先在“串口调试助手”或“网络调试”中建立连接，或在上面的下拉框启动虚拟设备。")
        elif not names:
            self.l_conn.setText("尚未解析到变量。请确认设备在发送数据，并在串口助手的“数据解析”中设置正确的格式。")
            QTimer.singleShot(800, lambda: self.lst.count() == 0 and self.c_conn.conn() is c and c.variables and self._fill_vars())
        else:
            self.l_conn.setText("采样率应填写下位机定时器/ADC 的实际采样率，而不是波特率。")
        if c and c.is_sim and c.transport.dev is not None and c.transport.dev.rate:
            self.e_cfs.set_value(c.transport.dev.rate)

    def _pick_file(self) -> None:
        f = ask_open(self, "打开波形文件", "波形文件 (*.csv *.txt *.xlsx *.wav *.npy *.npz *.mat);;所有文件 (*)")
        if f:
            self.load_file(f)

    def load_file(self, f: str) -> None:
        self.l_file.setText("读取中…")
        run_async(datafile.load_waveform, f, self.e_ffs.value() if self.k_ffs.isChecked() else None,
                  done=self._file_ready, fail=lambda m: self.l_file.setText("读取失败：" + m))

    def _file_ready(self, wf: datafile.Waveform) -> None:
        self._wf = wf
        n = wf.data.shape[1]
        self.l_file.setText(f"{wf.source}\n{len(wf.names)} 通道 × {n} 点，采样率 {fmt(wf.fs, 'Sa/s')}" + ("（模拟数据）" if wf.simulated else "")
                            + "".join("\n· " + s for s in wf.notes))
        if not self.k_ffs.isChecked():
            self.e_ffs.set_value(wf.fs)

    def apply_source(self, start: bool = True) -> None:
        k, eng = self.c_src.currentData(), self.eng
        self.leave_history()
        depth = self.c_depth.currentData()
        try:
            if k == "sim":
                n = self.sp_nch.value()
                eng.stop()
                eng.set_source(None)
                eng.configure([f"CH{i + 1}" for i in range(n)], self.e_fs.value(), depth, True, True, "软件模拟信号", theme.ch_colors())
                eng.set_source(SimSource(eng, [Signal.from_dict(s.to_dict()) for s in self._sim[:n]], self.e_fs.value()))
            elif k == "conn":
                c = self.c_conn.conn()
                names = [self.lst.item(i).text() for i in range(self.lst.count()) if self.lst.item(i).checkState() == Qt.CheckState.Checked][:MAX_CH]
                if c is None or not names:
                    error(self, "请先选择设备并勾选至少一个变量。")
                    return
                unk = self.k_unknown.isChecked()
                fs = (c.row_rate or 1.0) if unk else self.e_cfs.value()
                eng.stop()
                eng.set_source(None)
                eng.configure(names, fs, depth, c.is_sim, not unk, c.name, theme.ch_colors())
                eng.set_source(ConnSource(eng, c, names))
            else:
                if self._wf is None:
                    error(self, "请先选择波形文件。")
                    return
                wf = self._wf
                if self.k_ffs.isChecked():
                    wf.fs, wf.time_ok = self.e_ffs.value(), True
                n = min(MAX_CH, len(wf.names))
                static = self.c_fmode.currentData() == "static"
                L = wf.data.shape[1]
                if static and L * n * 4 > 1 << 30:
                    error(self, "文件过大（超过 1 GB），请使用回放方式。")
                    return
                eng.stop()
                eng.set_source(None)
                eng.configure(wf.names[:n], wf.fs, max(L, 1000) if static else depth, wf.simulated, wf.time_ok, "文件 " + wf.source,
                              theme.ch_colors(), [wf.unit] * n)
                sub = datafile.Waveform(wf.names[:n], wf.data[:n], wf.fs)
                eng.set_source(StaticSource() if static else FileSource(eng, sub, self.c_fmode.currentData() == "loop"))
                if static:
                    self._show_static(wf.data[:n])
                    return
        except ValueError as e:
            error(self, str(e))
            return
        if start:
            self.start()

    def _show_static(self, d: np.ndarray) -> None:
        from ..scope.engine import Frame
        from ..ui.scopeview import step125
        self.eng.ring.append(d)
        T = d.shape[1] / self.eng.fs
        r = self.eng.auto_setup()
        self.eng.frame = Frame(0, d[:, :2].astype(np.float32), 0.0, self.eng.fs, False, time.time())
        self.view.tdiv = r[0] if r else step125(TDIVS, T / 10 * 0.9999, 1)
        self.view.delay = 5 * self.view.tdiv
        self._time_changed()
        self._load_channel()
        self._load_trigger()

    # ---- 通道面板 ----
    def _build_channel(self) -> QWidget:
        self.ch_box = QFrame()
        self.ch_grid = QGridLayout(self.ch_box)
        self.ch_grid.setContentsMargins(0, 0, 0, 0)
        self.ch_grid.setSpacing(4)
        self.ch_group = QButtonGroup(self)
        self.e_name = QLineEdit()
        self.e_name.setMaxLength(16)
        self.b_color = ColorButton("#ffffff")
        self.k_vis = QCheckBox("显示")
        self.c_vdiv = combo([(fmt(v, "", 3), v) for v in VDIVS])
        self.e_pos = UnitEdit(0, "格", -100, 100)
        self.k_ac, self.k_inv = QCheckBox("交流耦合"), QCheckBox("反相")
        self.k_ac.setToolTip("软件减去屏幕内平均值，仅影响显示与测量，不改变硬件输入")
        self.e_scale, self.e_bias, self.e_unit = UnitEdit(1, "", -1e12, 1e12), UnitEdit(0, "", -1e12, 1e12), QLineEdit("V")
        self.e_name.editingFinished.connect(self._chan_edit)
        self.e_unit.editingFinished.connect(self._chan_edit)
        self.b_color.picked.connect(lambda _: self._chan_edit())
        for k in (self.k_vis, self.k_ac, self.k_inv):
            k.toggled.connect(lambda _: self._chan_edit())
        self.c_vdiv.currentIndexChanged.connect(lambda _: self._chan_edit())
        for e in (self.e_pos, self.e_scale, self.e_bias):
            e.changed.connect(lambda _: self._chan_edit())
        adc = button("按 ADC 换算…", self._adc_scale, tip="由 ADC 位数、参考电压和探头分压比自动计算比例")
        self.refs_list = QListWidget()
        self.refs_list.setMaximumHeight(110)
        self.refs_list.itemChanged.connect(self._ref_toggled)
        return panel(self.ch_box,
                     group("当前通道", ("名称", row(self.e_name, self.b_color, stretch=0)), row(self.k_vis, self.k_ac, self.k_inv, None),
                           ("每格", self.c_vdiv), ("垂直位置", self.e_pos)),
                     group("换算：实际值 = 原始值 × 比例 + 偏移", ("比例", self.e_scale), ("偏移", self.e_bias), ("单位", self.e_unit), adc),
                     group("参考波形（叠加对比）", self.refs_list,
                           row(button("存为参考", self.save_ref, "ref"), button("清除", self._clear_refs, "trash"), None)), width=290)

    def _rebuild_channels(self) -> None:
        while self.ch_grid.count():
            w = self.ch_grid.takeAt(0).widget()
            self.ch_group.removeButton(w)
            w.deleteLater()
        for i, c in enumerate(self.eng.channels):
            b = QToolButton()
            b.setText(c.name)
            b.setCheckable(True)
            b.setSizePolicy(b.sizePolicy().Policy.Expanding, b.sizePolicy().Policy.Fixed)
            b.setToolTip("单击选中；双击垂直标记归零")
            b.clicked.connect(lambda _=False, k=i: self.select_channel(k))
            self.ch_group.addButton(b, i)
            self.ch_grid.addWidget(b, i // 4, i % 4)
        self._style_ch()

    def _style_ch(self) -> None:
        p = theme.cur()
        for i, c in enumerate(self.eng.channels):
            b = self.ch_group.button(i)
            if b:
                b.setText(c.name if len(c.name) < 9 else c.name[:8] + "…")
                b.setStyleSheet(f"QToolButton{{color:{c.color if c.visible else p.muted};border:1px solid {p.border};padding:4px 2px;}}"
                                f"QToolButton:checked{{border:1px solid {c.color};background:{p.raised};}}")

    def select_channel(self, i: int) -> None:
        self.view.sel = min(i, len(self.eng.channels) - 1)
        self._load_channel()
        self.view.redraw()

    def _load_channel(self) -> None:
        i = self.view.sel = min(self.view.sel, len(self.eng.channels) - 1)
        c = self.eng.channels[i]
        self._loading = True
        b = self.ch_group.button(i)
        if b:
            b.setChecked(True)
        self.e_name.setText(c.name)
        self.b_color.set_color(c.color)
        self.k_vis.setChecked(c.visible)
        self.k_ac.setChecked(c.ac)
        self.k_inv.setChecked(c.invert)
        k = min(range(len(VDIVS)), key=lambda j: abs(np.log(VDIVS[j] / c.vdiv)))
        self.c_vdiv.setCurrentIndex(k)
        self.e_pos.set_value(round(c.pos, 3))
        self.e_scale.set_value(c.scale)
        self.e_bias.set_value(c.bias)
        self.e_unit.setText(c.unit)
        self._loading = False
        self._style_ch()

    def _chan_edit(self) -> None:
        if self._loading:
            return
        c = self.eng.channels[self.view.sel]
        c.name, c.color, c.visible, c.ac, c.invert = self.e_name.text() or c.name, self.b_color.color, self.k_vis.isChecked(), self.k_ac.isChecked(), self.k_inv.isChecked()
        c.vdiv, c.pos, c.unit = self.c_vdiv.currentData(), self.e_pos.value(), self.e_unit.text().strip()
        if self.e_scale.value() == 0:
            self.e_scale.set_value(1)
        c.scale, c.bias = self.e_scale.value(), self.e_bias.value()
        self._style_ch()
        self._fill_trig_src()
        self.view.redraw()
        self._last_meas = 0

    def _adc_scale(self) -> None:
        from PySide6.QtWidgets import QDialog, QDialogButtonBox, QFormLayout
        d = QDialog(self)
        d.setWindowTitle("ADC 码值 → 电压")
        f = QFormLayout(d)
        bits, vref, ratio = spin(1, 32, 12, suffix=" 位"), UnitEdit(3.3, "V", 1e-6, 1e4), UnitEdit(1, "", 1e-6, 1e6)
        f.addRow("ADC 位数", bits)
        f.addRow("参考电压", vref)
        f.addRow("前端衰减倍数", ratio)
        f.addRow(label("比例 = 参考电压 × 衰减倍数 / 2^位数", "muted"))
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(d.accept)
        bb.rejected.connect(d.reject)
        f.addRow(bb)
        if d.exec():
            self.e_scale.set_value(vref.value() * ratio.value() / 2 ** bits.value())
            self.e_unit.setText("V")
            self._chan_edit()

    # ---- 触发面板 ----
    def _build_trigger(self) -> QWidget:
        self.c_mode = combo([("自动", "auto"), ("正常", "normal"), ("滚动", "roll")], self._trig_edit)
        self.c_mode.setToolTip("自动：无触发时自由刷新；正常：只在触发时更新；滚动：数据从右向左连续移动")
        self.c_tsrc = combo([], self._trig_edit)
        self.c_slope = combo([("上升沿 ↑", "rise"), ("下降沿 ↓", "fall"), ("双边沿", "both")], self._trig_edit)
        self.e_level = UnitEdit(0, "V", slot=self._trig_edit)
        self.e_hyst = UnitEdit(0, "V", 0, slot=self._trig_edit)
        self.e_hyst.setToolTip("迟滞越大抗噪越强；0 表示自动（0.3 格）")
        self.e_hold = UnitEdit(0, "s", 0, 100, slot=self._trig_edit)
        self.s_pre = QSlider(Qt.Orientation.Horizontal)
        self.s_pre.setRange(0, 100)
        self.s_pre.setValue(50)
        self.s_pre.valueChanged.connect(self._pre_edit)
        self.l_pre = label("50 %")
        self.k_roll = check("慢时基自动转滚动显示", lambda v: setattr(self.eng, "auto_roll", v), True, "时基 ≥100 ms/格 且为自动模式时")
        self.s_grid = QSlider(Qt.Orientation.Horizontal)
        self.s_grid.setRange(0, 100)
        self.s_grid.setValue(self.view.grid_level)
        self.s_grid.valueChanged.connect(self._disp_edit)
        self.c_grid = combo([("实线", "line"), ("点线", "dot")], self._disp_edit)
        self.c_interp = combo([("线性", "linear"), ("sin(x)/x", "sinc")], self._disp_edit)
        self.c_interp.setToolTip("采样点稀疏时的插值方式。sin(x)/x 适合带限信号，方波会出现过冲")
        self.c_line = combo([("细", 1), ("标准", 2), ("粗", 4)], self._disp_edit, 2)
        self.k_dots = check("仅显示采样点", lambda v: self._disp_edit())
        self.s_persist = spin(0, 50, 0, self._disp_edit, " 帧")
        self.s_persist.setToolTip("叠加显示最近若干帧历史波形，便于观察抖动")
        self.c_fps = combo([("30 帧/秒", 30), ("60 帧/秒", 60), ("20 帧/秒", 20), ("120 帧/秒", 120)], self._set_fps, 60)
        return panel(group("触发", ("模式", self.c_mode), ("信源", self.c_tsrc), ("边沿", self.c_slope),
                           ("电平", row(self.e_level, tool("auto", "设为信号中点（50 %）", self._level50), stretch=0)),
                           ("迟滞", self.e_hyst), ("释抑", self.e_hold), ("预触发", row(self.s_pre, self.l_pre, stretch=0)), self.k_roll),
                     group("显示", ("网格亮度", self.s_grid), ("网格", self.c_grid), ("插值", self.c_interp), ("线条", self.c_line), self.k_dots,
                           ("余辉叠加", self.s_persist), ("刷新率", self.c_fps)),
                     label("滚轮：时基　Ctrl+滚轮：当前通道档位\nShift+滚轮：左右平移　拖动：平移\nShift+拖动：同时移动通道\n拖动左侧标记：通道位置；右侧 T：触发电平\n双击：回到触发点", "muted"), width=290)

    def _fill_trig_src(self) -> None:
        self._loading, i = True, self.eng.trigger.source
        self.c_tsrc.clear()
        for k, c in enumerate(self.eng.channels):
            self.c_tsrc.addItem(c.name, k)
        self.c_tsrc.setCurrentIndex(i)
        self._loading = False

    def _load_trigger(self) -> None:
        t = self.eng.trigger
        self._fill_trig_src()
        self._loading = True
        set_combo(self.c_mode, t.mode)
        set_combo(self.c_slope, t.slope)
        u = self.eng.channels[t.source].unit
        self.e_level.unit = self.e_hyst.unit = u
        self.e_level.set_value(float(f"{t.level:.4g}"))
        self.e_hyst.set_value(t.hyst)
        self.e_hold.set_value(t.holdoff)
        self._loading = False

    def _trig_edit(self) -> None:
        if self._loading:
            return
        t = self.eng.trigger
        t.mode, t.source, t.slope = self.c_mode.currentData(), max(0, self.c_tsrc.currentIndex()), self.c_slope.currentData()
        t.level, t.hyst, t.holdoff = self.e_level.value(), self.e_hyst.value(), self.e_hold.value()
        self.eng._st = 0
        self.view.redraw()

    def _level50(self) -> None:
        f, t = self.eng.frame, self.eng.trigger
        if f is None or not f.data.shape[1]:
            return
        y = self.eng.channels[t.source].convert(f.data[t.source])
        t.level = float(np.nanmax(y) + np.nanmin(y)) / 2
        self._load_trigger()
        self.view.redraw()

    def _pre_edit(self, v: int) -> None:
        self.l_pre.setText(f"{v} %")
        if not self._loading:
            self.view.delay = (0.5 - v / 100) * 10 * self.view.tdiv
            self._time_changed()

    def _disp_edit(self) -> None:
        v = self.view
        v.grid_level, v.grid_style, v.interp, v.dots = self.s_grid.value(), self.c_grid.currentData(), self.c_interp.currentData(), self.k_dots.isChecked()
        v.line_w = self.c_line.currentData()
        v.invalidate()

    def _set_fps(self) -> None:
        if self.timer.isActive():
            self.timer.start(int(1000 / self.c_fps.currentData()))

    # ---- 测量 ----
    def _build_meas(self) -> QWidget:
        self.t_meas = table(["通道"] + [NAMES[k] for k in MEAS])
        self.t_meas.setMinimumHeight(140)
        self.t_meas.setFont(theme.mono(9))
        self.t_meas.horizontalHeader().setFont(theme.ui_font(9))
        self.c_ref = combo([], lambda: setattr(self, "_last_meas", 0))
        self.c_ref.setToolTip("相位差的参考通道，超前为正")
        self.l_why = label("", "muted", True)
        w = QWidget()
        l = QVBoxLayout(w)
        l.setContentsMargins(6, 6, 6, 6)
        l.addWidget(self.t_meas, 1)
        l.addWidget(row(label("相位参考"), self.c_ref, button("导出测量值…", self._export_meas, "export"), self.l_why, stretch=3))
        self._ms = []
        return w

    def _show_meas(self, r) -> None:
        gen, ms = r
        if gen != self._gen:                          # 换源之前提交的旧结果，丢弃
            return
        self._ms = ms
        chs = self.eng.channels
        t, p = self.t_meas, theme.cur()
        t.setRowCount(len(ms))
        why: dict[str, list[str]] = {}
        for i, m in enumerate(ms):
            if i >= len(chs):
                break
            put(t, i, 0, chs[i].name, color=chs[i].color)
            t.setRowHidden(i, m is None)
            if m is None:
                continue
            for j, k in enumerate(MEAS):
                v = m.values.get(k)
                if v is None:
                    r = m.why.get(k, "")
                    put(t, i, j + 1, "—", True, p.muted, r)
                    if k in ("freq", "rise", "duty") and r:
                        why.setdefault(r, []).append(chs[i].name)
                else:
                    put(t, i, j + 1, fmt(v, UNIT.get(k, chs[i].unit)), True, p.text)
        self.l_why.setText("；".join(f"{'/'.join(sorted(set(n)))}：{r}" for r, n in list(why.items())[:3]))

    def _export_meas(self) -> None:
        if not self._ms:
            return
        f = ask_save(self, "导出测量值", "测量结果.csv", "CSV 文件 (*.csv)")
        if not f:
            return
        import csv
        with open(f, "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.writer(fh)
            w.writerow(["数据来源", self.eng.source_text, "模拟数据" if self.eng.is_sim else "实测数据"])
            w.writerow(["通道"] + [f"{NAMES[k]}({UNIT.get(k, '通道单位')})" for k in MEAS])
            for c, m in zip(self.eng.channels, self._ms):
                if m:
                    w.writerow([c.name] + [m.values.get(k) if m.values.get(k) is not None else "不可用：" + m.why.get(k, "") for k in MEAS])

    # ---- 历史 ----
    def _build_history(self) -> QWidget:
        self.s_hist = QSlider(Qt.Orientation.Horizontal)
        self.s_hist.setEnabled(False)
        self.s_hist.valueChanged.connect(self._hist_pick)
        self.l_hist = label("暂无历史帧。触发成功的每一帧会自动保存（最多 200 帧 / 64 MB）。", "muted")
        self.b_hplay = tool("play", "连续回放", self._hist_play, True)
        self.hist_timer = QTimer(self)
        self.hist_timer.timeout.connect(self._hist_next)
        self.c_hspd = combo([("2 帧/秒", 2), ("5 帧/秒", 5), ("10 帧/秒", 10), ("25 帧/秒", 25)], lambda: self.b_hplay.isChecked() and self._hist_play(True), 10)
        w = QWidget()
        l = QVBoxLayout(w)
        l.setContentsMargins(10, 10, 10, 10)
        l.addWidget(row(tool("chev-right", "上一帧", lambda: self._hist_step(-1)), self.b_hplay, tool("chev-right", "下一帧", lambda: self._hist_step(1)),
                        self.s_hist, self.c_hspd, button("返回实时", self.leave_history), button("清空", self._hist_clear, "trash"), stretch=3))
        w.layout().itemAt(0).widget().layout().itemAt(0).widget().setProperty("ic", "left")
        l.addWidget(self.l_hist)
        l.addStretch(1)
        return w

    def _hist_step(self, d: int) -> None:
        if self.eng.history:
            self._enter_history()
            self.s_hist.setValue(self.s_hist.value() + d)

    def _enter_history(self) -> None:
        if self.hist_frame is None and self.eng.history:
            self.eng.stop()
            n = len(self.eng.history)
            self.s_hist.blockSignals(True)
            self.s_hist.setRange(0, n - 1)
            self.s_hist.setEnabled(True)
            self.s_hist.setValue(n - 1)
            self.s_hist.blockSignals(False)
            self._hist_pick(n - 1)

    def _hist_pick(self, i: int) -> None:
        if not 0 <= i < len(self.eng.history) or self.eng.running:
            return
        f = self.hist_frame = self.eng.history[i]
        ms = int(f.t % 1 * 1000)
        self.l_hist.setText(f"第 {i + 1} / {len(self.eng.history)} 帧　{time.strftime('%H:%M:%S', time.localtime(f.t))}.{ms:03d}　{f.data.shape[1]} 点/通道")
        self._last_meas = 0
        self._refresh_static()

    def _hist_play(self, on: bool) -> None:
        if on and self.eng.history:
            self._enter_history()
            self.hist_timer.start(int(1000 / self.c_hspd.currentData()))
        else:
            self.hist_timer.stop()

    def _hist_next(self) -> None:
        n = self.s_hist.maximum() + 1
        self.s_hist.setValue((self.s_hist.value() + 1) % n)

    def leave_history(self) -> None:
        if hasattr(self, "hist_timer"):
            self.hist_timer.stop()
            self.b_hplay.setChecked(False)
        if self.hist_frame is not None:
            self.hist_frame = None
            self._refresh_static()

    def _hist_clear(self) -> None:
        self.leave_history()
        self.eng.clear_history()
        self.s_hist.setEnabled(False)
        self.l_hist.setText("历史已清空")

    # ---- 运行 ----
    def start(self) -> None:
        self.leave_history()
        if self.eng.source is None:
            self.apply_source(True)
            return
        if isinstance(self.eng.source, StaticSource):
            error(self, "当前为整段载入的文件，无需运行。可直接缩放浏览，或改为“回放”方式。")
            return
        self.eng.run()

    def toggle_run(self) -> None:
        self.eng.stop() if self.eng.running else self.start()

    def single(self) -> None:
        self.leave_history()
        if self.eng.source is None or isinstance(self.eng.source, StaticSource):
            return
        self.eng.run(single=True)

    def autoset(self) -> None:
        r = self.eng.auto_setup()
        if r is None:
            self.view.toast("未检测到周期信号，仅调整了垂直档位" if len(self.eng.ring) else "没有数据")
        else:
            self.view.tdiv, self.view.delay = r[0], 0.0
            self.view.toast("自动设置完成")
        self._time_changed()
        self._load_channel()
        self._load_trigger()
        self.view.redraw()

    def _state(self, s: str) -> None:
        run = s != "stop"
        self.b_run.setText("停止" if run else "运行")
        self.b_run.setProperty("kind", "danger" if run else "primary")
        self.b_run.setProperty("ic", "stop" if run else "play")
        from ..ui.icons import icon
        self.b_run.setIcon(icon("stop" if run else "play", "#ffffff"))
        self.b_run.style().unpolish(self.b_run)
        self.b_run.style().polish(self.b_run)
        if run and self._visible:
            self.timer.start(int(1000 / self.c_fps.currentData()))
        elif not run:
            self.timer.stop()
            f = self.eng.frame
            if f is not None and f.roll:                 # 滚动停止后右边缘对应最新数据
                self.view.delay = -5 * self.view.tdiv
            self._refresh_static()
            QTimer.singleShot(0, self._refresh_static)

    def _configured(self) -> None:
        chs = self.eng.channels
        self.view.sel = min(self.view.sel, len(chs) - 1)
        self.view.set_frame(None)
        self._gen += 1
        self._ms = []
        self._rebuild_channels()
        self._load_channel()
        self._load_trigger()
        self.c_ref.blockSignals(True)
        self.c_ref.clear()
        for i, c in enumerate(chs):
            self.c_ref.addItem(c.name, i)
        self.c_ref.blockSignals(False)
        self.t_meas.setRowCount(0)
        self.badge.setText("模拟数据" if self.eng.is_sim else "文件数据" if self.eng.source_text.startswith("文件") else "实测数据")
        set_role(self.badge, "sim" if self.eng.is_sim else "real")
        if len(chs) > 1 and all(c.pos == 0 for c in chs):   # 首次配置时把通道错开
            for i, c in enumerate(chs):
                c.pos = round(4 - 8 / len(chs) * (i + 0.5), 2)
            self._load_channel()
        self.view.hint = "" if self.eng.running else "按 空格 开始采集"

    def _tick(self) -> None:
        v, e = self.view, self.eng
        roll = e.trigger.mode == "roll" or (e.trigger.mode == "auto" and e.auto_roll and v.tdiv >= 0.1 and e.state != "single")
        if roll:
            v.delay = -5 * v.tdiv
        elif v.frame is not None and v.frame.roll:
            v.delay = 0.0
        n = self.s_persist.value()
        f = e.tick(v.tdiv, v.delay)
        fid = id(f)
        v.hint = "" if f is not None else ("等待触发…" if e.ring.total else "等待数据…")
        now = time.monotonic()
        if e.state == "single":
            v.status = "等待触发 · 单次"
        elif roll:
            v.status = "滚动"
        elif f is not None and f.triggered:
            v.status = "已触发" if now - e._last_disp < max(0.5, 12 * v.tdiv) else "等待触发"
        else:
            v.status = "自动（未触发）" if e.trigger.mode == "auto" else "等待触发"
        if fid != self._last_frame_id or roll:
            self._last_frame_id = fid
            v.persist = [x for x in list(e.history)[-n - 1:-1]] if n and not roll else []
            v.set_frame(f)
            self.mem.update()
        elif f is None:
            v.set_frame(None)
        if now - self._last_meas > 0.25 and f is not None:
            self._last_meas = now
            self._submit_meas(f)

    def _submit_meas(self, f) -> None:
        half = 5 * self.view.tdiv
        a = max(0, int(np.ceil((self.view.delay - half) * f.fs + f.anchor)) - f.start)
        b = max(a, int(np.floor((self.view.delay + half) * f.fs + f.anchor)) - f.start + 1)
        d = f.data[:, a:b]
        if d.shape[1] > 200_000:                       # 屏幕点数过多时取中段，降低计算量
            s = (d.shape[1] - 200_000) // 2
            d = d[:, s:s + 200_000]
        from dataclasses import replace
        conv = [replace(c) if c.visible and i < d.shape[0] else None for i, c in enumerate(self.eng.channels)]
        self._meas.submit(self._gen, d, conv, f.fs, self.eng.time_ok, max(0, self.c_ref.currentIndex()))

    def _refresh_static(self) -> None:
        if self.eng.running:
            return
        v = self.view
        f = self.eng.view(v.tdiv, v.delay, self.hist_frame)
        v.persist = []
        v.status = "历史回放" if self.hist_frame is not None else "停止"
        if f is not None:
            v.hint = ""
        v.set_frame(f)
        self.mem.update()
        n = len(self.eng.history)
        if self.hist_frame is None:
            self.l_hist.setText(f"共 {n} 帧。拖动滑块或点击“上一帧”进入回放。" if n else "暂无历史帧。触发成功的每一帧会自动保存（最多 200 帧 / 64 MB）。")
            self.s_hist.setEnabled(n > 0)
            self.s_hist.blockSignals(True)
            self.s_hist.setRange(0, max(0, n - 1))
            self.s_hist.setValue(max(0, n - 1))
            self.s_hist.blockSignals(False)
        if f is not None and f.data.shape[1] > 1:
            self._submit_meas(f)

    def _time_changed(self) -> None:
        v = self.view
        self._loading = True
        k = min(range(len(TDIVS)), key=lambda j: abs(np.log(TDIVS[j] / v.tdiv)))
        self.c_tdiv.setCurrentIndex(k)
        pre = int(round((0.5 - v.delay / (10 * v.tdiv)) * 100))
        self.s_pre.setValue(min(100, max(0, pre)))
        self.l_pre.setText(f"{pre} %")
        self._loading = False
        self._refresh_static()
        self._last_meas = 0

    def _pick_tdiv(self) -> None:
        if self._loading:
            return
        old, self.view.tdiv = self.view.tdiv, self.c_tdiv.currentData()
        self.view.delay *= self.view.tdiv / old
        self._time_changed()
        self.view.redraw()

    def _pick_cursor(self) -> None:
        self.view.cursor_mode = self.c_cursor.currentData()
        self.view.redraw()

    def _cycle_cursor(self) -> None:
        self.c_cursor.setCurrentIndex((self.c_cursor.currentIndex() + 1) % self.c_cursor.count())

    def _mem_moved(self, t: float) -> None:
        self.view.delay = t
        self._time_changed()

    def _info(self) -> None:
        if not self._visible:
            return
        e, v, warn = self.eng, self.view, []
        self.i_fs.setText(f"ADC 采样率 {fmt(e.fs, 'Sa/s')}" if e.time_ok else "ADC 采样率 未标定")
        self.i_rate.setText(f"实际到达 {fmt(e.arrival_rate, 'Sa/s')}" if e.running else "实际到达 —")
        src = e.source
        if isinstance(src, ConnSource):
            c = src.conn
            cap = c.transport.capacity
            self.i_link.setText(f"链路 {c.rx_rate / 1024:.1f}" + (f" / {cap / 1024:.1f} KB/s" if cap else " KB/s"))
            if cap and c.rx_rate > 0.9 * cap:
                warn.append("链路接近满载，可能丢数")
            if e.running and e.time_ok and e.arrival_rate and time.monotonic() - e._arr_t0 < 2 and c.row_rate \
                    and abs(e.arrival_rate - e.fs) > 0.08 * e.fs and e.ring.total > e.arrival_rate * 2:
                warn.append("到达速率与 ADC 采样率不符，时间轴可能不准")
            if e.running and not c.is_open:
                warn.append("设备未连接")
        else:
            self.i_link.setText("链路 —（非串口数据）")
            if isinstance(src, SimSource) and src.late:
                warn.append("计算机生成速度不足，波形有间断")
        self.i_fps.setText(f"刷新 {v.fps:.0f} 帧/秒" if e.running else "刷新 —")
        r = e.ring
        self.i_mem.setText(f"存储 {len(r) / r.capacity * 100:.0f} % · {fmt(r.capacity / e.fs, 's', 3)} · {r.nbytes / 1048576:.0f} MB")
        n = 10 * v.tdiv * e.fs
        if n < 50:
            warn.append(f"屏幕内仅约 {n:.0f} 个采样点")
        self.i_warn.setText("⚠ " + "；".join(warn) if warn else "")

    # ---- 参考波形 ----
    def save_ref(self) -> None:
        f, v = self.view.frame, self.view
        if f is None or not f.data.shape[1]:
            v.toast("没有可保存的波形")
            return
        i = v.sel
        c = self.eng.channels[i]
        y = c.convert(f.data[i]).astype(np.float64)
        if c.ac:
            y -= np.nanmean(y)
        if len(v.refs) >= 6:
            v.refs.pop(0)
        cols = theme.ch_colors()
        v.refs.append(RefTrace(f"R{time.strftime('%H%M%S')} {c.name}", f.time(), y, c.vdiv, c.pos, cols[(8 + len(v.refs)) % 16], c.unit))
        self._fill_refs()
        v.toast(f"{c.name} 已存为参考波形")

    def _fill_refs(self) -> None:
        self.refs_list.blockSignals(True)
        self.refs_list.clear()
        for r in self.view.refs:
            it = QListWidgetItem(r.name)
            it.setForeground(QColor(r.color))
            it.setCheckState(Qt.CheckState.Checked if r.visible else Qt.CheckState.Unchecked)
            self.refs_list.addItem(it)
        self.refs_list.blockSignals(False)
        self.view.redraw()

    def _ref_toggled(self, it) -> None:
        self.view.refs[self.refs_list.row(it)].visible = it.checkState() == Qt.CheckState.Checked
        self.view.redraw()

    def _clear_refs(self) -> None:
        self.view.refs.clear()
        self._fill_refs()

    # ---- 导出 ----
    def export_image(self, path: str | None = None) -> None:
        f = path or ask_save(self, "保存波形截图", f"波形_{time.strftime('%Y%m%d_%H%M%S')}.png", "PNG 图片 (*.png);;SVG 矢量图 (*.svg)")
        if not f:
            return
        v = self.view
        if f.lower().endswith(".svg"):
            from PySide6.QtSvg import QSvgGenerator
            g = QSvgGenerator()
            g.setFileName(f)
            g.setSize(QSize(v.width(), v.height()))
            g.setViewBox(QRectF(0, 0, v.width(), v.height()))
            g.setTitle("ElectronStudio 波形" + ("（模拟数据）" if self.eng.is_sim else ""))
            p = QPainter(g)
            v.render_to(p)
            p.end()
        else:
            v.grab().save(f)
        log.info("波形截图已保存：%s", f)

    def export_data(self) -> None:
        f = self.view.frame
        if f is None:
            self.view.toast("没有可导出的数据")
            return
        path = ask_save(self, "导出波形数据（停止时可选整个存储）", f"波形_{time.strftime('%Y%m%d_%H%M%S')}.csv",
                        "屏幕内数据 CSV (*.csv);;全部存储 CSV (*.csv);;全部存储 NPZ (*.npz);;全部存储 MATLAB (*.mat)")
        if not path:
            return
        import re
        ext = Path(path).suffix.lower()
        e = self.eng
        whole = ext in (".npz", ".mat")
        if not whole and len(e.ring) > f.data.shape[1] and not e.running:
            from PySide6.QtWidgets import QMessageBox
            whole = QMessageBox.question(self, "导出范围", f"导出整个存储（{len(e.ring)} 点）？选择“否”只导出屏幕内 {f.data.shape[1]} 点。") == QMessageBox.StandardButton.Yes
        s, d = e.ring.read(0, e.ring.total) if whole else (f.start, f.data)
        t = (s + np.arange(d.shape[1]) - f.anchor) / f.fs
        y = np.stack([c.convert(x) for c, x in zip(e.channels, d)])
        names = [f"{c.name}({c.unit})" for c in e.channels]
        extra = "source=" + re.sub(r"\s", "_", e.source_text)
        done = lambda *_: log.info("数据已导出：%s", path)  # noqa: E731
        fail = lambda m: error(self, "导出失败：" + m)  # noqa: E731
        if ext == ".npz":
            run_async(np.savez_compressed, path, t=t, fs=f.fs, simulated=int(e.is_sim), names=np.array(names), data=y, done=done, fail=fail)
        elif ext == ".mat":
            run_async(datafile.save_mat, path, [c.name for c in e.channels], t, y, f.fs, e.is_sim, done=done, fail=fail)
        else:
            run_async(datafile.save_csv, path, names, t, y, f.fs, e.is_sim, extra, done=done, fail=fail)

    def _menu(self, pos) -> None:
        m = QMenu(self)
        m.addAction("自动设置").triggered.connect(lambda *_: self.autoset())
        m.addAction("回到触发点").triggered.connect(lambda *_: (setattr(self.view, "delay", 0.0), self._time_changed()))
        m.addSeparator()
        for t, k in (("关闭游标", "off"), ("时间游标", "time"), ("电压游标", "volt"), ("时间+电压游标", "both")):
            a = m.addAction(t)
            a.setCheckable(True)
            a.setChecked(self.view.cursor_mode == k)
            a.triggered.connect(lambda *_, x=k: set_combo(self.c_cursor, x))
        m.addSeparator()
        m.addAction("当前通道存为参考").triggered.connect(lambda *_: self.save_ref())
        m.addAction("保存截图…").triggered.connect(lambda *_: self.export_image())
        m.addAction("导出数据…").triggered.connect(lambda *_: self.export_data())
        m.addAction("在频谱仪中查看").triggered.connect(lambda *_: self.main.open_page("spectrum"))
        m.exec(pos)

    # ---- 全屏 ----
    def toggle_full(self) -> None:
        if self._full:
            self._leave_full()
            return
        w = QWidget()
        w.setWindowTitle("波形全屏")
        l = QVBoxLayout(w)
        l.setContentsMargins(0, 0, 0, 0)
        l.addWidget(self.holder)
        from PySide6.QtGui import QKeySequence, QShortcut
        for k, f in {"Escape": self._leave_full, "F11": self._leave_full, "Space": self.toggle_run, "S": self.single, "A": self.autoset,
                     "C": self._cycle_cursor}.items():
            QShortcut(QKeySequence(k), w, activated=f)
        w.closeEvent = lambda e: self._leave_full()
        self._full = w
        w.showFullScreen()
        self.view.setFocus()

    def _leave_full(self) -> None:
        if self._full:
            w, self._full = self._full, None
            self.center_layout.insertWidget(1, self.holder, 1)
            w.hide()
            w.deleteLater()

    # ---- 状态 ----
    def on_shown(self, visible: bool) -> None:
        self._visible = visible
        if visible and self.eng.running:
            self.timer.start(int(1000 / self.c_fps.currentData()))
        elif not visible and not self.timer.isActive():
            pass
        if visible:
            self._info()

    def on_theme(self) -> None:
        for c in self.eng.channels:
            c.color = theme.map_color(c.color)
        for r in self.view.refs:
            r.color = theme.map_color(r.color)
        self._load_channel()
        self._fill_refs()
        self._state(self.eng.state)

    def save_state(self) -> dict:
        v, t = self.view, self.eng.trigger
        return {"tdiv": v.tdiv, "delay": 0.0, "grid": v.grid_level, "grid_style": v.grid_style, "interp": v.interp,
                "sim": [s.to_dict() for s in self._sim], "nch": self.sp_nch.value(), "fs": self.e_fs.value(), "src": self.c_src.currentData(),
                "cfs": self.e_cfs.value(), "depth": self.c_depth.currentData(), "fps": self.c_fps.currentData(),
                "channels": [c.to_dict() for c in self.eng.channels], "trigger": vars(t).copy(), "cursor": v.cursor_mode}

    def load_state(self, d: dict) -> None:
        if not d:
            return
        v = self.view
        self._sim = [Signal.from_dict(s) for s in d.get("sim", [])] or self._sim
        self.sp_nch.setValue(d.get("nch", 4))
        self._sim_count()
        self.e_fs.set_value(d.get("fs", 1e5))
        self.e_cfs.set_value(d.get("cfs", 1000))
        set_combo(self.c_depth, d.get("depth", 1_000_000))
        set_combo(self.c_fps, d.get("fps", 60))
        if self.eng.running or not isinstance(self.eng.source, SimSource):
            return
        self.apply_source(start=False)
        from ..scope.engine import ChannelCfg
        for i, c in enumerate(d.get("channels", [])[:len(self.eng.channels)]):
            self.eng.channels[i] = ChannelCfg(**{k: x for k, x in c.items() if k in ChannelCfg.__dataclass_fields__})
            self.eng.channels[i].color = theme.map_color(self.eng.channels[i].color)
            self.eng.channels[i].name = f"CH{i + 1}" if c.get("name", "").startswith("CH") else c.get("name", f"CH{i + 1}")
        for k, x in d.get("trigger", {}).items():
            if hasattr(self.eng.trigger, k):
                setattr(self.eng.trigger, k, x)
        self.eng.trigger.source = min(self.eng.trigger.source, len(self.eng.channels) - 1)
        v.tdiv = d.get("tdiv", 1e-3)
        self.s_grid.setValue(d.get("grid", 45))
        set_combo(self.c_grid, d.get("grid_style", "line"))
        set_combo(self.c_interp, d.get("interp", "linear"))
        set_combo(self.c_cursor, d.get("cursor", "off"))
        set_combo(self.c_src, d.get("src", "sim"))
        self._rebuild_channels()
        self._load_channel()
        self._load_trigger()
        self._time_changed()

    def use_connection(self, conn, fs: float | None = None) -> None:
        """由串口页调用：把某个连接接入示波器。"""
        set_combo(self.c_src, "conn")
        self.c_conn.set_conn(conn)
        self._fill_vars(True)
        if fs:
            self.e_cfs.set_value(fs)

    def show_waveform(self, wf: datafile.Waveform) -> None:
        """由信号发生器等模块调用：直接显示一段波形。"""
        set_combo(self.c_src, "file")
        self.k_ffs.setChecked(False)
        self._file_ready(wf)
        set_combo(self.c_fmode, "static")
        self.apply_source()

    def shutdown(self) -> None:
        self.timer.stop()
        self.info_timer.stop()
        self.hist_timer.stop()
        self._leave_full()
        self.eng.configured.disconnect(self._configured)
        self.eng.stateChanged.disconnect(self._state)
        self.eng.stop()

