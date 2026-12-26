"""组态编辑器：模型、编辑操作、案例运行与控制命令。"""
import json

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtTest import QTest

from electronstudio.hmi import model as M
from electronstudio.hmi.cases import CASES
from electronstudio.io.link import hub
from electronstudio.io.virtual import DEVICES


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


@pytest.fixture
def page(win, qapp):
    p = win.open_page("hmi")
    p.load(M.new_project())
    qapp.processEvents()
    return p


def pt(cv, x, y) -> QPoint:
    return cv.mapFromScene(QPointF(x, y))


def drag(cv, a, b, mod=Qt.KeyboardModifier.NoModifier):
    v = cv.viewport()
    QTest.mousePress(v, Qt.MouseButton.LeftButton, mod, pt(cv, *a))
    QTest.mouseMove(v, pt(cv, (a[0] + b[0]) / 2, (a[1] + b[1]) / 2))
    QTest.mouseMove(v, pt(cv, *b))
    QTest.mouseRelease(v, Qt.MouseButton.LeftButton, mod, pt(cv, *b))


def test_commands_and_text():
    assert M.fmt_cmd("SP={v:.1f}", 12.34) == "SP=12.3"
    with pytest.raises(ValueError):
        M.fmt_cmd("SP={x}", 1)


def test_validate_rejects_garbage(tmp_path):
    for bad in ([], {"items": 3}, {"items": [{"type": "nope"}]}):
        with pytest.raises(ValueError):
            M.validate(bad)
    f = tmp_path / "a.eshmi"
    f.write_text("{not json")
    with pytest.raises(ValueError):
        M.load(str(f))


def test_edit_operations(page, qtbot):
    cv = page.cv
    a = cv.add_item("num", QPointF(103, 98))
    assert (a.d["x"], a.d["y"]) == (100, 100)                          # 网格吸附
    w, h = a.d["w"], a.d["h"]
    drag(cv, (100 + w / 2, 100 + h / 2), (100 + w / 2 + 52, 100 + h / 2 + 31))
    assert (a.d["x"], a.d["y"]) == (150, 130)
    drag(cv, (150 + w, 130 + h), (150 + w + 40, 130 + h + 20))         # 右下角缩放
    assert (a.d["w"], a.d["h"]) == (w + 40, h + 20)
    cv.undo()
    assert (cv.items_[0].d["w"], cv.items_[0].d["h"]) == (w, h)
    cv.undo()
    assert cv.items_[0].d["x"] == 100
    cv.redo()
    assert cv.items_[0].d["x"] == 150
    cv.select_all()
    cv.duplicate()
    assert len(cv.items_) == 2 and cv.items_[1].d["x"] == 170 and cv.items_[1].isSelected() and not cv.items_[0].isSelected()
    cv.copy()
    cv.paste()
    assert len(cv.items_) == 3
    cv.select_all()
    cv.align("left")
    assert len({i.d["x"] for i in cv.items_}) == 1
    cv.delete()
    assert not cv.items_ and not cv.d["items"]
    cv.undo()
    assert len(cv.items_) == 3 and page.dirty
    cv.sc.clearSelection()
    drag(cv, (5, 5), (cv.d["width"] - 5, cv.d["height"] - 5))           # 框选
    assert len(cv.selection()) == 3


def test_all_types_paint_and_edit(page, qapp):
    cv = page.cv
    for k in M.TYPES:
        i = cv.add_item(k)
        assert page._sig == (id(i),)
        qapp.processEvents()
    im = cv.image(1)
    assert im.width() == cv.d["width"] and not im.isNull()
    d = json.loads(json.dumps(cv.d))
    assert M.validate(d)["items"] == cv.d["items"]


def test_property_edit(page):
    cv = page.cv
    i = cv.add_item("gauge")
    e = page._editor(next(p for p in M.TYPES["gauge"][3] if p.key == "hi"), [i])
    e.setValue(250)
    assert i.p["hi"] == 250
    e.setValue(-5)                                                     # 最大值小于最小值不生效
    assert i.p["hi"] == 250 and "最小值" in page.l_msg.text()


def test_save_load(page, tmp_path):
    page.cv.add_item("slider")
    f = str(tmp_path / "x.eshmi")
    page.save(f=f)
    assert not page.dirty
    page.load(M.new_project())
    page.open(f)
    assert page.cv.d["items"][0]["type"] == "slider"


@pytest.mark.parametrize("name", CASES)
def test_case_runs_on_virtual_device(page, qtbot, name):
    d = CASES[name]()
    assert M.validate(d)["items"]
    assert d["device"] in DEVICES
    page.open_case(name, True)
    page.run_virtual()
    cv = page.cv
    used = {i.p["var"] for i in cv.items_ if i.p.get("var")} | {n for i in cv.items_ for n in M.names(i.p.get("vars", ""))}
    try:
        qtbot.waitUntil(lambda: used <= set(cv.data.s), timeout=4000)   # 绑定的变量设备都会上报
        for i in cv.items_:
            r = (i.d["x"], i.d["y"], i.d["x"] + i.d["w"], i.d["y"] + i.d["h"])
            assert r[0] >= 0 and r[1] >= 0 and r[2] <= cv.d["width"] and r[3] <= cv.d["height"]
        assert not page.badge.isHidden() and "模拟" in page.badge.text()
    finally:
        page.toggle()
    assert not cv.running


def test_run_mode_controls(page, qtbot, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    asked = []
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: asked.append(a[2]) or QMessageBox.StandardButton.Yes)
    page.open_case("直流电机控制", True)
    page.run_virtual()
    cv = page.cv
    sent = []
    cv.sent.connect(sent.append)
    v = cv.viewport()
    btn = {i.p["title"]: i for i in cv.items_ if i.kind == "button"}
    b = btn["启动"].d
    QTest.mouseClick(v, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, pt(cv, b["x"] + 20, b["y"] + 20))
    assert sent == ["RUN=1"] and len(asked) == 1                       # 启动按钮需要确认
    s = next(i for i in cv.items_ if i.kind == "slider")
    x, y, w, h = (s.d[k] for k in "xywh")
    drag(cv, (x + 16, y + h * .7), (x + w / 2, y + h * .7))
    lo, hi = s.p["lo"], s.p["hi"]
    assert s.user == pytest.approx((lo + hi) / 2, abs=(hi - lo) * .02) and sent[-1] == M.fmt_cmd(s.p["cmd"], s.user)
    qtbot.waitUntil(lambda: (cv.data.get("pv") or 0) > s.user * .8, timeout=5000)
    assert cv.items_[0].d == cv.items_[0].d
    page.toggle()


def test_real_device_blocked_until_allowed(page):
    class C:
        is_open, is_sim, tx = True, False, []

        def send(self, b):
            self.tx.append(b)
            return True
    c = C()
    cv = page.cv
    old = cv.conn
    cv.conn, cv.allow = c, False
    assert not cv.command("RUN=1") and not c.tx and "未启用" in page.l_msg.text()
    cv.allow = True
    assert cv.command("RUN=1") and c.tx == [b"RUN=1\n"]
    c.is_open = False
    assert not cv.command("RUN=1") and "未连接" in page.l_msg.text()
    cv.conn, cv.allow = old, False


def test_stale_data_not_shown():
    import numpy as np
    from electronstudio.io.parsers import Batch
    d = M.DataStore(.05)
    d.feed([Batch(("a",), np.array([[1., 2.]]))])
    assert d.get("a") == 2
    import time
    time.sleep(.08)
    assert d.get("a") is None


# ---- PID 页面 ----
def test_pid_page_sim_and_compare(win, qtbot, tmp_path):
    p = win.open_page("pid")
    p.clear_runs()
    p.mode.setCurrentIndex(0)
    for k in range(p.w_plant.count()):
        p.live = None
        p.w_plant.setCurrentIndex(k)
        p._changed()
        qtbot.waitUntil(lambda: p.live is not None and p.live["name"] == p.w_plant.currentText(), timeout=4000)
        p.add_run()
    assert p.tbl.rowCount() == 4 and all(r["src"] == "sim" for r in p.runs)
    f = tmp_path / "c.csv"
    p.export(str(f))
    assert "模型仿真" in f.read_text("utf-8-sig")
    d = p.dump()
    p.clear_runs()
    p.restore(json.loads(json.dumps(d)))
    assert len(p.runs) == 4
    p.save_scheme("T1")
    from electronstudio.core.db import db
    b = db().list("pid")[0]["body"]
    p.set_pid(9, 9, 9)
    p.load_scheme(b)
    assert p.w_kp.value() == b["kp"]
    p.clear_runs()


def test_pid_page_device(win, qtbot):
    p = win.open_page("pid")
    p.clear_runs()
    p.mode.setCurrentIndex(1)
    c = hub().ensure_virtual("motor")
    p.w_conn.set_conn(c)
    p._bind(c)
    qtbot.waitUntil(lambda: "pv" in p.ses.last, timeout=4000)
    qtbot.wait(900)                                                    # 估计上报周期
    p.w_rec.setValue(1.5)
    p.set_pid(.08, .35, 0, 1200)
    p.start()
    qtbot.waitUntil(lambda: len(p.runs) == 1, timeout=6000)
    r = p.runs[0]
    assert r["src"] == "vdev" and r["m"].rise_time == pytest.approx(.24, abs=.12)
    import numpy as np
    dt = np.diff(r["t"])
    assert dt.min() > .008 and dt.max() < .04                           # 50 Hz 时间戳平滑
    p.ses.stop()
    qtbot.waitUntil(lambda: p.ses.last["run"] == 0, timeout=3000)
    p.mode.setCurrentIndex(0)
