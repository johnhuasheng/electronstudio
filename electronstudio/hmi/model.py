"""组态工程模型：控件类型、属性定义、JSON 读写与校验、变量数据缓存。不依赖界面。"""
from __future__ import annotations

import copy
import json
import math
import re
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any

from ..io.parsers import merge

VERSION = 1


@dataclass(frozen=True)
class Prop:
    key: str
    label: str
    kind: str                    # str / text / float / int / bool / color / var / vars / choice
    default: Any
    items: tuple = ()
    tip: str = ""


def P(*a, **k) -> Prop:
    return Prop(*a, **k)


_MAP = (P("k", "数据映射 k", "float", 1.0, tip="显示值 = k × 变量 + b"), P("b", "数据映射 b", "float", 0.0))
_VAL = (P("title", "标题", "str", ""), P("var", "绑定变量", "var", ""), *_MAP, P("unit", "单位", "str", ""), P("dec", "小数位数", "int", 1))
_RNG = (P("lo", "最小值", "float", 0.0), P("hi", "最大值", "float", 100.0))
_ALM = (P("alarm", "启用报警", "bool", False), P("alo", "报警下限", "float", 0.0), P("ahi", "报警上限", "float", 100.0))
_COL = P("color", "颜色", "color", "#3d8bf2")
_CMDV = (P("cmd", "命令模板", "str", "SP={v}", tip="{v} 会替换为数值，{v:.2f} 可指定小数位数"), P("step", "步进", "float", 1.0), P("live", "拖动时连续发送", "bool", False, tip="关闭时在松手后发送一次"))

TYPES: dict[str, tuple[str, str, tuple[int, int], tuple[Prop, ...]]] = {        # 名称, 图标, 默认尺寸, 属性
    "num": ("数字显示框", "hash", (160, 80), (*_VAL, _COL, *_ALM)),
    "gauge": ("指针式仪表盘", "scope", (180, 180), (*_VAL, *_RNG, _COL, *_ALM)),
    "thermo": ("温度计", "scale", (90, 220), (*_VAL, *_RNG, P("color", "颜色", "color", "#e5605a"), *_ALM)),
    "bar": ("进度条", "left", (240, 60), (*_VAL, *_RNG, _COL, *_ALM)),
    "led": ("LED 指示灯", "single", (80, 80), (P("title", "标题", "str", "LED"), P("var", "绑定变量", "var", ""), P("op", "点亮条件", "choice", ">=", (">=", ">", "<=", "<", "==", "!=")), P("th", "比较值", "float", 1.0),
                                          P("color", "点亮颜色", "color", "#3fb768"), P("blink", "点亮时闪烁", "bool", False))),
    "switch": ("开关", "play", (120, 60), (P("title", "标题", "str", "开关"), P("var", "状态变量", "var", "", tip="绑定后以设备回报的状态为准"), P("on", "打开命令", "str", "LED=1"), P("off", "关闭命令", "str", "LED=0"), P("color", "颜色", "color", "#3fb768"))),
    "button": ("按钮", "send", (120, 48), (P("title", "文字", "str", "按钮"), P("cmd", "按下命令", "str", "CMD"), P("rel", "松开命令", "str", "", tip="留空表示不发送，可用于点动控制"), P("confirm", "发送前确认", "bool", False), _COL)),
    "slider": ("滑动条", "minus", (240, 70), (P("title", "标题", "str", "设定"), *_RNG, *_CMDV, P("unit", "单位", "str", ""), P("dec", "小数位数", "int", 0), _COL)),
    "knob": ("旋钮", "gear", (140, 150), (P("title", "标题", "str", "设定"), *_RNG, *_CMDV, P("unit", "单位", "str", ""), P("dec", "小数位数", "int", 0), _COL)),
    "input": ("数值输入", "edit", (180, 60), (P("title", "标题", "str", "参数"), *_RNG, P("cmd", "命令模板", "str", "KP={v}"), P("dec", "小数位数", "int", 3), _COL)),
    "line": ("折线图", "calib", (420, 220), (P("title", "标题", "str", "趋势"), P("vars", "变量", "vars", "", tip="多个变量用逗号分隔"), P("span", "时间窗口 (s)", "float", 30.0), P("auto", "自动量程", "bool", True), *_RNG)),
    "wave": ("波形图", "wave-sine", (420, 220), (P("title", "标题", "str", "波形"), P("vars", "变量", "vars", "", tip="多个变量用逗号分隔"), P("n", "显示点数", "int", 500), P("auto", "自动量程", "bool", True), *_RNG)),
    "table": ("数据表格", "grid", (300, 200), (P("title", "标题", "str", "数据"), P("vars", "变量（空为全部）", "vars", ""), P("dec", "小数位数", "int", 3))),
    "text": ("文本标签", "log", (160, 40), (P("text", "文字", "text", "文本", tip="可用 {变量名:.2f} 显示变量"), P("size", "字号", "int", 14), P("bold", "加粗", "bool", False), P("align", "对齐", "choice", "left", ("left", "center", "right")), P("color", "颜色", "color", ""))),
}


def new_item(kind: str, x: float = 40, y: float = 40, **over) -> dict:
    _, _, (w, h), props = TYPES[kind]
    d = {"type": kind, "x": x, "y": y, "w": over.pop("w", w), "h": over.pop("h", h), "props": {p.key: p.default for p in props}}
    bad = set(over) - set(d["props"])
    if bad:
        raise KeyError(f"{kind} 没有属性 {bad}")
    d["props"].update(over)
    return d


def new_project(name: str = "未命名工程", w: int = 1100, h: int = 640) -> dict:
    return {"format": "ElectronStudio-HMI", "version": VERSION, "name": name, "note": "", "width": w, "height": h, "device": "", "eol": "\n", "items": []}


def _coerce(p: Prop, v: Any) -> Any:
    if p.kind == "float":
        v = float(v)
        if not math.isfinite(v):
            raise ValueError(f"{p.label}不是有效数值")
        return v
    if p.kind == "int":
        return int(v)
    if p.kind == "bool":
        return bool(v)
    if p.kind == "choice":
        return v if v in p.items else p.default
    if p.kind == "color":
        return v if v == "" or re.fullmatch(r"#[0-9A-Fa-f]{6}", str(v)) else p.default
    return str(v)


def validate(d: Any) -> dict:
    """检查并补全工程数据；格式不符抛 ValueError。未知属性会被丢弃。"""
    if not isinstance(d, dict) or d.get("format") != "ElectronStudio-HMI":
        raise ValueError("不是 ElectronStudio 组态工程文件")
    if int(d.get("version", 1)) > VERSION:
        raise ValueError("工程由更高版本的软件创建，无法打开")
    r = new_project(str(d.get("name", "")), max(200, min(8000, int(d.get("width", 1100)))), max(150, min(8000, int(d.get("height", 640)))))
    r.update(note=str(d.get("note", "")), device=str(d.get("device", "")), eol=d.get("eol", "\n") if d.get("eol") in ("", "\n", "\r\n") else "\n")
    for i, it in enumerate(d.get("items", [])):
        t = it.get("type")
        if t not in TYPES:
            raise ValueError(f"第 {i + 1} 个控件类型未知：{t}")
        try:
            q = {"type": t, **{k: float(it[k]) for k in "xywh"}, "props": {}}
            if not all(math.isfinite(q[k]) for k in "xywh"):
                raise ValueError
        except (KeyError, TypeError, ValueError):
            raise ValueError(f"第 {i + 1} 个控件的位置或尺寸无效") from None
        q["w"], q["h"] = max(16.0, q["w"]), max(16.0, q["h"])
        src = it.get("props", {})
        for p in TYPES[t][3]:
            q["props"][p.key] = _coerce(p, src.get(p.key, p.default))
        if "lo" in q["props"] and q["props"]["lo"] >= q["props"]["hi"]:
            raise ValueError(f"第 {i + 1} 个控件（{TYPES[t][0]}）的最小值必须小于最大值")
        r["items"].append(q)
    return r


def save(path: str, d: dict) -> None:
    from pathlib import Path

    from ..core.settings import write_json_atomic
    write_json_atomic(Path(path), d)


def load(path: str) -> dict:
    try:
        with open(path, encoding="utf-8-sig") as f:
            return validate(json.load(f))
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise ValueError("文件不是有效的 JSON") from None


def fmt_cmd(tpl: str, v: float) -> str:
    """命令模板代入数值。{v} 默认输出最短的十进制形式。"""
    def f(m):
        try:
            return format(v, m.group(1)[1:]) if m.group(1) else f"{v:.10g}"
        except ValueError:
            raise ValueError(f"命令模板格式有误：{tpl}") from None
    s = re.sub(r"\{v(:[^{}]*)?\}", f, tpl)
    if "{" in s or "}" in s:
        raise ValueError(f"命令模板“{tpl}”无效，请使用 {{v}} 表示数值")
    return s


def fmt_text(tpl: str, get) -> str:
    """文本标签中的 {变量:.2f}。没有数据时显示 —。"""
    def f(m):
        v = get(m.group(1))
        if v is None:
            return "—"
        try:
            return format(v, (m.group(2) or ":.6g")[1:])
        except ValueError:
            return "格式错误"
    return re.sub(r"\{([^{}:]+)(:[^{}]*)?\}", f, tpl)


def names(s: str) -> list[str]:
    return [x.strip() for x in s.replace("，", ",").split(",") if x.strip()]


@dataclass
class Series:
    last: float | None = None
    lo: float = math.inf
    hi: float = -math.inf
    t: deque = field(default_factory=lambda: deque(maxlen=20000))
    y: deque = field(default_factory=lambda: deque(maxlen=20000))


class DataStore:
    """变量最新值与历史。超过 stale 秒没有新数据即视为中断，不再显示旧值。"""

    def __init__(self, stale: float = 3.0):
        self.s: dict[str, Series] = {}
        self.stale = stale
        self.t_last = 0.0

    def feed(self, batches, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        for b in merge(batches):
            n = b.data.shape[1]
            if not n:
                continue
            for i, k in enumerate(b.names):
                s = self.s.setdefault(k, Series())
                y = b.data[i]
                ok = y[y == y]
                if ok.size:
                    s.last = float(ok[-1])
                    s.lo, s.hi = min(s.lo, float(ok.min())), max(s.hi, float(ok.max()))
                    s.y.extend(ok.tolist())
                    # 同一批数据在上一批与当前时刻之间均匀分布
                    t0 = s.t[-1] if s.t and now - s.t[-1] < 1 else now - 0.02
                    s.t.extend(t0 + (now - t0) * (j + 1) / ok.size for j in range(ok.size))
            self.t_last = now

    def fresh(self, now: float | None = None) -> bool:
        return self.t_last > 0 and (time.monotonic() if now is None else now) - self.t_last < self.stale

    def get(self, k: str) -> float | None:
        s = self.s.get(k)
        return s.last if s and self.fresh() else None

    def clear(self) -> None:
        self.s.clear()
        self.t_last = 0.0


class History:
    """基于快照的撤销/重做。"""

    def __init__(self, limit: int = 100):
        self.u: list = []
        self.r: list = []
        self.limit = limit

    def reset(self, state) -> None:
        self.cur = copy.deepcopy(state)
        self.u.clear()
        self.r.clear()

    def push(self, state) -> bool:
        if state == self.cur:
            return False
        self.u.append(self.cur)
        self.u = self.u[-self.limit:]
        self.cur = copy.deepcopy(state)
        self.r.clear()
        return True

    def undo(self):
        if not self.u:
            return None
        self.r.append(self.cur)
        self.cur = self.u.pop()
        return copy.deepcopy(self.cur)

    def redo(self):
        if not self.r:
            return None
        self.u.append(self.cur)
        self.cur = self.r.pop()
        return copy.deepcopy(self.cur)
