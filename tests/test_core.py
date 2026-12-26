"""基础设施：环形缓冲、降采样、单位、解析器、触发。"""
import json
import struct

import numpy as np
import pytest

from electronstudio.core import units
from electronstudio.core.decimate import minmax
from electronstudio.core.ringbuffer import RingBuffer
from electronstudio.core.settings import Settings
from electronstudio.dsp.trigger import schmitt_edges
from electronstudio.io import parsers as P


def test_ring_wrap_and_absolute_index():
    r = RingBuffer(2, 100)
    x = np.arange(0, 1000)
    for i in range(0, 1000, 37):
        b = x[i:i + 37]
        r.append(np.stack([b, -b]))
    assert r.total == 1000 and r.oldest == 900 and len(r) == 100
    s, d = r.read(0, 5000)
    assert s == 900 and np.array_equal(d[0], x[900:]) and np.array_equal(d[1], -x[900:])
    s, d = r.read(950, 960)
    assert s == 950 and np.array_equal(d[0], x[950:960])
    r.append(np.stack([np.arange(500), np.arange(500)]))        # 单块大于容量
    assert np.array_equal(r.latest(100)[1][0], np.arange(400, 500))
    assert r.read(10, 5)[1].shape == (2, 0)


def test_minmax_keeps_narrow_pulse_and_is_stable():
    x = np.zeros(1_000_000, np.float32)
    x[123_457] = 5
    i, v = minmax(x, 0, 1000)
    assert v.max() == 5 and i[v.argmax()] == 123_457 and len(v) <= 2010
    assert np.all(np.diff(i) >= 0)
    y = np.random.default_rng(0).normal(size=100_000)
    a = dict(zip(*minmax(y, 0, 500)))
    b = dict(zip(*minmax(y[1000:], 1000, 500)))        # 起点不同，箱边界应一致
    k = sorted(set(a) & set(b))
    assert len(k) > 0.95 * len(b)


@pytest.mark.parametrize("v,u,s", [(4.7e-6, "F", "4.700 µF"), (1000, "Hz", "1.000 kHz"), (0, "V", "0 V"),
                                   (-0.0123, "V", "-12.30 mV"), (999.99999, "Hz", "1.000 kHz"), (50, "%", "50 %"),
                                   (float("nan"), "V", "—"), (None, "V", "—")])
def test_fmt(v, u, s):
    assert units.fmt(v, u) == s


@pytest.mark.parametrize("v,u,s", [(2.5525e-8, "m²", "25525 µm²"), (3e-6, "m²", "3.000 mm²"), (2.0, "m²", "2.000 m²"), (4e-14, "m²", "40000 nm²"), (42393.0, "mil²", "42393 mil²"), (1200, "个", "1200 个"), (1, "只", "1 只")])
def test_fmt_square_and_count_units(v, u, s):
    """平方单位的词头要平方；个数和密耳不加词头。"""
    assert units.fmt(v, u, 5 if u == "mil²" else 4) == s


def test_parse_units():
    assert units.parse("4.7k") == 4700
    assert units.parse("100 nF", "F") == pytest.approx(1e-7)
    assert units.parse("1e-3") == 1e-3
    with pytest.raises(ValueError):
        units.parse("abc")


def test_settings_recovers_from_corruption(tmp_path):
    f = tmp_path / "s.json"
    s = Settings(f)
    s.set("a", {"b": 1})
    assert Settings(f).get("a") == {"b": 1}
    f.write_text("{坏的", encoding="utf-8")
    assert Settings(f).get("a") is None


def test_schmitt_interp_and_noise():
    fs, f = 10_000, 50
    t = np.arange(10_000) / fs
    up, dn, _ = schmitt_edges(np.sin(2 * np.pi * f * t + 0.3), 0.0, 0.1)
    assert len(up) == 50 and np.allclose(np.diff(up), fs / f, atol=1e-3)
    assert up[0] / fs == pytest.approx((2 * np.pi - 0.3) / (2 * np.pi * f), abs=1e-6)
    noisy = np.sin(2 * np.pi * f * t) + np.random.default_rng(1).normal(0, .05, t.size)
    assert len(schmitt_edges(noisy, 0, 0.5)[0]) in (49, 50)


def test_schmitt_chunked_equals_whole():
    x = np.sin(np.arange(5000) * 0.05)
    whole = schmitt_edges(x, 0.2, 0.2)[0]
    st, got = 0, []
    for i in range(0, 5000, 333):
        a = max(0, i - 1)
        u, _, st = schmitt_edges(x[a:i + 333], 0.2, 0.2, st)
        got += list(u + a)
    assert np.allclose(got, whole)


def test_crc_check_values():
    d = b"123456789"
    assert P.crc16_modbus(d) == 0x4B37
    assert P.crc_generic(d, 16, 0x8005, 0xFFFF, True, True, 0) == 0x4B37
    assert P.crc_generic(d, 16, 0x1021, 0xFFFF, False, False, 0) == 0x29B1
    assert P.crc_generic(d, 32, 0x04C11DB7, 0xFFFFFFFF, True, True, 0xFFFFFFFF) == 0xCBF43926
    assert P.crc_generic(d, 8, 0x07, 0, False, False, 0) == 0xF4
    assert P.crc_generic(d, 5, 0x05, 0x1F, True, True, 0x1F) == 0x19     # CRC-5/USB


def test_hex_to_bytes():
    assert P.hex_to_bytes("AA 55 0x0d,A") == b"\xaa\x55\x0d\x0a"
    assert P.hex_to_bytes("aa550d") == b"\xaa\x55\x0d"
    for bad in ("AA 5G", "ABC"):
        with pytest.raises(ValueError):
            P.hex_to_bytes(bad)


def split_feed(p, raw, sizes=(1, 3, 7, 2, 11)):
    out, i, k = [], 0, 0
    while i < len(raw):
        n = sizes[k % len(sizes)]
        b = p.feed(raw[i:i + n])
        if b is not None:
            out.append(b.data)
        i, k = i + n, k + 1
    return np.concatenate(out, axis=1)


def test_csv_parser_split_header_and_bad_lines():
    p = P.FrameParser(P.ParserConfig("csv"))
    d = split_feed(p, "电压,电流\r\n1.5,-2\r\n垃圾,3\r\n# OK KP=1\r\n3e1,4\r\n".encode())
    assert d.tolist() == [[1.5, 30], [-2, 4]] and p.ok == 2 and p.bad == 1
    assert p._names == ["电压", "电流"]


def test_kv_and_json():
    p = P.FrameParser(P.ParserConfig("kv"))
    b = p.feed(b"raw:-123,net:4.5\nraw=7\n")
    assert b.names == ("raw", "net") and b.data[0].tolist() == [-123, 7] and np.isnan(b.data[1, 1])
    p = P.FrameParser(P.ParserConfig("json"))
    b = p.feed(json.dumps({"a": {"x": 1}, "v": [2, 3], "on": True}).encode() + b"\n{bad\n")
    assert b.names == ("a.x", "v1", "v2", "on") and b.data[:, 0].tolist() == [1, 2, 3, 1] and p.bad == 1


@pytest.mark.parametrize("ty,val", [("u8", 200), ("i8", -100), ("u16", 60000), ("i16", -30000), ("u24", 16000000),
                                    ("i24", -8000000), ("u32", 4000000000), ("i32", -2000000000), ("i64", -(2**50)), ("f32", 1.5), ("f64", -1e-9)])
@pytest.mark.parametrize("en", ["little", "big"])
def test_binary_types(ty, val, en):
    c = P.ParserConfig("framed", fields=[P.Field("a", ty, en), P.Field("b", "u8")], check="crc16_modbus", footer="0D 0A")
    fr = P.build_frame(c, np.array([[val], [7]], float))
    if ty == "i16":
        assert fr[2:4] == struct.pack("<h" if en == "little" else ">h", val)
    d = split_feed(P.FrameParser(c), b"\x00\xaa" + fr + fr)
    assert d[0].tolist() == [val, val] and d[1].tolist() == [7, 7]


def test_framed_rejects_corruption_and_resyncs():
    c = P.ParserConfig("framed", fields=[P.Field("a", "u16")], check="sum8", length_mode="u8", repeat=True)
    good = P.build_frame(c, np.array([[1, 2, 3]], float))
    bad = bytearray(good)
    bad[4] ^= 0xFF
    p = P.FrameParser(c)
    d = split_feed(p, good + bytes(bad) + good)
    assert d.tolist() == [[1, 2, 3, 1, 2, 3]] and p.bad >= 1


def test_delim_fixed_and_bounded_buffer():
    p = P.FrameParser(P.ParserConfig("delim", fields=[P.Field("a", "u16", "big")], delimiter="FF FF"))
    assert split_feed(p, b"\x01\x02\xff\xff\x03\x04\xff\xff").tolist() == [[258, 772]]
    p = P.FrameParser(P.ParserConfig("fixed", fields=[P.Field("a", "u8", scale=2, bias=1)]))
    assert p.feed(b"\x01\x02").data.tolist() == [[3, 5]]
    p = P.FrameParser(P.ParserConfig("csv"))
    for _ in range(100):
        p.feed(b"x" * 5000)
    assert len(p._buf) <= P.MAX_PENDING + 5000


def test_background_jobs_do_not_accumulate(qtbot):
    """每个任务的参数和结果在回调后必须释放（曾因信号闭包循环引用持续泄漏）。"""
    import gc
    import weakref

    import numpy as np

    from electronstudio.core.workers import LatestOnly, run_async
    refs, got, errs = [], [], []
    for _ in range(20):
        a = np.zeros(1000)
        refs.append(weakref.ref(a))
        run_async(lambda x: x.sum(), a, done=got.append)
        del a
    run_async(lambda: 1 / 0, fail=errs.append)
    qtbot.waitUntil(lambda: len(got) == 20 and len(errs) == 1, timeout=3000)
    gc.collect()
    assert sum(r() is not None for r in refs) <= 1 and errs[0].startswith("ZeroDivisionError")
    seen = []
    lo = LatestOnly(lambda k: k, seen.append)
    for k in range(50):
        lo.submit(k)
    qtbot.waitUntil(lambda: bool(seen) and seen[-1] == 49, timeout=3000)
    assert len(seen) == 2                       # 中间请求被合并
