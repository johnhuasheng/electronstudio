"""长时间运行测试：让主程序用模拟设备连续采集，定时记录内存，判断是否持续增长。

    python scripts/soak.py run --scene full --hours 4 --out 结果目录
    python scripts/soak.py report 结果目录

场景（每个场景单独一个进程，便于定位是哪一部分在增长）：
  full     全部采集页面同时工作，每分钟换一个前台页面；最接近真实使用
  serial   串口调试助手，7 种模拟设备各占一个会话
  scope    虚拟示波器与频谱仪，4 通道软件模拟信号
  control  可视化上位机、PID 联机、电子秤（含写数据库）、Modbus 主站与从站

窗口照常绘制，但不显示在屏幕上，不影响使用电脑（因此不包含显卡合成窗口的开销）。
全部数据来自模拟设备，不打开任何串口。使用独立的数据目录，不影响平时的设置和数据库。
"""
from __future__ import annotations

import argparse
import csv
import gc
import os
import sys
import time
from pathlib import Path

ROOT = Path(os.environ.get("SOAK_ROOT") or Path(__file__).resolve().parents[1])      # 可指定另一份源码做对比
FRONT = {"full": ["scope", "serial", "spectrum", "hmi", "pid", "scale", "modbus"], "serial": ["serial"],
         "scope": ["scope", "spectrum"], "control": ["hmi", "pid", "scale", "modbus"]}
# 前一半时间用于填满各种缓存。判断依据是第 3、4 个四分之一时段内存峰值之差：
# 部分缓存满后一次删去一半，内存呈锯齿状，直接拟合斜率会受锯齿相位影响，斜率只供参考。


def slope(t: list[float], y: list[float]) -> float:
    """最小二乘斜率，单位为 y 每小时；t 为小时。"""
    n = len(t)
    mt, my = sum(t) / n, sum(y) / n
    d = sum((a - mt) ** 2 for a in t)
    return sum((a - mt) * (b - my) for a, b in zip(t, y)) / d if d else 0.0


def start_scene(win, scene: str, speed: float, modbus_port: int) -> None:
    from electronstudio.io.link import hub
    on = FRONT[scene]
    dev = lambda k: hub().ensure_virtual(k)  # noqa: E731
    if "serial" in on:
        win.open_page("serial")
        for k in ("csv", "adcbin", "hx711", "motor", "dht", "car", "adc8"):
            c = dev(k)
            if scene == "serial" and speed != 1 and k not in ("adcbin", "csv"):      # 加快低速设备，更快到达按行数计的上限
                while c.transport.dev is None:
                    time.sleep(0.01)
                c.transport.dev.rate *= speed
        for i, s in enumerate(win.pages["serial"].sessions()):
            if i % 2:
                s.tabs_rx.setCurrentWidget(s.w_vars)
    if "scope" in on:
        p = win.open_page("scope")
        if scene == "full":
            p.use_connection(dev("adcbin"), 10000.0)
            p._fill_vars(True)
        else:
            p.sp_nch.setValue(4)
        p.apply_source(True)
        win.open_page("spectrum")
    if "hmi" in on:
        p = win.open_page("hmi")
        p.open_case("多通道 ADC 采集", True)
        p.run_virtual()
        p = win.open_page("pid")
        c = dev("motor")
        p.mode.setCurrentIndex(1)
        p.w_conn.set_conn(c)
        p._bind(c)
        p = win.open_page("scale")
        c = dev("hx711")
        p.w_conn.set_conn(c)
        p._bind(c)
        p.w_zero.setValue(84213)                        # 模拟电子秤的零点与灵敏度，标定后才有称重曲线和记录
        p.w_sens.setValue(420)
        p.k_rec.setChecked(True)
        p = win.open_page("modbus")
        p.s_sport.setValue(modbus_port)
        p.toggle_slave()
        p.s_port.setValue(modbus_port)
        p.toggle()


def poke(win, scene: str, k: int) -> None:
    """每分钟的例行操作：换前台页面，电机换设定值，电子秤换砝码。"""
    on = FRONT[scene]
    win.open_page(on[k % len(on)])
    if k == 1 and "scope" in on:
        win.pages["scope"].autoset()                    # 触发电平落在波形范围内，才会保存历史帧
    if "serial" in on:
        t = win.pages["serial"].tabs
        t.setCurrentIndex(k // len(on) % t.count())
    if "hmi" in on:
        p = win.pages["pid"]
        if not p.ses.running and p.ses.online:
            p.start()
        elif k % 10 == 0:                               # 自动记录的阶跃会保留供对比，不宜过密
            p.w_sp.setValue(40 + 20 * (k // 10 % 2))
            p.send_sp()
        q = win.pages["scale"]
        if q.conn:
            q.conn.send(f"LOAD={(k % 5) * 500}\n".encode())
        m = win.pages["modbus"]
        if m.m.connected and not m.k_poll.isChecked():
            m.k_poll.setChecked(True)


def sizes(win) -> dict:
    """各处缓存的长度，用于对照内存变化。"""
    from electronstudio.scope.engine import engine
    e, r = engine(), {}
    r["示波器历史帧"] = len(e.history)
    r["示波器历史MB"] = round(e._hist_bytes / 2**20, 1)
    if p := win.pages.get("serial"):
        ss = p.sessions()
        r["变量历史行数"] = sum(getattr(s, "_nrows", None) or len(s._rows) for s in ss)
        r["终端缓存MB"] = round(sum(s.term.bytes for s in ss) / 2**20, 1)
    if p := win.pages.get("pid"):
        r["PID样本"] = len(p.ses.log)
        r["PID记录数"] = len(p.runs)
    if p := win.pages.get("scale"):
        r["称重点数"] = len(p.hist)
    if p := win.pages.get("hmi"):
        r["组态点数"] = sum(len(s.y) for s in p.cv.data.s.values())
    if p := win.pages.get("modbus"):
        r["Modbus成功"], r["Modbus失败"] = p.ok, p.bad
    return r


def run(a) -> int:
    out = Path(a.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    home = out / f"home-{a.scene}"
    home.mkdir(exist_ok=True)
    os.environ["ELECTRONSTUDIO_HOME"] = str(home)
    sys.path.insert(0, str(ROOT))
    import psutil
    from PySide6.QtCore import QEvent, QObject, Qt, QTimer

    from electronstudio.app import create_app
    app = create_app()
    from electronstudio.io.link import hub
    from electronstudio.ui.mainwindow import MainWindow
    if sys.platform == "win32":                         # 运行期间不让系统睡眠；进程结束后自动失效
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)

    class Paints(QObject):
        n = 0

        def eventFilter(self, _o, e):
            if e.type() == QEvent.Type.Paint:
                Paints.n += 1
            return False

    win = MainWindow()
    win.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    win.show()
    start_scene(win, a.scene, a.speed, a.port)
    paints = Paints()
    if "scope" in win.pages:
        win.pages["scope"].view.installEventFilter(paints)
    if "scale" in win.pages:
        win.pages["scale"].l_big.installEventFilter(paints)
    if "serial" in win.pages:
        for s in win.pages["serial"].sessions():
            s.term.viewport().installEventFilter(paints)

    me = psutil.Process()
    f = open(out / f"{a.scene}.csv", "w", newline="", encoding="utf-8-sig")
    w = csv.writer(f)
    t0 = time.monotonic()
    st = {"head": None, "k": 0, "last": t0, "gap": 0.0}

    def sample() -> None:
        m = me.memory_info()
        cs = hub().items
        r = {"小时": round((time.monotonic() - t0) / 3600, 5), "时刻": time.strftime("%H:%M:%S"), "私有MB": round(getattr(m, "private", m.rss) / 2**20, 2),
             "工作集MB": round(m.rss / 2**20, 2), "线程": me.num_threads(), "句柄": me.num_handles() if hasattr(me, "num_handles") else 0,
             "CPU%": me.cpu_percent(), "Python对象": len(gc.get_objects()), "绘制次数": Paints.n,
             "最大停顿ms": round(st["gap"] * 1000), "连接": sum(c.is_open for c in cs), "接收MB": round(sum(c.rx_bytes for c in cs) / 2**20, 2),
             "解析行": sum(c.rows for c in cs), "界面丢弃字节": sum(c.ui_dropped for c in cs), **sizes(win)}
        if sys.platform == "win32":
            import ctypes
            h = ctypes.c_void_p(-1)
            r["GDI"], r["USER"] = (ctypes.windll.user32.GetGuiResources(h, i) for i in (0, 1))
        st["gap"] = 0.0
        if st["head"] is None:
            st["head"] = list(r)
            w.writerow(["# 模拟设备数据 simulated=1", f"scene={a.scene}", f"speed={a.speed:g}", f"root={ROOT.name}"])
            w.writerow(st["head"])
        w.writerow([r.get(k, "") for k in st["head"]])
        f.flush()

    def beat() -> None:                                 # 记录界面线程的最长停顿
        n = time.monotonic()
        st["gap"] = max(st["gap"], n - st["last"] - 0.05)
        st["last"] = n

    def step() -> None:
        poke(win, a.scene, st["k"])
        st["k"] += 1

    ts = [(sample, a.interval * 1000), (beat, 50), (step, a.switch * 1000)]
    keep = []
    for fn, ms in ts:
        t = QTimer()
        t.timeout.connect(fn)
        t.start(int(ms))
        keep.append(t)
    QTimer.singleShot(3000, step)
    QTimer.singleShot(int(a.hours * 3600_000), app.quit)
    app.exec()
    for t in keep:
        t.stop()
    f.close()
    win.close()
    hub().close_all()
    print(f"{a.scene} 结束", flush=True)
    return 0


def load(p: Path) -> tuple[list[str], list[dict]]:
    with open(p, encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.reader(fh))
    head = rows[1]
    return rows[0], [dict(zip(head, r)) for r in rows[2:] if len(r) == len(head)]


def report(a) -> int:
    bad = 0
    for p in sorted(Path(a.dir).glob("*.csv")):
        info, rs = load(p)
        if len(rs) < 8:
            print(f"{p.stem}：记录太少，无法判断")
            continue
        t = [float(r["小时"]) for r in rs]
        i0 = next(i for i, v in enumerate(t) if v >= t[-1] * 0.5)
        print(f"\n== {p.stem}  {t[-1]:.2f} 小时，{len(rs)} 条记录  {' '.join(info[1:])}")
        for k in rs[0]:
            if k in ("小时", "时刻"):
                continue
            y = [float(r[k] or 0) for r in rs]
            pick = [y[min(len(y) - 1, len(y) * q // 8)] for q in range(9)]
            print(f"  {k:<10} " + " ".join(f"{v:>10g}" for v in pick) + f"   后半段每小时 {slope(t[i0:], y[i0:]):+.3g}")
        y = [float(r["私有MB"]) for r in rs]
        T = t[-1] / 4
        q = [max(v for x, v in zip(t, y) if T * k <= x <= T * (k + 1)) for k in range(4)]
        s = (q[3] - q[2]) / T
        ok = s < a.limit
        bad += not ok
        print("  四个时段的内存峰值 " + " / ".join(f"{v:.0f}" for v in q) + " MB")
        print(f"  结论：最后两个时段的峰值每小时 {s:+.2f} MB，{'稳定' if ok else '仍在增长'}（界限 {a.limit:g} MB/小时）")
    return 1 if bad else 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="模拟设备长时间采集的内存测试")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--scene", choices=list(FRONT), default="full")
    r.add_argument("--hours", type=float, default=4)
    r.add_argument("--out", required=True)
    r.add_argument("--interval", type=float, default=30, help="记录间隔，秒")
    r.add_argument("--switch", type=float, default=60, help="切换前台页面的间隔，秒")
    r.add_argument("--speed", type=float, default=1, help="低速模拟设备的加速倍数（仅用于 serial 场景）")
    r.add_argument("--port", type=int, default=15020, help="Modbus 模拟从站的本机端口")
    r.set_defaults(fn=run)
    r = sub.add_parser("report")
    r.add_argument("dir")
    r.add_argument("--limit", type=float, default=3, help="后半段允许的峰值增长，MB/小时")
    r.set_defaults(fn=report)
    x = ap.parse_args()
    raise SystemExit(x.fn(x))
