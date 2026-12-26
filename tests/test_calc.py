"""计算器：已知结果、由原理图网表独立求解电路、公式排版。"""
import itertools
import math

import numpy as np
import pytest

from electronstudio.calc import BY_ID, CALCS, schematic
from electronstudio.calc.engine import nearest


def solve(cid, **p):
    return BY_ID[cid].solve(p)


def mna(sch, w=0.0, src=None, short=()):
    """由网表做改进节点法求解（复数）。运放按理想虚短处理，src 为 {元件或端子: 电压}。"""
    net = sch.netlist()
    nodes = sorted({v for v in net.values()} - {"GND"})
    ix = {n: i for i, n in enumerate(nodes)}
    n = len(nodes)
    rows, extra = [], []
    G = np.zeros((n, n), complex)
    for a in sch.parts:
        if a.kind in ("R", "C", "L"):
            p, q = net[a.name + ".1"], net[a.name + ".2"]
            assert a.val, a.name
            z = {"R": a.val, "C": 1 / (1j * w * a.val) if w else np.inf, "L": 1j * w * a.val if w else 1e-9}[a.kind]
            y = 0 if z == np.inf else 1 / z
            for m, k in ((p, q), (q, p)):
                if m != "GND":
                    G[ix[m], ix[m]] += y
                    if k != "GND":
                        G[ix[m], ix[k]] -= y
        elif a.kind in ("V", "AC"):
            extra.append((net[a.name + ".+"], net[a.name + ".-"], (src or {}).get(a.name, a.val), None))
        elif a.kind == "OPA":
            extra.append((net[a.name + ".+"], net[a.name + ".-"], 0.0, net[a.name + ".out"]))
    for name, v in (src or {}).items():
        if name in ix and name not in [a.name for a in sch.parts]:
            extra.append((name, "GND", v, None))
    m = n + len(extra)
    A, b = np.zeros((m, m), complex), np.zeros(m, complex)
    A[:n, :n] = G
    for k, (p, q, v, out) in enumerate(extra):
        for nd, s in ((p, 1), (q, -1)):
            if nd != "GND":
                A[n + k, ix[nd]] += s
                if out is None:
                    A[ix[nd], n + k] += s
        if out is not None:
            A[ix[out], n + k] += 1
        b[n + k] = v
    x = np.linalg.solve(A, b)
    r = {nd: x[ix[nd]] for nd in nodes}
    r["GND"] = 0
    r["_i"] = {k: x[n + k] for k in range(len(extra))}
    return r


def variants():
    for c in CALCS:
        ch = [i for i in c.inputs if i.kind == "choice" and i.key in ("mode", "load", "solve", "given", "layer", "n") and i.key != "tol"]
        for o in itertools.product(*[[(i.key, v) for _, v in i.items] for i in ch]):
            d = dict(o)
            if c.id in ("adc", "dac"):
                d["Nin"] = 40
            yield c.id, d


@pytest.mark.parametrize("cid,p", list(variants()), ids=lambda v: v if isinstance(v, str) else "-".join(map(str, v.values())))
def test_schematic_and_formula_render(cid, p):
    """每种工作方式都能算出结果，原理图无悬空/错接，公式能排版。"""
    from matplotlib.mathtext import MathTextParser
    c = BY_ID[cid]
    x = c.solve(p)
    assert x.steps or x.texts
    assert schematic(c, x).problems() == []
    m = MathTextParser("path")
    for s in x.steps:
        assert math.isfinite(s.value) and s.label
        for t in (s.formula, s.subst):
            m.parse(f"${t}$")
    for k in x.curves:
        for _, a, b in k.series:
            assert len(a) == len(b) and np.isfinite(np.asarray(a, float)).all() and np.isfinite(np.asarray(b, float)).all()


# ---- 网表求解与公式一致 ----
@pytest.mark.parametrize("p", [dict(), dict(RL=10e3), dict(Ui=9.0, R1=2e3, R2=1e3, RL=500.0)])
def test_divider_circuit(p):
    c = solve("divider", **p)
    v = mna(schematic(BY_ID["divider"], c))
    assert v["Uo"].real == pytest.approx(c["Uo"], rel=1e-9)
    assert abs(v["_i"][0]) == pytest.approx(c["I"], rel=1e-9)


def test_wheatstone_circuit():
    c = solve("wheatstone", R4=1234.0, R2=870.0)
    v = mna(schematic(BY_ID["wheatstone"], c))
    assert (v["A"] - v["B"]).real == pytest.approx(c["Uab"], rel=1e-9)
    b = solve("wheatstone", mode="bal", R1=1e3, R2=2e3, R3=330.0)
    assert b["R4"] == pytest.approx(660) and abs(b["Uab"]) < 1e-12


@pytest.mark.parametrize("cid,p,src", [("inv", dict(Ui=0.3), {"Ui": .3}), ("noninv", dict(Ui=0.7), {"Ui": .7}), ("diff", dict(U1=1.0, U2=1.3, R3=82e3), {"U1": 1.0, "U2": 1.3})])
def test_opamp_circuits(cid, p, src):
    c = solve(cid, **p)
    assert mna(schematic(BY_ID[cid], c), src=src)["Uo"].real == pytest.approx(c["Uo"], rel=1e-9)


@pytest.mark.parametrize("cid,p", [("integ", dict(f=300.0)), ("integ", dict(f=300.0, Rf=0.0)), ("deriv", dict(f=2e3)), ("deriv", dict(f=2e3, Rs=0.0))])
def test_integrator_differentiator_ac(cid, p):
    c = solve(cid, **p)
    v = mna(schematic(BY_ID[cid], c), w=2 * math.pi * c["f"], src={"Ui": 1.0})
    assert abs(v["Uo"]) == pytest.approx(c["G"], rel=1e-9)


@pytest.mark.parametrize("cid", ["rclp", "rchp"])
def test_rc_ac(cid):
    c = solve(cid, f=700.0, Ui=2.0)
    v = mna(schematic(BY_ID[cid], c), w=2 * math.pi * 700)
    assert abs(v["Uo"]) == pytest.approx(c["Uo"], rel=1e-9)
    assert math.degrees(np.angle(v["Uo"])) == pytest.approx(c["ph"], abs=1e-6)


def test_rlc_series_circuit():
    c = solve("rlc")
    i0 = abs(mna(schematic(BY_ID["rlc"], c), w=2 * math.pi * c["f0"], src={"Us": 1.0})["_i"][0])
    assert i0 == pytest.approx(1 / c["R"], rel=1e-6)
    for f in ("f1", "f2"):
        i = abs(mna(schematic(BY_ID["rlc"], c), w=2 * math.pi * c[f], src={"Us": 1.0})["_i"][0])
        assert i / i0 == pytest.approx(2 ** -.5, rel=1e-6)
    assert c["f2"] - c["f1"] == pytest.approx(c["BW"])


@pytest.mark.parametrize("cid,sym", [("res_sp", "R"), ("cap_sp", "C"), ("ind_sp", "L")])
def test_series_parallel_nets(cid, sym):
    s = schematic(BY_ID[cid], solve(cid, mode="s")).netlist()
    assert s[f"{sym}1.1"] == "A" and s[f"{sym}1.2"] == s[f"{sym}2.1"] and s[f"{sym}2.2"] == s[f"{sym}3.1"] and s[f"{sym}3.2"] == "B"
    p = schematic(BY_ID[cid], solve(cid, mode="p")).netlist()
    assert all({p[f"{sym}{i}.1"], p[f"{sym}{i}.2"]} == {"A", "B"} for i in (1, 2, 3))


# ---- 接线拓扑 ----
def net(cid, **p):
    return schematic(BY_ID[cid], solve(cid, **p)).netlist()


def test_dcdc_topology():
    b = net("buck")
    assert b["Q.D"] == b["Ui.+"] and b["Q.S"] == b["D.K"] == b["L.1"] and b["D.A"] == "GND" and b["L.2"] == b["C.1"] == b["RL.1"] == "Uo"
    b = net("boost")
    assert b["L.1"] == b["Ui.+"] and b["L.2"] == b["Q.D"] == b["D.A"] and b["Q.S"] == "GND" and b["D.K"] == b["C.1"] == "Uo"
    b = net("buckboost")
    assert b["Q.D"] == b["Ui.+"] and b["Q.S"] == b["L.1"] == b["D.K"] and b["L.2"] == "GND" and b["D.A"] == "−Uo"
    assert b["C.1"] == "GND" and b["C.2"] == "−Uo"          # 电容正极接地
    for k in ("buck", "boost", "buckboost"):
        assert net(k)["Q.G"] == "PWM"


@pytest.mark.parametrize("load", ["R", "L", "C"])
def test_single_phase_bridge(load):
    n = net("rect1", load=load, a=0.0)
    a, b = n["u2.+"], n["u2.-"]
    pos, neg = n["VD1.K"], n["VD4.A"]
    assert len({a, b, pos, neg}) == 4
    assert n["VD3.K"] == pos and n["VD2.A"] == neg
    assert n["VD1.A"] == n["VD4.K"] == a and n["VD3.A"] == n["VD2.K"] == b
    assert (n["Ld.1"] if load == "L" else n["Rd.1"]) == pos and n["Rd.2"] == neg
    if load == "C":
        assert n["C.1"] == pos and n["C.2"] == neg
    assert "VT1.A" in net("rect1", load="R", a=30.0)


def test_three_phase_bridge():
    n = net("rect3", a=30.0)
    for i, (t, b) in enumerate((("VT1", "VT4"), ("VT3", "VT6"), ("VT5", "VT2"))):
        ph = n["u" + "abc"[i] + ".+"]
        assert n[t + ".A"] == n[b + ".K"] == ph
    assert len({n["ua.+"], n["ub.+"], n["uc.+"], n["VT1.K"], n["VT4.A"], n["ua.-"]}) == 6
    assert n["VT1.K"] == n["VT3.K"] == n["VT5.K"] == n["Rd.1"] and n["VT4.A"] == n["VT6.A"] == n["VT2.A"] == n["Rd.2"]
    assert n["ua.-"] == n["ub.-"] == n["uc.-"]


def test_555_topology():
    n = net("ne555")
    assert n["RA.1"] == n["U1.VCC"] == n["U1.RST"] and n["RA.2"] == n["U1.DIS"] == n["RB.1"]
    assert n["RB.2"] == n["U1.THR"] == n["U1.TRI"] == n["C.1"] and n["C.2"] == n["U1.GND"] == "GND" and n["U1.OUT"] == "OUT"
    m = net("ne555", mode="m")
    assert m["U1.DIS"] == m["U1.THR"] == m["RA.2"] == m["C.1"] and m["U1.TRI"] == "触发" != m["C.1"]


def test_led_wheat_pwm_topology():
    n = net("led", Us=12.0, n=3)
    assert n["R.1"] == n["Us.+"] and n["R.2"] == n["D1.A"] and n["D1.K"] == n["D2.A"] and n["D3.K"] == "GND"
    n = net("pwmduty")
    assert n["RL.2"] == n["Q.D"] and n["Q.S"] == "GND" and n["RL.1"] == n["Us.+"]
    n = net("baud")
    assert n["U1.TX"] == n["U2.RXD"] != n["U1.RX"] == n["U2.TXD"] and n["U1.GND"] == n["U2.GND "] == "GND"


# ---- 已知数值 ----
def test_known_values():
    a = pytest.approx
    assert solve("ohm")["I"] == a(5e-3)
    assert solve("power")["P"] == a(6)
    assert solve("res_sp", vals="1k,1k", mode="p")["Req"] == a(500)
    assert solve("cap_sp", vals="100n 100n", mode="s")["Req"] == a(50e-9)
    assert solve("cap_sp", vals="100n 100n", mode="p")["Req"] == a(200e-9)
    assert solve("ind_sp", vals="10u,10u", mode="p")["Req"] == a(5e-6)
    c = solve("led")
    assert c["R"] == a(300) and c["Rs"] == 300
    assert solve("rclp", R=1e3, C=1e-6)["fc"] == a(159.1549, rel=1e-6)
    assert solve("rlc")["f0"] == a(503292.12, rel=1e-6)
    c = solve("ne555", RA=1e3, RB=10e3, C=1e-6)
    assert c["f"] == a(68.7, abs=.1) and c["D"] == a(52.38, abs=.01)
    assert solve("ne555", mode="m", RA=100e3, C=10e-6)["tw"] == a(1.0986, abs=1e-3)
    c = solve("buck", Ui=12.0, Uo=5.0, Io=2.0, r=30.0)
    assert c["D"] == a(5 / 12) and c["L"] == a(48.61e-6, rel=1e-3) and c["C"] == a(15e-6)
    assert solve("boost")["D"] == a(7 / 12)
    c = solve("pwmduty", tH=25e-6, tL=75e-6, UH=12.0)
    assert c["Uav"] == a(3) and c["Urms"] == a(6)
    assert solve("adc", Ui=1.65)["N"] == 2048
    assert solve("adc", Ui=3.3)["N"] == 4095
    assert solve("dac", Uo=3.3)["N"] == 4095
    c = solve("timer", ft=1.0)
    assert (c["PSC"] + 1) * (c["ARR"] + 1) == 72_000_000
    c = solve("pwmt", ft=20e3, Dt=35.0)
    assert (c["PSC"], c["ARR"], c["CCR"]) == (0, 3599, 1260) and c["D"] == a(35)
    c = solve("baud")
    assert c["K"] == 625 and "0x0271" in dict(c.texts)["BRR 寄存器"] and c["e"] == a(0, abs=1e-9)
    assert "0x0753" not in dict(solve("baud", baud=9600.0, clk=36e6).texts)["BRR 寄存器"]
    assert "0x0EA6" in dict(solve("baud", baud=9600.0, clk=36e6).texts)["BRR 寄存器"]
    c = solve("encoder", PPR=13, mul=4, g=30.0, Ts=.01, dN=52)
    assert c["n"] == a(200)
    c = solve("stepper", n=60.0, m=16)
    assert c["Nr"] == a(3200) and c["f"] == a(3200) and c["mm"] == a(2.5e-6)
    assert solve("copper", l=.1, w=1e-3, oz=1.0, T=20.0)["R"] == a(.04926, rel=1e-3)
    assert solve("trace", I=1.0, dT=10.0)["w"] == a(.30e-3, rel=.02)      # IPC-2221 常用值：1 A、10 °C、1 oz 外层约 0.3 mm
    assert solve("via", T=20.0)["R"] == a(1.724e-8 * 1.6e-3 / (math.pi * (175e-6 ** 2 - 150e-6 ** 2)))


@pytest.mark.parametrize("load,a", [("R", 0), ("R", 60), ("R", 120), ("L", 0), ("L", 45), ("L", 80)])
def test_rect1_average_matches_waveform(load, a):
    c = solve("rect1", load=load, a=float(a))
    t, y = c.curves[0].series[0][1:]
    assert np.mean(y) == pytest.approx(c["Ud"], abs=.01 * 198)


@pytest.mark.parametrize("load,a", [("R", 0), ("R", 45), ("R", 60), ("R", 90), ("L", 30), ("L", 75), ("L", 90)])
def test_rect3_average_matches_waveform(load, a):
    c = solve("rect3", load=load, a=float(a))
    y = c.curves[0].series[0][2]
    assert np.mean(y) == pytest.approx(c["Ud"], abs=.005 * 515)
    if a == 0:
        assert c["Ud"] == pytest.approx(514.6, abs=.2)
        assert y.max() == pytest.approx(math.sqrt(6) * 220, rel=1e-4)


def test_rect1_capacitor():
    c = solve("rect1", load="C", U2=12.0, R=100.0, C=2200e-6)
    assert c.step_num == pytest.approx(12 * 2 ** .5 - c["dU"] / 2, rel=.03)


def test_color_code():
    c = solve("color")                                              # 黄紫红金
    assert c["R"] == 4700 and c["Rmin"] == 4465
    assert solve("color", n=5, b1=1, b2=0, b3=0, mul=1, tol=1.0)["R"] == 1000
    assert solve("color", b1=2, b2=2, mul=-1)["R"] == pytest.approx(2.2)
    from electronstudio.calc.basic import color_bands
    for r in (0.47, 4.7, 47, 4700, 1e6, 22e6):
        b = color_bands(dict(mode="enc", R=r, tolv=5.0))
        assert len(b) == 4 and (10 * b[0] + b[1]) * 10.0 ** {10: -1, 11: -2}.get(b[2], b[2]) == pytest.approx(r)
    assert len(color_bands(dict(mode="enc", R=4990.0, tolv=1.0))) == 5
    with pytest.raises(ValueError):
        color_bands(dict(mode="enc", R=1234.0, tolv=1.0))


@pytest.mark.parametrize("code,r", [("472", 4700), ("100", 10), ("1001", 1000), ("4R7", 4.7), ("R047", .047), ("0R5", .5), ("01C", 10000), ("68X", 49.9), ("000", 0), ("30Z", .2)])
def test_smd(code, r):
    assert solve("smd", code=code)["R"] == pytest.approx(r)


@pytest.mark.parametrize("cid,p", [("led", dict(Us=1.5)), ("buck", dict(Uo=20.0)), ("boost", dict(Uo=3.0)), ("adc", dict(Ui=5.0)), ("ohm", dict(R=0.0)), ("res_sp", dict(vals="1k,abc")),
                                   ("smd", dict(code="XYZ")), ("rect3", dict(load="L", a=100.0)), ("baud", dict(baud=1e9)), ("res_sp", dict(vals="1k,0"))])
def test_bad_input_is_rejected(cid, p):
    with pytest.raises(ValueError):
        solve(cid, **p)


def test_standard_series():
    from electronstudio.calc.engine import E24, E96
    assert nearest(305, E24, "up") == 330 and nearest(300, E24, "up") == 300 and nearest(305, E24) == 300
    assert nearest(4980, E96) == 4990 and len(E96) == 96


def test_substitution_text():
    s = solve("divider").steps[0]
    assert s.formula == r"U_{o}=\dfrac{U_{i}\,R_{2}}{R_{1}+R_{2}}"
    assert s.subst == r"\dfrac{12\times 3300}{10000+3300}"
    s = solve("inv", Ui=-.5).steps[1]
    assert r"\left(-0.5\right)" in s.subst
