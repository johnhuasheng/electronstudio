"""FFT 频谱分析仪：时域与频域同步显示、谐波分析、瀑布图、时频分析。"""
from __future__ import annotations

import time

import numpy as np
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QFrame, QHBoxLayout, QSplitter, QTabWidget, QVBoxLayout, QWidget

from ..core import logbus
from ..core.units import fmt
from ..core.workers import LatestOnly, run_async
from ..dsp import spectrum as S
from ..io import datafile
from ..scope.engine import engine
from ..ui import theme
from ..ui.icons import icon
from ..ui.charts import Chart, ImageChart, subsample
from ..ui.widgets import (ModulePage, SimBadge, UnitEdit, ask_open, button, check, combo, error, group, label, panel, put, row, set_combo,
                          spin, table)

log = logbus.get("fft")
NFFT = [256, 512, 1024, 2048, 4096, 8192, 16384, 32768, 65536, 131072]
YMODES = [("幅值（线性，峰值）", "lin"), ("幅值 dBV（有效值）", "dbv"), ("相对最大值 dB", "dbc"), ("功率谱密度 V²/Hz", "psd"),
          ("功率谱密度 dBV²/Hz", "psddb"), ("相位 °", "phase")]


def _job(gen, x, fs, win, two, detrend, zp, orders, hint, want_h):
    s = S.spectrum(x, fs, win, two, detrend, x.size * zp if zp > 1 else 0)
    h = S.analyze_harmonics(x, fs, win, orders, hint) if want_h else None
    return gen, x, s, h


class Metric(QFrame):
    """指标卡。"""

    def __init__(self, name: str, tip: str = ""):
        super().__init__()
        self.setObjectName("card")
        self.setToolTip(tip)
        l = QVBoxLayout(self)
        l.setContentsMargins(10, 5, 10, 6)
        l.setSpacing(0)
        l.addWidget(label(name, "muted"))
        self.v = label("—", select=True)
        self.v.setFont(theme.mono(12))
        l.addWidget(self.v)

    def set(self, s: str) -> None:
        self.v.setText(s)


class SpectrumPage(ModulePage):
    def __init__(self) -> None:
        super().__init__()
        self.eng = engine()
        self._file: datafile.Waveform | None = None
        self._gen = 0
        self._avg = None
        self._avg_n = 0
        self._peak = None
        self._last = None
        self._visible = False
        self._last_total = -1
        self._wf: np.ndarray | None = None
        self._job = LatestOnly(_job, self._show, self._failed)

        self.p_time = Chart("时间 (ms)", "幅值", "ms", "V", "时域波形")
        self.p_freq = Chart("频率 (Hz)", "幅值", "Hz", "V", "频谱")
        self.p_fall = ImageChart("频率 (Hz)", "时间 (s)", "Hz", "s", "瀑布图")
        self.p_fall.pi.invertY(False)
        self.p_fall.pi.setXLink(self.p_freq.pi)
        self.split = QSplitter(Qt.Orientation.Vertical)
        for w, k in ((self.p_time, 2), (self.p_freq, 4), (self.p_fall, 2)):
            w.setMinimumHeight(90)
            self.split.addWidget(w)
            self.split.setStretchFactor(self.split.count() - 1, k)
        self.split.setSizes([170, 330, 170])
        live = QWidget()
        l = QVBoxLayout(live)
        l.setContentsMargins(0, 4, 0, 0)
        l.setSpacing(4)
        self.m = {k: Metric(n, t) for k, n, t in (
            ("f0", "基波频率", "由正弦拟合得到，精度高于谱线间隔"), ("a0", "基波幅值", "峰值；有效值 = 峰值/√2"),
            ("thd", "总谐波失真 THD", "√(ΣV_h²)/V₁，h 从 2 到所设次数"), ("snr", "信噪比 SNR", "基波功率 / 残差功率，不含谐波"),
            ("sinad", "SINAD / ENOB", "含谐波与噪声的信纳比及等效位数"), ("sfdr", "SFDR", "基波与最大杂散之比"), ("df", "频率分辨率", "Δf = fs/N；补零不会提高分辨率"))}
        mh = QHBoxLayout()
        mh.setSpacing(6)
        for w in self.m.values():
            mh.addWidget(w, 1)
        l.addLayout(mh)
        l.addWidget(self.split, 1)
        self.l_note = label("", "warn", True)
        l.addWidget(self.l_note)

        self.p_tf = ImageChart("时间 (s)", "频率 (Hz)", "s", "Hz", "时频分析")
        self.c_tfw = combo([(f"{n} 点", n) for n in (64, 128, 256, 512, 1024, 2048, 4096)], None, 512)
        self.c_ovl = combo([("50 %", .5), ("75 %", .75), ("87.5 %", .875)], None, .75)
        self.c_tflen = combo([("最近 5 万点", 50_000), ("最近 20 万点", 200_000), ("最近 100 万点", 1_000_000)], None, 200_000)
        self.l_tf = label("对存储中的一段数据做短时傅里叶变换（STFT），观察频率随时间的变化。", "muted", True)
        tf = QWidget()
        l = QVBoxLayout(tf)
        l.setContentsMargins(0, 6, 0, 0)
        l.addWidget(row("窗长", self.c_tfw, "重叠", self.c_ovl, "数据", self.c_tflen, button("分析", self._stft, "play", "primary"), self.l_tf, stretch=7))
        l.addWidget(self.p_tf, 1)
        self.tabs = QTabWidget()
        self.tabs.addTab(live, "实时频谱")
        self.tabs.addTab(tf, "时频分析")
        c = QWidget()
        l = QVBoxLayout(c)
        l.setContentsMargins(6, 6, 6, 4)
        l.addWidget(self._top())
        l.addWidget(self.tabs, 1)
        self.setCentralWidget(c)
        a = self.add_dock("频谱设置", self._panel(), name="set")
        self.t_h = table(["次数", "频率", "幅值(峰值)", "占基波", "相对基波", "说明"])
        self.t_h.setFont(theme.mono(9))
        b = self.add_dock("谐波表", self.t_h, Qt.DockWidgetArea.RightDockWidgetArea, "harm")
        self.tabifyDockWidget(a, b)
        a.raise_()
        self.setTabPosition(Qt.DockWidgetArea.RightDockWidgetArea, QTabWidget.TabPosition.North)
        self.resizeDocks([a], [330], Qt.Orientation.Horizontal)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.eng.configured.connect(self._chans)
        self.eng.stateChanged.connect(self._state)
        self.c_src.setMinimumContentsLength(15)
        self._chans()
        self._axes()
        self._state(self.eng.state)

    def _top(self) -> QWidget:
        self.b_run = button("开始采集", self._run, "play", "primary")
        self.c_src = combo([("实时（同示波器）", "eng"), ("文件", "file")], self._src)
        self.c_ch = combo([], self._reset)
        self.badge = SimBadge()
        self.l_src = label("", "muted")
        return row(self.b_run, self.c_src, self.c_ch, button("打开文件…", self._open, "open"), self.l_src, None, self.badge)

    def _panel(self) -> QWidget:
        r = self._reset
        self.c_n = combo([(f"{n}", n) for n in NFFT], r, 4096)
        self.c_win = combo([(v, k) for k, v in S.WINDOWS.items()], r, "hann")
        self.l_win = label("", "muted", True)
        self.c_zp = combo([("不补零", 1), ("×2", 2), ("×4", 4), ("×8", 8)], r, 1)
        self.k_dc = check("去除直流", lambda _: r(), True)
        self.c_side = combo([("单边谱", False), ("双边谱", True)], r, False)
        self.c_y = combo(YMODES, self._axes, "dbv")
        self.c_x = combo([("线性频率", False), ("对数频率", True)], self._axes, False)
        self.c_avg = combo([("无", "none"), ("线性平均", "lin"), ("指数平均", "exp")], r, "none")
        self.s_avg = spin(2, 1000, 16, r, " 次")
        self.k_peak = check("峰值保持", lambda _: r())
        self.k_time, self.k_fall = check("时域波形", self.p_time.setVisible, True), check("瀑布图", self.p_fall.setVisible, True)
        self.s_ord = spin(2, 50, 10, r, " 次")
        self.e_hint = UnitEdit(0, "Hz", 0, 1e9, r)
        self.e_hint.setToolTip("0 表示自动取最强谱线；有强干扰时可指定基波大致频率")
        self.s_lo, self.s_hi = spin(-240, 100, -120, None, " dB"), spin(-200, 200, 0, None, " dB")
        self.e_f = UnitEdit(1000, "Hz", 0, 1e12, self._alias)
        self.l_alias = label("", "muted", True)
        return panel(group("变换", ("点数 N", self.c_n), ("窗函数", self.c_win), self.l_win, ("补零", self.c_zp), ("频谱", self.c_side), self.k_dc),
                     group("显示", ("纵轴", self.c_y), ("横轴", self.c_x), row(self.k_time, self.k_fall, self.k_peak, None)),
                     group("平均", ("方式", self.c_avg), ("次数", self.s_avg)),
                     group("谐波分析", ("最高次数", self.s_ord), ("基波提示", self.e_hint)),
                     group("瀑布图色阶", ("下限", self.s_lo), ("上限", self.s_hi)),
                     group("混叠检查：真实频率 → 显示位置", ("真实频率", self.e_f), self.l_alias), width=300)

    # ---- 数据 ----
    def _chans(self) -> None:
        cur = max(0, self.c_ch.currentIndex())
        self.c_ch.blockSignals(True)
        self.c_ch.clear()
        names = self._file.names if self._is_file() and self._file else [c.name for c in self.eng.channels]
        for i, n in enumerate(names):
            self.c_ch.addItem(n, i)
        self.c_ch.setCurrentIndex(min(cur, len(names) - 1))
        self.c_ch.blockSignals(False)
        self._reset()

    def _is_file(self) -> bool:
        return self.c_src.currentData() == "file"

    def _src(self) -> None:
        if self._is_file() and self._file is None:
            self._open()
        self._chans()
        self._state(self.eng.state)

    def _open(self) -> None:
        f = ask_open(self, "打开波形文件", "波形文件 (*.csv *.txt *.xlsx *.wav *.npy *.npz *.mat);;所有文件 (*)")
        if f:
            run_async(datafile.load_waveform, f, done=self._loaded, fail=lambda m: error(self, "读取失败：" + m))

    def _loaded(self, w: datafile.Waveform) -> None:
        self._file = w
        set_combo(self.c_src, "file")
        self._chans()
        self._state(self.eng.state)
        self._submit()

    def _run(self) -> None:
        if self._is_file():
            self._submit()
            return
        if self.eng.source is None:
            self.main.open_page("scope")
            return
        self.eng.stop() if self.eng.running else self.eng.run()

    def _state(self, s: str) -> None:
        on = s != "stop" and not self._is_file()
        self.b_run.setText("重新分析" if self._is_file() else "停止采集" if on else "开始采集")
        self.b_run.setProperty("kind", "danger" if on else "primary")
        ic = "stop" if on and not self._is_file() else "play"
        self.b_run.setProperty("ic", ic)
        self.b_run.setIcon(icon(ic, "#ffffff"))
        self.b_run.style().unpolish(self.b_run)
        self.b_run.style().polish(self.b_run)
        self._badge()
        if self._visible:
            self.timer.start(66)

    def _badge(self) -> None:
        if self._is_file():
            self.badge.set(bool(self._file and self._file.simulated), None if self._file and self._file.simulated else "文件数据")
        else:
            self.badge.set(self.eng.is_sim, "模拟数据" if self.eng.is_sim else "文件数据" if self.eng.source_text.startswith("文件") else "实测数据")

    def _reset(self) -> None:
        if not hasattr(self, "l_alias"):
            return
        self._gen += 1
        self._avg, self._avg_n, self._peak, self._wf = None, 0, None, None
        self._last_total = -1
        i = S.window_info(self.c_win.currentData())
        self.l_win.setText("　".join(f"{k} {v:.3f}" for k, v in i.items()))
        self._alias()
        self._badge()
        if self._is_file():
            self._submit()

    def _fs(self) -> tuple[float, bool]:
        return (self._file.fs, self._file.time_ok) if self._is_file() and self._file else (self.eng.fs, self.eng.time_ok)

    def _data(self, n: int) -> np.ndarray | None:
        k = max(0, self.c_ch.currentIndex())
        if self._is_file():
            if self._file is None:
                return None
            return np.asarray(self._file.data[k][:n], float)
        if k >= len(self.eng.channels):
            return None
        _, d = self.eng.ring.latest(n)
        return self.eng.channels[k].convert(d[k]).astype(float)

    def _tick(self) -> None:
        if self._is_file() or self.tabs.currentIndex() != 0:
            return
        t = self.eng.ring.total
        if t != self._last_total:
            self._last_total = t
            self._submit()

    def _submit(self) -> None:
        n = self.c_n.currentData()
        fs, ok = self._fs()
        x = self._data(n)
        if not ok:
            self.l_note.setText("时间轴未标定（采样率未知或不均匀），无法做频谱分析。请在示波器信号源中填写 ADC 采样率。")
            self._clear()
            return
        if x is None or x.size < min(n, 64) or (x.size < n and not self._is_file()):
            have = 0 if x is None else x.size
            self.l_note.setText(f"等待数据：{have} / {n} 点（约需 {fmt(n / fs, 's', 3)}）")
            return
        self._job.submit(self._gen, x, fs, self.c_win.currentData(), self.c_side.currentData(), self.k_dc.isChecked(), self.c_zp.currentData(),
                         self.s_ord.value(), self.e_hint.value(), True)

    def _clear(self) -> None:
        for m in self.m.values():
            m.set("—")
        self.p_freq.drop_all()
        self.t_h.setRowCount(0)

    def _failed(self, m: str) -> None:
        self.l_note.setText(m)
        self._clear()

    # ---- 显示 ----
    def _show(self, r) -> None:
        gen, x, s, h = r
        if gen != self._gen:
            return
        self._last = (x, s)
        p = s.psd
        mode = self.c_avg.currentData()
        if mode != "none":                       # 按功率平均，相位不参与
            if self._avg is None or self._avg.shape != p.shape:
                self._avg, self._avg_n = p.copy(), 1
            else:
                self._avg_n += 1
                k = 1 / min(self._avg_n, self.s_avg.value()) if mode == "lin" else 2 / (self.s_avg.value() + 1)
                self._avg += (p - self._avg) * k
        if self.k_peak.isChecked():
            self._peak = p.copy() if self._peak is None or self._peak.shape != p.shape else np.maximum(self._peak, p)
        t = np.arange(x.size) / s.fs * 1e3
        c = self.eng.channels[self.c_ch.currentIndex()].color if not self._is_file() and self.c_ch.currentIndex() < len(self.eng.channels) else theme.ch_colors()[0]
        tx, ty = subsample(t, x)
        self.p_time.curve("时域").es_color = c
        self.p_time._apply(self.p_time.curves["时域"], c)
        self.p_time.set("时域", tx, ty)
        self.p_time.pi.setXRange(0, t[-1], padding=0)
        self._draw_freq()
        self._draw_fall(s)
        self._metrics(s, h)

    def _y(self, s, psd) -> np.ndarray:
        """由 PSD 换算到所选纵轴；与直接用幅度谱等价（见 dsp/spectrum.py 归一化约定）。"""
        w = S.window(s.window, s.n)
        amp2 = psd * s.fs * (w * w).sum() / w.sum() ** 2
        k = np.full(amp2.size, 2.0)
        if s.two_sided:
            k[:] = 1.0
        else:
            k[0] = 1.0
            if s.f[-1] == s.fs / 2:
                k[-1] = 1.0
        amp = np.sqrt(amp2 * k)                  # 峰值
        m = self.c_y.currentData()
        if m == "lin":
            return amp
        if m == "dbv":
            rms = np.sqrt(amp2)
            return S.to_db(rms)
        if m == "dbc":
            return S.to_db(amp, max(amp.max(), 1e-30))
        return psd if m == "psd" else np.maximum(10 * np.log10(np.maximum(psd, 1e-30)), -240)

    def _axes(self) -> None:
        if not hasattr(self, "l_alias"):
            return
        m = self.c_y.currentData()
        u = {"lin": "V", "dbv": "dB", "dbc": "dB", "psd": "V²/Hz", "psddb": "dB", "phase": "°"}[m]
        self.p_freq.yunit = u
        self.p_freq.set_labels(y=self.c_y.currentText())
        lg = self.c_x.currentData() and not self.c_side.currentData()
        self.p_freq.set_log(lg)
        self.p_fall.setVisible(self.k_fall.isChecked() and not lg)
        self.p_freq.pi.enableAutoRange()
        if self._last:
            self._draw_freq()

    def _draw_freq(self) -> None:
        if not self._last:
            return
        _, s = self._last
        ch = self.p_freq
        if self.c_y.currentData() == "phase":
            ch.drop("峰值保持")
            ch.set("频谱", s.f, s.phase, color=theme.ch_colors()[1], line=False, symbol="o", size=4) if "频谱" not in ch.curves or ch.curves["频谱"].es_sym else (
                ch.drop("频谱"), ch.set("频谱", s.f, s.phase, color=theme.ch_colors()[1], line=False, symbol="o", size=4))
            ch.pi.setYRange(-180, 180)
            return
        if "频谱" in ch.curves and ch.curves["频谱"].es_sym:
            ch.drop("频谱")
        k = slice(1, None) if ch.logx else slice(None)
        if self._peak is not None and self.k_peak.isChecked() and self._peak.shape == s.f.shape:
            fx, fy = subsample(s.f[k], self._y(s, self._peak)[k])
            ch.set("峰值保持", fx, fy, color=theme.ch_colors()[4])
        else:
            ch.drop("峰值保持")
        use = self._avg if self._avg is not None and self.c_avg.currentData() != "none" and self._avg.shape == s.f.shape else s.psd
        fx, fy = subsample(s.f[k], self._y(s, use)[k])
        ch.set("频谱", fx, fy, color=theme.ch_colors()[1])
        if not ch.logx:
            ch.pi.setXRange(s.f[0], s.f[-1], padding=0)

    def _draw_fall(self, s) -> None:
        if not self.p_fall.isVisible():
            return
        w = S.window(s.window, s.n)
        a = np.sqrt(s.psd * s.fs * (w * w).sum()) / w.sum()
        db = S.to_db(a)
        if db.size > 1024:
            k = db.size // 1024
            db = db[: db.size // k * k].reshape(-1, k).max(axis=1)
        if self._wf is None or self._wf.shape[1] != db.size:
            self._wf = np.full((160, db.size), -240.0, np.float32)
            self._wt = [time.monotonic()]
        self._wf[:-1] = self._wf[1:]
        self._wf[-1] = db
        self._wt = (self._wt + [time.monotonic()])[-160:]
        dt = (self._wt[-1] - self._wt[0]) / max(1, len(self._wt) - 1)
        lo, hi = self.s_lo.value(), self.s_hi.value()
        self.p_fall.show_image(self._wf, s.f[0], s.f[-1], -160 * dt, 0, lo, max(hi, lo + 1))
        self.p_fall.pi.setYRange(-160 * dt, 0, padding=0)

    def _metrics(self, s, h) -> None:
        m = self.m
        m["df"].set(fmt(s.fs / s.n, "Hz"))
        nt = []
        u = self.eng.channels[self.c_ch.currentIndex()].unit if not self._is_file() and 0 <= self.c_ch.currentIndex() < len(self.eng.channels) else "V"
        if h is None or not h.ok:
            for k in ("f0", "a0", "thd", "snr", "sinad", "sfdr"):
                m[k].set("—")
            self.t_h.setRowCount(0)
            nt.append("谐波指标不可用：" + (h.reason if h else ""))
        else:
            m["f0"].set(fmt(h.f0, "Hz", 6))
            m["a0"].set(fmt(h.a0, u))
            m["thd"].set("—" if h.thd is None else f"{h.thd:.3f} %" + (f" / {h.thd_db:.1f} dB" if h.thd_db is not None and h.thd_db > -200 else ""))
            m["snr"].set("—" if h.snr is None else ">120 dB" if h.snr > 120 else f"{h.snr:.1f} dB")
            m["sinad"].set("—" if h.sinad is None else ">120 dB" if h.sinad > 120 else f"{h.sinad:.1f} dB / {h.enob:.1f} 位")
            m["sfdr"].set("—" if h.sfdr is None else f"{h.sfdr:.1f} dB")
            self.t_h.setRowCount(len(h.harmonics))
            for i, x in enumerate(h.harmonics):
                for j, v in enumerate((x.order, fmt(x.freq, "Hz", 5), fmt(x.amp, u) if x.amp is not None else "—", f"{x.percent:.3f} %" if x.percent is not None else "—",
                                       f"{x.rel_db:.1f} dB" if x.rel_db is not None else "—", x.note)):
                    put(self.t_h, i, j, v, 0 < j < 5)
            nt += [n for n in h.notes if "抗混叠" not in n]
        if self._is_file() and s.n < self.c_n.currentData():
            nt.append(f"文件只有 {s.n} 点，已按实际点数分析")
        if self._avg is not None and self.c_avg.currentData() != "none":
            nt.append(f"已平均 {self._avg_n} 次")
        self.l_note.setText("；".join(nt))

    def _alias(self) -> None:
        fs, _ = self._fs()
        f = self.e_f.value()
        a = S.alias_of(f, fs)
        self.l_alias.setText(f"采样率 {fmt(fs, 'Sa/s')}，奈奎斯特频率 {fmt(fs / 2, 'Hz')}。\n" +
                             (f"{fmt(f, 'Hz')} 在带内，显示位置正确。" if f <= fs / 2 else f"{fmt(f, 'Hz')} 会混叠，显示在 {fmt(a, 'Hz')} 处。"))

    def _stft(self) -> None:
        n = self.c_tflen.currentData()
        fs, ok = self._fs()
        x = self._data(n)
        if not ok or x is None or x.size < self.c_tfw.currentData():
            self.l_tf.setText("数据不足或采样率未知，无法分析。")
            return
        self.l_tf.setText("计算中…")
        run_async(S.stft, x - np.nanmean(x), fs, self.c_win.currentData(), self.c_tfw.currentData(), self.c_ovl.currentData(),
                  done=self._tf_done, fail=self.l_tf.setText)

    def _tf_done(self, r) -> None:
        t, f, A = r
        db = S.to_db(A)
        hi = float(db.max())
        self.p_tf.show_image(db.astype(np.float32), t[0], t[-1], f[0], f[-1], hi - 80, hi)
        self.p_tf.pi.setXRange(t[0], t[-1], padding=0)
        self.p_tf.pi.setYRange(f[0], f[-1], padding=0)
        self.l_tf.setText(f"时间分辨率约 {fmt(self.c_tfw.currentData() / self._fs()[0], 's', 3)}，频率分辨率 {fmt(f[1], 'Hz', 3)}；色阶范围 {hi - 80:.0f} 至 {round(hi) or 0} dB")

    # ---- 状态 ----
    def on_shown(self, v: bool) -> None:
        self._visible = v
        self.timer.start(66) if v else self.timer.stop()
        if v:
            self._badge()

    def on_theme(self) -> None:
        self._last_total = -1

    def save_state(self) -> dict:
        return {k: getattr(self, k).currentData() for k in ("c_n", "c_win", "c_zp", "c_side", "c_y", "c_x", "c_avg")} | {
            "fall": self.k_fall.isChecked(), "time": self.k_time.isChecked(), "ord": self.s_ord.value()}

    def load_state(self, d: dict) -> None:
        for k, v in d.items():
            if k.startswith("c_"):
                set_combo(getattr(self, k), v)
        self.k_fall.setChecked(d.get("fall", True))
        self.k_time.setChecked(d.get("time", True))
        self.s_ord.setValue(d.get("ord", 10))

    def shutdown(self) -> None:
        self.timer.stop()
        self.eng.configured.disconnect(self._chans)
        self.eng.stateChanged.disconnect(self._state)
