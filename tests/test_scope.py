"""示波器：测量准确性、可靠性判据、触发、历史。"""
import numpy as np
import pytest

from electronstudio.dsp.measure import measure, phase
from electronstudio.dsp.siggen import Signal, synth
from electronstudio.scope.engine import ScopeEngine
from electronstudio.scope.sources import StaticSource


def wave(fs=100_000, n=10_000, **k):
    return synth(Signal(**k), np.arange(n) / fs, np.random.default_rng(0))


def test_sine_against_theory():
    m = measure(wave(freq=1234.5, amp=2, offset=0.5), 1e5).values
    assert m["freq"] == pytest.approx(1234.5, rel=1e-4)
    assert m["period"] == pytest.approx(1 / 1234.5, rel=1e-4)
    assert m["mean"] == pytest.approx(0.5, abs=2e-3)
    assert m["acrms"] == pytest.approx(2 / 2 ** .5, rel=1e-3)
    assert m["rms"] == pytest.approx((0.25 + 2) ** .5, rel=1e-3)
    assert m["vpp"] == pytest.approx(4, rel=1e-3)
    assert m["duty"] == pytest.approx(50, abs=0.2)
    # 正弦 10%–90% 上升时间 = 2·asin(0.8)/(2πf)
    assert m["rise"] == pytest.approx(2 * np.arcsin(.8) / (2 * np.pi * 1234.5), rel=0.01)


@pytest.mark.parametrize("duty", [10, 30, 77.5])
def test_square_duty(duty):
    m = measure(wave(shape="square", freq=500, duty=duty, amp=1.65, offset=1.65), 1e5)
    assert m.values["duty"] == pytest.approx(duty, abs=0.5)
    assert m.values["top"] == pytest.approx(3.3, abs=0.02) and m.values["base"] == pytest.approx(0, abs=0.02)
    assert m.values["rms"] == pytest.approx(3.3 * (duty / 100) ** .5, rel=0.01)
    assert m.values["rise"] is None and "采样率" in m.why["rise"]        # 理想方波：不得伪造上升时间


def test_trapezoid_rise_fall():
    m = measure(wave(shape="pulse", freq=100, width=4e-3, edge=1e-3), 1e5).values
    assert m["rise"] == pytest.approx(0.8e-3, rel=0.01) and m["fall"] == pytest.approx(0.8e-3, rel=0.01)


def test_unreliable_is_unavailable():
    m = measure(wave(freq=33_000), 1e5)                   # 每周期 3 点
    assert m.values["freq"] is None and "采样不足" in m.why["freq"]
    m = measure(wave(freq=5), 1e5)                        # 半个周期
    assert m.values["freq"] is None
    m = measure(np.full(1000, 1.2), 1e5)
    assert m.values["freq"] is None and m.values["mean"] == pytest.approx(1.2)
    m = measure(np.random.default_rng(0).normal(size=20000), 1e5)
    assert m.values["freq"] is None and m.values["duty"] is None
    m = measure(wave(freq=1000), 1e5, time_ok=False)
    assert m.values["freq"] is None and m.values["rise"] is None and m.values["vpp"] == pytest.approx(2, rel=1e-3)
    m = measure(np.array([1.0]), 1e5)
    assert m.values["max"] is None


def test_noise_tolerance():
    m = measure(wave(freq=1000, amp=1, noise=0.05), 1e5).values
    assert m["freq"] == pytest.approx(1000, rel=2e-3)


@pytest.mark.parametrize("deg", [-120, -30, 0, 45, 90, 170])
def test_phase(deg):
    a, b = wave(freq=1010), wave(freq=1010, phase=deg, offset=3, amp=.2)
    ma, mb = measure(a, 1e5), measure(b, 1e5)
    p, _ = phase(a, b, 1e5, ma, mb)
    assert p == pytest.approx(deg, abs=0.3)
    c = wave(freq=1500)
    assert phase(a, c, 1e5, ma, measure(c, 1e5))[0] is None


def mk(x, fs=1e5, mode="normal", slope="rise", level=0.0, chunk=777, tdiv=1e-4, delay=0.0, single=False):
    e = ScopeEngine()
    e.configure(["a"], fs, 100_000, sim=True)
    e.set_source(StaticSource())
    e.trigger.mode, e.trigger.slope, e.trigger.level = mode, slope, level
    e.run(single=single)
    for i in range(0, len(x), chunk):
        e.append(x[None, i:i + chunk])
        e.tick(tdiv, delay)
    return e


@pytest.mark.parametrize("slope,sign", [("rise", 1), ("fall", -1)])
def test_trigger_position(slope, sign):
    e = mk(wave(freq=1000), slope=slope, level=0.5)
    f = e.frame
    assert f.triggered
    t, y = f.time(), f.data[0]
    i = np.searchsorted(t, 0)
    assert np.interp(0, t, y) == pytest.approx(0.5, abs=0.01)
    assert np.sign(y[i + 1] - y[i - 2]) == sign
    assert t[0] <= -5e-4 and t[-1] >= 5e-4                  # 预触发与后触发数据齐全


def test_single_catches_first_rare_pulse():
    x = np.zeros(80_000)
    x[30_000:30_020] = 3
    x[60_000:60_020] = 3
    e = mk(x, level=1.5, single=True, chunk=5000)
    assert e.state == "stop" and e.frame.anchor == pytest.approx(29_999.5, abs=1)


def test_normal_holds_and_auto_freeruns():
    e = mk(wave(freq=1000), level=5.0)
    assert e.frame is None and e.trig_count == 0
    e = mk(wave(freq=1000), level=5.0, mode="auto")
    e._last_disp -= 10
    f = e.tick(1e-4, 0)
    assert f is not None and not f.triggered


def test_history_bounded_and_view_after_stop():
    e = mk(wave(freq=1000, n=60_000))
    assert 10 < len(e.history) <= 200
    e.stop()
    n = e.ring.total
    e.append(np.zeros((1, 100)))
    assert e.ring.total == n                               # 冻结后不再写入
    v = e.view(1e-3, -5e-3)
    assert v.data.shape[1] >= 900


def test_scale_and_invert_affect_trigger():
    x = wave(freq=1000)
    e = ScopeEngine()
    e.configure(["a"], 1e5, 100_000)
    e.set_source(StaticSource())
    e.channels[0].scale, e.channels[0].bias, e.channels[0].invert = 2.0, 1.0, True
    e.trigger.mode, e.trigger.level = "normal", -1.5
    e.run()
    e.append(x[None])
    f = e.tick(1e-4, 0)
    y = e.channels[0].convert(f.data[0])
    i = np.searchsorted(f.time(), 0)
    assert np.interp(0, f.time(), y) == pytest.approx(-1.5, abs=.02) and y[i + 1] > y[i - 2]


def test_auto_setup():
    e = mk(wave(freq=1000, amp=1.6, offset=1.65), mode="auto")
    td, lv = e.auto_setup()
    assert 2 <= td * 10 * 1000 <= 8 and lv == pytest.approx(1.65, abs=.05) and e.channels[0].vdiv in (0.5, 1.0)


def test_memory_constant():
    e = mk(wave(freq=1000, n=1000))
    b = e.ring.nbytes
    for _ in range(200):
        e.append(np.zeros((1, 5000)))
        e.tick(1e-4, 0)
    assert e.ring.nbytes == b and len(e._pend) < 1000


@pytest.mark.parametrize("f", [20_500, 27_000, 31_000, 33_000, 40_000, 45_000, 49_000, 60_000, 95_000, 99_000])
def test_never_reports_false_frequency(f):
    """接近或超过奈奎斯特时，要么不可用；超奈奎斯特折叠到低频的情形仅由采样率提示负责。"""
    m = measure(wave(freq=f), 1e5)
    alias = abs(f - round(f / 1e5) * 1e5)
    if alias > 1e5 / 5:
        assert m.values["freq"] is None, m.values["freq"]
    else:
        assert m.values["freq"] == pytest.approx(alias, rel=1e-3)
