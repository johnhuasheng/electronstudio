"""实验报告内容模型。内容块均为可 JSON 化的字典：

{"t":"p","text"}                     段落；text 为空时导出为待填写提示
{"t":"f","tex","note"}               公式
{"t":"table","caption","head","rows"}表格
{"t":"fig","caption","spec"|"png"}   曲线（数据）或图片（Base64 PNG）；"sim" 标记模拟数据
"""
from __future__ import annotations

import json
import time
from pathlib import Path

INFO = ["课程", "班级", "姓名", "学号", "同组人", "指导教师", "日期"]
SECTIONS = ["实验目的", "实验原理", "实验设备", "实验数据", "计算过程", "实验曲线", "误差分析", "实验结论"]
HINT = {"实验目的": "请填写实验目的", "实验原理": "请填写实验原理", "实验设备": "请填写实际使用的设备、型号与编号", "实验数据": "请插入实测数据", "计算过程": "请插入计算过程", "实验曲线": "请插入曲线", "误差分析": "请结合实际情况分析误差来源",
        "实验结论": "请根据实验结果填写结论"}
SIM_NOTE = "注意：本报告包含软件模拟数据，不是实测结果。"


def p(text: str = "") -> dict:
    return dict(t="p", text=text)


def f(tex: str, note: str = "") -> dict:
    return dict(t="f", tex=tex, note=note)


def tbl(caption: str, head: list, rows: list, sim: bool = False) -> dict:
    return dict(t="table", caption=caption, head=[str(h) for h in head], rows=[["" if c is None else str(c) for c in r] for r in rows], sim=sim)


def pic(caption: str, spec: dict | None = None, png: str = "", sim: bool = False, cm: float = 0) -> dict:
    return dict(t="fig", caption=caption, spec=spec, png=png, sim=sim, **({"cm": cm} if cm else {}))


def new(title: str = "实验报告") -> dict:
    return dict(kind="es-report", version=1, title=title, info={k: "" for k in INFO} | {"日期": time.strftime("%Y-%m-%d")}, sections=[dict(title=s, blocks=[p()]) for s in SECTIONS])


def is_sim(r: dict) -> bool:
    return any(b.get("sim") for s in r["sections"] for b in s["blocks"]) or bool(r.get("sim"))


def missing(r: dict) -> list[str]:
    """尚未填写的章节。"""
    return [s["title"] for s in r["sections"] if not any(b["t"] != "p" or b["text"].strip() for b in s["blocks"])]


def section(r: dict, title: str) -> dict:
    for s in r["sections"]:
        if s["title"] == title:
            return s
    s = dict(title=title, blocks=[])
    r["sections"].append(s)
    return s


def insert(r: dict, parts: dict[str, list[dict]]) -> None:
    """把一组内容按章节并入报告；空白占位段落会被替换。"""
    for t, bs in parts.items():
        s = section(r, t)
        s["blocks"] = [b for b in s["blocks"] if b["t"] != "p" or b["text"].strip()] + json.loads(json.dumps(bs))


def number(r: dict) -> list[tuple[dict, list[tuple[dict, str]]]]:
    """为图、表编号：返回 [(章节, [(块, 题注)])]。"""
    nt = nf = 0
    out = []
    for s in r["sections"]:
        q = []
        for b in s["blocks"]:
            c = ""
            if b["t"] == "table":
                nt += 1
                c = f"表 {nt}  {b['caption']}"
            elif b["t"] == "fig":
                nf += 1
                c = f"图 {nf}  {b['caption']}"
            q.append((b, c + ("（模拟数据）" if c and b.get("sim") else "")))
        out.append((s, q))
    return out


def validate(d) -> dict:
    if not isinstance(d, dict) or d.get("kind") != "es-report" or not isinstance(d.get("sections"), list):
        raise ValueError("不是有效的报告工程文件")
    for s in d["sections"]:
        if not isinstance(s, dict) or not isinstance(s.get("title"), str) or not isinstance(s.get("blocks"), list):
            raise ValueError("报告章节内容有误")
        for b in s["blocks"]:
            need = {"p": ("text",), "f": ("tex",), "table": ("caption", "head", "rows"), "fig": ("caption",)}.get(b.get("t") if isinstance(b, dict) else None)
            if need is None or any(k not in b for k in need):
                raise ValueError("报告中存在无法识别的内容")
    d.setdefault("title", "实验报告")
    d["info"] = {str(k): str(v) for k, v in (d.get("info") or {}).items()}
    return d


def load(path: str) -> dict:
    try:
        return validate(json.loads(Path(path).read_text("utf-8")))
    except json.JSONDecodeError as e:
        raise ValueError(f"文件格式有误：{e}") from None


def save(path: str, r: dict) -> None:
    from ..core.settings import write_json_atomic
    write_json_atomic(Path(path), r)
