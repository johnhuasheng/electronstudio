"""逻辑分析：数据模型、协议解码、文件导入、测试信号合成。

数字信号以“初值 + 翻转时刻（采样序号）”存储，稀疏信号占用极小，解码和绘制都只处理边沿。
"""
from __future__ import annotations

import configparser
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np


class Line:
    __slots__ = ("init", "edges", "n")

    def __init__(self, init: int, edges, n: int):
        self.init, self.edges, self.n = int(init), np.asarray(edges, dtype=np.int64), int(n)

    @classmethod
    def from_samples(cls, x: np.ndarray) -> "Line":
        x = np.asarray(x).astype(np.int8)
        return cls(x[0] if x.size else 0, np.nonzero(np.diff(x))[0] + 1, x.size)

    @classmethod
    def from_segments(cls, init: int, seg: list[tuple[int, int]], n: int) -> "Line":
        """seg: [(时刻, 电平)]，去除无变化项。"""
        e, cur = [], init
        for t, v in seg:
            if v != cur:
                if e and e[-1] == t:         # 同一时刻来回翻转等于没有翻转
                    e.pop()
                else:
                    e.append(t)
                cur = v
        return cls(init, e, n)

    def at(self, t):
        return self.init ^ (np.searchsorted(self.edges, t, side="right") & 1)

    def level(self, t: float) -> int:
        return int(self.at(int(t)))

    def rising(self) -> np.ndarray:
        return self.edges[self.init::2]

    def falling(self) -> np.ndarray:
        return self.edges[1 - self.init::2]

    def invert(self) -> "Line":
        return Line(1 - self.init, self.edges, self.n)

    def samples(self) -> np.ndarray:
        return self.at(np.arange(self.n)).astype(np.uint8)


@dataclass
class LogicData:
    names: list[str]
    lines: list[Line]
    fs: float
    simulated: bool = False
    source: str = ""
    notes: list[str] = field(default_factory=list)

    @property
    def n(self) -> int:
        return max((ln.n for ln in self.lines), default=0)


@dataclass
class Ann:
    """一条解码标注。"""
    a: int
    b: int
    text: str
    kind: str = "data"         # data / addr / start / stop / ack / nack / err / info
    value: int | None = None


# ---------------------------------------------------------------- 解码
def guess_baud(ln: Line, fs: float) -> int | None:
    """由最短脉宽估计波特率，取最接近的标准值；偏差大于 5 % 时返回估计值本身。"""
    if ln.edges.size < 8:
        return None
    w = np.diff(ln.edges)
    m = np.sort(w)[: max(1, w.size // 10)]
    b = fs / float(np.median(m))
    std = [300, 600, 1200, 2400, 4800, 9600, 14400, 19200, 38400, 57600, 74880, 115200, 128000, 230400, 256000, 460800, 500000, 921600, 1000000,
           1500000, 2000000, 3000000]
    k = min(std, key=lambda s: abs(s - b))
    return k if abs(k - b) < 0.05 * k else int(round(b))


def decode_uart(ln: Line, fs: float, baud: float, bits: int = 8, parity: str = "N", stop: float = 1, invert: bool = False,
                msb: bool = False) -> list[Ann]:
    tb = fs / baud
    if tb < 3:
        raise ValueError(f"采样率不足：每位仅 {tb:.1f} 个采样点，UART 解码至少需要 3 点（建议 8 点以上）")
    if invert:
        ln = ln.invert()
    out, pos = [], 0
    fall = ln.falling()
    npar = parity != "N"
    total = 1 + bits + npar + stop
    while True:
        i = np.searchsorted(fall, pos)
        if i >= fall.size:
            break
        s = int(fall[i])
        if ln.level(s + tb / 2):                       # 毛刺，不是起始位
            pos = s + 1
            continue
        if s + (total - 0.5) * tb > ln.n:
            out.append(Ann(s, ln.n, "未完整", "info"))
            break
        bv = [ln.level(s + (1.5 + k) * tb) for k in range(bits)]
        v = sum(b << (bits - 1 - k if msb else k) for k, b in enumerate(bv))
        err = []
        if npar:
            p = ln.level(s + (1.5 + bits) * tb)
            want = {"E": sum(bv) & 1, "O": 1 - (sum(bv) & 1), "M": 1, "S": 0}[parity]
            if p != want:
                err.append("校验错")
        if not ln.level(s + (1.5 + bits + npar) * tb):
            err.append("帧错误")
        e = int(s + (1 + bits + npar + min(stop, 1)) * tb)
        ch = chr(v) if 32 <= v < 127 else ""
        out.append(Ann(s, e, (f"{v:02X}" + (f" '{ch}'" if ch else "")) + (" " + "/".join(err) if err else ""), "err" if err else "data", v))
        pos = int(s + (total - 0.5) * tb)              # 从停止位中点开始找下一个起始位，容忍波特率偏差
        if "帧错误" in err:
            r = ln.rising()
            j = np.searchsorted(r, pos)
            if j >= r.size:
                break
            pos = int(r[j])
    return out


def decode_spi(clk: Line, mosi: Line | None, miso: Line | None, cs: Line | None, mode: int = 0, bits: int = 8, lsb: bool = False,
               cs_high: bool = False) -> dict[str, list[Ann]]:
    """返回 {'MOSI': [...], 'MISO': [...]}。CPOL/CPHA 由 mode 0–3 给出。"""
    cpol, cpha = mode >> 1, mode & 1
    edges = clk.rising() if cpol == cpha else clk.falling()
    if edges.size > 1 and np.diff(clk.edges).min() < 2:
        raise ValueError("采样率不足：时钟半周期不到 2 个采样点")
    if cs is not None:
        c = cs if not cs_high else cs.invert()
        act = c.at(edges) == 0
        grp = np.searchsorted(c.edges, edges, side="right")
        edges, grp = edges[act], grp[act]
    else:
        grp = np.zeros(edges.size, int)
        if edges.size > 1:                             # 无片选：长时间空闲视为新一帧
            d = np.diff(edges)
            grp[1:] = np.cumsum(d > 4 * np.median(d))
    res: dict[str, list[Ann]] = {}
    for nm, ln in (("MOSI", mosi), ("MISO", miso)):
        if ln is None:
            continue
        out: list[Ann] = []
        v = ln.at(edges - 1)                           # 取采样沿前一点，避免数据与时钟同时跳变时误判
        for g in np.unique(grp):
            idx = np.nonzero(grp == g)[0]
            for k in range(0, idx.size, bits):
                j = idx[k:k + bits]
                half = int((edges[j[1]] - edges[j[0]]) / 2) if j.size > 1 else 1
                a, b = int(edges[j[0]] - half), int(edges[j[-1]] + half)
                if j.size < bits:
                    out.append(Ann(a, b, f"不足 {bits} 位（{j.size}）", "err"))
                    continue
                bv = v[j]
                val = int(sum(int(x) << (q if lsb else bits - 1 - q) for q, x in enumerate(bv)))
                out.append(Ann(a, b, f"{val:0{(bits + 3) // 4}X}", "data", val))
        res[nm] = out
    return res


def decode_i2c(scl: Line, sda: Line) -> list[Ann]:
    """I²C：起始、7 位地址、读写、应答、数据、停止。"""
    ev = [(int(t), "c") for t in scl.rising()]
    ev += [(int(t), "s") for t in sda.falling() if scl.level(t) and scl.level(t - 1)]
    ev += [(int(t), "p") for t in sda.rising() if scl.level(t) and scl.level(t - 1)]
    ev.sort()
    out: list[Ann] = []
    bits: list[tuple[int, int]] = []
    active = first = False
    w = int(np.median(np.diff(scl.edges))) if scl.edges.size > 2 else 1
    for t, k in ev:
        if k == "s":
            if active and len(bits) > 1:
                out.append(Ann(bits[0][0], t, "数据不完整", "err"))
            out.append(Ann(t, t + w, "Sr" if active else "S", "start"))
            bits, active, first = [], True, True
        elif k == "p":
            if active:
                if len(bits) > 1:
                    out.append(Ann(bits[0][0], t, "数据不完整", "err"))
                out.append(Ann(t, t + w, "P", "stop"))
            bits, active = [], False
        elif active:
            bits.append((t, sda.level(t)))
            if len(bits) == 9:
                v = 0
                for _, b in bits[:8]:
                    v = v << 1 | b
                a, b = bits[0][0] - w // 2, bits[7][0] + w
                if first:
                    out.append(Ann(a, b, f"0x{v >> 1:02X} {'读' if v & 1 else '写'}", "addr", v >> 1))
                else:
                    out.append(Ann(a, b, f"{v:02X}", "data", v))
                nak = bits[8][1]
                out.append(Ann(b, bits[8][0] + w, "NACK" if nak else "ACK", "nack" if nak else "ack", nak))
                bits, first = [], False
    return out


def can_crc15(bits: list[int]) -> int:
    c = 0
    for b in bits:
        n = b ^ (c >> 14)
        c = (c << 1) & 0x7FFF
        if n:
            c ^= 0x4599
    return c


def decode_can(ln: Line, fs: float, bitrate: float, sample_point: float = 0.75) -> list[Ann]:
    """CAN 2.0A/B 电平解码（RX 引脚，显性=0）：去填充、CRC 校验、应答检查。"""
    tb = fs / bitrate
    if tb < 4:
        raise ValueError(f"采样率不足：每位仅 {tb:.1f} 个采样点，CAN 解码至少需要 4 点")
    out: list[Ann] = []
    fall, pos = ln.falling(), 0
    alle = ln.edges
    while True:
        i = np.searchsorted(fall, pos)
        if i >= fall.size:
            break
        sof = int(fall[i])
        base, k = float(sof), 0                        # base：当前同步基准；k：基准后的位序号
        raw: list[tuple[int, int]] = []
        last, run, err = None, 0, ""
        bits: list[tuple[int, int]] = []               # 去填充后的 (值, 位起点)
        need, ext, dlc, rtr = 19, False, 0, 0          # 先读到能确定 IDE

        def nextbit():
            nonlocal base, k
            a = base + k * tb
            smp = a + sample_point * tb
            if smp >= ln.n:
                return None
            k += 1
            v = ln.level(smp)
            j = np.searchsorted(alle, smp)             # 在下一个跳变沿重新同步，容忍时钟偏差
            if j < alle.size and alle[j] < a + 1.5 * tb:
                base, k = float(alle[j]), 0
            return v, int(a)
        stuffed = True
        while len(bits) < need:
            r = nextbit()
            if r is None:
                err = "未完整"
                break
            v, a = r
            raw.append(r)
            if stuffed and run == 5:
                if v == last:
                    err = "填充错误"
                    break
                last, run = v, 1
                continue
            run = run + 1 if v == last else 1
            last = v
            bits.append((v, a))
            n = len(bits)
            if n == 14:
                ext = bits[13][0] == 1
                need = 39 if ext else 19
            if (not ext and n == 19) or (ext and n == 39):
                dlc = sum(b << (3 - q) for q, (b, _) in enumerate(bits[n - 4:n]))
                rtr = bits[32][0] if ext else bits[12][0]
                need = n + (0 if rtr else 8 * min(dlc, 8)) + 15
        val = lambda s, e: int("".join(str(b) for b, _ in bits[s:e]) or "0", 2)  # noqa: E731, B023
        if err:
            if err != "未完整" or len(bits) > 10:
                out.append(Ann(sof, int(raw[-1][1] + tb) if raw else sof + 1, err, "err"))
            pos = int((raw[-1][1] if raw else sof) + tb)
            r = ln.rising()                            # 等待总线恢复隐性后再找帧起始
            j = np.searchsorted(r, pos)
            if j >= r.size:
                break
            pos = int(r[j] + 6 * tb)
            continue
        h = 39 if ext else 19
        cid = (val(1, 12) << 18 | val(14, 32)) if ext else val(1, 12)
        nd = 0 if rtr else min(dlc, 8)
        out.append(Ann(sof, bits[h - 5][1], f"ID 0x{cid:0{8 if ext else 3}X}" + (" 扩展" if ext else "") + (" 远程帧" if rtr else ""), "addr", cid))
        out.append(Ann(bits[h - 4][1], int(bits[h - 1][1] + tb), f"DLC {dlc}", "info", dlc))
        for q in range(nd):
            s = h + 8 * q
            v = val(s, s + 8)
            out.append(Ann(bits[s][1], int(bits[s + 7][1] + tb), f"{v:02X}", "data", v))
        s = h + 8 * nd
        crc = val(s, s + 15)
        ok = crc == can_crc15([b for b, _ in bits[:s]])
        out.append(Ann(bits[s][1], int(bits[s + 14][1] + tb), f"CRC {crc:04X}" + ("" if ok else " 错误"), "ack" if ok else "err", crc))
        if run == 5:                                   # CRC 末尾可能还有一个填充位
            nextbit()
        nextbit()                                      # CRC 界定符
        r = nextbit()                                  # ACK 槽
        if r:
            out.append(Ann(r[1], int(r[1] + tb), "NACK" if r[0] else "ACK", "nack" if r[0] else "ack", r[0]))
        pos = int(base + (k + 8) * tb)                 # ACK 界定符 + EOF
    return out


def pwm_stats(ln: Line, fs: float) -> dict | None:
    """PWM 统计；不足 2 个完整周期返回 None。"""
    r, f = ln.rising(), ln.falling()
    if r.size < 3:
        return None
    per = np.diff(r)
    k = np.searchsorted(f, r[:-1])
    hi = f[k] - r[:-1]
    d = hi / per * 100
    return {"周期数": int(per.size), "频率": fs / per.mean(), "频率最小": fs / per.max(), "频率最大": fs / per.min(),
            "占空比": float(d.mean()), "占空比最小": float(d.min()), "占空比最大": float(d.max()), "高电平": hi.mean() / fs, "周期": per.mean() / fs,
            "分辨率": 100 / per.mean()}


def find_pattern(d: LogicData, cond: dict[int, str], start: int = 0) -> int | None:
    """数字触发：cond 为 {通道: '0'|'1'|'r'|'f'|'e'}，返回 start 之后首个满足全部条件的时刻。"""
    ed = [(c, k) for c, k in cond.items() if k in "rfe"]
    lv = [(c, int(k)) for c, k in cond.items() if k in "01"]
    if ed:
        c, k = ed[0]
        ln = d.lines[c]
        t = {"r": ln.rising, "f": ln.falling, "e": lambda: ln.edges}[k]()
        for c2, k2 in ed[1:]:
            ln = d.lines[c2]
            t = np.intersect1d(t, {"r": ln.rising, "f": ln.falling, "e": lambda: ln.edges}[k2]())  # noqa: B023
    elif lv:
        t = np.unique(np.concatenate([[start]] + [d.lines[c].edges for c, _ in lv]))
    else:
        return None
    t = t[t >= start]
    for c, v in lv:
        t = t[d.lines[c].at(t) == v]
    return int(t[0]) if t.size else None


def from_analog(x: np.ndarray, vih: float, vil: float) -> Line:
    """模拟量转电平：高于 vih 为 1，低于 vil 为 0，中间保持原状态。"""
    if vih < vil:
        raise ValueError("高电平阈值不能低于低电平阈值")
    s = np.zeros(x.size, np.int8)
    s[x >= vih] = 1
    s[x <= vil] = -1
    i = np.nonzero(s)[0]
    if i.size == 0:
        return Line(0, [], x.size)
    idx = np.maximum.accumulate(np.where(s != 0, np.arange(x.size), 0))
    y = s[idx]
    y[: i[0]] = s[i[0]]
    return Line.from_samples((y > 0).astype(np.int8))


# ---------------------------------------------------------------- 合成（测试与演示用）
def gen_uart(data: bytes, fs: float, baud: float, t0: int = 0, gap_bits: float = 0, bits: int = 8, parity: str = "N", stop: float = 1):
    """返回 ([(时刻, 电平)], 结束时刻)，空闲为高。"""
    tb, t, seg = fs / baud, float(t0), []
    for v in data:
        bv = [(v >> k) & 1 for k in range(bits)]
        fr = [0, *bv] + ([sum(bv) & 1] if parity == "E" else [1 - (sum(bv) & 1)] if parity == "O" else [])
        for b in fr:
            seg.append((round(t), b))
            t += tb
        seg.append((round(t), 1))
        t += (stop + gap_bits) * tb
    return seg, round(t)


def gen_spi(mosi: bytes, miso: bytes, fs: float, clk: float, t0: int = 0, mode: int = 0):
    """返回 {'CLK','MOSI','MISO','CS'} 段表与结束时刻。"""
    h = fs / clk / 2
    cpol, cpha = mode >> 1, mode & 1
    s = {"CS": [(t0, 0)], "CLK": [], "MOSI": [], "MISO": []}
    t = t0 + 2 * h
    for a, b in zip(mosi, miso):
        for k in range(7, -1, -1):
            x = t if cpha == 0 else t + h
            s["MOSI"].append((round(x), a >> k & 1))
            s["MISO"].append((round(x), b >> k & 1))
            s["CLK"] += [(round(t + h), 1 - cpol), (round(t + 2 * h), cpol)]
            t += 2 * h
        t += 2 * h
    s["CS"].append((round(t + h), 1))
    return s, round(t + 2 * h)


def gen_i2c(addr: int, data: bytes, fs: float, clk: float, t0: int = 0, read: bool = False, nack_last: bool = False):
    q = fs / clk / 4
    scl, sda = [], []
    t = float(t0)
    sda.append((round(t), 0))
    t += 2 * q
    scl.append((round(t), 0))
    by = [addr << 1 | read, *data]
    for i, v in enumerate(by):
        for b in [(v >> k) & 1 for k in range(7, -1, -1)] + [int(nack_last and i == len(by) - 1)]:
            sda.append((round(t + q), b))
            scl += [(round(t + 2 * q), 1), (round(t + 4 * q), 0)]
            t += 4 * q
    sda.append((round(t + q), 0))
    scl.append((round(t + 2 * q), 1))
    sda.append((round(t + 3 * q), 1))
    return scl, sda, round(t + 6 * q)


def gen_can(cid: int, data: bytes, fs: float, bitrate: float, t0: int = 0, ext: bool = False, ack: bool = True):
    b = [0]
    if ext:
        b += [cid >> k & 1 for k in range(28, 17, -1)] + [1, 1] + [cid >> k & 1 for k in range(17, -1, -1)] + [0, 0, 0]
    else:
        b += [cid >> k & 1 for k in range(10, -1, -1)] + [0, 0, 0]
    b += [len(data) >> k & 1 for k in range(3, -1, -1)]
    for v in data:
        b += [v >> k & 1 for k in range(7, -1, -1)]
    c = can_crc15(b)
    b += [c >> k & 1 for k in range(14, -1, -1)]
    st, run, last = [], 0, None
    for x in b:
        if run == 5:
            st.append(1 - last)
            last, run = 1 - last, 1
        run = run + 1 if x == last else 1
        last = x
        st.append(x)
    if run == 5:
        st.append(1 - last)
    st += [1, 0 if ack else 1, 1] + [1] * 7
    tb = fs / bitrate
    return [(round(t0 + i * tb), x) for i, x in enumerate(st)], round(t0 + (len(st) + 3) * tb)


def demo(fs: float = 10e6) -> LogicData:
    n = int(fs * 0.004)
    seg: dict[str, tuple[int, list]] = {k: (1, []) for k in ("UART_TX", "SPI_CS", "SPI_CLK", "SPI_MOSI", "SPI_MISO", "I2C_SCL", "I2C_SDA", "PWM", "CAN_RX")}
    seg["SPI_CLK"], seg["SPI_MOSI"], seg["SPI_MISO"], seg["PWM"] = (0, []), (0, []), (0, []), (0, [])
    seg["UART_TX"][1].extend(gen_uart(b"ElectronStudio OK\r\n", fs, 115200, int(100e-6 * fs), 1)[0])
    t = int(200e-6 * fs)
    for a, b in ((b"\x9f\x00\x00\x00", b"\x00\xef\x40\x18"), (b"\x03\x00\x10\x00\x00", b"\x00\x00\x00\x00\x5a")):
        s, e = gen_spi(a, b, fs, 1e6, t)
        for k, v in s.items():
            seg["SPI_" + k][1].extend(v)
        t = e + int(300e-6 * fs)
    t = int(150e-6 * fs)
    for ad, dt, rd in ((0x68, b"\x75", False), (0x68, b"\x68", True), (0x3C, b"\x00\xaf", False)):
        c, d, e = gen_i2c(ad, dt, fs, 400e3, t, rd, rd)
        seg["I2C_SCL"][1].extend(c)
        seg["I2C_SDA"][1].extend(d)
        t = e + int(150e-6 * fs)
    per = fs / 20e3
    for i in range(int(n / per)):
        seg["PWM"][1].extend([(round(i * per + 5), 1), (round(i * per + 5 + per * 0.35), 0)])
    t = int(120e-6 * fs)
    for cid, dt, ex in ((0x123, b"\x11\x22\x33\x44", False), (0x18FF50E5, bytes(range(8)), True)):
        s, e = gen_can(cid, dt, fs, 500e3, t, ex)
        seg["CAN_RX"][1].extend(s)
        t = e + int(200e-6 * fs)
    return LogicData(list(seg), [Line.from_segments(i, s, n) for i, s in seg.values()], fs, True, "软件合成的演示信号")


# ---------------------------------------------------------------- 文件
def load_logic(path: str | Path, fs: float = 0.0, channels: int = 8) -> LogicData:
    p = Path(path)
    ext = p.suffix.lower()
    if ext == ".vcd":
        return _load_vcd(p)
    if ext == ".sr":
        return _load_sr(p)
    if ext in (".bin", ".raw", ".dat"):
        if fs <= 0:
            raise ValueError("原始二进制文件需要填写采样率")
        us = (channels + 7) // 8
        return _from_packed(p.read_bytes(), us, channels, fs, p.name)
    return _load_csv(p, fs)


def _from_packed(raw: bytes, unit: int, nch: int, fs: float, src: str, names: list[str] | None = None) -> LogicData:
    a = np.frombuffer(raw, np.uint8)
    a = a[: a.size // unit * unit].reshape(-1, unit)
    if not a.size:
        raise ValueError("文件中没有数据")
    lines = [Line.from_samples((a[:, c // 8] >> (c % 8)) & 1) for c in range(nch)]
    return LogicData(names or [f"D{i}" for i in range(nch)], lines, fs, source=src)


def _load_sr(p: Path) -> LogicData:
    """sigrok / PulseView 会话文件。"""
    with zipfile.ZipFile(p) as z:
        cp = configparser.ConfigParser()
        cp.read_string(z.read("metadata").decode("utf-8"))
        sec = next((s for s in cp.sections() if cp.has_option(s, "capturefile")), None)
        if sec is None:
            raise ValueError("sr 文件中没有逻辑数据")
        d = dict(cp.items(sec))
        m = re.match(r"([\d.]+)\s*([kMG]?)Hz", d.get("samplerate", ""))
        if not m:
            raise ValueError("sr 文件缺少采样率")
        fs = float(m.group(1)) * {"": 1, "k": 1e3, "M": 1e6, "G": 1e9}[m.group(2)]
        unit = int(d.get("unitsize", 1))
        cap = d["capturefile"]
        parts = sorted((n for n in z.namelist() if n == cap or re.fullmatch(re.escape(cap) + r"-\d+", n)), key=lambda s: int((re.findall(r"-(\d+)$", s) or ["0"])[0]))
        raw = b"".join(z.read(n) for n in parts)
    probes = {int(k[5:]): v for k, v in d.items() if re.fullmatch(r"probe\d+", k)}
    n = max(probes) if probes else unit * 8
    return _from_packed(raw, unit, min(n, 32), fs, p.name, [probes.get(i + 1, f"D{i}") for i in range(min(n, 32))])


def _load_vcd(p: Path) -> LogicData:
    txt = p.read_text(encoding="utf-8", errors="replace")
    m = re.search(r"\$timescale\s+(\d+)\s*(s|ms|us|ns|ps|fs)\s+\$end", txt)
    if not m:
        raise ValueError("VCD 文件缺少 $timescale")
    unit = int(m.group(1)) * {"s": 1, "ms": 1e-3, "us": 1e-6, "ns": 1e-9, "ps": 1e-12, "fs": 1e-15}[m.group(2)]
    names = {i: n for w, i, n in re.findall(r"\$var\s+\w+\s+(\d+)\s+(\S+)\s+(\S+)[^$]*\$end", txt) if w == "1"}
    if not names:
        raise ValueError("VCD 文件中没有 1 位信号")
    if len(names) > 32:
        names = dict(list(names.items())[:32])
    ev: dict[str, list] = {i: [] for i in names}
    t = 0
    body = txt[txt.find("$enddefinitions"):]
    for tok in re.findall(r"#\d+|[01xzXZ]\S+", body):
        if tok[0] == "#":
            t = int(tok[1:])
        elif tok[1:] in ev:
            ev[tok[1:]].append((t, int(tok[0] == "1")))
    lines = []
    for i in names:
        s = ev[i]
        init = s[0][1] if s and s[0][0] == 0 else 0
        lines.append(Line.from_segments(init, s, t + 1))
    return LogicData(list(names.values()), lines, 1 / unit, source=p.name)


def _load_csv(p: Path, fs: float) -> LogicData:
    """两种格式：逐点采样（可无时间列）；或 Saleae 式“时间 + 各通道电平”的变化记录（时间不等间隔）。"""
    from ..io.datafile import _find_time, read_table
    names, a, meta = read_table(p)
    ti = _find_time(names, a)
    if ti is None and re.search(r"time|时间", names[0], re.I):
        ti = 0
    if "fs" in meta and fs <= 0:
        fs = float(meta["fs"])
    d = np.delete(a, ti, axis=0) if ti is not None else a
    nm = [n for i, n in enumerate(names) if i != ti][:32]
    d = d[:32]
    if not np.isfinite(d).all() or not np.isin(d, (0, 1)).all():
        raise ValueError("逻辑数据只能包含 0 和 1；模拟波形请先在示波器中打开，再用“由示波器通道转换”")
    sim = meta.get("simulated", "0") == "1"
    if ti is None:
        if fs <= 0:
            raise ValueError("文件没有时间列，请填写采样率")
        return LogicData(nm, [Line.from_samples(r) for r in d], fs, sim, p.name)
    t = a[ti]
    dt = np.diff(t)
    if t.size < 2 or not (dt >= 0).all():
        raise ValueError("时间列不是递增的")
    if fs <= 0 and dt.max() - dt.min() <= 0.02 * dt.mean() + 2e-9:
        return LogicData(nm, [Line.from_samples(r) for r in d], 1 / dt.mean(), sim, p.name)
    base = fs if fs > 0 else min(1e9, 10 / max(dt[dt > 0].min(), 1e-10))      # 变化记录：以足够细的虚拟网格存放时刻
    k = np.rint((t - t[0]) * base).astype(np.int64)
    n = int(k[-1]) + 1
    lines = [Line.from_segments(int(r[0]), list(zip(k[1:].tolist(), r[1:].astype(int).tolist())), n) for r in d]
    return LogicData(nm, lines, base, sim, p.name, ["按电平变化记录导入"])


def save_csv(path: str | Path, d: LogicData) -> None:
    """导出为变化记录（时间 + 全部通道电平）。"""
    e = np.unique(np.concatenate([[0], *[ln.edges for ln in d.lines], [d.n - 1]])).astype(np.int64)
    v = np.stack([ln.at(e) for ln in d.lines])
    with open(path, "w", encoding="utf-8-sig") as f:
        f.write(f"# ElectronStudio logic fs={d.fs!r} simulated={int(d.simulated)}\n时间(s)," + ",".join(d.names) + "\n")
        for i, t in enumerate(e):
            f.write(f"{t / d.fs:.12g}," + ",".join(str(int(x)) for x in v[:, i]) + "\n")


# ---------------------------------------------------------------- CAN 记录文件
@dataclass
class CanFrame:
    t: float
    bus: str
    id: int
    ext: bool
    rtr: bool
    dlc: int
    data: bytes
    direction: str = ""


def load_can(path: str | Path) -> list[CanFrame]:
    """candump 日志、Vector ASC、通用 CSV（time,id,dlc,data）。"""
    txt = Path(path).read_text(encoding="utf-8", errors="replace")
    out: list[CanFrame] = []
    for ln in txt.splitlines():
        m = re.match(r"\s*\((\d+\.\d+)\)\s+(\S+)\s+([0-9A-Fa-f]+)#(R\d?|[0-9A-Fa-f.]*)", ln)
        if m:
            d = m.group(4).replace(".", "")
            rtr = d.startswith("R")
            if not rtr and len(d) % 2:
                continue
            by = b"" if rtr else bytes.fromhex(d)
            if len(by) > 8:
                continue
            out.append(CanFrame(float(m.group(1)), m.group(2), int(m.group(3), 16), len(m.group(3)) > 3, rtr,
                                int(d[1:] or 0) if rtr else len(by), by))
            continue
        m = re.match(r"\s*(\d+\.\d+)\s+(\d+)\s+([0-9A-Fa-f]+)(x?)\s+(Rx|Tx)\s+([dr])\s*([0-9A-Fa-f])?\s*((?:[0-9A-Fa-f]{2}\s+|[0-9A-Fa-f]{2}$)*)", ln)
        if m:
            n = int(m.group(7) or "0", 16)
            by = bytes.fromhex("".join(m.group(8).split()))[: min(8, n)]
            out.append(CanFrame(float(m.group(1)), m.group(2), int(m.group(3), 16), bool(m.group(4)), m.group(6) == "r", n, by, m.group(5)))
    if out:
        return out
    import csv
    import io
    rd = csv.reader(io.StringIO("\n".join(x for x in txt.lstrip("\ufeff").splitlines() if x.strip() and not x.startswith("#"))))
    head = [h.strip().lower() for h in next(rd, [])]

    def col(*ks):
        return next((i for i, h in enumerate(head) if any(k in h for k in ks)), None)
    ct, ci, cl, cd = col("time", "时间"), col("id"), col("dlc", "len", "长度"), col("data", "数据")
    if ci is None or cd is None:
        raise ValueError("无法识别的 CAN 记录格式。支持 candump 日志、Vector ASC 和含 time,id,dlc,data 列的 CSV")
    for r in rd:
        try:
            i = int(r[ci].strip().lower().removeprefix("0x").rstrip("h"), 16)
            by = bytes.fromhex("".join(re.findall(r"[0-9A-Fa-f]{2}", "".join(r[cd:]).replace("0x", ""))))
            if len(by) > 8:
                continue
            out.append(CanFrame(float(r[ct]) if ct is not None else 0.0, "", i, i > 0x7FF, False, int(r[cl]) if cl is not None else len(by), by))
        except (ValueError, IndexError):
            continue
    if not out:
        raise ValueError("没有解析到任何 CAN 帧")
    return out
