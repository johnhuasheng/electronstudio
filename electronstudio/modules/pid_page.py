"""PID 调参助手：仿真与联机两种模式，响应叠加对比、指标表、方案管理。"""
from __future__ import annotations

import csv
import time

import numpy as np
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QInputDialog, QLineEdit, QMenu, QMessageBox, QTabWidget

from ..control.pid import PLANTS, PIDParams, simulate, step_metrics
from ..control.session import PidSession, Protocol
from ..control.tune import tune
from ..core import logbus
from ..core.db import db
from ..core.workers import LatestOnly, run_async
from ..ui import theme
from ..ui.charts import Chart
from ..ui.widgets import (ConnCombo, ModulePage, SimBadge, ask_save, button, check, col, combo, dspin, group, label, panel, put, row, set_combo, set_role, spin, table)

log = logbus.get("pid")
SRC = {"sim": "模型仿真", "vdev": "模拟设备", "real": "真实设备"}
HEAD = ["显示", "名称", "来源", "Kp", "Ki", "Kd", "设定值", "超调量 %", "上升 s", "调节 s", "稳态误差", "IAE"]
S = Qt.PenStyle


def num(v, d=4) -> str:
    return "—" if v is None else "0" if abs(v) < 1e-9 else f"{v:.{d}g}"


class PidPage(ModulePage):
    def __init__(self) -> None:
        super().__init__()
        self.runs: list[dict] = []
        self.live: dict | None = None
        self._loading = False
        self.ses = PidSession(self)
        self.ses.changed.connect(self._ses_changed)
        self.ses.alarm.connect(self._alarm)
        self.ses.info.connect(self._info)
        self.job = LatestOnly(self._calc, self._calc_done, lambda m: self._info(m, True))

        # ---- 图表 ----
        self.c_pv, self.c_out = Chart("时间 (s)", "响应", "s", title="阶跃响应"), Chart("时间 (s)", "控制输出", "s", title="控制输出")
        self.c_err = Chart("时间 (s)", "误差", "s", title="误差")
        self.m_pv, self.m_out, self.m_err = Chart("时间 (s)", "测量值", "s", title="实时响应"), Chart("时间 (s)", "控制输出", "s", title="实时输出"), Chart("时间 (s)", "误差", "s", title="实时误差")
        for a, b, c in ((self.c_pv, self.c_err, self.c_out), (self.m_pv, self.m_err, self.m_out)):
            b.setXLink(a)
            c.setXLink(a)
            for w in (a, b):
                w.set_labels(x="")
                w.pi.getAxis("bottom").setStyle(showValues=False)
                w.pi.getAxis("bottom").setHeight(6)
            for w in (a, b, c):
                w.pi.getAxis("left").setWidth(64)
        self.tabs = QTabWidget()
        for t, a, b, c in (("响应对比", self.c_pv, self.c_err, self.c_out), ("实时监控", self.m_pv, self.m_err, self.m_out)):
            w = col(a, b, c, spacing=2)
            for k, n in enumerate((5, 2, 3)):
                w.layout().setStretch(k, n)
            self.tabs.addTab(w, t)
        self.badge = SimBadge()
        self.l_msg = label("", "muted")
        self.l_now = label("", "h2")
        self.setCentralWidget(col(row(self.l_now, None, self.l_msg, self.badge), self.tabs, stretch=1, margins=(6, 6, 6, 4)))

        # ---- 指标表 ----
        self.tbl = table(HEAD)
        self.tbl.setMinimumHeight(90)
        h = self.tbl.horizontalHeader()
        for c, w in ((0, 48), (1, 200)):
            h.setSectionResizeMode(c, h.ResizeMode.Interactive)
            h.resizeSection(c, w)
        self.tbl.setSelectionBehavior(self.tbl.SelectionBehavior.SelectRows)
        self.tbl.itemChanged.connect(self._vis)
        self.l_note = label("误差带用于调节时间；“—”表示记录不足以得出该项指标，悬停可看原因。", "muted")
        self.w_band = combo([("±2%", .02), ("±5%", .05)], self._remetric)
        self.setCorner(Qt.Corner.BottomRightCorner, Qt.DockWidgetArea.RightDockWidgetArea)
        d1 = self.add_dock("多组参数对比", col(row(button("载入选中参数", self.use_run, "edit"), button("重命名", self.rename_run), button("删除选中", self.del_runs, "trash"), button("清空", self.clear_runs),
                                        button("导出 CSV", self.export, "export"), None, "误差带", self.w_band), self.tbl, self.l_note, margins=(6, 4, 6, 4), stretch=1),
                      Qt.DockWidgetArea.BottomDockWidgetArea, "runs")

        # ---- 参数面板 ----
        self.w_kp, self.w_ki, self.w_kd = (dspin(0, 1e6, 0, self._changed, "", .01, 5) for _ in range(3))
        for w in (self.w_kp, self.w_ki, self.w_kd):
            w.setStepType(w.StepType.AdaptiveDecimalStepType)
        self.w_sp = dspin(-1e6, 1e6, 0, self._changed, "", 1, 3)
        self.w_lo, self.w_hi = dspin(-1e6, 1e6, 0, self._changed, "", 1, 2), dspin(-1e6, 1e6, 100, self._changed, "", 1, 2)
        g_pid = group("PID 参数", ("Kp", self.w_kp), ("Ki (1/s)", self.w_ki), ("Kd (s)", self.w_kd), ("设定值", self.w_sp),
                      label("u = Kp·e + Ki·∫e dt − Kd·d(PV)/dt", "muted"),
                      row(button("方案…", self._scheme_menu, "save", tip="保存或载入参数方案"), button("加入对比", self.add_run, "plus", "primary")))
        # 仿真
        self.w_plant = combo([(p.title, k) for k, p in PLANTS.items()], self._plant)
        self.l_plant = label("", "muted", True)
        self.w_dur, self.w_ts = dspin(.1, 1e5, 3, self._changed, " s", 1, 2), dspin(.05, 1e4, 10, self._changed, " ms", 1, 2)
        self.w_noise, self.w_dist, self.w_dt = dspin(0, 1e5, 0, self._changed, "", .1), dspin(-1e5, 1e5, 0, self._changed, "", 1), dspin(0, 1e5, 0, self._changed, " s", .1)
        self.w_df = dspin(0, 10, .1, self._changed, "", .05)
        self.w_df.setToolTip("微分低通时间常数 = 系数 × Kd/Kp，0 表示不滤波")
        self.b_tune = button("按模型自动寻优", self.tune, "gear", tip="以 ITAE 为目标搜索参数，结果只对该仿真模型有效")
        self.p_sim = panel(group("被控对象", self.w_plant, self.l_plant), group("仿真条件", ("时长", self.w_dur), ("采样周期", self.w_ts), ("输出下限", self.w_lo), ("输出上限", self.w_hi), ("微分滤波系数", self.w_df)),
                           group("干扰（可选）", ("测量噪声 σ", self.w_noise), ("输出扰动", self.w_dist), ("扰动时刻", self.w_dt)), self.b_tune, width=290)
        # 联机
        self.w_conn = ConnCombo(["motor"])
        self.w_conn.picked.connect(self._bind)
        self.k_en = check("启用真实设备控制", self._enable, tip="启用后才能向真实设备下发参数和启动")
        self.b_start, self.b_stop = button("启动", self.start, "play", "primary"), button("停止", lambda: self.ses.stop(), "stop", "danger", "始终可用，快捷键 F8")
        self.b_dl, self.b_sp = button("下发 PID", self.download, "send"), button("下发设定值", self.send_sp, "send")
        self.w_lim, self.w_to = dspin(.01, 1e6, 100, self._limits, "", 1, 2), dspin(.2, 30, 1, self._limits, " s", .1, 1)
        self.w_slo, self.w_shi = dspin(-1e6, 1e6, 0, self._limits, "", 1, 2), dspin(-1e6, 1e6, 3000, self._limits, "", 1, 2)
        self.w_plo, self.w_phi = dspin(-1e6, 1e6, -100, self._limits, "", 1, 2), dspin(-1e6, 1e6, 3600, self._limits, "", 1, 2)
        self.w_auto = check("阶跃后自动加入对比", None, True)
        self.w_rec = dspin(.5, 3600, 3, None, " s", 1, 1)
        self.w_win = spin(2, 3600, 10, None, " s")
        self.e: dict[str, QLineEdit] = {}
        names = dict(sp="设定值变量", pv="测量值变量", out="输出变量", run="运行标志变量", c_kp="Kp 命令", c_ki="Ki 命令", c_kd="Kd 命令", c_sp="设定值命令", c_lim="限幅命令", c_run="启动命令", c_stop="停止命令", c_hb="心跳命令")
        for k in names:
            self.e[k] = QLineEdit(getattr(self.ses.proto, k))
            self.e[k].editingFinished.connect(self._proto)
        self.w_eol = combo([("\\n", "\n"), ("\\r\\n", "\r\n"), ("无", "")], self._proto)
        self.p_dev = panel(group("设备", self.w_conn, self.k_en), group("控制", row(self.b_start, self.b_stop), row(self.b_dl, self.b_sp)),
                           group("保护", ("输出限幅", self.w_lim), ("设定值下限", self.w_slo), ("设定值上限", self.w_shi), ("测量值下限", self.w_plo), ("测量值上限", self.w_phi), ("通信超时", self.w_to),
                                 label("超时、越界或输出超过限幅时立即发送停止命令。单片机端也必须实现心跳超时停机。", "muted", True)),
                           group("记录", self.w_auto, ("阶跃记录时长", self.w_rec), ("实时窗口", self.w_win)),
                           group("变量与命令", *[(n, self.e[k]) for k, n in names.items()], ("命令结尾", self.w_eol), label("命令中的 {v} 代表数值；留空表示不发送。", "muted", True)), width=290)
        self.mode = QTabWidget()
        self.mode.addTab(self.p_sim, "仿真")
        self.mode.addTab(self.p_dev, "联机")
        self.mode.currentChanged.connect(self._mode)
        self.add_dock("参数", col(g_pid, self.mode, margins=(6, 6, 6, 6), stretch=1), name="param")
        self.resizeDocks([d1], [210], Qt.Orientation.Vertical)
        self.shortcut("F8", lambda: self.ses.stop())
        self.tm = QTimer(self)
        self.tm.timeout.connect(self._refresh)
        self._plant()
        self._ses_changed()
        self._proto()

    # ---- 仿真 ----
    def params(self) -> PIDParams:
        return PIDParams(self.w_kp.value(), self.w_ki.value(), self.w_kd.value(), self.w_lo.value(), self.w_hi.value(), self.w_df.value())

    def set_pid(self, kp, ki, kd, sp=None) -> None:
        self._loading = True
        for w, v in ((self.w_kp, kp), (self.w_ki, ki), (self.w_kd, kd)):
            w.setValue(v)
        if sp is not None:
            self.w_sp.setValue(sp)
        self._loading = False
        self._changed()

    def _plant(self) -> None:
        s = PLANTS[self.w_plant.currentData()]
        self.l_plant.setText(f"{s.tf}\n{s.note}")
        self._loading = True
        for w, v in ((self.w_dur, s.duration), (self.w_ts, s.ts * 1000), (self.w_lo, s.out_min), (self.w_hi, s.out_max), (self.w_noise, 0), (self.w_dist, 0), (self.w_dt, s.duration / 2)):
            w.setValue(v)
        self._loading = False
        self.set_pid(*s.pid, s.setpoint)

    def _changed(self) -> None:
        if self._loading or not hasattr(self, "mode") or self.mode.currentIndex() != 0:
            return
        self.job.submit(self.w_plant.currentData(), self.params(), self.w_sp.value(), self.w_dur.value(), self.w_ts.value() / 1000, self.w_noise.value(), self.w_dist.value(), self.w_dt.value(), self.w_band.currentData())

    @staticmethod
    def _calc(key, p, sp, dur, ts, noise, dist, dt, band) -> dict:
        r = simulate(key, p, sp, dur, ts, noise, 0, dist, dt)
        s = PLANTS[key]
        k = max(1, len(r.t) // 5000)
        return dict(name=s.title, src="sim", kp=p.kp, ki=p.ki, kd=p.kd, sp=sp, unit=s.unit, t=r.t[::k], pv=r.pv[::k], out=r.out[::k], m=step_metrics(r.t, r.pv, sp, band), on=True)

    def _calc_done(self, r: dict) -> None:
        self.live = r
        self._now(r)
        self._draw()
        self._info("")

    def _now(self, r: dict) -> None:
        m = r["m"]
        self.l_now.setText(f"{SRC[r['src']]}  超调 {num(m.overshoot, 3)}%  上升 {num(m.rise_time, 3)} s  调节 {num(m.settling_time, 3)} s  稳态误差 {num(m.steady_error, 3)} {r['unit']}")
        self.l_now.setToolTip("\n".join(m.notes))

    def tune(self) -> None:
        key = self.w_plant.currentData()
        self.b_tune.setEnabled(False)
        self._info("正在寻优…")

        def done(p):
            self.b_tune.setEnabled(True)
            if self.w_plant.currentData() == key:
                self.set_pid(p.kp, p.ki, p.kd)
                self._info("已填入寻优结果，仅对当前仿真模型有效")

        def fail(m):
            self.b_tune.setEnabled(True)
            self._info(m, True)
        run_async(tune, key, self.params(), self.w_sp.value(), self.w_dur.value(), self.w_ts.value() / 1000, done=done, fail=fail)

    # ---- 对比 ----
    def add_run(self) -> None:
        if self.mode.currentIndex() == 0:
            if self.live:
                self._push(dict(self.live))
        elif not self._capture():
            self._info("还没有可记录的阶跃：请先启动，或在运行中下发新的设定值", True)

    def _push(self, r: dict) -> None:
        n = sum(x["name"].split(" #")[0] == r["name"] for x in self.runs) + 1
        r["name"] = f"{r['name']} #{n}"
        r["on"] = True
        self.runs.append(r)
        self._table()
        self._draw()

    def _capture(self) -> bool:
        s = self.ses.segment()
        if s is None or len(s[0]) < 20:
            return False
        t, pv, out, sp = s
        k = t <= self.w_rec.value()
        t, pv, out = t[k], pv[k], out[k]
        r = dict(name=self.ses.conn.name if self.ses.conn else "设备", src="vdev" if self.ses.sim else "real", kp=self.w_kp.value(), ki=self.w_ki.value(), kd=self.w_kd.value(), sp=sp, unit="",
                 t=t, pv=pv, out=out, m=step_metrics(t, pv, sp, self.w_band.currentData()))
        self.ses.mark = None
        self._now(r)
        self._push(r)
        return True

    def _colors(self, i: int) -> str:
        return theme.ch_colors()[(i + 1) % 16]

    def _table(self) -> None:
        t = self.tbl
        t.blockSignals(True)
        t.setRowCount(len(self.runs))
        for i, r in enumerate(self.runs):
            m = r["m"]
            tip = "\n".join(m.notes)
            put(t, i, 0, "")
            it = t.item(i, 0)
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(Qt.CheckState.Checked if r["on"] else Qt.CheckState.Unchecked)
            for c, v in enumerate([r["name"], SRC[r["src"]], *(num(r[k], 5) for k in ("kp", "ki", "kd", "sp")), num(m.overshoot, 3), num(m.rise_time), num(m.settling_time), num(m.steady_error), num(m.iae)], 1):
                put(t, i, c, v, c > 2, self._colors(i) if c == 1 else None, tip)
        t.blockSignals(False)

    def _vis(self, it) -> None:
        if it.column() == 0 and it.row() < len(self.runs):
            self.runs[it.row()]["on"] = it.checkState() == Qt.CheckState.Checked
            self._draw()

    def _rows(self) -> list[int]:
        return sorted({i.row() for i in self.tbl.selectedIndexes()})

    def use_run(self) -> None:
        k = self._rows()
        if k:
            r = self.runs[k[0]]
            self.set_pid(r["kp"], r["ki"], r["kd"], r["sp"])

    def rename_run(self) -> None:
        k = self._rows()
        if k:
            s, ok = QInputDialog.getText(self, "重命名", "名称", text=self.runs[k[0]]["name"])
            if ok and s.strip():
                self.runs[k[0]]["name"] = s.strip()
                self._table()
                self._draw()

    def del_runs(self) -> None:
        for i in reversed(self._rows()):
            del self.runs[i]
        self._table()
        self._draw()

    def clear_runs(self) -> None:
        self.runs.clear()
        self._table()
        self._draw()

    def _remetric(self) -> None:
        for r in self.runs:
            r["m"] = step_metrics(r["t"], r["pv"], r["sp"], self.w_band.currentData())
        self._table()
        self._changed()

    def _draw(self) -> None:
        for c in (self.c_pv, self.c_err, self.c_out):
            c.drop_all()
        rs = [(self._colors(i), 1, r) for i, r in enumerate(self.runs) if r["on"]]
        if self.mode.currentIndex() == 0 and self.live:
            rs.append((theme.ch_colors()[0], 2, self.live))
        for n, (c, w, r) in enumerate(rs):
            self.c_pv.set(f"设定值{n}", [r["t"][0], r["t"][-1]], [r["sp"]] * 2, color=theme.cur().muted, style=S.DashLine)
        for n, (c, w, r) in enumerate(rs):
            k = r["name"] if w == 1 else "当前"
            self.c_pv.set(f"{k}·{n}", r["t"], r["pv"], color=c, w=w)
            self.c_err.set(f"{k}·{n}", r["t"], r["sp"] - r["pv"], color=c, w=w)
            self.c_out.set(f"{k}·{n}", r["t"], r["out"], color=c, w=w)
        u = {r["unit"] for _, _, r in rs if r["unit"]}
        self.c_pv.set_labels(y="响应" + (f" ({u.pop()})" if len(u) == 1 else ""))

    def export(self, f: str = "") -> None:
        if not self.runs:
            self._info("对比列表为空，请先加入一组", True)
            return
        f = f or ask_save(self, "导出对比数据", "PID对比.csv", "CSV 文件 (*.csv)")
        if not f:
            return
        with open(f, "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.writer(fh)
            w.writerow(HEAD[1:])
            for r in self.runs:
                m = r["m"]
                w.writerow([r["name"], SRC[r["src"]], *(f"{r[k]:.9g}" for k in ("kp", "ki", "kd", "sp")), *("" if v is None else f"{v:.6g}" for v in (m.overshoot, m.rise_time, m.settling_time, m.steady_error, m.iae))])
            w.writerow([])
            w.writerow([h for r in self.runs for h in (f"{r['name']} t(s)", "PV", "输出")])
            for i in range(max(len(r["t"]) for r in self.runs)):
                w.writerow([x for r in self.runs for x in ((f"{r['t'][i]:.6g}", f"{r['pv'][i]:.9g}", f"{r['out'][i]:.9g}") if i < len(r["t"]) else ("", "", ""))])
        log.info("PID 对比数据已导出：%s", f)

    # ---- 方案 ----
    def _scheme_menu(self) -> None:
        m = QMenu(self)
        m.addAction("保存当前参数…").triggered.connect(lambda *_: self.save_scheme())
        docs = db().list("pid")
        if docs:
            m.addSeparator()
            d = QMenu("删除", m)
            for x in docs[:30]:
                b = x["body"]
                m.addAction(f"{x['name']}    Kp={b['kp']:g} Ki={b['ki']:g} Kd={b['kd']:g}").triggered.connect(lambda _=0, b=b: self.load_scheme(b))
                d.addAction(x["name"]).triggered.connect(lambda _=0, i=x["id"]: db().delete(i))
            m.addSeparator()
            m.addMenu(d)
        m.exec(self.cursor().pos())

    def save_scheme(self, name: str = "") -> None:
        if not name:
            name, ok = QInputDialog.getText(self, "保存方案", "方案名称", text=time.strftime("方案 %m-%d %H:%M"))
            if not ok or not name.strip():
                return
        sim = self.mode.currentIndex() == 0
        db().save("pid", name.strip(), dict(kp=self.w_kp.value(), ki=self.w_ki.value(), kd=self.w_kd.value(), sp=self.w_sp.value(), plant=self.w_plant.currentData() if sim else ""), sim or self.ses.sim)
        self._info("方案已保存")

    def load_scheme(self, b: dict) -> None:
        if b.get("plant") and self.mode.currentIndex() == 0:
            set_combo(self.w_plant, b["plant"])
        self.set_pid(b["kp"], b["ki"], b["kd"], b["sp"])

    # ---- 联机 ----
    def _mode(self, i: int) -> None:
        if i == 0 and self.ses.running:
            self.ses.stop("切换到仿真")
        self.tabs.setCurrentIndex(i)
        self.tm.start(50) if i else self.tm.stop()
        self._ses_changed()
        self._changed()
        self._draw()

    def _bind(self, c) -> None:
        self.ses.bind(c)
        self.k_en.setChecked(False)

    def _enable(self, on: bool) -> None:
        if on and not self.ses.sim:
            t = f"启用后可以向真实设备下发参数并启动执行机构。\n输出限幅 {self.w_lim.value():g}，设定值范围 {self.w_slo.value():g} 至 {self.w_shi.value():g}。\n请确认机械固定可靠、人员远离，并能随时断电。是否启用？"
            if QMessageBox.question(self, "启用真实设备控制", t) != QMessageBox.StandardButton.Yes:
                self.k_en.setChecked(False)
                return
        if not on and self.ses.running and not self.ses.sim:
            self.ses.stop("已取消启用")
        self.ses.enabled = on
        self._ses_changed()

    def _limits(self) -> None:
        l = self.ses.lim
        if self.w_slo.value() >= self.w_shi.value() or self.w_plo.value() >= self.w_phi.value():
            self._info("下限必须小于上限，修改未生效", True)
            return
        l.out, l.timeout, l.sp_lo, l.sp_hi, l.pv_lo, l.pv_hi = (w.value() for w in (self.w_lim, self.w_to, self.w_slo, self.w_shi, self.w_plo, self.w_phi))
        if self.ses.running:
            self.ses._send(self.ses.proto.cmd("lim", l.out))

    def _proto(self) -> None:
        p = Protocol.load({**{k: w.text().strip() for k, w in self.e.items()}, "eol": self.w_eol.currentData()})
        try:
            for k in ("kp", "ki", "kd", "sp", "lim"):
                p.cmd(k, 1.0)
        except ValueError as e:
            self._info(str(e), True)
            return
        self.ses.proto = p

    def _try(self, f, *a) -> bool:
        try:
            f(*a)
            return True
        except ValueError as e:
            self._info(str(e), True)
            return False

    def start(self) -> None:
        self._limits()
        if self.ses.running:
            self._info("已在运行；修改参数后请点击“下发 PID”", True)
            return
        self._try(self.ses.start, self.w_kp.value(), self.w_ki.value(), self.w_kd.value(), self.w_sp.value())

    def download(self) -> None:
        self._try(self.ses.download, self.w_kp.value(), self.w_ki.value(), self.w_kd.value())

    def send_sp(self) -> None:
        self._try(self.ses.set_sp, self.w_sp.value())

    def _ses_changed(self) -> None:
        s = self.ses
        dev = self.mode.currentIndex() == 1
        self.badge.set((s.sim if s.online else None) if dev else True, "仿真" if not dev else None)
        self.k_en.setEnabled(s.online and not s.sim)
        if self.k_en.isChecked() and not s.enabled:
            self.k_en.setChecked(False)
        ok = s.can_control()
        for w in (self.b_start, self.b_dl, self.b_sp):
            w.setEnabled(ok)
        self.b_start.setText("运行中" if s.running else "启动")
        self.b_stop.setEnabled(s.online)

    def _alarm(self, m: str) -> None:
        log.warning("PID 保护：%s", m)
        self._info(m, True)

    def _info(self, m: str, bad: bool = False) -> None:
        self.l_msg.setText(m)
        set_role(self.l_msg, "err" if bad else "muted")

    def _refresh(self) -> None:
        s = self.ses
        if s.running and self.w_auto.isChecked() and s.mark is not None and s.log and s.log[-1][0] - s.log[s.mark][0] >= self.w_rec.value():
            self._capture()
        if not self.isVisible() or not s.log or self.tabs.currentIndex() != 1:
            return
        W = self.w_win.value()
        n = len(s.log)
        i = n
        te = s.log[-1][0]
        lo = 0
        while lo < i:                              # 二分查找窗口起点
            m = (lo + i) // 2
            if s.log[m][0] < te - W:
                lo = m + 1
            else:
                i = m
        t, sp, pv, out = s.arrays(lo)
        c = theme.ch_colors()
        self.m_pv.set("设定值", t, sp, color=theme.cur().muted, style=S.DashLine)
        self.m_pv.set("测量值", t, pv, color=c[0])
        self.m_err.set("误差", t, sp - pv, color=c[2])
        self.m_out.set("输出", t, out, color=c[1])
        self.m_pv.setXRange(te - W, te, padding=0)
        if s.running:
            g = s.last.get
            self.l_now.setText(f"{SRC['vdev' if s.sim else 'real']}运行中  设定 {num(g(s.proto.sp))}  测量 {num(g(s.proto.pv))}  输出 {num(g(s.proto.out))}")

    # ---- 生命周期 ----
    def on_theme(self) -> None:
        self._table()
        self._draw()

    def save_state(self) -> dict:
        return dict(plant=self.w_plant.currentData(), mode=self.mode.currentIndex(), pid=[w.value() for w in (self.w_kp, self.w_ki, self.w_kd, self.w_sp)], proto=self.ses.proto.dump(),
                    lim=[w.value() for w in (self.w_lim, self.w_to, self.w_slo, self.w_shi, self.w_plo, self.w_phi)],
                    sim=[w.value() for w in (self.w_dur, self.w_ts, self.w_lo, self.w_hi, self.w_df, self.w_noise, self.w_dist, self.w_dt)],
                    runs=[{**{k: r[k] for k in ("name", "src", "kp", "ki", "kd", "sp", "unit", "on")}, **{k: np.asarray(r[k])[::max(1, len(r["t"]) // 1000)].tolist() for k in ("t", "pv", "out")}} for r in self.runs[-20:]])

    def load_state(self, d: dict) -> None:
        if not d:
            return
        set_combo(self.w_plant, d.get("plant", "motor"))
        self._loading = True
        for ws, k in (((self.w_dur, self.w_ts, self.w_lo, self.w_hi, self.w_df, self.w_noise, self.w_dist, self.w_dt), "sim"), ((self.w_lim, self.w_to, self.w_slo, self.w_shi, self.w_plo, self.w_phi), "lim")):
            for w, v in zip(ws, d.get(k, [])):
                w.setValue(v)
        self._loading = False
        if d.get("pid"):
            self.set_pid(*d["pid"])
        for k, v in d.get("proto", {}).items():
            if k in self.e:
                self.e[k].setText(v)
        set_combo(self.w_eol, d.get("proto", {}).get("eol", "\n"))
        self._proto()
        self._limits()
        self.runs = [{**r, **{k: np.array(r[k], float) for k in ("t", "pv", "out")}} for r in d.get("runs", [])]
        self._remetric()
        self.mode.setCurrentIndex(d.get("mode", 0))

    def shutdown(self) -> None:
        self.ses.bind(None)
        self.ses.shutdown()
        self.tm.stop()
