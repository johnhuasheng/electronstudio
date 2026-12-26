"""公式转换：LaTeX 子集 → 语法树 → Word 原生公式（OMML）或纯文本。

覆盖本软件生成的全部公式命令；遇到不认识的命令抛出 ValueError，由调用方改用图片。
"""
from __future__ import annotations

import re
from xml.sax.saxutils import escape

GREEK = dict(alpha="α", beta="β", gamma="γ", delta="δ", epsilon="ε", varepsilon="ε", zeta="ζ", eta="η", theta="θ", lambda_="λ", mu="μ", nu="ν", xi="ξ", pi="π", rho="ρ", sigma="σ", tau="τ", phi="φ", varphi="φ",
             chi="χ", psi="ψ", omega="ω", Gamma="Γ", Delta="Δ", Theta="Θ", Lambda="Λ", Sigma="Σ", Phi="Φ", Psi="Ψ", Omega="Ω")
GREEK["lambda"] = GREEK.pop("lambda_")
SYM = dict(times="×", cdot="·", pm="±", mp="∓", leq="≤", le="≤", geq="≥", ge="≥", neq="≠", approx="≈", equiv="≡", infty="∞", circ="°", partial="∂", to="→", rightarrow="→", Rightarrow="⇒", parallel="∥", div="÷",
           lfloor="⌊", rfloor="⌋", lceil="⌈", rceil="⌉", ldots="…", cdots="⋯", angle="∠", propto="∝", quad="\u2003", qquad="\u2003\u2003", sim="～", prime="′", vert="|", mid="|")
FUNC = {"sin", "cos", "tan", "arctan", "arcsin", "arccos", "ln", "log", "lg", "exp", "max", "min", "sinh", "cosh", "tanh"}
NARY = dict(sum="∑", int="∫", prod="∏")
ACC = dict(bar="\u0305", hat="\u0302", tilde="\u0303", dot="\u0307", vec="\u20d7", overline="\u0305")
TOK = re.compile(r"\\[A-Za-z]+|\\.|[{}^_]|\s+|[^\\{}^_\s]")


def tokens(s: str) -> list[str]:
    return TOK.findall(s)


class Parser:
    def __init__(self, s: str):
        self.t = [t for t in tokens(s) if not t.isspace()]
        self.i = 0

    def peek(self) -> str | None:
        return self.t[self.i] if self.i < len(self.t) else None

    def next(self) -> str:
        if self.i >= len(self.t):
            raise ValueError("公式不完整")
        self.i += 1
        return self.t[self.i - 1]

    def row(self, end: tuple[str, ...] = ()) -> tuple:
        out: list = []
        while (t := self.peek()) is not None and t not in end:
            if t in ("^", "_"):
                base = out.pop() if out else ("txt", "", False)
                sub = sup = None
                while self.peek() in ("^", "_"):
                    if self.next() == "^":
                        if sup is not None:
                            raise ValueError("重复的上标")
                        sup = self.atom()
                    else:
                        if sub is not None:
                            raise ValueError("重复的下标")
                        sub = self.atom()
                if base[0] == "nary":
                    base = ("nary", base[1], sub, sup)
                    out.append(base)
                else:
                    out.append(("script", base, sub, sup))
                continue
            out.append(self.atom())
        return ("row", out)

    def group(self) -> tuple:
        if self.peek() != "{":
            return self.atom()
        self.next()
        r = self.row(("}",))
        self.next()
        return r

    def atom(self) -> tuple:
        t = self.next()
        if t == "{":
            r = self.row(("}",))
            self.next()
            return r
        if t == "}":
            raise ValueError("多余的右花括号")
        if t[0] != "\\":
            return ("txt", t, not t.isalpha() or not t.isascii())
        c = t[1:]
        if c in ("frac", "dfrac", "tfrac"):
            return ("frac", self.group(), self.group())
        if c == "sqrt":
            return ("sqrt", self.group())
        if c in ACC:
            return ("acc", c, self.group())
        if c in ("mathrm", "text", "operatorname"):
            return ("rm", self.group())
        if c in NARY:
            return ("nary", c, None, None)
        if c == "left":
            a = self._delim()
            r = self.row(("\\right",))
            self.next()
            return ("delim", a, self._delim(), r)
        if c in GREEK:
            return ("txt", GREEK[c], False)
        if c in SYM:
            return ("txt", SYM[c], True)
        if c in FUNC:
            return ("func", c)
        if c in (",", ";", ":", "!", " "):
            return ("txt", "" if c == "!" else "\u2009", True)
        if c in "%{}_#&$|":
            return ("txt", "‖" if c == "|" else c, True)
        raise ValueError(f"不支持的公式命令 {t}")

    def _delim(self) -> str:
        t = self.next()
        return "" if t == "." else SYM.get(t[1:], t[1:]) if t[0] == "\\" else t


def parse(s: str) -> tuple:
    p = Parser(s)
    r = p.row()
    if p.peek() is not None:
        raise ValueError("公式括号不匹配")
    return r


# ---- OMML ----
def _run(s: str, rm: bool) -> str:
    if not s:
        return ""
    st = '<m:rPr><m:sty m:val="p"/></m:rPr>' if rm else ""
    return f'<m:r>{st}<w:rPr><w:rFonts w:ascii="Cambria Math" w:hAnsi="Cambria Math"/></w:rPr><m:t xml:space="preserve">{escape(s)}</m:t></m:r>'


def _o(n, rm=False) -> str:
    k = n[0]
    if k == "txt":
        return _run(n[1], rm or n[2])
    if k == "func":
        return _run(n[1], True)
    if k == "rm":
        return _o(n[1], True)
    if k == "row":
        out, items = "", n[1]
        i = 0
        while i < len(items):
            x = items[i]
            if x[0] == "nary":                             # 求和对象取到下一个加减号或结尾
                j = i + 1
                while j < len(items) and not (items[j][0] == "txt" and items[j][1] in "+-=)") and items[j][0] != "nary":
                    j += 1
                out += (f'<m:nary><m:naryPr><m:chr m:val="{NARY[x[1]]}"/><m:limLoc m:val="undOvr"/>' + ("" if x[2] else '<m:subHide m:val="1"/>') + ("" if x[3] else '<m:supHide m:val="1"/>')
                        + f"</m:naryPr><m:sub>{_o(x[2]) if x[2] else ''}</m:sub><m:sup>{_o(x[3]) if x[3] else ''}</m:sup><m:e>{''.join(_o(q, rm) for q in items[i + 1:j])}</m:e></m:nary>")
                i = j
                continue
            out += _o(x, rm)
            i += 1
        return out
    if k == "frac":
        return f"<m:f><m:num>{_o(n[1], rm)}</m:num><m:den>{_o(n[2], rm)}</m:den></m:f>"
    if k == "sqrt":
        return f'<m:rad><m:radPr><m:degHide m:val="1"/></m:radPr><m:deg/><m:e>{_o(n[1], rm)}</m:e></m:rad>'
    if k == "acc":
        if n[1] in ("bar", "overline"):
            return f'<m:bar><m:barPr><m:pos m:val="top"/></m:barPr><m:e>{_o(n[2], rm)}</m:e></m:bar>'
        return f'<m:acc><m:accPr><m:chr m:val="{ACC[n[1]]}"/></m:accPr><m:e>{_o(n[2], rm)}</m:e></m:acc>'
    if k == "delim":
        return f'<m:d><m:dPr><m:begChr m:val="{escape(n[1])}"/><m:endChr m:val="{escape(n[2])}"/></m:dPr><m:e>{_o(n[3], rm)}</m:e></m:d>'
    if k == "script":
        b, a, c = _o(n[1], rm), n[2], n[3]
        if c and not a and _t(c) == "°":                 # 度号本身已在上方，再作上标会过高过小
            return b + _run("°", True)
        if a and c:
            return f"<m:sSubSup><m:e>{b}</m:e><m:sub>{_o(a, True)}</m:sub><m:sup>{_o(c)}</m:sup></m:sSubSup>"
        return f"<m:sSub><m:e>{b}</m:e><m:sub>{_o(a, True)}</m:sub></m:sSub>" if a else f"<m:sSup><m:e>{b}</m:e><m:sup>{_o(c)}</m:sup></m:sSup>"
    if k == "nary":
        return _run(NARY[n[1]], True)
    raise ValueError(k)


NS = 'xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math" xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def omml(tex: str) -> str:
    return f'<m:oMathPara {NS}><m:oMathParaPr><m:jc m:val="center"/></m:oMathParaPr><m:oMath>{_o(parse(tex))}</m:oMath></m:oMathPara>'


# ---- 纯文本 ----
def _t(n) -> str:
    k = n[0]
    if k == "txt":
        return n[1]
    if k == "func":
        return n[1] + " "
    if k == "rm":
        return _t(n[1])
    if k == "row":
        return "".join(_t(x) for x in n[1])
    if k == "frac":
        w = lambda s: s if re.fullmatch(r"[\w.\u0300-\u0305]+", s) else f"({s})"            # noqa: E731
        return f"{w(_t(n[1]))}/{w(_t(n[2]))}"
    if k == "sqrt":
        return f"√({_t(n[1])})"
    if k == "acc":
        return _t(n[2]) + ACC[n[1]]
    if k == "delim":
        return n[1] + _t(n[3]) + n[2]
    if k == "script":
        w = lambda s: s if len(s) == 1 else f"({s})"                                      # noqa: E731
        return _t(n[1]) + (f"_{_t(n[2])}" if n[2] else "") + (("°" if _t(n[3]) == "°" else f"^{w(_t(n[3]))}") if n[3] else "")
    if k == "nary":
        return NARY[n[1]]
    return ""


def text(tex: str) -> str:
    return _t(parse(tex)).replace("\u2009", " ").strip()
