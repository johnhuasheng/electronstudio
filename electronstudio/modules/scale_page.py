"""HX711 电子秤：去皮、零点校准、砝码标定、实时重量与历史记录。"""
from __future__ import annotations

import csv
import time
from collections import deque
from dataclasses import asdict, fields

import numpy as np
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QComboBox, QLabel, QMessageBox, QPlainTextEdit, QTabWidget

from ..calib.scale import Scale, ScaleConfig, raw_to_mv, two_point
from ..core import logbus
from ..core.db import db
from ..core.settings import settings
from ..ui import theme
from ..ui.charts import Chart
from ..ui.widgets import ConnCombo, ModulePage, SimBadge, ask_save, button, check, col, combo, dspin, group, label, panel, row, set_combo, set_role, spin

log = logbus.get("scale")
STATE = {"ok": "", "uncal": "尚未标定，只显示码值", "over": "超出量程", "under": "负超载，请检查零点或接线", "fault": "码值满幅，请检查接线"}


class ScalePage(ModulePage):
    def __init__(self) -> None:
        super().__init__()
        d = settings().get("scale", {}) or {}
        ok = {f.name for f in fields(ScaleConfig)}
        self.sc = Scale(ScaleConfig(**{k: v for k, v in d.items() if k in ok}))
        self.conn = None
        self.w = None
        self.hist: deque[tuple[float, float, float]] = deque(maxlen=36000)          # t, 毛重, 净重
        self.pend: list[tuple] = []
        self.session = ""
        self.t0 = time.monotonic()
        self._last = 0.0

        self.l_big = QLabel("—")
        self.l_big.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.l_unit = QLabel("g")
        self.l_st = label("未连接", "muted")
        self.l_sub = label("", "muted")
        self.badge = SimBadge()
        self.w_unit = combo([("g", "g"), ("kg", "kg")], self._paint)
        self.b_tare, self.b_ztare = button("去皮", self.tare, "minus", "primary", "快捷键 T"), button("清除去皮", self.untare)
        self.l_big.setMinimumHeight(130)
        head = col(row(label("净重", "h2"), self.l_st, None, self.badge, spacing=10), row(self.l_big, self.l_unit, stretch=0, spacing=12), row(self.l_sub, None, self.b_tare, self.b_ztare, "单位", self.w_unit), margins=(16, 10, 16, 10))
        self.ch = Chart("时间 (s)", "净重 (g)", "s", "g", "称重曲线")
        self.w_win = combo([("30 秒", 30), ("2 分钟", 120), ("10 分钟", 600), ("全部", 0)], self._plot, 120)
        self.k_rec = check("记录到数据库", self._rec, tip="每秒保存一次，可在“历史记录”中查看和导出")
        w1 = col(head, row(label("实时曲线", "h2"), None, "显示", self.w_win, button("清除曲线", self.clear)), self.ch, margins=(0, 0, 0, 4), stretch=2)
        self.hc = Chart("时间 (s)", "重量 (g)", "s", "g", "历史称重")
        self.w_ses = QComboBox()
        self.w_ses.setMinimumWidth(320)
        self.w_ses.currentIndexChanged.connect(lambda *_: self._hist())
        self.l_h = label("", "muted")
        w2 = col(row("记录", self.w_ses, button("刷新", self._sessions, "refresh"), button("导出 CSV", self.export, "export"), None, self.l_h), self.hc, margins=(8, 6, 8, 4), stretch=1)
        self.help = QPlainTextEdit()
        self.help.setReadOnly(True)
        self.help.setFont(theme.mono(9))
        self.help.setPlainText(HELP)
        self.tabs = QTabWidget()
        for n, x in (("实时称重", w1), ("历史记录", w2), ("接线与固件", self.help)):
            self.tabs.addTab(x, n)
        self.tabs.currentChanged.connect(lambda i: i == 1 and self._sessions())
        self.setCentralWidget(self.tabs)

        c = self.sc.cfg
        self.w_conn = ConnCombo(["hx711"])
        self.w_conn.picked.connect(self._bind)
        self.w_var = QComboBox()
        self.w_var.currentTextChanged.connect(lambda *_: self.sc.reset())
        self.l_raw = label("—", "h2", select=True)
        self.w_zero, self.w_sens = dspin(-8388608, 8388607, c.zero, self._cfg, " LSB", 1, 2), dspin(-1e6, 1e6, c.sens, self._cfg, " LSB/g", 1, 5)
        self.l_src = label("", "muted", True)
        self.w_mass = dspin(.01, 1e6, 1000, None, " g", 100, 2)
        self.w_cap, self.w_div = dspin(1, 1e6, c.capacity, self._cfg, " g", 100, 1), combo([(f"{v:g} g", v) for v in (.01, .1, .5, 1.0, 2.0, 5.0)], self._cfg, c.division)
        self.w_avg, self.w_rng = spin(1, 100, c.average, self._cfg, " 点"), dspin(.01, 1000, c.stable_range, self._cfg, " g", .1, 2)
        self.w_gain = combo([("128（通道 A）", 128), ("64（通道 A）", 64), ("32（通道 B）", 32)])
        self.w_avdd = dspin(2.6, 5.5, 5.0, None, " V", .1, 2)
        self.w_load = combo([(f"{v} g", v) for v in (0, 100, 500, 1000, 2000, 5000)], None, 1000)
        self.g_sim = group("虚拟砝码（仅模拟设备）", row(self.w_load, button("放置", self.place)))
        self.b_zero, self.b_mass = button("零点校准", self.zero, tip="空秤时使用"), button("砝码标定", self.span, tip="先做零点校准，再放置砝码")
        self.b_push = button("把系数写入设备", self.push, "send", tip="发送 K= 与 ZERO= 命令；固件会保存到 Flash")
        self.add_dock("参数", panel(group("设备", self.w_conn, ("码值变量", self.w_var), ("当前码值", self.l_raw)), self.g_sim,
                                  group("两点标定", label("第 1 步：清空秤盘", "muted"), self.b_zero, label("第 2 步：放置砝码并等待稳定", "muted"), ("砝码质量", self.w_mass), self.b_mass, button("多点标定与误差分析…", lambda: self.main.open_page("calib"), "calib")),
                                  group("标定系数", ("空秤码值", self.w_zero), ("灵敏度", self.w_sens), self.l_src, self.b_push), group("显示与判稳", ("量程", self.w_cap), ("分度", self.w_div), ("平均点数", self.w_avg), ("稳定范围", self.w_rng)),
                                  group("HX711", ("增益", self.w_gain), ("AVDD", self.w_avdd)), group("记录", self.k_rec), width=290), name="param")
        self.shortcut("T", self.tare)
        self.tm = QTimer(self)
        self.tm.timeout.connect(self._tick)
        self.tm.start(100)
        self._src()
        self._bind(None)
        self.on_theme()

    # ---- 设备 ----
    def _bind(self, c) -> None:
        self._flush()
        if self.conn is not None:
            for s, f in ((self.conn.samples, self._rx), (self.conn.stateChanged, self._state)):
                try:
                    s.disconnect(f)
                except (RuntimeError, TypeError):
                    pass
        self.conn, self.w = c, None
        self.w_var.clear()
        self.sc.reset()
        self.sc.clear_tare()
        self.k_rec.setChecked(False)
        if c is not None:
            c.samples.connect(self._rx)
            c.stateChanged.connect(self._state)
        self._state()

    def _state(self, *_) -> None:
        c = self.conn
        on = c is not None and c.is_open
        self.badge.set(c.is_sim if on else None)
        self.g_sim.setVisible(on and c.is_sim)
        for b in (self.b_tare, self.b_ztare, self.b_zero, self.b_mass, self.b_push):
            b.setEnabled(on)
        if not on:
            self.w = None
        self._paint()

    def _rx(self, bs) -> None:
        for b in bs:
            for n in b.names:
                if self.w_var.findText(n) < 0:
                    self.w_var.addItem(n)
                    if n == "raw":
                        self.w_var.setCurrentText(n)
            v = self.w_var.currentText()
            if v not in b.names:
                continue
            y = b.data[b.names.index(v)]
            for q in y[np.isfinite(y)].tolist():
                self.w = self.sc.feed(q)
                self._last = time.monotonic()
                if self.w.net is not None:
                    self.hist.append((self._last - self.t0, self.w.gross, self.w.net))
                    if self.k_rec.isChecked() and time.time() - self._rt >= 1:
                        self._rt = time.time()
                        self.pend.append((self._rt, self.session, q, self.w.net, int(self.conn.is_sim)))
                        if len(self.pend) >= 5:
                            self._flush()

    def _flush(self) -> None:
        if self.pend:
            db().add_weights(self.pend)
            self.pend = []

    def _tick(self) -> None:
        if self.w is not None and time.monotonic() - self._last > 2:
            self.w = None
        if self.isVisible():
            self._paint()
            if self.tabs.currentIndex() == 0:
                self._plot()

    def _paint(self, *_) -> None:
        w, u = self.w, self.w_unit.currentData()
        on = self.conn is not None and self.conn.is_open
        self.l_unit.setText(u)
        if w is None:
            self.l_big.setText("—")
            self.l_raw.setText("—")
            self.l_st.setText("未收到数据" if on else "未连接")
            set_role(self.l_st, "muted")
            self.l_sub.setText("")
            return
        self.l_raw.setText(f"{w.raw:.0f}   {raw_to_mv(w.raw, self.w_gain.currentData(), self.w_avdd.value()):.4f} mV")
        dec = max(0, -int(np.floor(np.log10(self.sc.cfg.division) + 1e-9)))
        self.l_big.setText("—" if w.net is None or w.state in ("over", "under") else f"{w.net:.{dec}f}" if u == "g" else f"{w.net / 1000:.{dec + 3}f}")
        s = STATE[w.state] or ("稳定" if w.stable else "正在变化")
        self.l_st.setText(s)
        set_role(self.l_st, "ok" if w.state == "ok" and w.stable else "muted" if w.state == "ok" else "warn" if w.state == "uncal" else "err")
        self.l_sub.setText("" if w.gross is None else f"毛重 {w.gross:.{dec}f} g    皮重 {self.sc.tare:.{dec}f} g")

    def _plot(self, *_) -> None:
        if not self.hist:
            self.ch.set("净重", [], [], color=theme.ch_colors()[0])
            return
        a = np.array(self.hist)
        s = self.w_win.currentData()
        if s:
            a = a[a[:, 0] >= a[-1, 0] - s]
        a = a[::max(1, len(a) // 3000)]
        self.ch.set("净重", a[:, 0], a[:, 2], color=theme.ch_colors()[0])

    def clear(self) -> None:
        self.hist.clear()

    # ---- 操作 ----
    def _try(self, f, *a):
        try:
            return f(*a)
        except ValueError as e:
            QMessageBox.information(self, "操作未完成", str(e))
            return None

    def tare(self) -> None:
        self._try(self.sc.set_tare)

    def untare(self) -> None:
        self.sc.clear_tare()

    def zero(self) -> None:
        d = self._try(self.sc.set_zero)
        if d is not None:
            self.w_zero.blockSignals(True)
            self.w_zero.setValue(self.sc.cfg.zero)
            self.w_zero.blockSignals(False)
            self._store()
            log.info("零点校准完成，码值 %.0f", self.sc.cfg.zero)

    def _recent(self) -> float:
        a = np.array(self.sc.raw)[-max(8, self.sc.cfg.average):]
        if len(a) < 8:
            raise ValueError("样本不足 8 个，请稍候再试")
        if np.ptp(a) > 20 * max(1.0, float(np.median(np.abs(np.diff(a))))):
            raise ValueError("读数尚未稳定，请等待几秒后再标定")
        return float(a.mean())

    def span(self) -> None:
        def f():
            _, k = two_point(self.sc.cfg.zero, self._recent(), self.w_mass.value())
            self.apply_cal(self.sc.cfg.zero, k, f"两点标定 {time.strftime('%Y-%m-%d %H:%M')}，砝码 {self.w_mass.value():g} g", self.conn.is_sim)
        self._try(f)

    def apply_cal(self, zero: float, sens: float, src: str, sim: bool, cap: float | None = None) -> None:
        c = self.sc.cfg
        c.zero, c.sens, c.source, c.simulated = zero, sens, src, sim
        for w, v in ((self.w_zero, zero), (self.w_sens, sens), *(((self.w_cap, cap),) if cap else ())):
            w.blockSignals(True)
            w.setValue(v)
            w.blockSignals(False)
        if cap:
            c.capacity = cap
        self.sc.clear_tare()
        self._store()
        log.info("电子秤标定系数已更新：零点 %.1f，灵敏度 %.4f LSB/g", zero, sens)

    def _cfg(self) -> None:
        c = self.sc.cfg
        if (self.w_zero.value(), self.w_sens.value()) != (round(c.zero, 2), round(c.sens, 5)):
            c.zero, c.sens, c.source = self.w_zero.value(), self.w_sens.value(), "手动输入"
            c.simulated = False
        c.capacity, c.division, c.average, c.stable_range = self.w_cap.value(), self.w_div.currentData(), self.w_avg.value(), self.w_rng.value()
        self._store()

    def _store(self) -> None:
        settings().set("scale", asdict(self.sc.cfg))
        self._src()

    def _src(self) -> None:
        c = self.sc.cfg
        self.l_src.setText((c.source or "尚未标定") + ("\n系数来自模拟数据，不能用于真实传感器" if c.simulated else ""))
        set_role(self.l_src, "warn" if c.simulated else "muted")

    def place(self) -> None:
        if self.conn is not None and self.conn.is_sim:
            self.conn.send(f"LOAD={self.w_load.currentData()}\n".encode())

    def push(self) -> None:
        c = self.sc.cfg
        if not self.sc.calibrated:
            QMessageBox.information(self, "操作未完成", "请先完成标定")
            return
        t = f"将向 {self.conn.name} 发送：\nZERO={c.zero:.0f}\nK={c.sens:.6g}"
        if c.simulated and not self.conn.is_sim:
            t += "\n\n注意：这组系数来自模拟数据，写入真实设备会得到错误的重量。"
        if QMessageBox.question(self, "写入标定系数", t) == QMessageBox.StandardButton.Yes:
            self.conn.send(f"ZERO={c.zero:.0f}\nK={c.sens:.6g}\n".encode())

    # ---- 历史 ----
    def _rec(self, on: bool) -> None:
        self._flush()
        if on:
            self.session, self._rt = time.strftime("%Y-%m-%d %H:%M:%S"), 0.0

    def _sessions(self) -> None:
        self._flush()
        cur = self.w_ses.currentData()
        self.w_ses.blockSignals(True)
        self.w_ses.clear()
        for s, _, n, sim in db().weight_sessions():
            self.w_ses.addItem(f"{s}（{n} 条{'，模拟数据' if sim else ''}）", s)
        if cur:
            set_combo(self.w_ses, cur)
        self.w_ses.blockSignals(False)
        self._hist()

    def _hist(self) -> None:
        s = self.w_ses.currentData()
        self.hc.drop_all()
        if not s:
            self.l_h.setText("还没有记录。在右侧勾选“记录到数据库”开始。")
            return
        a = np.array([(r[0], r[3]) for r in db().weights(s)])
        self.hc.set("重量", a[:, 0] - a[0, 0], a[:, 1], color=theme.ch_colors()[1])
        self.l_h.setText(f"最小 {a[:, 1].min():g} g，最大 {a[:, 1].max():g} g，平均 {a[:, 1].mean():.5g} g")

    def export(self, f: str = "") -> None:
        s = self.w_ses.currentData()
        if not s:
            return
        f = f or ask_save(self, "导出称重记录", "称重记录.csv", "CSV 文件 (*.csv)")
        if f:
            with open(f, "w", newline="", encoding="utf-8-sig") as fh:
                w = csv.writer(fh)
                w.writerow(["时间", "码值", "净重(g)", "来源"])
                w.writerows([[time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t)), f"{r:g}", f"{v:g}", "模拟数据" if m else "真实设备"] for t, _, r, v, m in db().weights(s)])

    # ---- 生命周期 ----
    def on_theme(self) -> None:
        p = theme.cur()
        self.l_big.setStyleSheet(f"font-size:78px;font-weight:600;color:{p.accent};")
        self.l_unit.setStyleSheet(f"font-size:32px;color:{p.muted};")

    def shutdown(self) -> None:
        self.tm.stop()
        self._bind(None)


HELP = """HX711 电子秤（STM32F103C8T6 + 5 kg 称重传感器）

接线
  HX711 VCC    3.3 V（模块逻辑电平与单片机一致时可省去电平转换）
  HX711 GND    GND
  HX711 SCK    PA0（推挽输出）
  HX711 DT     PA1（上拉输入）
  USART1 TX    PA9  接 USB 转串口 RX
  USART1 RX    PA10 接 USB 转串口 TX
  传感器       红 E+，黑 E-，绿 A+，白 A-（颜色以传感器资料为准）

固件
  firmware/hx711_scale 目录，STM32 HAL 工程源码。串口 115200，8N1。
  上报格式     raw:84213,net:0,w:0.0\\r\\n   （w 仅在写入系数后出现，单位 g）
               net 以上电首个读数为零，上电时请保持空秤
  支持命令     TARE  ZERO=码值  K=灵敏度(LSB/g)  每行以换行结束

标定步骤
  1. 通电预热 5 分钟以上，保持秤盘水平、无风。
  2. 秤盘清空，点击“零点校准”。
  3. 放置已知质量的砝码，读数稳定后点击“砝码标定”。
  4. 需要线性度、迟滞、重复性等指标时，使用“传感器标定”页做多点正反行程标定。

说明
  未连接硬件时可选择虚拟电子秤，界面会一直标注“模拟数据”。
  HX711 差分输入满幅为 ±0.5·AVDD/增益；增益 128、AVDD 5 V 时约 ±19.5 mV。
"""
