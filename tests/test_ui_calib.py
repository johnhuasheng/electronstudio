"""标定页与电子秤页面。"""
import json
import time

import numpy as np
import pytest
from PySide6.QtWidgets import QMessageBox

from electronstudio.calib.core import DOWN, UP, Dataset
from electronstudio.io.link import hub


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


@pytest.fixture(autouse=True)
def yes(monkeypatch):
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: pytest.fail(a[2]))


def fill(p):
    x = np.arange(0, 101, 20.)
    d = np.array([0, 1, 2, 2, 1, 0.])
    b = 10 + 2 * x
    p.set_dataset(Dataset(x, [(UP, 1), (DOWN, 1), (UP, 2), (DOWN, 2)], np.c_[b - d - .1, b + d - .1, b - d + .1, b + d + .1], "力", "N", "电压", "mV"), "man")


def test_table_and_results(win, tmp_path):
    p = win.open_page("calib")
    fill(p)
    assert p.r["H"].value == pytest.approx(2) and p.badge.isHidden()
    p.t.item(1, 1).setText("abc")
    assert p.r.n == 23
    p.t.item(1, 1).setText("48.9")
    assert p.r.n == 24
    p.set_cycles(3)
    assert p.t.columnCount() == 7 and p.r.n == 24
    p.set_cycles(1)
    assert p.r["R"].value is None and p.t_res.item(8, 1) is not None
    fill(p)
    p.w_method.setCurrentIndex(2)
    assert len(p.r.coef) == 3 and p.w_deg.isEnabled()
    p.w_method.setCurrentIndex(0)
    for e in ("xlsx", "csv"):
        f = str(tmp_path / f"d.{e}")
        p.save_file(f)
        p.set_points([1, 2], 1)
        assert p.r is None
        p.load_file(f)
        assert p.r["H"].value == pytest.approx(2)
    for e in ("h", "json", "csv"):
        p.export_coef(str(tmp_path / f"c.{e}"))
        assert (tmp_path / f"c.{e}").stat().st_size > 40
    assert json.loads((tmp_path / "c.json").read_text("utf-8"))["simulated"] is False
    d = json.loads(json.dumps(p.dump()))
    p.set_points([1, 2], 1)
    p.restore(d)
    assert p.r["H"].value == pytest.approx(2) and p.w_xn.text() == "力"


def test_paste_from_excel(win, qapp):
    p = win.open_page("calib")
    p.set_points([0, 1], 1, False)
    qapp.clipboard().setText("0\t1\r\n10\t2\r\n20\t3.5\r\n")
    p.t.setCurrentCell(0, 0)
    p.paste()
    assert p.t.rowCount() == 3 and p.r.n == 3 and p.r.d.x.tolist() == [0, 10, 20]


def test_zero_drift_tab(win, tmp_path):
    p = win.open_page("calib")
    fill(p)
    f = tmp_path / "z.csv"
    f.write_text("时间(s),输出(mV)\n0,10\n60,11\n120,12\n", "utf-8")
    p.zero_load(str(f))
    assert p.drift["pct"] == pytest.approx(1)
    assert "12" not in p.l_zero.text().split("=")[0]
    p.zero_save(str(tmp_path / "z2.csv"))
    p.zero_clear()
    assert p.drift is None


def test_auto_calibration_and_scale(win, qtbot):
    c = hub().ensure_virtual("hx711")
    p = win.open_page("calib")
    p.w_conn.set_conn(c)
    p._bind(c)
    p.hx711_case()
    p.set_points([0, 2500, 5000], 1)
    p.w_n.setValue(3)
    qtbot.waitUntil(lambda: p.w_var.count() > 0, timeout=3000)
    p.auto_run()
    assert p.auto is not None
    qtbot.waitUntil(lambda: p.auto is None, timeout=20000)
    assert p.r.n == 6 and p.r.d.simulated and not p.badge.isHidden()
    assert p.r["k"].value == pytest.approx(420, rel=1e-3) and p.r["b"].value == pytest.approx(84213, abs=400)
    p.to_scale()
    q = win.open_page("scale")
    assert q.sc.cfg.simulated and "模拟" in q.l_src.text()
    q.w_conn.set_conn(c)
    q._bind(c)
    q.w_avg.setValue(5)
    c.send(b"LOAD=1000\n")
    qtbot.waitUntil(lambda: q.w is not None and q.w.stable and abs(q.w.net - 1000) < 2, timeout=8000)
    q.tare()
    q.k_rec.setChecked(True)
    c.send(b"LOAD=1500\n")
    qtbot.waitUntil(lambda: q.w is not None and q.w.stable and abs(q.w.net - 500) < 2, timeout=8000)
    q.k_rec.setChecked(False)
    q.tabs.setCurrentIndex(1)
    assert q.w_ses.count() >= 1 and "模拟" in q.w_ses.currentText()
    # 两点标定
    c.send(b"LOAD=0\n")
    qtbot.wait(2500)
    q.zero()
    c.send(b"LOAD=2000\n")
    qtbot.wait(2500)
    q.w_mass.setValue(2000)
    q.span()
    assert q.sc.cfg.sens == pytest.approx(420, rel=1e-3) and "两点标定" in q.sc.cfg.source
    q.push()
    qtbot.waitUntil(lambda: "w" in c.variables and abs(c.last_values.get("w", 0) - 2000) < 5 if hasattr(c, "last_values") else "w" in c.variables, timeout=4000)
    c.send(b"LOAD=0\n")
