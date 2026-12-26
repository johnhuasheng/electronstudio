"""计算器引擎。

每个计算器只写一次表达式（如 "U/R"），公式排版、数值代入、计算结果都由同一棵语法树生成，
保证界面上显示的公式就是实际参与计算的公式。
"""
from __future__ import annotations

import ast
import math
import re
from dataclasses import dataclass, field
from typing import Any, Callable

from ..core.units import fmt, parse


def _par(*r):
    return 1 / sum(1 / x for x in r)


FN: dict[str, Any] = {
    "sqrt": math.sqrt, "ln": math.log, "lg": math.log10, "log2": math.log2, "exp": math.exp, "abs": abs, "sin": math.sin, "cos": math.cos,
    "tan": math.tan, "atan": math.atan, "pi": math.pi, "cosd": lambda a: math.cos(math.radians(a)), "deg": math.degrees,
    "floor": math.floor, "ceil": math.ceil, "round": round, "min": min, "max": max,
}


def num_tex(v: float, digits: int = 5) -> str:
    """数值 → LaTeX；过大或过小时用科学计数法。"""
    if isinstance(v, int) and abs(v) < 10 ** 7:
        return str(v)
    if v == 0:
        return "0"
    a = abs(v)
    if 1e-3 <= a < 1e6:
        s = f"{v:.{digits}g}"
        if "e" in s:
            s = f"{v:.0f}"
        return s
    m, e = f"{v:.{digits - 1}e}".split("e")
    m = m.rstrip("0").rstrip(".")
    return rf"{m}\times10^{{{int(e)}}}"


def auto_sym(k: str) -> str:
    """R1 → R_{1}，Vin → V_{in}。"""
    m = re.fullmatch(r"([A-Za-z])(\w*)", k)
    return f"{m.group(1)}_{{{m.group(2)}}}" if m and m.group(2) else k


class _Tex(ast.NodeVisitor):
    def __init__(self, sym: dict[str, str], val: dict | None):
        self.sym, self.val = sym, val

    def go(self, n) -> tuple[str, float]:
        """→ (LaTeX, 优先级)。1 加减，2 乘，2.5 负号/分式，3 幂，4 原子。"""
        if isinstance(n, ast.Constant):
            s = num_tex(n.value)
            return s, 2 if "times" in s else 4
        if isinstance(n, ast.Name):
            if n.id == "pi":
                return r"\pi", 4
            if self.val is None:
                return self.sym.get(n.id, auto_sym(n.id)), 4
            v = self.val[n.id]
            s = num_tex(v)
            return s, 1.5 if v < 0 else 2 if "times" in s else 4
        if isinstance(n, ast.UnaryOp):
            s, p = self.go(n.operand)
            return "-" + (s if p >= 2 else self.par(s)), 1.5
        if isinstance(n, ast.BinOp):
            a, pa = self.go(n.left)
            b, pb = self.go(n.right)
            if isinstance(n.op, ast.Div):
                return rf"\dfrac{{{a}}}{{{b}}}", 2.5
            if isinstance(n.op, ast.Pow):
                return rf"{a if pa >= 4 else self.par(a)}^{{{b}}}", 3
            if isinstance(n.op, ast.Mult):
                a, b = (a if pa >= 2 else self.par(a)), (b if pb >= 2 else self.par(b))
                numeric = b[0].isdigit() or a[-1].isdigit() and b[0].isdigit()
                return a + (r"\times " if self.val is not None or numeric else r"\,") + b, 2
            if isinstance(n.op, (ast.Add, ast.Sub)):
                sub = isinstance(n.op, ast.Sub)
                if pb == 1.5 or (sub and pb < 2):
                    b = self.par(b)
                return f"{a}{'-' if sub else '+'}{b}", 1
        if isinstance(n, ast.Call):
            f = n.func.id
            xs = [self.go(a)[0] for a in n.args]
            x = ",".join(xs)
            if f == "sqrt":
                return rf"\sqrt{{{x}}}", 4
            if f == "exp":
                return rf"e^{{{x}}}", 3
            if f == "abs":
                return rf"\left|{x}\right|", 4
            if f == "floor":
                return rf"\left\lfloor {x}\right\rfloor", 4
            if f == "ceil":
                return rf"\left\lceil {x}\right\rceil", 4
            if f == "deg":
                return rf"{x}\times\frac{{180^{{\circ}}}}{{\pi}}", 2
            if f == "cosd":
                return rf"\cos\left({x}{'^{\\circ}' if self.val is not None else ''}\right)", 4
            nm = {"atan": r"\arctan", "log2": r"\log_{2}", "round": r"\mathrm{round}", "min": r"\min", "max": r"\max"}.get(f, "\\" + f)
            return rf"{nm}\left({x}\right)", 4
        raise ValueError(f"表达式不支持：{ast.dump(n)}")

    @staticmethod
    def par(s: str) -> str:
        return rf"\left({s}\right)"


@dataclass
class Step:
    key: str
    label: str
    sym: str
    formula: str                 # 左右两边的 LaTeX
    subst: str                   # 代入数值后的 LaTeX
    value: float
    unit: str
    main: bool = True
    digits: int = 5

    @property
    def text(self) -> str:
        return fmt(self.value, self.unit, self.digits)


@dataclass
class Input:
    key: str
    label: str
    default: Any
    unit: str = ""
    lo: float = 0.0
    hi: float = 1e15
    sym: str = ""
    kind: str = "num"            # num 数值 / int 整数 / choice 选项 / list 数值列表 / text 文本
    items: list = field(default_factory=list)
    when: Callable[[dict], bool] | None = None
    positive: bool = True        # 数值必须大于 0


@dataclass
class Curve:
    xlabel: str
    ylabel: str
    xunit: str = ""
    yunit: str = ""
    series: list[tuple[str, Any, Any]] = field(default_factory=list)
    logx: bool = False
    logy: bool = False
    marks: list[tuple[float, float, str]] = field(default_factory=list)
    title: str = ""


class Ctx:
    """一次计算的上下文：p 为输入（SI），step() 逐步计算并记录过程。"""

    def __init__(self, p: dict, sym: dict[str, str]):
        self.p = p
        self.env: dict[str, float] = {k: v for k, v in p.items() if isinstance(v, (int, float))}
        self.sym = dict(sym)
        self.steps: list[Step] = []
        self.texts: list[tuple[str, str]] = []       # 非公式类结果（标签, 内容）
        self.warns: list[str] = []
        self.curves: list[Curve] = []

    def __getitem__(self, k):
        return self.env[k] if k in self.env else self.p[k]

    def const(self, k: str, v: float, sym: str = "") -> None:
        self.env[k] = v
        if sym:
            self.sym[k] = sym

    def step(self, key: str, expr: str, unit: str = "", label: str = "", sym: str = "", main: bool = True, digits: int = 5) -> float:
        self.sym[key] = sym or self.sym.get(key) or auto_sym(key)
        t = ast.parse(expr, mode="eval")
        v = eval(compile(t, "<calc>", "eval"), {"__builtins__": {}}, {**FN, **self.env})
        if isinstance(v, float) and not math.isfinite(v):
            raise ValueError("结果超出可计算范围")
        f = _Tex(self.sym, None).go(t.body)[0]
        s = _Tex(self.sym, self.env).go(t.body)[0]
        self.env[key] = v
        self.steps.append(Step(key, label, self.sym[key], f"{self.sym[key]}={f}", s, v, unit, main, digits))
        return v

    def text(self, label: str, s: str) -> None:
        self.texts.append((label, s))

    def warn(self, s: str) -> None:
        self.warns.append(s)

    def curve(self, *a, **k) -> Curve:
        c = Curve(*a, **k)
        self.curves.append(c)
        return c


@dataclass
class Calc:
    id: str
    name: str
    cat: str
    inputs: list[Input]
    run: Callable[[Ctx], None]
    draw: Callable                       # draw(sch, p, ctx或None)
    notes: list[str]
    keywords: str = ""

    def defaults(self) -> dict:
        return {i.key: i.default for i in self.inputs}

    def visible(self, p: dict) -> list[Input]:
        return [i for i in self.inputs if i.when is None or i.when(p)]

    def solve(self, p: dict | None = None) -> Ctx:
        """校验输入并计算；输入不合理时抛 ValueError。"""
        q = {**self.defaults(), **(p or {})}
        for i in self.visible(q):
            v = q[i.key]
            if i.kind in ("num", "int"):
                if i.kind == "int":
                    q[i.key] = v = int(round(v))
                if not math.isfinite(v):
                    raise ValueError(f"{i.label}无效")
                if i.positive and i.lo >= 0 and v <= 0:
                    raise ValueError(f"{i.label}必须大于 0")
                if not i.lo <= v <= i.hi:
                    raise ValueError(f"{i.label}应在 {fmt(i.lo, i.unit)} 至 {fmt(i.hi, i.unit)} 之间")
            elif i.kind == "list":
                q[i.key] = parse_list(v, i.unit) if isinstance(v, str) else list(v)
        c = Ctx(q, {i.key: i.sym or auto_sym(i.key) for i in self.inputs})
        try:
            self.run(c)
        except (ZeroDivisionError, OverflowError):
            raise ValueError("当前参数组合无法计算（出现除以零或溢出）") from None
        return c


def parse_list(s: str, unit: str) -> list[float]:
    r = [parse(x, unit) for x in re.split(r"[,，;；\s]+(?=[\d.+-])", s.strip()) if x]
    if not 1 <= len(r) <= 8:
        raise ValueError("请输入 1 至 8 个数值，用逗号分隔")
    if any(x <= 0 for x in r):
        raise ValueError("各数值必须大于 0")
    return r


# ---- 标准系列 ----
E24 = [1.0, 1.1, 1.2, 1.3, 1.5, 1.6, 1.8, 2.0, 2.2, 2.4, 2.7, 3.0, 3.3, 3.6, 3.9, 4.3, 4.7, 5.1, 5.6, 6.2, 6.8, 7.5, 8.2, 9.1]
E12 = [1.0, 1.2, 1.5, 1.8, 2.2, 2.7, 3.3, 3.9, 4.7, 5.6, 6.8, 8.2]
E96 = [round(10 ** (i / 96), 2) for i in range(96)]


def nearest(v: float, series: list[float], mode: str = "near") -> float:
    """标准系列中最接近（near）、不小于（up）或不大于（down）v 的值。"""
    e = math.floor(math.log10(v))
    c = [m * 10.0 ** k for k in (e - 1, e, e + 1) for m in series]
    if mode == "up":
        r = min(x for x in c if x >= v * (1 - 1e-9))
    elif mode == "down":
        r = max(x for x in c if x <= v * (1 + 1e-9))
    else:
        r = min(c, key=lambda x: abs(math.log(x / v)))
    return float(f"{r:.4g}")
