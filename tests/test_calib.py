"""标定算法：用可手算的数据与独立公式核对。"""
import math
import shutil

import numpy as np
import pytest
from scipy import stats

from electronstudio.calib import fileio
from electronstudio.calib.collect import reduce
from electronstudio.calib.core import DOWN, UP, Dataset, Options, analyze, c_code, cf, histogram, poly_tex, zero_drift
from electronstudio.calib.scale import Scale, ScaleConfig, raw_to_mv, two_point

COLS = [(UP, 1), (DOWN, 1), (UP, 2), (DOWN, 2)]


def ds(x, y, cols=COLS):
    return Dataset(x, cols, y)


def hand():
    """真值 y = 10 + 2x；正行程 −δ、反行程 +δ，第 2 循环整体 ±ε。"""
    x = np.arange(0, 101, 20.)
    b = 10 + 2 * x
    d = np.array([0, 1, 2, 2, 1, 0.])
    return x, np.c_[b - d - .1, b + d - .1, b - d + .1, b + d + .1]


def test_hand_values():
    x, y = hand()
    r = analyze(ds(x, y))
    assert r.coef == pytest.approx([10, 2]) and r["k"].value == pytest.approx(2) and r["b"].value == pytest.approx(10)
    assert r.yfs == pytest.approx(200)
    assert r["L"].value == pytest.approx(0, abs=1e-9)
    assert r["H"].value == pytest.approx(4 / 200 * 100)                     # |正−反| 最大为 4
    s = math.sqrt(.02)                                                       # 两次读数相差 0.2 → s = 0.2/√2
    assert r["R"].value == pytest.approx(2 * s / 200 * 100)
    assert r["T"].value == pytest.approx(math.hypot(2, 2 * s / 2))
    assert analyze(ds(x, y), Options(hyst_half=True))["H"].value == pytest.approx(1)
    assert analyze(ds(x, y), Options(cover="3"))["R"].value == pytest.approx(3 * s / 2)
    assert analyze(ds(x, y), Options(cover="t95"))["R"].value == pytest.approx(stats.t.ppf(.975, 12) * s / 2)
    assert analyze(ds(x, y), Options(rep="range"))["R"].value == pytest.approx(.1)


def test_least_squares_against_linregress():
    g = np.random.default_rng(1)
    x = np.linspace(0, 5000, 11)
    y = 84213 + 420 * x + g.normal(0, 300, (4, 11))
    r = analyze(ds(x, y.T))
    q = stats.linregress(np.tile(x, 4), y.ravel())
    assert r.coef == pytest.approx([q.intercept, q.slope], rel=1e-9)
    assert r.r2 == pytest.approx(q.rvalue ** 2, rel=1e-9)
    assert r.se == pytest.approx([q.intercept_stderr, q.stderr], rel=1e-6)
    assert r.see == pytest.approx(math.sqrt(((y.ravel() - q.intercept - q.slope * np.tile(x, 4)) ** 2).sum() / 42))


def test_nonlinearity_methods():
    x = np.linspace(0, 10, 11)
    y = 5 * x + .1 * x * (10 - x)                                           # 中点偏离端点直线 2.5
    r = analyze(Dataset(x, [(UP, 1)], y), Options(method="end"))
    assert r.coef == pytest.approx([0, 5]) and r["L"].value == pytest.approx(2.5 / 50 * 100)
    lsq = analyze(Dataset(x, [(UP, 1)], y))
    c = np.polyfit(x, y, 1)
    fs = c[0] * 10
    assert lsq["L"].value == pytest.approx(np.abs(y - np.polyval(c, x)).max() / fs * 100)
    p = analyze(Dataset(x, [(UP, 1)], y), Options(method="poly", degree=2))
    assert p.coef == pytest.approx([0, 6, -.1], abs=1e-9) and p["L"].value == pytest.approx(0, abs=1e-9) and p.r2 == pytest.approx(1)
    u = analyze(Dataset(x, [(UP, 1)], y), Options(method="end", fs="user", fs_value=100))
    assert u["L"].value == pytest.approx(2.5)


def test_missing_data_not_faked():
    x, y = hand()
    r = analyze(Dataset(x, [(UP, 1)], y[:, 0]))
    assert r["H"].value is None and r["R"].value is None and r["T"].value is None and r["H"].note
    r = analyze(Dataset(x, [(UP, 1), (UP, 2)], y[:, [0, 2]]))
    assert r["H"].value is None and r["R"].value is not None
    r = analyze(Dataset(x, [(UP, 1), (DOWN, 1)], y[:, :2]))
    assert r["R"].value is None and r["H"].value is not None
    with pytest.raises(ValueError):
        analyze(Dataset([1.], [(UP, 1)], [[2.]]))
    with pytest.raises(ValueError):
        analyze(Dataset([1., 2.], [(UP, 1)], [[2.], [3.]]), Options(method="poly", degree=3))
    with pytest.raises(ValueError):
        analyze(Dataset([1., 2.], [(UP, 1)], [[2.], [2.]]))
    two = analyze(Dataset([0., 1.], [(UP, 1)], [[0.], [1.]]))
    assert two.see is None


def test_nan_cells_and_order():
    x, y = hand()
    y = y.copy()
    y[2, 1] = np.nan
    a = analyze(ds(x, y))
    p = [5, 3, 1, 0, 2, 4]
    b = analyze(ds(x[p], y[p]))
    assert a.coef == pytest.approx(b.coef) and a["H"].value == pytest.approx(b["H"].value)
    c = analyze(ds(np.r_[x, np.nan], np.vstack([y, [1, 2, 3, 4]])))
    assert c.coef == pytest.approx(a.coef)


def test_drift_and_histogram():
    t = np.arange(0, 3600, 10.)
    r = zero_drift(t, 100 + t / 360, 1000)
    assert r["rate"] == pytest.approx(10) and r["pct"] == pytest.approx(1, abs=.02)
    r = zero_drift([0, 60, 120], [5, 6, 3], 100)
    assert r["max"] == -2 and r["pct"] == 2 and r["at"] == 120
    with pytest.raises(ValueError):
        zero_drift([0], [1], 1)
    g = np.random.default_rng(0).normal(0, 2, 400)
    h = histogram(g)
    assert h["count"].sum() == 400 and h["p"] > .01
    assert histogram(np.random.default_rng(0).exponential(1, 400))["p"] < .01


@pytest.mark.skipif(not shutil.which("gcc"), reason="需要 gcc")
def test_inverse_and_c_code(tmp_path):
    import subprocess
    x = np.linspace(0, 10, 11)
    for o, y in ((Options(), 84213 + 420 * x), (Options(method="poly", degree=3), 3 + 6 * x + .1 * x ** 2 + .01 * x ** 3)):
        r = analyze(Dataset(x, [(UP, 1)], y), o)
        assert r.inverse(y) == pytest.approx(x, abs=.05)
        src = tmp_path / "a.c"
        src.write_text('#include <stdio.h>\n' + c_code(r) + 'int main(){printf("%.6f",sensor_convert(%s));}' .replace("%s", cf(y[7])))
        subprocess.run(["gcc", "-Wall", "-Werror", "-o", str(tmp_path / "a"), str(src)], check=True)
        v = float(subprocess.run([str(tmp_path / "a")], capture_output=True, text=True).stdout)
        assert v == pytest.approx(float(r.inverse(y[7])), abs=2e-3)
    bad = analyze(Dataset(x, [(UP, 1)], (x - 5) ** 2 + x * .1), Options(method="poly", degree=2))
    assert bad.inv is None and bad.warns
    d = Dataset(x, [(UP, 1)], 2 * x, simulated=True)
    assert "模拟" in c_code(analyze(d))


def test_file_roundtrip(tmp_path):
    x, y = hand()
    d = ds(x, y)
    d.y[1, 1] = np.nan
    d.simulated = True
    for e in ("csv", "xlsx"):
        f = tmp_path / f"a.{e}"
        fileio.save(f, d, analyze(d))
        q, notes = fileio.load(f)
        assert q.cols == d.cols and q.simulated and q.xunit == "g" and q.yunit == "LSB" and not notes
        np.testing.assert_allclose(q.y, d.y)
    f = tmp_path / "b.csv"
    f.write_text("质量(kg),加载1,卸载1,加载2\n0,1,2,3\n1,4,5,6\n", "gb18030")
    q, _ = fileio.load(f)
    assert q.cols == [(UP, 1), (DOWN, 1), (UP, 2)] and q.xname == "质量" and q.xunit == "kg" and not q.simulated
    f.write_text("0,1\n1,4\n")
    assert fileio.load(f)[1]


def test_reduce_rejects_outlier():
    y = np.random.default_rng(0).normal(100, 1, 30)
    y[7] = 5000
    r = reduce(y)
    assert r.rejected == 1 and r.mean == pytest.approx(100, abs=1) and r.stable
    assert not reduce(np.linspace(0, 100, 30)).stable


def test_poly_tex():
    assert poly_tex(np.array([1, -2., 3])) == r"3\,x^{2} - 2\,x + 1"


def test_scale():
    s = Scale(ScaleConfig(division=.1))
    assert s.feed(1000).state == "uncal" and s.feed(1000).net is None
    z, k = two_point(84213, 84213 + 420 * 500, 500)
    s = Scale(ScaleConfig(zero=z, sens=k))
    for _ in range(20):
        w = s.feed(84213 + 42000)
    assert w.net == pytest.approx(100) and w.stable and w.state == "ok"
    s.set_tare()
    for i in range(12):
        w = s.feed(84213 + 84000 + (5000 if i == 8 else 0))                   # 单点毛刺不影响结果
    assert w.net == pytest.approx(100, abs=.1) and w.gross == pytest.approx(200, abs=.1)
    for _ in range(12):
        w = s.feed(84213 + 420 * 5200)
    assert w.state == "over"
    assert s.feed(8388607).state == "fault"
    with pytest.raises(ValueError):
        two_point(1000, 1010, 500)
    assert raw_to_mv(2 ** 23) == pytest.approx(19.53, abs=.01)


@pytest.mark.parametrize("o", [Options(), Options(method="end", fs="mean", hyst_half=True, rep="range"), Options(method="poly", fs="user", fs_value=1e9), Options(cover="t95")])
@pytest.mark.parametrize("k", [1, 1e-9, 1e9])
def test_formulas_render(qapp, o, k):
    from electronstudio.ui.mathview import tex_path
    x, y = hand()
    r = analyze(Dataset(x, COLS, y * k), o)
    for i in r.items:
        for t in (i.tex, i.calc):
            assert not t or not tex_path(t).isEmpty()
    tex_path(poly_tex(r.coef))
