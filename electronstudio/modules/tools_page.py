"""辅助工具箱。"""
from __future__ import annotations

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtGui import QColor, QGuiApplication
from PySide6.QtWidgets import (QColorDialog, QFrame, QGridLayout, QLineEdit, QListWidget, QListWidgetItem, QPlainTextEdit, QPushButton, QScrollArea, QStackedWidget, QVBoxLayout, QWidget)

from ..io.parsers import hex_to_bytes
from ..toolkit import numeric as N
from ..toolkit.parts import TABLES
from ..toolkit.scicalc import HELP, SciCalc
from ..ui import theme
from ..ui.icons import icon
from ..ui.widgets import ModulePage, button, check, combo, group, label, put, row, spin, table


def edit(text: str = "", hint: str = "", slot=None) -> QLineEdit:
    e = QLineEdit(text)
    e.setPlaceholderText(hint)
    e.setFont(theme.mono(10.5))
    if slot:
        e.textEdited.connect(slot)
    return e


class Tool(QScrollArea):
    """单个工具的容器：限制最大宽度，内容靠左上。"""

    def __init__(self, maxw: int = 900):
        super().__init__()
        self.setWidgetResizable(True)
        w = QWidget()
        o = QVBoxLayout(w)
        o.setContentsMargins(20, 16, 20, 16)
        b = QWidget()
        b.setMaximumWidth(maxw)
        self.l = QVBoxLayout(b)
        self.l.setContentsMargins(0, 0, 0, 0)
        self.l.setSpacing(10)
        o.addWidget(b)
        o.addStretch(1)
        self.setWidget(w)
        self.err = label("", "err", True)

    def add(self, *ws) -> None:
        for w in ws:
            self.l.addWidget(w)

    def guard(self, fn) -> None:
        try:
            fn()
            self.err.setText("")
        except (ValueError, OverflowError) as e:
            self.err.setText(str(e))


class BaseTool(Tool):
    def __init__(self):
        super().__init__()
        self.v = 0
        self.e = {b: edit(slot=lambda s, b=b: self.guard(lambda: self._typed(s, b))) for b in (2, 8, 10, 16)}
        self.s_b = spin(2, 36, 32, self._show)
        self.e_any = edit(slot=lambda s: self.guard(lambda: self._typed(s, self.s_b.value())))
        self.c_w = combo([("8 位", 8), ("16 位", 16), ("32 位", 32), ("64 位", 64)], self._show, 32)
        self.add(group("进制转换", ("二进制", self.e[2]), ("八进制", self.e[8]), ("十进制", self.e[10]), ("十六进制", self.e[16]), (row("自定义", self.s_b), self.e_any)), self.err)
        self.bits = QWidget()
        self.bits.setObjectName("row")
        self.bg = QGridLayout(self.bits)
        self.bg.setSpacing(2)
        self.l_w = label("", None, True, True)
        self.add(group("位视图（点击翻转）", row("位宽", self.c_w, None), self.bits, self.l_w))
        self.btn: list[QPushButton] = []
        self._show()

    def _typed(self, s: str, b: int) -> None:
        self.v = N.parse_int(s, b) if s.strip() else 0
        if abs(self.v) >= 1 << 256:
            raise ValueError("数值过大")
        self._show(skip=self.sender())

    def _show(self, skip=None) -> None:
        for b, e in [*self.e.items(), (self.s_b.value(), self.e_any)]:
            if e is not skip:
                e.setText(N.to_base(self.v, b, 4 if b in (2, 16) else 0))
        w = self.c_w.currentData()
        if len(self.btn) != w:
            while self.bg.count():
                self.bg.takeAt(0).widget().deleteLater()
            self.btn = []
            for i in range(w):
                p = QPushButton("0")
                p.setCheckable(True)
                p.setFixedSize(24, 26)
                p.setStyleSheet("padding:0")
                p.setToolTip(f"第 {i} 位")
                p.clicked.connect(lambda _, i=i: self._flip(i))
                k = w - 1 - i
                r, c = k // 16, k % 16
                self.bg.addWidget(p, 2 * r + 1, c + c // 4)
                if i % 4 == 0 or i % 4 == 3:
                    self.bg.addWidget(label(str(i), "muted"), 2 * r, c + c // 4, Qt.AlignmentFlag.AlignCenter)
                self.btn.append(p)
            for c in (4, 9, 14):
                self.bg.setColumnMinimumWidth(c, 10)
            self.bg.setColumnStretch(20, 1)
        u, s = N.wrap(self.v, w)
        for i, p in enumerate(self.btn):
            on = bool(u >> i & 1)
            p.setChecked(on)
            p.setText("1" if on else "0")
        note = "" if self.v in (u, s) else "　（已按位宽截断）"
        self.l_w.setText(f"无符号 {u}　补码有符号 {s}　十六进制 0x{u:0{w // 4}X}{note}")

    def _flip(self, i: int) -> None:
        self.v = N.wrap(self.v, self.c_w.currentData())[0] ^ (1 << i)
        self._show()


class FloatTool(Tool):
    def __init__(self):
        super().__init__()
        self.c = combo(list(N.FLOATS), lambda: self._val(self.e_v.text()), "单精度 32 位")
        self.e_v, self.e_h = edit("3.14", "十进制数，例如 -0.1、inf、nan", self._val), edit("", "十六进制", self._hex)
        self.l_b = label("", None, False, True)
        self.l_b.setFont(theme.mono(12))
        self.t = table(["项目", "值"], 0)
        self.t.setMinimumHeight(330)
        self.add(group("IEEE 754 浮点数", ("格式", self.c), ("数值", self.e_v), ("十六进制", self.e_h)), self.err, self.l_b, self.t)
        self._val("3.14")

    def _val(self, s: str) -> None:
        self.guard(lambda: self._show(N.float_info(float(s), self.c.currentText()), self.e_h))

    def _hex(self, s: str) -> None:
        self.guard(lambda: self._show(N.bits_info(N.parse_int(s, 16), self.c.currentText()), self.e_v))

    def _show(self, i: dict, target: QLineEdit) -> None:
        target.setText(i["hex"] if target is self.e_h else repr(i["value"]))
        p = theme.cur()
        self.l_b.setText(f"<span style='color:{p.err}'>{i['sign']}</span> <span style='color:{p.ok}'>{i['exp']:0{i['eb']}b}</span> <span style='color:{p.accent}'>{i['man']:0{i['mb']}b}</span>")
        rows = [("符号位", "负" if i["sign"] else "正"), ("指数（偏移后）", f"{i['exp']}，实际指数 {i['exp'] - i['bias'] if i['exp'] else 1 - i['bias']}"), ("尾数", f"0x{i['man']:X}"), ("类别", i["class"]),
                ("实际存储值", i["exact"]), ("大端字节", i["be"]), ("小端字节（STM32 内存顺序）", i["le"])]
        if i.get("err") is not None:
            rows.insert(5, ("舍入误差", f"{i['err']:.6g}"))
        self.t.setRowCount(len(rows))
        for r, (a, b) in enumerate(rows):
            put(self.t, r, 0, a)
            put(self.t, r, 1, b, tip=b)


class TextTool(Tool):
    def __init__(self):
        super().__init__()
        self.c = combo([("UTF-8", "utf-8"), ("GBK", "gb18030"), ("UTF-16 LE", "utf-16-le"), ("ASCII", "ascii")], self._t2h)
        self.e_t, self.e_h = QPlainTextEdit("Hello 电子"), QPlainTextEdit()
        for e in (self.e_t, self.e_h):
            e.setFont(theme.mono(10.5))
            e.setFixedHeight(80)
        self.e_t.textChanged.connect(self._t2h)
        self.e_h.textChanged.connect(self._h2t)
        self.add(group("文本与十六进制", ("编码", self.c), ("文本", self.e_t), ("HEX", self.e_h)), self.err)
        t = table([h for _ in range(4) for h in ("十进制", "HEX", "字符")], 32)
        t.setFont(theme.mono(9))
        t.setMinimumHeight(500)
        nm = "NUL SOH STX ETX EOT ENQ ACK BEL BS HT(\\t) LF(\\n) VT FF CR(\\r) SO SI DLE DC1 DC2 DC3 DC4 NAK SYN ETB CAN EM SUB ESC FS GS RS US 空格".split()
        for i in range(128):
            for k, v in enumerate((i, f"{i:02X}", nm[i] if i < 33 else "DEL" if i == 127 else chr(i))):
                put(t, i % 32, i // 32 * 3 + k, v, color=theme.cur().accent if k == 2 else None)
        self.add(label("ASCII 码表", "h2"), t)
        self._t2h()

    def _t2h(self) -> None:
        def f():
            try:
                b = self.e_t.toPlainText().encode(self.c.currentData())
            except UnicodeEncodeError:
                raise ValueError("文本中有该编码无法表示的字符") from None
            with QSignalBlocker(self.e_h):
                self.e_h.setPlainText(b.hex(" ").upper())
        self.guard(f)

    def _h2t(self) -> None:
        def f():
            try:
                s = hex_to_bytes(self.e_h.toPlainText()).decode(self.c.currentData())
            except UnicodeDecodeError:
                raise ValueError("这些字节不是有效的该编码文本") from None
            with QSignalBlocker(self.e_t):
                self.e_t.setPlainText(s)
        self.guard(f)


class EndianTool(Tool):
    ORD = [("ABCD（大端）", "ABCD"), ("DCBA（小端）", "DCBA"), ("BADC（字内交换）", "BADC"), ("CDAB（字间交换）", "CDAB")]

    def __init__(self):
        super().__init__()
        self.e = edit("C3 F5 48 40", "1、2、4 或 8 个字节，例如 C3 F5 48 40", lambda _: self.guard(self._go))
        self.t = table(["字节序", "重排后", "无符号整数", "有符号整数", "浮点数"])
        self.t.setFont(theme.mono(9.5))
        self.t.setMinimumHeight(170)
        self.add(group("字节序转换", ("字节", self.e)), self.err, self.t, label("Modbus 仪表的 32 位数据常见 ABCD 与 CDAB；STM32 内存与结构体直接发送时为 DCBA。", "muted", True))
        self._go()

    def _go(self) -> None:
        b = hex_to_bytes(self.e.text())
        if len(b) not in (1, 2, 4, 8):
            self.t.setRowCount(0)
            raise ValueError("请输入 1、2、4 或 8 个字节")
        od = self.ORD if len(b) >= 4 else self.ORD[:2]
        self.t.setRowCount(len(od))
        for r, (n, o) in enumerate(od):
            x = N.reorder(b, o)
            v = [s for _, s in N.interpret(x)] + [""]
            for c, s in enumerate((n, x.hex(" ").upper(), *v[:3])):
                put(self.t, r, c, s)


class CrcTool(Tool):
    def __init__(self):
        super().__init__()
        self.k_hex = check("输入为 HEX", lambda _: self.guard(self._go), True)
        self.e = QPlainTextEdit("01 03 00 00 00 0A")
        self.e.setFont(theme.mono(10.5))
        self.e.setFixedHeight(80)
        self.e.textChanged.connect(lambda: self.guard(self._go))
        self.c = combo([*N.CRCS, "自定义"], self._pick, "CRC-16/MODBUS")
        self.e_w = combo([8, 16, 32], lambda: self.guard(self._go), 16)
        self.e_p, self.e_i, self.e_x = (edit(slot=lambda _: self.guard(self._go)) for _ in range(3))
        self.k_ri, self.k_ro = check("输入反转", lambda _: self.guard(self._go)), check("输出反转", lambda _: self.guard(self._go))
        self.g = group("参数", ("位宽", self.e_w), ("多项式", self.e_p), ("初值", self.e_i), ("结果异或", self.e_x), row(self.k_ri, self.k_ro, None))
        self.r = label("", "title", select=True)
        self.l_o = label("", None, True, True)
        self.t = table(["其他校验", "结果"], 0)
        self.t.setMinimumHeight(140)
        self.code = QPlainTextEdit()
        self.code.setReadOnly(True)
        self.code.setFont(theme.mono(9.5))
        self.code.setMinimumHeight(260)
        self.add(group("数据", self.e, self.k_hex), group("算法", self.c), self.g, self.err, self.r, self.l_o, self.t,
                 row(label("C 代码", "h2"), None, button("复制代码", lambda: QGuiApplication.clipboard().setText(self.code.toPlainText()), "copy")), self.code)
        self._pick()

    def _pick(self) -> None:
        n = self.c.currentText()
        self.g.setEnabled(n == "自定义")
        if n in N.CRCS:
            w, p, i, ri, ro, x = N.CRCS[n]
            for q in (self.e_w, self.k_ri, self.k_ro):
                q.blockSignals(True)
            self.e_w.setCurrentText(str(w))
            for e, v in ((self.e_p, p), (self.e_i, i), (self.e_x, x)):
                e.setText(f"0x{v:0{w // 4}X}")
            self.k_ri.setChecked(ri)
            self.k_ro.setChecked(ro)
            for q in (self.e_w, self.k_ri, self.k_ro):
                q.blockSignals(False)
        self.guard(self._go)

    def _go(self) -> None:
        s = self.e.toPlainText()
        b = hex_to_bytes(s) if self.k_hex.isChecked() else s.encode()
        w = self.e_w.currentData()
        v = [N.parse_int(e.text(), 16) for e in (self.e_p, self.e_i, self.e_x)]
        if any(not 0 <= x < 1 << w for x in v):
            raise ValueError(f"参数超出 {w} 位")
        p = (w, v[0], v[1], self.k_ri.isChecked(), self.k_ro.isChecked(), v[2])
        c = N.crc(b, p)
        h = f"{c:0{w // 4}X}"
        self.r.setText(f"0x{h}")
        be = c.to_bytes(w // 8, "big")
        self.l_o.setText(f"{len(b)} 字节　高字节在前 {be.hex(' ').upper()}　低字节在前 {be[::-1].hex(' ').upper()}")
        x = 0
        for q in b:
            x ^= q
        rows = [("累加和（8 位）", f"0x{sum(b) & 255:02X}"), ("累加和取反加一（LRC）", f"0x{-sum(b) & 255:02X}"), ("异或（BCC）", f"0x{x:02X}"), ("累加和（16 位）", f"0x{sum(b) & 65535:04X}")]
        self.t.setRowCount(len(rows))
        for i, r in enumerate(rows):
            for k in (0, 1):
                put(self.t, i, k, r[k])
        try:
            self.code.setPlainText(N.crc_c_code(p))
        except ValueError as e:
            self.code.setPlainText(f"/* {e} */")


class UnitTool(Tool):
    def __init__(self):
        super().__init__()
        self.c = combo([*N.UNITS, *N.SPECIAL], self._kind)
        self.e = edit("1", "", lambda _: self.guard(self._go))
        self.u = combo([], lambda: self.guard(self._go))
        self.t = table(["单位", "数值"], 0)
        self.t.setFont(theme.mono(10))
        self.t.setMinimumHeight(420)
        self.add(group("单位换算", ("类别", self.c), ("数值", row(self.e, self.u, stretch=0))), self.err, self.t)
        self._kind()

    def _kind(self) -> None:
        with QSignalBlocker(self.u):
            self.u.clear()
            for x in N.unit_list(self.c.currentText()):
                self.u.addItem(x, x)
        self.guard(self._go)

    def _go(self) -> None:
        from ..core.units import parse
        k = self.c.currentText()
        v = parse(self.e.text())
        us = N.unit_list(k)
        self.t.setRowCount(len(us))
        for r, x in enumerate(us):
            put(self.t, r, 0, x)
            put(self.t, r, 1, f"{N.convert(k, v, self.u.currentData(), x) + 0.0:.10g}")


class CalcTool(Tool):
    def __init__(self):
        super().__init__()
        self.k = SciCalc()
        self.hist: list[str] = []
        self.hi = 0
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setFont(theme.mono(11))
        self.log.setMinimumHeight(260)
        self.e = edit("", "输入表达式后回车，例如 1/(2*pi*sqrt(100u*1n))")
        self.e.setFont(theme.mono(12))
        self.e.returnPressed.connect(self._go)
        self.e.installEventFilter(self)
        g = QGridLayout()
        g.setSpacing(4)
        keys = ["7", "8", "9", "/", "sqrt(", "sin(", "4", "5", "6", "*", "^", "cos(", "1", "2", "3", "-", "ln(", "tan(", "0", ".", "ans", "+", "lg(", "pi", "(", ")", "e", "i", "exp(", "="]
        for i, k in enumerate(keys):
            b = button(k if k == "(" else k.rstrip("("), (self._go if k == "=" else lambda k=k: (self.e.insert(k), self.e.setFocus())), None, "primary" if k == "=" else None)
            b.setMinimumHeight(32)
            g.addWidget(b, i // 6, i % 6)
        w = QWidget()
        w.setLayout(g)
        g.setContentsMargins(0, 0, 0, 0)
        self.add(self.log, self.e, self.err, row(combo([("弧度", False), ("角度", True)], lambda: setattr(self.k, "degrees", not self.k.degrees)), button("清空", self.log.clear, "clear"), None), w, label(HELP, "muted", True))

    def eventFilter(self, o, ev):
        if ev.type() == ev.Type.KeyPress and ev.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down) and self.hist:
            self.hi = max(0, min(len(self.hist) - 1, self.hi + (-1 if ev.key() == Qt.Key.Key_Up else 1)))
            self.e.setText(self.hist[self.hi])
            return True
        return super().eventFilter(o, ev)

    def _go(self) -> None:
        s = self.e.text().strip()
        if not s:
            return

        def f():
            r = self.k.eval(s)[1]
            self.log.appendPlainText(f"{s}\n    = {r}")
            self.hist.append(s)
            self.hi = len(self.hist)
            self.e.clear()
        self.guard(f)


class PartTool(Tool):
    def __init__(self):
        super().__init__(1300)
        self.c = combo([("全部类别", "")] + [(k, k) for k in TABLES], self._go)
        self.e = edit("", "搜索型号或参数，例如 3.3 V、SOT-23、肖特基", lambda _: self._go())
        self.host = QWidget()
        self.hl = QVBoxLayout(self.host)
        self.hl.setContentsMargins(0, 0, 0, 0)
        self.add(row(self.c, self.e, stretch=1), label("数值为典型值或额定值，仅供初步选型；不同厂家可能不同，设计时以数据手册为准。", "warn", True), self.host)
        self._go()

    def _go(self) -> None:
        while self.hl.count():
            self.hl.takeAt(0).widget().deleteLater()
        q, k = self.e.text().strip().lower(), self.c.currentData()
        for n, (h, rows) in TABLES.items():
            rs = [r for r in rows if not q or q in " ".join([n, *r]).lower()]
            if (k and n != k) or not rs:
                continue
            t = table(h, len(rs))
            for i, r in enumerate(rs):
                for j, s in enumerate(r):
                    put(t, i, j, s, color=theme.cur().accent if j == 0 else None, tip=s)
            t.setFixedHeight(26 * len(rs) + 34)
            t.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            self.hl.addWidget(label(n, "h2"))
            self.hl.addWidget(t)
        if not self.hl.count():
            self.hl.addWidget(label("没有匹配的元件", "muted"))


class ColorTool(Tool):
    def __init__(self):
        super().__init__()
        self.sw = QFrame()
        self.sw.setFixedHeight(70)
        self.s = [spin(0, 255, v, self._rgb) for v in (61, 139, 242)]
        self.e = edit("", "#RRGGBB、RGB565 或 “R, G, B”", self._typed)
        self.t = table(["格式", "值"], 0)
        self.t.setFont(theme.mono(10))
        self.t.setMinimumHeight(290)
        self.add(self.sw, group("RGB 颜色转换", ("输入", self.e), ("R / G / B", row(*self.s, None)), button("取色…", self._pick, "theme")), self.err, self.t)
        self._rgb()

    def _set(self, c) -> None:
        for s, v in zip(self.s, c):
            with QSignalBlocker(s):
                s.setValue(v)
        self._rgb()

    def _typed(self, s: str) -> None:
        self.guard(lambda: self._set(N.parse_color(s)))

    def _pick(self) -> None:
        c = QColorDialog.getColor(QColor(*[s.value() for s in self.s]), self, "选择颜色")
        if c.isValid():
            self._set((c.red(), c.green(), c.blue()))

    def _rgb(self) -> None:
        r = N.colors(*[s.value() for s in self.s])
        self.sw.setStyleSheet(f"background:{r['HEX']};border-radius:4px;")
        self.t.setRowCount(len(r))
        for i, (a, b) in enumerate(r.items()):
            put(self.t, i, 0, a)
            put(self.t, i, 1, b)


TOOLS = [("进制转换", "hash", BaseTool), ("IEEE 754 浮点数", "hash", FloatTool), ("ASCII 与编码", "hash", TextTool), ("字节序转换", "hash", EndianTool), ("CRC 校验", "check", CrcTool), ("单位换算", "calc", UnitTool),
         ("科学计算器", "calc", CalcTool), ("元件参数查询", "chip", PartTool), ("RGB 颜色转换", "theme", ColorTool)]
LINKS = [("STM32 定时器计算", "chip", ("calc", "timer")), ("PWM 频率与占空比", "chip", ("calc", "pwmt")), ("TCP / UDP 调试助手", "net", ("net", "")), ("Modbus RTU / TCP", "modbus", ("modbus", ""))]


class ToolsPage(ModulePage):
    def __init__(self) -> None:
        super().__init__()
        self.st = QStackedWidget()
        self.setCentralWidget(self.st)
        self.li = QListWidget()
        for n, ic, _ in TOOLS + LINKS:
            self.li.addItem(QListWidgetItem(icon(ic), n + ("　↗" if _ in [x[2] for x in LINKS] else "")))
        self.li.setMinimumWidth(180)
        self.made: dict[int, QWidget] = {}
        self.cur = 0
        self.li.currentRowChanged.connect(self.open)
        self.li.itemClicked.connect(lambda it: self.li.row(it) >= len(TOOLS) and self._link(self.li.row(it)))
        self.add_dock("工具", self.li, Qt.DockWidgetArea.LeftDockWidgetArea, "list")
        self.li.setCurrentRow(0)

    def open(self, i: int) -> None:
        if not 0 <= i < len(TOOLS):
            return
        if i not in self.made:
            self.made[i] = TOOLS[i][2]()
            self.st.addWidget(self.made[i])
        self.cur = i
        self.st.setCurrentWidget(self.made[i])

    def _link(self, i: int) -> None:
        mid, sub = LINKS[i - len(TOOLS)][2]
        p = self.main.open_page(mid)
        if sub:
            p.open(sub)
        self.li.setCurrentRow(self.cur)

    def on_theme(self) -> None:
        for i, (_, ic, _) in enumerate(TOOLS + LINKS):
            self.li.item(i).setIcon(icon(ic))

    def save_state(self) -> dict:
        return {"tool": self.cur}

    def load_state(self, d: dict) -> None:
        self.li.setCurrentRow(d.get("tool", 0))
