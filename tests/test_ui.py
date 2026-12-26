"""界面冒烟与关键交互（离屏运行）。"""
import json

import numpy as np
import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent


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


def test_all_modules_open(win):
    assert win.open_all() == []


def test_theme_switch(win):
    from electronstudio.ui import theme
    theme.apply("light")
    assert theme.cur().name == "light"
    theme.apply("dark")


def test_scope_runs_measures_and_stops(win, qtbot):
    p = win.open_page("scope")
    p.apply_source(True)
    qtbot.waitUntil(lambda: p.eng.frame is not None and len(p._ms) == 4, timeout=5000)
    p.autoset()
    qtbot.waitUntil(lambda: p._ms[0].values.get("freq") is not None, timeout=4000)
    assert p._ms[0].values["freq"] == pytest.approx(1000, rel=1e-3)
    assert p._ms[2].values["phase"] == pytest.approx(-60, abs=1)
    p.toggle_run()
    assert not p.eng.running and len(p.eng.history) > 0
    n = p.eng.ring.total
    qtbot.wait(100)
    assert p.eng.ring.total == n


def test_scope_mouse(win):
    p = win.open_page("scope")
    v = p.view
    old = v.tdiv
    c = QPointF(v.width() / 2, v.height() / 2)

    def wheel(d, mod=Qt.KeyboardModifier.NoModifier):
        v.wheelEvent(QWheelEvent(c, c, QPoint(), QPoint(0, d), Qt.MouseButton.NoButton, mod, Qt.ScrollPhase.NoScrollPhase, False))
    wheel(-120)
    assert v.tdiv > old
    wheel(120)
    assert v.tdiv == pytest.approx(old)
    ch = p.eng.channels[v.sel]
    vd = ch.vdiv
    wheel(120, Qt.KeyboardModifier.ControlModifier)
    assert ch.vdiv < vd


def test_scope_history_and_export(win, tmp_path, qtbot):
    p = win.open_page("scope")
    p._hist_step(-1)
    assert p.hist_frame is not None
    p.leave_history()
    p.export_image(str(tmp_path / "a.svg"))
    p.export_image(str(tmp_path / "a.png"))
    assert (tmp_path / "a.svg").stat().st_size > 5000 and (tmp_path / "a.png").stat().st_size > 5000
    p.save_ref()
    assert p.view.refs
    p._clear_refs()


def test_file_roundtrip(win, tmp_path, qtbot):
    from electronstudio.io.datafile import load_waveform, save_csv, save_mat, save_wav
    t = np.arange(5000) / 1e4
    y = np.sin(2 * np.pi * 100 * t)
    save_csv(tmp_path / "w.csv", ["A(V)"], t, y[None], 1e4, True)
    w = load_waveform(tmp_path / "w.csv")
    assert w.simulated and w.time_ok and w.fs == 1e4 and np.allclose(w.data[0], y, atol=1e-6)
    save_mat(tmp_path / "w.mat", ["甲"], t, y[None], 1e4, False)
    w2 = load_waveform(tmp_path / "w.mat")
    assert w2.fs == 1e4 and not w2.simulated and np.allclose(w2.data[-1], y)
    save_wav(tmp_path / "w.wav", y * 0.5, 1e4)
    assert np.allclose(load_waveform(tmp_path / "w.wav").data[0], y * .5, atol=1e-4)
    (tmp_path / "irr.csv").write_text("t,v\n0,1\n1,2\n5,3\n6,4\n")
    assert not load_waveform(tmp_path / "irr.csv").time_ok
    p = win.open_page("scope")
    p.show_waveform(w)
    qtbot.waitUntil(lambda: bool(p._ms) and p._ms[0].values.get("freq") is not None, timeout=3000)
    assert p._ms[0].values["freq"] == pytest.approx(100, rel=1e-3) and p.eng.is_sim


def test_serial_page_virtual_session(win, qtbot):
    from electronstudio.io.link import hub
    from electronstudio.ui.widgets import set_combo
    p = win.open_page("serial")
    s = p.tabs.currentWidget()
    set_combo(s.c_kind, "virt")
    set_combo(s.c_dev, "motor")
    s.toggle()
    qtbot.waitUntil(lambda: s.conn is not None and s.conn.is_open and "pv" in s.conn.last_values, timeout=3000)
    s.e_send.setPlainText("SP=1234")
    s.send_text()
    qtbot.waitUntil(lambda: s.conn.last_values.get("sp") == 1234, timeout=2000)
    qtbot.wait(80)
    txt = s.term.toPlainText()
    assert "→ SP=1234" in txt and "# OK SP=1234" in txt
    s.filt.setText("# OK")
    assert all("# OK" in ln for ln in s.term.toPlainText().splitlines())
    s.filt.setText("")
    s.k_hex.setChecked(True)
    assert "73 70 3A" in s.term.toPlainText()                    # "sp:"
    s.toggle()
    assert s.conn.state == "closed" and hub().items


def test_multiple_ports_at_once(win, qtbot):
    from electronstudio.io.link import hub
    a, b = hub().ensure_virtual("adc8"), hub().ensure_virtual("car")
    qtbot.waitUntil(lambda: a.rows > 5 and b.rows > 5, timeout=3000)
    p = win.open_page("serial")
    assert {a, b} <= {s.conn for s in p.sessions()}
    hub().remove(a)
    hub().remove(b)


def test_payload_builder():
    from electronstudio.modules.serial_page import build_payload
    assert build_payload("01 03 00 00 00 0A", True, "utf-8", b"", "crc16_modbus").hex() == "01030000000ac5cd"
    assert build_payload("中", False, "gb18030", b"\r\n") == b"\xd6\xd0\r\n"


def test_terminal_split_utf8_and_bound(qtbot):
    from electronstudio.ui.terminal import Terminal
    t = Terminal()
    qtbot.addWidget(t)
    t.stamp = False
    raw = "温度25℃\n".encode()
    t.add_rx([(1.0, raw[:4], ""), (1.001, raw[4:], "")])
    t.rerender()
    assert t.toPlainText() == "温度25℃"
    t.max_bytes = 10_000
    for i in range(200):
        t.add_rx([(2.0 + i, b"y" * 499 + b"\n", "")])
    assert t.bytes <= 10_500


def test_workspace_roundtrip(win):
    d = json.loads(json.dumps(win.workspace()))
    tabs = d["tabs"]
    win.load_workspace(d, geometry=False)
    assert [win.tabs.widget(i).mid for i in range(win.tabs.count())] == tabs


def test_popout_and_back(win):
    win.open_page("scope")
    win.pop_out("scope")
    assert "scope" in win.floats
    win.floats["scope"].close()
    assert "scope" not in win.floats and win.tabs.currentWidget().mid == "scope"
