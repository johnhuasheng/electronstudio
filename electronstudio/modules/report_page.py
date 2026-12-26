"""实验报告：从各功能页插入数据、公式与曲线，编辑后导出 Word、PDF、Excel、CSV、PNG、SVG。"""
from __future__ import annotations

import base64
import os
import tempfile

from PySide6.QtCore import QSignalBlocker, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QImage, QPixmap
from PySide6.QtWidgets import (QFileDialog, QFrame, QGridLayout, QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu, QMessageBox, QPlainTextEdit, QScrollArea, QTableWidget,
                               QTableWidgetItem, QTabWidget, QTextBrowser, QVBoxLayout, QWidget)

from ..core import logbus
from ..core.settings import settings
from ..core.workers import run_async
from ..report import build, export, figures
from ..report import model as M
from ..ui import theme
from ..ui.mathview import MathView, tex_path
from ..ui.widgets import ModulePage, SimBadge, ask_open, ask_save, button, col, error, group, label, panel, row, tool

log = logbus.get("report")
FORMATS = [("Word 文档", "docx", "report"), ("PDF 文档", "pdf", "report"), ("Excel 工作簿", "xlsx", "grid"), ("CSV 数据", "csv", "export"), ("PNG 插图", "png", "camera"), ("SVG 插图", "svg", "camera")]
EXPORT = {"docx": export.to_docx, "pdf": export.to_pdf, "xlsx": export.to_xlsx, "csv": export.to_csv}


class AutoText(QPlainTextEdit):
    """高度随内容变化的文本框。"""

    def __init__(self, text: str, hint: str):
        super().__init__(text)
        self.setPlaceholderText(hint)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.textChanged.connect(self.fit)

    def fit(self) -> None:
        n = sum(max(1, self.document().findBlockByNumber(i).layout().lineCount()) for i in range(self.blockCount()))
        self.setFixedHeight(max(2, n) * self.fontMetrics().lineSpacing() + 18)

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        QTimer.singleShot(0, self, self.fit)


class ReportPage(ModulePage):
    def __init__(self) -> None:
        super().__init__()
        self.r = M.new()
        self.path, self.dirty = "", False
        self.sec = 0
        self.busy = False
        im = QMenu(self)
        im.aboutToShow.connect(lambda: self._insert_menu(im))
        bi = button("插入结果", None, "plus", "primary", "把其他页面的当前结果加入报告")
        bi.setMenu(im)
        fm = QMenu(self)
        for t, f in (("新建", self.new), ("打开…", self.open), ("保存", self.save), ("另存为…", lambda: self.save(True))):
            fm.addAction(t).triggered.connect(lambda _=0, f=f: f())
        bf = button("报告工程", None, "open")
        bf.setMenu(fm)
        xm = QMenu(self)
        for t, k, _ in FORMATS:
            xm.addAction(f"{t} (.{k})").triggered.connect(lambda _=0, k=k: self.export(k))
        self.bx = button("导出", None, "export")
        self.bx.setMenu(xm)
        self.badge = SimBadge()
        self.l_msg = label("", "muted")
        self.e_title = QLineEdit()
        self.e_title.setPlaceholderText("报告标题")
        self.e_title.textEdited.connect(lambda s: (self.r.__setitem__("title", s), self._touch()))
        self.body = QScrollArea()
        self.body.setWidgetResizable(True)
        self.view = QTextBrowser()
        self.view.setStyleSheet("QTextBrowser{background:#ffffff;color:#000000;border:none;}")
        self.tabs = QTabWidget()
        self.tabs.addTab(self.body, "编辑")
        self.tabs.addTab(self.view, "预览")
        self.tabs.currentChanged.connect(lambda i: i == 1 and self.preview())
        self.setCentralWidget(col(row(bf, bi, self.bx, button("打开 PDF 预览", self.open_pdf, "search"), self.l_msg, None, self.badge), self.e_title, self.tabs, margins=(6, 6, 6, 4), stretch=2))

        self.ls = QListWidget()
        self.ls.currentRowChanged.connect(self._pick)
        self.ls.itemDoubleClicked.connect(lambda *_: self.rename())
        d1 = self.add_dock("章节", col(self.ls, row(tool("plus", "增加章节", self.add_sec), tool("edit", "重命名章节", self.rename), tool("chev-up", "上移", lambda: self.move_sec(-1)), tool("chev-down", "下移", lambda: self.move_sec(1)), tool("trash", "删除章节", self.del_sec), None),
                                margins=(4, 4, 4, 4), stretch=0), Qt.DockWidgetArea.LeftDockWidgetArea, "sec")
        d1.setMinimumWidth(190)
        self.info: dict[str, QLineEdit] = {}
        for k in M.INFO:
            e = self.info[k] = QLineEdit()
            e.textEdited.connect(lambda s, k=k: (self.r["info"].__setitem__(k, s), self._touch()))
        d2 = self.add_dock("报告信息", panel(group("基本信息", *[(k, e) for k, e in self.info.items()]), label("空白项不会出现在报告中。\n\n“插入结果”只写入已有的数据和由其算出的数值。没有内容的章节导出时会显示“请填写”提示。", "muted", True), width=240), name="info")
        self.resizeDocks([d1, d2], [190, 250], Qt.Orientation.Horizontal)
        self._load(self.r)

    # ---- 工程 ----
    def _touch(self) -> None:
        self.dirty = True
        s = M.is_sim(self.r)
        self.badge.set(True if s else None, "含模拟数据")

    def _load(self, r: dict, path: str = "") -> None:
        self.r, self.path = r, path
        self.e_title.setText(r["title"])
        for k, e in self.info.items():
            e.setText(r["info"].get(k, ""))
        self.sec = 0
        self._secs()
        self._touch()
        self.dirty = False

    def _ok(self) -> bool:
        return not self.dirty or QMessageBox.question(self, "未保存", "当前报告有未保存的修改，确定放弃？") == QMessageBox.StandardButton.Yes

    def new(self) -> None:
        if self._ok():
            r = M.new()
            for k in ("课程", "班级", "姓名", "学号", "指导教师"):               # 沿用上次填写的个人信息（仅保存在本机）
                r["info"][k] = (settings().get("report_info") or {}).get(k, "")
            self._load(r)

    def open(self, f: str = "") -> None:
        if not f and not self._ok():
            return
        f = f or ask_open(self, "打开报告工程", "报告工程 (*.esrpt *.json)")
        if f:
            try:
                self._load(M.load(f), f)
            except (OSError, ValueError) as e:
                error(self, f"打开失败：{e}")

    def save(self, as_: bool = False, f: str = "") -> None:
        f = f or ("" if as_ else self.path) or ask_save(self, "保存报告工程", self._fname("esrpt"), "报告工程 (*.esrpt)")
        if f:
            try:
                M.save(f, self.r)
            except OSError as e:
                error(self, f"保存失败：{e}")
                return
            self.path, self.dirty = f, False
            self.l_msg.setText("已保存")

    def _fname(self, ext: str) -> str:
        import re
        return re.sub(r'[\\/*?:"<>|]', "_", self.r["title"].strip() or "实验报告") + "." + ext

    # ---- 章节 ----
    def _secs(self) -> None:
        with QSignalBlocker(self.ls):
            self.ls.clear()
            empty = M.missing(self.r)
            for i, s in enumerate(self.r["sections"]):
                it = QListWidgetItem(f"{export._no(i)}、{s['title']}" + ("  （空）" if s["title"] in empty else ""))
                self.ls.addItem(it)
            self.sec = max(0, min(self.sec, len(self.r["sections"]) - 1))
            self.ls.setCurrentRow(self.sec)
        self._edit()

    def _pick(self, i: int) -> None:
        if i >= 0:
            self.sec = i
            self.tabs.setCurrentIndex(0)
            self._secs()

    def add_sec(self) -> None:
        s, ok = QInputDialog.getText(self, "增加章节", "标题")
        if ok and s.strip():
            self.r["sections"].insert(self.sec + 1, dict(title=s.strip(), blocks=[M.p()]))
            self.sec += 1
            self._touch()
            self._secs()

    def rename(self) -> None:
        if self.r["sections"]:
            c = self.r["sections"][self.sec]
            s, ok = QInputDialog.getText(self, "重命名章节", "标题", text=c["title"])
            if ok and s.strip():
                c["title"] = s.strip()
                self._touch()
                self._secs()

    def move_sec(self, d: int) -> None:
        a, i = self.r["sections"], self.sec
        if 0 <= i + d < len(a):
            a[i], a[i + d] = a[i + d], a[i]
            self.sec += d
            self._touch()
            self._secs()

    def del_sec(self) -> None:
        a = self.r["sections"]
        if len(a) > 1 and (a[self.sec]["title"] in M.missing(self.r) or QMessageBox.question(self, "删除章节", f"“{a[self.sec]['title']}”中有内容，确定删除？") == QMessageBox.StandardButton.Yes):
            del a[self.sec]
            self._touch()
            self._secs()

    # ---- 编辑 ----
    def _edit(self) -> None:
        s = self.r["sections"][self.sec]
        w = QWidget()
        l = QVBoxLayout(w)
        l.setContentsMargins(14, 10, 14, 14)
        l.setSpacing(8)
        l.addWidget(label(s["title"], "title"))
        for i, b in enumerate(s["blocks"]):
            l.addWidget(self._block(s, i, b))
        l.addWidget(row(button("添加段落", lambda: self._add(M.p()), "plus"), button("添加公式", self._add_tex, "plus"), button("添加表格", self._add_table, "plus"), button("添加图片", self._add_img, "plus"), None))
        l.addStretch(1)
        self.body.setWidget(w)

    def _add(self, b: dict) -> None:
        self.r["sections"][self.sec]["blocks"].append(b)
        self._touch()
        self._edit()

    def _add_tex(self) -> None:
        s, ok = QInputDialog.getText(self, "添加公式", "LaTeX，例如 U = I R 或 \\frac{a}{b}")
        if ok and s.strip():
            try:
                tex_path(s.strip())
            except ValueError:
                error(self, "公式无法识别，请检查 LaTeX 语法")
                return
            self._add(M.f(s.strip()))

    def _add_table(self) -> None:
        n, ok = QInputDialog.getInt(self, "添加表格", "列数", 4, 1, 12)
        if ok:
            self._add(M.tbl("请填写表题", [f"列 {i + 1}" for i in range(n)], [[""] * n for _ in range(4)]))

    def _add_img(self, f: str = "") -> None:
        f = f or ask_open(self, "添加图片", "图片 (*.png *.jpg *.jpeg *.bmp)")
        if f:
            im = QImage(f)
            if im.isNull():
                error(self, "无法读取图片")
                return
            if im.width() > 2400:
                im = im.scaledToWidth(2400, Qt.TransformationMode.SmoothTransformation)
            self._add(M.pic(os.path.splitext(os.path.basename(f))[0], png=build.qimage(im)))

    def _op(self, s: dict, i: int, d: int) -> None:
        bs = s["blocks"]
        if d == 0:
            del bs[i]
        elif 0 <= i + d < len(bs):
            bs[i], bs[i + d] = bs[i + d], bs[i]
        self._touch()
        QTimer.singleShot(0, self._secs)

    def _set(self, b: dict, k: str, v) -> None:
        b[k] = v
        self._touch()

    def _block(self, s: dict, i: int, b: dict) -> QWidget:
        f = QFrame()
        f.setObjectName("card")
        g = QGridLayout(f)
        g.setContentsMargins(10, 8, 6, 8)
        g.addWidget(col(tool("chev-up", "上移", lambda: self._op(s, i, -1)), tool("chev-down", "下移", lambda: self._op(s, i, 1)), tool("trash", "删除", lambda: self._op(s, i, 0)), None, spacing=2), 0, 1, 4, 1)
        g.setColumnStretch(0, 1)
        if b["t"] == "p":
            e = AutoText(b["text"], M.HINT.get(s["title"], "请填写本节内容"))
            e.textChanged.connect(lambda: self._set(b, "text", e.toPlainText()))
            g.addWidget(e, 0, 0)
            return f
        if b["t"] == "f":
            n = QLineEdit(b.get("note", ""))
            n.setPlaceholderText("公式说明（可空）")
            n.textEdited.connect(lambda x: self._set(b, "note", x))
            v = MathView(b["tex"], 13)
            t = QLineEdit(b["tex"])
            t.setFont(theme.mono(9))

            def ch():
                try:
                    v.set_tex(t.text().strip())
                except ValueError:
                    self.l_msg.setText("公式无法识别，未更改")
                    return
                self._set(b, "tex", t.text().strip())
            t.editingFinished.connect(ch)
            for k, x in enumerate((n, v, t)):
                g.addWidget(x, k, 0)
            return f
        c = QLineEdit(b["caption"])
        c.textEdited.connect(lambda x: self._set(b, "caption", x))
        g.addWidget(row(label("表题" if b["t"] == "table" else "图题", "muted"), c, *([label("模拟数据", "warn")] if b.get("sim") else []), stretch=1), 0, 0)
        if b["t"] == "table":
            t = QTableWidget(len(b["rows"]), len(b["head"]))
            t.setHorizontalHeaderLabels(b["head"])
            t.verticalHeader().setDefaultSectionSize(26)
            for r, x in enumerate(b["rows"]):
                for k, v in enumerate(x[:len(b["head"])]):
                    t.setItem(r, k, QTableWidgetItem(v))
            t.resizeColumnsToContents()
            t.setFixedHeight(min(420, 26 * len(b["rows"]) + 44))

            def cell(it):
                q = b["rows"][it.row()]
                q += [""] * (it.column() + 1 - len(q))
                q[it.column()] = it.text()
                self._touch()
            t.itemChanged.connect(cell)

            def head(k):
                x, ok = QInputDialog.getText(self, "修改列标题", "标题", text=b["head"][k])
                if ok:
                    b["head"][k] = x
                    t.horizontalHeaderItem(k).setText(x)
                    self._touch()
            t.horizontalHeader().sectionDoubleClicked.connect(head)

            def add():
                b["rows"].append([""] * len(b["head"]))
                self._touch()
                QTimer.singleShot(0, self._edit)

            def rem():
                for r in sorted({q.row() for q in t.selectedIndexes()}, reverse=True):
                    del b["rows"][r]
                self._touch()
                QTimer.singleShot(0, self._edit)
            g.addWidget(t, 1, 0)
            g.addWidget(row(button("加一行", add), button("删除所选行", rem), label("双击列标题可改名", "muted"), None), 2, 0)
            return f
        im = QLabel("正在生成插图…")
        im.setStyleSheet("background:#ffffff;color:#555555;padding:4px;")
        im.setAlignment(Qt.AlignmentFlag.AlignCenter)

        def show(raw):
            p = QPixmap()
            p.loadFromData(raw)
            try:
                im.setPixmap(p.scaled(620, 420, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
            except RuntimeError:                                   # 页面已切换
                pass
        if b.get("png"):
            show(base64.b64decode(b["png"]))
        else:
            run_async(figures.draw, b["spec"], "png", 130, done=show)
        g.addWidget(im, 1, 0)
        return f

    # ---- 插入 ----
    def _insert_menu(self, m: QMenu) -> None:
        m.clear()
        for k, t in build.SOURCES.items():
            on = k in self.main.pages
            a = m.addAction(t if on else f"{t}（页面未打开）")
            a.setEnabled(on)
            a.triggered.connect(lambda _=0, k=k: self.insert(k))

    def insert(self, mid: str) -> bool:
        try:
            parts = build.from_page(mid, self.main.pages[mid])
        except ValueError as e:
            QMessageBox.information(self, "无法插入", str(e))
            return False
        if self.r["title"] in ("", "实验报告") and mid == "calib":
            self.r["title"] = "传感器静态标定实验报告"
            self.e_title.setText(self.r["title"])
        M.insert(self.r, parts)
        self._touch()
        self._secs()
        if self.tabs.currentIndex() == 1:
            self.preview()
        self.l_msg.setText(f"已插入“{build.SOURCES[mid]}”")
        return True

    # ---- 预览与导出 ----
    def preview(self) -> None:
        from html import escape
        d = self.view.document()
        d.clear()
        h = ["<body style='font-family:SimSun,\"Noto Serif CJK SC\",\"Noto Sans CJK SC\";font-size:11pt;color:#000'>", f"<h2 align='center'>{escape(self.r['title'])}</h2>"]
        inf = export._info(self.r)
        if inf:
            h.append("<p align='center'>" + "　　".join(f"{escape(k)}：{escape(v)}" for k, v in inf) + "</p>")
        if M.is_sim(self.r):
            h.append(f"<p align='center'><b>{M.SIM_NOTE}</b></p>")
        n = 0
        for i, (s, bs) in enumerate(M.number(self.r)):
            h.append(f"<h3>{export._no(i)}、{escape(s['title'])}</h3>")
            k0 = n
            for b, cap in bs:
                n += 1
                if b["t"] == "p":
                    t = [x for x in b["text"].splitlines() if x.strip()]
                    n -= not t
                    h += [f"<p style='text-indent:28px;margin:4px 0'>{escape(x)}</p>" for x in t]
                elif b["t"] == "f":
                    u = f"f{n}"
                    im = QImage.fromData(export.tex_png(b["tex"], 1.5))
                    d.addResource(d.ResourceType.ImageResource.value, QUrl(u), im)
                    h.append((f"<p style='text-indent:28px;margin:4px 0'>{escape(b['note'])}</p>" if b.get("note") else "") + f"<p align='center' style='margin:4px 0'><img src='{u}'></p>")
                elif b["t"] == "table":
                    q = "".join("<tr>" + "".join(f"<{e} align='center'>{escape(c)}</{e}>" for c in x) + "</tr>" for e, x in [("th", b["head"]), *(("td", x) for x in b["rows"])])
                    h.append(f"<p align='center' style='margin:6px 0 2px 0'>{escape(cap)}</p><table align='center' border='1' cellspacing='0' cellpadding='4' style='border-collapse:collapse;border-color:#000'>{q}</table>")
                else:
                    u = f"g{n}"
                    im = QImage.fromData(export.png(b, 110)).scaledToWidth(620, Qt.TransformationMode.SmoothTransformation)
                    d.addResource(d.ResourceType.ImageResource.value, QUrl(u), im)
                    h.append(f"<p align='center' style='margin:6px 0 0 0'><img src='{u}'></p><p align='center' style='margin:0 0 6px 0'>{escape(cap)}</p>")
            if n == k0:
                h.append(f"<p style='text-indent:28px;color:#888'>{export._hint(s)}</p>")
        d.setDocumentMargin(36)
        self.view.setHtml("".join(h))

    def export(self, kind: str, f: str = "", wait: bool = False) -> None:
        if self.busy:
            return
        settings().set("report_info", {k: v for k, v in self.r["info"].items() if k in ("课程", "班级", "姓名", "学号", "指导教师")})
        if kind in ("png", "svg"):
            f = f or QFileDialog.getExistingDirectory(self, "选择保存插图的文件夹")
        else:
            t = next(t for t, k, _ in FORMATS if k == kind)
            f = f or ask_save(self, f"导出{t}", self._fname(kind), f"{t} (*.{kind})")
        if not f:
            return
        import copy
        r = copy.deepcopy(self.r)
        fn = (lambda: export.to_figures(r, f, kind)) if kind in ("png", "svg") else (lambda: EXPORT[kind](r, f))

        def done(_=None):
            self.busy = False
            self.bx.setEnabled(True)
            e = M.missing(r)
            self.l_msg.setText("已导出" + (f"。以下章节尚未填写：{'、'.join(e)}" if e and kind in ("docx", "pdf", "xlsx") else ""))
            log.info("报告已导出：%s", f)

        def fail(m):
            self.busy = False
            self.bx.setEnabled(True)
            self.l_msg.setText("")
            error(self, f"导出失败：{m}\n如果文件正在被其他程序打开，请先关闭。")
        self.busy = True
        self.bx.setEnabled(False)
        self.l_msg.setText("正在导出…")
        if wait:
            fn()
            done()
        else:
            run_async(fn, done=done, fail=fail)

    def open_pdf(self) -> None:
        f = os.path.join(tempfile.gettempdir(), "ElectronStudio_预览.pdf")
        import copy
        r = copy.deepcopy(self.r)
        self.l_msg.setText("正在生成 PDF…")
        run_async(export.to_pdf, r, f, done=lambda *_: (self.l_msg.setText(""), QDesktopServices.openUrl(QUrl.fromLocalFile(f))), fail=lambda m: error(self, f"生成失败：{m}\n如果上次的预览仍然打开，请先关闭。"))

    # ---- 状态 ----
    def on_theme(self) -> None:
        self._edit()

    def save_state(self) -> dict:
        return dict(report=self.r, path=self.path, dirty=self.dirty)

    def load_state(self, d: dict) -> None:
        if d.get("report"):
            self._load(M.validate(d["report"]), d.get("path", ""))
            self.dirty = d.get("dirty", False)
