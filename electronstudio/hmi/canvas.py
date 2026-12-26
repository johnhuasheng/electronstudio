"""组态画布：拖放、选择、移动、缩放、网格吸附、复制粘贴、撤销重做；运行时刷新与命令发送。"""
from __future__ import annotations

import copy
import json

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter, QPen
from PySide6.QtWidgets import QGraphicsScene, QGraphicsView

from ..ui import theme
from . import model as M
from .items import Item

MIME = "application/x-electronstudio-hmi"
CUR = {"tl": Qt.CursorShape.SizeFDiagCursor, "br": Qt.CursorShape.SizeFDiagCursor, "tr": Qt.CursorShape.SizeBDiagCursor, "bl": Qt.CursorShape.SizeBDiagCursor,
       "tc": Qt.CursorShape.SizeVerCursor, "bc": Qt.CursorShape.SizeVerCursor, "ml": Qt.CursorShape.SizeHorCursor, "mr": Qt.CursorShape.SizeHorCursor}


class Canvas(QGraphicsView):
    selected = Signal()
    edited = Signal()
    sent = Signal(str)
    blocked = Signal(str)

    def __init__(self):
        super().__init__()
        self.sc = QGraphicsScene(self)
        self.setScene(self.sc)
        self.setAcceptDrops(True)
        self.setMouseTracking(True)
        self.setRenderHints(QPainter.RenderHint.Antialiasing)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.MinimalViewportUpdate)
        self.grid, self.snap = 10, True
        self.running = False
        self.data = M.DataStore()
        self.conn = None
        self.allow = False
        self.hist = M.History()
        self.items_: list[Item] = []
        self._op = None
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.sc.selectionChanged.connect(self._sel_changed)
        self.set_project(M.new_project())
        theme.bus().changed.connect(self._theme)

    def _sel_changed(self) -> None:
        for i in self.items_:
            i.prepareGeometryChange()
        self.selected.emit()

    def _theme(self) -> None:
        self.resetCachedContent()
        self.viewport().update()

    # ---- 工程 ----
    def set_project(self, d: dict, keep_history: bool = False) -> None:
        sel = [self.items_.index(i) for i in self.selection()] if keep_history else []
        self.sc.blockSignals(True)
        self.sc.clear()
        self.items_ = []
        self.d = d
        self.sc.setSceneRect(-20, -20, d["width"] + 40, d["height"] + 40)
        for x in d["items"]:
            self._add(x)
        for k in sel:
            if k < len(self.items_):
                self.items_[k].setSelected(True)
        self.sc.blockSignals(False)
        if not keep_history:
            self.hist.reset(d)
        self.selected.emit()
        self.viewport().update()

    def _add(self, x: dict) -> Item:
        i = Item(x, self)
        self.sc.addItem(i)
        i.setZValue(len(self.items_))
        self.items_.append(i)
        return i

    def commit(self) -> None:
        """记录一次编辑。"""
        if self.hist.push(self.d):
            self.edited.emit()

    def undo(self) -> None:
        if not self.running and (d := self.hist.undo()):
            self.set_project(d, True)
            self.edited.emit()

    def redo(self) -> None:
        if not self.running and (d := self.hist.redo()):
            self.set_project(d, True)
            self.edited.emit()

    def selection(self) -> list[Item]:
        return [i for i in self.items_ if i.isSelected()]

    def _q(self, v: float) -> float:
        return round(v / self.grid) * self.grid if self.snap else round(v)

    def add_item(self, kind: str, pos: QPointF | None = None) -> Item:
        d = M.new_item(kind)
        if pos is None:
            c = self.mapToScene(self.viewport().rect().center())
            n = len(self.items_) % 8 * 20
            pos = QPointF(min(max(0, c.x() - d["w"] / 2 + n), self.d["width"] - d["w"]), min(max(0, c.y() - d["h"] / 2 + n), self.d["height"] - d["h"]))
        d["x"], d["y"] = float(self._q(pos.x())), float(self._q(pos.y()))
        self.d["items"].append(d)
        self.sc.clearSelection()
        i = self._add(d)
        i.setSelected(True)
        self.commit()
        return i

    def delete(self) -> None:
        s = self.selection()
        if self.running or not s:
            return
        for i in s:
            self.d["items"] = [x for x in self.d["items"] if x is not i.d]
            self.items_.remove(i)
            self.sc.removeItem(i)
        self.commit()
        self.selected.emit()

    def copy(self) -> None:
        s = self.selection()
        if s:
            # 用文本而非自定义 QMimeData：后者在程序退出时会被重复释放（PySide6 问题）
            QGuiApplication.clipboard().setText(json.dumps({MIME: [i.d for i in s]}, ensure_ascii=False))

    def paste(self, items: list | None = None, off: float = 20) -> None:
        if self.running:
            return
        if items is None:
            t = QGuiApplication.clipboard().text()
            if MIME not in t[:60]:
                return
            try:
                items = M.validate({**M.new_project(), "items": json.loads(t)[MIME]})["items"]
            except (ValueError, TypeError, KeyError):
                return
        self.sc.clearSelection()
        for x in copy.deepcopy(items):
            x["x"] += off
            x["y"] += off
            self.d["items"].append(x)
            self._add(x).setSelected(True)
        self.commit()

    def duplicate(self) -> None:
        self.paste([i.d for i in self.selection()])

    def select_all(self) -> None:
        for i in self.items_:
            i.setSelected(True)

    def order(self, top: bool) -> None:
        s = [i.d for i in self.selection()]
        if s:
            rest = [x for x in self.d["items"] if not any(x is y for y in s)]
            self.d["items"] = rest + s if top else s + rest
            n = len(rest) if top else 0
            self.set_project(self.d, True)
            self.sc.clearSelection()
            for i in self.items_[n:n + len(s)]:
                i.setSelected(True)
            self.commit()

    def align(self, how: str) -> None:
        s = self.selection()
        if len(s) < 2:
            return
        L, T = min(i.d["x"] for i in s), min(i.d["y"] for i in s)
        R, B = max(i.d["x"] + i.d["w"] for i in s), max(i.d["y"] + i.d["h"] for i in s)
        if how in ("hdist", "vdist") and len(s) > 2:
            k, w = ("x", "w") if how == "hdist" else ("y", "h")
            s.sort(key=lambda i: i.d[k])
            gap = (s[-1].d[k] - s[0].d[k] - sum(i.d[w] for i in s[:-1])) / (len(s) - 1)
            p = s[0].d[k]
            for i in s:
                i.d[k] = round(p, 1)
                p += i.d[w] + gap
        for i in s:
            if how == "left":
                i.d["x"] = L
            elif how == "right":
                i.d["x"] = R - i.d["w"]
            elif how == "top":
                i.d["y"] = T
            elif how == "bottom":
                i.d["y"] = B - i.d["h"]
            elif how == "size":
                i.prepareGeometryChange()
                i.d["w"], i.d["h"] = s[0].d["w"], s[0].d["h"]
            i.setPos(i.d["x"], i.d["y"])
        self.commit()

    # ---- 背景 ----
    def drawBackground(self, p: QPainter, r: QRectF) -> None:
        pal = theme.cur()
        p.fillRect(r, QColor(pal.bg))
        page = QRectF(0, 0, self.d["width"], self.d["height"])
        p.fillRect(page, QColor(pal.field))
        if not self.running and self.grid >= 5:
            c = QColor(pal.muted)
            c.setAlpha(60)
            p.setPen(QPen(c, 1))
            g = self.grid * (1 if self.grid * self.transform().m11() >= 8 else 2)
            v = r.intersected(page)
            pts = [QPointF(x, y) for x in range(int(v.left() // g * g), int(v.right()) + 1, g) for y in range(int(v.top() // g * g), int(v.bottom()) + 1, g)]
            if pts:
                p.drawPoints(pts)
        p.setPen(QPen(QColor(pal.border), 0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(page)

    def fit(self) -> None:
        self.fitInView(QRectF(-10, -10, self.d["width"] + 20, self.d["height"] + 20), Qt.AspectRatioMode.KeepAspectRatio)

    def wheelEvent(self, e) -> None:
        if e.modifiers() & Qt.KeyboardModifier.ControlModifier:
            k = 1.15 if e.angleDelta().y() > 0 else 1 / 1.15
            if .15 < self.transform().m11() * k < 6:
                self.scale(k, k)
        else:
            super().wheelEvent(e)

    # ---- 拖放 ----
    def dragEnterEvent(self, e) -> None:
        if e.mimeData().hasFormat(MIME + "-kind") and not self.running:
            e.acceptProposedAction()

    dragMoveEvent = dragEnterEvent

    def dropEvent(self, e) -> None:
        k = bytes(e.mimeData().data(MIME + "-kind")).decode()
        if k in M.TYPES:
            _, _, (w, h), _ = M.TYPES[k]
            self.add_item(k, self.mapToScene(e.position().toPoint()) - QPointF(w / 2, h / 2))
            e.acceptProposedAction()
            self.setFocus()

    # ---- 编辑操作 ----
    def _hit(self, pos) -> tuple[Item | None, str | None]:
        for i in reversed(self.selection()):
            q = i.mapFromScene(pos)
            for k, r in i.handles().items():
                if r.adjusted(-2, -2, 2, 2).contains(q):
                    return i, k
        for i in sorted(self.items_, key=lambda x: -x.zValue()):
            if QRectF(0, 0, i.d["w"], i.d["h"]).contains(i.mapFromScene(pos)):
                return i, None
        return None, None

    def mousePressEvent(self, e) -> None:
        if self.running or e.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(e)
            return
        self.setFocus()
        pos = self.mapToScene(e.position().toPoint())
        i, h = self._hit(pos)
        if i and h:
            self._op = ("size", pos, i, h, dict(i.d))
            return
        mod = e.modifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
        if i is None:
            if not mod:
                self.sc.clearSelection()
            self._op = ("band", pos)
            self._band = None
            return
        if mod:
            i.setSelected(not i.isSelected())
            return
        if not i.isSelected():
            self.sc.clearSelection()
            i.setSelected(True)
        self._op = ("move", pos, i, [(j, j.d["x"], j.d["y"]) for j in self.selection()])

    def mouseMoveEvent(self, e) -> None:
        if self.running:
            super().mouseMoveEvent(e)
            return
        pos = self.mapToScene(e.position().toPoint())
        o = self._op
        if o is None:
            i, h = self._hit(pos)
            self.viewport().setCursor(CUR[h] if h else Qt.CursorShape.SizeAllCursor if i and i.isSelected() else Qt.CursorShape.ArrowCursor)
            return
        if o[0] == "move":
            _, p0, lead, st = o
            x0, y0 = next((x, y) for j, x, y in st if j is lead)
            d = pos - p0
            dx, dy = self._q(x0 + d.x()) - x0, self._q(y0 + d.y()) - y0
            for j, x, y in st:
                j.d["x"], j.d["y"] = x + dx, y + dy
                j.setPos(j.d["x"], j.d["y"])
        elif o[0] == "size":
            _, _, i, h, z = o
            l, t, r, b = z["x"], z["y"], z["x"] + z["w"], z["y"] + z["h"]
            x, y = self._q(pos.x()), self._q(pos.y())
            if "l" in h[1]:
                l = min(x, r - 16)
            if h[1] == "r":
                r = max(x, l + 16)
            if h[0] == "t":
                t = min(y, b - 16)
            if h[0] == "b":
                b = max(y, t + 16)
            i.prepareGeometryChange()
            i.d.update(x=float(l), y=float(t), w=float(r - l), h=float(b - t))
            i.setPos(l, t)
            i.update()
        else:
            self._band = QRectF(o[1], pos).normalized()
            self.viewport().update()
        if o[0] != "band":
            self.selected.emit()

    def mouseReleaseEvent(self, e) -> None:
        if self.running:
            super().mouseReleaseEvent(e)
            return
        o, self._op = self._op, None
        if o and o[0] == "band":
            if self._band is not None:
                for i in self.items_:
                    if self._band.intersects(QRectF(i.d["x"], i.d["y"], i.d["w"], i.d["h"])):
                        i.setSelected(True)
            self._band = None
            self.viewport().update()
        elif o:
            self.commit()

    _band = None

    def drawForeground(self, p: QPainter, r) -> None:
        if self._band is not None:
            c = QColor(theme.cur().accent)
            p.setPen(QPen(c, 0))
            c.setAlpha(40)
            p.setBrush(c)
            p.drawRect(self._band)

    def keyPressEvent(self, e) -> None:
        d = {Qt.Key.Key_Left: (-1, 0), Qt.Key.Key_Right: (1, 0), Qt.Key.Key_Up: (0, -1), Qt.Key.Key_Down: (0, 1)}.get(e.key())
        if d and not self.running and self.selection():
            s = 1 if e.modifiers() & Qt.KeyboardModifier.AltModifier or not self.snap else self.grid
            for i in self.selection():
                i.d["x"] += d[0] * s
                i.d["y"] += d[1] * s
                i.setPos(i.d["x"], i.d["y"])
            self.commit()
            self.selected.emit()
        elif e.key() == Qt.Key.Key_Delete:
            self.delete()
        else:
            super().keyPressEvent(e)

    # ---- 运行 ----
    def set_running(self, on: bool) -> None:
        for i in self.items_:                       # 点动按钮按住时退出运行，补发松开命令
            if i.press and i.kind == "button" and i.p["rel"] and not i.p["confirm"]:
                self.command(i.p["rel"])
        self.sc.clearSelection()
        self.running = on
        self.data.clear()
        for i in self.items_:
            i.reset()
            i.setFlag(i.GraphicsItemFlag.ItemIsSelectable, not on)
        self.timer.start(50) if on else self.timer.stop()
        self.viewport().setCursor(Qt.CursorShape.ArrowCursor)
        self.viewport().update()

    def release(self) -> None:
        """关闭页面时先从场景移除控件，避免解释器退出阶段场景与 Python 对象销毁顺序不定。"""
        self.timer.stop()
        self.sc.blockSignals(True)
        for i in self.items_:
            self.sc.removeItem(i)
        self.items_ = []

    def _tick(self) -> None:
        for i in self.items_:
            i.refresh(self.data)

    def command(self, s: str) -> bool:
        """发送控制命令；未连接或未允许时不发送并给出原因。"""
        if not s:
            return False
        c = self.conn
        if c is None or not c.is_open:
            self.blocked.emit("设备未连接，命令未发送")
            return False
        if not c.is_sim and not self.allow:
            self.blocked.emit("未启用“允许控制真机”，命令未发送")
            return False
        if not c.send((s + self.d["eol"]).encode()):
            return False
        self.sent.emit(s)
        return True

    def confirm(self, title: str, cmd: str) -> None:
        from PySide6.QtWidgets import QMessageBox
        if QMessageBox.question(self, "确认操作", f"确定执行“{title}”？\n将发送命令 {cmd}") == QMessageBox.StandardButton.Yes:
            self.command(cmd)

    def ask_value(self, i: Item) -> None:
        from PySide6.QtWidgets import QInputDialog
        p = i.p
        v, ok = QInputDialog.getDouble(self, p["title"], f"输入 {p['lo']:g} 至 {p['hi']:g} 之间的数值", i.user or 0.0, p["lo"], p["hi"], max(0, min(9, p["dec"])))
        if ok and self.command(M.fmt_cmd(p["cmd"], v)):
            i.user, i._sent = v, True
            i.update()

    def image(self, k: float = 2.0) -> QImage:
        im = QImage(int(self.d["width"] * k), int(self.d["height"] * k), QImage.Format.Format_RGB32)
        p = QPainter(im)
        self.sc.render(p, QRectF(im.rect()), QRectF(0, 0, self.d["width"], self.d["height"]))
        p.end()
        return im
