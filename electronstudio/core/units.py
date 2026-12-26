"""工程单位：带词头的数值格式化与解析。"""
from __future__ import annotations

import math
import re

_PREFIX = [(1e12, "T"), (1e9, "G"), (1e6, "M"), (1e3, "k"), (1.0, ""), (1e-3, "m"),
           (1e-6, "µ"), (1e-9, "n"), (1e-12, "p"), (1e-15, "f")]
_PVAL = {"T": 1e12, "G": 1e9, "M": 1e6, "k": 1e3, "K": 1e3, "": 1.0, "m": 1e-3, "u": 1e-6,
         "µ": 1e-6, "μ": 1e-6, "n": 1e-9, "p": 1e-12, "f": 1e-15}
NO_PREFIX = {"", "%", "°", "°C", "dB", "‰", "r/min", "rpm", "倍", "g", "kg", "mm", "ppm", "LSB", "N", "Pa",
             "mil", "mil²", "个", "只", "线", "位"}


def fmt(v: float | None, unit: str = "", digits: int = 4, prefix: bool | None = None) -> str:
    """4.7e-6,'F' → '4.700 µF'。无效值显示 '—'。"""
    if v is None or not math.isfinite(v):
        return "—"
    if prefix is None:
        prefix = unit not in NO_PREFIX
    if v == 0:
        return f"0 {unit}".strip()
    if not prefix:
        a = abs(v)
        s = f"{v:.{digits}g}" if a < 10 ** digits and a >= 1e-3 else (
            f"{v:.0f}" if 1 <= a < 1e9 else f"{v:.{digits - 1}e}")
        return f"{s} {unit}".strip()
    a = abs(v)
    if unit.endswith("²"):                                 # 平方单位的词头也要平方：1 mm² = 1e-6 m²
        k, p = next(((k, p) for k, p in _PREFIX[4:8] if a >= k * k), (1e-9, "n"))
        x = v / k ** 2
        return f"{x:.{max(0, digits - len(str(int(abs(x)))))}f} {p}{unit}" if abs(x) < 1e6 else f"{v:.{digits - 1}e} {unit}"
    for i, (k, p) in enumerate(_PREFIX):
        if a >= k * (1 - 0.5 * 10 ** -digits):
            break
    x = v / k
    if abs(x) >= 1e4 or abs(x) < 1e-2:
        return f"{v:.{digits - 1}e} {unit}".strip()
    ip = len(str(int(abs(round(x, digits)))))
    return f"{x:.{max(0, digits - ip)}f} {p}{unit}".strip()


_num = re.compile(r"^\s*([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)\s*(.*?)\s*$")


def parse(text: str, unit: str = "") -> float:
    """'4.7k'、'100 nF'、'1e-3' → SI 数值；格式错误抛 ValueError。"""
    m = _num.match(text)
    if not m:
        raise ValueError(f"无法识别的数值：{text!r}")
    v, suf = float(m.group(1)), m.group(2)
    if suf == unit or suf == "":
        return v
    if unit and suf.endswith(unit):
        suf = suf[: -len(unit)].strip()
    if suf in _PVAL:
        return v * _PVAL[suf]
    raise ValueError(f"无法识别的单位：{suf!r}")


def seq125(lo_exp: int, hi_exp: int) -> list[float]:
    """1-2-5 序列（示波器档位）。"""
    return [float(f"{m}e{e}") for e in range(lo_exp, hi_exp + 1) for m in (1, 2, 5)]
