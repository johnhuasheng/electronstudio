"""报告导出：Word、PDF、Excel、CSV、PNG、SVG。版式为 A4、宋体、黑白。"""
from __future__ import annotations

import base64
import csv
import io
import re
from pathlib import Path

from . import figures, tex
from .model import HINT, SIM_NOTE, is_sim, number

CN = "一二三四五六七八九十"


def _no(i: int) -> str:
    return CN[i] if i < 10 else f"十{CN[i - 10]}" if i < 20 else str(i + 1)


def _hint(s: dict) -> str:
    return f"（{HINT.get(s['title'], '请填写本节内容')}）"


def png(b: dict, dpi: int = 300) -> bytes:
    return base64.b64decode(b["png"]) if b.get("png") else figures.draw(b["spec"], "png", dpi)


def _size(b: dict, raw: bytes) -> tuple[float, float]:
    """图片排版尺寸 (cm)：默认宽 14，过高的图片按高度 20 缩小。"""
    from PIL import Image
    with Image.open(io.BytesIO(raw)) as im:
        iw, ih = im.size
    w = min(b.get("cm") or 14.0, 14.0, 20 * iw / ih)
    return w, w * ih / iw


def _lead(bs: list, i: int) -> bool:
    """小节开头的一句引导语：与后面的图、表、公式放在同一页，避免标题单独留在页底。"""
    b = bs[i][0]
    return len(b["text"]) <= 60 and not any(x["t"] != "p" or x["text"].strip() for x, _ in bs[:i]) and i + 1 < len(bs) and bs[i + 1][0]["t"] != "p"


def _info(r: dict) -> list[tuple[str, str]]:
    return [(k, v) for k, v in r["info"].items() if v.strip()]


# ---- Word ----
def to_docx(r: dict, path: str) -> None:
    from docx import Document
    from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_TABLE_ALIGNMENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH as A
    from docx.oxml import OxmlElement, parse_xml
    from docx.oxml.ns import qn
    from docx.shared import Cm, Pt, RGBColor
    d = Document()
    for x in d.settings.element.iter(qn("w:compatSetting")):         # 声明为 Word 2013 及以后的格式，否则以“兼容模式”打开
        if x.get(qn("w:name")) == "compatibilityMode":
            x.set(qn("w:val"), "15")
    se = d.sections[0]
    se.page_width, se.page_height = Cm(21), Cm(29.7)
    se.left_margin = se.right_margin = Cm(2.6)
    se.top_margin = se.bottom_margin = Cm(2.4)
    st = d.styles["Normal"]
    st.font.name, st.font.size = "Times New Roman", Pt(10.5)
    st.element.get_or_add_rPr().get_or_add_rFonts().set(qn("w:eastAsia"), "宋体")
    st.paragraph_format.line_spacing = 1.35
    st.paragraph_format.space_after = Pt(0)
    h = d.styles["Heading 1"]
    h.font.name, h.font.size, h.font.bold, h.font.color.rgb = "Times New Roman", Pt(13), True, RGBColor(0, 0, 0)
    rf = h.element.get_or_add_rPr().get_or_add_rFonts()
    for a in ("w:asciiTheme", "w:hAnsiTheme", "w:eastAsiaTheme", "w:cstheme"):
        rf.attrib.pop(qn(a), None)
    rf.set(qn("w:eastAsia"), "黑体")
    h.paragraph_format.space_before, h.paragraph_format.space_after = Pt(12), Pt(4)

    def para(s, al=None, size=None, bold=False, font=None, indent=False, keep=False):
        q = d.add_paragraph()
        x = q.add_run(s)
        x.bold = bold
        if size:
            x.font.size = Pt(size)
        if font:
            x._element.get_or_add_rPr().get_or_add_rFonts().set(qn("w:eastAsia"), font)
        if al is not None:
            q.alignment = al
        if indent:
            q.paragraph_format.first_line_indent = Pt(21)
        q.paragraph_format.keep_with_next = keep
        return q

    def borders(t, inner):
        pr = t._tbl.tblPr
        b = OxmlElement("w:tblBorders")
        for e, w in (("top", 12), ("bottom", 12)) + ((("insideH", 4), ("insideV", 4), ("left", 4), ("right", 4)) if inner else ()):
            x = OxmlElement(f"w:{e}")
            for k, v in (("val", "single"), ("sz", str(w)), ("space", "0"), ("color", "000000")):
                x.set(qn(f"w:{k}"), v)
            b.append(x)
        pr.append(b)

    para(r["title"], A.CENTER, 18, True, "黑体").paragraph_format.space_after = Pt(8)
    inf = _info(r)
    if inf:
        t = d.add_table((len(inf) + 2) // 3, 3)
        for i, (k, v) in enumerate(inf):
            t.cell(i // 3, i % 3).text = f"{k}：{v}"
        t.alignment = WD_TABLE_ALIGNMENT.CENTER
        borders(t, False)
    if is_sim(r):
        para(SIM_NOTE, A.CENTER, 10.5, True).paragraph_format.space_before = Pt(6)
    for i, (s, bs) in enumerate(number(r)):
        d.add_heading(f"{_no(i)}、{s['title']}", 1)
        n = 0
        for j, (b, cap) in enumerate(bs):
            if b["t"] == "p":
                for ln in b["text"].splitlines():
                    if ln.strip():
                        para(ln.strip(), indent=True, keep=_lead(bs, j))
                        n += 1
            elif b["t"] == "f":
                n += 1
                if b.get("note"):
                    para(b["note"], indent=True, keep=True)
                q = d.add_paragraph()
                q.alignment = A.CENTER
                try:
                    q._p.append(parse_xml(tex.omml(b["tex"])))
                except ValueError:
                    q.add_run().add_picture(io.BytesIO(tex_png(b["tex"])), height=Cm(1.1))
            elif b["t"] == "table":
                n += 1
                para(cap, A.CENTER, 9.5, keep=True).paragraph_format.space_before = Pt(6)
                nc = len(b["head"])
                t = d.add_table(1 + len(b["rows"]), nc)
                t.alignment = WD_TABLE_ALIGNMENT.CENTER
                borders(t, True)
                th = OxmlElement("w:tblHeader")
                t.rows[0]._tr.get_or_add_trPr().append(th)
                text_col = [any(len(str(x[j])) > 14 for x in b["rows"] if j < len(x)) for j in range(nc)]
                w = _widths(b, 15.8)
                t.autofit = False
                for j in range(nc):
                    t.columns[j].width = Cm(w[j])
                for a, x in enumerate([b["head"], *b["rows"]]):
                    cs = OxmlElement("w:cantSplit")
                    t.rows[a]._tr.get_or_add_trPr().append(cs)
                    for j in range(nc):
                        c = t.cell(a, j)
                        c.width = Cm(w[j])
                        q = c.paragraphs[0]
                        c.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
                        q.paragraph_format.line_spacing = 1.1
                        q.paragraph_format.keep_with_next = len(b["rows"]) < 25 and a < len(b["rows"])   # 短表格不跨页
                        z = OxmlElement("w:sz")                      # 段落标记也用小字号，否则空单元格会撑高整行
                        z.set(qn("w:val"), "18")
                        mk = OxmlElement("w:rPr")
                        mk.append(z)
                        q.alignment = A.LEFT if a and text_col[j] else A.CENTER
                        q._p.get_or_add_pPr().append(mk)
                        u = q.add_run(x[j] if j < len(x) else "")
                        u.font.size = Pt(9)
                        u.bold = a == 0
                d.add_paragraph().paragraph_format.line_spacing = .6
            elif b["t"] == "fig":
                n += 1
                q = d.add_paragraph()
                q.alignment = A.CENTER
                q.paragraph_format.keep_with_next = True
                q.paragraph_format.space_before = Pt(6)
                raw = png(b)
                q.add_run().add_picture(io.BytesIO(raw), width=Cm(_size(b, raw)[0]))
                para(cap, A.CENTER, 9.5).paragraph_format.space_after = Pt(6)
        if not n:
            para(_hint(s), indent=True)
    # 页码
    q = se.footer.paragraphs[0]
    q.alignment = A.CENTER
    for k, v in (("begin", None), (None, "PAGE"), ("end", None)):
        x = q.add_run()
        e = OxmlElement("w:fldChar" if k else "w:instrText")
        if k:
            e.set(qn("w:fldCharType"), k)
        else:
            e.text = v
        x._r.append(e)
    d.core_properties.title, d.core_properties.author = r["title"], r["info"].get("姓名", "")
    d.save(path)


def _disp(s: str) -> float:
    return sum(1.0 if ord(c) > 0x2E80 else .55 for c in str(s))


def _widths(b: dict, total: float) -> list[float]:
    """按内容分配列宽 (cm)：放得下时按内容取宽，放不下时只压缩最宽的列。"""
    rows = [b["head"], *b["rows"]]
    w = [max((_disp(x[j]) for x in rows if j < len(x)), default=1) * .325 + .55 for j in range(len(b["head"]))]
    if sum(w) <= total:
        k = min(1.35, total / sum(w))
        return [x * k for x in w]
    lo, hi = 0.0, max(w)
    for _ in range(40):
        c = (lo + hi) / 2
        lo, hi = (c, hi) if sum(min(x, c) for x in w) <= total else (lo, c)
    return [min(x, lo) for x in w]


# ---- 公式图形 ----
def tex_png(s: str, scale: float = 4.0) -> bytes:
    from PySide6.QtCore import QBuffer, QIODevice
    from PySide6.QtGui import QColor, QImage, QPainter

    from ..ui.mathview import tex_path
    q = tex_path(s)
    r = q.boundingRect()
    k = scale * 14 / 100
    im = QImage(int(r.width() * k) + 8, int(r.height() * k) + 8, QImage.Format.Format_RGB32)
    im.fill(QColor("white"))
    g = QPainter(im)
    g.setRenderHint(QPainter.RenderHint.Antialiasing)
    g.translate(4 - r.x() * k, 4 - r.y() * k)
    g.scale(k, k)
    g.fillPath(q, QColor("black"))
    g.end()
    b = QBuffer()
    b.open(QIODevice.OpenModeFlag.WriteOnly)
    im.save(b, "PNG")
    return bytes(b.data())


# ---- PDF ----
def to_pdf(r: dict, path: str) -> None:
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import cm
    from reportlab.platypus import CondPageBreak, Flowable, Image, KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    from ..ui.mathview import tex_path
    from .fonts import pdf_fonts
    body, head, _ = pdf_fonts()
    W = A4[0] - 5.2 * cm
    N = ParagraphStyle("n", fontName=body, fontSize=10.5, leading=17, firstLineIndent=21, wordWrap="CJK")
    NK = ParagraphStyle("nk", parent=N, keepWithNext=1)
    H = ParagraphStyle("h", fontName=head, fontSize=13, leading=20, spaceBefore=10, spaceAfter=4, keepWithNext=1)
    T = ParagraphStyle("t", fontName=head, fontSize=18, leading=26, alignment=TA_CENTER, spaceAfter=8)
    C = ParagraphStyle("c", fontName=body, fontSize=9.5, leading=14, alignment=TA_CENTER)
    K = ParagraphStyle("k", fontName=body, fontSize=9, leading=12, wordWrap="CJK")
    KC = ParagraphStyle("kc", parent=K, alignment=TA_CENTER)
    INF = ParagraphStyle("i", fontName=body, fontSize=10.5, leading=16)

    def esc(s):
        return _plain(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    class Math(Flowable):
        """公式按矢量路径绘制，过宽时缩小。"""
        def __init__(self, s):
            super().__init__()
            self.q = tex_path(s)
            self.b = self.q.boundingRect()

        def wrap(self, w, h):
            self.aw = w
            self.k = min(12 / 100, w / max(1, self.b.width()))
            return w, self.b.height() * self.k + 8

        def draw(self):
            c, k, b = self.canv, self.k, self.b
            c.translate((self.aw - b.width() * k) / 2 - b.x() * k, 4 + (b.y() + b.height()) * k)
            p, i, q = c.beginPath(), 0, self.q
            n = q.elementCount()
            while i < n:
                e = q.elementAt(i)
                if e.isMoveTo():
                    p.moveTo(e.x * k, -e.y * k)
                elif e.isLineTo():
                    p.lineTo(e.x * k, -e.y * k)
                else:
                    e2, e3 = q.elementAt(i + 1), q.elementAt(i + 2)
                    p.curveTo(e.x * k, -e.y * k, e2.x * k, -e2.y * k, e3.x * k, -e3.y * k)
                    i += 2
                i += 1
            c.setFillColor(colors.black)
            c.drawPath(p, stroke=0, fill=1, fillMode=1)

    fl = [Paragraph(esc(r["title"]), T)]
    inf = _info(r)
    if inf:
        cs = [Paragraph(esc(f"{k}：{v}"), INF) for k, v in inf]
        cs += [""] * (-len(cs) % 3)
        t = Table([cs[i:i + 3] for i in range(0, len(cs), 3)], colWidths=[W / 3] * 3)
        t.setStyle(TableStyle([("LINEABOVE", (0, 0), (-1, 0), 1, colors.black), ("LINEBELOW", (0, -1), (-1, -1), 1, colors.black), ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]))
        fl += [t, Spacer(1, 4)]
    if is_sim(r):
        fl.append(Paragraph(SIM_NOTE, ParagraphStyle("s", parent=C, fontName=head, fontSize=10.5, spaceBefore=4)))
    for i, (s, bs) in enumerate(number(r)):
        fl += [CondPageBreak(3 * cm), Paragraph(esc(f"{_no(i)}、{s['title']}"), H)]
        n = 0
        for j, (b, cap) in enumerate(bs):
            if b["t"] == "p":
                for ln in b["text"].splitlines():
                    if ln.strip():
                        fl.append(Paragraph(esc(ln.strip()), NK if _lead(bs, j) else N))
                        n += 1
            elif b["t"] == "f":
                n += 1
                fl.append(KeepTogether(([Paragraph(esc(b["note"]), N)] if b.get("note") else []) + [Math(b["tex"])]))
            elif b["t"] == "table":
                n += 1
                nc = len(b["head"])
                long = [any(len(str(x[j])) > 14 for x in b["rows"] if j < len(x)) for j in range(nc)]
                HB = ParagraphStyle("hb", parent=KC, fontName=head)
                data = [[Paragraph(esc(c), HB) for c in b["head"]]] + [[Paragraph(esc(x[j]) if j < len(x) else "", K if long[j] else KC) for j in range(nc)] for x in b["rows"]]
                t = Table(data, colWidths=[x * cm for x in _widths(b, W / cm)], repeatRows=1)
                t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), .5, colors.black), ("LINEABOVE", (0, 0), (-1, 0), 1.2, colors.black), ("LINEBELOW", (0, -1), (-1, -1), 1.2, colors.black), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                                       ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 3), ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 3), ("BACKGROUND", (0, 0), (-1, 0), colors.Color(.93, .93, .93))]))
                x = [Spacer(1, 5), Paragraph(esc(cap), C), Spacer(1, 2), t, Spacer(1, 6)]
                fl += [KeepTogether(x)] if len(b["rows"]) < 25 else x
            elif b["t"] == "fig":
                n += 1
                raw = png(b)
                w, hh = (x * cm for x in _size(b, raw))
                fl.append(KeepTogether([Spacer(1, 5), Image(io.BytesIO(raw), w, hh), Paragraph(esc(cap), C), Spacer(1, 5)]))
        if not n:
            fl.append(Paragraph(_hint(s), N))

    def foot(c, d):
        c.setFont(body, 9)
        c.drawCentredString(A4[0] / 2, 1.3 * cm, str(d.page))
    d = SimpleDocTemplate(path, pagesize=A4, leftMargin=2.6 * cm, rightMargin=2.6 * cm, topMargin=2.3 * cm, bottomMargin=2.2 * cm, title=r["title"], author=r["info"].get("姓名", ""))
    d.build(fl, onFirstPage=foot, onLaterPages=foot)


def _plain(s: str) -> str:
    """替换宋体中缺字的字符。"""
    return re.sub("[\u0300-\u036f]", "", str(s)).replace("\u2212", "-").replace("\u2009", " ")


# ---- Excel / CSV ----
def _cell(s: str):
    try:
        return float(s) if re.fullmatch(r"[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?", s) else s
    except ValueError:
        return s


def to_xlsx(r: dict, path: str) -> None:
    """报告正文一张表；每个数据表、每条曲线的原始数据各一张表，数值单元格可继续计算。"""
    from openpyxl import Workbook
    from openpyxl.chart import Reference, ScatterChart, Series
    from openpyxl.styles import Alignment, Border, Font, Side
    from openpyxl.utils import get_column_letter
    wb = Workbook()
    ws = wb.active
    ws.title = "实验报告"
    ws.column_dimensions["A"].width = 100
    thin = Border(*[Side(style="thin")] * 4)

    def add(s, **k):
        ws.append([s])
        c = ws.cell(ws.max_row, 1)
        c.font = Font(name="宋体", **k)
        c.alignment = Alignment(wrap_text=True, vertical="top")
        c.data_type = "s"
        return c
    add(r["title"], size=16, bold=True).alignment = Alignment(horizontal="center")
    if _info(r):
        add("    ".join(f"{k}：{v}" for k, v in _info(r)))
    if is_sim(r):
        add(SIM_NOTE, bold=True)
    for i, (s, bs) in enumerate(number(r)):
        add("")
        add(f"{_no(i)}、{s['title']}", size=13, bold=True)
        n = 0
        for b, cap in bs:
            if b["t"] == "p":
                if b["text"].strip():
                    add(b["text"].strip())
                    n += 1
                continue
            n += 1
            if b["t"] == "f":
                try:
                    t = tex.text(b["tex"])
                except ValueError:
                    t = b["tex"]
                add((b["note"] + "  " if b.get("note") else "") + t)
                continue
            name = re.sub(r"[\\/*?:\[\]]", " ", cap.split("  ")[0])
            add(f"{cap}：见工作表“{name}”")
            w = wb.create_sheet(name)
            w.append([cap])
            w["A1"].font = Font(bold=True)
            if b["t"] == "table":
                w.append(b["head"])
                for x in b["rows"]:
                    w.append([_cell(c) for c in x])
                for q in w.iter_rows(min_row=2, max_row=w.max_row, max_col=len(b["head"])):
                    for c in q:
                        c.border = thin
                        if c.row == 2:
                            c.font = Font(bold=True)
                            c.alignment = Alignment(horizontal="center")
                for j, v in enumerate(_widths(b, 40)):
                    w.column_dimensions[get_column_letter(j + 1)].width = max(12, v * 5)
            elif b.get("spec"):
                sp = b["spec"]
                ch = ScatterChart()
                ch.style, ch.width, ch.height = 1, 18, 10
                ch.x_axis.title, ch.y_axis.title = sp["xlabel"], sp["ylabel"]
                ch.x_axis.delete = ch.y_axis.delete = False
                if sp.get("logx"):
                    ch.x_axis.scaling.logBase = 10
                for j, q in enumerate(sp["series"]):
                    a = 2 * j + 1
                    w.cell(2, a, f"{q.get('name') or '曲线'} {sp['xlabel']}")
                    w.cell(2, a + 1, q.get("name") or sp["ylabel"])
                    for m, (x, y) in enumerate(zip(q["x"], q["y"])):
                        w.cell(3 + m, a, x)
                        w.cell(3 + m, a + 1, y)
                    k = min(len(q["x"]), len(q["y"]))
                    se = Series(Reference(w, min_col=a + 1, min_row=2, max_row=2 + k), Reference(w, min_col=a, min_row=3, max_row=2 + k), title_from_data=True)
                    if q.get("kind") == "points":
                        se.marker.symbol = ("circle", "triangle", "square", "diamond")[j % 4]
                        se.graphicalProperties.line.noFill = True
                    else:
                        se.marker.symbol = "none"
                    ch.series.append(se)
                w.add_chart(ch, f"{get_column_letter(2 * len(sp['series']) + 2)}3")
            else:
                from openpyxl.drawing.image import Image
                im = Image(io.BytesIO(png(b)))
                k = 800 / im.width
                im.width, im.height = 800, im.height * k
                w.add_image(im, "A3")
        if not n:
            add(_hint(s))
    ws.page_setup.paperSize = 9
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    wb.save(path)


def to_csv(r: dict, path: str) -> None:
    """全部数据表与曲线数据，表间以空行分隔。"""
    with open(path, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow([r["title"]])
        if is_sim(r):
            w.writerow([SIM_NOTE])
        for _, bs in number(r):
            for b, cap in bs:
                if b["t"] == "table":
                    w.writerows([[], [cap], b["head"], *b["rows"]])
                elif b["t"] == "fig" and b.get("spec"):
                    q = b["spec"]["series"]
                    w.writerows([[], [cap], [h for s in q for h in (f"{s.get('name') or ''} {b['spec']['xlabel']}".strip(), b["spec"]["ylabel"])]])
                    for i in range(max(len(s["x"]) for s in q)):
                        w.writerow([c for s in q for c in ((s["x"][i], s["y"][i] if i < len(s["y"]) else "") if i < len(s["x"]) else ("", ""))])


def to_figures(r: dict, folder: str, kind: str) -> list[str]:
    """每幅图一个文件。截图类插图没有矢量数据，导出 SVG 时仍为 PNG。"""
    out = []
    for _, bs in number(r):
        for b, cap in bs:
            if b["t"] != "fig":
                continue
            k = kind if b.get("spec") else "png"
            f = Path(folder) / (re.sub(r'[\\/*?:"<>|]', "_", cap) + "." + k)
            f.write_bytes(figures.draw(b["spec"], k) if b.get("spec") else png(b))
            out.append(str(f))
    if not out:
        raise ValueError("报告中没有插图")
    return out
