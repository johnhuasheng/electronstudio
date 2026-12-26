"""组态控件的绘制与交互。编辑模式由画布处理选择/拖动，运行模式由控件自身响应鼠标。"""
from __future__ import annotations

import math
import time

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QGraphicsItem

from ..ui import theme
from . import model as M

HS = 8                                                                     # 缩放手柄尺寸
AC = Qt.AlignmentFlag.AlignCenter
AL = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter


def cap(c: QColor, w: float, style) -> QPen:
    return QPen(QBrush(c), w, Qt.PenStyle.SolidLine, style)


class Item(QGraphicsItem):
    """d 为工程中的控件字典，绘制直接读取其中的属性。"""

    def __init__(self, d: dict, view):
        super().__init__()
        self.d, self.v = d, view
        self.setPos(d["x"], d["y"])
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable)
        self.val: float | None = None                                       # 映射后的显示值
        self.user: float | None = None                                      # 操作控件的当前值
        self.press = False
        self._key = None
        if "cmd" in self.p and "lo" in self.p:
            self.user = min(max(0.0, self.p["lo"]), self.p["hi"])

    @property
    def p(self) -> dict:
        return self.d["props"]

    @property
    def kind(self) -> str:
        return self.d["type"]

    def boundingRect(self) -> QRectF:
        return QRectF(-HS, -HS, self.d["w"] + 2 * HS, self.d["h"] + 2 * HS)

    def shape(self):
        q = QPainterPath()
        q.addRect(QRectF(0, 0, self.d["w"], self.d["h"]) if not self.isSelected() else self.boundingRect())
        return q

    # ---- 数据 ----
    def refresh(self, ds: M.DataStore) -> None:
        """从数据缓存更新；显示内容未变时不重绘。"""
        k, p = self.kind, self.p
        if k in ("line", "wave", "table"):
            self.update()
            return
        if k == "text":
            key = M.fmt_text(p["text"], ds.get)
        else:
            v = ds.get(p["var"]) if p.get("var") else None
            if v is not None and "k" in p:
                v = p["k"] * v + p["b"]
            self.val = v
            key = (None if v is None else round(v, p.get("dec", 3) + 1), self.lit() and p.get("blink") and int(time.monotonic() * 2) % 2)
        if key != self._key:
            self._key = key
            self.update()

    def reset(self) -> None:
        self.val, self._key, self.press = None, None, False
        self.update()

    def lit(self) -> bool:
        p, v = self.p, self.val
        if self.kind != "led" or v is None:
            return False
        t = p["th"]
        return {">=": v >= t, ">": v > t, "<=": v <= t, "<": v < t, "==": abs(v - t) < 1e-9, "!=": abs(v - t) >= 1e-9}[p["op"]]

    def alarm(self) -> bool:
        p = self.p
        return bool(p.get("alarm")) and self.val is not None and not p["alo"] <= self.val <= p["ahi"]

    def text(self, v: float | None) -> str:
        return "—" if v is None else f"{v:.{max(0, min(9, self.p['dec']))}f}"

    # ---- 绘制 ----
    def paint(self, q: QPainter, opt, w=None) -> None:
        q.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.pal = theme.cur()
        W, H = self.d["w"], self.d["h"]
        q.save()
        getattr(self, "_" + self.kind)(q, W, H)
        q.restore()
        if not self.v.running:
            if self.isSelected():
                c = QColor(self.pal.accent)
                q.setPen(QPen(c, 1))
                q.setBrush(Qt.BrushStyle.NoBrush)
                q.drawRect(QRectF(0, 0, W, H))
                q.setBrush(QColor(self.pal.bg))
                for r in self.handles().values():
                    q.drawRect(r)
            elif self.kind == "text":
                q.setPen(QPen(QColor(self.pal.border), 1, Qt.PenStyle.DotLine))
                q.setBrush(Qt.BrushStyle.NoBrush)
                q.drawRect(QRectF(0, 0, W, H))

    def handles(self) -> dict[str, QRectF]:
        W, H, s = self.d["w"], self.d["h"], HS
        xs, ys = {"l": 0, "c": W / 2, "r": W}, {"t": 0, "m": H / 2, "b": H}
        return {y + x: QRectF(xs[x] - s / 2, ys[y] - s / 2, s, s) for y in ys for x in xs if y + x != "mc"}

    def _font(self, q, px: float, bold=False, mono=False) -> None:
        f = QFont(theme.mono() if mono else theme.ui_font())
        f.setPixelSize(max(7, int(px)))
        f.setBold(bold)
        q.setFont(f)

    def _fit(self, q, r: QRectF, s: str, px: float, bold=False, mono=False, align=AC, color=None) -> None:
        """在矩形内绘制文字，过宽时缩小字号。"""
        self._font(q, px, bold, mono)
        w = q.fontMetrics().horizontalAdvance(s)
        if w > r.width() > 4:
            self._font(q, px * r.width() / w * .98, bold, mono)
        q.setPen(QColor(color or self.pal.text))
        q.drawText(r, align, s)

    def _panel(self, q, W, H, fill=None) -> None:
        q.setPen(QPen(QColor(self.pal.err if self.alarm() else self.pal.border), 2 if self.alarm() else 1))
        q.setBrush(QColor(fill or self.pal.panel))
        q.drawRoundedRect(QRectF(.5, .5, W - 1, H - 1), 6, 6)

    def _title(self, q, W, h=20, suffix="") -> float:
        t = self.p.get("title", "") + suffix
        if not t:
            return 6
        self._fit(q, QRectF(8, 4, W - 16, h), t, 12, align=AL, color=self.pal.muted)
        return h + 4

    def _vc(self) -> str:
        return self.pal.err if self.alarm() else self.pal.muted if self.val is None else self.p["color"] or self.pal.text

    def _num(self, q, W, H) -> None:
        self._panel(q, W, H)
        y = self._title(q, W)
        s = self.text(self.val)
        u = self.p["unit"]
        r = QRectF(8, y, W - 16, H - y - 6)
        px = r.height() * .86
        self._font(q, px, True)
        a = q.fontMetrics().horizontalAdvance(s)
        self._font(q, px * .42)
        b = q.fontMetrics().horizontalAdvance(" " + u) if u else 0
        k = min(1.0, r.width() / max(1, a + b))
        x = r.x() + (r.width() - (a + b) * k) / 2
        self._font(q, px * k, True)
        q.setPen(QColor(self._vc()))
        q.drawText(QRectF(x, y, a * k + 4, r.height()), AL, s)
        if u:
            asc = q.fontMetrics().capHeight() / 2
            self._font(q, px * .42 * k)
            q.setPen(QColor(self.pal.muted))
            q.drawText(QPointF(x + a * k + 4 * k, r.center().y() + asc), " " + u)

    def _frac(self, v) -> float:
        p = self.p
        return 0.0 if v is None else min(1.0, max(0.0, (v - p["lo"]) / (p["hi"] - p["lo"])))

    def _gauge(self, q, W, H) -> None:
        p = self.p
        self._panel(q, W, H)
        R = min(W, H) / 2 - 8
        c = QPointF(W / 2, H / 2 + R * .08)
        box = QRectF(c.x() - R * .92, c.y() - R * .92, 1.84 * R, 1.84 * R)
        q.setPen(cap(QColor(self.pal.raised), R * .09, Qt.PenCapStyle.FlatCap))
        q.drawArc(box, -45 * 16, 270 * 16)
        f = self._frac(self.val)
        if self.val is not None:
            z = self._frac(0.0) if p["lo"] < 0 < p["hi"] else 0.0
            q.setPen(cap(QColor(self._vc()), R * .09, Qt.PenCapStyle.FlatCap))
            q.drawArc(box, int((225 - 270 * z) * 16), int(-270 * (f - z) * 16))
        self._font(q, R * .115)
        for i in range(51):
            a = math.radians(225 - 270 * i / 50)
            big = i % 10 == 0
            u = QPointF(math.cos(a), -math.sin(a))
            q.setPen(QPen(QColor(self.pal.muted), 1.6 if big else .8))
            q.drawLine(c + u * R * .85, c + u * R * (.74 if big else .8))
            if big:
                x = c + u * R * .6
                q.drawText(QRectF(x.x() - 30, x.y() - 10, 60, 20), AC, f"{p['lo'] + (p['hi'] - p['lo']) * i / 50:.4g}")
        if self.val is not None:
            a = math.radians(225 - 270 * f)
            u, n = QPointF(math.cos(a), -math.sin(a)), QPointF(math.sin(a), math.cos(a))
            q.setPen(Qt.PenStyle.NoPen)
            q.setBrush(QColor(self._vc()))
            q.drawPolygon(QPolygonF([c + u * R * .72, c + n * R * .035, c - u * R * .12, c - n * R * .035]))
        q.setPen(Qt.PenStyle.NoPen)
        q.setBrush(QColor(self.pal.text))
        q.drawEllipse(c, R * .06, R * .06)
        self._fit(q, QRectF(c.x() - R * .5, c.y() + R * .3, R, R * .3), self.text(self.val), R * .26, True, color=self._vc())
        self._fit(q, QRectF(c.x() - R * .55, c.y() + R * .6, R * 1.1, R * .2), " ".join(x for x in (p["title"], p["unit"]) if x), R * .14, color=self.pal.muted)

    def _thermo(self, q, W, H) -> None:
        p = self.p
        self._panel(q, W, H)
        y = self._title(q, W)
        vh = 26
        r = min(W * .13, (H - y - vh) * .09, 16)
        x = W * .4
        bot = H - vh - r * 2 - 4
        top = y + 10
        tube = QRectF(x - r * .55, top, r * 1.1, bot - top + r)
        q.setPen(QPen(QColor(self.pal.border), 1.2))
        q.setBrush(QColor(self.pal.field))
        q.drawRoundedRect(tube.adjusted(-2, -2, 2, 0), r * .6, r * .6)
        q.drawEllipse(QPointF(x, bot + r), r * 1.2 + 2, r * 1.2 + 2)
        col = QColor(self.pal.err if self.alarm() else p["color"])
        q.setPen(Qt.PenStyle.NoPen)
        q.setBrush(col if self.val is not None else QColor(self.pal.muted))
        q.drawEllipse(QPointF(x, bot + r), r * 1.2, r * 1.2)
        if self.val is not None:
            h = (bot - top - 4) * self._frac(self.val)
            q.drawRect(QRectF(x - r * .4, bot - h, r * .8, h + r))
        self._font(q, 10)
        for i in range(6):
            yy = bot - (bot - top - 4) * i / 5
            q.setPen(QColor(self.pal.muted))
            q.drawLine(QPointF(x + r * .8 + 2, yy), QPointF(x + r * .8 + 8, yy))
            q.drawText(QRectF(x + r * .8 + 11, yy - 8, W, 16), AL, f"{p['lo'] + (p['hi'] - p['lo']) * i / 5:.4g}")
        self._fit(q, QRectF(4, H - vh, W - 8, vh - 4), f"{self.text(self.val)} {p['unit']}", 15, True, color=self._vc())

    def _bar(self, q, W, H) -> None:
        p = self.p
        self._panel(q, W, H)
        f, col = self._frac(self.val), QColor(self._vc())
        s = f"{self.text(self.val)} {p['unit']}"
        if H > W * 1.2:
            y = self._title(q, W)
            r = QRectF(W * .3, y + 2, W * .4, H - y - 28)
            fill = QRectF(r.x(), r.bottom() - r.height() * f, r.width(), r.height() * f)
            self._fit(q, QRectF(4, H - 24, W - 8, 20), s, 13, True, color=self._vc())
        else:
            y = 0.0
            if p["title"]:
                y = min(24.0, H * .42)
                self._fit(q, QRectF(8, 2, W * .5, y), p["title"], 12, align=AL, color=self.pal.muted)
                self._fit(q, QRectF(W * .5, 2, W * .5 - 8, y), s, 13, True, align=Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, color=self._vc())
            else:
                y = min(22.0, H * .45)
                self._fit(q, QRectF(6, 2, W - 12, y), s, 12, True, color=self._vc())
            r = QRectF(8, y + 4, W - 16, max(4.0, H - y - 12))
            fill = QRectF(r.x(), r.y(), r.width() * f, r.height())
        q.setPen(Qt.PenStyle.NoPen)
        q.setBrush(QColor(self.pal.raised))
        q.drawRoundedRect(r, 3, 3)
        if self.val is not None:
            q.setBrush(col)
            q.drawRoundedRect(fill, 3, 3)

    def _led(self, q, W, H) -> None:
        t = 18 if self.p["title"] else 0
        r = max(4.0, min(W, H - t) / 2 - 6)
        c = QPointF(W / 2, (H - t) / 2)
        on = self.lit() and not (self.p["blink"] and int(time.monotonic() * 2) % 2)
        col = QColor(self.p["color"])
        q.setPen(QPen(QColor(self.pal.border), max(1.5, r * .12)))
        q.setBrush(col if on else QColor(self.pal.field) if self.val is None else col.darker(330 if theme.is_dark() else 100) if theme.is_dark() else QColor(self.pal.raised))
        q.drawEllipse(c, r, r)
        if on:
            q.setPen(Qt.PenStyle.NoPen)
            q.setBrush(QColor(255, 255, 255, 90))
            q.drawEllipse(c - QPointF(r * .3, r * .35), r * .28, r * .2)
        if t:
            self._fit(q, QRectF(2, H - t, W - 4, t), self.p["title"], 12, color=self.pal.muted if self.val is None else None)

    def on_state(self) -> bool:
        """开关状态：绑定变量时以回报为准，否则用最近一次操作。"""
        if self.p["var"]:
            return self.val is not None and self.val > .5
        return bool(self.user)

    def _switch(self, q, W, H) -> None:
        self._panel(q, W, H)
        on = self.on_state()
        h = min(H * .42, 26)
        w = h * 1.9
        x, y = W - w - 12, (H - h) / 2
        q.setPen(Qt.PenStyle.NoPen)
        q.setBrush(QColor(self.p["color"] if on else self.pal.muted))
        q.drawRoundedRect(QRectF(x, y, w, h), h / 2, h / 2)
        q.setBrush(QColor("#ffffff"))
        q.drawEllipse(QPointF(x + (w - h / 2 if on else h / 2), y + h / 2), h / 2 - 3, h / 2 - 3)
        self._fit(q, QRectF(10, 0, x - 14, H), self.p["title"], 14, align=AL)

    def _button(self, q, W, H) -> None:
        c = QColor(self.p["color"] or self.pal.accent)
        q.setPen(Qt.PenStyle.NoPen)
        q.setBrush(c.darker(130) if self.press else c)
        q.drawRoundedRect(QRectF(0, 0, W, H), 6, 6)
        self._fit(q, QRectF(6, 0, W - 12, H), self.p["title"], min(16, H * .4), True, color="#ffffff")

    def _slider(self, q, W, H) -> None:
        self._panel(q, W, H)
        self._fit(q, QRectF(10, 4, W * .55, H * .42), self.p["title"], 12, align=AL, color=self.pal.muted)
        self._fit(q, QRectF(W * .5, 4, W * .5 - 10, H * .42), f"{self.text(self.user)} {self.p['unit']}", 14, True, align=Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        y, x0, x1 = H * .7, 16.0, W - 16.0
        x = x0 + (x1 - x0) * self._frac(self.user)
        q.setPen(cap(QColor(self.pal.raised), 5, Qt.PenCapStyle.RoundCap))
        q.drawLine(QPointF(x0, y), QPointF(x1, y))
        q.setPen(cap(QColor(self.p["color"]), 5, Qt.PenCapStyle.RoundCap))
        q.drawLine(QPointF(x0, y), QPointF(x, y))
        q.setPen(QPen(QColor(self.p["color"]), 2))
        q.setBrush(QColor("#ffffff"))
        q.drawEllipse(QPointF(x, y), 8, 8)

    def _knob(self, q, W, H) -> None:
        self._panel(q, W, H)
        t = 20
        R = max(10.0, min(W, H - t) / 2 - 12)
        c = QPointF(W / 2, (H - t) / 2 + 2)
        box = QRectF(c.x() - R, c.y() - R, 2 * R, 2 * R)
        f = self._frac(self.user)
        q.setPen(cap(QColor(self.pal.raised), 5, Qt.PenCapStyle.RoundCap))
        q.drawArc(box, -45 * 16, 270 * 16)
        q.setPen(cap(QColor(self.p["color"]), 5, Qt.PenCapStyle.RoundCap))
        q.drawArc(box, 225 * 16, int(-270 * f * 16))
        q.setPen(QPen(QColor(self.pal.border), 1))
        q.setBrush(QColor(self.pal.raised))
        q.drawEllipse(c, R * .78, R * .78)
        a = math.radians(225 - 270 * f)
        u = QPointF(math.cos(a), -math.sin(a))
        q.setPen(cap(QColor(self.p["color"]), 3, Qt.PenCapStyle.RoundCap))
        q.drawLine(c + u * R * .5, c + u * R * .72)
        self._fit(q, QRectF(c.x() - R * .55, c.y() - R * .3, R * 1.1, R * .6), self.text(self.user), R * .4, True)
        self._fit(q, QRectF(4, H - t - 2, W - 8, t), " ".join(x for x in (self.p["title"], self.p["unit"]) if x), 12, color=self.pal.muted)

    def _input(self, q, W, H) -> None:
        self._panel(q, W, H)
        self._fit(q, QRectF(10, 0, W * .4 - 10, H), self.p["title"], 14, align=AL)
        r = QRectF(W * .4, H * .18, W * .6 - 10, H * .64)
        q.setPen(QPen(QColor(self.p["color"]), 1))
        q.setBrush(QColor(self.pal.field))
        q.drawRoundedRect(r, 4, 4)
        self._fit(q, r.adjusted(8, 0, -8, 0), self.text(self.user) if self._sent else "点击输入", 14, self._sent, True, color=None if self._sent else self.pal.muted)

    _sent = False

    def series(self) -> list[tuple[str, np.ndarray, np.ndarray]]:
        out, ds = [], self.v.data
        now = time.monotonic()
        for n in M.names(self.p["vars"])[:16]:
            s = ds.s.get(n)
            if s is None or len(s.y) < 2:
                continue
            if self.kind == "wave":
                k = max(2, min(20000, self.p["n"]))
                y = np.fromiter(s.y, float, len(s.y))[-k:]
                out.append((n, np.arange(k - y.size, k) / (k - 1), y))
            else:
                t = np.fromiter(s.t, float, len(s.t))
                i = int(np.searchsorted(t, now - self.p["span"]))
                out.append((n, 1 + (t[i:] - now) / self.p["span"], np.fromiter(s.y, float, len(s.y))[i:]))
        return out

    def _chart(self, q, W, H) -> None:
        from ..core.decimate import minmax
        p = self.p
        self._panel(q, W, H, self.pal.plot)
        ns = M.names(p["vars"])
        ss = [s for s in self.series() if s[2].size > 1]
        if p["auto"] and ss:
            lo, hi = min(float(s[2].min()) for s in ss), max(float(s[2].max()) for s in ss)
            m = max((hi - lo) * .08, abs(hi) * 1e-3, 1e-6)
            lo, hi = lo - m, hi + m
        else:
            lo, hi = p["lo"], p["hi"]
        r = QRectF(52, 26, W - 62, H - 46)
        if r.width() < 20 or r.height() < 20:
            return
        g = QColor(self.pal.grid)
        g.setAlpha(50)
        self._font(q, 10)
        for i in range(5):
            y = r.bottom() - r.height() * i / 4
            q.setPen(QPen(g, 0))
            q.drawLine(QPointF(r.x(), y), QPointF(r.right(), y))
            q.setPen(QColor(self.pal.plot_text))
            v = lo + (hi - lo) * i / 4
            q.drawText(QRectF(0, y - 8, 48, 16), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"{v:.0f}" if abs(v) >= 1000 else f"{v:.4g}")
        for i in range(6):
            x = r.x() + r.width() * i / 5
            q.setPen(QPen(g, 0))
            q.drawLine(QPointF(x, r.y()), QPointF(x, r.bottom()))
            q.setPen(QColor(self.pal.plot_text))
            s = f"{-p['span'] * (1 - i / 5):.3g}s" if self.kind == "line" else f"{int(p['n'] * i / 5)}"
            q.drawText(QRectF(x - 30, r.bottom() + 2, 60, 16), AC, s)
        col = theme.ch_colors()
        q.save()
        q.setClipRect(r)
        q.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        for n, x, y in ss:
            if y.size > 3 * r.width():
                i, y = minmax(y, 0, int(r.width()))
                x = x[i.astype(int)]
            q.setPen(QPen(QColor(col[ns.index(n) % 16]), 0))
            q.drawPolyline(QPolygonF([QPointF(a, b) for a, b in zip(r.x() + x * r.width(), r.bottom() - (y - lo) / (hi - lo) * r.height())]))
        q.restore()
        self._fit(q, QRectF(8, 4, W * .5, 20), p["title"], 12, align=AL, color=self.pal.muted)
        self._font(q, 11)
        x = W - 10
        for n in reversed(ns):
            w = q.fontMetrics().horizontalAdvance(n)
            x -= w
            q.setPen(QColor(col[ns.index(n) % 16]))
            q.drawText(QRectF(x, 4, w + 2, 20), AL, n)
            x -= 12
        if not ss and self.v.running:
            self._fit(q, r, "等待数据", 13, color=self.pal.muted)

    _line = _wave = _chart

    def _table(self, q, W, H) -> None:
        self._panel(q, W, H)
        y = self._title(q, W)
        ds = self.v.data
        ns = M.names(self.p["vars"]) or list(ds.s) or ["（运行后显示）"]
        cw = [W * .28] + [W * .24] * 3
        rh = 24
        self._font(q, 12)
        for r in range(-1, min(len(ns), int((H - y) / rh) - 1)):
            s = ds.s.get(ns[r]) if r >= 0 else None
            c = ("变量", "当前", "最小", "最大") if r < 0 else (ns[r], *(["—"] * 3 if s is None else [self.text(ds.get(ns[r])), self.text(s.lo), self.text(s.hi)]))
            yy = y + (r + 1) * rh
            q.fillRect(QRectF(1, yy, W - 2, rh), QColor(self.pal.raised if r < 0 else self.pal.field if r % 2 else self.pal.panel))
            q.setPen(QColor(self.pal.muted if r < 0 else self.pal.text))
            x = 0.0
            for k, t in enumerate(c):
                q.drawText(QRectF(x + 8, yy, cw[k] - 12, rh), AL if k == 0 else Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, t)
                x += cw[k]

    def _text(self, q, W, H) -> None:
        p = self.p
        self._font(q, p["size"] * 1.33, p["bold"])
        q.setPen(QColor(p["color"] or self.pal.text))
        a = {"left": Qt.AlignmentFlag.AlignLeft, "center": Qt.AlignmentFlag.AlignHCenter, "right": Qt.AlignmentFlag.AlignRight}[p["align"]]
        q.drawText(QRectF(4, 0, W - 8, H), a | Qt.AlignmentFlag.AlignVCenter | Qt.TextFlag.TextWordWrap, M.fmt_text(p["text"], self.v.data.get) if self.v.running else p["text"])

    # ---- 运行时交互 ----
    def _drag_to(self, pos: QPointF) -> None:
        p, W, H = self.p, self.d["w"], self.d["h"]
        if self.kind == "slider":
            f = (pos.x() - 16) / max(1, W - 32)
        else:
            c = QPointF(W / 2, (H - 20) / 2 + 2)
            a = math.degrees(math.atan2(c.y() - pos.y(), pos.x() - c.x()))
            f = ((225 - a) % 360) / 270
            if f > 1:
                f = 1.0 if f < 7 / 6 else 0.0
            if self.user is not None and self.press and abs(f - self._frac(self.user)) > .6:      # 防止跨越底部缺口时跳变
                return
        v = p["lo"] + min(1.0, max(0.0, f)) * (p["hi"] - p["lo"])
        if p["step"] > 0:
            v = p["lo"] + round((v - p["lo"]) / p["step"]) * p["step"]
        v = min(p["hi"], max(p["lo"], v))
        if v != self.user:
            self.user = v
            self.update()
            if p["live"]:
                self.v.command(M.fmt_cmd(p["cmd"], v))

    def mousePressEvent(self, e) -> None:
        if not self.v.running or e.button() != Qt.MouseButton.LeftButton:
            e.ignore()
            return
        k, p = self.kind, self.p
        if k in ("slider", "knob"):
            self._drag_to(e.pos())
            self.press = True
        elif k == "button":
            self.press = True
            self.update()
            if not p["confirm"]:
                self.v.command(p["cmd"])
        elif k == "switch":
            on = self.on_state()
            if self.v.command(p["off"] if on else p["on"]):
                self.user = 0.0 if on else 1.0
            self.update()
        elif k == "input":
            self.v.ask_value(self)
        else:
            e.ignore()

    def mouseMoveEvent(self, e) -> None:
        if self.press and self.kind in ("slider", "knob"):
            self._drag_to(e.pos())

    def mouseReleaseEvent(self, e) -> None:
        if not self.press:
            return
        self.press = False
        self.update()
        p = self.p
        if self.kind == "button":
            if p["confirm"]:
                if QRectF(0, 0, self.d["w"], self.d["h"]).contains(e.pos()):
                    self.v.confirm(p["title"], p["cmd"])
            elif p["rel"]:
                self.v.command(p["rel"])
        elif not p["live"]:
            self.v.command(M.fmt_cmd(p["cmd"], self.user))
