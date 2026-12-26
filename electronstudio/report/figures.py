"""报告插图：按黑白打印要求绘制，曲线用线型与标记区分，不依赖颜色。"""
from __future__ import annotations

import io
import logging

import numpy as np

STYLES = [("-", "o"), ("--", "^"), ("-.", "s"), (":", "D"), ("-", "v"), ("--", "x"), ("-.", "+"), (":", "*")]
GREYS = ["#000000", "#444444", "#777777", "#000000"]


def fig(xlabel: str, ylabel: str, series: list[dict], logx: bool = False, logy: bool = False, xlim=None, ylim=None) -> dict:
    """series 每项：x, y, name, kind = line / dash / points / linepoints / step。"""
    f = lambda a: [None if v != v else float(v) for v in np.asarray(a, float)]                      # noqa: E731
    return dict(xlabel=xlabel, ylabel=ylabel, logx=logx, logy=logy, xlim=xlim, ylim=ylim, series=[{**s, "x": f(s["x"]), "y": f(s["y"])} for s in series])


def draw(spec: dict, kind: str = "png", dpi: int = 300, size=(14.5, 7.2)) -> bytes:
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure
    import matplotlib as mpl

    from .fonts import families
    rc = {"font.family": families(), "axes.unicode_minus": False, "font.size": 9, "svg.fonttype": "path", "mathtext.fontset": "stix", "axes.linewidth": .8}
    logging.getLogger("matplotlib.font_manager").setLevel(logging.ERROR)
    with mpl.rc_context(rc):
        f = Figure(figsize=(size[0] / 2.54, size[1] / 2.54), dpi=dpi, facecolor="white", layout="constrained")
        FigureCanvasAgg(f)
        ax = f.add_subplot()
        nl = np_ = 0
        for s in spec["series"]:
            x, y = np.array(s["x"], float), np.array(s["y"], float)
            k = s.get("kind", "line")
            if k in ("points", "linepoints"):
                m = STYLES[np_ % 8][1]
                np_ += 1
                fill = {} if m in "x+*" else {"markerfacecolor": "white" if np_ % 2 else "#555555"}
                ax.plot(x, y, linestyle="none" if k == "points" else STYLES[(np_ - 1) % 4][0], marker=m, color="black", markersize=5, linewidth=.9, label=s.get("name"), **fill)
            elif k == "dash":
                ax.plot(x, y, "--", color="#777777", linewidth=.9, label=s.get("name"))
            elif k == "step":
                ax.stairs(y, x, color="black", fill=True, facecolor="#dddddd", linewidth=.9, label=s.get("name"))
            else:
                ax.plot(x, y, STYLES[nl % 4][0], color=GREYS[nl % 4], linewidth=1.1 + .3 * (nl == 0), label=s.get("name"))
                nl += 1
        ax.set_xlabel(spec["xlabel"])
        ax.set_ylabel(spec["ylabel"])
        if spec.get("logx"):
            ax.set_xscale("log")
        if spec.get("logy"):
            ax.set_yscale("log")
        if spec.get("xlim"):
            ax.set_xlim(*spec["xlim"])
        if spec.get("ylim"):
            ax.set_ylim(*spec["ylim"])
        ax.grid(True, color="#cccccc", linewidth=.5)
        ax.tick_params(direction="in")
        if sum(bool(s.get("name")) for s in spec["series"]) > 1:
            ax.legend(frameon=True, framealpha=.9, edgecolor="#999999", fontsize=8, fancybox=False)
        b = io.BytesIO()
        f.savefig(b, format=kind, dpi=dpi)
        return b.getvalue()
