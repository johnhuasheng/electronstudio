"""传感器静态标定：拟合与静态特性指标。

指标定义参照 GB/T 18459-2001 与常用《传感器》教材。同一指标在不同教材中有不同算法，
凡有分歧处均做成选项，并在结果中写明所用公式与满量程值。样本不足时返回 None 与原因，不给出估计值。

记号：xᵢ 第 i 个标定点；yᵤ、y_d 正、反行程读数；ȳᵢ 该点全部读数的平均；ŷ(x) 参考工作直线（或曲线）。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
from numpy.polynomial import Polynomial
from scipy import stats

UP, DOWN = "正", "反"


@dataclass
class Dataset:
    """标定数据：每行一个标定点，每列一次行程。空缺为 NaN。"""
    x: np.ndarray
    cols: list[tuple[str, int]]                       # (方向, 循环序号)
    y: np.ndarray                                     # (点数, 列数)
    xname: str = "输入量"
    xunit: str = "g"
    yname: str = "输出量"
    yunit: str = "LSB"
    simulated: bool = False

    def __post_init__(self):
        self.x = np.asarray(self.x, float).reshape(-1)
        self.y = np.asarray(self.y, float).reshape(len(self.x), len(self.cols))

    def clean(self) -> "Dataset":
        """去掉没有输入值或没有任何读数的行、没有读数的列。"""
        r = np.isfinite(self.x) & np.isfinite(self.y).any(1) if self.y.size else np.zeros(len(self.x), bool)
        c = np.isfinite(self.y[r]).any(0)
        return Dataset(self.x[r], [k for k, v in zip(self.cols, c) if v], self.y[r][:, c], self.xname, self.xunit, self.yname, self.yunit, self.simulated)

    def pick(self, d: str) -> np.ndarray:
        return self.y[:, [i for i, c in enumerate(self.cols) if c[0] == d]]


@dataclass
class Options:
    method: str = "lsq"                # lsq 最小二乘 / end 端点直线 / poly 多项式
    degree: int = 2
    fs: str = "fit"                    # 满量程输出：fit 拟合线端点差 / mean 实测平均端点差 / user 指定
    fs_value: float = 0.0
    hyst_half: bool = False            # 迟滞是否取半
    rep: str = "std"                   # std 标准差法 / range 极差法
    cover: str = "2"                   # 覆盖因子：2 / 3 / t95


@dataclass
class Item:
    """一项结果：数值 + 定义 + 代入，供界面与报告共用。"""
    key: str
    name: str
    value: float | None
    unit: str = ""
    tex: str = ""                      # 定义式
    calc: str = ""                     # 代入式
    note: str = ""                     # 说明或无法计算的原因
    digits: int = 4


@dataclass
class Result:
    d: Dataset
    opt: Options
    coef: np.ndarray                   # 升幂系数，y = Σ cₖ·xᵏ
    n: int
    r2: float | None
    see: float | None                  # 残差标准差
    se: np.ndarray | None              # 系数标准误差
    yfs: float
    mean: np.ndarray
    up: np.ndarray
    down: np.ndarray
    fit: np.ndarray                    # 各标定点拟合值
    res: np.ndarray                    # 各读数残差（与 d.y 同形）
    items: list[Item] = field(default_factory=list)
    inv: np.ndarray | None = None      # 反算系数 x = Σ aₖ·yᵏ
    inv_err: float | None = None
    warns: list[str] = field(default_factory=list)

    def __getitem__(self, k: str) -> Item:
        return next(i for i in self.items if i.key == k)

    def predict(self, x):
        return np.polynomial.polynomial.polyval(np.asarray(x, float), self.coef)

    def inverse(self, y):
        return np.polynomial.polynomial.polyval(np.asarray(y, float), self.inv)

    @property
    def linear(self) -> bool:
        return len(self.coef) == 2


def r2_text(v: float | None) -> str:
    """R² 接近 1 时增加位数，避免四舍五入显示成 1。"""
    if v is None:
        return "—"
    n = 6 if v >= 1 or v < .9999 else min(12, int(-math.floor(math.log10(1 - v))) + 2)
    return f"{v:.{n}f}"


def g(v: float, n: int = 8) -> str:
    """数值 → LaTeX。"""
    s = f"{v:.{n}g}"
    if "e" in s:
        m, e = s.split("e")
        return rf"{m}\times 10^{{{int(e)}}}"
    return s


def poly_tex(c: np.ndarray, x: str = "x", n: int = 7) -> str:
    out = ""
    for k in range(len(c) - 1, -1, -1):
        v = float(c[k])
        t = g(abs(v), n) + ("" if k == 0 else rf"\,{x}" if k == 1 else rf"\,{x}^{{{k}}}")
        out += (("-" if v < 0 else "") if not out else (" - " if v < 0 else " + ")) + t
    return out


def _u(s: str) -> str:
    """单位 → LaTeX 正体。"""
    return rf"\,\mathrm{{{s.replace('%', chr(92) + '%').replace(' ', '')}}}" if s and s.isascii() else ""


def _nanmean(a: np.ndarray) -> np.ndarray:
    k = np.isfinite(a).sum(1)
    return np.where(k > 0, np.nansum(a, 1) / np.maximum(k, 1), np.nan)


def _nanstd(a: np.ndarray) -> np.ndarray:
    """样本标准差（贝塞尔公式），少于 2 个读数为 NaN。"""
    k = np.isfinite(a).sum(1)
    m = _nanmean(a)
    s = np.nansum((a - m[:, None]) ** 2, 1)
    return np.where(k > 1, np.sqrt(s / np.maximum(k - 1, 1)), np.nan)


def analyze(data: Dataset, opt: Options | None = None) -> Result:
    opt = opt or Options()
    d = data.clean()
    if len(d.x) < 2 or len(np.unique(d.x)) < 2:
        raise ValueError("至少需要 2 个不同的标定点")
    ix = np.argsort(d.x, kind="stable")
    d = Dataset(d.x[ix], d.cols, d.y[ix], d.xname, d.xunit, d.yname, d.yunit, d.simulated)
    x, y = d.x, d.y
    warns: list[str] = []
    if len(np.unique(x)) < len(x):
        warns.append("存在重复的标定点，同一输入值应填写在同一行的不同列")
    ok = np.isfinite(y)
    X = np.repeat(x[:, None], y.shape[1], 1)[ok]
    Y = y[ok]
    n = len(Y)
    mean = _nanmean(y)
    up, down = _nanmean(d.pick(UP)) if d.pick(UP).size else np.full(len(x), np.nan), _nanmean(d.pick(DOWN)) if d.pick(DOWN).size else np.full(len(x), np.nan)

    # ---- 参考工作直线 / 曲线 ----
    deg = opt.degree if opt.method == "poly" else 1
    nu = len(np.unique(x))
    if deg + 1 > nu:
        raise ValueError(f"{deg} 次多项式至少需要 {deg + 1} 个不同的标定点，当前只有 {nu} 个")
    if opt.method == "end":
        k = (mean[-1] - mean[0]) / (x[-1] - x[0])
        coef = np.array([mean[0] - k * x[0], k])
    else:
        coef = Polynomial.fit(X, Y, deg).convert().coef
        coef = np.pad(coef, (0, deg + 1 - len(coef)))
        if opt.method == "poly" and deg + 1 == nu:
            warns.append("多项式次数等于标定点数减 1，曲线必然通过各点平均值，非线性误差没有意义")
    fit = np.polynomial.polynomial.polyval(x, coef)
    res = y - fit[:, None]
    r = Y - np.polynomial.polynomial.polyval(X, coef)
    sst = float(((Y - Y.mean()) ** 2).sum())
    sse = float((r ** 2).sum())
    r2 = 1 - sse / sst if sst > 0 else None
    see, se = None, None
    if opt.method != "end" and n > deg + 1:
        see = math.sqrt(sse / (n - deg - 1))
        sc = np.abs(X).max() or 1.0
        V = np.vander(X / sc, deg + 1, increasing=True)
        se = np.sqrt(np.diag(np.linalg.pinv(V.T @ V))) * see / sc ** np.arange(deg + 1)

    # ---- 满量程输出 ----
    ux, uy = d.xunit, d.yunit
    if opt.fs == "user":
        if not opt.fs_value > 0:
            raise ValueError("请填写大于 0 的满量程输出")
        yfs = opt.fs_value
        fs_tex, fs_calc, fs_note = r"Y_{FS}", rf"Y_{{FS}} = {g(yfs)}{_u(uy)}", "由用户指定"
    else:
        a = fit if opt.fs == "fit" else mean
        yfs = abs(float(a[-1] - a[0]))
        s = r"\hat{y}" if opt.fs == "fit" else r"\bar{y}"
        fs_tex = rf"Y_{{FS}} = \left|{s}(x_{{max}}) - {s}(x_{{min}})\right|"
        fs_calc = rf"\left|{g(a[-1])} - ({g(a[0])})\right| = {g(yfs)}{_u(uy)}"
        fs_note = ("按参考工作线" if opt.fs == "fit" else "按实测平均值") + f"在标定上下限（{x[0]:g} 至 {x[-1]:g} {ux}）处的输出差"
    if yfs <= 1e-12 * float(np.abs(Y).max()):
        raise ValueError("输出没有变化，无法计算相对误差")
    def pct(v: float) -> float:
        q = v / yfs * 100
        return 0.0 if abs(q) < 1e-10 else q                                    # 舍入误差视为 0

    it: list[Item] = [Item("fs", "满量程输出", yfs, uy, fs_tex, fs_calc, fs_note, 8)]

    # ---- 灵敏度、零点 ----
    su = f"{uy}/{ux}" if ux else uy
    if deg == 1:
        if opt.method == "end":
            tex = r"k = \frac{\bar{y}_n - \bar{y}_1}{x_n - x_1}"
            calc = rf"\frac{{{g(mean[-1])} - ({g(mean[0])})}}{{{g(x[-1])} - {g(x[0])}}} = {g(coef[1])}"
        else:
            sx, sy, sxx, sxy = X.sum(), Y.sum(), (X * X).sum(), (X * Y).sum()
            tex = r"k = \frac{N\sum x_i y_i - \sum x_i \sum y_i}{N\sum x_i^2 - \left(\sum x_i\right)^2}"
            calc = rf"\frac{{{n}\times {g(sxy)} - {g(sx)}\times {g(sy)}}}{{{n}\times {g(sxx)} - ({g(sx)})^2}} = {g(coef[1])}"
        note = "拟合直线的斜率"
        if se is not None and n > 2:
            ci = stats.t.ppf(.975, n - 2) * se[1]
            note += f"；95% 置信区间 ±{ci:.3g} {su}"
        it.append(Item("k", "灵敏度", float(coef[1]), su, tex, calc, note, 6))
        it.append(Item("b", "零点输出（截距）", float(coef[0]), uy, r"b = \bar{y} - k\bar{x}" if opt.method != "end" else r"b = \bar{y}_1 - k x_1",
                       rf"{g(Y.mean() if opt.method != 'end' else mean[0])} - {g(coef[1])}\times {g(X.mean() if opt.method != 'end' else x[0])} = {g(coef[0])}", "拟合直线在 x = 0 处的输出", 6))
    else:
        dc = np.polynomial.polynomial.polyder(coef)
        ds = np.polynomial.polynomial.polyval(np.linspace(x[0], x[-1], 201), dc)
        avg = float((fit[-1] - fit[0]) / (x[-1] - x[0]))
        it.append(Item("k", "平均灵敏度", avg, su, r"\bar{k} = \frac{\hat{y}(x_n) - \hat{y}(x_1)}{x_n - x_1}", rf"\frac{{{g(fit[-1])} - ({g(fit[0])})}}{{{g(x[-1])} - {g(x[0])}}} = {g(avg)}",
                       f"多项式拟合的灵敏度随输入变化，量程内 dy/dx 为 {ds.min():.5g} 至 {ds.max():.5g} {su}", 6))
        it.append(Item("b", "零点输出（常数项）", float(coef[0]), uy, r"b = \hat{y}(0)", rf"b = {g(coef[0])}", "", 6))
    it.append(Item("r2", "决定系数 R²", r2, "", r"R^2 = 1 - \frac{\sum (y_j - \hat{y}_j)^2}{\sum (y_j - \bar{y})^2}", rf"1 - \frac{{{g(sse)}}}{{{g(sst)}}} = {'' if r2 is None else r2_text(r2)}", f"按全部 {n} 个读数计算", 12))
    it.append(Item("see", "残差标准差", see, uy, r"s = \sqrt{\frac{\sum (y_j - \hat{y}_j)^2}{N - m}}", "" if see is None else rf"\sqrt{{\frac{{{g(sse)}}}{{{n} - {deg + 1}}}}} = {g(see)}",
                   f"m = {deg + 1} 为拟合参数个数" if see is not None else ("端点直线不是最小二乘拟合，不计算" if opt.method == "end" else "读数个数不多于拟合参数个数"), 5))

    # ---- 非线性 ----
    dl = np.abs(mean - fit)
    i = int(np.argmax(dl))
    L = pct(float(dl[i]))
    name = {"lsq": "非线性误差（最小二乘直线）", "end": "非线性误差（端点直线）", "poly": "拟合偏差（多项式）"}[opt.method]
    it.append(Item("L", name, L, "%FS", r"\delta_L = \frac{\left|\bar{y}_i - \hat{y}_i\right|_{max}}{Y_{FS}}\times 100\%",
                   rf"\frac{{\left|{g(mean[i], 8)} - ({g(fit[i], 8)})\right|}}{{{g(yfs)}}}\times 100\% = {g(L, 4)}\%", f"最大偏差出现在 {x[i]:g} {ux}" + ("；多项式拟合时该项反映拟合曲线的偏差，不等同于直线的非线性误差" if opt.method == "poly" else "")))
    # ---- 迟滞 ----
    dh = np.abs(up - down)
    h2 = 2 if opt.hyst_half else 1
    tex = r"\delta_H = \frac{\left|\bar{y}_{Ui} - \bar{y}_{Di}\right|_{max}}{" + ("2" if h2 == 2 else "") + r"Y_{FS}}\times 100\%"
    H = None
    if np.isfinite(dh).any():
        i = int(np.nanargmax(dh))
        H = pct(float(dh[i])) / h2
        it.append(Item("H", "迟滞误差", H, "%FS", tex, rf"\frac{{\left|{g(up[i], 8)} - ({g(down[i], 8)})\right|}}{{{'2' + chr(92) + 'times ' if h2 == 2 else ''}{g(yfs)}}}\times 100\% = {g(H, 4)}\%",
                       f"最大差值出现在 {x[i]:g} {ux}" + ("；按正反行程差的一半计算" if h2 == 2 else "；按正反行程差的全值计算")))
    else:
        it.append(Item("H", "迟滞误差", None, "%FS", tex, "", "需要同一标定点的正行程与反行程数据"))
    # ---- 重复性 ----
    R = None
    if opt.rep == "std":
        sd = [v for k in (UP, DOWN) if d.pick(k).shape[1] for v in _nanstd(d.pick(k)).tolist()]
        nr = [int(c) for k in (UP, DOWN) if d.pick(k).shape[1] for c in np.isfinite(d.pick(k)).sum(1)]
        s2 = [(v, c) for v, c in zip(sd, nr) if v == v]
        tex = r"\delta_R = \frac{c\,s_R}{Y_{FS}}\times 100\%,\quad s_R = \sqrt{\frac{\sum (n_i - 1)s_i^2}{\sum (n_i - 1)}}"
        if s2:
            nu_ = sum(c - 1 for _, c in s2)
            sr = math.sqrt(sum(v * v * (c - 1) for v, c in s2) / nu_)
            c = {"2": 2.0, "3": 3.0}.get(opt.cover) or float(stats.t.ppf(.975, nu_))
            R = pct(c * sr)
            it.append(Item("R", "重复性误差", R, "%FS", tex, rf"\frac{{{g(c, 4)}\times {g(sr)}}}{{{g(yfs)}}}\times 100\% = {g(R, 4)}\%",
                           f"各点同向读数的样本标准差按贝塞尔公式计算，自由度 {nu_}；覆盖因子 c = {c:.4g}" + ("（t 分布 95%）" if opt.cover == "t95" else "")))
        else:
            it.append(Item("R", "重复性误差", None, "%FS", tex, "", "需要同一方向至少 2 次循环的数据"))
    else:
        tex = r"\delta_R = \frac{\Delta R_{max}}{Y_{FS}}\times 100\%"
        best = None
        for k in (UP, DOWN):
            a = d.pick(k)
            if a.shape[1]:
                cnt = np.isfinite(a).sum(1)
                for j in np.nonzero(cnt > 1)[0]:
                    v = float(np.nanmax(a[j]) - np.nanmin(a[j]))
                    if best is None or v > best[0]:
                        best = (v, k, x[j], float(np.nanmax(a[j])), float(np.nanmin(a[j])))
        if best:
            R = pct(best[0])
            it.append(Item("R", "重复性误差", R, "%FS", tex, rf"\frac{{{g(best[3], 8)} - ({g(best[4], 8)})}}{{{g(yfs)}}}\times 100\% = {g(R, 4)}\%", f"同向读数的最大极差，出现在{best[1]}行程 {best[2]:g} {ux}"))
        else:
            it.append(Item("R", "重复性误差", None, "%FS", tex, "", "需要同一方向至少 2 次循环的数据"))
    # ---- 综合 ----
    tex = r"\delta = \sqrt{\delta_L^2 + \delta_H^2 + \delta_R^2}"
    if H is not None and R is not None:
        T = math.sqrt(L * L + H * H + R * R)
        it.append(Item("T", "综合误差（方和根）", T, "%FS", tex, rf"\sqrt{{({g(L, 4)})^2 + ({g(H, 4)})^2 + ({g(R, 4)})^2}} = {g(T, 4)}\%", "各分项按独立误差合成"))
    else:
        it.append(Item("T", "综合误差（方和根）", None, "%FS", tex, "", "缺少" + "、".join(k for k, v in (("迟滞", H), ("重复性", R)) if v is None) + "数据，不能合成"))
    # ---- 反算 ----
    inv = err = None
    if deg == 1:
        if coef[1] != 0:
            inv = np.array([-coef[0] / coef[1], 1 / coef[1]])
    elif np.all(np.diff(fit) > 0) or np.all(np.diff(fit) < 0):
        inv = Polynomial.fit(Y, X, deg).convert().coef
        inv = np.pad(inv, (0, deg + 1 - len(inv)))
    else:
        warns.append("拟合曲线不单调，无法由输出唯一反算输入")
    if inv is not None:
        err = float(np.abs(np.polynomial.polynomial.polyval(Y, inv) - X).max())
    return Result(d, opt, coef, n, r2, see, se, yfs, mean, up, down, fit, res, it, inv, err, warns)


def zero_drift(t: np.ndarray, y: np.ndarray, yfs: float, xspan: float = 0.0, win: int = 5) -> dict:
    """零点漂移：零输入下输出相对初值的最大变化。以 win 点滑动平均抑制噪声。

    δ₀ = |ȳ₀(t) − ȳ₀(0)|max / Y_FS × 100%
    """
    t, y = np.asarray(t, float), np.asarray(y, float)
    ok = np.isfinite(t) & np.isfinite(y)
    t, y = t[ok], y[ok]
    if len(y) < 2 or t[-1] <= t[0]:
        raise ValueError("至少需要 2 个不同时刻的零点读数")
    if yfs <= 0:
        raise ValueError("满量程输出必须大于 0")
    w = win if len(y) >= 4 * win else 1
    ys = np.convolve(y, np.ones(w) / w, "valid")
    ts = np.convolve(t, np.ones(w) / w, "valid")
    dv = ys - ys[0]
    i = int(np.argmax(np.abs(dv)))
    k = float(np.polyfit(t - t[0], y, 1)[0])
    return dict(t=ts, y=ys, max=float(dv[i]), at=float(ts[i] - t[0]), pct=abs(float(dv[i])) / yfs * 100, rate=k * 3600, span=float(t[-1] - t[0]), win=w)


def histogram(res: np.ndarray) -> dict:
    """残差分布：直方图与正态参数；样本不少于 8 个时做 Shapiro-Wilk 正态性检验。"""
    r = res[np.isfinite(res)]
    if len(r) < 3:
        raise ValueError("残差个数不足 3 个")
    k = max(3, min(30, int(math.ceil(math.log2(len(r)) + 1))))
    c, e = np.histogram(r, k)
    s = float(r.std(ddof=1))
    p = float(stats.shapiro(r).pvalue) if 8 <= len(r) <= 5000 and s > 0 else None
    return dict(count=c, edges=e, mean=float(r.mean()), std=s, n=len(r), p=p)


def cf(v: float) -> str:
    """C 单精度常量。"""
    s = f"{v:.9g}"
    return (s if any(c in s for c in ".e") else s + ".0") + "f"


def c_code(r: Result, name: str = "sensor") -> str:
    """STM32 端换算函数。单精度浮点，多项式用秦九韶算法。"""
    if r.inv is None:
        raise ValueError("拟合曲线不单调，不能生成反算代码")
    d = r.d
    sim = "\n * 注意：本组系数由模拟数据得到，不能用于真实传感器。" if d.simulated else ""
    head = f"/* 由标定数据生成：{d.yname}({d.yunit}) -> {d.xname}({d.xunit})\n * 标定范围 {d.x[0]:g} ~ {d.x[-1]:g} {d.xunit}，反算最大误差 {r.inv_err:.4g} {d.xunit}{sim}\n */\n"
    if r.linear:
        return head + (f"#define {name.upper()}_ZERO   ({cf(r.coef[0])})   /* 零点输出 */\n#define {name.upper()}_SENS   ({cf(r.coef[1])})   /* 灵敏度 {d.yunit}/{d.xunit} */\n\n"
                       f"static inline float {name}_convert(float y)\n{{\n    return (y - {name.upper()}_ZERO) / {name.upper()}_SENS;\n}}\n")
    m, s = float(np.nanmean(r.d.y)), float(np.nanstd(r.d.y)) or 1.0
    q = Polynomial(r.inv)(Polynomial([m, s])).coef                       # 归一化后系数量级相近，单精度不丢精度
    b = "0.0f"
    for i, v in enumerate(q[::-1]):
        b = f"{cf(v)}" if i == 0 else f"({b}) * u + {cf(v)}" if i > 1 else f"{b} * u + {cf(v)}"
    return head + f"static inline float {name}_convert(float y)\n{{\n    const float u = (y - {cf(m)}) / {cf(s)};\n    return {b.replace('+ -', '- ')};\n}}\n"
