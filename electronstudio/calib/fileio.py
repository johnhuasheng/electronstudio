"""标定数据表的导入导出。每行一个标定点：第一列为输入标准值，其余列为各次正、反行程读数。"""
from __future__ import annotations

import csv
import re
from pathlib import Path

import numpy as np

from ..io.datafile import read_table
from .core import DOWN, UP, Dataset, Item, Result, r2_text

_UP = re.compile(r"正|升|加载|up|load|fwd|forward|inc", re.I)
_DOWN = re.compile(r"反|降|卸载|回|down|unload|rev|back|dec", re.I)
_UNIT = re.compile(r"^(.*?)[\s]*[(（/\[]\s*([^()（）\]]+?)\s*[)）\]]?\s*$")


def col_name(c: tuple[str, int]) -> str:
    return f"{c[0]}行程{c[1]}"


def split_unit(s: str) -> tuple[str, str]:
    m = _UNIT.match(s)
    return (m.group(1).strip(), m.group(2).strip()) if m and m.group(1).strip() else (s.strip(), "")


def load(path: str | Path) -> tuple[Dataset, list[str]]:
    """返回数据集与导入说明。列标题含“正/加载/up”或“反/卸载/down”时据此识别方向。"""
    names, a, meta = read_table(path)
    if a.shape[0] < 2:
        raise ValueError("至少需要两列：输入标准值与读数")
    notes = []
    cnt = {UP: 0, DOWN: 0}
    cols = []
    known = False
    for n in names[1:]:
        k = DOWN if _DOWN.search(n) and not _UP.search(n) else UP
        known |= bool(_DOWN.search(n) or _UP.search(n))
        cnt[k] += 1
        cols.append((k, cnt[k]))
    if not known:
        notes.append("未从列标题识别出行程方向，全部按正行程处理")
    y = a[1:].T
    drop = ~np.isfinite(a[0])
    if drop.any():
        notes.append(f"忽略了 {int(drop.sum())} 行没有输入值的数据")
    keep = [i for i in range(y.shape[1]) if np.isfinite(y[~drop, i]).any()]
    if not keep:
        raise ValueError("没有可用的读数列")
    xn, xu = split_unit(names[0]) if not names[0].startswith("列") else ("输入量", "")
    d = Dataset(a[0][~drop], [cols[i] for i in keep], y[~drop][:, keep], meta.get("xname", xn), meta.get("xunit", xu), meta.get("yname", "输出量"), meta.get("yunit", ""),
                meta.get("simulated", "0") not in ("0", "False"))
    return d, notes


def _head(d: Dataset) -> list[str]:
    return [f"{d.xname} ({d.xunit})" if d.xunit else d.xname, *(col_name(c) for c in d.cols)]


def _meta(d: Dataset) -> str:
    q = lambda s: re.sub(r"[\s,]", "", s) or "-"                                # noqa: E731
    return f"# ElectronStudio 标定数据 xname={q(d.xname)} xunit={q(d.xunit)} yname={q(d.yname)} yunit={q(d.yunit)} simulated={int(d.simulated)}"


def save(path: str | Path, d: Dataset, r: Result | None = None) -> None:
    p = Path(path)
    rows = [[float(x), *(None if v != v else float(v) for v in y)] for x, y in zip(d.x, d.y)]
    if p.suffix.lower() == ".xlsx":
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Font
        wb = Workbook()
        ws = wb.active
        ws.title = "标定数据"
        ws.append([_meta(d)])
        ws.append(_head(d))
        for x in rows:
            ws.append(x)
        for c in ws[2]:
            c.font = Font(bold=True)
            c.alignment = Alignment(horizontal="center")
        ws["A1"].font = Font(color="808080", size=9)
        for i in range(1, len(d.cols) + 2):
            ws.column_dimensions[ws.cell(2, i).column_letter].width = 16
        if r:
            result_sheet(wb.create_sheet("分析结果"), r)
        wb.save(p)
        return
    with open(p, "w", encoding="utf-8-sig", newline="") as f:
        f.write(_meta(d) + "\n")
        w = csv.writer(f)
        w.writerow(_head(d))
        w.writerows([["" if v is None else f"{v:.10g}" for v in x] for x in rows])


def val(i: Item) -> str:
    return "—" if i.value is None else r2_text(i.value) if i.key == "r2" else f"{i.value:.{i.digits}g}"


def result_sheet(ws, r: Result) -> None:
    from openpyxl.styles import Font
    if r.d.simulated:
        ws.append(["数据来源：软件模拟，不是实测数据"])
    ws.append(["项目", "数值", "单位", "说明"])
    for c in ws[ws.max_row]:
        c.font = Font(bold=True)
    for i in r.items:
        ws.append([i.name, i.value if i.value is not None else "无法计算", i.unit, i.note])
    ws.append([])
    ws.append(["拟合系数 y = Σ cₖ·xᵏ"])
    for k, c in enumerate(r.coef):
        ws.append([f"c{k}", float(c), "", "" if r.se is None else f"标准误差 {r.se[k]:.4g}"])
    if r.inv is not None:
        ws.append(["反算系数 x = Σ aₖ·yᵏ"])
        for k, c in enumerate(r.inv):
            ws.append([f"a{k}", float(c)])
    for c, w in zip("ABCD", (26, 18, 14, 70)):
        ws.column_dimensions[c].width = w
