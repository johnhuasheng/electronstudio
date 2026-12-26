"""STM32 可视化上位机：拖拽式组态编辑与运行。"""
from __future__ import annotations

import os

from PySide6.QtCore import QMimeData, QSignalBlocker, Qt
from PySide6.QtGui import QDrag
from PySide6.QtWidgets import QComboBox, QGridLayout, QLineEdit, QListWidget, QListWidgetItem, QMenu, QMessageBox, QPlainTextEdit, QStackedWidget, QVBoxLayout, QWidget

from ..core import logbus
from ..hmi import model as M
from ..hmi.canvas import MIME, Canvas
from ..hmi.cases import CASES
from ..io.link import hub
from ..io.virtual import DEVICES
from ..ui.icons import icon
from ..ui.widgets import (ColorButton, ConnCombo, ModulePage, SimBadge, ask_open, ask_save, button, check, combo, dspin, error, group, label, panel, row, spin, tool)

log = logbus.get("hmi")
FILT = "组态工程 (*.eshmi *.json);;所有文件 (*)"


class Palette(QListWidget):
    """控件库：拖到画布，或双击添加。"""

    def __init__(self):
        super().__init__()
        self.setDragEnabled(True)
        for k, (n, ic, _, _) in M.TYPES.items():
            it = QListWidgetItem(icon(ic), n)
            it.setData(Qt.ItemDataRole.UserRole, k)
            it.setToolTip("拖到画布，或双击添加")
            self.addItem(it)

    def startDrag(self, _):
        d, m = QDrag(self), QMimeData()
        m.setData(MIME + "-kind", self.currentItem().data(Qt.ItemDataRole.UserRole).encode())
        d.setMimeData(m)
        d.setPixmap(self.currentItem().icon().pixmap(32, 32))
        d.exec(Qt.DropAction.CopyAction)


class HmiPage(ModulePage):
    def __init__(self) -> None:
        super().__init__()
        self.path = ""
        self.dirty = False
        self.cv = Canvas()
        self.conn = None
        c = self.conn_box = ConnCombo(None, "选择设备")
        c.picked.connect(self._bind)
        c.setMinimumWidth(150)
        self.badge = SimBadge()
        self.k_allow = check("允许控制真机", self._allow, tip="未勾选时，发往真实设备的按钮、开关、滑动条命令都会被拦截")
        self.b_run = button("运行", self.toggle, "play", "primary")
        self.l_name = label("", "h2")
        self.l_msg = label("", "muted")
        self.edit_tools = [tool("undo", "撤销（Ctrl+Z）", self.cv.undo), tool("redo", "重做（Ctrl+Y）", self.cv.redo), tool("copy", "复制（Ctrl+C）", self.cv.copy), tool("trash", "删除（Delete）", self.cv.delete)]
        m = QMenu(self)
        for t, k in (("左对齐", "left"), ("右对齐", "right"), ("顶端对齐", "top"), ("底端对齐", "bottom"), ("水平等距", "hdist"), ("垂直等距", "vdist"), ("统一尺寸", "size")):
            m.addAction(t).triggered.connect(lambda _=0, k=k: self.cv.align(k))
        m.addSeparator()
        m.addAction("置于顶层").triggered.connect(lambda *_: self.cv.order(True))
        m.addAction("置于底层").triggered.connect(lambda *_: self.cv.order(False))
        b = button("排列", None, "grid")
        b.setMenu(m)
        self.edit_tools.append(b)
        f = QMenu(self)
        for t, fn in (("新建工程", self.new), ("打开…", self.open), ("保存", self.save), ("另存为…", lambda: self.save(True)), ("导出画面 PNG…", self.export_png)):
            f.addAction(t).triggered.connect(lambda _=0, fn=fn: fn())
        f.addSeparator()
        cm = f.addMenu("内置案例")
        for n in CASES:
            cm.addAction(n).triggered.connect(lambda _=0, n=n: self.open_case(n))
        bf = button("工程", None, "open")
        bf.setMenu(f)
        w = QWidget()
        l = QVBoxLayout(w)
        l.setContentsMargins(6, 6, 6, 4)
        l.addWidget(row(bf, self.b_run, c, self.k_allow, *self.edit_tools, tool("full", "适合窗口", self.cv.fit), None, self.badge))
        l.addWidget(self.cv, 1)
        l.addWidget(row(self.l_name, self.l_msg, None, label("Ctrl+滚轮缩放", "muted")))
        self.setCentralWidget(w)
        self.pal = Palette()
        self.pal.itemDoubleClicked.connect(lambda it: self.cv.running or self.cv.add_item(it.data(Qt.ItemDataRole.UserRole)))
        self.pal.setMinimumWidth(150)
        a = self.add_dock("控件库", self.pal, Qt.DockWidgetArea.LeftDockWidgetArea, "pal")
        self.prop = QStackedWidget()
        d = self.add_dock("属性", self.prop, name="prop")
        self.resizeDocks([a, d], [160, 300], Qt.Orientation.Horizontal)
        self.cv.selected.connect(self._props)
        self.cv.edited.connect(self._edited)
        self.cv.sent.connect(lambda s: self.l_msg.setText(f"已发送 {s}"))
        self.cv.blocked.connect(self.l_msg.setText)
        for k, fn in (("Ctrl+Z", self.cv.undo), ("Ctrl+Y", self.cv.redo), ("Ctrl+Shift+Z", self.cv.redo), ("Ctrl+C", self.cv.copy), ("Ctrl+V", self.cv.paste), ("Ctrl+D", self.cv.duplicate), ("Ctrl+A", self.cv.select_all)):
            self._sc(k, fn)
        self._shown = False
        self._sig = None
        self._title()
        self._props()

    def _sc(self, key, fn) -> None:
        """画布快捷键仅在画布有焦点时生效，避免与输入框冲突。"""
        from PySide6.QtGui import QKeySequence, QShortcut
        s = QShortcut(QKeySequence(key), self.cv)
        s.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        s.activated.connect(fn)

    # ---- 工程 ----
    def _title(self) -> None:
        self.l_name.setText(self.cv.d["name"] + (" *" if self.dirty else ""))

    def _edited(self) -> None:
        self.dirty = True
        self._title()
        self._props()

    def _discard(self) -> bool:
        return not self.dirty or QMessageBox.question(self, "未保存", "当前工程有未保存的修改，确定放弃？") == QMessageBox.StandardButton.Yes

    def load(self, d: dict, path: str = "") -> None:
        if self.cv.running:
            self.toggle()
        self.cv.set_project(M.validate(d))
        self.path, self.dirty = path, False
        self._title()
        self.l_msg.setText(self.cv.d["note"])
        self.l_msg.setToolTip(self.cv.d["note"])
        self.cv.fit()

    def new(self) -> None:
        if self._discard():
            self.load(M.new_project())

    def open_case(self, name: str, force: bool = False) -> None:
        if force or self._discard():
            self.load(CASES[name]())

    def open(self, f: str = "") -> None:
        if not f and not self._discard():
            return
        f = f or ask_open(self, "打开组态工程", FILT)
        if f:
            try:
                self.load(M.load(f), f)
            except (OSError, ValueError) as e:
                error(self, f"打开失败：{e}")

    def save(self, as_: bool = False, f: str = "") -> None:
        f = f or ("" if as_ else self.path) or ask_save(self, "保存组态工程", self.cv.d["name"] + ".eshmi", "组态工程 (*.eshmi);;JSON (*.json)")
        if not f:
            return
        try:
            M.save(f, self.cv.d)
        except OSError as e:
            error(self, f"保存失败：{e}")
            return
        self.path, self.dirty = f, False
        self._title()
        log.info("组态工程已保存：%s", f)

    def export_png(self) -> None:
        f = ask_save(self, "导出画面", self.cv.d["name"] + ".png", "PNG 图片 (*.png)")
        if f:
            self.cv.image().save(f)

    # ---- 连接与运行 ----
    def _bind(self, c) -> None:
        if self.conn is not None:
            for s, f in ((self.conn.samples, self._samples), (self.conn.stateChanged, self._state)):
                try:
                    s.disconnect(f)
                except (RuntimeError, TypeError):
                    pass
        self.conn = self.cv.conn = c
        self.k_allow.setChecked(False)
        self.cv.data.clear()
        if c is not None:
            c.samples.connect(self._samples)
            c.stateChanged.connect(self._state)
        self._state()

    def _state(self, *_) -> None:
        c = self.conn
        self.badge.set(c.is_sim if c and c.is_open else None)
        if c and not c.is_open and self.cv.running:
            self.l_msg.setText("设备未连接" if c.state == "closed" else "连接中断，正在重连…")
        self.k_allow.setEnabled(bool(c and not c.is_sim))

    def _allow(self, on: bool) -> None:
        if on and QMessageBox.question(self, "允许控制真实设备", "启用后，画面上的按钮、开关和滑动条会立即向真实设备发送命令，可能使电机、加热器等动作。\n请确认现场安全。是否启用？") != QMessageBox.StandardButton.Yes:
            self.k_allow.setChecked(False)
            return
        self.cv.allow = on

    def _samples(self, b) -> None:
        if self.cv.running:
            self.cv.data.feed(b)

    def toggle(self) -> None:
        on = not self.cv.running
        if on and self.conn is None:
            dev = self.cv.d["device"]
            if dev in DEVICES and QMessageBox.question(self, "选择设备", f"尚未选择设备。是否启动虚拟设备“{DEVICES[dev].title}”进行模拟运行？") == QMessageBox.StandardButton.Yes:
                self.run_virtual()
                return
            if dev not in DEVICES:
                self.l_msg.setText("尚未选择设备，数据控件不会更新")
        self.cv.set_running(on)
        self.b_run.setText("停止" if on else "运行")
        self.b_run.setProperty("kind", "danger" if on else "primary")
        self.b_run.setProperty("ic", "stop" if on else "play")
        self.b_run.setIcon(icon("stop" if on else "play", "#ffffff"))
        self.b_run.style().unpolish(self.b_run)
        self.b_run.style().polish(self.b_run)
        for w in self.edit_tools:
            w.setEnabled(not on)
        self.pal.setEnabled(not on)
        self.prop.setEnabled(not on)

    def run_virtual(self) -> None:
        """启动工程对应的虚拟设备并运行。"""
        c = hub().ensure_virtual(self.cv.d["device"])
        self.conn_box.set_conn(c)
        self._bind(c)
        if not self.cv.running:
            self.toggle()

    # ---- 属性面板 ----
    def _props(self) -> None:
        s = self.cv.selection()
        sig = tuple(id(i) for i in s) if s else ("page", id(self.cv.d))
        if sig == self._sig and s:
            self._geom(s)
            return
        self._sig = sig
        while self.prop.count():
            w = self.prop.widget(0)
            self.prop.removeWidget(w)
            w.deleteLater()
        self.prop.addWidget(self._item_panel(s) if s else self._page_panel())

    def _geom(self, s) -> None:
        if len(s) == 1 and hasattr(self, "g"):
            for k, w in self.g.items():
                with QSignalBlocker(w):
                    w.setValue(int(s[0].d[k]))

    def _page_panel(self) -> QWidget:
        d = self.cv.d
        self.g = {}

        def st(k, v):
            d[k] = v
            if k in ("width", "height"):
                self.cv.sc.setSceneRect(-20, -20, d["width"] + 40, d["height"] + 40)
                self.cv.viewport().update()
            self.cv.commit()
        nm = QLineEdit(d["name"])
        nm.editingFinished.connect(lambda: nm.text() != d["name"] and st("name", nm.text()))
        note = QPlainTextEdit(d["note"])
        note.setFixedHeight(90)
        note.textChanged.connect(lambda: st("note", note.toPlainText()))
        w, h = spin(200, 8000, d["width"], lambda: st("width", w.value()), " px"), spin(150, 8000, d["height"], lambda: st("height", h.value()), " px")
        e = combo([("\\n", "\n"), ("\\r\\n", "\r\n"), ("无", "")], lambda: st("eol", e.currentData()), d["eol"])
        dv = combo([("无", "")] + [(x.title, k) for k, x in DEVICES.items()], lambda: st("device", dv.currentData()), d["device"])
        g = combo([(f"{k} px", k) for k in (5, 10, 20, 40)], lambda: (setattr(self.cv, "grid", g.currentData()), self.cv.viewport().update()), self.cv.grid)
        k = check("吸附到网格", lambda v: setattr(self.cv, "snap", v), self.cv.snap)
        return panel(group("工程", ("名称", nm), ("说明", note)), group("画布", ("宽度", w), ("高度", h), ("网格", g), k), group("通信", ("命令结尾", e), ("虚拟设备", dv)),
                     label("从左侧拖入控件。选中控件后可在此修改属性。\nCtrl+C/V 复制粘贴，Ctrl+D 就地复制，方向键微调（Alt 为 1 px），Shift 或 Ctrl 多选。", "muted", True), width=280)

    def _item_panel(self, s) -> QWidget:
        same = len({i.kind for i in s}) == 1
        it = s[0]

        def geo(k):
            def f():
                for i in s:
                    i.prepareGeometryChange()
                    i.d[k] = float(self.g[k].value())
                    i.setPos(i.d["x"], i.d["y"])
                    i.update()
                self.cv.commit()
            return f
        self.g = {k: spin(-8000, 8000, int(it.d[k]), geo(k)) if k in "xy" else spin(16, 8000, int(it.d[k]), geo(k)) for k in "xywh"}
        w = QWidget()
        gl = QGridLayout(w)
        gl.setContentsMargins(0, 0, 0, 0)
        for x in self.g.values():
            x.setMinimumWidth(64)
        for n, (k, t) in enumerate((("x", "X"), ("y", "Y"), ("w", "宽"), ("h", "高"))):
            gl.addWidget(label(t), n // 2, n % 2 * 2)
            gl.addWidget(self.g[k], n // 2, n % 2 * 2 + 1)
        ws = [label(M.TYPES[it.kind][0] if same else f"已选中 {len(s)} 个控件", "h2"), group("位置与尺寸", w)]
        if same:
            ws.append(group("属性", *[(p.label, self._editor(p, s)) for p in M.TYPES[it.kind][3]]))
        return panel(*ws, width=280)

    def _editor(self, p: M.Prop, s) -> QWidget:
        v = s[0].p[p.key]

        def put(x):
            old = [dict(i.p) for i in s]
            for i in s:
                i.p[p.key] = x
                if "lo" in i.p and i.p["lo"] >= i.p["hi"]:
                    for j, o in zip(s, old):
                        j.p.update(o)
                    self.l_msg.setText("最小值必须小于最大值，修改未生效")
                    return
                i._key = None
                i.update()
            self.cv.commit()
        if p.kind == "float":
            w = dspin(-1e9, 1e9, v, None, "", 1.0, 6 if p.key in ("k", "b") else 3)
            w.valueChanged.connect(put)
        elif p.kind == "int":
            w = spin(-100000, 100000, v)
            w.valueChanged.connect(put)
        elif p.kind == "bool":
            w = check("", put, v)
        elif p.kind == "choice":
            w = combo(list(p.items), None, v)
            w.currentIndexChanged.connect(lambda _=0: put(w.currentData()))
        elif p.kind == "color":
            c = ColorButton(v or "#d9dde3", put)
            w = row(c, tool("undo", "跟随主题", lambda: put("")) if p.default == "" else None, None)
        elif p.kind in ("var", "vars"):
            w = QComboBox()
            w.setEditable(True)
            w.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            w.setMinimumContentsLength(8)
            ns = list(self.conn.variables) if self.conn else []
            w.addItems(ns)
            w.setEditText(v)
            if p.kind == "vars":                       # 从下拉选择时追加到列表
                w.activated.connect(lambda k: (w.setEditText(", ".join(dict.fromkeys([*M.names(s[0].p[p.key]), ns[k]]))), put(w.currentText())))
            else:
                w.activated.connect(lambda k: put(w.currentText()))
            w.lineEdit().editingFinished.connect(lambda: w.currentText() != s[0].p[p.key] and put(w.currentText()))
        elif p.kind == "text":
            w = QPlainTextEdit(v)
            w.setFixedHeight(64)
            w.textChanged.connect(lambda: put(w.toPlainText()))
        else:
            w = QLineEdit(v)

            def done():
                x = w.text()
                if x == s[0].p[p.key]:
                    return
                if p.key == "cmd" and "{" in x:
                    try:
                        M.fmt_cmd(x, 1.0)
                    except ValueError as e:
                        self.l_msg.setText(str(e))
                        return
                put(x)
            w.editingFinished.connect(done)
        if p.tip:
            w.setToolTip(p.tip)
        if p.kind != "color":
            w.setMinimumWidth(80)
        return w

    # ---- 页面生命周期 ----
    def on_shown(self, v: bool) -> None:
        if v and not self._shown:
            self._shown = True
            from PySide6.QtCore import QTimer
            QTimer.singleShot(0, self.cv.fit)

    def on_theme(self) -> None:
        for i in range(self.pal.count()):
            it = self.pal.item(i)
            it.setIcon(icon(M.TYPES[it.data(Qt.ItemDataRole.UserRole)][1]))

    def save_state(self) -> dict:
        return {"project": self.cv.d, "path": self.path if os.path.exists(self.path) else "", "dirty": self.dirty}

    def load_state(self, d: dict) -> None:
        if d.get("project"):
            try:
                self.load(d["project"], d.get("path", ""))
                self.dirty = d.get("dirty", False)
                self._title()
            except ValueError as e:
                log.warning("组态工程恢复失败：%s", e)

    def shutdown(self) -> None:
        self._bind(None)
        self.cv.release()
