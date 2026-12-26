"""生成 examples/ 中的示例数据。全部为软件合成，文件内均带“模拟数据”标记；随机噪声使用固定种子，可重复生成。"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np  # noqa: E402

from electronstudio.calib import core, fileio  # noqa: E402
from electronstudio.core.settings import write_json_atomic  # noqa: E402
from electronstudio.dsp import logic  # noqa: E402
from electronstudio.hmi import cases  # noqa: E402
from electronstudio.hmi import model as hmi  # noqa: E402
from electronstudio.io import datafile  # noqa: E402
from electronstudio.report import build, export, model  # noqa: E402

OUT = ROOT / "examples"


def folder(name: str) -> Path:
    p = OUT / name
    p.mkdir(parents=True, exist_ok=True)
    return p


def waves() -> None:
    d = folder("1-示波器与频谱")
    g = np.random.default_rng(1)
    fs = 20e3
    t = np.arange(4000) / fs
    w = 2 * np.pi * 50 * t
    y = np.stack([3 * np.sin(w), 3 * np.sin(w - 2 * np.pi / 3), 3 * np.sin(w + 2 * np.pi / 3), 1.65 + 1.65 * np.sign(np.sin(2 * w))])
    y[:3] += g.normal(0, 0.02, (3, t.size))
    datafile.save_csv(d / "三相正弦与方波_20kSa.csv", ["A 相(V)", "B 相(V)", "C 相(V)", "方波(V)"], t, y, fs, True)
    fs = 51200.0
    t = np.arange(8192) / fs
    x = 1.0 * np.sin(2 * np.pi * 1000 * t) + 0.03 * np.sin(2 * np.pi * 2000 * t) + 0.04 * np.sin(2 * np.pi * 3000 * t) + g.normal(0, 1e-3, t.size)
    datafile.save_csv(d / "含谐波正弦_THD理论值5.csv", ["u(V)"], t, x[None], fs, True, "f0=1000Hz A1=1 A2=0.03 A3=0.04")
    f = np.arange(20000) / 100e3
    v = 5 * (1 - np.exp(-f / 0.01)) + 0.05 * (np.mod(f * 50e3, 1) - 0.5)
    datafile.save_csv(d / "电源上电与纹波_100kSa.csv", ["Vout(V)"], f, v[None] + g.normal(0, 2e-3, f.size), 100e3, True)


def digital() -> None:
    d = folder("2-逻辑分析与CAN")
    logic.save_csv(d / "UART_SPI_I2C_CAN_PWM.csv", logic.demo())
    rows = ["# 模拟数据，candump 日志格式"]
    for i in range(200):
        t = 1700000000 + i * 0.01
        rows.append(f"({t:.6f}) can0 0C1#{int(2000 + 500 * np.sin(i / 20)):04X}{i % 256:02X}00")
        if i % 10 == 0:
            rows.append(f"({t + 0.002:.6f}) can0 18FF50E5#{(3700 + i % 7):04X}{(250 + i // 20):04X}0A0B0C0D")
    (d / "整车CAN_candump.log").write_text("\n".join(rows) + "\n", "utf-8")


def calibration() -> tuple[core.Result, dict, tuple]:
    d = folder("3-传感器标定")
    g = np.random.default_rng(3)
    x = np.arange(0, 5001, 1000.0)
    cols = [(k, n) for n in (1, 2, 3) for k in (core.UP, core.DOWN)]
    down = np.array([0, 90] * 3) * np.sin(x / 5000 * np.pi)[:, None]
    y = np.round(84213 + 420 * x[:, None] * (1 + 2e-8 * (x[:, None] - 2500)) + g.normal(0, 60, (6, 6)) + down)
    ds = core.Dataset(x, cols, y, "质量", "g", "码值", "LSB", True)
    fileio.save(d / "称重传感器_5kg_三次循环.csv", ds)
    r = core.analyze(ds)
    fileio.save(d / "称重传感器_5kg_三次循环.xlsx", ds, r)
    T = np.arange(0, 101, 10.0)
    R = 100 * (1 + 3.9083e-3 * T - 5.775e-7 * T**2)
    fileio.save(d / "PT100_IEC60751计算值.csv", core.Dataset(T, [(core.UP, 1)], np.round(R, 3)[:, None], "温度", "°C", "电阻", "Ω", True))
    t = np.arange(0, 1800, 5.0)
    z = np.round(84213 + t / 60 + g.normal(0, 30, t.size))
    datafile.save_csv(d / "零点漂移_30分钟.csv", ["码值(LSB)"], t, z[None], 0.2, True)
    return r, core.zero_drift(t, z, r.yfs), (t.tolist(), z.tolist())


def report(r, dr, zy) -> None:
    d = folder("4-实验报告")
    rep = model.new("称重传感器静态标定实验报告")
    rep["info"].update(课程="传感器原理与应用", 姓名="（示例）", 班级="（示例）")
    model.insert(rep, build.calib(r, dr, zy, True, (420, 84213)))
    model.save(str(d / "称重传感器静态标定.esrpt"), rep)
    export.to_docx(rep, str(d / "称重传感器静态标定.docx"))
    export.to_pdf(rep, str(d / "称重传感器静态标定.pdf"))


def projects() -> None:
    d = folder("5-上位机工程")
    for n, f in cases.CASES.items():
        hmi.save(str(d / f"{n}.eshmi"), f())
    d = folder("6-串口")
    write_json_atomic(d / "电机调试指令列表.json", [
        dict(on=True, text="LIM=60", hex=False, delay=200, name="输出限幅 60%"), dict(on=True, text="KP=0.05", hex=False, delay=100, name="比例"),
        dict(on=True, text="KI=0.2", hex=False, delay=100, name="积分"), dict(on=True, text="SP=1000", hex=False, delay=100, name="目标转速"),
        dict(on=False, text="RUN=1", hex=False, delay=100, name="启动，默认不勾选"), dict(on=True, text="STOP", hex=False, delay=100, name="停止")])


def main() -> None:
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    waves()
    digital()
    report(*calibration())
    projects()
    del app
    print("已生成：", *sorted(str(p.relative_to(OUT)) for p in OUT.rglob("*") if p.is_file()), sep="\n  ")


if __name__ == "__main__":
    main()
