"""通用控件与模块页基类。"""
from __future__ import annotations

import base64
from typing import Callable, Iterable

from PySide6.QtCore import QByteArray, QEvent, QObject, QSignalBlocker, Qt, Signal
from PySide6.QtGui import QAction, QColor, QKeySequence
from PySide6.QtWidgets import (QAbstractSpinBox, QCheckBox, QColorDialog, QComboBox, QDockWidget, QDoubleSpinBox, QFileDialog,
                               QFormLayout, QFrame, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMainWindow, QMessageBox, QPushButton,
                               QScrollArea, QStackedWidget, QSizePolicy, QSpinBox, QTableWidget, QTableWidgetItem, QToolButton, QVBoxLayout, QWidget)

from ..core import paths, units
from ..core.settings import settings
from ..io.link import Connection, hub
from . import theme
from .icons import icon


class NoWheel(QObject):
    """未获得焦点的输入控件不响应滚轮，避免滚动面板时误改参数。"""

    def eventFilter(self, o, e):
        if e.type() == QEvent.Type.Wheel and isinstance(o, (QAbstractSpinBox, QComboBox)) and not o.hasFocus():
            e.ignore()
            return True
        return False


_nowheel = NoWheel()


def guard_wheel(w: QWidget) -> None:
    w.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    w.installEventFilter(_nowheel)


def label(text: str = "", role: str | None = None, wrap: bool = False, select: bool = False) -> QLabel:
    w = QLabel(text)
    if role:
        w.setProperty("role", role)
    w.setWordWrap(wrap)
    if select:
        w.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return w


def set_role(w: QWidget, role: str) -> None:
    if w.property("role") != role:
        w.setProperty("role", role)
        w.style().unpolish(w)
        w.style().polish(w)


def button(text: str, slot: Callable | None = None, ic: str | None = None, kind: str | None = None, tip: str = "",
           checkable: bool = False) -> QPushButton:
    b = QPushButton(text)
    if ic:
        b.setIcon(icon(ic, "#ffffff" if kind else None))
        b.setProperty("ic", ic)
    if kind:
        b.setProperty("kind", kind)
    if tip:
        b.setToolTip(tip)
    b.setCheckable(checkable)
    if slot:
        (b.toggled if checkable else b.clicked).connect((lambda v: slot(v)) if checkable else (lambda *_: slot()))
    return b


def tool(ic: str, tip: str, slot: Callable | None = None, checkable: bool = False, text: str = "") -> QToolButton:
    b = QToolButton()
    b.setIcon(icon(ic))
    b.setProperty("ic", ic)
    b.setToolTip(tip)
    b.setCheckable(checkable)
    if text:
        b.setText(text)
        b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
    if slot:
        (b.toggled if checkable else b.clicked).connect((lambda v: slot(v)) if checkable else (lambda *_: slot()))
    return b


def combo(items: Iterable, slot: Callable | None = None, cur=None, editable: bool = False) -> QComboBox:
    """items: [文本] 或 [(文本, 数据)]。"""
    c = QComboBox()
    for it in items:
        if isinstance(it, tuple):
            c.addItem(it[0], it[1])
        else:
            c.addItem(str(it), it)
    c.setEditable(editable)
    c.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    c.setMinimumContentsLength(6)
    if cur is not None:
        set_combo(c, cur)
    if slot:
        c.currentIndexChanged.connect(lambda *_: slot())
    guard_wheel(c)
    return c


def set_combo(c: QComboBox, data) -> None:
    i = c.findData(data)
    if i >= 0:
        c.setCurrentIndex(i)
    elif c.isEditable():
        c.setEditText(str(data))


def spin(lo: int, hi: int, val: int, slot: Callable | None = None, suffix: str = "", step: int = 1) -> QSpinBox:
    s = QSpinBox()
    s.setRange(lo, hi)
    s.setValue(val)
    s.setSingleStep(step)
    s.setSuffix(suffix)
    s.setKeyboardTracking(False)
    if slot:
        s.valueChanged.connect(lambda *_: slot())
    guard_wheel(s)
    return s


def dspin(lo: float, hi: float, val: float, slot: Callable | None = None, suffix: str = "", step: float = 0.1,
          dec: int = 3) -> QDoubleSpinBox:
    s = QDoubleSpinBox()
    s.setDecimals(dec)
    s.setRange(lo, hi)
    s.setValue(val)
    s.setSingleStep(step)
    s.setSuffix(suffix)
    s.setKeyboardTracking(False)
    if slot:
        s.valueChanged.connect(lambda *_: slot())
    guard_wheel(s)
    return s


def check(text: str, slot: Callable | None = None, on: bool = False, tip: str = "") -> QCheckBox:
    c = QCheckBox(text)
    c.setChecked(on)
    c.setToolTip(tip)
    if slot:
        c.toggled.connect(lambda v: slot(v))
    return c


class UnitEdit(QLineEdit):
    """带工程单位的数值输入：可键入 4.7k、100n、1e-3。"""
    changed = Signal(float)

    def __init__(self, value: float, unit: str = "", lo: float = -1e30, hi: float = 1e30, slot: Callable | None = None, digits: int = 6):
        super().__init__()
        self.unit, self.lo, self.hi, self.digits = unit, lo, hi, digits
        self._v = value
        self._show()
        self.editingFinished.connect(self._commit)
        self.textEdited.connect(lambda *_: self._mark(False))
        self.setToolTip("可输入词头，例如 4.7k、100n、2M")
        if slot:
            self.changed.connect(lambda *_: slot())

    def _show(self) -> None:
        s = units.fmt(self._v, self.unit, self.digits)
        num, _, u = s.partition(" ")
        if "." in num and "e" not in num:
            num = num.rstrip("0").rstrip(".")
        self.setText(f"{num} {u}".strip())

    def _mark(self, bad: bool) -> None:
        if bool(self.property("invalid")) != bad:
            self.setProperty("invalid", bad)
            self.style().unpolish(self)
            self.style().polish(self)

    def _commit(self) -> None:
        try:
            v = units.parse(self.text(), self.unit)
            if not self.lo <= v <= self.hi:
                raise ValueError
        except ValueError:
            self._mark(True)
            return
        self._mark(False)
        ch = v != self._v
        self._v = v
        self._show()
        if ch:
            self.changed.emit(v)

    def value(self) -> float:
        return self._v

    def set_value(self, v: float) -> None:
        self._v = float(v)
        self._mark(False)
        self._show()


class ColorButton(QToolButton):
    picked = Signal(str)

    def __init__(self, color: str, slot: Callable | None = None):
        super().__init__()
        self.setFixedSize(26, 22)
        self.setToolTip("更改颜色")
        self.set_color(color)
        self.clicked.connect(self._pick)
        if slot:
            self.picked.connect(slot)

    def set_color(self, c: str) -> None:
        self.color = c
        self.setStyleSheet(f"QToolButton{{background:{c};border:1px solid {theme.cur().border};border-radius:3px;}}")

    def _pick(self) -> None:
        c = QColorDialog.getColor(QColor(self.color), self, "选择颜色")
        if c.isValid():
            self.set_color(c.name())
            self.picked.emit(c.name())


def row(*ws, stretch: int | None = None, margins=(0, 0, 0, 0), spacing: int = 6) -> QWidget:
    w = QWidget()
    w.setObjectName("row")
    l = QHBoxLayout(w)
    l.setContentsMargins(*margins)
    l.setSpacing(spacing)
    for i, x in enumerate(ws):
        if x is None:
            l.addStretch(1)
        elif isinstance(x, str):
            l.addWidget(label(x))
        else:
            l.addWidget(x, 1 if stretch == i else 0)
    return w


def col(*ws, margins=(0, 0, 0, 0), spacing: int = 6, stretch: int | None = None) -> QWidget:
    w = QWidget()
    w.setObjectName("row")
    l = QVBoxLayout(w)
    l.setContentsMargins(*margins)
    l.setSpacing(spacing)
    for i, x in enumerate(ws):
        if x is None:
            l.addStretch(1)
        else:
            l.addWidget(x, 1 if stretch == i else 0)
    return w


def group(title: str, *rows) -> QGroupBox:
    """rows: (标签, 控件) 或单个控件。"""
    g = QGroupBox(title)
    f = QFormLayout(g)
    f.setContentsMargins(8, 8, 8, 8)
    f.setHorizontalSpacing(8)
    f.setVerticalSpacing(6)
    f.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    f.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
    for r in rows:
        if isinstance(r, tuple):
            f.addRow(r[0], r[1])
        else:
            f.addRow(r)
    return g


class FitStack(QStackedWidget):
    """高度跟随当前页，而不是最高的一页。"""

    def __init__(self):
        super().__init__()
        self.currentChanged.connect(lambda _: self.updateGeometry())

    def sizeHint(self):
        w = self.currentWidget()
        return w.sizeHint() if w else super().sizeHint()

    def minimumSizeHint(self):
        w = self.currentWidget()
        return w.minimumSizeHint() if w else super().minimumSizeHint()


class _Panel(QScrollArea):
    """没有横向滚动条，因此最小宽度跟随内容，避免控件右侧被裁掉。"""

    def __init__(self, width: int):
        super().__init__()
        self._w = width
        self.setMinimumWidth(width)

    def _fit(self) -> None:
        need = self.widget().minimumSizeHint().width() + self.verticalScrollBar().sizeHint().width() + 2
        self.setMinimumWidth(min(self._w + 90, max(self._w, need)))

    def showEvent(self, e):
        super().showEvent(e)
        self._fit()

    def eventFilter(self, o, e):
        if e.type() == QEvent.Type.LayoutRequest:
            self._fit()
        return super().eventFilter(o, e)


def panel(*ws, stretch_end: bool = True, width: int = 300) -> QScrollArea:
    """右侧参数面板：可滚动。"""
    body = QWidget()
    body.setObjectName("panelBody")
    l = QVBoxLayout(body)
    l.setContentsMargins(10, 8, 10, 10)
    l.setSpacing(8)
    for w in ws:
        l.addWidget(w)
    if stretch_end:
        l.addStretch(1)
    s = _Panel(width)
    s.setObjectName("panel")
    s.setWidget(body)
    body.installEventFilter(s)
    s.setWidgetResizable(True)
    s.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    return s


def table(headers: list[str], rows: int = 0, edit: bool = False, stretch: bool = True) -> QTableWidget:
    t = QTableWidget(rows, len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.verticalHeader().setDefaultSectionSize(26)
    t.verticalHeader().setVisible(False)
    t.setAlternatingRowColors(True)
    if stretch:
        t.horizontalHeader().setSectionResizeMode(t.horizontalHeader().ResizeMode.Stretch)
    if not edit:
        t.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
    return t


def put(t: QTableWidget, r: int, c: int, text, align_right: bool = False, color: str | None = None, tip: str = "") -> None:
    it = t.item(r, c)
    if it is None:
        it = QTableWidgetItem()
        t.setItem(r, c, it)
    s = str(text)
    if it.text() != s:
        it.setText(s)
    if align_right:
        it.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    if color:
        it.setForeground(QColor(color))
    if it.toolTip() != tip:
        it.setToolTip(tip)


def ask_save(parent, title: str, name: str, filt: str) -> str:
    d = settings().get("last_dir") or str(paths.documents_dir())
    f, sel = QFileDialog.getSaveFileName(parent, title, f"{d}/{name}", filt)
    if f:
        import os
        import re
        if not os.path.splitext(f)[1]:
            m = re.search(r"\*(\.\w+)", sel)
            f += m.group(1) if m else ""
        settings().set("last_dir", os.path.dirname(f))
    return f


def ask_open(parent, title: str, filt: str) -> str:
    d = settings().get("last_dir") or str(paths.documents_dir())
    f, _ = QFileDialog.getOpenFileName(parent, title, d, filt)
    if f:
        import os
        settings().set("last_dir", os.path.dirname(f))
    return f


def error(parent, text: str, title: str = "操作未完成") -> None:
    QMessageBox.warning(parent, title, text)


class ConnCombo(QComboBox):
    """选择已建立的设备连接；带快捷“虚拟设备”入口。"""
    picked = Signal(object)

    def __init__(self, virtual: list[str] | None = None, none_text: str = "未选择设备"):
        super().__init__()
        from ..io.virtual import DEVICES
        self._virt = virtual if virtual is not None else list(DEVICES)
        self._none = none_text
        self._dev = DEVICES
        self.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.setMinimumContentsLength(14)
        self.setToolTip("设备在“串口调试助手”或“网络调试”页中建立；虚拟设备可直接在此启动")
        guard_wheel(self)
        self._conn: Connection | None = None
        self.refresh()
        hub().changed.connect(self.refresh)
        self.activated.connect(self._act)

    def refresh(self) -> None:
        with QSignalBlocker(self):
            self.clear()
            self.addItem(self._none, None)
            have = set()
            for c in hub().items:
                self.addItem(("● " if c.is_open else "○ ") + c.name, c)
                if c.is_sim:
                    have.add(c.transport.device_key)
            for k in self._virt:
                if k not in have:
                    self.addItem(f"＋ 启动虚拟设备：{self._dev[k].title}", "virt:" + k)
            if self._conn is not None and self._conn not in hub().items:
                self._conn = None
            i = self.findData(self._conn) if self._conn else 0
            self.setCurrentIndex(max(0, i))

    def _act(self, i: int) -> None:
        d = self.itemData(i)
        if isinstance(d, str):
            d = hub().ensure_virtual(d[5:])
        self.set_conn(d)
        self.picked.emit(d)

    def conn(self) -> Connection | None:
        return self._conn

    def set_conn(self, c: Connection | None) -> None:
        self._conn = c
        self.refresh()


class SimBadge(QLabel):
    """真实/模拟状态标识。"""

    def __init__(self):
        super().__init__()
        self.set(None)

    def set(self, sim: bool | None, text: str | None = None) -> None:
        self.setVisible(sim is not None)
        if sim is None:
            return
        self.setText(text or ("模拟数据" if sim else "真实设备"))
        set_role(self, "sim" if sim else "real")
        self.setMinimumWidth(self.fontMetrics().horizontalAdvance(self.text()) + 20)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)


class ModulePage(QMainWindow):
    """功能页基类：中央工作区 + 可停靠参数面板；负责保存/恢复布局与状态。"""
    title = ""

    def __init__(self) -> None:
        super().__init__(None, Qt.WindowType.Widget)
        self.setDockNestingEnabled(True)
        self.setDockOptions(QMainWindow.DockOption.AnimatedDocks | QMainWindow.DockOption.AllowTabbedDocks |
                            QMainWindow.DockOption.AllowNestedDocks)
        self.docks: list[QDockWidget] = []
        theme.bus().changed.connect(self._retheme)

    def add_dock(self, title: str, w: QWidget, area=Qt.DockWidgetArea.RightDockWidgetArea, name: str = "") -> QDockWidget:
        d = QDockWidget(title, self)
        d.setObjectName(name or f"dock{len(self.docks)}")
        d.setWidget(w)
        self.addDockWidget(area, d)
        self.docks.append(d)
        return d

    def _retheme(self) -> None:
        for b in self.findChildren(QToolButton) + self.findChildren(QPushButton):
            ic = b.property("ic")
            if ic:
                b.setIcon(icon(ic, "#ffffff" if b.property("kind") else None))
        self.on_theme()

    def shortcut(self, key: str, fn: Callable) -> None:
        a = QAction(self)
        a.setShortcut(QKeySequence(key))
        a.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        a.triggered.connect(lambda *_: fn())
        self.addAction(a)

    # 子类按需覆盖
    def on_theme(self) -> None: ...
    def save_state(self) -> dict: return {}
    def load_state(self, d: dict) -> None: ...
    def on_shown(self, visible: bool) -> None: ...
    def shutdown(self) -> None: ...

    def dump(self) -> dict:
        return {"dock": bytes(self.saveState().toBase64()).decode(), "state": self.save_state()}

    def restore(self, d: dict) -> None:
        if d.get("dock"):
            self.restoreState(QByteArray(base64.b64decode(d["dock"])))
        self.load_state(d.get("state") or {})


def hline() -> QFrame:
    f = QFrame()
    f.setFixedHeight(1)
    f.setStyleSheet(f"background:{theme.cur().border};")
    return f


def expand(w: QWidget) -> QWidget:
    w.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
    return w
