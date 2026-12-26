"""示波器屏幕控件：10×8 格，自绘网格、波形、触发标记、游标与读数。"""
from __future__ import annotations

import time
from dataclasses import dataclass

import numpy as np
import pyqtgraph.functions as fn
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QWidget

from ..core.decimate import minmax
from ..core.units import fmt, seq125
from ..scope.engine import H_DIVS, V_DIVS, ChannelCfg, Frame
from . import theme

TDIVS = seq125(-8, 2)[: -1]
VDIVS = seq125(-6, 6)
ML, MR, MT, MB = 46, 44, 22, 24          # 屏幕四周留给标记和读数的边距


@dataclass
class RefTrace:
    name: str
    t: np.ndarray
    y: np.ndarray
    vdiv: float
    pos: float
    color: str
    unit: str = "V"
    visible: bool = True


def to_polygon(x: np.ndarray, y: np.ndarray) -> QPolygonF:
    n = x.shape[0]
    p = fn.create_qpolygonf(n)
    a = fn.ndarray_from_qpolygonf(p)
    a[:, 0], a[:, 1] = x, y
    return p


def sinc_interp(y: np.ndarray, up: int) -> np.ndarray:
    from scipy.signal import resample_poly
    return resample_poly(y.astype(np.float64), up, 1, padtype="line")


class ScopeView(QWidget):
    timeChanged = Signal()          # 时基或水平位置改变
    channelChanged = Signal(int)
    triggerChanged = Signal()
    selected = Signal(int)
    cursorsChanged = Signal()
    menuRequested = Signal(object)

    def __init__(self, engine):
        super().__init__()
        self.eng = engine
        self.tdiv, self.delay = 1e-3, 0.0
        self.sel = 0
        self.frame: Frame | None = None
        self.refs: list[RefTrace] = []
        self.persist: list[Frame] = []
        self.grid_level, self.grid_style = 45, "line"
        self.interp, self.dots = "linear", False
        self.line_w = 2                    # 1 细 / 2 标准 / 3 粗
        self.cursor_mode = "off"           # off / time / volt / both
        self.cur_t = [-2.5, 2.5]           # 以格为单位，缩放后仍留在屏幕上
        self.cur_v = [2.0, -2.0]
        self.status, self.hint = "", ""
        self.sparse = False
        self.setMinimumSize(420, 300)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self._bg: QPixmap | None = None
        self._drag = None
        self._polys: list = []
        self._dirty = True
        self._paints, self._t0, self.fps, self.paint_ms = 0, time.perf_counter(), 0.0, 0.0
        theme.bus().changed.connect(self.invalidate)
        self._toast_until = 0.0
        self._toast = ""

    # ---- 几何 ----
    def screen_rect(self) -> QRectF:
        return QRectF(ML, MT, max(10, self.width() - ML - MR), max(10, self.height() - MT - MB))

    def t_to_x(self, t):
        r = self.screen_rect()
        return r.center().x() + (t - self.delay) / self.tdiv * r.width() / H_DIVS

    def x_to_t(self, x: float) -> float:
        r = self.screen_rect()
        return (x - r.center().x()) * H_DIVS / r.width() * self.tdiv + self.delay

    def v_to_y(self, v, vdiv: float, pos: float):
        r = self.screen_rect()
        return r.center().y() - (v / vdiv + pos) * r.height() / V_DIVS

    def y_to_div(self, y: float) -> float:
        r = self.screen_rect()
        return (r.center().y() - y) * V_DIVS / r.height()

    # ---- 更新 ----
    def invalidate(self) -> None:
        self._bg = None
        self.redraw()

    def redraw(self) -> None:
        self._dirty = True
        self.update()

    def set_frame(self, f: Frame | None) -> None:
        self.frame = f
        self.redraw()

    def toast(self, s: str) -> None:
        self._toast, self._toast_until = s, time.monotonic() + 1.2
        QTimer.singleShot(1300, self.update)
        self.update()

    def resizeEvent(self, e):
        self.invalidate()

    def _trace(self, t: np.ndarray, start: int, y: np.ndarray, c, offset_t: float, fs: float):
        """返回屏幕坐标 (x, y, 是否稀疏)。"""
        r = self.screen_rect()
        ppp = r.width() / (H_DIVS * self.tdiv * fs)        # 每采样点像素数
        if ppp < 0.5:
            i, v = minmax(y, start, int(r.width()))
            x = self.t_to_x((i - offset_t) / fs)
        else:
            v = y
            if self.interp == "sinc" and ppp > 3 and y.size > 8:
                up = min(32, max(2, int(ppp)))
                v = sinc_interp(y, up)
                x = self.t_to_x((start - offset_t + np.arange(v.size) / up) / fs)
            else:
                x = self.t_to_x((start - offset_t + np.arange(y.size)) / fs)
        return x, self.v_to_y(v, c.vdiv, c.pos), ppp

    def _build(self) -> None:
        self._polys = []
        self._dirty = False
        f = self.frame
        if f is None or f.data.shape[1] == 0:
            return
        for k, fr in enumerate([*self.persist, f]):
            last = k == len(self.persist)
            half = H_DIVS / 2 * self.tdiv
            lo = max(0, int((self.delay - half) * fr.fs + fr.anchor - fr.start) - 17)
            hi = int((self.delay + half) * fr.fs + fr.anchor - fr.start) + 18
            if hi <= lo:
                continue
            for i, c in enumerate(self.eng.channels):
                if not c.visible or i >= fr.data.shape[0]:
                    continue
                y = c.convert(fr.data[i, lo:hi])
                if y.size == 0:
                    continue
                st = fr.start + lo
                if c.ac:
                    y = y - np.nanmean(y)
                nan = np.isnan(y)
                if nan.any():
                    good = ~nan
                    if not good.any():
                        continue
                    idx = np.nonzero(good)[0]
                    x = self.t_to_x((st + idx - fr.anchor) / fr.fs)
                    yy, ppp = self.v_to_y(y[good], c.vdiv, c.pos), 1.0
                else:
                    x, yy, ppp = self._trace(None, st, y, c, fr.anchor, fr.fs)
                yy = np.clip(yy, -2e4, 2e4)
                pts = None
                if last and ppp > 5:
                    n = np.arange(y.size)
                    pts = to_polygon(self.t_to_x((st + n - fr.anchor) / fr.fs), np.clip(self.v_to_y(y, c.vdiv, c.pos), -2e4, 2e4))
                self._polys.append((i, to_polygon(x, yy), pts, 255 if last else 40 + 100 * k // max(1, len(self.persist)), ppp < 0.5))

    def _background(self) -> QPixmap:
        dpr = self.devicePixelRatioF()
        pm = QPixmap(int(self.width() * dpr), int(self.height() * dpr))
        pm.setDevicePixelRatio(dpr)
        p = QPainter(pm)
        self._draw_bg(p)
        p.end()
        return pm

    def _draw_bg(self, p: QPainter) -> None:
        pal, r = theme.cur(), self.screen_rect()
        p.fillRect(QRectF(0, 0, self.width(), self.height()), QColor(pal.plot))
        g = QColor(pal.grid)

        def pen(alpha: float, w: float = 1.0, st=Qt.PenStyle.SolidLine) -> QPen:
            c = QColor(g)
            c.setAlphaF(min(1.0, alpha))
            return QPen(c, w, st)
        b = self.grid_level / 100
        dx, dy = r.width() / H_DIVS, r.height() / V_DIVS
        if b > 0:
            p.setPen(pen(b * 0.55, 1, Qt.PenStyle.DotLine if self.grid_style == "dot" else Qt.PenStyle.SolidLine))
            for i in range(1, H_DIVS):
                if i != H_DIVS // 2:
                    p.drawLine(QPointF(r.left() + i * dx, r.top()), QPointF(r.left() + i * dx, r.bottom()))
            for i in range(1, V_DIVS):
                if i != V_DIVS // 2:
                    p.drawLine(QPointF(r.left(), r.top() + i * dy), QPointF(r.right(), r.top() + i * dy))
            p.setPen(pen(b * 1.1))
            cx, cy = r.center().x(), r.center().y()
            p.drawLine(QPointF(cx, r.top()), QPointF(cx, r.bottom()))
            p.drawLine(QPointF(r.left(), cy), QPointF(r.right(), cy))
            for i in range(H_DIVS * 5 + 1):
                x = r.left() + i * dx / 5
                p.drawLine(QPointF(x, cy - 3), QPointF(x, cy + 3))
            for i in range(V_DIVS * 5 + 1):
                y = r.top() + i * dy / 5
                p.drawLine(QPointF(cx - 3, y), QPointF(cx + 3, y))
        p.setPen(QPen(QColor(pal.border), 1))
        p.drawRect(r)

    def paintEvent(self, _e):
        t0 = time.perf_counter()
        if self._bg is None or self._bg.devicePixelRatio() != self.devicePixelRatioF():
            self._bg = self._background()
        p = QPainter(self)
        p.drawPixmap(0, 0, self._bg)
        self._draw_fg(p)
        p.end()
        self._paints += 1
        now = time.perf_counter()
        self.paint_ms = 0.8 * self.paint_ms + 0.2 * (now - t0) * 1000
        if now - self._t0 >= 1:
            self.fps, self._paints, self._t0 = self._paints / (now - self._t0), 0, now

    def render_to(self, p: QPainter) -> None:
        """导出图片/SVG 时使用。"""
        self._draw_bg(p)
        self._draw_fg(p)

    def _stroke(self, p: QPainter, poly: QPolygonF, c: QColor, dense: bool) -> None:
        """光栅引擎画宽度 >1 的折线会慢上百倍，因此用 1 设备像素的笔错位多画几遍得到粗线。"""
        dpr = self.devicePixelRatioF()
        p.setPen(QPen(c, 0))
        p.setRenderHint(QPainter.RenderHint.Antialiasing, not dense)
        n = max(1, round(self.line_w * (dpr + 1) / 2)) if not dense else max(1, round(dpr))
        for dx, dy in ((0, 0), (0.6, 0.6), (0.6, -0.6), (-0.6, 0.6), (0, 1.2), (1.2, 0))[:n]:
            p.translate(dx / dpr, dy / dpr)
            p.drawPolyline(poly)
            p.translate(-dx / dpr, -dy / dpr)

    def _draw_fg(self, p: QPainter) -> None:
        if self._dirty:
            self._build()
        pal, r, chs = theme.cur(), self.screen_rect(), self.eng.channels
        p.save()
        p.setClipRect(r)
        for ref in self.refs:
            if ref.visible:
                m = (ref.t >= self.delay - 5.2 * self.tdiv) & (ref.t <= self.delay + 5.2 * self.tdiv)
                tt, yy = ref.t[m], ref.y[m]
                if tt.size > 2 * r.width():
                    i, yy = minmax(yy, 0, int(r.width()))
                    tt = tt[i.astype(int)]
                p.setPen(QPen(QColor(ref.color), 0))
                p.drawPolyline(to_polygon(self.t_to_x(tt), np.clip(self.v_to_y(yy, ref.vdiv, ref.pos), -2e4, 2e4)))
        order = sorted(self._polys, key=lambda q: q[0] == self.sel)
        for i, poly, pts, alpha, dense in order:
            c = QColor(chs[i].color)
            c.setAlpha(alpha)
            if not (self.dots and pts is not None):
                self._stroke(p, poly, c, dense)
            if pts is not None:
                p.setPen(QPen(c, 4.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawPoints(pts)
        p.restore()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self._markers(p, r)
        if self.cursor_mode != "off":
            self._cursors(p, r)
        self._readouts(p, r)
        if self.hint:
            p.setPen(QColor(pal.muted))
            p.setFont(theme.ui_font(11))
            b = QRectF(p.fontMetrics().boundingRect(self.hint)).adjusted(-14, -7, 14, 7)
            b.moveCenter(r.center())
            p.fillRect(b, QColor(pal.plot))              # 盖住网格中线，文字才看得清
            p.drawText(b, Qt.AlignmentFlag.AlignCenter, self.hint)
        if time.monotonic() < self._toast_until:
            p.setFont(theme.ui_font(12, True))
            w = p.fontMetrics().horizontalAdvance(self._toast) + 28
            b = QRectF(r.center().x() - w / 2, r.top() + 14, w, 32)
            p.setPen(QPen(QColor(pal.border)))
            p.setBrush(QColor(pal.panel))
            p.drawRoundedRect(b, 4, 4)
            p.setPen(QColor(pal.text))
            p.drawText(b, Qt.AlignmentFlag.AlignCenter, self._toast)

    def _markers(self, p: QPainter, r: QRectF) -> None:
        chs = self.eng.channels
        p.setFont(theme.mono(8))
        dark = QColor("#101214" if theme.is_dark() else "#ffffff")
        for i in sorted(range(len(chs)), key=lambda k: k == self.sel):
            c = chs[i]
            if not c.visible:
                continue
            y = min(r.bottom(), max(r.top(), float(self.v_to_y(0.0, c.vdiv, c.pos))))
            tag = QPolygonF([QPointF(ML - 30, y - 8), QPointF(ML - 10, y - 8), QPointF(ML - 2, y), QPointF(ML - 10, y + 8), QPointF(ML - 30, y + 8)])
            col = QColor(c.color)
            p.setPen(QPen(col, 1.2))
            p.setBrush(col if i == self.sel else Qt.BrushStyle.NoBrush)
            p.drawPolygon(tag)
            p.setPen(dark if i == self.sel else col)
            p.drawText(QRectF(ML - 30, y - 8, 21, 16), Qt.AlignmentFlag.AlignCenter, str(i + 1))
        tr = self.eng.trigger
        p.setBrush(Qt.BrushStyle.NoBrush)
        roll = self.frame is not None and self.frame.roll
        if tr.mode != "roll" and tr.source < len(chs):
            c = chs[tr.source]
            y0 = float(self.v_to_y(tr.level, c.vdiv, c.pos))
            y = min(r.bottom(), max(r.top(), y0))
            col = QColor(c.color)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(col)
            x = r.right() + 2
            p.drawPolygon(QPolygonF([QPointF(x, y), QPointF(x + 9, y - 7), QPointF(x + 26, y - 7), QPointF(x + 26, y + 7), QPointF(x + 9, y + 7)]))
            p.setPen(dark)
            p.drawText(QRectF(x + 9, y - 7, 17, 14), Qt.AlignmentFlag.AlignCenter, "T")
            if self._drag and self._drag[0] == "level":
                p.setPen(QPen(col, 1, Qt.PenStyle.DashLine))
                p.drawLine(QPointF(r.left(), y), QPointF(r.right(), y))
            if not roll:
                x = min(r.right(), max(r.left(), float(self.t_to_x(0.0))))
                acc = QColor(theme.cur().accent)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(acc)
                p.drawPolygon(QPolygonF([QPointF(x - 6, r.top() - 11), QPointF(x + 6, r.top() - 11), QPointF(x, r.top() - 1)]))
        p.setBrush(Qt.BrushStyle.NoBrush)

    def _cursors(self, p: QPainter, r: QRectF) -> None:
        pal = theme.cur()
        p.setFont(theme.mono(8.5))
        c = QColor(pal.text)
        c.setAlpha(210)
        dx, dy = r.width() / H_DIVS, r.height() / V_DIVS
        if self.cursor_mode in ("time", "both"):
            for k, d in enumerate(self.cur_t):
                x = r.center().x() + d * dx
                p.setPen(QPen(c, 1, Qt.PenStyle.DashLine))
                p.drawLine(QPointF(x, r.top()), QPointF(x, r.bottom()))
                p.drawText(QPointF(x + 4, r.bottom() - 6), "X" + "12"[k])
        if self.cursor_mode in ("volt", "both"):
            for k, d in enumerate(self.cur_v):
                y = r.center().y() - d * dy
                p.setPen(QPen(c, 1, Qt.PenStyle.DashLine))
                p.drawLine(QPointF(r.left(), y), QPointF(r.right(), y))
                p.drawText(QPointF(r.left() + 4, y - 4), "Y" + "12"[k])
        lines = self.cursor_text()
        w = max(p.fontMetrics().horizontalAdvance(s) for s in lines) + 18
        h = 17 * len(lines) + 8
        b = QRectF(r.right() - w - 8, r.top() + 8, w, h)
        bg = QColor(pal.panel)
        bg.setAlpha(232)
        p.setPen(QPen(QColor(pal.border)))
        p.setBrush(bg)
        p.drawRoundedRect(b, 4, 4)
        p.setPen(QColor(pal.text))
        for i, s in enumerate(lines):
            p.drawText(QRectF(b.left() + 9, b.top() + 4 + 17 * i, w, 17), Qt.AlignmentFlag.AlignVCenter, s)

    def cursor_values(self) -> dict:
        t = [d * self.tdiv + self.delay for d in self.cur_t]
        c = self.eng.channels[min(self.sel, len(self.eng.channels) - 1)]
        v = [(d - c.pos) * c.vdiv for d in self.cur_v]
        return {"t": t, "v": v, "unit": c.unit, "name": c.name}

    def value_at(self, ch: int, t: float) -> float | None:
        f = self.frame
        if f is None or f.data.shape[1] < 2:
            return None
        k = t * f.fs + f.anchor - f.start
        i = int(np.floor(k))
        if not 0 <= i < f.data.shape[1] - 1:
            return None
        y = self.eng.channels[ch].convert(f.data[ch, i:i + 2])
        v = float(y[0] + (y[1] - y[0]) * (k - i))
        return v if np.isfinite(v) else None

    def cursor_text(self) -> list[str]:
        d, out = self.cursor_values(), []
        if self.cursor_mode in ("time", "both"):
            t1, t2 = d["t"]
            out += [f"X1  {fmt(t1, 's')}", f"X2  {fmt(t2, 's')}", f"ΔX  {fmt(t2 - t1, 's')}"]
            out.append(f"1/ΔX {fmt(1 / abs(t2 - t1), 'Hz')}" if self.eng.time_ok and t1 != t2 else "1/ΔX —（时间轴未标定）" if t1 != t2 else "1/ΔX —")
            for k, t in enumerate((t1, t2)):
                v = self.value_at(self.sel, t)
                out.append(f"{d['name']}@X{k + 1} {fmt(v, d['unit'])}")
        if self.cursor_mode in ("volt", "both"):
            a, b = d["v"]
            out += [f"Y1  {fmt(a, d['unit'])}", f"Y2  {fmt(b, d['unit'])}", f"ΔY  {fmt(b - a, d['unit'])}"]
        return out

    def _readouts(self, p: QPainter, r: QRectF) -> None:
        pal, chs = theme.cur(), self.eng.channels
        p.setFont(theme.mono(8.5))
        fm = p.fontMetrics()
        x = r.left()
        for i, c in enumerate(chs):
            if not c.visible:
                continue
            s = f"{c.name} {fmt(c.vdiv, c.unit, 3)}/格" + (" AC" if c.ac else "")
            w = fm.horizontalAdvance(s) + 14
            if x + w > r.right():
                p.setPen(QColor(pal.muted))
                p.drawText(QPointF(x, r.bottom() + 16), "…")
                break
            if i == self.sel:
                bg = QColor(c.color)
                bg.setAlpha(46)
                p.fillRect(QRectF(x, r.bottom() + 4, w - 4, 17), bg)
            p.setPen(QColor(c.color))
            p.drawText(QPointF(x + 4, r.bottom() + 17), s)
            x += w
        p.setPen(QColor(pal.plot_text))
        left = f"{fmt(self.tdiv, 's', 3)}/格   位置 {fmt(self.delay, 's', 4)}"
        p.drawText(QPointF(r.left(), r.top() - 7), left)
        if self.status:
            col = {"已触发": pal.ok, "停止": pal.err, "等待触发": pal.warn}.get(self.status.split(" ")[0], pal.accent)
            p.setPen(QColor(col))
            p.drawText(QRectF(r.right() - 330, 2, 330, MT - 5), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, self.status)
        if self.eng.is_sim:
            f = theme.ui_font(8.5, True)
            p.setFont(f)
            p.setPen(QColor(pal.warn))
            p.drawText(QPointF(r.left() + 8, r.top() + 18), "模拟数据")

    # ---- 鼠标 ----
    def _hit(self, pos: QPointF):
        r = self.screen_rect()
        x, y = pos.x(), pos.y()
        chs = self.eng.channels
        if x < r.left():
            best = None
            for i, c in enumerate(chs):
                if c.visible:
                    d = abs(y - min(r.bottom(), max(r.top(), float(self.v_to_y(0.0, c.vdiv, c.pos)))))
                    if d < 10 and (best is None or d < best[0] or i == self.sel):
                        best = (d, i)
            return ("pos", best[1]) if best else None
        if x > r.right() and self.eng.trigger.mode != "roll":
            return ("level", self.eng.trigger.source)
        if y < r.top() and abs(x - float(self.t_to_x(0.0))) < 12:
            return ("tpos", 0)
        if self.cursor_mode in ("time", "both"):
            for k, d in enumerate(self.cur_t):
                if abs(x - (r.center().x() + d * r.width() / H_DIVS)) < 6:
                    return ("ct", k)
        if self.cursor_mode in ("volt", "both"):
            for k, d in enumerate(self.cur_v):
                if abs(y - (r.center().y() - d * r.height() / V_DIVS)) < 6:
                    return ("cv", k)
        return ("pan", 0) if r.contains(pos) else None

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.RightButton:
            self.menuRequested.emit(e.globalPosition().toPoint())
            return
        if e.button() != Qt.MouseButton.LeftButton:
            return
        h = self._hit(e.position())
        if not h:
            return
        c = self.eng.channels[self.sel]
        self._drag = (h[0], h[1], e.position(), self.delay, c.pos)
        if h[0] == "pos":
            self.selected.emit(h[1])

    def mouseMoveEvent(self, e):
        r = self.screen_rect()
        if not self._drag:
            h = self._hit(e.position())
            self.setCursor({"pos": Qt.CursorShape.SizeVerCursor, "level": Qt.CursorShape.SizeVerCursor, "cv": Qt.CursorShape.SizeVerCursor,
                            "ct": Qt.CursorShape.SizeHorCursor, "tpos": Qt.CursorShape.SizeHorCursor}.get(h[0] if h else "", Qt.CursorShape.ArrowCursor))
            return
        kind, k, p0, d0, pos0 = self._drag
        dx = (e.position().x() - p0.x()) * H_DIVS / r.width()
        dy = -(e.position().y() - p0.y()) * V_DIVS / r.height()
        ydiv = min(4.0, max(-4.0, self.y_to_div(e.position().y())))
        if kind == "pos":
            c = self.eng.channels[k]
            c.pos = 0.0 if abs(ydiv) < 0.06 else ydiv
            self.channelChanged.emit(k)
        elif kind == "level":
            c = self.eng.channels[k]
            self.eng.trigger.level = (ydiv - c.pos) * c.vdiv
            self.triggerChanged.emit()
        elif kind == "ct":
            self.cur_t[k] = min(5.0, max(-5.0, (e.position().x() - r.center().x()) * H_DIVS / r.width()))
            self.cursorsChanged.emit()
        elif kind == "cv":
            self.cur_v[k] = ydiv
            self.cursorsChanged.emit()
        else:
            self.delay = d0 - dx * self.tdiv
            if kind == "pan" and e.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                self.eng.channels[self.sel].pos = min(8.0, max(-8.0, pos0 + dy))
                self.channelChanged.emit(self.sel)
            self.timeChanged.emit()
        self.redraw()

    def mouseReleaseEvent(self, _e):
        self._drag = None
        self.redraw()

    def mouseDoubleClickEvent(self, e):
        h = self._hit(e.position())
        if h and h[0] == "pos":
            self.eng.channels[h[1]].pos = 0.0
            self.channelChanged.emit(h[1])
        elif h and h[0] in ("pan", "tpos"):
            self.delay = 0.0
            self.timeChanged.emit()
        self.redraw()

    def wheelEvent(self, e):
        n = e.angleDelta().y() or e.angleDelta().x()
        if not n:
            return
        up = n > 0
        if e.modifiers() & Qt.KeyboardModifier.ControlModifier:
            c: ChannelCfg = self.eng.channels[self.sel]
            c.vdiv = step125(VDIVS, c.vdiv, -1 if up else 1)
            self.channelChanged.emit(self.sel)
            self.toast(f"{c.name}  {fmt(c.vdiv, c.unit, 3)}/格")
        elif e.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            self.delay += (-0.5 if up else 0.5) * self.tdiv
            self.timeChanged.emit()
        else:
            self.zoom_time(-1 if up else 1, e.position().x())
        self.redraw()

    def zoom_time(self, d: int, at_x: float | None = None) -> None:
        old = self.tdiv
        new = step125(TDIVS, old, d)
        if at_x is not None and not self.eng.running:
            t = self.x_to_t(at_x)                    # 停止时以鼠标位置为中心缩放
            self.delay = t - (t - self.delay) * new / old
        elif self.delay:
            self.delay *= new / old                  # 运行时保持触发点在屏幕上的位置
        self.tdiv = new
        self.toast(f"时基  {fmt(new, 's', 3)}/格")
        self.timeChanged.emit()


def step125(seq: list[float], cur: float, d: int) -> float:
    if d > 0:
        return next((s for s in seq if s > cur * 1.0001), seq[-1])
    return next((s for s in reversed(seq) if s < cur * 0.9999), seq[0])


class MemoryBar(QWidget):
    """采集存储概览：显示当前屏幕在整个存储深度中的位置，可拖动定位。"""
    moved = Signal(float)

    def __init__(self, view: ScopeView):
        super().__init__()
        self.v = view
        self.setFixedHeight(16)
        self.setToolTip("采集存储：高亮部分为当前屏幕，停止后可拖动浏览")

    def _span(self):
        f, ring = self.v.frame, self.v.eng.ring
        if f is None or not len(ring):
            return None
        half = 5 * self.v.tdiv * f.fs
        c = f.anchor + self.v.delay * f.fs
        w = self.width() - ML - MR
        k = w / ring.capacity
        base = max(0, ring.total - ring.capacity)
        return ML + (c - half - base) * k, ML + (c + half - base) * k, ML + len(ring) * k, k, base

    def paintEvent(self, _):
        p, pal = QPainter(self), theme.cur()
        p.fillRect(self.rect(), QColor(pal.plot))
        w = self.width() - ML - MR
        p.setPen(QColor(pal.border))
        p.drawRect(QRectF(ML, 4, w, 8))
        s = self._span()
        if s:
            c = QColor(pal.muted)
            c.setAlpha(90)
            p.fillRect(QRectF(ML + 1, 5, max(0, s[2] - ML - 1), 7), c)
            a, b = max(ML, s[0]), min(ML + w, s[1])
            if b > a - 3:
                p.fillRect(QRectF(a, 3, max(3, b - a), 11), QColor(pal.accent))
        p.end()

    def mousePressEvent(self, e):
        self.mouseMoveEvent(e)

    def mouseMoveEvent(self, e):
        s = self._span()
        if s and not self.v.eng.running and e.buttons() & Qt.MouseButton.LeftButton:
            k = (e.position().x() - ML) / s[3] + s[4]
            self.moved.emit((k - self.v.frame.anchor) / self.v.frame.fs)
