import numpy as np
import pytest

from electronstudio.dsp.siggen import Signal, eval_expr, generate, one_period_codes, stm32_dac_source, synth, to_c_array
from electronstudio.dsp.spectrum import WINDOWS, alias_of, analyze_harmonics, spectrum, stft, welch, window_info
from electronstudio.embedded.stm32 import timer_for_rate

FS, N = 48000.0, 4800


def tone(f, a=1.0, p=0.0, n=N):
    return a * np.sin(2 * np.pi * f * np.arange(n) / FS + p)


@pytest.mark.parametrize("w", list(WINDOWS))
def test_on_bin_amplitude_independent_of_window(w):
    s = spectrum(tone(1000, 2.5) + 0.7, FS, w)
    assert s.amp[np.argmin(abs(s.f - 1000))] == pytest.approx(2.5, rel=1e-6)
    assert s.amp[0] == pytest.approx(0.7, rel=1e-3 if w != "boxcar" else 1e-9)
    assert s.df == 10


@pytest.mark.parametrize("w,cg,enbw", [("boxcar", 1, 1), ("hann", .5, 1.5), ("hamming", .54, 1.363), ("blackman", .42, 1.727), ("flattop", .2156, 3.770)])
def test_window_constants(w, cg, enbw):
    i = list(window_info(w).values())
    assert i[0] == pytest.approx(cg, rel=1e-3) and i[1] == pytest.approx(enbw, rel=1e-3)


@pytest.mark.parametrize("w", list(WINDOWS))
@pytest.mark.parametrize("two", [False, True])
def test_parseval(w, two):
    x = np.random.default_rng(0).normal(0, 0.3, 200_000)
    s = spectrum(x, FS, w, two_sided=two)
    assert s.psd.sum() * s.df == pytest.approx(0.09, rel=0.03)


def test_two_sided_symmetry_and_phase():
    s = spectrum(tone(1000, 2), FS, "boxcar", two_sided=True)
    for f in (-1000, 1000):
        assert s.amp[np.argmin(abs(s.f - f))] == pytest.approx(1, rel=1e-9)
    s = spectrum(np.cos(2 * np.pi * 1000 * np.arange(N) / FS + .5), FS, "boxcar")
    assert s.phase[100] == pytest.approx(np.degrees(.5), abs=1e-6) and np.isnan(s.phase[500])


@pytest.mark.parametrize("w", ["hann", "blackman", "hamming", "flattop"])
@pytest.mark.parametrize("f", [1000.0, 1003.7, 1234.56])
def test_thd_known(w, f):
    x = tone(f, 1) + tone(2 * f, .03) + tone(3 * f, .04, 1)
    r = analyze_harmonics(x, FS, w)
    assert r.ok and r.f0 == pytest.approx(f, abs=1e-3) and r.a0 == pytest.approx(1, rel=3e-3)
    assert r.thd == pytest.approx(5.0, rel=0.03)
    assert r.harmonics[1].amp == pytest.approx(.03, rel=.05)


def test_square_wave_thd():
    """方波前 9 次谐波 THD：sqrt(1/9+1/25+1/49+1/81)=42.88 %。用傅里叶级数合成以避免混叠。"""
    x = sum(tone(500 * k, 4 / np.pi / k) for k in (1, 3, 5, 7, 9))
    r = analyze_harmonics(x, FS, "hann", 9)
    assert r.thd == pytest.approx(100 * np.sqrt(sum(1 / k ** 2 for k in (3, 5, 7, 9))), rel=2e-3)


def test_snr_and_enob():
    rng = np.random.default_rng(3)
    n = 65536
    x = tone(997, 1, n=n) + rng.normal(0, 10 ** (-60 / 20) / 2 ** .5, n)
    r = analyze_harmonics(x, FS, "hann")
    assert r.snr == pytest.approx(60, abs=0.3)
    q = np.round(tone(997, 1, n=n) * 2 ** 11) / 2 ** 11             # 理想 12 位量化
    assert analyze_harmonics(q, FS, "hann").enob == pytest.approx(12, abs=0.15)


def test_harmonics_refuses_bad_input():
    assert not analyze_harmonics(np.random.default_rng(0).normal(size=8192), FS).ok
    assert not analyze_harmonics(np.ones(1000), FS).ok
    assert not analyze_harmonics(tone(15), FS).ok
    r = analyze_harmonics(tone(9000), FS, "hann")
    assert r.harmonics[2].amp is None and "奈奎斯特" in r.harmonics[2].note


def test_alias():
    assert alias_of(30_000, FS) == 18_000 and alias_of(50_000, FS) == 2000
    s = spectrum(tone(30_000), FS, "hann")
    assert s.f[s.amp.argmax()] == 18_000


def test_welch_and_stft():
    f, p, k = welch(np.random.default_rng(0).normal(0, 1, 100_000), FS, "hann", 1024)
    assert k > 100 and p[5:-5].mean() == pytest.approx(2 / FS, rel=0.02)
    x = synth(Signal("sweep", 1000, 1, f_end=11000, sweep_time=1.0), np.arange(48000) / FS)
    t, f, A = stft(x, FS, "hann", 512)
    k = np.argmin(abs(t - .5))
    assert f[A[:, k].argmax()] == pytest.approx(6000, abs=150) and A[:, k].max() == pytest.approx(1, rel=.2)


# ---- 信号发生器 ----
def test_shapes_basic():
    t = np.arange(1000) / 1000
    tri = synth(Signal("triangle", 1, 2), t)
    assert tri.max() == pytest.approx(2, abs=.01) and tri[0] == pytest.approx(0, abs=1e-9) and tri[250] == pytest.approx(2)
    pwm = synth(Signal("pwm", 10, 1.65, 1.65, duty=25), t)
    assert pwm.mean() == pytest.approx(3.3 * .25, rel=.01)
    saw = synth(Signal("saw", 1, 1), t)
    assert saw[0] == pytest.approx(0) and np.allclose(np.diff(saw[:499]), .002)
    x = synth(Signal("noise", amp=.5), np.zeros(100_000), np.random.default_rng(0))
    assert x.std() == pytest.approx(.5, rel=.02)


def test_expr_safe():
    t = np.linspace(0, 1, 5)
    assert np.allclose(eval_expr("2*sin(pi*t)^2 + (t>0.5)", {"t": t}), 2 * np.sin(np.pi * t) ** 2 + (t > .5))
    for bad in ("__import__('os')", "t.__class__", "[1]", "foo(t)", "lambda: 1", "sin", "'a'", "t if t else 1", "sin(t"):
        with pytest.raises(ValueError):
            eval_expr(bad, {"t": t})


def test_block_continuity():
    s = Signal("sine", 123.4)
    t = np.arange(1000) / 1e4
    assert np.array_equal(synth(s, t), np.concatenate([synth(s, t[:300]), synth(s, t[300:])]))


def test_dac_table():
    c, clip = one_period_codes(Signal("sine", 1000, 1.65, 1.65), 100, 12, 3.3)
    assert clip == 0 and c.max() == 4095 and c.min() == 0 and c[0] in (2047, 2048)
    assert one_period_codes(Signal("sine", 1000, 2, 1.65), 100, 12, 3.3)[1] > 0
    src, f = stm32_dac_source(c, 1000, 72e6, "wave", "测试")
    assert f == pytest.approx(1000) and "PSC=0，ARR=719" in src and "uint16_t wave[WAVE_LEN]" in src
    assert "1.0f" in to_c_array(np.array([1.0, .5]), "a", "x")


@pytest.mark.parametrize("clk,rate", [(72e6, 1e3), (72e6, 44100), (84e6, 1), (168e6, 0.05), (72e6, 7e6), (72e6, 1234.5)])
def test_timer(clk, rate):
    p, a, real = timer_for_rate(clk, rate)
    assert 0 <= p <= 65535 and 1 <= a <= 65535 and real == pytest.approx(clk / (p + 1) / (a + 1))
    assert abs(real - rate) / rate < 0.03
    if clk / rate == int(clk / rate) and rate == 1e3:
        assert (p, a) == (1, 35999) or real == rate


def test_generate_limits():
    with pytest.raises(ValueError):
        generate(Signal(), 1e9, 10)
    assert generate(Signal(), 1000, .5)[0].size == 500
