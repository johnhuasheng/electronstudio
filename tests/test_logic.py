import numpy as np
import pytest

from electronstudio.dsp import logic as L

FS = 10e6


def mk(init, seg, n):
    return L.Line.from_segments(init, seg, n)


def test_line_model():
    x = np.array([0, 0, 1, 1, 1, 0, 1, 0, 0])
    ln = L.Line.from_samples(x)
    assert np.array_equal(ln.samples(), x) and ln.rising().tolist() == [2, 6] and ln.falling().tolist() == [5, 7]
    assert np.array_equal(ln.invert().samples(), 1 - x)


@pytest.mark.parametrize("bits,par,stop", [(8, "N", 1), (8, "E", 1), (7, "O", 2), (8, "N", 1.5)])
@pytest.mark.parametrize("err", [0.98, 1.0, 1.02])
def test_uart(bits, par, stop, err):
    data = bytes(range(1 << min(bits, 7))) + (b"\xff\x00\x80" if bits == 8 else b"")
    s, e = L.gen_uart(data, FS, 115200 * err, 500, 0, bits, par, stop)
    a = L.decode_uart(mk(1, s, e + 100), FS, 115200, bits, par, stop)
    assert bytes(x.value for x in a) == data and all(x.kind == "data" for x in a)


def test_uart_errors_and_limits():
    s, e = L.gen_uart(b"\x55\xaa", FS, 9600, 100, parity="E")
    assert any(x.kind == "err" for x in L.decode_uart(mk(1, s, e), FS, 9600, 8, "O"))
    with pytest.raises(ValueError, match="采样率不足"):
        L.decode_uart(mk(1, s, e), 200e3, 115200)
    s, e = L.gen_uart(b"UUUU hello", FS, 57600, 100)
    assert L.guess_baud(mk(1, s, e), FS) == 57600


@pytest.mark.parametrize("mode", [0, 1, 2, 3])
def test_spi_modes(mode):
    s, e = L.gen_spi(b"\x9f\xa5\x00", b"\x01\x5a\xff", FS, 1e6, 100, mode)
    ln = {k: mk({"CS": 1, "CLK": mode >> 1}.get(k, 0), v, e + 50) for k, v in s.items()}
    r = L.decode_spi(ln["CLK"], ln["MOSI"], ln["MISO"], ln["CS"], mode)
    assert bytes(a.value for a in r["MOSI"]) == b"\x9f\xa5\x00" and bytes(a.value for a in r["MISO"]) == b"\x01\x5a\xff"


def test_i2c():
    c, d, e = L.gen_i2c(0x68, b"\x3b\xff\x00", FS, 400e3, 200, nack_last=True)
    a = L.decode_i2c(mk(1, c, e), mk(1, d, e))
    assert [x.text for x in a] == ["S", "0x68 写", "ACK", "3B", "ACK", "FF", "ACK", "00", "NACK", "P"]


@pytest.mark.parametrize("cid,ext", [(0x123, False), (0x000, False), (0x7FF, False), (0x18FF50E5, True), (0, True)])
@pytest.mark.parametrize("data", [b"", b"\x00" * 8, b"\xff" * 8, bytes([1, 2, 3])])
@pytest.mark.parametrize("err", [0.995, 1.005])
def test_can(cid, ext, data, err):
    s, e = L.gen_can(cid, data, FS, 500e3 * err, 300, ext)
    s2, e2 = L.gen_can(0x55, b"\xaa", FS, 500e3 * err, e + 50)
    a = L.decode_can(mk(1, s + s2, e2 + 100), FS, 500e3)
    assert not [x for x in a if x.kind == "err"], [x.text for x in a]
    ids = [x.value for x in a if x.kind == "addr"]
    assert ids == [cid, 0x55]
    assert bytes(x.value for x in a if x.kind == "data") == data + b"\xaa"
    assert [x.text for x in a].count("ACK") == 2


def test_can_crc_detects_error():
    s, e = L.gen_can(0x123, b"\x12\x34", FS, 500e3, 300)
    bad = [(t, v) for t, v in s]
    i = 28
    bad[i] = (bad[i][0], 1 - bad[i][1])
    assert any(x.kind == "err" for x in L.decode_can(mk(1, bad, e), FS, 500e3))


def test_pwm_and_pattern():
    d = L.demo()
    st = L.pwm_stats(d.lines[d.names.index("PWM")], d.fs)
    assert st["频率"] == pytest.approx(20e3, rel=1e-4) and st["占空比"] == pytest.approx(35, abs=.1)
    assert L.pwm_stats(L.Line(0, [5], 100), 1e6) is None
    cs, ck = d.names.index("SPI_CS"), d.names.index("SPI_CLK")
    t = L.find_pattern(d, {cs: "0", ck: "r"})
    assert d.lines[cs].level(t) == 0 and t in d.lines[ck].rising()
    assert L.find_pattern(d, {cs: "f"}, t) > t
    assert L.find_pattern(d, {}) is None


def test_analog_threshold():
    x = np.array([0, 1, 1.5, 2.5, 1.5, 1.0, .5, 3])
    assert L.from_analog(x, 2.0, 0.8).samples().tolist() == [0, 0, 0, 1, 1, 1, 0, 1]


def test_files(tmp_path):
    d = L.demo()
    L.save_csv(tmp_path / "a.csv", d)
    r = L.load_logic(tmp_path / "a.csv")
    assert r.simulated and r.names == d.names and all(np.array_equal(a.edges, b.edges) for a, b in zip(r.lines, d.lines))
    (tmp_path / "a.vcd").write_text("$timescale 100 ns $end\n$var wire 1 ! CLK $end\n$var wire 1 \" D $end\n$enddefinitions $end\n#0 0! 1\"\n#5 1!\n#9 0! 0\"\n#12\n")
    v = L.load_logic(tmp_path / "a.vcd")
    assert v.names == ["CLK", "D"] and v.fs == pytest.approx(1e7) and v.lines[0].edges.tolist() == [5, 9] and v.lines[1].init == 1
    raw = np.array([0, 1, 3, 2, 0], np.uint8).tobytes()
    (tmp_path / "a.bin").write_bytes(raw)
    b = L.load_logic(tmp_path / "a.bin", 1e6)
    assert b.lines[0].samples().tolist() == [0, 1, 1, 0, 0] and len(b.lines) == 8
    import zipfile
    with zipfile.ZipFile(tmp_path / "a.sr", "w") as z:
        z.writestr("version", "2")
        z.writestr("metadata", "[global]\nsigrok version=0.5\n[device 1]\ncapturefile=logic-1\ntotal probes=2\nsamplerate=24 MHz\nprobe1=SCL\nprobe2=SDA\nunitsize=1\n")
        z.writestr("logic-1-1", raw[:3])
        z.writestr("logic-1-2", raw[3:])
    s = L.load_logic(tmp_path / "a.sr")
    assert s.fs == 24e6 and s.names == ["SCL", "SDA"] and s.lines[1].samples().tolist() == [0, 0, 1, 1, 0]


def test_can_files(tmp_path):
    f = tmp_path / "a.log"
    f.write_text("(1436509052.249713) can0 123#11223344\n(1436509052.250000) can0 18FF50E5#0102\n(1.5) can0 7DF#R8\n")
    r = L.load_can(f)
    assert [x.id for x in r] == [0x123, 0x18FF50E5, 0x7DF] and r[0].data == b"\x11\x22\x33\x44" and r[1].ext and r[2].rtr and r[2].dlc == 8
    f.write_text("date Mon\nbase hex timestamps absolute\n   0.012345 1  123             Rx   d 8 01 02 03 04 05 06 07 08\n   0.02 1  18FF50E5x       Tx   d 2 AA BB\n")
    r = L.load_can(f)
    assert len(r) == 2 and r[0].data == bytes(range(1, 9)) and r[1].ext and r[1].direction == "Tx"
    f.write_text("time,id,dlc,data\n0.1,0x100,2,AA BB\n")
    assert L.load_can(f)[0].data == b"\xaa\xbb"
