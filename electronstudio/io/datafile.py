"""数据文件读写：CSV/TXT/XLSX/WAV/NPY/NPZ/MAT。

读取时识别时间列并校验是否等间隔；非等间隔数据标记 ``time_ok=False``，
后续频率、FFT 等依赖采样率的分析会拒绝给出结果。
"""
from __future__ import annotations

import csv
import io
import re
import wave
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

TIME_NAMES = {"t", "time", "times", "time(s)", "time_s", "时间", "时间(s)", "时间/s", "秒", "timestamp", "seconds", "时间（s）"}


@dataclass
class Waveform:
    names: list[str]
    data: np.ndarray                  # (通道, n)
    fs: float
    time_ok: bool = True
    simulated: bool = False
    unit: str = "V"
    notes: list[str] = field(default_factory=list)
    source: str = ""


def _read_text(p: Path) -> str:
    b = p.read_bytes()
    for enc in ("utf-8-sig", "gb18030"):
        try:
            return b.decode(enc)
        except UnicodeDecodeError:
            continue
    return b.decode("latin-1")


def read_table(path: str | Path) -> tuple[list[str], np.ndarray, dict[str, str]]:
    """通用数值表读取 → (列名, (列,行) 数组, 元数据)。无法转换的单元格为 NaN。"""
    p = Path(path)
    meta: dict[str, str] = {}
    if p.suffix.lower() in (".xlsx", ".xlsm"):
        from openpyxl import load_workbook
        wb = load_workbook(p, read_only=True, data_only=True)
        rows = [list(r) for r in wb.worksheets[0].iter_rows(values_only=True)]
        wb.close()
        rows = [r for r in rows if any(c is not None and str(c).strip() for c in r)]
        while rows and str(rows[0][0] or "").startswith("#"):
            for k, v in re.findall(r"([\w]+)\s*=\s*([^\s,]+)", str(rows.pop(0)[0])):
                meta[k] = v
    else:
        lines = []
        for ln in _read_text(p).splitlines():
            if ln.lstrip().startswith(("#", "//", ";", "%")):
                for k, v in re.findall(r"([\w]+)\s*=\s*([^\s,]+)", ln):
                    meta[k] = v
            elif ln.strip():
                lines.append(ln)
        if not lines:
            raise ValueError("文件中没有数据")
        sample = "\n".join(lines[:20])
        best = max(",\t;", key=lambda c: min((ln.count(c) for ln in sample.splitlines()), default=0))
        if min(ln.count(best) for ln in sample.splitlines()) == 0:
            best = " " if all(len(ln.split()) > 1 for ln in lines[:20]) else ","
        rows = [ln.split() for ln in lines] if best == " " else list(csv.reader(io.StringIO("\n".join(lines)), delimiter=best))
    if not rows:
        raise ValueError("文件中没有数据")

    def num(c):
        try:
            return float(c)
        except (TypeError, ValueError):
            return np.nan
    w = max(len(r) for r in rows[:100])
    while w > 1 and all(len(r) < w or r[w - 1] in ("", None) for r in rows):
        w -= 1
    first = [num(c) for c in rows[0]]
    if not any(np.isfinite(v) for v in first):
        names = [str(c).strip() if c not in (None, "") else f"列{i + 1}" for i, c in enumerate(rows[0])]
        rows = rows[1:]
    else:
        names = []
    names = (names + [f"列{i + 1}" for i in range(len(names), w)])[:w]
    if not rows:
        raise ValueError("只有表头，没有数据行")
    a = np.array([[num(r[i]) if i < len(r) else np.nan for i in range(w)] for r in rows], dtype=np.float64).T
    if not np.isfinite(a).any():
        raise ValueError("未找到数值数据")
    return names, a, meta


def _find_time(names: list[str], a: np.ndarray) -> int | None:
    for i, n in enumerate(names):
        if n.strip().lower() in TIME_NAMES:
            return i
    if a.shape[0] >= 2 and a.shape[1] >= 8:
        d = np.diff(a[0])
        if np.isfinite(d).all() and (d > 0).all() and d.std() < 1e-3 * d.mean():
            return 0
    return None


def load_waveform(path: str | Path, fs: float | None = None) -> Waveform:
    p = Path(path)
    ext, notes = p.suffix.lower(), []
    if ext == ".wav":
        with wave.open(str(p), "rb") as w:
            nc, sw, sr, n = w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()
            raw = w.readframes(n)
        if sw == 1:
            a = (np.frombuffer(raw, np.uint8).astype(np.float64) - 128) / 128
        elif sw == 2:
            a = np.frombuffer(raw, "<i2") / 32768.0
        elif sw == 3:
            b = np.frombuffer(raw, np.uint8).reshape(-1, 3).astype(np.int32)
            v = b[:, 0] | b[:, 1] << 8 | b[:, 2] << 16
            a = np.where(v & 0x800000, v - (1 << 24), v) / 8388608.0
        elif sw == 4:
            a = np.frombuffer(raw, "<i4") / 2147483648.0
        else:
            raise ValueError("不支持的 WAV 位宽")
        return Waveform([f"声道{i + 1}" for i in range(nc)], a.reshape(-1, nc).T, float(sr), unit="FS",
                        notes=["WAV 幅度已归一化到 ±1（满量程 FS）"], source=p.name)
    meta: dict = {}
    if ext in (".npy", ".npz", ".mat"):
        if ext == ".npy":
            d = {"data": np.load(p, allow_pickle=False)}
        elif ext == ".npz":
            with np.load(p, allow_pickle=False) as z:
                d = {k: z[k] for k in z.files}
        else:
            from scipy.io import loadmat
            d = {k: v for k, v in loadmat(str(p)).items() if not k.startswith("__")}
        for k in ("fs", "Fs", "sample_rate"):
            if k in d and np.size(d[k]) == 1:
                meta["fs"] = str(float(np.ravel(d.pop(k))[0]))
        if np.size(d.get("simulated", 0)) == 1 and "simulated" in d:
            meta["simulated"] = str(int(np.ravel(d.pop("simulated"))[0]))
        d = {k: np.atleast_2d(np.asarray(v, float)) for k, v in d.items() if np.issubdtype(np.asarray(v).dtype, np.number) and np.size(v) > 1}
        if not d:
            raise ValueError("文件中没有数值数组")
        cols, names = [], []
        L = max(max(v.shape) for v in d.values())
        for k, v in d.items():
            v = v if v.shape[1] >= v.shape[0] else v.T
            if v.shape[1] != L:
                notes.append(f"忽略长度不一致的变量 {k}")
                continue
            for i, r in enumerate(v):
                names.append(k if len(v) == 1 else f"{k}{i + 1}")
                cols.append(r)
        a = np.stack(cols)
    else:
        names, a, meta = read_table(p)
    ti = _find_time(names, a)
    time_ok, rate = False, fs or 0.0
    if ti is not None:
        t = a[ti]
        good = np.isfinite(t)
        a, t = a[:, good], t[good]
        dt = np.diff(t)
        if t.size < 2 or not (dt > 0).all():
            notes.append("时间列不是严格递增，已忽略")
        else:
            rate = fs or 1.0 / dt.mean()
            time_ok = bool(np.abs(dt - dt.mean()).max() < 0.02 * dt.mean() + 2e-6 * max(abs(t[0]), abs(t[-1])))
            if not time_ok:
                notes.append("时间间隔不均匀（偏差超过 2 %），频率类测量不可用")
        names = [n for i, n in enumerate(names) if i != ti]
        a = np.delete(a, ti, axis=0)
    if "fs" in meta and not fs:
        try:
            rate, time_ok = float(meta["fs"]), True
        except ValueError:
            pass
    elif fs:
        time_ok = True
    if rate <= 0:
        rate = 1.0
        notes.append("文件未给出采样率，横轴按采样点序号显示；请手动填写采样率")
    if a.shape[0] == 0:
        raise ValueError("除时间列外没有数据列")
    return Waveform(names, a, rate, time_ok, meta.get("simulated", "0") not in ("0", "False"), notes=notes, source=p.name)


def save_csv(path: str | Path, names: list[str], t: np.ndarray, data: np.ndarray, fs: float,
             simulated: bool, extra: str = "") -> None:
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        f.write(f"# ElectronStudio fs={fs!r} simulated={int(simulated)} {extra}\n")
        if simulated:
            f.write("# 注意：本文件为软件模拟数据，不是实测数据\n")
        w = csv.writer(f)
        w.writerow(["时间(s)", *names])
        for i in range(data.shape[1]):
            w.writerow([f"{t[i]:.9g}", *(f"{v:.7g}" for v in data[:, i])])


def save_wav(path: str | Path, y: np.ndarray, fs: float) -> float:
    """16 位 WAV，超出 ±1 时整体归一化；返回所用增益。"""
    r = int(round(fs))
    if r < 1 or abs(r - fs) > 1e-6 * fs:
        raise ValueError("WAV 要求整数采样率")
    y = np.atleast_2d(np.asarray(y, float))
    pk = float(np.abs(y).max())
    g = 1.0 / pk if pk > 1 else 1.0
    with wave.open(str(path), "wb") as w:
        w.setnchannels(y.shape[0])
        w.setsampwidth(2)
        w.setframerate(r)
        w.writeframes(np.rint(y * g * 32767).astype("<i2").T.tobytes())
    return g


def save_mat(path: str | Path, names: list[str], t: np.ndarray, data: np.ndarray, fs: float, simulated: bool) -> None:
    from scipy.io import savemat
    d = {"t": t, "fs": float(fs), "simulated": int(simulated)}
    for i, n in enumerate(names):
        k = re.sub(r"\W", "_", n, flags=re.ASCII).strip("_")
        if not k or not k[0].isalpha() or k in d:
            k = f"ch{i + 1}"
        d[k] = data[i]
    savemat(str(path), d)
