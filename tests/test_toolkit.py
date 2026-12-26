import math
import shutil
import subprocess
import zlib

import pytest

from electronstudio.toolkit import numeric as N
from electronstudio.toolkit.parts import TABLES
from electronstudio.toolkit.scicalc import SciCalc


def test_base():
    assert N.parse_int("0xFF", 16) == 255 and N.parse_int("1010 1010", 2) == 170 and N.parse_int("-17", 8) == -15
    assert N.to_base(255, 2, 4) == "1111 1111" and N.to_base(-10, 16) == "-A" and N.to_base(5, 2, 4) == "0101"
    assert N.wrap(-1, 16) == (65535, -1) and N.wrap(200, 8) == (200, -56)
    for s, b in (("2", 2), ("9", 8), ("G", 16), ("", 10)):
        with pytest.raises(ValueError):
            N.parse_int(s, b)


def test_ieee754():
    i = N.float_info(3.14, "单精度 32 位")
    assert i["hex"] == "4048F5C3" and i["exp"] == 128 and i["exact"].startswith("3.1400001049041748046875")
    assert N.bits_info(0x7F800000, "单精度 32 位")["class"] == "无穷大"
    assert N.bits_info(1, "单精度 32 位")["class"] == "非规格化数"
    assert N.float_info(1.0, "双精度 64 位")["hex"] == "3FF0000000000000"
    assert N.float_info(1e6, "半精度 16 位")["class"] == "无穷大"


def test_endian():
    b = bytes.fromhex("41 48 F5 C3")
    assert N.reorder(b, "DCBA").hex() == "c3f54841" and N.reorder(b, "BADC").hex() == "4841c3f5" and N.reorder(b, "CDAB").hex() == "f5c34148"
    assert dict(N.interpret(bytes.fromhex("4048F5C3")))["float32"] == "3.1400001"


CHECK = {"CRC-8": 0xF4, "CRC-8/MAXIM（1-Wire）": 0xA1, "CRC-8/SMBUS": 0xF4, "CRC-8/SHT（Sensirion）": 0xF7, "CRC-8/SAE-J1850": 0x4B, "CRC-16/MODBUS": 0x4B37, "CRC-16/CCITT-FALSE": 0x29B1,
         "CRC-16/XMODEM": 0x31C3, "CRC-16/KERMIT": 0x2189, "CRC-16/ARC（IBM）": 0xBB3D, "CRC-16/USB": 0xB4C8, "CRC-16/X-25": 0x906E, "CRC-32（ZIP/以太网）": 0xCBF43926, "CRC-32/MPEG-2（STM32 硬件 CRC）": 0x0376E6E7}


@pytest.mark.parametrize("n", list(N.CRCS))
def test_crc_check_values(n):
    assert N.crc(b"123456789", N.CRCS[n]) == CHECK[n]


@pytest.mark.skipif(not shutil.which("gcc"), reason="没有 gcc")
def test_crc_generated_c(tmp_path):
    src, main = "", ""
    for i, (n, p) in enumerate(N.CRCS.items()):
        src += N.crc_c_code(p).replace(f"crc{p[0]}(", f"f{i}(")
        main += f'printf("%lX\\n",(unsigned long)f{i}((const uint8_t*)"123456789",9));'
    (tmp_path / "a.c").write_text(f"#include <stdio.h>\n{src}int main(void){{{main}}}")
    subprocess.run(["gcc", "-Wall", "-Werror", "-o", tmp_path / "a", tmp_path / "a.c"], check=True)
    out = subprocess.run([tmp_path / "a"], capture_output=True, text=True).stdout.split()
    assert [int(x, 16) for x in out] == [CHECK[n] for n in N.CRCS]


def test_crc32_matches_zlib():
    d = bytes(range(256))
    assert N.crc(d, N.CRCS["CRC-32（ZIP/以太网）"]) == zlib.crc32(d)


def test_color():
    c = N.colors(255, 128, 0)
    assert c["RGB565"] == "0xFC00" and c["HSV"].startswith("30°") and c["WS2812（GRB 顺序）"] == "0x80FF00"
    assert N.parse_color("#FF8000") == (255, 128, 0) and N.parse_color("F800") == (255, 0, 0) and N.parse_color("1, 2, 3") == (1, 2, 3)
    with pytest.raises(ValueError):
        N.parse_color("300,0,0")


@pytest.mark.parametrize("k,v,a,b,r", [("长度", 1, "inch", "mm", 25.4), ("长度", 1000, "mil", "mm", 25.4), ("温度", 100, "°C", "°F", 212), ("温度", 0, "K", "°C", -273.15), ("扭矩", 1, "kgf·cm", "N·m", .0980665),
                                       ("功率电平（50 Ω）", 0, "dBm", "V 有效值", .2236068), ("功率电平（50 Ω）", 0, "dBm", "dBµV", 106.9897), ("压力", 1, "atm", "mmHg", 760), ("角速度", 60, "r/min", "rad/s", 2 * math.pi), ("速度", 36, "km/h", "m/s", 10)])
def test_units(k, v, a, b, r):
    assert N.convert(k, v, a, b) == pytest.approx(r, rel=1e-6)
    assert N.convert(k, r, b, a) == pytest.approx(v, rel=1e-6, abs=1e-6)


@pytest.mark.parametrize("s,r", [("1+2*3", "7"), ("2^10", "1024"), ("1/3+1/6", "0.5"), ("4.7k*2", "9400"), ("par(1k,1k)", "500"), ("5!", "120"), ("sqrt(2)", "sqrt(2) ≈ 1.41421356237"), ("db(10)", "20"), ("lg(1000)", "3"),
                                 ("solve(x^2 = 9, x)", "x = -3；x = 3"), ("diff(x^3, x)", "3*x^2"), ("integrate(x^2, x, 0, 3)", "9"), ("(1+2i)*i", None), ("sqrt(-4)", "0 + 2i"), ("0.1+0.2", "0.3")])
def test_scicalc(s, r):
    if r is None:
        with pytest.raises(ValueError):          # 不支持省略乘号
            SciCalc().eval(s)
    else:
        assert SciCalc().eval(s)[1] == r


def test_scicalc_state_and_degrees():
    c = SciCalc()
    c.eval("a = 3.3")
    assert c.eval("a*2")[1] == "6.6" and c.eval("ans+1")[1] == "7.6"
    c.degrees = True
    assert c.eval("sin(30)")[1] == "0.5" and c.eval("atan(1)")[1] == "45"


@pytest.mark.parametrize("s", ["__import__('os')", "(1).__class__", "open('x')", "1/0", "[1,2]", "2^999999999", "1+", "lambda: 1", "99999!"])
def test_scicalc_rejects(s):
    with pytest.raises(ValueError):
        SciCalc().eval(s)


def test_part_tables():
    for h, rows in TABLES.values():
        assert all(len(r) == len(h) for r in rows)
    awg = {r[0]: r for r in TABLES["导线 AWG"][1]}
    assert awg["24"][1] == "0.511 mm" and awg["18"][2] == "0.823 mm²"
