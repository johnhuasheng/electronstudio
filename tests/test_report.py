"""公式转换、报告模型与各格式导出。"""
import json
import re
import zipfile

import numpy as np
import pytest

from electronstudio.calc import CALCS
from electronstudio.calib.core import DOWN, UP, Dataset, Options, analyze, zero_drift
from electronstudio.report import build, export, model, tex


def result(sim=False, cols=2, opt=None):
    x = np.arange(0, 101, 20.)
    c = [(d, k) for k in range(1, cols + 1) for d in (UP, DOWN)]
    y = 10 + 2 * x[:, None] + np.random.default_rng(1).normal(0, .2, (6, len(c)))
    return analyze(Dataset(x, c, y, "力", "N", "电压", "mV", sim), opt)


@pytest.fixture
def rep():
    r = model.new("测试报告")
    r["info"]["课程"] = "传感器"
    t = np.arange(0, 100, 5.)
    q = result()
    model.insert(r, build.calib(q, zero_drift(t, 10 + t / 1e3, q.yfs), (t.tolist(), (10 + t / 1e3).tolist())))
    return json.loads(json.dumps(r))


def test_all_generated_formulas_convert():
    from lxml import etree
    n = 0
    for c in CALCS:
        for s in c.solve().steps:
            for t in (s.formula, s.subst):
                etree.fromstring(tex.omml(t))
                assert tex.text(t)
                n += 1
    for o in (Options(), Options(method="end", rep="range", hyst_half=True), Options(method="poly", degree=3)):
        for i in result(opt=o).items:
            for t in filter(None, (i.tex, i.calc)):
                etree.fromstring(tex.omml(t))
    assert n > 200


def test_tex_text():
    assert tex.text(r"\frac{a+b}{2} = \sqrt{x_1^2}") == "(a+b)/2=√(x_1^2)"
    assert tex.text(r"\left|\delta\right| \times 100\%") == "|δ|×100%"
    for bad in (r"\frac{a}", r"a}", r"\foo", "x^2^3"):
        with pytest.raises(ValueError):
            tex.parse(bad)


def test_missing_sections_and_hint(rep, tmp_path):
    assert model.missing(rep) == ["实验设备"]
    f = tmp_path / "a.docx"
    export.to_docx(rep, str(f))
    x = zipfile.ZipFile(f).read("word/document.xml").decode()
    assert "请填写实际使用的设备" in x and "模拟" not in x and x.count("<m:oMathPara") + x.count("<ns0:oMathPara") > 12


def test_docx_reopens(rep, tmp_path):
    from docx import Document
    export.to_docx(rep, str(tmp_path / "a.docx"))
    d = Document(tmp_path / "a.docx")
    assert [p.text for p in d.paragraphs if p.style.name == "Heading 1"][:2] == ["一、实验目的", "二、实验原理"]
    assert abs(d.sections[0].page_width.cm - 21) < .01 and len(d.inline_shapes) == 5
    t = next(t for t in d.tables if t.cell(0, 0).text == "力 (N)")
    assert t.cell(1, 0).text == "0" and len(t.rows) == 7
    keep = [x.cells[0].paragraphs[0].paragraph_format.keep_with_next for x in t.rows]
    assert all(keep[:-1]) and not keep[-1]                       # 短表格整体留在同一页
    assert re.search(r'compatibilityMode"[^>]*w:val="15"', d.settings.element.xml)


def test_pdf(rep, tmp_path):
    f = tmp_path / "a.pdf"
    export.to_pdf(rep, str(f))
    b = f.read_bytes()
    assert b.startswith(b"%PDF") and b.count(b"/Type /Page\n") >= 3 and b"595.27" in b


def test_xlsx_and_csv_values(rep, tmp_path):
    from openpyxl import load_workbook
    export.to_xlsx(rep, str(tmp_path / "a.xlsx"))
    wb = load_workbook(tmp_path / "a.xlsx")
    assert "表 1" in wb.sheetnames and "图 1" in wb.sheetnames
    q = result()
    v = [r[1].value for r in wb["表 1"].iter_rows(min_row=3)]
    assert all(isinstance(a, (int, float)) for a in v) and v == pytest.approx(q.d.y[:, 0], abs=.01)
    assert len(wb["图 1"]._charts) == 1
    export.to_csv(rep, str(tmp_path / "a.csv"))
    s = (tmp_path / "a.csv").read_text("utf-8-sig")
    assert "表 1" in s and "图 1" in s


def test_formula_injection_stays_text(tmp_path):
    from openpyxl import load_workbook
    r = model.new("=1+1")
    r["sections"][0]["blocks"] = [model.p("=cmd()")]
    export.to_xlsx(r, str(tmp_path / "a.xlsx"))
    ws = load_workbook(tmp_path / "a.xlsx").worksheets[0]
    assert all(c.data_type != "f" for x in ws.iter_rows() for c in x)


def test_figures(rep, tmp_path):
    for k, sig in (("png", b"\x89PNG"), ("svg", b"<?xml")):
        fs = export.to_figures(rep, str(tmp_path), k)
        assert len(fs) == 5 and all(open(f, "rb").read(5).startswith(sig) for f in fs)
    with pytest.raises(ValueError):
        export.to_figures(model.new(), str(tmp_path), "png")


def test_simulated_is_marked_everywhere(tmp_path):
    r = model.new()
    model.insert(r, build.calib(result(sim=True)))
    assert model.is_sim(r)
    for _, bs in model.number(r):
        for b, cap in bs:
            assert b["t"] in "pf" or "模拟数据" in cap
    assert "模拟数据" in model.section(r, "实验结论")["blocks"][0]["text"]
    export.to_csv(r, str(tmp_path / "a.csv"))
    assert model.SIM_NOTE in (tmp_path / "a.csv").read_text("utf-8-sig")
    export.to_docx(r, str(tmp_path / "a.docx"))
    assert model.SIM_NOTE in zipfile.ZipFile(tmp_path / "a.docx").read("word/document.xml").decode()


def test_uncomputed_items_reported():
    x = np.arange(5.)
    b = build.calib(analyze(Dataset(x, [(UP, 1)], 2 * x + 1)))
    s = " ".join(q.get("text", "") for q in b["误差分析"])
    assert "未计算的项目" in s and "重复性" in s
    assert "重复性" not in b["实验结论"][0]["text"] and "迟滞" not in b["实验结论"][0]["text"]


def test_many_cycles_split_tables():
    b = build.calib(result(cols=5))
    t = [q for q in b["实验数据"] if q["t"] == "table"]
    assert len(t) == 2 and len(t[0]["head"]) == 7 and len(t[1]["head"]) == 5


def test_load_rejects_bad(tmp_path):
    f = tmp_path / "a.esrpt"
    for bad in ("{", "[]", '{"kind":"es-report","sections":[{"title":"a","blocks":[{"t":"zzz"}]}]}'):
        f.write_text(bad)
        with pytest.raises(ValueError):
            model.load(str(f))


@pytest.fixture(scope="module")
def win(qapp):
    from electronstudio.app import create_app
    create_app()
    from electronstudio.ui.mainwindow import MainWindow
    w = MainWindow()
    w.resize(1500, 900)
    w.show()
    yield w
    w.close()


def test_page_inserts_from_every_source(win, qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: pytest.fail(a[2]))
    c = win.open_page("calib")
    c.set_dataset(result(sim=True).d)
    win.open_page("calc").open("ohm")
    q = win.open_page("pid")
    qtbot.waitUntil(lambda: q.live is not None, timeout=4000)
    q.add_run()
    s = win.open_page("scope")
    s.start()
    qtbot.waitUntil(lambda: s.view.frame is not None and bool(s._ms), timeout=6000)
    f = win.open_page("spectrum")
    qtbot.waitUntil(lambda: bool(f._last), timeout=6000)
    p = win.open_page("report")
    for k in ("calib", "calc", "pid", "scope", "spectrum"):
        assert p.insert(k), k
    s.toggle_run() if s.eng.running else None
    assert not p.badge.isHidden()
    p.tabs.setCurrentIndex(1)
    assert "表 1" in p.view.toPlainText() and "模拟" in p.view.toPlainText()
    for k in ("docx", "pdf", "xlsx", "csv"):
        p.export(k, str(tmp_path / f"r.{k}"), wait=True)
        assert (tmp_path / f"r.{k}").stat().st_size > 3000
    p.save(f=str(tmp_path / "r.esrpt"))
    n = len(p.r["sections"])
    p.new()
    p.open(str(tmp_path / "r.esrpt"))
    assert len(p.r["sections"]) == n and not p.dirty
    for i in range(n):
        p.ls.setCurrentRow(i)
        qtbot.wait(20)
    p.new()


def test_units_in_formulas():
    from types import SimpleNamespace as S
    assert build._val_tex(S(text="57.858 °")) == r"57.858^{\circ}"
    assert build._val_tex(S(text="17.579 nΩ·m")).isascii() and "cdot" in build._val_tex(S(text="17.579 nΩ·m"))
    assert build._val_tex(S(text="1.2e-08 F")).startswith(r"1.2\times 10^{-8}")
    for s in ("57.858 °", "17.579 nΩ·m", "25525 µm²", "1.2e-08 F"):
        tex.omml("x = " + build._val_tex(S(text=s)))
        assert export.tex_png("x = " + build._val_tex(S(text=s)))
    x = tex.omml(r"\frac{180^{\circ}}{\pi} + 5^{\circ}")
    assert "sSup" not in x and x.count("°") == 2                 # 度号不再作上标


def test_docx_section_lead_and_picture_size(tmp_path, qapp):
    from docx import Document
    from PySide6.QtGui import QImage
    def im(w, h):
        q = QImage(w, h, QImage.Format.Format_RGB32)
        q.fill(0xFFFFFF)
        return build.qimage(q)
    r = model.new("版面")
    r["sections"] = [dict(title="甲", blocks=[model.p("引导语。"), model.pic("小图", png=im(300, 200), cm=5), model.p("后面的说明。"), model.pic("高图", png=im(100, 900))]),
                     dict(title="乙", blocks=[model.p("长" * 200), model.pic("图", png=im(300, 200))])]
    export.to_docx(r, str(tmp_path / "a.docx"))
    export.to_pdf(r, str(tmp_path / "a.pdf"))
    d = Document(str(tmp_path / "a.docx"))
    keep = {q.text[:4]: bool(q.paragraph_format.keep_with_next) for q in d.paragraphs if q.text}
    assert keep["引导语。"] and not keep["后面的说"] and not keep["长长长长"]
    s = [(x.width.cm, x.height.cm) for x in d.inline_shapes]
    assert s[0] == pytest.approx((5, 5 * 2 / 3), abs=.02) and s[1] == pytest.approx((20 / 9, 20), abs=.02) and s[2][0] == pytest.approx(14, abs=.02)
