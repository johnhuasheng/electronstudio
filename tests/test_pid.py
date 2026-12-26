"""PID 算法、被控对象、指标与联机保护。"""
import time

import numpy as np
import pytest

from electronstudio.control.pid import PID, PLANTS, PIDParams, Plant, simulate, step_metrics
from electronstudio.control.tune import cost, tune
from electronstudio.io.parsers import Batch


def test_pid_terms():
    big = dict(out_min=-1e9, out_max=1e9, d_filter=0)
    assert PID(PIDParams(2, 0, 0, **big), .1).step(5, 2) == 6
    c = PID(PIDParams(0, 3, 0, **big), .1)
    assert [round(c.step(1, 0), 9) for _ in range(3)] == [.3, .6, .9]
    c = PID(PIDParams(0, 0, .5, **big), .1)
    assert c.step(0, 0) == 0
    assert c.step(0, 1) == pytest.approx(-5)                         # −Kd·ΔPV/Ts
    assert PID(PIDParams(0, 0, .5, **big), .1).step(100, 0) == 0     # 设定值突变无微分冲击


def test_anti_windup():
    c = PID(PIDParams(1, 10, 0, 0, 100), .01)
    for _ in range(5000):
        assert c.step(1000, 0) == 100
    assert c.i <= 100
    assert c.step(0, 200) == 0                                       # 立即退出饱和


@pytest.mark.parametrize("key,f", [
    ("motor", lambda t: 30 * (1 - (.25 * np.exp(-t / .25) - .02 * np.exp(-t / .02)) / .23)),
    ("temp", lambda t: 25 + np.where(t > 3, 1.5 * (1 - np.exp(-(t - 3) / 60)), 0)),
    ("position", lambda t: 9 * (t - .08 * (1 - np.exp(-t / .08)))),
    ("second", lambda t: 1 - np.exp(-2.4 * t) * (np.cos(6 * .84 ** .5 * t) + .4 / .84 ** .5 * np.sin(6 * .84 ** .5 * t)))])
def test_plant_matches_analytic_step(key, f):
    ts = PLANTS[key].ts
    p = Plant(key, ts)
    y = [p.y] + [p.step(1.0) for _ in range(600)]
    np.testing.assert_allclose(y, f(np.arange(601) * ts), atol=1e-6 * max(1, max(y)))


def test_metrics_second_order():
    z, w = .4, 6.0
    t = np.arange(0, 6, .001)
    wd = w * (1 - z * z) ** .5
    y = 1 - np.exp(-z * w * t) * (np.cos(wd * t) + z / (1 - z * z) ** .5 * np.sin(wd * t))
    m = step_metrics(t, y, 1.0)
    assert m.overshoot == pytest.approx(100 * np.exp(-np.pi * z / (1 - z * z) ** .5), abs=.01)
    assert m.peak_time == pytest.approx(np.pi / wd, abs=.002)
    assert abs(m.steady_error) < 1e-4
    out = np.nonzero(np.abs(y - 1) > .02)[0][-1]
    assert m.settling_time == pytest.approx(t[out + 1])
    t1 = np.arange(0, 10, .001)
    m = step_metrics(t1, 1 - np.exp(-t1), 1.0)
    assert m.rise_time == pytest.approx(np.log(9), abs=1e-3) and m.settling_time == pytest.approx(np.log(50), abs=2e-3) and m.overshoot == 0
    down = step_metrics(t1, 5 + 3 * np.exp(-t1), 5.0)
    assert down.rise_time == pytest.approx(np.log(9), abs=1e-3)


def test_metrics_unavailable_not_faked():
    t = np.linspace(0, 1, 200)
    m = step_metrics(t, t * .5, 1.0)
    assert m.rise_time is None and m.settling_time is None and m.steady_error is None and len(m.notes) == 3
    assert step_metrics(t[:5], t[:5], 1).overshoot is None
    assert step_metrics(t, t * 0 + 1, 1).notes


@pytest.mark.parametrize("key", PLANTS)
def test_default_params_reach_setpoint(key):
    s = PLANTS[key]
    r = simulate(key, PIDParams(*s.pid, s.out_min, s.out_max), s.setpoint, s.duration, s.ts)
    m = step_metrics(r.t, r.pv, s.setpoint)
    assert m.settling_time is not None and abs(m.steady_error) < .02 * abs(s.setpoint - s.ambient), m
    assert r.out.min() >= s.out_min and r.out.max() <= s.out_max


def test_p_only_steady_state_error():
    """纯比例：稳态误差 = SP/(1+Kp·K)。"""
    r = simulate("motor", PIDParams(.1, 0, 0, -1e6, 1e6), 1000, 5, .001)
    assert r.pv[-1] == pytest.approx(1000 * 3 / 4, rel=1e-3)


@pytest.mark.parametrize("key", ["motor", "temp"])
def test_tune_improves(key):
    s = PLANTS[key]
    a = PIDParams(s.pid[0] * .3, s.pid[1] * .2, 0, s.out_min, s.out_max)
    b = tune(key, a, s.setpoint, s.duration, s.ts)
    ts = max(s.ts, s.duration / 600)
    assert cost(key, b, s.setpoint, s.duration, ts, 3) < cost(key, a, s.setpoint, s.duration, ts, 3)
    r = simulate(key, b, s.setpoint, s.duration, s.ts)
    assert step_metrics(r.t, r.pv, s.setpoint).overshoot < 10


# ---- 联机保护 ----
class Fake:
    """可控的假连接：记录发送内容。"""
    is_sim = False
    is_open = True

    def __init__(self):
        from PySide6.QtCore import QObject, Signal

        class S(QObject):
            samples = Signal(object)
            stateChanged = Signal(str)
        self._s = S()
        self.samples, self.stateChanged = self._s.samples, self._s.stateChanged
        self.tx = []

    def send(self, b):
        self.tx.append(b.decode().strip())
        return True

    def feed(self, pv=0.0, out=0.0, run=0.0):
        self.samples.emit([Batch(("sp", "pv", "out", "run"), np.array([[100.], [pv], [out], [run]]))])


@pytest.fixture
def ses(qapp):
    from electronstudio.control.session import PidSession
    s = PidSession()
    c = Fake()
    s.bind(c)
    s.alarms = []
    s.alarm.connect(s.alarms.append)
    yield s, c
    s.shutdown()


def test_session_requires_enable(ses):
    s, c = ses
    c.feed()
    for f in (lambda: s.start(1, 0, 0, 10), lambda: s.download(1, 0, 0), lambda: s.set_sp(1)):
        with pytest.raises(ValueError, match="尚未启用"):
            f()
    assert c.tx == []
    s.stop()
    assert c.tx == ["STOP"]                                          # 停止不受限制


def test_session_start_order_and_limits(ses):
    s, c = ses
    s.enabled = True
    with pytest.raises(ValueError, match="未收到测量值"):
        s.start(1, 0, 0, 10)
    c.feed()
    s.lim.out, s.lim.sp_hi = 40, 2000
    s.start(.5, .25, 0, 9999)
    assert c.tx == ["LIM=40", "KP=0.5", "KI=0.25", "KD=0", "SP=2000", "HB", "RUN=1"]
    s.proto.c_stop = ""
    with pytest.raises(ValueError, match="停止命令"):
        s.start(1, 0, 0, 10)
    s.proto.c_stop = "STOP"


def test_session_timeout_trips(ses, qtbot):
    s, c = ses
    s.enabled, s.lim.timeout = True, .4
    c.feed()
    s.start(1, 0, 0, 10)
    qtbot.waitUntil(lambda: bool(s.alarms), timeout=3000)
    assert "未收到数据" in s.alarms[0] and "STOP" in c.tx and not s.running
    assert "HB" in c.tx


@pytest.mark.parametrize("kw,msg", [(dict(pv=500), "超出允许范围"), (dict(out=80, run=1), "超过限幅"), (dict(run=0), "自行停机")])
def test_session_guards(ses, kw, msg):
    s, c = ses
    s.enabled = True
    s.lim.pv_hi, s.lim.out = 400, 50
    c.feed()
    s.start(1, 0, 0, 10)
    s.t_run -= 5
    c.feed(**kw)
    assert not s.running and msg in s.alarms[0]


def test_session_disconnect_disables(ses):
    s, c = ses
    s.enabled = True
    c.feed()
    s.start(1, 0, 0, 10)
    c.is_open = False
    c.stateChanged.emit("closed")
    assert not s.running and not s.enabled and "断开" in s.alarms[0]


def test_session_virtual_motor(qapp, qtbot):
    from electronstudio.control.session import PidSession
    from electronstudio.io.link import hub
    c = hub().ensure_virtual("motor")
    s = PidSession()
    s.bind(c)
    qtbot.waitUntil(lambda: "pv" in s.last, timeout=4000)
    s.start(.08, .35, 0, 1500)
    qtbot.wait(2500)
    t, pv, out, sp = s.segment()
    m = step_metrics(t, pv, sp, .05)
    assert sp == 1500 and pv[0] < 50 and m.rise_time and m.settling_time and abs(m.steady_error) < 20
    assert s.running                                                  # 心跳使设备保持运行
    s.tm.stop()
    al = []
    s.alarm.connect(al.append)
    qtbot.waitUntil(lambda: bool(al), timeout=4000)                    # 心跳消失后设备自停
    assert "自行停机" in al[0]
    s.shutdown()
    hub().remove(c) if hasattr(hub(), "remove") else c.close()
