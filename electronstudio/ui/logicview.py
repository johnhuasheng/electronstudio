"""逻辑波形控件：多通道时序、解码标注、脉宽悬停测量、A/B 标记。"""
from __future__ import annotations

import bisect

import numpy as np
from PySide6.QtCore import QLineF, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QAbstractScrollArea

from ..core.units import fmt
from ..dsp.logic import Ann, LogicData
from . import theme

NAME_W, AXIS_H, ROW_H, ANN_H = 118, 26, 34, 22


class LogicView(QAbstractScrollArea):
    moved = Signal()
    markers = Signal()

    def __init__(self):
        super().__init__()
        self.d: LogicData | None = None
        self.t0, self.spp = 0.0, 1.0            # 左边缘采样序号、每像素采样数
        self.anns: list[tuple[int, str, list[Ann]]] = []        # (所属通道, 标题, 标注)
        self.mark: dict[str, float | None] = {"A": None, "B": None, "T": None}
        self.hover: tuple | None = None
        self._drag = None
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.horizontalScrollBar().valueChanged.connect(self._hs)
        self.verticalScrollBar().valueChanged.connect(lambda _: self.viewport().update())
        self._busy = False
        self.setMinimumHeight(260)
        theme.bus().changed.connect(self.viewport().update)

    def set_data(self, d: LogicData | None) -> None:
        self.d, self.anns, self.hover = d, [], None
        self.mark = dict.fromkeys(self.mark)
        self.fit()

    def set_anns(self, anns) -> None:
        self.anns = anns
        for _, _, a in anns:
            a.sort(key=lambda x: x.a)
        self._keys = [[x.a for x in a] for _, _, a in anns]
        self._sync()

    # ---- 坐标 ----
    def plot_w(self) -> int:
        return max(50, self.viewport().width() - NAME_W)

    def x(self, t):
        return NAME_W + (np.asarray(t, float) - self.t0) / self.spp

    def t(self, x: float) -> float:
        return self.t0 + (x - NAME_W) * self.spp

    def fit(self) -> None:
        if self.d:
            self.t0, self.spp = 0.0, max(self.d.n, 1) / self.plot_w()
        self._sync()

    def goto(self, a: float, b: float | None = None) -> None:
        if b is not None:
            self.spp = max(0.02, max(b - a, 20) * 6 / self.plot_w())
        self.t0 = (a if b is None else (a + b) / 2) - self.spp * self.plot_w() / 2
        self._sync()

    def zoom(self, k: float, at: float | None = None) -> None:
        if not self.d:
            return
        at = NAME_W + self.plot_w() / 2 if at is None else at
        t = self.t(at)
        self.spp = min(max(self.d.n, 100) / self.plot_w() * 1.2, max(0.02, self.spp * k))
        self.t0 = t - (at - NAME_W) * self.spp
        self._sync()

    def rows(self) -> list[tuple[float, int, int]]:
        """[(y, 通道, 标注组序号或 -1)]"""
        out, y = [], AXIS_H - self.verticalScrollBar().value()
        for c in range(len(self.d.lines) if self.d else 0):
            out.append((y, c, -1))
            y += ROW_H
            for k, (ch, _, _) in enumerate(self.anns):
                if ch == c:
                    out.append((y, c, k))
                    y += ANN_H
        self._h = y + self.verticalScrollBar().value()
        return out

    def _sync(self) -> None:
        if self.d:
            span = self.plot_w() * self.spp
            self.t0 = min(max(self.t0, -span * 0.05), max(0.0, self.d.n - span * 0.95))
            self._busy = True
            h = self.horizontalScrollBar()
            h.setRange(0, 100000)
            tot = max(1.0, self.d.n - span)
            h.setPageStep(int(min(1e6, 1e5 * span / tot)))
            h.setValue(int(1e5 * self.t0 / tot))
            self._busy = False
            self.rows()
            v = self.verticalScrollBar()
            v.setRange(0, max(0, int(self._h - self.viewport().height())))
            v.setPageStep(self.viewport().height())
        self.viewport().update()
        self.moved.emit()

    def _hs(self, v: int) -> None:
        if not self._busy and self.d:
            self.t0 = v / 1e5 * max(1.0, self.d.n - self.plot_w() * self.spp)
            self.viewport().update()
            self.moved.emit()

    def resizeEvent(self, e):
        self._sync()

    # ---- 绘制 ----
    def paintEvent(self, _):
        p, pal = QPainter(self.viewport()), theme.cur()
        W, H = self.viewport().width(), self.viewport().height()
        p.fillRect(0, 0, W, H, QColor(pal.plot))
        if not self.d:
            p.setPen(QColor(pal.muted))
            p.setFont(theme.ui_font(11))
            p.drawText(QRectF(0, 0, W, H), Qt.AlignmentFlag.AlignCenter, "导入逻辑采样文件，或生成演示信号")
            return
        ta, tb = self.t0, self.t0 + self.plot_w() * self.spp
        cols = theme.ch_colors()
        p.setFont(theme.mono(8.5))
        rows = self.rows()
        p.save()
        p.setClipRect(NAME_W, AXIS_H, W - NAME_W, H - AXIS_H)
        self._grid(p, ta, tb, H)
        for y, c, k in rows:
            if y > H or y + ROW_H < AXIS_H:
                continue
            if k < 0:
                self._wave(p, self.d.lines[c], y, ta, tb, QColor(cols[c % 16]))
            else:
                self._ann(p, k, y, ta, tb)
        self._marks(p, H)
        if self.hover:
            y, a, b, _ = self.hover
            p.setPen(QPen(QColor(pal.text), 1))
            xa, xb, m = float(self.x(a)), float(self.x(b)), y + ROW_H / 2
            p.drawLine(QPointF(max(NAME_W, xa), m), QPointF(min(W, xb), m))
            for xx, s in ((xa, 5), (xb, -5)):
                p.drawLine(QPointF(xx, m), QPointF(xx + s, m - 4))
                p.drawLine(QPointF(xx, m), QPointF(xx + s, m + 4))
        p.restore()
        p.fillRect(0, 0, NAME_W - 1, H, QColor(pal.panel))
        p.setPen(QColor(pal.border))
        p.drawLine(NAME_W - 1, 0, NAME_W - 1, H)
        for y, c, k in rows:
            if y < AXIS_H - 4 and k < 0 and y + ROW_H < AXIS_H:
                continue
            if k < 0:
                p.setPen(QColor(cols[c % 16]))
                p.drawText(QRectF(8, y, NAME_W - 14, ROW_H), Qt.AlignmentFlag.AlignVCenter, f"{c}  {self.d.names[c]}")
                p.setPen(QColor(pal.border))
                p.drawLine(QPointF(0, y), QPointF(NAME_W, y))
            else:
                p.setPen(QColor(pal.muted))
                p.drawText(QRectF(22, y, NAME_W - 26, ANN_H), Qt.AlignmentFlag.AlignVCenter, self.anns[k][1])
        p.fillRect(0, 0, W, AXIS_H, QColor(pal.panel))
        self._axis(p, ta, tb)
        if self.d.simulated:
            p.setPen(QColor(pal.warn))
            p.setFont(theme.ui_font(8.5, True))
            p.drawText(QRectF(8, 0, NAME_W, AXIS_H), Qt.AlignmentFlag.AlignVCenter, "模拟数据")
        if self.hover:
            s = self.hover[3]
            p.setFont(theme.mono(8.5))
            fm = p.fontMetrics()
            w, h = max(fm.horizontalAdvance(x) for x in s) + 16, 16 * len(s) + 8
            x = min(W - w - 6, max(NAME_W + 6, float(self.x((self.hover[1] + self.hover[2]) / 2)) - w / 2))
            y = self.hover[0] + ROW_H + 3 if self.hover[0] + ROW_H + h < H else self.hover[0] - h - 3
            p.setPen(QColor(pal.border))
            p.setBrush(QColor(pal.panel))
            p.drawRoundedRect(QRectF(x, y, w, h), 4, 4)
            p.setPen(QColor(pal.text))
            for i, q in enumerate(s):
                p.drawText(QRectF(x + 8, y + 4 + 16 * i, w, 16), Qt.AlignmentFlag.AlignVCenter, q)

    def _step(self) -> float:
        raw = self.spp * 95 / self.d.fs
        e = 10 ** np.floor(np.log10(raw))
        return float(next(m for m in (1, 2, 5, 10) if m * e >= raw) * e)

    def _ticks(self, ta, tb):
        s = self._step()
        k = np.arange(np.ceil(ta / self.d.fs / s), tb / self.d.fs / s + 1)
        return k * s, s

    def _grid(self, p, ta, tb, H) -> None:
        c = QColor(theme.cur().grid)
        c.setAlpha(45)
        p.setPen(QPen(c, 0))
        for t in self._ticks(ta, tb)[0]:
            x = float(self.x(t * self.d.fs))
            p.drawLine(QLineF(x, 0, x, H))

    def _axis(self, p, ta, tb) -> None:
        pal = theme.cur()
        p.setFont(theme.mono(8))
        tk, s = self._ticks(ta, tb)
        u, k = next(((u, k) for u, k in (("s", 1), ("ms", 1e3), ("µs", 1e6), ("ns", 1e9)) if s * k * 10 >= 1), ("ns", 1e9))
        dec = max(0, -int(np.floor(np.log10(s * k) + 1e-9)))
        for t in tk:
            x = float(self.x(t * self.d.fs))
            if x < NAME_W:
                continue
            p.setPen(QColor(pal.border))
            p.drawLine(QPointF(x, AXIS_H - 6), QPointF(x, AXIS_H))
            p.setPen(QColor(pal.muted))
            p.drawText(QRectF(x - 60, 1, 120, 18), Qt.AlignmentFlag.AlignCenter, f"{t * k + 0.0:.{dec}f} {u}")

    def _wave(self, p, ln, y, ta, tb, col) -> None:
        hi, lo = y + 7, y + ROW_H - 6
        W = NAME_W + self.plot_w()
        i, j = np.searchsorted(ln.edges, [ta, tb])
        e = ln.edges[i:j]
        xe = max(NAME_W, float(self.x(min(tb, ln.n))))
        x0 = max(NAME_W, float(self.x(0)))
        lv = ln.init ^ (int(i) & 1)
        p.setPen(QPen(col, 0))
        if e.size > 2 * self.plot_w():             # 边沿比像素还密：按像素列画实心块
            xs = np.unique(self.x(e).astype(int))
            f = QColor(col)
            f.setAlpha(150)
            p.setPen(QPen(f, 0))
            for x in xs:
                p.drawLine(int(x), int(hi), int(x), int(lo))
            return
        xs = np.repeat(self.x(e), 2)
        seq = lv ^ (np.arange(e.size + 1) & 1)
        yv = np.where(np.repeat(seq, 2) == 1, hi, lo)
        px = np.concatenate([[x0], xs, [min(W, xe)]])
        p.drawPolyline(QPolygonF([QPointF(a, b) for a, b in zip(px, yv)]))

    def _ann(self, p, k, y, ta, tb) -> None:
        pal = theme.cur()
        _, _, an = self.anns[k]
        keys = self._keys[k]
        i = max(0, bisect.bisect_left(keys, ta) - 1)
        colors = {"data": pal.accent, "addr": "#8a63d2", "start": pal.ok, "stop": pal.err, "ack": pal.ok, "nack": pal.warn, "err": pal.err, "info": pal.muted}
        fm = p.fontMetrics()
        lastx = -1.0
        for a in an[i:i + 5000]:
            if a.a > tb:
                break
            xa, xb = float(self.x(a.a)), float(self.x(a.b))
            if xb < NAME_W:
                continue
            if xb - xa < 1.5:                      # 过窄只画竖线，且同像素不重复画
                if xa - lastx >= 1:
                    p.setPen(QPen(QColor(colors[a.kind]), 0))
                    p.drawLine(QPointF(xa, y + 3), QPointF(xa, y + ANN_H - 3))
                    lastx = xa
                continue
            r = QRectF(max(xa, NAME_W - 4), y + 2, min(xb, NAME_W + self.plot_w() + 4) - max(xa, NAME_W - 4), ANN_H - 4)
            c = QColor(colors[a.kind])
            f = QColor(c)
            f.setAlpha(60)
            p.setPen(QPen(c, 0))
            p.setBrush(f)
            p.drawRoundedRect(r, 3, 3)
            if fm.horizontalAdvance(a.text) + 4 <= r.width():
                p.setPen(QColor(pal.text))
                p.drawText(r, Qt.AlignmentFlag.AlignCenter, a.text)
        p.setBrush(Qt.BrushStyle.NoBrush)

    def _marks(self, p, H) -> None:
        pal = theme.cur()
        for k, t in self.mark.items():
            if t is None:
                continue
            x = float(self.x(t))
            c = QColor({"A": pal.warn, "B": pal.accent, "T": pal.ok}[k])
            p.setPen(QPen(c, 0, Qt.PenStyle.DashLine))
            p.drawLine(QPointF(x, AXIS_H), QPointF(x, H))
            p.fillRect(QRectF(x, AXIS_H, 14, 14), c)
            p.setPen(QColor("#ffffff"))
            p.drawText(QRectF(x, AXIS_H, 14, 14), Qt.AlignmentFlag.AlignCenter, k)

    # ---- 交互 ----
    def wheelEvent(self, e):
        n = e.angleDelta().y() or e.angleDelta().x()
        if e.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            self.t0 -= np.sign(n) * self.plot_w() * self.spp * 0.1
            self._sync()
        elif n:
            self.zoom(0.7 if n > 0 else 1 / 0.7, max(NAME_W, e.position().x()))

    def snap(self, x: float, y: float) -> float:
        """吸附到最近边沿（8 像素内）。"""
        t = self.t(x)
        for ry, c, k in self.rows():
            if k < 0 and ry <= y < ry + ROW_H:
                e = self.d.lines[c].edges
                i = np.searchsorted(e, t)
                cand = [int(v) for v in e[max(0, i - 1):i + 1]]
                if cand:
                    b = min(cand, key=lambda v: abs(v - t))
                    if abs(b - t) / self.spp < 8:
                        return float(b)
        return t

    def mousePressEvent(self, e):
        if not self.d:
            return
        x, y = e.position().x(), e.position().y()
        for k, t in self.mark.items():
            if t is not None and k != "T" and abs(float(self.x(t)) - x) < 5 and e.button() == Qt.MouseButton.LeftButton:
                self._drag = ("m", k)
                return
        if e.button() == Qt.MouseButton.LeftButton and e.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.set_mark("A", self.snap(x, y))
        elif e.button() == Qt.MouseButton.RightButton:
            self.set_mark("B" if self.mark["A"] is not None else "A", self.snap(x, y))
        elif e.button() == Qt.MouseButton.LeftButton:
            self._drag = ("p", x, self.t0)

    def set_mark(self, k: str, t: float | None) -> None:
        self.mark[k] = t
        self.viewport().update()
        self.markers.emit()

    def mouseReleaseEvent(self, _):
        self._drag = None

    def mouseMoveEvent(self, e):
        if not self.d:
            return
        x, y = e.position().x(), e.position().y()
        if self._drag:
            if self._drag[0] == "p":
                self.t0 = self._drag[2] - (x - self._drag[1]) * self.spp
                self._sync()
            else:
                self.set_mark(self._drag[1], self.snap(x, y))
            return
        self.hover = None
        if x > NAME_W and y > AXIS_H:
            for ry, c, k in self.rows():
                if k < 0 and ry <= y < ry + ROW_H:
                    self.hover = self._pulse(c, self.t(x), ry)
        self.viewport().update()

    def _pulse(self, c: int, t: float, y: float):
        ln, fs = self.d.lines[c], self.d.fs
        i = int(np.searchsorted(ln.edges, t, side="right"))
        if not 0 < i < ln.edges.size:
            return None
        a, b = int(ln.edges[i - 1]), int(ln.edges[i])
        if (b - a) / self.spp < 3:
            return None
        s = [f"{'高' if ln.init ^ (i & 1) else '低'}电平 {fmt((b - a) / fs, 's')}"]
        if b - a < 4:
            s.append("仅几个采样点，误差较大")
        if i + 1 < ln.edges.size:
            per = int(ln.edges[i + 1]) - a
            s += [f"周期 {fmt(per / fs, 's')}", f"频率 {fmt(fs / per, 'Hz')}", f"占空比 {((b - a) if ln.init ^ (i & 1) else per - (b - a)) / per * 100:.1f} %"]
        return y, a, b, s

    def leaveEvent(self, _):
        self.hover = None
        self.viewport().update()
