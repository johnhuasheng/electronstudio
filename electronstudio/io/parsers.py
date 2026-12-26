"""数据帧解析：把字节流变成带变量名的数值表。

解析器在采集线程中运行，保持增量状态，可跨任意分包边界工作；
不完整、校验失败的帧计入 ``bad`` 并丢弃，绝不用猜测值补齐。
"""
from __future__ import annotations

import json
import re
import struct
import zlib
from collections import deque
from dataclasses import asdict, dataclass, field

import numpy as np

# 类型名 → (numpy 代码, 字节数)；u24/i24 用于 HX711 等 24 位 ADC
TYPES = {"u8": ("u1", 1), "i8": ("i1", 1), "u16": ("u2", 2), "i16": ("i2", 2), "u24": (None, 3), "i24": (None, 3),
         "u32": ("u4", 4), "i32": ("i4", 4), "u64": ("u8", 8), "i64": ("i8", 8), "f32": ("f4", 4), "f64": ("f8", 8)}
CHECKS = {"none": 0, "sum8": 1, "xor8": 1, "crc8": 1, "crc16_modbus": 2, "crc16_ccitt": 2, "crc32": 4}


def crc_generic(data: bytes, width: int, poly: int, init: int, refin: bool, refout: bool, xorout: int) -> int:
    """按 Rocksoft 模型逐位计算任意 CRC。"""
    top, mask = 1 << (width - 1), (1 << width) - 1
    reg = init
    for b in data:
        if refin:
            b = int(f"{b:08b}"[::-1], 2)
        if width >= 8:
            reg ^= b << (width - 8)
            for _ in range(8):
                reg = ((reg << 1) ^ poly) if reg & top else reg << 1
                reg &= mask
        else:
            for i in range(7, -1, -1):
                bit = ((reg >> (width - 1)) & 1) ^ ((b >> i) & 1)
                reg = ((reg << 1) & mask) ^ (poly if bit else 0)
    if refout:
        reg = int(f"{reg:0{width}b}"[::-1], 2)
    return (reg ^ xorout) & mask


def _mk_table16_modbus() -> list[int]:
    t = []
    for i in range(256):
        c = i
        for _ in range(8):
            c = (c >> 1) ^ 0xA001 if c & 1 else c >> 1
        t.append(c)
    return t


_T16 = _mk_table16_modbus()


def crc16_modbus(data: bytes) -> int:
    c = 0xFFFF
    for b in data:
        c = (c >> 8) ^ _T16[(c ^ b) & 0xFF]
    return c


def checksum(kind: str, data: bytes) -> bytes:
    """返回按线上顺序排列的校验字节（CRC16-Modbus 低字节在前，CCITT 高字节在前，CRC32 低字节在前）。"""
    if kind == "none":
        return b""
    if kind == "sum8":
        return bytes([sum(data) & 0xFF])
    if kind == "xor8":
        x = 0
        for b in data:
            x ^= b
        return bytes([x])
    if kind == "crc8":
        return bytes([crc_generic(data, 8, 0x07, 0, False, False, 0)])
    if kind == "crc16_modbus":
        return struct.pack("<H", crc16_modbus(data))
    if kind == "crc16_ccitt":
        return struct.pack(">H", crc_generic(data, 16, 0x1021, 0xFFFF, False, False, 0))
    if kind == "crc32":
        return struct.pack("<I", zlib.crc32(data) & 0xFFFFFFFF)
    raise ValueError(f"未知校验：{kind}")


def hex_to_bytes(s: str) -> bytes:
    """宽松 HEX 解析：允许空格、逗号、0x 前缀；奇数位或非法字符抛 ValueError。"""
    s = re.sub(r"0[xX]", " ", s)
    parts = [p for p in re.split(r"[\s,;]+", s) if p]
    if all(len(p) <= 2 for p in parts):
        parts = [p.zfill(2) for p in parts]
    t = "".join(parts)
    if len(t) % 2:
        raise ValueError("HEX 位数为奇数，请检查输入")
    try:
        return bytes.fromhex(t)
    except ValueError:
        raise ValueError("包含非 HEX 字符") from None


@dataclass
class Field:
    name: str = "ch1"
    type: str = "i16"
    endian: str = "little"      # little / big
    scale: float = 1.0
    bias: float = 0.0


@dataclass
class ParserConfig:
    kind: str = "csv"           # none / csv / json / kv / fixed / framed / delim
    separator: str = ","        # csv 分隔符；支持 \\t，空格表示任意空白
    names: list[str] = field(default_factory=list)      # csv 列名，可留空
    fields: list[Field] = field(default_factory=lambda: [Field()])
    header: str = "AA 55"
    footer: str = ""
    length_mode: str = "fixed"  # fixed / u8（帧头后一字节为载荷长度）
    check: str = "none"
    check_scope: str = "frame"  # frame=帧头起算 / payload=仅载荷
    repeat: bool = False        # 载荷由多条记录首尾相接（适合 DMA 批量上传）
    delimiter: str = "0D 0A"    # delim 模式的帧分隔符

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "ParserConfig":
        d = {k: v for k, v in d.items() if k in cls.__dataclass_fields__}
        if "fields" in d:
            d["fields"] = [f if isinstance(f, Field) else Field(**f) for f in d["fields"]]
        return cls(**d)


@dataclass
class Batch:
    """一批解析结果：data 形状 (变量数, 行数)。"""
    names: tuple[str, ...]
    data: np.ndarray
    t: float = 0.0


def merge(batches: list[Batch]) -> list[Batch]:
    """合并变量名相同的相邻批次，便于按总行数分配时间。"""
    out: list[list[Batch]] = []
    for b in batches:
        if not b.data.shape[1]:
            continue
        if out and out[-1][0].names == b.names:
            out[-1].append(b)
        else:
            out.append([b])
    return [g[0] if len(g) == 1 else Batch(g[0].names, np.concatenate([b.data for b in g], axis=1), g[-1].t) for g in out]


class RowHistory:
    """按行保存最近的解析结果，内存有上限。

    低速设备每批只有一行，逐批保存时对象开销（约 300 字节）远大于数据本身，数小时后仍在增长；
    因此把连续的小批次合并成块，每行保留自己的接收时刻。变量名频繁变化而无法合并时，由字节上限约束。
    """
    BLOCK = 1024            # 每块行数
    OVERHEAD = 400          # 每块（批）的对象开销

    def __init__(self, max_rows: int = 200_000, max_bytes: int = 32 << 20):
        self.max_rows, self.max_bytes = max_rows, max_bytes
        self.clear()

    def clear(self) -> None:
        self._blocks: deque[tuple[tuple[str, ...], np.ndarray, np.ndarray]] = deque()      # 变量名, 时刻, 数据
        self._tail: list[Batch] = []
        self._tail_rows = 0
        self.rows = self.bytes = 0

    def __len__(self) -> int:
        return self.rows

    def _cost(self, n: int, d: np.ndarray) -> int:
        return self.OVERHEAD + n * 8 + d.nbytes

    def append(self, b: Batch) -> None:
        n = b.data.shape[1]
        if not n:
            return
        if self._tail and self._tail[0].names != b.names:
            self._pack()
        self._tail.append(b)
        self._tail_rows += n
        self.rows += n
        if self._tail_rows >= self.BLOCK:
            self._pack()

    def _pack(self) -> None:
        g = self._tail
        t = np.repeat([b.t for b in g], [b.data.shape[1] for b in g])
        d = np.concatenate([b.data for b in g], axis=1)
        self._blocks.append((g[0].names, t, d))
        self.bytes += self._cost(t.size, d)
        self._tail, self._tail_rows = [], 0
        while len(self._blocks) > 1 and (self.rows > self.max_rows or self.bytes > self.max_bytes):
            _, t, d = self._blocks.popleft()
            self.rows -= t.size
            self.bytes -= self._cost(t.size, d)

    def blocks(self):
        """依次给出 (变量名, 每行接收时刻, 数据)。"""
        yield from self._blocks
        for b in self._tail:
            yield b.names, np.full(b.data.shape[1], b.t), b.data


MAX_PENDING = 1 << 16
_NUM = re.compile(r"^[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?$")
_KV = re.compile(r"([A-Za-z_\u4e00-\u9fff][\w.\u4e00-\u9fff]*)\s*[:=]\s*([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)")


def decode_records(raw: bytes, fields: list[Field]) -> np.ndarray:
    """按字段定义批量解码定长记录，返回 (字段数, 记录数) float64。"""
    size = sum(TYPES[f.type][1] for f in fields)
    n = len(raw) // size
    a = np.frombuffer(raw, dtype=np.uint8, count=n * size).reshape(n, size)
    out = np.empty((len(fields), n), dtype=np.float64)
    off = 0
    for i, f in enumerate(fields):
        code, w = TYPES[f.type]
        seg = a[:, off:off + w]
        off += w
        if code is None:                      # 24 位整数
            b = seg.astype(np.int64)
            v = (b[:, 0] | b[:, 1] << 8 | b[:, 2] << 16) if f.endian == "little" else (b[:, 2] | b[:, 1] << 8 | b[:, 0] << 16)
            if f.type == "i24":
                v = np.where(v & 0x800000, v - (1 << 24), v)
        else:
            v = np.ascontiguousarray(seg).view(("<" if f.endian == "little" else ">") + code)[:, 0]
        out[i] = v.astype(np.float64) * f.scale + f.bias
    return out


class FrameParser:
    def __init__(self, cfg: ParserConfig):
        self.cfg = cfg
        self.ok = 0
        self.bad = 0
        self._buf = bytearray()
        self._names: list[str] = list(cfg.names)
        self.record_size = sum(TYPES[f.type][1] for f in cfg.fields)
        if cfg.kind in ("fixed", "framed", "delim"):
            if not cfg.fields:
                raise ValueError("二进制帧至少需要一个字段")
            self._head, self._foot = hex_to_bytes(cfg.header), hex_to_bytes(cfg.footer)
            self._delim = hex_to_bytes(cfg.delimiter)
            if cfg.kind == "framed" and not self._head:
                raise ValueError("帧头不能为空")
            if cfg.kind == "delim" and not self._delim:
                raise ValueError("分隔符不能为空")

    def reset(self) -> None:
        self._buf.clear()

    def feed(self, data: bytes, t: float = 0.0) -> Batch | None:
        k = self.cfg.kind
        if k == "none":
            return None
        self._buf += data
        rows = {"csv": self._lines, "json": self._lines, "kv": self._lines,
                "fixed": self._fixed, "framed": self._framed, "delim": self._delimited}[k]()
        if len(self._buf) > MAX_PENDING:      # 长期找不到帧边界：丢弃，防止内存增长
            del self._buf[:-1024]
            self.bad += 1
        if rows is None or rows[1].shape[1] == 0:
            return None
        return Batch(tuple(rows[0]), rows[1], t)

    # ---- 文本 ----
    def _lines(self):
        i = self._buf.rfind(b"\n")
        if i < 0:
            return None
        chunk = bytes(self._buf[:i])
        del self._buf[:i + 1]
        rows: list[dict | list] = []
        for ln in chunk.split(b"\n"):
            s = ln.decode("utf-8", "replace").strip()
            if not s or s[0] == "#":          # “#” 开头为设备应答/注释行，不参与解析
                continue
            r = self._json(s) if self.cfg.kind == "json" else self._kv(s) if self.cfg.kind == "kv" else self._csv(s)
            if r is None:
                self.bad += 1
            elif r:
                self.ok += 1
                rows.append(r)
        if not rows:
            return None
        for r in rows:
            for n in r:
                if n not in self._names and len(self._names) < 64:
                    self._names.append(n)
        out = np.full((len(self._names), len(rows)), np.nan)
        pos = {n: i for i, n in enumerate(self._names)}
        for j, r in enumerate(rows):
            for n, v in r.items():
                if n in pos:
                    out[pos[n], j] = v
        return self._names, out

    def _csv(self, s: str) -> dict | None:
        sep = self.cfg.separator.replace("\\t", "\t")
        parts = s.split() if sep.strip() == "" and sep != "\t" else [p.strip() for p in s.split(sep)]
        parts = parts[:-1] if parts and parts[-1] == "" else parts
        if _NUM.match(parts[0]) is None and not any(_NUM.match(p) for p in parts):
            kv = _KV.findall(s)
            if kv:                            # 容忍 “名称:数值” 形式
                return {k: float(v) for k, v in kv}
            if not self.cfg.names and self.ok == 0 and all(re.match(r"^[^\d\W][\w.()/°%\- ]*$", p) for p in parts):
                self._names = parts           # 首行表头
                return {}
            return None
        if not all(_NUM.match(p) for p in parts):
            return None
        if self.cfg.names and len(parts) != len(self.cfg.names):
            return None
        names = self._names if len(self._names) >= len(parts) else [
            self._names[i] if i < len(self._names) else f"ch{i + 1}" for i in range(len(parts))]
        return {names[i]: float(p) for i, p in enumerate(parts)}

    @staticmethod
    def _kv(s: str) -> dict | None:
        kv = _KV.findall(s)
        return {k: float(v) for k, v in kv} if kv else None

    @staticmethod
    def _json(s: str) -> dict | None:
        try:
            o = json.loads(s)
        except ValueError:
            return None
        out: dict[str, float] = {}

        def walk(v, name):
            if isinstance(v, bool):
                out[name] = float(v)
            elif isinstance(v, (int, float)):
                out[name] = float(v)
            elif isinstance(v, dict):
                for k, x in v.items():
                    walk(x, f"{name}.{k}" if name else str(k))
            elif isinstance(v, list):
                for i, x in enumerate(v):
                    walk(x, f"{name}{i + 1}" if name else f"ch{i + 1}")
        walk(o, "")
        return out or None

    # ---- 二进制 ----
    def _emit(self, payloads: list[bytes]):
        if not payloads:
            return None
        return [f.name for f in self.cfg.fields], decode_records(b"".join(payloads), self.cfg.fields)

    def _fixed(self):
        n = len(self._buf) // self.record_size * self.record_size
        raw = bytes(self._buf[:n])
        del self._buf[:n]
        self.ok += n // self.record_size
        return self._emit([raw])

    def _delimited(self):
        d, out = self._delim, []
        while (i := self._buf.find(d)) >= 0:
            fr = bytes(self._buf[:i])
            del self._buf[:i + len(d)]
            if len(fr) == self.record_size or (self.cfg.repeat and fr and len(fr) % self.record_size == 0):
                out.append(fr)
                self.ok += 1
            elif fr:
                self.bad += 1
        return self._emit(out)

    def _framed(self):
        c, buf, H, F = self.cfg, self._buf, self._head, self._foot
        ck, pos, out = CHECKS[c.check], 0, []
        lb = 1 if c.length_mode == "u8" else 0
        while True:
            i = buf.find(H, pos)
            if i < 0:
                pos = max(pos, len(buf) - len(H) + 1)
                break
            if i > pos:
                self.bad += 1                 # 帧间出现杂散字节
            p = i + len(H)
            if lb:
                if len(buf) <= p:
                    pos = i
                    break
                n = buf[p]
                p += 1
                if n == 0 or n % self.record_size:
                    self.bad += 1
                    pos = i + 1
                    continue
            else:
                n = self.record_size
            end = p + n + ck + len(F)
            if len(buf) < end:
                pos = i
                break
            payload = bytes(buf[p:p + n])
            scope = bytes(buf[i:p + n]) if c.check_scope == "frame" else payload
            if (ck and checksum(c.check, scope) != bytes(buf[p + n:p + n + ck])) or (F and bytes(buf[end - len(F):end]) != F):
                self.bad += 1
                pos = i + 1
                continue
            out.append(payload)
            self.ok += 1
            pos = end
        del buf[:pos]
        return self._emit(out)


def build_frame(cfg: ParserConfig, records: np.ndarray) -> bytes:
    """按配置组帧（虚拟设备与测试使用），records 形状 (字段数, n)。"""
    size = sum(TYPES[f.type][1] for f in cfg.fields)
    n = records.shape[1]
    a = np.zeros((n, size), dtype=np.uint8)
    off = 0
    for i, f in enumerate(cfg.fields):
        code, w = TYPES[f.type]
        v = (records[i] - f.bias) / f.scale
        if code and code[0] == "f":
            b = v.astype(("<" if f.endian == "little" else ">") + code)
            a[:, off:off + w] = np.ascontiguousarray(b).view(np.uint8).reshape(n, w)
        else:
            x = np.rint(v).astype(np.int64)
            order = range(w) if f.endian == "little" else range(w - 1, -1, -1)
            for k, s in enumerate(order):
                a[:, off + k] = (x >> (8 * s)) & 0xFF
        off += w
    payload = a.tobytes()
    body = hex_to_bytes(cfg.header) + (bytes([len(payload)]) if cfg.length_mode == "u8" else b"") + payload
    return body + checksum(cfg.check, body if cfg.check_scope == "frame" else payload) + hex_to_bytes(cfg.footer)
