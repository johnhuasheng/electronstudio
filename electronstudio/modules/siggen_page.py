"""信号发生器：参数化波形、预览、导出；软件输出与硬件输出严格分开。"""
from __future__ import annotations

import time

import numpy as np
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QLineEdit, QPlainTextEdit, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget

from ..core import logbus
from ..core.units import fmt
from ..core.workers import LatestOnly
from ..dsp import siggen as G
from ..dsp.spectrum import spectrum, to_db
from ..io import datafile
from ..ui import theme
from ..ui.charts import Chart, subsample
from ..ui.widgets import (ConnCombo, ModulePage, SimBadge, UnitEdit, ask_save, button, check, combo, error, group, label, panel, row,
                          set_combo, spin, table)

log = logbus.get("siggen")
USES = {"sine": "f a o p n", "square": "f a o p d n", "triangle": "f a o p d n", "saw": "f a o p n", "pwm": "f a o p d e n", "pulse": "f a o p w e n",
        "noise": "a o", "sweep": "f a o p s n", "multi": "o a t n", "expr": "f a o p x n", "dc": "o n"}


def _calc(sig: G.Signal, fs: float, dur: float):
    t, y = G.generate(sig, fs, dur, 5_000_000)
    if not np.isfinite(y).all():
        raise ValueError("表达式在部分时刻没有定义（出现无穷大或 NaN）")
    s = spectrum(y[:min(y.size, 65536)], fs, "hann") if y.size >= 64 else None
    return t, y, s


class SiggenPage(ModulePage):
    def __init__(self) -> None:
        super().__init__()
        self.sig = G.Signal()
        self._res = None
        self._load = False
        self._job = LatestOnly(_calc, self._show, self._fail)
        self.chart = Chart("时间 (ms)", "电压 (V)", "ms", "V", "信号预览")
        self.spec = Chart("频率 (Hz)", "幅值 dBV", "Hz", "dB", "信号频谱")
        self.l_info = label("", "muted", True)
        self.l_warn = label("", "warn", True)
        self.badge = SimBadge()
        self.badge.set(True, "软件输出（无物理信号）")
        c = QWidget()
        l = QVBoxLayout(c)
        l.setContentsMargins(6, 6, 6, 6)
        l.addWidget(row(self.badge, self.l_info, button("送到示波器", self._to_scope, "scope"), button("导出…", self.export, "export", "primary"), stretch=1))
        l.addWidget(self.chart, 3)
        l.addWidget(self.spec, 2)
        l.addWidget(self.l_warn)
        self.setCentralWidget(c)
        a = self.add_dock("波形参数", self._panel(), name="par")
        b = self.add_dock("代码与硬件输出", self._code_panel(), name="hw")
        self.tabifyDockWidget(a, b)
        a.raise_()
        self.setTabPosition(Qt.DockWidgetArea.RightDockWidgetArea, QTabWidget.TabPosition.North)
        self.resizeDocks([a], [340], Qt.Orientation.Horizontal)
        self._sync()
        QTimer.singleShot(0, self._changed)

    def _panel(self) -> QWidget:
        e = self._changed
        self.c_shape = combo([(v, k) for k, v in G.SHAPES.items()], self._shape)
        self.e_f = UnitEdit(1000, "Hz", 1e-6, 1e9, e)
        self.e_a, self.e_o = UnitEdit(1, "V", -1e4, 1e4, e), UnitEdit(0, "V", -1e4, 1e4, e)
        self.e_p, self.e_d = UnitEdit(0, "°", -3600, 3600, e), UnitEdit(50, "%", 0, 100, e)
        self.e_w, self.e_e = UnitEdit(1e-4, "s", 0, 1e3, e), UnitEdit(0, "s", 0, 1e3, e)
        self.e_f2, self.e_st = UnitEdit(5000, "Hz", 1e-6, 1e9, e), UnitEdit(0.02, "s", 1e-6, 1e4, e)
        self.k_log = check("对数扫频", lambda _: e())
        self.e_n = UnitEdit(0, "V", 0, 1e3, e)
        self.e_x = QLineEdit(self.sig.expr)
        self.e_x.setFont(theme.mono(9.5))
        self.e_x.editingFinished.connect(e)
        self.t_tone = table(["频率(Hz)", "幅值", "相位(°)"], 0, True)
        self.t_tone.setMinimumHeight(140)
        for t in self.sig.tones:
            self._add_tone(t)
        self.t_tone.itemChanged.connect(lambda _: e())
        self.e_fs, self.e_dur = UnitEdit(100e3, "Sa/s", 1, 1e9, e), UnitEdit(5e-3, "s", 1e-6, 1e4, e)
        self.rows = {"f": [("频率", self.e_f)], "a": [("幅值（峰值）", self.e_a)], "o": [("直流偏置", self.e_o)], "p": [("相位", self.e_p)],
                     "d": [("占空比/对称度", self.e_d)], "w": [("脉冲宽度", self.e_w)], "e": [("沿时间", self.e_e)],
                     "s": [("终止频率", self.e_f2), ("扫频时间", self.e_st), self.k_log], "n": [("叠加噪声 σ", self.e_n)]}
        self.g_par = group("参数", ("波形", self.c_shape), *[x for k in "faopdwesn" for x in self.rows[k]])
        self.g_expr = group("数学表达式", self.e_x, label("变量：t（秒）、f（频率）、A（幅值）、phi（相位，弧度）、pi、e。\n函数：sin cos tan exp ln log10 sqrt abs tanh floor "
                                                        "sign square saw step mod min max。\n结果再乘以幅值并加偏置。示例：sin(2*pi*f*t)*exp(-200*t)", "muted", True))
        self.g_tone = group("频率分量", self.t_tone, row(button("添加", lambda: (self._add_tone([1000, 1, 0]), e()), "plus"),
                                                    button("删除", self._del_tone, "trash"), None))
        return panel(self.g_par, self.g_expr, self.g_tone, group("采样", ("采样率", self.e_fs), ("持续时间", self.e_dur)), width=310)

    def _add_tone(self, t) -> None:
        r = self.t_tone.rowCount()
        self.t_tone.blockSignals(True)
        self.t_tone.insertRow(r)
        for i, v in enumerate(t):
            self.t_tone.setItem(r, i, QTableWidgetItem(f"{v:g}"))
        self.t_tone.blockSignals(False)

    def _del_tone(self) -> None:
        if self.t_tone.rowCount() > 1:
            self.t_tone.removeRow(max(0, self.t_tone.currentRow()))
            self._changed()

    def _code_panel(self) -> QWidget:
        e = self._gen_code
        self.s_pts, self.s_bits = spin(2, 4096, 256, e, " 点"), spin(8, 16, 12, e, " 位")
        self.e_vref, self.e_clk = UnitEdit(3.3, "V", 0.1, 100, e), UnitEdit(72e6, "Hz", 1e3, 1e9, e)
        self.e_var = QLineEdit("wave_table")
        self.e_var.editingFinished.connect(e)
        self.code = QPlainTextEdit()
        self.code.setReadOnly(True)
        self.code.setFont(theme.mono(8.5))
        self.code.setMinimumHeight(260)
        self.code.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.l_code = label("", "warn", True)
        self.conn = ConnCombo([], "选择已连接的 STM32")
        self.b_hw = button("下发到硬件并启动输出", self._hw_send, "send", "danger")
        self.b_hw_stop = button("停止硬件输出", self._hw_stop, "stop")
        self.l_hw = label("固件需支持命令：DACF=更新率、DACN=点数、DACD=起始,码值…、DACRUN=0/1（见 firmware/dac_wave）。"
                          "只有选择真实设备并点击下发后才会产生物理电压，请先确认负载允许的电压范围。", "muted", True)
        return panel(group("STM32 DAC 查找表", ("每周期点数", self.s_pts), ("DAC 位数", self.s_bits), ("参考电压", self.e_vref),
                           ("定时器时钟", self.e_clk), ("数组名", self.e_var)), self.code, self.l_code,
                     button("保存代码…", self._save_code, "save"),
                     group("物理硬件输出（STM32 DAC）", self.conn, self.l_hw, self.b_hw, self.b_hw_stop), width=310)

    # ---- 参数 ----
    def _shape(self) -> None:
        self.sig.shape = self.c_shape.currentData()
        self._sync()
        self._changed()

    def _sync(self) -> None:
        use = USES[self.sig.shape].split()
        form = self.g_par.layout()
        for k, rs in self.rows.items():
            for r in rs:
                w = r[1] if isinstance(r, tuple) else r
                form.setRowVisible(w, k in use)
        self.g_expr.setVisible("x" in use)
        self.g_tone.setVisible("t" in use)

    def _changed(self) -> None:
        if self._load:
            return
        s = self.sig
        s.freq, s.amp, s.offset, s.phase, s.duty = self.e_f.value(), self.e_a.value(), self.e_o.value(), self.e_p.value(), self.e_d.value()
        s.width, s.edge, s.f_end, s.sweep_time, s.log_sweep = self.e_w.value(), self.e_e.value(), self.e_f2.value(), self.e_st.value(), self.k_log.isChecked()
        s.noise, s.expr = self.e_n.value(), self.e_x.text()
        tones = []
        for r in range(self.t_tone.rowCount()):
            try:
                tones.append([float(self.t_tone.item(r, c).text()) for c in range(3)])
            except (ValueError, AttributeError):
                self.l_warn.setText(f"第 {r + 1} 个频率分量不是有效数值")
                return
        s.tones = tones
        self._job.submit(G.Signal.from_dict(s.to_dict()), self.e_fs.value(), self.e_dur.value())
        self._gen_code()

    def _fail(self, m: str) -> None:
        self._res = None
        self.l_warn.setText(m)

    def _show(self, r) -> None:
        self._res = r
        t, y, s = r
        x, v = subsample(t * 1e3, y)
        self.chart.set("信号", x, v, color=theme.ch_colors()[0])
        self.chart.pi.setXRange(0, t[-1] * 1e3 if t.size > 1 else 1, padding=0)
        if s is not None:
            fx, fy = subsample(s.f, to_db(s.amp / 2 ** .5, floor=-160))
            self.spec.set("频谱", fx, fy, color=theme.ch_colors()[1])
            self.spec.pi.setXRange(0, s.f[-1], padding=0)
        fs = self.e_fs.value()
        self.l_info.setText(f"{y.size:,} 点　峰峰值 {fmt(float(np.ptp(y)), 'V')}　平均 {fmt(float(y.mean()) if abs(y.mean()) > 1e-9 else 0, 'V')}　有效值 {fmt(float(np.sqrt((y * y).mean())), 'V')}")
        w = []
        f = self.sig.max_freq()
        if f > fs / 2:
            w.append(f"信号频率 {fmt(f, 'Hz')} 高于奈奎斯特频率 {fmt(fs / 2, 'Hz')}，生成的数据已经混叠")
        elif f > fs / 10:
            w.append(f"每周期仅 {fs / f:.1f} 点，波形会有明显失真")
        elif self.sig.shape in ("square", "pwm", "saw", "triangle", "pulse"):
            w.append("理想跳变波形的谐波无限宽，采样后高次谐波会折叠到带内（频谱中的小尖峰）")
        self.l_warn.setText("；".join(w))

    # ---- 输出 ----
    def _wf(self) -> datafile.Waveform | None:
        if self._res is None:
            error(self, "当前参数无效，没有可用的波形。")
            return None
        return datafile.Waveform([G.SHAPES[self.sig.shape]], self._res[1][None], self.e_fs.value(), True, True, source="信号发生器")

    def _to_scope(self) -> None:
        w = self._wf()
        if w:
            self.main.open_page("scope").show_waveform(w)

    def export(self, path: str = "") -> None:
        w = self._wf()
        if not w:
            return
        f = path or ask_save(self, "导出波形", f"信号_{time.strftime('%H%M%S')}.csv",
                             "CSV 数据 (*.csv);;WAV 文件 (*.wav);;C 语言数组 (*.h);;Python 数组 (*.py);;MATLAB 数据 (*.mat)")
        if not f:
            return
        t, y, _ = self._res
        fs = self.e_fs.value()
        note = f"ElectronStudio 软件生成：{G.SHAPES[self.sig.shape]}，采样率 {fs:g} Sa/s，单位 V"
        ext = f.rsplit(".", 1)[-1].lower()
        try:
            if ext == "csv":
                datafile.save_csv(f, ["电压(V)"], t, y[None], fs, True)
            elif ext == "wav":
                g = datafile.save_wav(f, y, fs)
                if g != 1:
                    log.warning("波形幅度超过 ±1，WAV 已按 %.4g 倍归一化", g)
            elif ext == "mat":
                datafile.save_mat(f, ["signal"], t, y[None], fs, True)
            else:
                if y.size > 200_000:
                    raise ValueError("数组超过 20 万点，请缩短持续时间")
                txt = G.to_c_array(y, self._var(), note) if ext in ("h", "c") else G.to_py_array(y, self._var(), fs, note)
                open(f, "w", encoding="utf-8").write(txt)
        except (ValueError, OSError) as e:
            error(self, f"导出失败：{e}")
            return
        log.info("波形已导出：%s", f)

    def _var(self) -> str:
        import re
        v = re.sub(r"\W", "_", self.e_var.text().strip(), flags=re.ASCII) or "wave_table"
        return v if not v[0].isdigit() else "_" + v

    def _gen_code(self) -> None:
        if not hasattr(self, "code"):
            return
        try:
            c, clip = G.one_period_codes(self.sig, self.s_pts.value(), self.s_bits.value(), self.e_vref.value())
            f = 1 / self.sig.sweep_time if self.sig.shape == "sweep" else self.sig.freq
            src, act = G.stm32_dac_source(c, f, self.e_clk.value(), self._var(), f"{G.SHAPES[self.sig.shape]}，每周期 {len(c)} 点，{self.s_bits.value()} 位，Vref={self.e_vref.value():g} V")
        except (ValueError, ZeroDivisionError) as e:
            self._codes = None
            self.code.setPlainText("")
            self.l_code.setText(str(e))
            return
        self._codes = c
        self.code.setPlainText(src)
        n = [f"{clip} 个点超出 0–{self.e_vref.value():g} V，已限幅。可调整偏置和幅值，例如偏置 {self.e_vref.value() / 2:g} V"] if clip else []
        if self.sig.shape in ("noise", "expr", "multi"):
            n.append("查找表按频率参数取一个周期，非周期信号循环播放时首尾可能不连续")
        rate = f * len(c)
        if rate > 1e6:
            n.append(f"更新率 {fmt(rate, 'Sa/s')} 超过 STM32F1 DAC 的 1 MSa/s 上限，请减少点数")
        self.l_code.setText("；".join(n))

    def _save_code(self) -> None:
        f = ask_save(self, "保存 DAC 代码", self._var() + ".c", "C 源文件 (*.c);;头文件 (*.h)")
        if f:
            open(f, "w", encoding="utf-8").write(self.code.toPlainText())

    def _hw_send(self) -> None:
        c = self.conn.conn()
        if c is None or not c.is_open:
            error(self, "请先在“串口调试助手”中连接 STM32，再在此处选择它。")
            return
        if c.is_sim:
            error(self, "选择的是虚拟设备，不会产生物理输出。")
            return
        if self._codes is None:
            error(self, "当前波形无法生成查找表。")
            return
        from PySide6.QtWidgets import QMessageBox
        lo, hi = self._codes.min(), self._codes.max()
        k = self.e_vref.value() / ((1 << self.s_bits.value()) - 1)
        if QMessageBox.question(self, "确认物理输出", f"将通过 {c.name} 让硬件输出 {lo * k:.3f} V 至 {hi * k:.3f} V 的真实电压。\n已确认负载安全？") != QMessageBox.StandardButton.Yes:
            return
        f = 1 / self.sig.sweep_time if self.sig.shape == "sweep" else self.sig.freq
        cmds = ["DACRUN=0", f"DACN={len(self._codes)}", f"DACF={f * len(self._codes):.0f}"]
        cmds += [f"DACD={i}," + ",".join(str(int(v)) for v in self._codes[i:i + 16]) for i in range(0, len(self._codes), 16)] + ["DACRUN=1"]
        c.send_file(("\n".join(cmds) + "\n").encode(), 128, 0.02)
        log.warning("已向 %s 下发波形并启动物理输出", c.name)

    def _hw_stop(self) -> None:
        c = self.conn.conn()
        if c and c.is_open:
            c.send(b"DACRUN=0\n")

    def save_state(self) -> dict:
        return {"sig": self.sig.to_dict(), "fs": self.e_fs.value(), "dur": self.e_dur.value()}

    def load_state(self, d: dict) -> None:
        if "sig" not in d:
            return
        self._load = True
        s = self.sig = G.Signal.from_dict(d["sig"])
        set_combo(self.c_shape, s.shape)
        for e, v in ((self.e_f, s.freq), (self.e_a, s.amp), (self.e_o, s.offset), (self.e_p, s.phase), (self.e_d, s.duty), (self.e_w, s.width),
                     (self.e_e, s.edge), (self.e_f2, s.f_end), (self.e_st, s.sweep_time), (self.e_n, s.noise), (self.e_fs, d.get("fs", 1e5)), (self.e_dur, d.get("dur", 5e-3))):
            e.set_value(v)
        self.k_log.setChecked(s.log_sweep)
        self.e_x.setText(s.expr)
        self.t_tone.setRowCount(0)
        for t in s.tones:
            self._add_tone(t)
        self._load = False
        self._sync()
        self._changed()
