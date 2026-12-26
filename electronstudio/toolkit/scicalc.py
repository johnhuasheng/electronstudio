"""科学计算器：表达式先由 Python 语法树白名单校验，再转成 SymPy 求值，不执行任意代码。"""
from __future__ import annotations

import ast
import re

HELP = ("运算：+ − × ÷ ^ ! 括号；工程词头 4.7k、100n、2M\n函数：sin cos tan asin acos atan sinh cosh tanh sqrt cbrt ln lg log(x, 底) exp abs floor ceil gcd lcm\n"
        "并联：par(a, b, …)　分贝：db(x) = 20lg x\n常数：pi e i ans　变量：a = 3.3*2\n符号：diff(x^2*sin(x), x)　integrate(x^2, x, 0, 3)　solve(x^2 = 2, x)　simplify(…)")
_PRE = {"p": -12, "n": -9, "u": -6, "µ": -6, "m": -3, "k": 3, "K": 3, "M": 6, "G": 9}


def _sp():
    import sympy
    return sympy


class SciCalc:
    def __init__(self) -> None:
        self.degrees = False
        self.vars: dict = {}
        self.ans = 0

    def _prep(self, s: str) -> str:
        s = s.replace("×", "*").replace("÷", "/").replace("−", "-").replace("，", ",").replace("（", "(").replace("）", ")").replace("π", "pi").replace("^", "**")
        s = re.sub(r"(?<![\w.])(\d+\.?\d*|\.\d+)([pnuµmkKMG])(?![\w(])", lambda m: f"({m.group(1)}*10**({_PRE[m.group(2)]}))", s)
        while (m := re.search(r"(\w+|\([^()]*\))!(?!=)", s)):
            s = s[:m.start()] + f"factorial({m.group(1)})" + s[m.end():]
        return s

    def _go(self, n):
        S = _sp()
        if isinstance(n, ast.Constant):
            if isinstance(n.value, bool) or not isinstance(n.value, (int, float)):
                raise ValueError("不支持的常量")
            return S.Integer(n.value) if isinstance(n.value, int) else S.Rational(ast.unparse(n)) if "e" not in ast.unparse(n) else S.Float(n.value, 17)
        if isinstance(n, ast.Name):
            k = {"pi": S.pi, "e": S.E, "i": S.I, "j": S.I, "ans": S.sympify(self.ans), "inf": S.oo}
            return self.vars.get(n.id, k.get(n.id, S.Symbol(n.id)))
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.USub, ast.UAdd)):
            v = self._go(n.operand)
            return -v if isinstance(n.op, ast.USub) else v
        if isinstance(n, ast.BinOp):
            a, b = self._go(n.left), self._go(n.right)
            o = type(n.op)
            if o is ast.Pow:
                if b.is_number and a.is_number and abs(S.N(b)) > 10000:
                    raise ValueError("指数过大")
                return a ** b
            if o in (ast.Div, ast.Mod) and b == 0:
                raise ValueError("除数为 0")
            f = {ast.Add: lambda: a + b, ast.Sub: lambda: a - b, ast.Mult: lambda: a * b, ast.Div: lambda: a / b, ast.Mod: lambda: a % b}.get(o)
            if f:
                return f()
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and not n.keywords:
            return self._call(n.func.id, n.args)
        raise ValueError("表达式中有不支持的内容")

    def _call(self, f: str, args):
        S = _sp()
        a = [self._go(x) for x in args]
        d = S.pi / 180 if self.degrees else 1
        t = {"sin": S.sin, "cos": S.cos, "tan": S.tan}
        inv = {"asin": S.asin, "acos": S.acos, "atan": S.atan}
        one = {"sinh": S.sinh, "cosh": S.cosh, "tanh": S.tanh, "sqrt": S.sqrt, "cbrt": S.cbrt, "ln": S.log, "exp": S.exp, "abs": S.Abs, "floor": S.floor, "ceil": S.ceiling,
               "lg": lambda x: S.log(x, 10), "db": lambda x: 20 * S.log(x, 10), "re": S.re, "im": S.im, "arg": lambda x: S.arg(x) / d, "simplify": S.simplify}
        try:
            if f in t and len(a) == 1:
                return t[f](a[0] * d)
            if f in inv and len(a) == 1:
                return inv[f](a[0]) / d
            if f in one and len(a) == 1:
                return one[f](a[0])
            if f == "factorial" and len(a) == 1:
                if a[0].is_number and a[0] > 5000:
                    raise ValueError("阶乘过大")
                return S.factorial(a[0])
            if f == "log":
                return S.log(*a)
            if f == "par" and a:
                return 1 / sum(1 / x for x in a)
            if f in ("gcd", "lcm") and len(a) == 2:
                return getattr(S, f)(*a)
            if f == "diff":
                return S.diff(*a)
            if f == "integrate":
                return S.integrate(a[0], (a[1], *a[2:]) if len(a) == 4 else a[1])
        except ZeroDivisionError:
            raise ValueError("除数为 0") from None
        except TypeError:
            pass
        raise ValueError(f"函数 {f} 不存在或参数个数不对")

    def eval(self, s: str):
        """→ (SymPy 结果, 可读文本)。"""
        S = _sp()
        s = s.strip()
        if not s:
            raise ValueError("表达式为空")
        if len(s) > 500:
            raise ValueError("表达式过长")
        try:
            if m := re.fullmatch(r"solve\((.*?)(?:,\s*([A-Za-z]\w*))?\s*\)", s):
                L, _, R = m.group(1).partition("=")
                e = self._parse(L) - (self._parse(R) if R else 0)
                x = S.Symbol(m.group(2)) if m.group(2) else (sorted(e.free_symbols, key=str) or [None])[0]
                if x is None:
                    raise ValueError("方程中没有未知数")
                r = S.solve(e, x)
                if not r:
                    return [], "无解"
                self.ans = r[0]
                return r, "；".join(f"{x} = {self.fmt(v)}" for v in r)
            if m := re.fullmatch(r"([A-Za-z]\w*)\s*=\s*([^=].*)", s):
                if m.group(1) in ("pi", "e", "i", "ans"):
                    raise ValueError("不能覆盖内置常数")
                v = self._parse(m.group(2))
                self.vars[m.group(1)] = v
                self.ans = v
                return v, f"{m.group(1)} = {self.fmt(v)}"
            v = self._parse(s)
        except (SyntaxError, RecursionError):
            raise ValueError("表达式格式不正确") from None
        except (NotImplementedError, TypeError) as e:
            raise ValueError(f"无法求解：{e}") from None
        self.ans = v
        return v, self.fmt(v)

    def _parse(self, s: str):
        return self._go(ast.parse(self._prep(s.strip()), mode="eval").body)

    def fmt(self, v) -> str:
        S = _sp()
        if v in (S.zoo, S.nan):
            raise ValueError("结果无定义")
        if v.is_Integer and len(str(v)) <= 40:
            return str(v)
        if v.is_number:
            z = complex(S.N(v, 17))
            if abs(z.imag) > 1e-15 * abs(z):
                return f"{z.real:.12g} {'+' if z.imag >= 0 else '−'} {abs(z.imag):.12g}i"
            t = f"{z.real:.12g}"
            ex = str(v).replace("**", "^").replace("log", "ln")
            return t if len(ex) > 24 or v.has(S.Float) or v.is_Rational and str(v.q).strip("0") in ("1", "2", "5") else f"{ex} ≈ {t}"
        return str(v).replace("**", "^").replace("log(", "ln(")
