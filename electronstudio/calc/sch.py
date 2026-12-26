"""原理图几何模型：元件引脚与导线都落在网格上，可提取网表做连接检查。

坐标单位为网格，x 向右、y 向下。只描述几何，不依赖 Qt；绘制见 ui/schview.py。
"""
from __future__ import annotations

from dataclasses import dataclass, field

P = tuple[float, float]


@dataclass
class Part:
    kind: str
    name: str
    pins: dict[str, P]
    label: str = ""
    val: float | None = None
    side: int = 1                       # 标注位置：1 上/右，-1 下/左
    box: tuple[float, float, float, float] | None = None
    opt: dict = field(default_factory=dict)


class Sch:
    def __init__(self) -> None:
        self.parts: list[Part] = []
        self.wires: list[list[P]] = []
        self.gnds: list[P] = []
        self.terms: list[tuple[P, str, str]] = []
        self.deco: list[tuple] = []          # 装饰：不参与电气连接

    # ---- 元件 ----
    def two(self, kind: str, name: str, a: P, b: P, val: float | None = None, label: str = "", side: int = 1, pins=("1", "2"), **opt) -> None:
        self.parts.append(Part(kind, name, {pins[0]: a, pins[1]: b}, label, val, side, None, opt))

    def R(self, n, a, b, val=None, label="", side=1): self.two("R", n, a, b, val, label, side)
    def C(self, n, a, b, val=None, label="", side=1, polar=False): self.two("C", n, a, b, val, label, side, polar=polar)
    def L(self, n, a, b, val=None, label="", side=1): self.two("L", n, a, b, val, label, side)
    def D(self, n, a, k, label="", side=1, kind="D"): self.two(kind, n, a, k, None, label, side, ("A", "K"))
    def V(self, n, p, m, val=None, label="", side=-1): self.two("V", n, p, m, val, label, side, ("+", "-"))
    def AC(self, n, p, m, val=None, label="", side=-1): self.two("AC", n, p, m, val, label, side, ("+", "-"))
    def I(self, n, p, m, val=None, label="", side=-1): self.two("I", n, p, m, val, label, side, ("+", "-"))

    def nmos(self, n: str, x: float, y: float, label: str = "", rot: int = 0) -> None:
        """rot=0：D 上 S 下 G 左；rot=1：D 左 S 右 G 下。"""
        pins = {"D": (x, y - 1), "S": (x, y + 1), "G": (x - 1, y)} if rot == 0 else {"D": (x - 1, y), "S": (x + 1, y), "G": (x, y + 1)}
        self.parts.append(Part("NMOS", n, pins, label, None, 1, None, {"rot": rot, "c": (x, y)}))

    def opamp(self, n: str, x: float, y: float, plus_top: bool = False) -> None:
        a, b = ("+", "-") if plus_top else ("-", "+")
        self.parts.append(Part("OPA", n, {a: (x - 2, y - 1), b: (x - 2, y + 1), "out": (x + 2, y)}, "", None, 1, None, {"c": (x, y), "pt": plus_top}))

    def ic(self, n: str, x: float, y: float, w: float, h: float, pins: dict[str, tuple[str, float]], title: str = "") -> None:
        """方框器件；pins: {引脚名: (边 L/R/T/B, 偏移)}，引脚端点距边框 1 格。"""
        q = {}
        for k, (s, o) in pins.items():
            q[k] = {"L": (x - 1, y + o), "R": (x + w + 1, y + o), "T": (x + o, y - 1), "B": (x + o, y + h + 1)}[s]
        self.parts.append(Part("IC", n, q, title, None, 1, (x, y, w, h), {"sides": pins}))

    def wire(self, *pts: P) -> None:
        self.wires.append(list(pts))

    def gnd(self, *pts: P) -> None:
        self.gnds += pts

    def term(self, p: P, name: str, side: str = "r") -> None:
        """端子（网络名）。side 为文字方位 l/r/t/b。"""
        self.terms.append((p, name, side))

    # ---- 装饰 ----
    def text(self, x, y, s, align="c", color="text", size=1.0): self.deco.append(("text", x, y, s, align, color, size))
    def line(self, pts, color="text", arrow=False, w=1.0, dash=False): self.deco.append(("line", pts, color, arrow, w, dash))
    def rect(self, x, y, w, h, fill=None, stroke="text", r=0.0): self.deco.append(("rect", x, y, w, h, fill, stroke, r))
    def circle(self, x, y, r, fill=None, stroke="text"): self.deco.append(("circle", x, y, r, fill, stroke))

    def dim(self, a: P, b: P, s: str, off: float = 0.5) -> None:
        self.deco.append(("dim", a, b, s, off))

    def block(self, x, y, w, h, s: str, sub: str = "") -> None:
        self.rect(x, y, w, h, "raised", "wire", 0.15)
        self.text(x + w / 2, y + h / 2 - (0.35 if sub else 0), s)
        if sub:
            self.text(x + w / 2, y + h / 2 + 0.45, sub, color="accent", size=0.9)

    def arrow(self, *pts, label: str = "") -> None:
        self.line(list(pts), "wire", True)
        if label:
            (x1, y1), (x2, y2) = pts[0], pts[1]
            self.text((x1 + x2) / 2, min(y1, y2) - 0.4, label, color="muted", size=0.9)

    # ---- 电气连接 ----
    def segments(self) -> list[tuple[P, P]]:
        return [(w[i], w[i + 1]) for w in self.wires for i in range(len(w) - 1)]

    @staticmethod
    def on_seg(p: P, s: tuple[P, P]) -> bool:
        (x1, y1), (x2, y2) = s
        if abs((x2 - x1) * (p[1] - y1) - (y2 - y1) * (p[0] - x1)) > 1e-9:
            return False
        return min(x1, x2) - 1e-9 <= p[0] <= max(x1, x2) + 1e-9 and min(y1, y2) - 1e-9 <= p[1] <= max(y1, y2) + 1e-9

    def points(self) -> list[P]:
        return [q for w in self.wires for q in w] + [q for a in self.parts for q in a.pins.values()] + self.gnds + [t[0] for t in self.terms]

    def dots(self) -> list[P]:
        """需要画连接点的位置：三条及以上支路相遇。"""
        seg = self.segments()
        ends = [q for a in self.parts for q in a.pins.values()] + self.gnds + [t[0] for t in self.terms]
        out = []
        for p in set(self.points()):
            n = sum(q == p for q in ends)
            for s in seg:
                if p in s:
                    n += 1
                elif self.on_seg(p, s):
                    n += 2
            if n >= 3:
                out.append(p)
        return out

    def netlist(self) -> dict[str, str]:
        """{"R1.1": 网络名}。接地网络名为 GND，端子网络用端子名，其余为 N1、N2…"""
        pts = list(dict.fromkeys(self.points()))
        par = {p: p for p in pts}

        def find(p):
            while par[p] != p:
                par[p] = par[par[p]]
                p = par[p]
            return p
        for s in self.segments():
            on = [p for p in pts if self.on_seg(p, s)]
            for p in on[1:]:
                par[find(p)] = find(on[0])
        for g in self.gnds[1:]:
            par[find(g)] = find(self.gnds[0])
        by: dict[str, P] = {}
        for p, n, _ in self.terms:                   # 同名端子视为同一网络
            if n in by:
                par[find(p)] = find(by[n])
            by[n] = p
        name: dict[P, str] = {}
        for p, n, _ in reversed(self.terms):
            name[find(p)] = n
        if self.gnds:
            name[find(self.gnds[0])] = "GND"
        out, k = {}, 0
        for a in self.parts:
            for pin, p in a.pins.items():
                r = find(p)
                if r not in name:
                    k += 1
                    name[r] = f"N{k}"
                out[f"{a.name}.{pin}"] = name[r]
        return out

    def problems(self) -> list[str]:
        """检查悬空引脚、斜线、穿过元件的导线。"""
        out = []
        seg = self.segments()
        allp = self.points()
        for a in self.parts:
            for pin, p in a.pins.items():
                if pin in a.opt.get("nc", ()):
                    continue
                if sum(q == p for q in allp) < 2 and not any(self.on_seg(p, s) for s in seg):
                    out.append(f"{a.name}.{pin} 悬空")
            if len(a.pins) == 2 and a.box is None:
                p, q = a.pins.values()
                m = ((p[0] + q[0]) / 2, (p[1] + q[1]) / 2)
                if any(self.on_seg(m, s) for s in seg):
                    out.append(f"导线穿过 {a.name}")
        for (x1, y1), (x2, y2) in seg:
            if x1 != x2 and y1 != y2:
                out.append(f"斜线 {(x1, y1)}-{(x2, y2)}")
        names = [a.name for a in self.parts]
        out += [f"重名 {n}" for n in set(names) if names.count(n) > 1]
        return out
