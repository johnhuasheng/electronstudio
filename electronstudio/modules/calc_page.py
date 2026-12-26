"""电路计算器页面：原理图、输入、公式与代入过程、结果、曲线。"""
from __future__ import annotations

import csv

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QFrame, QGridLayout, QLineEdit, QScrollArea, QSplitter, QTabWidget, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget

from ..calc import BY_ID, CALCS, Calc, Ctx, schematic
from ..core import logbus
from ..core.units import fmt
from ..ui import theme
from ..ui.charts import Chart, axis_scale
from ..ui.mathview import MathView
from ..ui.schview import SchView
from ..ui.widgets import ModulePage, UnitEdit, ask_save, button, combo, group, label, panel, row, spin

log = logbus.get("calc")


class CalcPage(ModulePage):
    def __init__(self) -> None:
        super().__init__()
        self.calc: Calc | None = None
        self.ctx: Ctx | None = None
        self.params: dict[str, dict] = {}
        self._load = False
        self.sch = SchView()
        self.tabs = QTabWidget()
        self.proc = QScrollArea()
        self.proc.setWidgetResizable(True)
        top = QSplitter()
        top.addWidget(self.sch)
        top.addWidget(self.tabs)
        top.setSizes([520, 520])
        self.top = top
        sp = QSplitter(Qt.Orientation.Vertical)
        sp.addWidget(top)
        sp.addWidget(self.proc)
        sp.setSizes([400, 380])
        self.setCentralWidget(sp)
        # 左侧列表
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setIndentation(12)
        self.e_find = QLineEdit()
        self.e_find.setPlaceholderText("搜索计算器")
        self.e_find.setClearButtonEnabled(True)
        self.e_find.textChanged.connect(self._filter)
        cats: dict[str, QTreeWidgetItem] = {}
        self.items: dict[str, QTreeWidgetItem] = {}
        for c in CALCS:
            if c.cat not in cats:
                cats[c.cat] = QTreeWidgetItem(self.tree, [c.cat])
                cats[c.cat].setFlags(Qt.ItemFlag.ItemIsEnabled)
            it = self.items[c.id] = QTreeWidgetItem(cats[c.cat], [c.name])
            it.setData(0, Qt.ItemDataRole.UserRole, c.id)
        self.tree.expandAll()
        self.tree.currentItemChanged.connect(lambda i, _: i and i.data(0, Qt.ItemDataRole.UserRole) and self.open(i.data(0, Qt.ItemDataRole.UserRole)))
        w = QWidget()
        l = QVBoxLayout(w)
        l.setContentsMargins(6, 6, 6, 6)
        l.addWidget(self.e_find)
        l.addWidget(self.tree, 1)
        w.setMinimumWidth(175)
        a = self.add_dock("计算器", w, Qt.DockWidgetArea.LeftDockWidgetArea, "list")
        self.host = QWidget()
        self.hl = QVBoxLayout(self.host)
        self.hl.setContentsMargins(0, 0, 0, 0)
        b = self.add_dock("输入与结果", self.host, name="in")
        self.resizeDocks([a, b], [180, 320], Qt.Orientation.Horizontal)
        self.open("ohm")

    def _filter(self, s: str) -> None:
        s = s.strip().lower()
        for cid, it in self.items.items():
            c = BY_ID[cid]
            it.setHidden(bool(s) and s not in (c.name + c.keywords + c.cat).lower())
        for i in range(self.tree.topLevelItemCount()):
            t = self.tree.topLevelItem(i)
            t.setHidden(all(t.child(k).isHidden() for k in range(t.childCount())))

    # ---- 切换 ----
    def open(self, cid: str, p: dict | None = None) -> None:
        c = self.calc = BY_ID[cid]
        if p:
            self.params[cid] = {**c.defaults(), **p}
        self.tree.setCurrentItem(self.items[cid])
        self.sch.name = c.name
        while self.hl.count():
            self.hl.takeAt(0).widget().deleteLater()
        self.g_in = group(c.name)
        self.g_out = QFrame()
        self.g_out.setObjectName("card")
        self.out = QGridLayout(self.g_out)
        self.out.setContentsMargins(10, 8, 10, 8)
        self.l_err = label("", "err", True)
        self.l_warn = label("", "warn", True)
        self.l_note = label("", "muted", True)
        self.l_note.setText("适用条件与注意事项\n" + "\n".join("• " + n for n in c.notes))
        self.hl.addWidget(panel(self.g_in, self.l_err, label("计算结果", "h2"), self.g_out, self.l_warn,
                                row(button("默认", self._reset, "undo"), button("复制", self.copy, "copy"), button("导出…", self.export, "export"), None), self.l_note, width=300))
        self._inputs()
        self.compute()

    def _reset(self) -> None:
        self.params.pop(self.calc.id, None)
        self._inputs()
        self.compute()

    def _inputs(self) -> None:
        """按当前参数重建输入框（部分输入随选项显隐）。"""
        f = self.g_in.layout()
        while f.rowCount():
            f.removeRow(0)
        p = self.params.setdefault(self.calc.id, self.calc.defaults())
        self.w: dict[str, QWidget] = {}
        self._vis = [i.key for i in self.calc.visible(p)]
        for i in self.calc.visible(p):
            if i.kind == "choice":
                w = combo(i.items, None, p[i.key])
                w.currentIndexChanged.connect(lambda _=0, k=i.key, w=w: self._set(k, w.currentData()))
            elif i.kind == "int" and i.hi <= 2 ** 31 - 1:
                w = spin(int(i.lo), int(i.hi), int(p[i.key]), None, f" {i.unit}" if i.unit else "")
                w.valueChanged.connect(lambda v, k=i.key: self._set(k, v))
            elif i.kind in ("num", "int"):
                w = UnitEdit(p[i.key], i.unit)
                w.changed.connect(lambda v, k=i.key: self._set(k, v))
            else:
                w = QLineEdit(str(p[i.key]))
                w.textChanged.connect(lambda v, k=i.key: self._set(k, v))
            self.w[i.key] = w
            if len(i.label) > 11:
                f.addRow(label(i.label, "muted", True))
                f.addRow(w)
            else:
                f.addRow(i.label, w)

    def _set(self, k: str, v) -> None:
        p = self.params[self.calc.id]
        p[k] = v
        if [i.key for i in self.calc.visible(p)] != self._vis:
            from PySide6.QtCore import QTimer
            QTimer.singleShot(0, self._inputs)          # 不能在自身信号中销毁控件
        self.compute()

    # ---- 计算与显示 ----
    def compute(self) -> None:
        c = self.calc
        try:
            x = self.ctx = c.solve(self.params[c.id])
        except ValueError as e:
            self.ctx = None
            self.l_err.setText(str(e))
            self._fill([], [])
            self.l_warn.setText("")
            self.proc.takeWidget()
            for i in range(self.tabs.count()):
                self.tabs.widget(i).drop_all()
            return
        self.l_err.setText("")
        self.sch.set_sch(schematic(c, x))
        self._fill([s for s in x.steps if s.main], x.texts)
        self.l_warn.setText("\n".join("⚠ " + w for w in x.warns))
        self._process(x)
        self._curves(x)

    def _fill(self, steps, texts) -> None:
        while self.out.count():
            self.out.takeAt(0).widget().deleteLater()
        r = 0
        for s in steps:
            self.out.addWidget(label(s.label, "muted", True), r, 0)
            v = label(s.text, "h2", select=True)
            v.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.out.addWidget(v, r, 1)
            r += 1
        for a, b in texts:
            self.out.addWidget(label(a, "muted"), r, 0, 1, 2)
            self.out.addWidget(label(b, None, True, True), r + 1, 0, 1, 2)
            r += 2
        if not r:
            self.out.addWidget(label("—", "muted"), 0, 0)
        self.out.setColumnStretch(0, 1)

    def _process(self, x: Ctx) -> None:
        w = QWidget()
        g = QGridLayout(w)
        g.setContentsMargins(14, 10, 14, 10)
        g.setHorizontalSpacing(18)
        g.setVerticalSpacing(3)
        g.addWidget(label("计算过程", "h2"), 0, 0)
        g.addWidget(label("公式", "muted"), 0, 1)
        g.addWidget(label("数值代入（均为 SI 单位）", "muted"), 0, 2)
        g.addWidget(label("结果", "muted"), 0, 3)
        for i, s in enumerate(x.steps, 1):
            g.addWidget(label(f"{i}. {s.label}"), i, 0)
            g.addWidget(MathView(s.formula, 11.5), i, 1)
            g.addWidget(MathView("=" + s.subst, 11.5, "muted"), i, 2)
            g.addWidget(label("= " + s.text, "h2", select=True), i, 3)
        if not x.steps:
            for i, (a, b) in enumerate(x.texts, 1):
                g.addWidget(label(f"{a}：{b}"), i, 0, 1, 4)
        g.setColumnStretch(1, 5)
        g.setColumnStretch(2, 6)
        g.setRowStretch(len(x.steps) + 2, 1)
        old = self.proc.verticalScrollBar().value()
        self.proc.setWidget(w)
        self.proc.verticalScrollBar().setValue(old)

    def _curves(self, x: Ctx) -> None:
        names = [c.title or c.ylabel for c in x.curves]
        if names != [self.tabs.tabText(i) for i in range(self.tabs.count())]:
            while self.tabs.count():
                w = self.tabs.widget(0)
                self.tabs.removeTab(0)
                w.deleteLater()
            for c, n in zip(x.curves, names):
                self.tabs.addTab(Chart(c.xlabel, c.ylabel, c.xunit, c.yunit, n, legend=len(c.series) > 1), n)
        self.tabs.setVisible(bool(names))
        col = theme.ch_colors()
        for i, c in enumerate(x.curves):
            ch = self.tabs.widget(i)
            ch.set_log(c.logx, c.logy)
            kx, ux = (1.0, c.xunit) if c.logx else axis_scale(np.concatenate([np.asarray(s[1], float) for s in c.series]), c.xunit)
            ky, uy = (1.0, c.yunit) if c.logy else axis_scale(np.concatenate([np.asarray(s[2], float) for s in c.series]), c.yunit)
            ch.kx, ch.ky = kx, ky
            ch.set_labels(c.xlabel.replace(f"({c.xunit})", f"({ux})"), c.ylabel.replace(f"({c.yunit})", f"({uy})"))
            for k in [k for k in ch.curves if k not in [s[0] for s in c.series] + ["标记"]]:
                ch.drop(k)
            for k, (n, a, b) in enumerate(c.series):
                ch.set(n, np.asarray(a, float) / kx, np.asarray(b, float) / ky, color=col[k + 1], style=Qt.PenStyle.DashLine if n.startswith(("平均", "CCR", "平衡点")) else Qt.PenStyle.SolidLine)
            ch.set("标记", [m[0] / kx for m in c.marks], [m[1] / ky for m in c.marks], color=col[0], symbol="o", line=False, size=9, legend=False)
            for t in getattr(ch, "es_txt", []):
                ch.pi.removeItem(t)
            ch.es_txt = []
            for a, b, t in [(m[0] / kx, m[1] / ky, m[2]) for m in c.marks]:
                import pyqtgraph as pg
                ti = pg.TextItem(t, color=theme.cur().text, anchor=(.5, 1.3))
                ti.setPos(np.log10(a) if c.logx and a > 0 else a, np.log10(b) if c.logy and b > 0 else b)
                ch.pi.addItem(ti, ignoreBounds=True)
                ch.es_txt.append(ti)
            ch.pi.enableAutoRange()

    # ---- 输出 ----
    def summary(self) -> list[tuple[str, str]]:
        """输入与结果文本，供复制、导出和实验报告使用。"""
        if not self.ctx:
            return []
        p = self.params[self.calc.id]
        r = [("计算器", self.calc.name)]
        for i in self.calc.visible(p):
            v = p[i.key]
            r.append((i.label, next((t for t, d in i.items if d == v), str(v)) if i.kind == "choice" else fmt(v, i.unit, 6) if isinstance(v, (int, float)) else str(v)))
        return r + [(s.label, s.text) for s in self.ctx.steps] + self.ctx.texts

    def copy(self) -> None:
        QGuiApplication.clipboard().setText("\n".join(f"{a}：{b}" for a, b in self.summary()))

    def export(self, path: str = "") -> None:
        if not self.ctx:
            return
        f = path or ask_save(self, "导出计算结果", f"{self.calc.name}.csv", "CSV 表格 (*.csv);;原理图 SVG (*.svg);;原理图 PNG (*.png)")
        if not f:
            return
        if f.endswith((".svg", ".png")):
            self.sch.export(f[-3:], f)
        else:
            with open(f, "w", newline="", encoding="utf-8-sig") as fh:
                csv.writer(fh).writerows(self.summary())
        log.info("已导出：%s", f)

    def on_theme(self) -> None:
        if self.calc:
            self.compute()

    def save_state(self) -> dict:
        return {"id": self.calc.id, "params": self.params}

    def load_state(self, d: dict) -> None:
        self.params = {k: {**BY_ID[k].defaults(), **v} for k, v in d.get("params", {}).items() if k in BY_ID}
        if d.get("id") in BY_ID:
            self.open(d["id"])
