"""统一风格的 pyqtgraph 图表：主题配色、十字读数、中文右键菜单与导出。"""
from __future__ import annotations

import csv

import numpy as np
import pyqtgraph as pg
import pyqtgraph.exporters
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QPen
from PySide6.QtWidgets import QMenu

from ..core.units import fmt
from . import theme

pg.setConfigOptions(antialias=False)


def pen(color: str, w: float = 1, style=Qt.PenStyle.SolidLine) -> QPen:
    """实线细笔用 0 宽 cosmetic（快速路径），其余用普通笔。"""
    p = pg.mkPen(color, width=w, style=style)
    p.setCosmetic(True)
    return p


class Chart(pg.PlotWidget):
    def __init__(self, xlabel: str = "", ylabel: str = "", xunit: str = "", yunit: str = "", title: str = "", readout: bool = True,
                 legend: bool = False):
        super().__init__()
        self.xunit, self.yunit, self.title = xunit, yunit, title
        pi = self.getPlotItem()
        self.pi = pi
        pi.hideButtons()
        pi.setMenuEnabled(False)
        pi.showGrid(x=True, y=True, alpha=0.18)
        self.set_labels(xlabel, ylabel)
        for a in ("left", "bottom"):
            ax = pi.getAxis(a)
            ax.enableAutoSIPrefix(False)
            ax.setStyle(tickFont=theme.ui_font(8.5))
        if legend:
            self.legend = pi.addLegend(offset=(-10, 10), labelTextSize="9pt")
        self.curves: dict[str, pg.PlotDataItem] = {}
        self.readout = pg.TextItem("", anchor=(0, 0))
        self.vline, self.hline = pg.InfiniteLine(angle=90), pg.InfiniteLine(angle=0)
        self._ro = readout
        self.kx = self.ky = 1.0          # 坐标数值 × k = SI 数值，用于读数
        for it in (self.readout, self.vline, self.hline):
            it.setZValue(50)
            it.hide()
            pi.addItem(it, ignoreBounds=True)
        self._proxy = pg.SignalProxy(self.scene().sigMouseMoved, rateLimit=40, slot=self._moved)
        self.logx = self.logy = False
        theme.bus().changed.connect(self.retheme)
        self.retheme()

    def set_labels(self, x: str | None = None, y: str | None = None) -> None:
        c = theme.cur().plot_text
        for ax, s in (("bottom", x), ("left", y)):
            if s is not None:
                self.pi.setLabel(ax, s, color=c, **{"font-size": "9pt"})

    def retheme(self) -> None:
        p = theme.cur()
        try:
            self.setBackground(p.plot)
        except RuntimeError:                   # 对应的 C++ 对象已销毁
            return
        for a in ("left", "bottom", "right", "top"):
            ax = self.pi.getAxis(a)
            ax.setPen(pen(p.border))
            ax.setTextPen(p.plot_text)
        self.set_labels(self.pi.getAxis("bottom").labelText, self.pi.getAxis("left").labelText)
        self.readout.setColor(p.text)
        bg = QColor(p.panel)
        bg.setAlpha(225)
        self.readout.fill = pg.mkBrush(bg)
        self.readout.border = pen(p.border)
        for ln in (self.vline, self.hline):
            ln.setPen(pen(p.muted, 1, Qt.PenStyle.DotLine))
        if hasattr(self, "legend"):
            self.legend.setLabelTextColor(p.plot_text)
        for n, c in self.curves.items():
            if getattr(c, "es_color", None):
                self._apply(c, theme.map_color(c.es_color))

    def _apply(self, c, color: str) -> None:
        c.es_color = color
        if c.es_line:
            c.setPen(pen(color, c.es_w, c.es_style))
        if c.es_sym:
            c.setSymbolPen(None)
            c.setSymbolBrush(color)

    def curve(self, name: str, color: str | None = None, w: float = 1, style=Qt.PenStyle.SolidLine, symbol: str | None = None,
              line: bool = True, size: float = 7, legend: bool = True) -> pg.PlotDataItem:
        """取得（或新建）一条曲线。"""
        if name not in self.curves:
            c = self.pi.plot([], [], name=name if legend else None, pen=None, symbol=symbol, symbolSize=size)
            c.es_w, c.es_style, c.es_sym, c.es_line = w, style, symbol, line
            self._apply(c, color or theme.ch_colors()[len(self.curves) % 16])
            self.curves[name] = c
        return self.curves[name]

    def set(self, name: str, x, y, **k) -> pg.PlotDataItem:
        c = self.curve(name, **k)
        c.setData(np.asarray(x, float), np.asarray(y, float))
        return c

    def drop(self, name: str) -> None:
        c = self.curves.pop(name, None)
        if c:
            self.pi.removeItem(c)

    def drop_all(self) -> None:
        for n in list(self.curves):
            self.drop(n)

    def set_log(self, x: bool = False, y: bool = False) -> None:
        self.logx, self.logy = x, y
        self.pi.setLogMode(x, y)

    def _moved(self, ev) -> None:
        if not self._ro:
            return
        pos: QPointF = ev[0]
        vb = self.pi.vb
        if not self.pi.sceneBoundingRect().contains(pos):
            for i in (self.readout, self.vline, self.hline):
                i.hide()
            return
        p = vb.mapSceneToView(pos)
        x, y = p.x(), p.y()
        self.vline.setPos(x)
        self.hline.setPos(y)
        xv, yv = (10 ** x if self.logx else x) * self.kx, (10 ** y if self.logy else y) * self.ky
        self.readout.setText(f"{fmt(xv, self.xunit)}\n{fmt(yv, self.yunit)}")
        r = vb.viewRect()
        left, top = x > r.center().x(), y > r.center().y()
        self.readout.setAnchor((1.08 if left else -0.08, -0.2 if top else 1.2))
        self.readout.setPos(x, y)
        for i in (self.readout, self.vline, self.hline):
            i.show()

    def leaveEvent(self, e):
        for i in (self.readout, self.vline, self.hline):
            i.hide()
        super().leaveEvent(e)

    def contextMenuEvent(self, e):
        m = QMenu(self)
        m.addAction("自动范围").triggered.connect(lambda *_: self.pi.enableAutoRange())
        g = m.addAction("显示网格")
        g.setCheckable(True)
        g.setChecked(self.pi.ctrl.xGridCheck.isChecked())
        g.triggered.connect(lambda v: self.pi.showGrid(x=v, y=v, alpha=0.18))
        m.addSeparator()
        m.addAction("导出 PNG…").triggered.connect(lambda *_: self.export("png"))
        m.addAction("导出 SVG…").triggered.connect(lambda *_: self.export("svg"))
        m.addAction("导出曲线数据 CSV…").triggered.connect(lambda *_: self.export("csv"))
        m.exec(e.globalPos())

    def export(self, kind: str, path: str = "") -> None:
        from .widgets import ask_save
        f = path or ask_save(self, "导出图表", f"{self.title or '图表'}.{kind}", {"png": "PNG 图片 (*.png)", "svg": "SVG 矢量图 (*.svg)", "csv": "CSV 文件 (*.csv)"}[kind])
        if not f:
            return
        for i in (self.readout, self.vline, self.hline):
            i.hide()
        if kind == "png":
            ex = pyqtgraph.exporters.ImageExporter(self.pi)
            ex.parameters()["width"] = max(1600, self.width() * 2)
            ex.export(f)
        elif kind == "svg":
            pyqtgraph.exporters.SVGExporter(self.pi).export(f)
        else:
            cs = [(n, *c.getOriginalDataset()) for n, c in self.curves.items() if c.isVisible() and c.getOriginalDataset()[0] is not None]
            with open(f, "w", newline="", encoding="utf-8-sig") as fh:
                w = csv.writer(fh)
                w.writerow([h for n, _, _ in cs for h in (f"{n}·X({self.xunit})", f"{n}·Y({self.yunit})")])
                for i in range(max((len(x) for _, x, _ in cs), default=0)):
                    w.writerow([v for _, x, y in cs for v in ((f"{x[i]:.9g}", f"{y[i]:.9g}") if i < len(x) else ("", ""))])


class ImageChart(Chart):
    """热图（瀑布图、时频图）。"""

    def __init__(self, xlabel: str, ylabel: str, xunit: str = "", yunit: str = "", title: str = ""):
        super().__init__(xlabel, ylabel, xunit, yunit, title)
        self.img = pg.ImageItem(axisOrder="row-major")
        self.pi.addItem(self.img)
        self.cmap = pg.colormap.get("viridis")
        self.img.setLookupTable(self.cmap.getLookupTable(nPts=256))
        self.pi.showGrid(x=False, y=False)

    def show_image(self, a: np.ndarray, x0: float, x1: float, y0: float, y1: float, lo: float, hi: float) -> None:
        self.img.setImage(a, autoLevels=False, levels=(lo, hi))
        self.img.setRect(pg.QtCore.QRectF(x0, y0, x1 - x0, y1 - y0))


def subsample(x: np.ndarray, y: np.ndarray, bins: int = 1500) -> tuple[np.ndarray, np.ndarray]:
    """曲线点数过多时做峰值抽取。"""
    from ..core.decimate import minmax
    if y.size <= 2 * bins:
        return x, y
    y0 = np.where(np.isfinite(y), y, np.nanmin(y) if np.isfinite(y).any() else 0)
    i, v = minmax(y0, 0, bins)
    return x[i.astype(int)], v


def axis_scale(v, unit: str) -> tuple[float, str]:
    """为线性坐标选择词头：→ (系数, 单位文字)。例：最大值 3e-5 s → (1e-6, 'µs')。"""
    from ..core.units import NO_PREFIX
    a = np.asarray(v, float)
    m = float(np.nanmax(np.abs(a))) if a.size else 0.0
    if unit in NO_PREFIX or m <= 0 or 1e-1 <= m < 1e4:
        return 1.0, unit
    for k, p in ((1e9, "G"), (1e6, "M"), (1e3, "k"), (1, ""), (1e-3, "m"), (1e-6, "µ"), (1e-9, "n"), (1e-12, "p")):
        if m >= k:
            return k, p + unit
    return 1.0, unit
