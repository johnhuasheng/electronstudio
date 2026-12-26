"""进制、IEEE 754、字节序、CRC、颜色、单位换算。"""
from __future__ import annotations

import colorsys
import math
import re
import struct

from ..io.parsers import crc_generic

DIGITS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"


# ---- 进制 ----
def parse_int(s: str, base: int) -> int:
    """按指定进制解析，允许空格、下划线分隔和 0x/0b/0o 前缀。"""
    t = re.sub(r"[\s_]", "", s).upper()
    neg = t.startswith("-")
    t = t.lstrip("+-")
    for p, b in (("0X", 16), ("0B", 2), ("0O", 8)):
        if t.startswith(p) and base == b:
            t = t[2:]
    if not t or any(c not in DIGITS[:base] for c in t):
        raise ValueError(f"不是有效的 {base} 进制数")
    v = int(t, base)
    return -v if neg else v


def to_base(v: int, base: int, group: int = 0) -> str:
    if v == 0:
        return "0"
    n, s = abs(v), ""
    while n:
        n, r = divmod(n, base)
        s = DIGITS[r] + s
    if group:
        k = -len(s) % group
        s = "0" * k + s
        s = " ".join(s[i:i + group] for i in range(0, len(s), group))
    return ("-" if v < 0 else "") + s


def wrap(v: int, bits: int) -> tuple[int, int]:
    """按位宽截断 → (无符号值, 补码有符号值)。"""
    u = v & ((1 << bits) - 1)
    return u, u - (1 << bits) if u >> (bits - 1) else u


# ---- IEEE 754 ----
FLOATS = {"半精度 16 位": ("e", 5, 10), "单精度 32 位": ("f", 8, 23), "双精度 64 位": ("d", 11, 52)}


def float_info(v: float, kind: str) -> dict:
    f, eb, mb = FLOATS[kind]
    try:
        b = struct.pack(">" + f, v)
    except OverflowError:
        b = struct.pack(">" + f, math.copysign(math.inf, v))
    return bits_info(int.from_bytes(b, "big"), kind, v)


def bits_info(raw: int, kind: str, want: float | None = None) -> dict:
    from decimal import Decimal
    f, eb, mb = FLOATS[kind]
    n = 1 + eb + mb
    if not 0 <= raw < 1 << n:
        raise ValueError(f"超出 {n} 位")
    v = struct.unpack(">" + f, raw.to_bytes(n // 8, "big"))[0]
    s, e, m = raw >> (n - 1), raw >> mb & ((1 << eb) - 1), raw & ((1 << mb) - 1)
    bias = (1 << (eb - 1)) - 1
    if e == (1 << eb) - 1:
        cls, exact = ("无穷大" if m == 0 else "非数 NaN"), "—"
    else:
        cls = "零" if e == m == 0 else "非规格化数" if e == 0 else "规格化数"
        exact = str(Decimal(v))
    b = raw.to_bytes(n // 8, "big")
    r = {"value": v, "raw": raw, "sign": s, "exp": e, "man": m, "bias": bias, "eb": eb, "mb": mb, "class": cls, "exact": exact,
         "hex": f"{raw:0{n // 4}X}", "be": b.hex(" ").upper(), "le": b[::-1].hex(" ").upper()}
    if want is not None and math.isfinite(want) and math.isfinite(v):
        r["err"] = v - want
    return r


# ---- 字节序 ----
def reorder(b: bytes, order: str) -> bytes:
    """order：ABCD 原样，DCBA 全反，BADC 字内交换，CDAB 字间交换。"""
    if order == "ABCD":
        return b
    if order == "DCBA":
        return b[::-1]
    if len(b) % 2:
        raise ValueError("字节数必须为偶数")
    w = [b[i:i + 2] for i in range(0, len(b), 2)]
    if order == "BADC":
        return b"".join(x[::-1] for x in w)
    return b"".join(w[::-1])


def interpret(b: bytes) -> list[tuple[str, str]]:
    """把字节按大端解释为各种类型。"""
    r = []
    f = {1: ["B", "b"], 2: ["H", "h", "e"], 4: ["I", "i", "f"], 8: ["Q", "q", "d"]}.get(len(b), [])
    nm = {"B": "uint8", "b": "int8", "H": "uint16", "h": "int16", "e": "float16", "I": "uint32", "i": "int32", "f": "float32", "Q": "uint64", "q": "int64", "d": "float64"}
    for c in f:
        v = struct.unpack(">" + c, b)[0]
        r.append((nm[c], f"{v:.9g}" if isinstance(v, float) else str(v)))
    return r


# ---- CRC ----
CRCS: dict[str, tuple[int, int, int, bool, bool, int]] = {          # 宽度, 多项式, 初值, 输入反转, 输出反转, 异或
    "CRC-8": (8, 0x07, 0, False, False, 0), "CRC-8/MAXIM（1-Wire）": (8, 0x31, 0, True, True, 0), "CRC-8/SMBUS": (8, 0x07, 0, False, False, 0),
    "CRC-8/SHT（Sensirion）": (8, 0x31, 0xFF, False, False, 0), "CRC-8/SAE-J1850": (8, 0x1D, 0xFF, False, False, 0xFF),
    "CRC-16/MODBUS": (16, 0x8005, 0xFFFF, True, True, 0), "CRC-16/CCITT-FALSE": (16, 0x1021, 0xFFFF, False, False, 0), "CRC-16/XMODEM": (16, 0x1021, 0, False, False, 0),
    "CRC-16/KERMIT": (16, 0x1021, 0, True, True, 0), "CRC-16/ARC（IBM）": (16, 0x8005, 0, True, True, 0), "CRC-16/USB": (16, 0x8005, 0xFFFF, True, True, 0xFFFF),
    "CRC-16/X-25": (16, 0x1021, 0xFFFF, True, True, 0xFFFF), "CRC-32（ZIP/以太网）": (32, 0x04C11DB7, 0xFFFFFFFF, True, True, 0xFFFFFFFF),
    "CRC-32/MPEG-2（STM32 硬件 CRC）": (32, 0x04C11DB7, 0xFFFFFFFF, False, False, 0),
}


def crc(data: bytes, p: tuple) -> int:
    return crc_generic(data, *p)


def crc_c_code(p: tuple) -> str:
    """生成逐位计算的 C 函数。"""
    w, poly, init, ri, ro, xo = p
    t = {8: "uint8_t", 16: "uint16_t", 32: "uint32_t"}[w]
    n = w // 4
    if ri and ro:                                      # 反射算法：右移
        rp = int(f"{poly:0{w}b}"[::-1], 2)
        ini = int(f"{init:0{w}b}"[::-1], 2)
        body = f"        crc ^= *data++;\n        for (int i = 0; i < 8; i++)\n            crc = (crc & 1) ? (crc >> 1) ^ 0x{rp:0{n}X} : crc >> 1;"
    elif not ri and not ro:
        ini = init
        top = 1 << (w - 1)
        body = (f"        crc ^= ({t})*data++{f' << {w - 8}' if w > 8 else ''};\n        for (int i = 0; i < 8; i++)\n"
                f"            crc = (crc & 0x{top:0{n}X}) ? ({t})((crc << 1) ^ 0x{poly:0{n}X}) : ({t})(crc << 1);")
    else:
        raise ValueError("输入与输出反转方式不同，暂不生成代码")
    return (f"#include <stdint.h>\n#include <stddef.h>\n\n{t} crc{w}(const uint8_t *data, size_t len)\n{{\n    {t} crc = 0x{ini:0{n}X};\n    while (len--) {{\n{body}\n    }}\n"
            f"    return crc{f' ^ 0x{xo:0{n}X}' if xo else ''};\n}}\n")


# ---- 颜色 ----
def colors(r: int, g: int, b: int) -> dict[str, str]:
    h, s, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
    hl, l, sl = colorsys.rgb_to_hls(r / 255, g / 255, b / 255)
    k = 1 - max(r, g, b) / 255
    cmy = [0 if k == 1 else (1 - x / 255 - k) / (1 - k) for x in (r, g, b)]
    p565 = (r >> 3) << 11 | (g >> 2) << 5 | b >> 3
    return {"HEX": f"#{r:02X}{g:02X}{b:02X}", "RGB": f"{r}, {g}, {b}", "HSV": f"{h * 360:.0f}°, {s * 100:.0f}%, {v * 100:.0f}%", "HSL": f"{hl * 360:.0f}°, {sl * 100:.0f}%, {l * 100:.0f}%",
            "CMYK": ", ".join(f"{x * 100:.0f}%" for x in (*cmy, k)), "RGB565": f"0x{p565:04X}", "RGB565（字节交换，SPI 屏常用）": f"0x{(p565 >> 8) | (p565 & 255) << 8:04X}",
            "RGB888": f"0x{r:02X}{g:02X}{b:02X}", "WS2812（GRB 顺序）": f"0x{g:02X}{r:02X}{b:02X}"}


def parse_color(s: str) -> tuple[int, int, int]:
    t = s.strip().upper()
    if m := re.fullmatch(r"(?:#|0X)?([0-9A-F]{6})", t):
        v = int(m.group(1), 16)
        return v >> 16, v >> 8 & 255, v & 255
    if m := re.fullmatch(r"(?:0X)?([0-9A-F]{4})", t):           # RGB565
        v = int(m.group(1), 16)
        r, g, b = v >> 11, v >> 5 & 63, v & 31
        return round(r * 255 / 31), round(g * 255 / 63), round(b * 255 / 31)
    if m := re.fullmatch(r"(\d+)[,\s]+(\d+)[,\s]+(\d+)", t):
        c = tuple(int(x) for x in m.groups())
        if max(c) <= 255:
            return c
    raise ValueError("支持 #RRGGBB、RGB565（4 位十六进制）和 “R, G, B”")


# ---- 单位换算：{类别: {单位: 换算到基准单位的系数}} ----
IN = 0.0254
UNITS: dict[str, dict[str, float]] = {
    "长度": {"m": 1, "km": 1e3, "cm": .01, "mm": 1e-3, "µm": 1e-6, "nm": 1e-9, "inch": IN, "mil": IN / 1000, "ft": 12 * IN, "yd": 36 * IN, "mile": 1609.344},
    "质量": {"kg": 1, "g": 1e-3, "mg": 1e-6, "t": 1e3, "lb": .45359237, "oz": .028349523125, "斤": .5, "两": .05},
    "力": {"N": 1, "kN": 1e3, "mN": 1e-3, "kgf": 9.80665, "gf": 9.80665e-3, "lbf": 4.4482216152605},
    "扭矩": {"N·m": 1, "mN·m": 1e-3, "kgf·cm": .0980665, "gf·cm": 9.80665e-5, "lbf·in": .1129848290276167, "ozf·in": .00706155181422604},
    "压力": {"Pa": 1, "hPa": 100, "kPa": 1e3, "MPa": 1e6, "bar": 1e5, "mbar": 100, "atm": 101325, "psi": 6894.757293168, "mmHg": 133.322387415, "mmH₂O": 9.80665, "kgf/cm²": 98066.5},
    "能量": {"J": 1, "kJ": 1e3, "Wh": 3600, "kWh": 3.6e6, "cal": 4.184, "kcal": 4184, "eV": 1.602176634e-19, "BTU": 1055.05585262},
    "功率": {"W": 1, "mW": 1e-3, "kW": 1e3, "MW": 1e6, "马力(公制)": 735.49875, "hp(英制)": 745.69987158227},
    "角度": {"°": 1, "rad": 180 / math.pi, "′": 1 / 60, "″": 1 / 3600, "转": 360, "gon": .9},
    "角速度": {"rad/s": 1, "r/min": math.pi / 30, "r/s": 2 * math.pi, "°/s": math.pi / 180},
    "速度": {"m/s": 1, "km/h": 1 / 3.6, "mph": .44704, "knot": 1852 / 3600, "ft/s": .3048},
    "时间": {"s": 1, "ms": 1e-3, "µs": 1e-6, "ns": 1e-9, "min": 60, "h": 3600, "天": 86400},
    "频率": {"Hz": 1, "kHz": 1e3, "MHz": 1e6, "GHz": 1e9, "r/min": 1 / 60},
    "电容": {"F": 1, "mF": 1e-3, "µF": 1e-6, "nF": 1e-9, "pF": 1e-12}, "电感": {"H": 1, "mH": 1e-3, "µH": 1e-6, "nH": 1e-9},
    "电荷": {"C": 1, "mAh": 3.6, "Ah": 3600, "µC": 1e-6}, "数据量": {"B": 1, "bit": .125, "KB(1000)": 1e3, "MB(1000²)": 1e6, "KiB(1024)": 1024, "MiB(1024²)": 1048576, "GiB(1024³)": 1073741824},
    "磁感应强度": {"T": 1, "mT": 1e-3, "Gs": 1e-4},
}
SPECIAL = {"温度": ["°C", "°F", "K"], "功率电平（50 Ω）": ["dBm", "W", "mW", "V 有效值", "dBV", "dBµV"]}


def _to(kind: str, v: float, u: str) -> float:
    if kind == "温度":
        return {"°C": v, "°F": (v - 32) / 1.8, "K": v - 273.15}[u]
    if u == "dBm":
        return 10 ** (v / 10) / 1e3
    if u in ("W", "mW"):
        return v * (1 if u == "W" else 1e-3)
    x = {"V 有效值": lambda: v, "dBV": lambda: 10 ** (v / 20), "dBµV": lambda: 10 ** (v / 20) * 1e-6}[u]()
    return x * x / 50


def _from(kind: str, b: float, u: str) -> float:
    if kind == "温度":
        return {"°C": b, "°F": b * 1.8 + 32, "K": b + 273.15}[u]
    if u in ("W", "mW"):
        return b / (1 if u == "W" else 1e-3)
    if b <= 0:
        return 0.0 if u == "V 有效值" else -math.inf
    x = math.sqrt(b * 50)
    return {"dBm": lambda: 10 * math.log10(b * 1e3), "V 有效值": lambda: x, "dBV": lambda: 20 * math.log10(x), "dBµV": lambda: 20 * math.log10(x * 1e6)}[u]()


def unit_list(kind: str) -> list[str]:
    return SPECIAL.get(kind) or list(UNITS[kind])


def convert(kind: str, v: float, a: str, b: str) -> float:
    if kind in SPECIAL:
        if kind == "温度" and _to(kind, v, a) < -273.15 - 1e-9:
            raise ValueError("低于绝对零度")
        return _from(kind, _to(kind, v, a), b)
    return v * UNITS[kind][a] / UNITS[kind][b]
