"""传感器标定：数据表（手动、串口采集、Excel 导入）、拟合、静态特性指标与图形。"""
from __future__ import annotations

import csv
import time

import numpy as np
from PySide6.QtCore import QSignalBlocker, Qt, QTimer
from PySide6.QtGui import QBrush, QColor, QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFormLayout, QGridLayout, QInputDialog, QLineEdit, QMenu, QMessageBox, QPlainTextEdit, QProgressBar, QScrollArea, QSplitter,
                               QTableWidget, QTableWidgetItem, QTabWidget, QWidget)

from ..calib import fileio
from ..calib.collect import Collector, Reading
from ..calib.core import DOWN, UP, Dataset, Options, Result, analyze, c_code, histogram, poly_tex, r2_text, zero_drift
from ..core import logbus
from ..core.db import db
from ..ui import theme
from ..ui.charts import Chart
from ..ui.mathview import MathView
from ..ui.widgets import ConnCombo, ModulePage, SimBadge, ask_open, ask_save, button, check, col, combo, dspin, error, group, label, panel, put, row, set_combo, set_role, spin, table

log = logbus.get("calib")
FILT_IN = "数据表 (*.xlsx *.csv *.txt);;所有文件 (*)"
SRC = Qt.ItemDataRole.UserRole            # 单元格来源：man / imp / dev / sim
SRC_TEXT = {"man": "手动输入", "imp": "文件导入", "dev": "真实设备采集", "sim": "模拟数据"}
S = Qt.PenStyle


class CalibPage(ModulePage):
    def __init__(self) -> None:
        super().__init__()
        self.r: Result | None = None
        self.drift: dict | None = None
        self.zt: list[float] = []
        self.zy: list[float] = []
        self.z_sim = False
        self.auto: list[tuple[int, int]] | None = None
        self.col_ = Collector(self)
        self.col_.done.connect(self._got)
        self.col_.failed.connect(self._col_fail)
        self.col_.value.connect(self._live)
        self.col_.progress.connect(lambda a, b: (self.bar.setMaximum(b), self.bar.setValue(a)))

        # ---- 数据表 ----
        self.t = QTableWidget(0, 0)
        self.t.verticalHeader().setDefaultSectionSize(26)
        self.t.itemChanged.connect(self._cell)
        self.t.currentCellChanged.connect(lambda *_: self._target())
        for k, f in (("Ctrl+V", self.paste), ("Ctrl+C", self.copy_cells), ("Delete", self.clear_cells)):
            s = QShortcut(QKeySequence(k), self.t)
            s.setContext(Qt.ShortcutContext.WidgetShortcut)
            s.activated.connect(f)
        m = QMenu(self)
        for n, f in (("生成等间隔标定点…", self.gen_points), ("增加一个标定点", self.add_row), ("删除所选行", self.del_rows), (None, None), ("增加一次循环（正 + 反行程）", lambda: self.set_cycles(self.w_cyc.value() + 1)),
                     (None, None), ("清空读数", self.clear_all)):
            m.addAction(n).triggered.connect(lambda _=0, f=f: f()) if n else m.addSeparator()
        be = button("编辑表格", None, "grid")
        be.setMenu(m)
        self.w_cyc = spin(1, 20, 2, lambda: self.set_cycles(self.w_cyc.value()))
        self.k_down = check("含反行程", lambda *_: self.set_cycles(self.w_cyc.value()), True)
        self.badge = SimBadge()
        left = col(row(button("导入", self.load_file, "open", tip="Excel 或 CSV"), button("导出", self.save_file, "export"), be, None, self.badge),
                   row("循环次数", self.w_cyc, self.k_down, None, button("记录", self._rec_menu, "history", tip="保存或载入标定记录")), self.t, margins=(6, 6, 4, 4), stretch=2)

        # ---- 图形 ----
        self.c_io, self.c_res, self.c_ud, self.c_hist, self.c_zero = (Chart("", "", title=t, legend=lg) for t, lg in (("输入输出特性", True), ("拟合残差", True), ("正反行程", True), ("误差分布", True), ("零点漂移", True)))
        self.c_io.legend.setOffset((12, 10))
        self.tabs = QTabWidget()
        self.w_ud = combo([("相对拟合线的偏差", "dev"), ("输出原值", "raw")], self._draw, "dev")
        self.l_hist = label("", "muted")
        self.l_zero = label("在右侧“零点漂移”中记录空载输出。", "muted", True)
        for n, w in (("输入输出特性", self.c_io), ("拟合残差", self.c_res), ("正反行程", col(row("显示", self.w_ud, None), self.c_ud, stretch=1)), ("误差分布", col(self.c_hist, self.l_hist, stretch=0)), ("零点漂移", col(self.c_zero, self.l_zero, stretch=0))):
            self.tabs.addTab(w, n)

        # ---- 结果 ----
        self.l_eq = MathView("", 14)
        self.l_warn = label("", "warn", True)
        self.t_res = table(["项目", "数值", "单位", "说明"])
        h = self.t_res.horizontalHeader()
        for c, w in ((0, 190), (1, 110), (2, 80)):
            h.setSectionResizeMode(c, h.ResizeMode.Interactive)
            h.resizeSection(c, w)
        self.t_res.setWordWrap(False)
        self.proc = QScrollArea()
        self.proc.setWidgetResizable(True)
        self.code = QPlainTextEdit()
        self.code.setReadOnly(True)
        self.code.setFont(theme.mono(9))
        rt = QTabWidget()
        rt.addTab(col(self.l_eq, self.l_warn, self.t_res, margins=(6, 4, 6, 4), stretch=2), "结果")
        rt.addTab(self.proc, "定义与计算过程")
        rt.addTab(col(row(label("换算函数", "h2"), None, button("复制", lambda: QGuiApplication.clipboard().setText(self.code.toPlainText()), "copy"), button("导出系数…", self.export_coef, "export"), button("用于电子秤", self.to_scale, "send", tip="把零点与灵敏度送到“HX711 电子秤”")), self.code, margins=(6, 4, 6, 4), stretch=1), "标定系数")
        top = QSplitter(Qt.Orientation.Horizontal)
        top.addWidget(left)
        top.addWidget(self.tabs)
        top.setSizes([470, 600])
        sp = QSplitter(Qt.Orientation.Vertical)
        sp.addWidget(top)
        sp.addWidget(rt)
        sp.setSizes([500, 300])
        self.setCentralWidget(sp)

        # ---- 右侧参数 ----
        self.w_xn, self.w_xu, self.w_yn, self.w_yu = QLineEdit("质量"), QLineEdit("g"), QLineEdit("码值"), QLineEdit("LSB")
        for w in (self.w_xn, self.w_xu, self.w_yn, self.w_yu):
            w.editingFinished.connect(self._names)
        o = self.update_
        self.w_method = combo([("最小二乘直线", "lsq"), ("端点直线", "end"), ("多项式", "poly")], self._method)
        self.w_deg = spin(2, 6, 2, o)
        self.w_fs = combo([("拟合线端点差", "fit"), ("实测平均端点差", "mean"), ("自行指定", "user")], self._method)
        self.w_fsv = dspin(0, 1e12, 0, o, "", 1, 4)
        self.w_h = combo([("取全值", False), ("取一半", True)], o)
        self.w_rep = combo([("标准差法", "std"), ("极差法", "range")], self._method)
        self.w_cov = combo([("2", "2"), ("3", "3"), ("t 分布 95%", "t95")], o)
        self.k_th = check("显示理论直线", o)
        self.w_thk, self.w_thb = dspin(-1e12, 1e12, 0, o, "", 1, 6), dspin(-1e12, 1e12, 0, o, "", 1, 4)
        self.w_conn = ConnCombo()
        self.w_conn.picked.connect(self._bind)
        self.w_var = QComboBox()
        self.w_var.currentTextChanged.connect(self._var)
        self.w_n = spin(1, 10000, 10, None, " 个")
        self.l_live, self.l_tar = label("—", "title"), label("", "muted", True)
        self.b_get = button("采集到当前格", self.collect, "single", "primary", "快捷键：空格")
        self.b_auto = button("模拟设备自动标定", self.auto_run, "auto", tip="仅用于虚拟电子秤：自动加载砝码并采集整张表")
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(4)
        self.l_col = label("", "muted", True)
        self.b_zero = button("开始记录", self.zero_toggle, "play")
        self.w_zper = dspin(.1, 3600, 1, None, " s", .5, 1)
        self.g_col = group("串口采集", self.w_conn, ("变量", self.w_var), ("每点样本数", self.w_n), self.l_live, self.l_tar, self.b_get, self.bar, self.l_col, self.b_auto)
        self.g_zero = group("零点漂移", label("保持零输入，长时间记录输出。", "muted", True), ("记录间隔", self.w_zper), row(self.b_zero, button("清除", self.zero_clear)), button("导入 / 导出…", self._zero_menu))
        self.add_dock("参数", panel(self.g_col, group("拟合", ("方法", self.w_method), ("次数", self.w_deg), self.k_th, ("理论斜率", self.w_thk), ("理论截距", self.w_thb)),
                                  group("误差定义", ("满量程输出", self.w_fs), ("指定值", self.w_fsv), ("迟滞", self.w_h), ("重复性", self.w_rep), ("覆盖因子", self.w_cov)),
                                  self.g_zero, group("名称与单位", ("输入", self.w_xn), ("单位", self.w_xu), ("输出", self.w_yn), ("单位", self.w_yu)), button("载入 HX711 电子秤案例", self.hx711_case, "calib"), width=290), name="param")
        self.shortcut("Space", self.collect)
        self.z_tm = QTimer(self)
        self.z_tm.timeout.connect(self._zero_tick)
        self._cols: list[tuple[str, int]] = []
        self.set_points([0, 1000, 2000, 3000, 4000, 5000], 2)
        self._method()
        self._bind(None)

    # ---- 表格 ----
    def _mkcols(self) -> list[tuple[str, int]]:
        return [(d, k) for k in range(1, self.w_cyc.value() + 1) for d in ((UP, DOWN) if self.k_down.isChecked() else (UP,))]

    def _headers(self) -> None:
        u = self.w_xu.text().strip()
        self.t.setHorizontalHeaderLabels([self.w_xn.text() + (f" ({u})" if u else ""), *(fileio.col_name(c) for c in self._cols)])
        self.t.resizeColumnsToContents()
        for i in range(self.t.columnCount()):
            self.t.setColumnWidth(i, max(84, self.t.columnWidth(i)))

    def _item(self, r: int, c: int, v, src: str = "man") -> None:
        it = QTableWidgetItem("" if v is None or v != v else f"{v:.10g}")
        it.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        it.setData(SRC, src)
        self.t.setItem(r, c, it)
        self._mark(it, c)

    def _mark(self, it: QTableWidgetItem, c: int) -> None:
        s = it.data(SRC)
        it.setForeground(QColor(theme.cur().warn) if s == "sim" else QBrush())
        it.setToolTip(SRC_TEXT.get(s, "") if c and it.text() else "")

    def set_points(self, xs, cycles: int | None = None, down: bool = True) -> None:
        with QSignalBlocker(self.t), QSignalBlocker(self.w_cyc), QSignalBlocker(self.k_down):
            if cycles:
                self.w_cyc.setValue(cycles)
                self.k_down.setChecked(down)
            self._cols = self._mkcols()
            self.t.setColumnCount(1 + len(self._cols))
            self.t.setRowCount(len(xs))
            for r, x in enumerate(xs):
                self._item(r, 0, float(x))
                for c in range(1, len(self._cols) + 1):
                    self._item(r, c, None)
            self._headers()
        self.t.setCurrentCell(0, 1)
        self.update_()

    def set_cycles(self, n: int) -> None:
        """改变循环次数，保留已有读数；将删除有数据的列时先确认。"""
        old = self._cols
        with QSignalBlocker(self.w_cyc):
            self.w_cyc.setValue(n)
        new = self._mkcols()
        lost = [c for c in old if c not in new and any(self.t.item(r, old.index(c) + 1) and self.t.item(r, old.index(c) + 1).text() for r in range(self.t.rowCount()))]
        if lost and QMessageBox.question(self, "减少列", f"将删除 {len(lost)} 列已有读数，确定继续？") != QMessageBox.StandardButton.Yes:
            with QSignalBlocker(self.w_cyc), QSignalBlocker(self.k_down):
                self.w_cyc.setValue(max(c[1] for c in old))
                self.k_down.setChecked(any(c[0] == DOWN for c in old))
            return
        keep = {(r, c): (self.t.item(r, i + 1).text(), self.t.item(r, i + 1).data(SRC)) for i, c in enumerate(old) for r in range(self.t.rowCount()) if self.t.item(r, i + 1)}
        with QSignalBlocker(self.t):
            self._cols = new
            self.t.setColumnCount(1 + len(new))
            for r in range(self.t.rowCount()):
                for i, c in enumerate(new):
                    s, k = keep.get((r, c), ("", "man"))
                    self._item(r, i + 1, None, k)
                    self.t.item(r, i + 1).setText(s)
            self._headers()
        self.update_()

    def add_row(self) -> None:
        r = self.t.rowCount()
        with QSignalBlocker(self.t):
            self.t.insertRow(r)
            for c in range(self.t.columnCount()):
                self._item(r, c, None)
        self.t.setCurrentCell(r, 0)

    def _sel_rows(self) -> list[int]:
        return sorted({i.row() for i in self.t.selectedIndexes()}, reverse=True)

    def del_rows(self) -> None:
        for r in self._sel_rows():
            self.t.removeRow(r)
        self.update_()

    def clear_all(self) -> None:
        if QMessageBox.question(self, "清空读数", "确定清空全部读数？标定点保留。") == QMessageBox.StandardButton.Yes:
            self.set_points([self._num(r, 0) for r in range(self.t.rowCount())])

    def clear_cells(self) -> None:
        with QSignalBlocker(self.t):
            for i in self.t.selectedIndexes():
                self._item(i.row(), i.column(), None)
        self.update_()

    def gen_points(self) -> None:
        d = QDialog(self)
        d.setWindowTitle("生成等间隔标定点")
        a, b, n = dspin(-1e9, 1e9, 0, None, "", 1, 4), dspin(-1e9, 1e9, 5000, None, "", 1, 4), spin(2, 200, 6)
        f = QFormLayout(d)
        for t, w in (("起点", a), ("终点", b), ("点数", n)):
            f.addRow(t, w)
        f.addRow(label("现有读数会被清空。", "warn"))
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(d.accept)
        bb.rejected.connect(d.reject)
        f.addRow(bb)
        if d.exec() and a.value() != b.value():
            self.set_points(np.linspace(a.value(), b.value(), n.value()))

    def _num(self, r: int, c: int) -> float:
        it = self.t.item(r, c)
        try:
            return float(it.text()) if it and it.text().strip() else np.nan
        except ValueError:
            return np.nan

    def _cell(self, it: QTableWidgetItem) -> None:
        with QSignalBlocker(self.t):
            it.setData(SRC, "man")
            s = it.text().strip().replace("，", ".")
            bad = False
            if s:
                try:
                    bad = not np.isfinite(float(s))
                except ValueError:
                    bad = True
            it.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self._mark(it, it.column())
            if bad:
                it.setForeground(QColor(theme.cur().err))
                it.setToolTip("不是有效数值，未参与计算")
        self.update_()

    def paste(self) -> None:
        """粘贴来自 Excel 的制表符分隔数据，必要时增加行。"""
        rows = [x.split("\t") for x in QGuiApplication.clipboard().text().rstrip("\n").splitlines()]
        r0, c0 = max(0, self.t.currentRow()), max(0, self.t.currentColumn())
        with QSignalBlocker(self.t):
            while self.t.rowCount() < r0 + len(rows):
                self.add_row()
            for i, x in enumerate(rows):
                for j, s in enumerate(x):
                    if c0 + j < self.t.columnCount():
                        try:
                            v = float(s.strip().replace(",", ""))
                        except ValueError:
                            v = None
                        self._item(r0 + i, c0 + j, v)
        self.t.setCurrentCell(r0, c0)
        self.update_()

    def copy_cells(self) -> None:
        ix = self.t.selectedIndexes()
        if ix:
            rs, cs = sorted({i.row() for i in ix}), sorted({i.column() for i in ix})
            QGuiApplication.clipboard().setText("\n".join("\t".join(self.t.item(r, c).text() if self.t.item(r, c) else "" for c in cs) for r in rs))

    def dataset(self) -> Dataset:
        n, m = self.t.rowCount(), len(self._cols)
        y = np.array([[self._num(r, c + 1) for c in range(m)] for r in range(n)]).reshape(n, m)
        sim = any(self.t.item(r, c + 1) is not None and self.t.item(r, c + 1).text() and self.t.item(r, c + 1).data(SRC) == "sim" for r in range(n) for c in range(m))
        return Dataset(np.array([self._num(r, 0) for r in range(n)]), list(self._cols), y, self.w_xn.text(), self.w_xu.text().strip(), self.w_yn.text(), self.w_yu.text().strip(), sim)

    def set_dataset(self, d: Dataset, src: str = "imp") -> None:
        cyc = max((k for _, k in d.cols), default=1)
        for w, v in ((self.w_xn, d.xname), (self.w_xu, d.xunit), (self.w_yn, d.yname), (self.w_yu, d.yunit)):
            w.setText("" if v == "-" else v)
        self.set_points(d.x, cyc, any(k == DOWN for k, _ in d.cols))
        with QSignalBlocker(self.t):
            for j, c in enumerate(d.cols):
                for r in range(len(d.x)):
                    if d.y[r, j] == d.y[r, j]:
                        self._item(r, self._cols.index(c) + 1, d.y[r, j], "sim" if d.simulated else src)
            self._headers()
        self.update_()

    # ---- 文件与记录 ----
    def load_file(self, f: str = "") -> None:
        f = f or ask_open(self, "导入标定数据", FILT_IN)
        if not f:
            return
        try:
            d, notes = fileio.load(f)
        except (OSError, ValueError, KeyError) as e:
            error(self, f"导入失败：{e}")
            return
        self.set_dataset(d)
        self._say("；".join(notes) or f"已导入 {len(d.x)} 个标定点")

    def save_file(self, f: str = "") -> None:
        f = f or ask_save(self, "导出标定数据", "标定数据.xlsx", "Excel 工作簿 (*.xlsx);;CSV 文件 (*.csv)")
        if f:
            try:
                fileio.save(f, self.dataset(), self.r)
                log.info("标定数据已导出：%s", f)
            except OSError as e:
                error(self, f"导出失败：{e}")

    def export_coef(self, f: str = "") -> None:
        if not self.r:
            return
        f = f or ask_save(self, "导出标定系数", "calibration.h", "C 头文件 (*.h);;JSON (*.json);;CSV 文件 (*.csv)")
        if not f:
            return
        r = self.r
        if f.endswith(".json"):
            from pathlib import Path
            from ..core.settings import write_json_atomic
            write_json_atomic(Path(f), dict(model="y = sum(c[k] * x^k)", c=r.coef.tolist(), inverse=None if r.inv is None else r.inv.tolist(), x=[r.d.xname, r.d.xunit], y=[r.d.yname, r.d.yunit], range=[float(r.d.x[0]), float(r.d.x[-1])],
                                            full_scale=r.yfs, r2=r.r2, simulated=r.d.simulated, items={i.key: i.value for i in r.items}))
        elif f.endswith(".csv"):
            with open(f, "w", newline="", encoding="utf-8-sig") as fh:
                w = csv.writer(fh)
                w.writerow(["系数", "正向 y=f(x)", "反算 x=g(y)"])
                w.writerows([[k, f"{c:.12g}", "" if r.inv is None else f"{r.inv[k]:.12g}"] for k, c in enumerate(r.coef)])
        else:
            with open(f, "w", encoding="utf-8") as fh:
                fh.write("#pragma once\n" + self.code.toPlainText())
        log.info("标定系数已导出：%s", f)

    def _rec_menu(self) -> None:
        m = QMenu(self)
        m.addAction("保存当前标定…").triggered.connect(lambda *_: self.save_record())
        ds = db().list("calib")
        if ds:
            m.addSeparator()
            d = QMenu("删除", m)
            for x in ds[:30]:
                t = f"{x['name']}    {time.strftime('%Y-%m-%d %H:%M', time.localtime(x['created']))}" + ("  [模拟]" if x["simulated"] else "")
                m.addAction(t).triggered.connect(lambda _=0, b=x["body"]: self.load_state(b))
                d.addAction(t).triggered.connect(lambda _=0, i=x["id"]: db().delete(i))
            m.addSeparator()
            m.addMenu(d)
        m.exec(self.cursor().pos())

    def save_record(self, name: str = "") -> None:
        if not name:
            name, ok = QInputDialog.getText(self, "保存标定记录", "名称", text=time.strftime("标定 %m-%d %H:%M"))
            if not ok or not name.strip():
                return
        db().save("calib", name.strip(), self.save_state(), self.dataset().simulated)
        self._say("标定记录已保存")

    # ---- 分析 ----
    def options(self) -> Options:
        return Options(self.w_method.currentData(), self.w_deg.value(), self.w_fs.currentData(), self.w_fsv.value(), self.w_h.currentData(), self.w_rep.currentData(), self.w_cov.currentData())

    def _method(self) -> None:
        self.w_deg.setEnabled(self.w_method.currentData() == "poly")
        self.w_fsv.setEnabled(self.w_fs.currentData() == "user")
        self.w_cov.setEnabled(self.w_rep.currentData() == "std")
        self.update_()

    def _names(self) -> None:
        with QSignalBlocker(self.t):
            self._headers()
        self.update_()

    def update_(self, *_) -> None:
        if not hasattr(self, "w_conn"):
            return
        d = self.dataset()
        self.badge.set(True if d.simulated else None, "含模拟数据")
        try:
            self.r = analyze(d, self.options())
            msg = "；".join(self.r.warns)
        except ValueError as e:
            self.r, msg = None, str(e)
        self.l_warn.setText(msg)
        self.l_warn.setVisible(bool(msg))
        self._zero_calc()
        self._show_result()
        self._draw()

    def _show_result(self) -> None:
        r = self.r
        self.l_eq.set_tex("" if r is None else r"\hat{y} = " + poly_tex(r.coef) + ("" if r.r2 is None else rf"\qquad R^2 = {r2_text(r.r2)}"))
        items = [] if r is None else list(r.items)
        rows = [(i.name, fileio.val(i), i.unit, i.note, i.value is None) for i in items]
        if self.drift:
            z = self.drift
            rows.append(("零点漂移", f"{z['pct']:.4g}", "%FS", f"{z['span']:.4g} s 内最大变化 {z['max']:.5g} {self.w_yu.text()}（出现在 {z['at']:.4g} s），线性趋势 {z['rate']:.4g} {self.w_yu.text()}/h" + ("；模拟数据" if self.z_sim else ""), False))
        elif r is not None:
            rows.append(("零点漂移", "—", "%FS", "需要记录或导入零点数据", True))
        self.t_res.setRowCount(len(rows))
        for k, (a, b, c, n, no) in enumerate(rows):
            for j, s in enumerate((a, b, c, n)):
                put(self.t_res, k, j, s, j == 1, theme.cur().muted if no else theme.cur().text, n if j == 3 else "")
        w = QWidget()
        g = QGridLayout(w)
        g.setContentsMargins(12, 8, 12, 8)
        g.setHorizontalSpacing(18)
        g.setVerticalSpacing(5)
        for k, i in enumerate(items):
            g.addWidget(label(i.name, "h2"), 2 * k, 0)
            g.addWidget(MathView(i.tex, 11.5), 2 * k, 1)
            g.addWidget(MathView("=" + i.calc if i.calc and not i.calc.startswith(("Y_", "b =")) else i.calc, 11.5) if i.calc else label("无法计算", "muted"), 2 * k, 2)
            g.addWidget(label(i.note, "muted"), 2 * k + 1, 0, 1, 3)
        g.setColumnStretch(1, 4)
        g.setColumnStretch(2, 5)
        g.setRowStretch(2 * len(items) + 1, 1)
        self.proc.setWidget(w)
        try:
            self.code.setPlainText(c_code(r) if r else "")
        except ValueError as e:
            self.code.setPlainText(f"// {e}")

    def _draw(self) -> None:
        for c in (self.c_io, self.c_res, self.c_ud, self.c_hist):
            c.drop_all()
        r = self.r
        self.l_hist.setText("")
        if r is None:
            return
        d, pal, cc = r.d, theme.cur(), theme.ch_colors()
        X, Y = f"{d.xname} ({d.xunit})" if d.xunit else d.xname, f"{d.yname} ({d.yunit})" if d.yunit else d.yname
        us = f" ({d.yunit})" if d.yunit else ""
        xx = np.linspace(d.x[0], d.x[-1], 2 if r.linear else 200)
        self.c_io.set_labels(X, Y)
        self.c_io.set("拟合" + ("直线" if r.linear else "曲线"), xx, r.predict(xx), color=pal.accent, w=1.6)
        if self.k_th.isChecked():
            self.c_io.set("理论直线", xx, self.w_thb.value() + self.w_thk.value() * xx, color=pal.muted, style=S.DashLine)
        self.c_res.set_labels(X, "残差" + us)
        self.c_res.set("零线", [d.x[0], d.x[-1]], [0, 0], color=pal.muted, legend=False)
        if r.see:
            for k in (2, -2):
                self.c_res.set("±2s" if k > 0 else "-2s", [d.x[0], d.x[-1]], [k * r.see] * 2, color=pal.muted, style=S.DashLine, legend=k > 0)
        self.c_ud.set_labels(X, "相对拟合线偏差" + us if self.w_ud.currentData() == "dev" else Y)
        base = r.fit if self.w_ud.currentData() == "dev" else 0
        for k, (n, sym, c, m) in enumerate(((UP, "t1", cc[0], r.up), (DOWN, "t", cc[1], r.down))):
            ix = [j for j, q in enumerate(d.cols) if q[0] == n]
            if not ix:
                continue
            xs = np.repeat(d.x[:, None], len(ix), 1).ravel()
            for ch, v in ((self.c_io, d.y), (self.c_res, r.res)):
                ch.set(n + "行程", xs, v[:, ix].ravel(), color=c, line=False, symbol=sym, size=8)
            self.c_ud.set(n + "行程平均", d.x, m - base, color=c, symbol=sym, size=9)
        try:
            h = histogram(r.res)
            self.c_hist.set_labels("残差" + us, "个数")
            e, c = h["edges"], h["count"]
            self.c_hist.set("残差个数", np.repeat(e, 2), np.r_[0, np.repeat(c, 2), 0], color=cc[1])
            if h["std"] > 0:
                q = np.linspace(e[0] - h["std"], e[-1] + h["std"], 200)
                self.c_hist.set("正态分布参考", q, h["n"] * (e[1] - e[0]) * np.exp(-.5 * ((q - h["mean"]) / h["std"]) ** 2) / h["std"] / (2 * np.pi) ** .5, color=cc[0], style=S.DashLine)
            self.l_hist.setText(f"共 {h['n']} 个残差，标准差 {h['std']:.4g}{us}。" + ("样本少于 8 个，不做正态性检验。" if h["p"] is None else f"Shapiro-Wilk 检验 p = {h['p']:.3g}，" + ("未发现明显偏离正态分布。" if h["p"] > .05 else "与正态分布有显著差异，可能存在系统误差（例如非线性或迟滞）。")))
        except ValueError as e:
            self.l_hist.setText(str(e))

    # ---- 采集 ----
    def _say(self, s: str, bad: bool = False) -> None:
        self.l_col.setText(s)
        set_role(self.l_col, "err" if bad else "muted")

    def _bind(self, c) -> None:
        self.stop_auto()
        self.zero_stop()
        with QSignalBlocker(self.w_var):
            self.w_var.clear()
        self.col_.bind(c, "")
        self.l_live.setText("—")
        if c is not None:
            c.samples.connect(self._vars)
            self._vars()
        self.b_auto.setVisible(c is not None and c.is_sim and getattr(c.transport, "device_key", "") == "hx711")
        self._target()

    def _vars(self, *_) -> None:
        c = self.col_.conn
        if c is None:
            return
        ns = list(c.variables)
        if ns != [self.w_var.itemText(i) for i in range(self.w_var.count())]:
            cur = self.w_var.currentText()
            with QSignalBlocker(self.w_var):
                self.w_var.clear()
                self.w_var.addItems(ns)
                self.w_var.setCurrentText(cur if cur in ns else ns[0] if ns else "")
            self._var(self.w_var.currentText())

    def _var(self, v: str) -> None:
        self.col_.var = v
        self.col_.recent.clear()

    def _live(self, v: float) -> None:
        n = self.col_.noise()
        self.l_live.setText(f"{v:.8g} {self.w_yu.text()}")
        if n:
            self.l_live.setToolTip(f"最近 20 个样本：均值 {n[0]:.8g}，标准差 {n[1]:.4g}")

    def _order(self) -> list[tuple[int, int]]:
        """标准操作顺序：每个循环先由小到大，再由大到小。"""
        rs = [r for r in range(self.t.rowCount()) if self._num(r, 0) == self._num(r, 0)]
        rs.sort(key=lambda r: self._num(r, 0))
        return [(r, i + 1) for i, c in enumerate(self._cols) for r in (rs if c[0] == UP else rs[::-1])]

    def _target(self) -> None:
        if not hasattr(self, "l_tar"):
            return
        r, c = self.t.currentRow(), self.t.currentColumn()
        ok = r >= 0 and 0 < c <= len(self._cols) and self._num(r, 0) == self._num(r, 0)
        self.l_tar.setText(f"当前格：{fileio.col_name(self._cols[c - 1])}，请施加 {self._num(r, 0):g} {self.w_xu.text()}" if ok else "请在表中选择要采集的读数格")
        self.b_get.setEnabled(ok and self.col_.conn is not None)

    def collect(self) -> None:
        if self.col_.need or not self.b_get.isEnabled():
            return
        try:
            self.col_.start(self.w_n.value())
        except ValueError as e:
            self._say(str(e), True)
            return
        self._cellpos = (self.t.currentRow(), self.t.currentColumn())
        self._say("正在采集…")

    def _got(self, q: Reading) -> None:
        r, c = self._cellpos
        with QSignalBlocker(self.t):
            self._item(r, c, q.mean, "sim" if q.simulated else "dev")
        self._say(f"均值 {q.mean:.8g}，标准差 {q.std:.4g}，{q.n} 个样本" + (f"，剔除 {q.rejected} 个异常值" if q.rejected else "") + ("" if q.stable else "。读数仍在漂移，建议稳定后重新采集"), not q.stable)
        o = self._order()
        i = o.index((r, c)) + 1 if (r, c) in o else len(o)
        self.update_()
        if i < len(o):
            self.t.setCurrentCell(*o[i])
        if self.auto is not None:
            QTimer.singleShot(0, self._auto_next)

    def _col_fail(self, m: str) -> None:
        self._say(m, True)
        self.stop_auto()

    def auto_run(self) -> None:
        if self.auto is not None:
            self.stop_auto()
            self._say("自动标定已停止")
            return
        c = self.col_.conn
        if c is None or not c.is_sim:
            return
        if "raw" in c.variables:
            self.w_var.setCurrentText("raw")
        self.auto = self._order()
        self.b_auto.setText("停止自动标定")
        self._auto_next()

    def _auto_next(self) -> None:
        if not self.auto:
            n = self.auto is not None
            self.stop_auto()
            if n:
                self._say("自动标定完成，全部读数来自虚拟电子秤")
            return
        r, c = self.auto.pop(0)
        self.t.setCurrentCell(r, c)
        self._cellpos = (r, c)
        self.col_.conn.send(f"LOAD={self._num(r, 0):g}\n".encode())
        try:
            self.col_.start(self.w_n.value(), skip=9)                         # 跳过加载过渡过程
        except ValueError as e:
            self._col_fail(str(e))
            return
        self._say(f"模拟加载 {self._num(r, 0):g} {self.w_xu.text()}，剩余 {len(self.auto)} 格")

    def stop_auto(self) -> None:
        if self.auto is not None:
            self.auto = None
            self.col_.cancel()
            self.b_auto.setText("模拟设备自动标定")

    # ---- 零点漂移 ----
    def zero_toggle(self) -> None:
        if self.z_tm.isActive():
            self.zero_stop()
            return
        c = self.col_.conn
        if c is None or not c.is_open or not self.col_.var:
            self._say("请先选择设备与变量", True)
            return
        self.zero_clear()
        self.z0, self.z_sim = time.monotonic(), c.is_sim
        self.z_tm.start(int(self.w_zper.value() * 1000))
        self.b_zero.setText("停止记录")
        self.tabs.setCurrentIndex(4)

    def zero_stop(self) -> None:
        self.z_tm.stop()
        self.b_zero.setText("开始记录")

    def zero_clear(self) -> None:
        self.zt.clear()
        self.zy.clear()
        self.z_sim = False
        self.update_()

    def _zero_tick(self) -> None:
        c = self.col_
        if c.conn is None or not c.conn.is_open or not c.recent or time.monotonic() - c.t_rx > 3 and c.need:
            self._say("零点记录中断：没有数据", True)
            self.zero_stop()
            return
        self.zt.append(time.monotonic() - self.z0)
        self.zy.append(float(np.median(list(c.recent)[-5:])))
        self._zero_calc()
        if len(self.zt) % 5 == 0:
            self._show_result()

    def _zero_calc(self) -> None:
        self.drift = None
        self.c_zero.drop_all()
        u = self.w_yu.text()
        self.c_zero.set_labels("时间 (s)", f"零点输出 ({u})" if u else "零点输出")
        if not self.zt:
            self.l_zero.setText("在右侧“零点漂移”中记录或导入空载输出。")
            return
        self.c_zero.set("零点读数", self.zt, self.zy, color=theme.ch_colors()[1])
        if self.r is None:
            self.l_zero.setText("需要先完成标定，才能以满量程输出换算百分比。")
            return
        try:
            z = self.drift = zero_drift(np.array(self.zt), np.array(self.zy), self.r.yfs)
        except ValueError as e:
            self.l_zero.setText(str(e))
            return
        self.c_zero.set("滑动平均", z["t"], z["y"], color=theme.ch_colors()[0], w=1.6)
        self.l_zero.setText(f"漂移 = |ȳ₀(t) − ȳ₀(0)|max / Y_FS = {abs(z['max']):.5g} / {self.r.yfs:.6g} = {z['pct']:.4g} %FS（{z['win']} 点滑动平均）" + ("。模拟数据" if self.z_sim else ""))

    def _zero_menu(self) -> None:
        m = QMenu(self)
        m.addAction("导入零点数据…").triggered.connect(lambda *_: self.zero_load())
        m.addAction("导出零点数据…").triggered.connect(lambda *_: self.zero_save())
        m.exec(self.cursor().pos())

    def zero_load(self, f: str = "") -> None:
        from ..io.datafile import read_table
        f = f or ask_open(self, "导入零点数据（第一列为时间 s，第二列为输出）", FILT_IN)
        if not f:
            return
        try:
            _, a, meta = read_table(f)
            if a.shape[0] < 2:
                raise ValueError("需要两列：时间与输出")
        except (OSError, ValueError) as e:
            error(self, f"导入失败：{e}")
            return
        k = np.isfinite(a[:2]).all(0)
        self.zt, self.zy, self.z_sim = a[0][k].tolist(), a[1][k].tolist(), meta.get("simulated", "0") == "1"
        self.update_()

    def zero_save(self, f: str = "") -> None:
        f = f or ask_save(self, "导出零点数据", "零点漂移.csv", "CSV 文件 (*.csv)")
        if f:
            with open(f, "w", newline="", encoding="utf-8-sig") as fh:
                fh.write(f"# ElectronStudio 零点数据 simulated={int(self.z_sim)}\n")
                w = csv.writer(fh)
                w.writerow(["时间(s)", f"输出({self.w_yu.text()})"])
                w.writerows(zip([f"{t:.3f}" for t in self.zt], self.zy))

    # ---- HX711 ----
    def hx711_case(self) -> None:
        if self.r is not None and QMessageBox.question(self, "载入案例", "当前表格数据会被清空，是否继续？") != QMessageBox.StandardButton.Yes:
            return
        for w, v in ((self.w_xn, "质量"), (self.w_xu, "g"), (self.w_yn, "码值"), (self.w_yu, "LSB")):
            w.setText(v)
        set_combo(self.w_method, "lsq")
        self.w_n.setValue(8)
        self.set_points([0, 1000, 2000, 3000, 4000, 5000], 2)
        self._say("HX711 案例：STM32F103C8T6，SCK=PA0，DOUT=PA1，5 kg 传感器。请连接烧录了 firmware/hx711_scale 的开发板，或在上方启动虚拟电子秤。")

    def to_scale(self) -> None:
        r = self.r
        if r is None or not r.linear:
            self._say("需要直线拟合结果才能用于电子秤", True)
            return
        k = {"g": 1.0, "kg": 1e-3, "mg": 1e3}.get(r.d.xunit)
        if k is None:
            self._say("输入单位必须是 g 或 kg", True)
            return
        self.main.open_page("scale").apply_cal(float(r.coef[0]), float(r.coef[1]) * k, f"多点标定 {time.strftime('%Y-%m-%d %H:%M')}，{len(r.d.x)} 点，{r.n} 个读数", r.d.simulated, float(r.d.x[-1]) / k)

    # ---- 生命周期 ----
    def on_theme(self) -> None:
        with QSignalBlocker(self.t):
            for r in range(self.t.rowCount()):
                for c in range(self.t.columnCount()):
                    if self.t.item(r, c):
                        self._mark(self.t.item(r, c), c)
        self.update_()

    def save_state(self) -> dict:
        d = self.dataset()
        q = lambda a: [None if v != v else v for v in np.asarray(a, float).ravel().tolist()]                     # noqa: E731
        return dict(x=q(d.x), cols=[list(c) for c in d.cols], y=q(d.y), names=[d.xname, d.xunit, d.yname, d.yunit],
                    src=[[self.t.item(r, c + 1).data(SRC) if self.t.item(r, c + 1) else "man" for c in range(len(d.cols))] for r in range(len(d.x))],
                    opt={k: w.currentData() for k, w in self._combos().items()}, num=[w.value() for w in self._nums()], th=self.k_th.isChecked(), zt=self.zt, zy=self.zy, zsim=self.z_sim)

    def _combos(self) -> dict:
        return dict(method=self.w_method, fs=self.w_fs, h=self.w_h, rep=self.w_rep, cov=self.w_cov)

    def _nums(self) -> list:
        return [self.w_deg, self.w_fsv, self.w_thk, self.w_thb, self.w_n]

    def load_state(self, s: dict) -> None:
        if not s.get("cols"):
            return
        f = lambda a: np.array([np.nan if v is None else v for v in a], float)                                  # noqa: E731
        cols = [tuple(c) for c in s["cols"]]
        d = Dataset(f(s["x"]), cols, f(s["y"]).reshape(-1, len(cols)), *s["names"])
        for k, w in self._combos().items():
            set_combo(w, s.get("opt", {}).get(k))
        for w, v in zip(self._nums(), s.get("num", [])):
            w.setValue(v)
        self.k_th.setChecked(bool(s.get("th")))
        self.zt, self.zy, self.z_sim = list(s.get("zt", [])), list(s.get("zy", [])), bool(s.get("zsim"))
        self.set_dataset(d)
        with QSignalBlocker(self.t):
            for r, x in enumerate(s.get("src", [])):
                for c, v in enumerate(x):
                    it = self.t.item(r, c + 1)
                    if it:
                        it.setData(SRC, v)
                        self._mark(it, c + 1)
        self._method()

    def shutdown(self) -> None:
        self.stop_auto()
        self.zero_stop()
        self.col_.bind(None)
