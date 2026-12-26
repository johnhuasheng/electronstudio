"""把各功能页的当前结果转换为报告内容。只写入已有的数据和由其算出的数值，不补写任何结论性判断。"""
from __future__ import annotations

import base64
import re

import numpy as np

from ..calib.core import DOWN, UP, Result, histogram, poly_tex, r2_text
from ..calib.fileio import col_name, val
from ..core.decimate import minmax
from ..core.units import fmt
from .figures import fig
from .model import f, p, pic, tbl

Parts = dict[str, list[dict]]


def qimage(im) -> str:
    from PySide6.QtCore import QBuffer, QIODevice
    b = QBuffer()
    b.open(QIODevice.OpenModeFlag.WriteOnly)
    im.save(b, "PNG")
    return base64.b64encode(bytes(b.data())).decode()


def _n(v, d=6) -> str:
    return "—" if v is None or v != v else f"{v:.{d}g}"


# ---- 传感器标定 ----
def calib(r: Result, drift: dict | None = None, zy=None, drift_sim: bool = False, theory: tuple[float, float] | None = None) -> Parts:
    d, sim = r.d, r.d.simulated
    X, Y = f"{d.xname} ({d.xunit})" if d.xunit else d.xname, f"{d.yname} ({d.yunit})" if d.yunit else d.yname
    way = {"lsq": "最小二乘法拟合直线", "end": "端点法确定直线", "poly": f"最小二乘法拟合 {len(r.coef) - 1} 次多项式"}[r.opt.method]
    nu, nd = sum(c[0] == UP for c in d.cols), sum(c[0] == DOWN for c in d.cols)
    out: Parts = {
        "实验目的": [p(f"1. 掌握传感器静态标定的方法，建立{d.xname}与{d.yname}之间的关系。\n2. 计算灵敏度、非线性误差" + ("、迟滞误差" if nd else "") + ("、重复性误差" if max(nu, nd) > 1 else "") + "等静态特性指标。")],
        "实验原理": [p(f"静态标定是在稳定条件下，用已知标准量作为输入，测量传感器的对应输出，从而确定输入输出关系与误差。本实验以{d.xname}为输入量 x，以{d.yname}为输出量 y，采用{way}作为参考工作{'直线' if r.linear else '曲线'}。"),
                  p("各项指标按下列公式计算。")]
        + [f(i.tex, f"{i.name}：") for i in r.items if i.key in ("fs", "k", "b", "r2", "L", "H", "R", "T") and (i.value is not None)],
    }
    dp = int(np.clip(2 - np.floor(np.log10(max(r.see or 0.0, r.yfs * 1e-6))), 0, 9))       # 小数位数取到残差标准差的约 1%

    def rd(v):
        return "—" if v != v else f"{v:.{dp}f}"
    heads = [X, *(col_name(c) for c in d.cols), "平均值"]
    rows = [[_n(x, 8), *(rd(v) for v in y), rd(m)] for x, y, m in zip(d.x, d.y, r.mean)]
    B: list[dict] = [p(f"标定范围 {d.x[0]:g} 至 {d.x[-1]:g} {d.xunit}，共 {len(d.x)} 个标定点，正行程 {nu} 次、反行程 {nd} 次，合计 {r.n} 个读数。读数单位为 {d.yunit or '（未填写）'}。")]
    if len(heads) <= 8:
        B.append(tbl("标定数据", heads, rows, sim))
    else:                                                       # 列数较多时按循环拆表
        ks = sorted({c[1] for c in d.cols})
        for i in range(0, len(ks), 3):
            ix = [j for j, c in enumerate(d.cols) if c[1] in ks[i:i + 3]]
            B.append(tbl(f"标定数据（第 {ks[i]} 至 {ks[min(i + 2, len(ks) - 1)]} 次循环）", [X, *(col_name(d.cols[j]) for j in ix)], [[_n(x, 8), *(rd(y[j]) for j in ix)] for x, y in zip(d.x, d.y)], sim))
    out["实验数据"] = B
    M = ["标定点", "平均值", "拟合值", "偏差"] + (["正行程平均", "反行程平均", "正反行程差"] if nd and nu else [])
    out["计算过程"] = [f(r"\hat{y} = " + poly_tex(r.coef), "拟合方程：")] + [f(i.calc if i.calc.startswith(("Y_", "b =")) else i.tex.split("=")[0] + "= " + i.calc, i.name + "：") for i in r.items if i.calc] + [
        tbl("各标定点的平均值与拟合偏差", M, [[_n(d.x[i], 8), rd(r.mean[i]), rd(r.fit[i]), _n(r.mean[i] - r.fit[i], 4)] + ([rd(r.up[i]), rd(r.down[i]), _n(r.down[i] - r.up[i], 4)] if nd and nu else []) for i in range(len(d.x))], sim)]
    xx = np.linspace(d.x[0], d.x[-1], 2 if r.linear else 120)

    def pts(v, n):
        ix = [j for j, c in enumerate(d.cols) if c[0] == n]
        return dict(x=np.repeat(d.x, len(ix)), y=v[:, ix].ravel(), name=n + "行程", kind="points")
    ds = [k for k, c in ((UP, nu), (DOWN, nd)) if c]
    G = [pic("输入输出特性与拟合" + ("直线" if r.linear else "曲线"), fig(X, Y, [dict(x=xx, y=r.predict(xx), name="拟合" + ("直线" if r.linear else "曲线"))] + ([dict(x=xx, y=theory[1] + theory[0] * xx, name="理论直线", kind="dash")] if theory else []) + [pts(d.y, k) for k in ds]), sim=sim),
         pic("拟合残差", fig(X, "残差" + (f" ({d.yunit})" if d.yunit else ""), [dict(x=[d.x[0], d.x[-1]], y=[0, 0], kind="dash")] + [pts(r.res, k) for k in ds]), sim=sim)]
    if nu and nd:
        G.append(pic("正反行程相对拟合线的偏差", fig(X, "偏差" + (f" ({d.yunit})" if d.yunit else ""), [dict(x=d.x, y=m - r.fit, name=k + "行程平均", kind="linepoints") for k, m in ((UP, r.up), (DOWN, r.down))]), sim=sim))
    try:
        h = histogram(r.res)
        q = np.linspace(h["edges"][0] - h["std"], h["edges"][-1] + h["std"], 120)
        G.append(pic("残差分布", fig("残差" + (f" ({d.yunit})" if d.yunit else ""), "个数", [dict(x=h["edges"], y=h["count"], name="残差个数", kind="step")] + ([dict(x=q, y=h["n"] * (h["edges"][1] - h["edges"][0]) * np.exp(-.5 * ((q - h["mean"]) / h["std"]) ** 2) / h["std"] / (2 * np.pi) ** .5, name="正态分布参考")] if h["std"] > 0 else [])), sim=sim))
    except ValueError:
        h = None
    if drift and zy:
        G.append(pic("零点漂移", fig("时间 (s)", "零点输出" + (f" ({d.yunit})" if d.yunit else ""), [dict(x=zy[0], y=zy[1], name="零点读数", kind="dash"), dict(x=drift["t"], y=drift["y"], name="滑动平均")]), sim=drift_sim))
    out["实验曲线"] = G
    it = [[i.name, val(i), i.unit or "—", i.note] for i in r.items]
    if drift:
        it.append(["零点漂移", f"{drift['pct']:.4g}", "%FS", f"{drift['span']:.4g} s 内最大变化 {drift['max']:.5g} {d.yunit}"])
    E = [tbl("静态特性指标", ["项目", "数值", "单位", "说明"], it, sim)]
    c = [(i.value, i.name) for i in r.items if i.key in "LHR" and i.value is not None]
    if len(c) > 1:
        a, b = max(c)
        E.append(p(f"各分项误差中，{b}最大，为 {a:.4g} %FS。"))
    if h and h["p"] is not None:
        E.append(p(f"残差共 {h['n']} 个，标准差 {h['std']:.4g} {d.yunit}。Shapiro-Wilk 检验 p = {h['p']:.3g}，" + ("在 0.05 显著性水平下未发现明显偏离正态分布。" if h["p"] > .05 else "在 0.05 显著性水平下偏离正态分布，残差中可能含有系统性成分。")))
    no = [f"{i.name}（{i.note}）" for i in r.items if i.value is None]
    if no:
        E.append(p("未计算的项目：" + "；".join(no) + "。"))
    out["误差分析"] = E
    s = f"在 {d.x[0]:g} 至 {d.x[-1]:g} {d.xunit} 范围内，"
    s += (f"{d.yname}与{d.xname}的拟合直线灵敏度为 {r['k'].value:.6g} {r['k'].unit}，零点输出为 {r['b'].value:.6g} {d.yunit}，" if r.linear else f"{d.yname}与{d.xname}的平均灵敏度为 {r['k'].value:.6g} {r['k'].unit}，") + (f"决定系数 R² = {r2_text(r.r2)}。" if r.r2 is not None else "。")
    s += "以满量程输出 " + f"{r.yfs:.8g} {d.yunit} 为基准，" + "，".join(f"{i.name}为 {val(i)} %FS" for i in r.items if i.key in "LHRT" and i.value is not None) + "。"
    out["实验结论"] = [p(("以下结果由模拟数据得到，不代表真实传感器的性能。" if sim else "") + s)]
    return out


# ---- PID ----
def pid(runs: list[dict]) -> Parts:
    if not runs:
        raise ValueError("PID 对比列表为空，请先加入至少一组响应")
    src = {"sim": "模型仿真", "vdev": "模拟设备", "real": "真实设备"}
    sim = any(r["src"] != "real" for r in runs)
    rows = [[r["name"], src[r["src"]], *(_n(r[k], 5) for k in ("kp", "ki", "kd", "sp")), *(_n(v, 4) for v in (r["m"].overshoot, r["m"].rise_time, r["m"].settling_time, r["m"].steady_error))] for r in runs]
    us = {r["unit"] for r in runs if r["unit"]}
    un = f" ({us.pop()})" if len(us) == 1 else ""

    def s(k):
        o = []
        for r in runs[:8]:
            j = max(1, len(r["t"]) // 800)
            o.append(dict(x=r["t"][::j], y=r[k][::j], name=r["name"]))
        return o
    T = max(float(r["t"][-1]) for r in runs)
    return {
        "实验原理": [p("采用并联式 PID 控制，微分作用于测量值，积分带抗饱和处理。"), f(r"u = K_p e + K_i \int e\,dt - K_d \frac{dy}{dt}"),
                 p("超调量为峰值超出设定值的部分占阶跃幅度的百分比；上升时间为响应由阶跃幅度的 10% 到 90% 所用时间；调节时间为响应进入并保持在误差带内的时刻；稳态误差为设定值与末段平均值之差。")],
        "实验数据": [tbl("PID 参数与性能指标", ["名称", "来源", "Kp", "Ki", "Kd", "设定值", "超调 %", "上升 s", "调节 s", "稳态误差"], rows, sim)],
        "实验曲线": [pic("阶跃响应", fig("时间 (s)", "响应" + un, [dict(x=[0, T], y=[runs[0]["sp"]] * 2, name="设定值", kind="dash")] + s("pv")), sim=sim), pic("控制输出", fig("时间 (s)", "控制输出", s("out")), sim=sim)],
    }


# ---- 计算器 ----
def calc(page) -> Parts:
    from ..calc import schematic
    from ..ui import schview
    x = page.ctx
    if x is None:
        raise ValueError("计算器当前没有有效结果")
    name = page.calc.name
    sm = page.summary()[1:]
    k = len(sm) - len(x.steps) - len(x.texts)
    out: Parts = {"实验原理": [p(f"{name}。")]}
    s = schematic(page.calc, x)
    if s is not None:
        im = schview.image(s)                              # 按每格 0.6 cm 排版，图中文字与正文大小相近
        out["实验原理"].append(pic(name if name.endswith("电路") else f"{name}示意图", png=qimage(im), cm=round(min(14.0, im.width() / 36 * .6), 2)))
    out["实验数据"] = [tbl(f"{name}参数", ["参数", "取值"], [list(a) for a in sm[:k]])]
    out["计算过程"] = [f(t.formula + " = " + t.subst + r" = " + _val_tex(t), t.label + "：") for t in x.steps] + ([tbl(f"{name}计算结果", ["项目", "结果"], [list(a) for a in sm[k:]])] if sm[k:] else [])
    g = []
    for c in x.curves:
        g.append(pic(c.title or c.ylabel, fig(c.xlabel, c.ylabel, [dict(x=np.asarray(a)[::max(1, len(a) // 600)], y=np.asarray(b)[::max(1, len(b) // 600)], name=n) for n, a, b in c.series], c.logx, c.logy)))
    if g:
        out["实验曲线"] = g
    return out


def _val_tex(t) -> str:
    num, _, u = t.text.partition(" ")
    num = re.sub(r"e([+-])0*(\d+)$", lambda m: rf"\times 10^{{{m[1].replace('+', '')}{m[2]}}}", num)
    if u == "°":
        return num + r"^{\circ}"
    if not u:
        return num if num.replace(".", "").replace("-", "").isdigit() else rf"\mathrm{{{num}}}"
    u = u.replace("Ω", r"\Omega ").replace("µ", r"\mu ").replace("μ", r"\mu ").replace("%", r"\%").replace("·", r"\cdot ").replace("²", "^{2}")
    return rf"{num}\,\mathrm{{{u}}}" if u.isascii() else num


# ---- 示波器 / 频谱 ----
def scope(page) -> Parts:
    from ..modules.scope_page import MEAS, NAMES, UNIT
    fr = page.view.frame
    if fr is None:
        raise ValueError("示波器当前没有波形")
    e = page.eng
    t = (fr.start + np.arange(fr.data.shape[1]) - fr.anchor) / fr.fs
    a = max(abs(t[0]), abs(t[-1]))
    k, u = (1e6, "µs") if a < 1e-3 else (1e3, "ms") if a < 1 else (1, "s")
    ser, un = [], set()
    for c, d in zip(e.channels, fr.data):
        if not c.visible:
            continue
        y = c.convert(d)
        i = np.arange(y.size)
        if y.size > 3000:
            i, y = minmax(y, 0, 700)
        ser.append(dict(x=t[0] * k + np.asarray(i, float) / fr.fs * k, y=y, name=c.name))
        un.add(c.unit)
    if not ser:
        raise ValueError("没有打开的通道")
    rows = [[c.name, *(("—" if m.values.get(q) is None else fmt(m.values[q], UNIT.get(q, c.unit), 4)) for q in KEYS)] for c, m in zip(e.channels, page._ms or []) if m and c.visible]
    return {"实验数据": [p(f"数据来源：{e.source_text}。采样率 {fmt(fr.fs, 'Sa/s')}，记录 {fr.data.shape[1]} 点。")] + ([tbl("波形测量结果", ["通道", *(NAMES[q] for q in KEYS if q in MEAS)], rows, e.is_sim)] if rows else []),
            "实验曲线": [pic("示波器波形", fig(f"时间 ({u})", f"幅值 ({un.pop()})" if len(un) == 1 else "幅值", ser), sim=e.is_sim)]}


KEYS = ("vpp", "max", "min", "rms", "freq", "period", "duty")


def spectrum(page) -> Parts:
    if not page._last:
        raise ValueError("频谱仪当前没有结果")
    x, s = page._last
    sim = bool(page._file and page._file.simulated) if page._is_file() else page.eng.is_sim
    a = float(s.f[-1])
    k, u = (1e6, "MHz") if a >= 2e6 else (1e3, "kHz") if a >= 2e3 else (1, "Hz")
    y = np.maximum(20 * np.log10(np.maximum(s.amp, 1e-15)), -160)
    i = np.arange(y.size)
    if y.size > 4000:
        i, y = minmax(y, 0, 900)
    m = [[n, page.m[q].v.text()] for q, n in (("f0", "基波频率"), ("a0", "基波幅值"), ("thd", "总谐波失真 THD"), ("snr", "信噪比"), ("sinad", "信纳比"), ("sfdr", "无杂散动态范围")) if page.m[q].v.text() != "—"]
    t = page.t_h
    hs = [[t.item(r, c).text() if t.item(r, c) else "" for c in range(5)] for r in range(t.rowCount())]
    return {"实验数据": [p(f"采样率 {fmt(s.fs, 'Sa/s')}，FFT 点数 {s.n}，窗函数 {s.window}，频率分辨率 {fmt(s.fs / s.n, 'Hz')}。")] + ([tbl("频谱指标", ["项目", "数值"], m, sim)] if m else []) + ([tbl("谐波", ["次数", "频率", "幅值", "占基波", "相对电平"], hs, sim)] if hs else []),
            "实验曲线": [pic("幅度谱", fig(f"频率 ({u})", "幅值 (dBV，峰值)", [dict(x=s.f[0] / k + np.asarray(i, float) * s.df / k, y=y)]), sim=sim)]}


def scale(page) -> Parts:
    if not page.hist:
        raise ValueError("电子秤当前没有数据")
    a = np.array(page.hist)
    a = a[::max(1, len(a) // 1500)]
    c, sim = page.sc.cfg, bool(page.conn and page.conn.is_sim)
    return {"实验数据": [tbl("电子秤标定系数", ["项目", "数值"], [["空秤码值", f"{c.zero:.8g} LSB"], ["灵敏度", f"{c.sens:.6g} LSB/g"], ["量程", f"{c.capacity:g} g"], ["标定来源", c.source or "未记录"]], c.simulated or sim)],
            "实验曲线": [pic("称重曲线", fig("时间 (s)", "净重 (g)", [dict(x=a[:, 0] - a[0, 0], y=a[:, 2])]), sim=sim)]}


SOURCES = {"calib": "传感器标定", "scale": "HX711 电子秤", "pid": "PID 对比", "calc": "电路计算器", "scope": "示波器波形", "spectrum": "频谱分析"}


def from_page(mid: str, page) -> Parts:
    """由功能页生成内容；没有可用数据时抛出 ValueError。"""
    if mid == "calib":
        if page.r is None:
            raise ValueError("标定数据不完整：" + page.l_warn.text())
        th = (page.w_thk.value(), page.w_thb.value()) if page.k_th.isChecked() else None
        return calib(page.r, page.drift, (list(page.zt), list(page.zy)), page.z_sim, th)
    if mid == "pid":
        return pid(page.runs)
    return {"calc": calc, "scope": scope, "spectrum": spectrum, "scale": scale}[mid](page)
