"""原理图绘制：矢量、随主题变色，可导出 SVG/PNG。电阻采用国标矩形符号。"""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QMenu, QSizePolicy, QWidget

from ..calc.sch import Part, Sch
from ..core.units import fmt
from . import theme

UNIT = {"R": "Ω", "C": "F", "L": "H", "V": "V", "AC": "V", "I": "A"}


def _bounds(s: Sch) -> QRectF:
    xs, ys = [], []

    def add(x, y, m=0.0):
        xs.extend((x - m, x + m))
        ys.extend((y - m, y + m))
    for a in s.parts:
        for p in a.pins.values():
            add(*p, 0.9)
        if len(a.pins) == 2:
            (x1, y1), (x2, y2) = a.pins.values()
            mx, my = (x1 + x2) / 2, (y1 + y2) / 2
            if x1 == x2:                                  # 竖直元件：文字在侧面
                add(mx + a.side * 3.2, my)
            else:
                add(mx, my - a.side * 1.7)
        if a.box:
            x, y, w, h = a.box
            add(x, y)
            add(x + w, y + h)
    for w in s.wires:
        for p in w:
            add(*p, 0.3)
    for p in s.gnds:
        add(p[0], p[1] + 1.0, 0.4)
    for p, n, side in s.terms:
        k = 0.55 * len(n) + 0.8
        add(*p, 0.4)
        add(p[0] + {"l": -k, "r": k}.get(side, 0), p[1] + {"t": -1.1, "b": 1.1}.get(side, 0))
    for d in s.deco:
        if d[0] == "text":
            k = 0.32 * len(d[3]) * d[6] + 0.3
            dx = {"c": 0, "l": k, "r": -k}[d[4]]
            add(d[1] + dx, d[2], 0)
            xs.extend((d[1] + dx - k, d[1] + dx + k))
            ys.extend((d[2] - 0.6, d[2] + 0.6))
        elif d[0] == "line":
            for p in d[1]:
                add(*p, 0.2)
        elif d[0] == "rect":
            add(d[1], d[2], 0.2)
            add(d[1] + d[3], d[2] + d[4], 0.2)
        elif d[0] == "circle":
            add(d[1], d[2], d[3] + 0.2)
        elif d[0] == "dim":
            add(*d[1], 0.9)
            add(*d[2], 0.9)
            if d[1][0] == d[2][0]:
                add(d[1][0] + (0.5 * len(d[3]) + 0.8) * (1 if d[4] > 0 else -1), d[1][1])
    return QRectF(min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)) if xs else QRectF(0, 0, 1, 1)


class Painter:
    """把 Sch 画到 QPainter；u 为每格像素。"""

    def __init__(self, p: QPainter, u: float, pal: theme.Palette):
        self.p, self.u, self.pal = p, u, pal
        self.c = {"text": pal.text, "wire": pal.text, "muted": pal.muted, "accent": pal.accent, "raised": pal.raised, "warn": pal.warn,
                  "ok": pal.ok, "err": pal.err, "bg": pal.field, "copper": "#c77b30", "board": "#2f6b4f"}

    def col(self, n: str) -> QColor:
        return QColor(self.c.get(n, n))

    def pen(self, c="wire", w=1.0, dash=False) -> None:
        q = QPen(self.col(c), max(1.0, self.u * 0.075 * w))
        q.setCapStyle(Qt.PenCapStyle.RoundCap)
        q.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        if dash:
            q.setStyle(Qt.PenStyle.DashLine)
        self.p.setPen(q)
        self.p.setBrush(Qt.BrushStyle.NoBrush)

    def font(self, k=1.0, mono=False) -> None:
        f = QFont(theme.ui_font())
        f.setPixelSize(max(8, round(self.u * 0.66 * k)))
        self.p.setFont(f)

    def pt(self, x, y) -> QPointF:
        return QPointF(x * self.u, y * self.u)

    def ln(self, *pts) -> None:
        self.p.drawPolyline(QPolygonF([self.pt(*q) for q in pts]))

    def txt(self, x, y, s, align="c", color="text", size=1.0) -> None:
        self.font(size)
        self.p.setPen(self.col(color))
        w, h = 40 * self.u, 1.6 * self.u
        X = x * self.u - {"c": w / 2, "l": 0, "r": w}[align]
        fl = {"c": Qt.AlignmentFlag.AlignHCenter, "l": Qt.AlignmentFlag.AlignLeft, "r": Qt.AlignmentFlag.AlignRight}[align]
        self.p.drawText(QRectF(X, y * self.u - h / 2, w, h), fl | Qt.AlignmentFlag.AlignVCenter, s)

    # ---- 主流程 ----
    def draw(self, s: Sch) -> None:
        self.p.setRenderHint(QPainter.RenderHint.Antialiasing)
        for d in s.deco:
            if d[0] in ("rect", "circle"):
                self.deco(d)
        self.pen()
        for w in s.wires:
            self.ln(*w)
        self.p.setPen(Qt.PenStyle.NoPen)
        self.p.setBrush(self.col("wire"))
        for x, y in s.dots():
            self.p.drawEllipse(self.pt(x, y), self.u * 0.14, self.u * 0.14)
        for a in s.parts:
            self.part(a)
        for x, y in s.gnds:
            self.pen()
            self.ln((x, y), (x, y + 0.35))
            for i, w in enumerate((0.55, 0.35, 0.15)):
                self.ln((x - w, y + 0.35 + i * 0.2), (x + w, y + 0.35 + i * 0.2))
        for (x, y), n, side in s.terms:
            self.pen()
            self.p.setBrush(self.col("bg"))
            self.p.drawEllipse(self.pt(x, y), self.u * 0.16, self.u * 0.16)
            dx, dy, al = {"l": (-0.4, 0, "r"), "r": (0.4, 0, "l"), "t": (0, -0.65, "c"), "b": (0, 0.7, "c")}[side]
            self.txt(x + dx, y + dy, n, al, "accent")
        for d in s.deco:
            if d[0] not in ("rect", "circle"):
                self.deco(d)

    def deco(self, d) -> None:
        k = d[0]
        if k == "text":
            self.txt(*d[1:3], d[3], d[4], d[5], d[6])
        elif k == "line":
            _, pts, color, arrow, w, dash = d
            self.pen(color, w, dash)
            self.ln(*pts)
            if arrow:
                self.head(pts[-2], pts[-1], color)
        elif k == "rect":
            _, x, y, w, h, fill, stroke, r = d
            self.pen(stroke) if stroke else self.p.setPen(Qt.PenStyle.NoPen)
            self.p.setBrush(self.col(fill) if fill else Qt.BrushStyle.NoBrush)
            self.p.drawRoundedRect(QRectF(x * self.u, y * self.u, w * self.u, h * self.u), r * self.u, r * self.u)
        elif k == "circle":
            _, x, y, r, fill, stroke = d
            self.pen(stroke) if stroke else self.p.setPen(Qt.PenStyle.NoPen)
            self.p.setBrush(self.col(fill) if fill else Qt.BrushStyle.NoBrush)
            self.p.drawEllipse(self.pt(x, y), r * self.u, r * self.u)
        else:                                            # 尺寸线：两端箭头 + 文字
            _, (x1, y1), (x2, y2), s, off = d
            self.pen("muted")
            self.ln((x1, y1), (x2, y2))
            self.head((x1, y1), (x2, y2), "muted")
            self.head((x2, y2), (x1, y1), "muted")
            if y1 == y2:
                self.txt((x1 + x2) / 2, y1 - off, s, "c", "muted", 0.9)
            else:
                self.txt(x1 + off, (y1 + y2) / 2, s, "l" if off > 0 else "r", "muted", 0.9)

    def head(self, a, b, color) -> None:
        t = math.atan2(b[1] - a[1], b[0] - a[0])
        q = [b] + [(b[0] - 0.42 * math.cos(t + s), b[1] - 0.42 * math.sin(t + s)) for s in (0.4, -0.4)]
        self.p.setPen(Qt.PenStyle.NoPen)
        self.p.setBrush(self.col(color))
        self.p.drawPolygon(QPolygonF([self.pt(*x) for x in q]))

    # ---- 元件符号 ----
    def part(self, a: Part) -> None:
        if a.kind == "IC":
            x, y, w, h = a.box
            self.pen()
            self.p.setBrush(self.col("raised"))
            self.p.drawRect(QRectF(x * self.u, y * self.u, w * self.u, h * self.u))
            for n, (s, o) in a.opt["sides"].items():
                px, py = a.pins[n]
                self.pen()
                e = {"L": (x, py), "R": (x + w, py), "T": (px, y), "B": (px, y + h)}[s]
                self.ln((px, py), e)
                self.txt(*{"L": (x + 0.25, py, n, "l"), "R": (x + w - 0.25, py, n, "r"), "T": (px, y + 0.55, n, "c"), "B": (px, y + h - 0.55, n, "c")}[s], "text", 0.82)
            self.txt(x + w / 2, y + h / 2, a.label or a.name, "c", "accent")
            return
        if a.kind == "OPA":
            x, y = a.opt["c"]
            self.pen()
            self.p.setBrush(self.col("raised"))
            self.p.drawPolygon(QPolygonF([self.pt(x - 1.3, y - 1.8), self.pt(x - 1.3, y + 1.8), self.pt(x + 1.5, y)]))
            for k in ("+", "-"):
                px, py = a.pins[k]
                self.pen()
                self.ln((px, py), (x - 1.3, py))
                self.txt(x - 0.9, py, "+" if k == "+" else "−", "c", "text", 1.05)
            self.pen()
            self.ln((x + 1.5, y), a.pins["out"])
            return
        if a.kind == "NMOS":
            self.nmos(a)
            return
        (x1, y1), (x2, y2) = a.pins.values()
        cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
        L = math.hypot(x2 - x1, y2 - y1)
        self.p.save()
        self.p.translate(cx * self.u, cy * self.u)
        self.p.rotate(math.degrees(math.atan2(y2 - y1, x2 - x1)))
        half = {"R": 1.0, "C": 0.16, "L": 1.0, "D": 0.36, "LED": 0.36, "SCR": 0.36, "V": 0.75, "AC": 0.75, "I": 0.75, "SW": 0.7, "BOX": 1.1}[a.kind]
        half = min(half, L / 2)
        self.pen()
        self.ln((-L / 2, 0), (-half, 0))
        self.ln((half, 0), (L / 2, 0))
        self.sym(a, half, abs(y2 - y1) > abs(x2 - x1))
        self.p.restore()
        s = a.label or ("" if a.val is None else fmt(a.val, UNIT.get(a.kind, "")))
        if s and "." in s:                                # 去掉尾零：10.00 kΩ → 10 kΩ
            n, _, u = s.partition(" ")
            if n.replace(".", "").replace("-", "").isdigit():
                s = f"{n.rstrip('0').rstrip('.')} {u}".strip()
        w = {"R": .42, "C": .7, "L": .45, "V": .8, "AC": .8, "I": .8}.get(a.kind, .75)
        name = a.name if not a.opt.get("hide") else ""
        if x1 == x2:
            x, al = cx + a.side * (w + 0.25), "l" if a.side > 0 else "r"
            self.txt(x, cy - (0.4 if s else 0), name, al)
            if s:
                self.txt(x, cy + 0.42, s, al, "accent", 0.9)
        else:
            y = cy - a.side * (w + 0.45)
            if s and name:
                self.txt(cx, y - (0.8 if a.side > 0 else 0), name)
                self.txt(cx, y + (0 if a.side > 0 else 0.8), s, "c", "accent", 0.9)
            else:
                self.txt(cx, y, name or s, "c", "text" if name else "accent")

    def sym(self, a: Part, h: float, vert: bool) -> None:
        p, u, k = self.p, self.u, a.kind
        fill = self.col("bg")
        if k in ("R", "BOX"):
            p.setBrush(fill)
            p.drawRect(QRectF(-h * u, -0.36 * u, 2 * h * u, 0.72 * u))
        elif k == "C":
            self.pen(w=1.6)
            self.ln((-h, -0.62), (-h, 0.62))
            if a.opt.get("polar"):
                q = QPainterPath(self.pt(h + 0.14, -0.62))
                q.quadTo(self.pt(h - 0.14, 0), self.pt(h + 0.14, 0.62))
                p.drawPath(q)
                self.pen()
                self.ln((-0.75, -0.5), (-0.45, -0.5))
                self.ln((-0.6, -0.65), (-0.6, -0.35))
            else:
                self.ln((h, -0.62), (h, 0.62))
        elif k == "L":
            q = QPainterPath(self.pt(-h, 0))
            r = h / 4
            for i in range(4):
                q.arcTo(QRectF((-h + 2 * r * i) * u, -r * 1.25 * u, 2 * r * u, 2.5 * r * u), 180, -180)
            p.drawPath(q)
        elif k in ("D", "LED", "SCR"):
            p.setBrush(self.col("wire") if k == "D" else fill)
            p.drawPolygon(QPolygonF([self.pt(-h, -0.42), self.pt(-h, 0.42), self.pt(h, 0)]))
            self.pen(w=1.3)
            self.ln((h, -0.45), (h, 0.45))
            if k == "SCR":
                self.pen()
                self.ln((h, 0), (h + 0.35, 0.4), (h + 0.35, 0.75))
            if k == "LED":
                for dx in (-0.1, 0.35):
                    self.pen("accent")
                    self.ln((dx, -0.55), (dx + 0.35, -1.0))
                    self.head((dx, -0.55), (dx + 0.38, -1.05), "accent")
        elif k in ("V", "AC", "I"):
            p.setBrush(fill)
            p.drawEllipse(self.pt(0, 0), h * u, h * u)
            self.pen()
            if k == "AC":
                p.save()
                if vert:
                    p.rotate(-90)
                q = QPainterPath(self.pt(-0.42, 0))
                q.cubicTo(self.pt(-0.25, -0.5), self.pt(-0.12, -0.5), self.pt(0, 0))
                q.cubicTo(self.pt(0.12, 0.5), self.pt(0.25, 0.5), self.pt(0.42, 0))
                p.drawPath(q)
                p.restore()
            elif k == "V":
                self.ln((-0.45, -0.18), (-0.45, 0.18))
                self.ln((-0.63, 0), (-0.27, 0))
                self.ln((0.45, -0.18), (0.45, 0.18))
            else:
                self.ln((0.45, 0), (-0.45, 0))
                self.head((0.45, 0), (-0.5, 0), "wire")
        elif k == "SW":
            self.ln((-h, 0), (h * 0.9, -0.55))
            p.setBrush(fill)
            for x in (-h, h):
                p.drawEllipse(self.pt(x, 0), 0.12 * u, 0.12 * u)

    def nmos(self, a: Part) -> None:
        x, y = a.opt["c"]
        self.p.save()
        self.p.translate(x * self.u, y * self.u)
        if a.opt["rot"]:
            self.p.rotate(-90)                            # D 朝左、S 朝右、G 朝下
        self.pen()
        self.ln((-1, 0), (-0.55, 0))
        self.pen(w=1.4)
        self.ln((-0.55, -0.5), (-0.55, 0.5))
        for q in ((-0.6, -0.28), (-0.16, 0.16), (0.28, 0.6)):
            self.ln((-0.35, q[0]), (-0.35, q[1]))
        self.pen()
        self.ln((-0.35, -0.44), (0, -0.44), (0, -1))
        self.ln((-0.35, 0.44), (0, 0.44), (0, 1))
        self.ln((-0.35, 0), (0, 0), (0, 0.44))
        self.head((0, 0), (-0.33, 0), "wire")
        self.p.restore()
        if a.opt["rot"]:
            self.txt(x, y - 0.75, a.name)
            if a.label:
                self.txt(x - 0.35, y + 1.0, a.label, "r", "accent", 0.9)
        else:
            self.txt(x + 0.4, y - 0.3, a.name, "l")
            if a.label:
                self.txt(x + 0.4, y + 0.5, a.label, "l", "accent", 0.9)


def paint(p: QPainter, s: Sch, rect: QRectF, pal: theme.Palette, umax: float = 30.0) -> None:
    b = _bounds(s)
    u = min(umax, rect.width() / max(b.width(), 1), rect.height() / max(b.height(), 1))
    p.save()
    p.translate(rect.center().x() - b.center().x() * u, rect.center().y() - b.center().y() * u)
    Painter(p, u, pal).draw(s)
    p.restore()


def image(s: Sch, u: float = 36.0, pal: theme.Palette | None = None) -> QImage:
    """白底图片，供报告与导出使用。"""
    b = _bounds(s)
    im = QImage(int((b.width() + 1) * u), int((b.height() + 1) * u), QImage.Format.Format_RGB32)
    im.fill(QColor("#ffffff"))
    p = QPainter(im)
    paint(p, s, QRectF(im.rect()), pal or theme.LIGHT, u)
    p.end()
    return im


def save_svg(s: Sch, path: str) -> None:
    from PySide6.QtSvg import QSvgGenerator
    b = _bounds(s)
    g = QSvgGenerator()
    g.setFileName(path)
    sz = QSize(int((b.width() + 1) * 24), int((b.height() + 1) * 24))
    g.setSize(sz)
    g.setViewBox(QRectF(0, 0, sz.width(), sz.height()))
    p = QPainter(g)
    paint(p, s, QRectF(0, 0, sz.width(), sz.height()), theme.LIGHT, 24)
    p.end()


class SchView(QWidget):
    def __init__(self):
        super().__init__()
        self.s: Sch | None = None
        self.name = "原理图"
        self.setMinimumSize(280, 200)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        theme.bus().changed.connect(self.update)

    def set_sch(self, s: Sch | None) -> None:
        self.s = s
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(theme.cur().field))
        if self.s:
            paint(p, self.s, QRectF(self.rect()).adjusted(14, 10, -14, -10), theme.cur())

    def contextMenuEvent(self, e):
        if not self.s:
            return
        m = QMenu(self)
        m.addAction("导出原理图 SVG…").triggered.connect(lambda *_: self.export("svg"))
        m.addAction("导出原理图 PNG…").triggered.connect(lambda *_: self.export("png"))
        m.exec(e.globalPos())

    def export(self, kind: str, path: str = "") -> None:
        from .widgets import ask_save
        f = path or ask_save(self, "导出原理图", f"{self.name}.{kind}", {"svg": "SVG 矢量图 (*.svg)", "png": "PNG 图片 (*.png)"}[kind])
        if f and kind == "svg":
            save_svg(self.s, f)
        elif f:
            image(self.s).save(f)
