"""交付检查：示例文件可用、脚本格式、文档完整、起始页快速体验、资源释放。"""
import json
import re
import threading
from pathlib import Path

import pytest
from PySide6.QtWidgets import QMessageBox

from electronstudio.calib import core, fileio
from electronstudio.dsp import logic, spectrum
from electronstudio.hmi import model as hmi
from electronstudio.io import datafile
from electronstudio.io.link import hub
from electronstudio.report import model as report

ROOT = Path(__file__).resolve().parents[1]
EX = ROOT / "examples"


@pytest.fixture
def win(qapp, monkeypatch):
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    from electronstudio.app import create_app
    create_app()
    from electronstudio.ui.mainwindow import MainWindow
    w = MainWindow()
    w.resize(1500, 900)
    w.show()
    yield w
    w.close()


def test_example_waveforms():
    fs = sorted((EX / "1-示波器与频谱").glob("*.csv"))
    assert len(fs) == 3
    for f in fs:
        w = datafile.load_waveform(f)
        assert w.simulated and w.time_ok, f.name
    w = datafile.load_waveform(next(f for f in fs if "谐波" in f.name))
    r = spectrum.analyze_harmonics(w.data[0], w.fs)
    assert r.thd == pytest.approx(5.0, abs=0.05) and r.f0 == pytest.approx(1000, abs=0.05)


def test_example_logic_and_can():
    d = logic.load_logic(EX / "2-逻辑分析与CAN/UART_SPI_I2C_CAN_PWM.csv")
    assert d.simulated and d.fs == 10e6
    a = logic.decode_uart(d.lines[d.names.index("UART_TX")], d.fs, 115200)
    assert bytes(x.value for x in a if x.value is not None).startswith(b"ElectronStudio")
    assert len(logic.load_can(EX / "2-逻辑分析与CAN/整车CAN_candump.log")) == 220


def test_example_calibration_and_projects():
    d, _ = fileio.load(EX / "3-传感器标定/称重传感器_5kg_三次循环.csv")
    r = core.analyze(d)
    assert d.simulated and r.coef[1] == pytest.approx(420, rel=2e-3)
    for f in (EX / "3-传感器标定").glob("[P称]*"):
        assert fileio.load(f)[0].simulated
    assert len([hmi.load(str(f)) for f in (EX / "5-上位机工程").glob("*.eshmi")]) == 6
    rep = report.load(str(EX / "4-实验报告/称重传感器静态标定.esrpt"))
    assert report.is_sim(rep)
    xs = json.loads((EX / "6-串口/电机调试指令列表.json").read_text("utf-8"))
    assert [x["on"] for x in xs if x["text"].startswith("RUN")] == [False]      # 启动命令默认不勾选


def test_batch_files():
    bats = [*ROOT.glob("*.bat"), *(ROOT / "scripts").glob("*.bat")]
    assert {b.name for b in bats} == {"安装.bat", "启动.bat", "打包EXE.bat", "setup.bat"}
    for b in bats:
        raw = b.read_bytes()
        raw.decode("ascii")                                      # cmd 在部分代码页下会错误解析 UTF-8 批处理
        assert raw.count(b"\n") == raw.count(b"\r\n"), b.name
        for m in re.findall(rb"scripts\\([\w.]+)", raw):
            assert (ROOT / "scripts" / m.decode()).exists()


def test_docs_exist_and_links():
    for n in ("README.md", "CLAUDE.md", "PROGRESS.md", "ARCHITECTURE.md", "TODO.md", "docs/使用说明书.md", "docs/使用说明书.html", "firmware/README.md", "examples/README.md"):
        assert (ROOT / n).stat().st_size > 200, n
    html = (ROOT / "docs/使用说明书.html").read_text("utf-8")
    md = (ROOT / "docs/使用说明书.md").read_text("utf-8")
    for s in re.findall(r"!\[[^\]]*\]\(([^)]+)\)", md):
        assert (ROOT / "docs" / s).exists(), s
    for h in re.findall(r"^#{1,3} (.+)$", md, re.M):
        assert re.sub(r"[`*]", "", h).split("（")[0] in re.sub("<[^>]+>", "", html).replace("&amp;", "&"), h
    from electronstudio.modules import BUILTIN
    for m in BUILTIN:
        assert m.id == "home" or m.title in md, m.title


def test_home_demos_and_release(win, qtbot):
    home = win.open_page("home")
    from electronstudio.modules.home import DEMOS
    for *_, fn in DEMOS:
        win.open_page("home")
        getattr(home, fn)()
        qtbot.wait(300)
    qtbot.waitUntil(lambda: win.pages["hmi"].cv.running, timeout=3000)
    assert win.pages["calib"].r is not None and len(win.pages["logic"].decs) >= 5
    before = {t.name for t in threading.enumerate()}
    assert len(before) > 1
    win.close()
    qtbot.waitUntil(lambda: not [t for t in threading.enumerate() if t.name.startswith(("scope", "link", "rx", "tx", "virt"))], timeout=4000)
    assert all(not c.is_open for c in hub().items)


def test_tabs_restore_in_background(win, qtbot):
    from electronstudio.ui.mainwindow import MainWindow
    order = ["home", "calc", "pid", "tools", "scale"]
    win._todo.clear()
    for m in list(win.pages):
        win.close_page(m)
    for m in order:
        win.open_page(m)
    win.open_page("pid")
    win.close()
    tabs = lambda w: [w.tabs.widget(i).mid for i in range(w.tabs.count())]  # noqa: E731
    a = MainWindow()
    a.show()
    assert tabs(a) == ["pid"]
    assert a.workspace()["tabs"] == order      # 未补开完就退出也不丢标签
    qtbot.waitUntil(lambda: len(tabs(a)) == 5, timeout=8000)
    assert tabs(a) == order and a._cur().mid == "pid"
    a.close()


def test_current_tab_stays_visible_after_restore(win, qtbot):
    """标签多到需要滚动时，后台补开的标签不能把当前标签挤出标签栏。"""
    from PySide6.QtWidgets import QToolButton

    from electronstudio.ui.mainwindow import MainWindow
    win._todo.clear()
    win.open_all()
    n, w = win.tabs.count(), win
    for cur in ("tools", "home", "pid"):
        w.open_page(cur)
        w.close()
        w = a = MainWindow()
        a.resize(1100, 700)
        a.show()
        qtbot.waitUntil(lambda: not a._todo and a.tabs.count() == n, timeout=20000)
        qtbot.wait(100)
        bar = a.tabs.tabBar()
        right = min([b.x() for b in bar.findChildren(QToolButton) if b.isVisible() and b.arrowType().name != "NoArrow"], default=bar.width())
        rect = bar.tabRect(bar.currentIndex())
        assert a._cur().mid == cur
        assert rect.left() >= 0 and rect.right() <= right, (cur, rect, right)
    w.close()
