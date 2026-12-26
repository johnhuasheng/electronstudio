"""频谱仪、信号发生器、逻辑分析仪页面。"""
import numpy as np
import pytest

from electronstudio.dsp import logic as L
from electronstudio.io.datafile import Waveform, load_waveform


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


def test_spectrum_file(win, qtbot):
    p = win.open_page("spectrum")
    fs, n = 100e3, 16384
    t = np.arange(n) / fs
    x = np.sin(2 * np.pi * 1000 * t) + 0.1 * np.sin(2 * np.pi * 3000 * t)
    p._loaded(Waveform(["x"], x[None], fs, True, True))
    qtbot.waitUntil(lambda: p.t_h.rowCount() > 2, timeout=5000)
    assert p.m["f0"].v.text().startswith("1.000")
    assert p.m["thd"].v.text().startswith("10.0")
    assert p.badge.text() == "模拟数据"


def test_spectrum_refuses_unknown_rate(win):
    p = win.open_page("spectrum")
    p._loaded(Waveform(["x"], np.zeros((1, 5000)), 1.0, False))
    assert "未标定" in p.l_note.text() and p.m["f0"].v.text() == "—"


@pytest.mark.parametrize("ext", ["csv", "wav", "mat", "h", "py"])
def test_siggen_export(win, qtbot, tmp_path, ext):
    p = win.open_page("siggen")
    p.e_a.set_value(0.8)
    p._changed()
    qtbot.waitUntil(lambda: p._res is not None and abs(p._res[1].max() - .8) < 1e-3, timeout=3000)
    f = tmp_path / f"a.{ext}"
    p.export(str(f))
    assert f.stat().st_size > 100
    if ext in ("csv", "wav", "mat"):
        w = load_waveform(str(f))
        assert w.fs == pytest.approx(p.e_fs.value(), rel=1e-6)
        np.testing.assert_allclose(w.data[0], p._res[1], atol=1e-4)
    if ext == "py":
        ns = {}
        exec(f.read_text(encoding="utf-8"), ns)
        assert len(ns["wave_table"]) == len(p._res[1])


def test_siggen_hw_refuses_virtual(win, monkeypatch):
    from electronstudio.io.link import hub
    from electronstudio.modules import siggen_page
    p = win.open_page("siggen")
    msg = []
    monkeypatch.setattr(siggen_page, "error", lambda _p, m, *a: msg.append(m))
    c = hub().ensure_virtual("echo")
    p.conn.set_conn(c)
    sent = c.tx_bytes if hasattr(c, "tx_bytes") else None
    p._hw_send()
    assert msg and "虚拟" in msg[0] or "连接" in msg[0]
    assert sent is None or c.tx_bytes == sent
    hub().remove(c)


def test_logic_page(win, qtbot, tmp_path):
    p = win.open_page("logic")
    p.load_demo()
    assert {d["name"] for d in p.decs} == {"UART 115200", "MOSI", "MISO", "I²C", "CAN", "PWM"}
    assert not any(a.kind == "err" for d in p.decs for a in d["anns"])
    assert p.badge.text() == "模拟数据"
    p.e_find.setText("0x68")
    assert p.t.rowCount() > 0 and all("0x68" in p.t.item(r, 3).text() for r in range(p.t.rowCount()))
    p.e_find.setText("")
    p.view.grab()
    f = tmp_path / "x.csv"
    L.save_csv(str(f), p.d)
    d = L.load_logic(str(f))
    assert [x.edges.size for x in d.lines] == [x.edges.size for x in p.d.lines]


def test_logic_trigger_and_pulse(win):
    p = win.open_page("logic")
    p.load_demo()
    r = p.d.names.index("PWM")
    p.t_trig.cellWidget(r, 1).setCurrentIndex(3)
    p._find(True)
    a = p.view.mark["T"]
    p._find(False)
    assert (p.view.mark["T"] - a) / p.d.fs == pytest.approx(50e-6)
    p.m_ch.setCurrentIndex(r)
    p._stat()
    assert "占空比 35.00 %" in p.l_stat.text()
    h = p.view._pulse(r, a + 1, 0)
    assert "高电平 17.50 µs" in h[3][0]


def test_logic_from_scope(win):
    from electronstudio.scope.engine import engine
    s = win.open_page("scope")
    t = np.arange(20000) / 1e6
    s.show_waveform(Waveform(["pwm"], (3.3 * ((t * 5000) % 1 < .25))[None], 1e6, True, True))
    p = win.open_page("logic")
    p.from_scope()
    st = L.pwm_stats(p.d.lines[0], p.d.fs)
    assert st["频率"] == pytest.approx(5000, rel=1e-3) and st["占空比"] == pytest.approx(25, abs=.6)
    assert p.d.simulated and engine() is not None


def test_can_log(win, qtbot, tmp_path):
    f = tmp_path / "c.log"
    f.write_text("(0.000000) can0 123#1122\n(0.010000) can0 123#1123\n(0.015000) can0 18FF50E5#00\n")
    p = win.open_page("logic")
    p.open_can(str(f))
    qtbot.waitUntil(lambda: p.t_can.rowCount() == 3, timeout=3000)
    p.e_can.setText("123")
    assert p.t_can.rowCount() == 2 and p.t_ids.item(0, 2).text() == "10.00 ms"
    p.e_can.setText("")


@pytest.mark.parametrize("mid", ["spectrum", "siggen"])
def test_state_roundtrip(win, mid):
    p = win.open_page(mid)
    d = p.dump()
    p.restore(d)
    assert p.dump()["state"] == d["state"]
