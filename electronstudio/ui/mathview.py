"""公式显示：用 matplotlib 的 mathtext 排版（无需安装 LaTeX），转为矢量路径绘制。"""
from __future__ import annotations

from functools import lru_cache

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QTransform
from PySide6.QtWidgets import QSizePolicy, QWidget

from . import theme


@lru_cache(maxsize=1500)
def tex_path(tex: str, size: float = 100.0) -> QPainterPath:
    """LaTeX → 路径（y 向下，基线在 0）。"""
    from matplotlib.font_manager import FontProperties
    from matplotlib.textpath import TextPath
    from matplotlib.path import Path as MP
    tp = TextPath((0, 0), f"${tex}$", size=size, prop=FontProperties(family="DejaVu Sans", math_fontfamily="stix"))
    q = QPainterPath()
    q.setFillRule(Qt.FillRule.WindingFill)
    for v, code in tp.iter_segments(curves=True, simplify=False):
        if code == MP.MOVETO:
            q.moveTo(v[0], -v[1])
        elif code == MP.LINETO:
            q.lineTo(v[0], -v[1])
        elif code == MP.CURVE3:
            q.quadTo(v[0], -v[1], v[2], -v[3])
        elif code == MP.CURVE4:
            q.cubicTo(v[0], -v[1], v[2], -v[3], v[4], -v[5])
        elif code == MP.CLOSEPOLY:
            q.closeSubpath()
    return q


class MathView(QWidget):
    """一行公式；宽度不足时整体缩小。"""

    def __init__(self, tex: str = "", pt: float = 12.5, role: str = "text"):
        super().__init__()
        self.pt, self.role = pt, role
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        theme.bus().changed.connect(self.update)
        self.set_tex(tex)

    def set_tex(self, tex: str) -> None:
        self.tex = tex
        self.path = tex_path(tex) if tex else QPainterPath()
        self.setFixedHeight(self.sizeHint().height())
        self.update()

    def _k(self) -> float:
        return self.pt * self.logicalDpiY() / 72 / 100

    def sizeHint(self) -> QSize:
        r = self.path.boundingRect()
        return QSize(int(r.width() * self._k()) + 6, max(18, int(r.height() * self._k()) + 8))

    def minimumSizeHint(self) -> QSize:
        return QSize(40, self.sizeHint().height())

    def paintEvent(self, _):
        if self.path.isEmpty():
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = self.path.boundingRect()
        k = min(self._k(), (self.width() - 4) / max(r.width(), 1))
        t = QTransform().translate(2 - r.x() * k, self.height() / 2 - r.center().y() * k).scale(k, k)
        p.setTransform(t, True)
        p.fillPath(self.path, QColor(getattr(theme.cur(), self.role)))


def draw_tex(p: QPainter, rect: QRectF, tex: str, color: str, px: float) -> float:
    """在任意 QPainter 上靠左绘制，返回宽度。"""
    q = tex_path(tex)
    r = q.boundingRect()
    k = min(px / 100, rect.width() / max(r.width(), 1))
    p.save()
    p.translate(rect.x() - r.x() * k, rect.center().y() - r.center().y() * k)
    p.scale(k, k)
    p.fillPath(q, QColor(color))
    p.restore()
    return r.width() * k
