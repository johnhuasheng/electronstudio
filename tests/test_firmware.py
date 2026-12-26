"""固件例程：可移植部分与 Python 实现逐点对比；main() 在 HAL 仿真上运行（不代表真机验证）。"""
import ctypes as C
import random
import re
import shutil
import struct
import subprocess
from pathlib import Path

import pytest

from electronstudio.control.pid import PID, PIDParams
from electronstudio.io.parsers import crc16_modbus

FW = Path(__file__).resolve().parents[1] / "firmware"
CC = shutil.which("gcc")
pytestmark = pytest.mark.skipif(not CC, reason="需要 gcc")
WARN = ["-std=gnu11", "-Wall", "-Wextra", "-Werror", "-O1"]


@pytest.fixture(scope="module")
def lib(tmp_path_factory):
    so = tmp_path_factory.mktemp("fw") / "p.so"
    c = FW / "common"
    subprocess.run([CC, *WARN, "-shared", "-fPIC", f"-I{c}", str(FW / "test/host_portable.c"), str(c / "es_link.c"),
                    str(c / "es_pid.c"), "-lm", "-o", str(so)], check=True)
    so = C.CDLL(str(so))
    so.t_feed.restype = C.c_char_p
    so.t_pid.restype = C.c_float
    so.t_pid.argtypes = [C.c_float] * 2
    so.t_pid_init.argtypes = [C.c_float] * 7
    so.t_float.argtypes = [C.c_char_p, C.c_float, C.c_int]
    so.es_crc16_modbus.restype = C.c_uint16
    return so


@pytest.fixture(scope="module")
def fw(tmp_path_factory):
    if not Path("/proc/self/maps").exists():
        pytest.skip("HAL 仿真只在 Linux 上运行")
    d = tmp_path_factory.mktemp("hal")

    def run(name, end, *cmds):
        exe = d / name
        if not exe.exists():
            src = [str(p) for p in [*(FW / "common").glob("*.c"), *(FW / name).glob("*.c")]]
            objs = []
            for s in src:
                o = str(d / f"{name}_{Path(s).stem}.o")
                # Flash 地址是 32 位常数，仅在 64 位电脑上触发指针宽度警告
                subprocess.run([CC, *WARN, "-Wno-int-to-pointer-cast", "-Dmain=fw_main", f"-I{FW}/common",
                                f"-I{FW}/test/stub", f"-I{FW}/{name}", "-c", s, "-o", o], check=True)
                objs.append(o)
            subprocess.run([CC, "-std=gnu11", "-O1", f"-I{FW}/test/stub", str(FW / "test/fake_hal.c"), *objs, "-lm", "-o", str(exe)],
                           check=True)
        return subprocess.run([str(exe), str(end), *cmds], capture_output=True, timeout=20, check=True).stdout
    return run


def test_link(lib):
    def feed(b):
        return lib.t_feed(b, len(b)).decode()
    assert feed(b"KP=1.5\r\n") == "# OK KP=1.5\r\n"
    assert feed(b" kp = 2 \nSTOP\n\n") == "# OK kp = 2 \r\n# OK STOP\r\n"
    for bad in (b"KP=\n", b"KP=1x\n", b"KP=nan\n", b"KP=1e99\n", b"XX=1\n"):
        assert feed(bad).startswith("# ERR"), bad
    assert feed(b"KP=" + b"1" * 300 + b"\nSTOP\n") == "# ERR TOO LONG\r\n# OK STOP\r\n"


def test_format_and_crc(lib):
    buf = C.create_string_buffer(32)
    rnd = random.Random(1)
    vals = [0, -0.04, 0.95, 0.999, 9.996, -1.005, 123456.7, 3e9] + [rnd.uniform(-5000, 5000) for _ in range(3000)]
    for v in vals:
        f = struct.unpack("f", struct.pack("f", v))[0]
        for d in (0, 1, 2, 3):
            n = lib.t_float(buf, f, d)
            s = buf.value.decode()
            assert n == len(s) and re.fullmatch(r"-?\d+" + (rf"\.\d{{{d}}}" if d else ""), s)
            assert abs(float(s) - f) <= 0.5 * 10 ** -d + abs(f) * 2e-7 + 1e-9, (f, d, s)
    lib.t_float(buf, float("inf"), 1)
    assert buf.value == b"nan"
    for v in (0, 7, -1, 2**31 - 1, -2**31):
        lib.t_int(buf, v)
        assert int(buf.value) == v
    for n in (0, 1, 9, 203):
        b = rnd.randbytes(n)
        assert lib.es_crc16_modbus(b, C.c_size_t(n)) == crc16_modbus(b)
    assert [lib.t_sign(x) for x in (0x7FFFFF, 0x800000, 0xFFFFFF, 0)] == [8388607, -8388608, -1, 0]


def test_pid_matches_python(lib):
    p = PIDParams(kp=1.5, ki=4.0, kd=0.05, out_min=0, out_max=60, d_filter=0.1)
    py = PID(p, 0.02)
    lib.t_pid_init(p.kp, p.ki, p.kd, p.out_min, p.out_max, p.d_filter, 0.02)
    y, sat = 0.0, 0
    for k in range(600):
        sp = 50.0 if k < 300 else 10.0
        u = py.step(sp, y)
        assert lib.t_pid(sp, y) == pytest.approx(u, abs=2e-3)
        sat += u in (0, 60)
        y += (u - y) * 0.02 / 0.3
    assert sat >= 3 and abs(y - 10) < 0.5


def _rows(out):
    return [dict(kv.split(":") for kv in ln.split(",")) for ln in out.decode().split("\r\n") if ln.startswith("sp:")]


def test_motor_firmware(fw):
    hb = [f"{t}:HB" for t in range(100, 3000, 300)]
    cmds = sorted(["50:LIM=80", "60:SP=1000", "200:RUN=1", *hb], key=lambda s: int(s.split(":")[0]))
    out = fw("motor_pid", 6000, *cmds)
    r = _rows(out)
    assert len(r) == pytest.approx(300, abs=3)                       # 50 Hz
    assert all(x["run"] == "0" and float(x["out"]) == 0 for x in r[:9])   # 上电不输出
    assert max(float(x["out"]) for x in r) <= 80.0
    assert float(r[135]["pv"]) == pytest.approx(1000, rel=0.05)
    assert b"# STOP TIMEOUT" in out                                  # 最后一次心跳 2800 ms 之后 1 s 停机
    stop = next(i for i, x in enumerate(r) if i > 20 and x["run"] == "0") * 20
    assert 3780 <= stop <= 3860
    assert all(float(x["out"]) == 0 for x in r[stop // 20 + 1:])


def test_motor_rejects_bad_values(fw):
    out = fw("motor_pid", 400, "50:PWM=120", "60:KP=-1", "70:LIM=0", "80:FOO=1", "90:KP=abc", "100:STOP")
    assert out.count(b"# ERR") == 5 and out.count(b"# OK") == 1


def test_scale_firmware(fw):
    out = fw("hx711_scale", 3000, "450:ZERO=84000", "650:K=426", "1000:@HX=126813", "1500:TARE", "2000:@HX=-5").decode()
    rows = [dict(kv.split(":") for kv in ln.split(",")) for ln in out.split("\r\n") if ln.startswith("raw:")]
    assert rows[0] == {"raw": "84213", "net": "0"}                   # 未标定时不给重量
    assert {"raw": "84213", "net": "213", "w": "0.5"} in rows
    assert {"raw": "126813", "net": "42813", "w": "100.5"} in rows  # (126813-84000)/426
    assert {"raw": "126813", "net": "0", "w": "0.0"} in rows
    assert rows[-1]["raw"] == "-5"
    assert 25 <= len(rows) <= 31
    dead = fw("hx711_scale", 3500, "1000:@HX=-9999999").decode()
    assert "# HX711 no data" in dead and dead.rstrip().endswith("no data")   # 断线后不重复旧数据


def test_scale_saves_once_after_burst(fw):
    """上位机一次发出 ZERO 和 K。擦写 Flash 时 CPU 停顿，若在处理 ZERO 时立即保存，K 会丢失。"""
    out = fw("hx711_scale", 1200, "450:ZERO=84000", "451:K=426").decode()
    assert "# OK ZERO=84000" in out and "# OK K=426" in out and "# ERR" not in out
    assert out.count("@FLASH erase") == 1 and out.index("# OK K=426") < out.index("@FLASH erase")
    assert "w:0.5" in out[out.index("@FLASH erase"):]


def test_adc_frames(fw):
    out = fw("adc_scope", 40)
    assert len(out) == 40 * 205
    g = 0
    for k in range(40):
        f = out[k * 205:(k + 1) * 205]
        assert f[:3] == b"\xaa\x55\xc8" and struct.unpack("<H", f[-2:])[0] == crc16_modbus(f[:-2])
        v = struct.unpack("<100H", f[3:-2])
        for i in range(25):
            assert v[i * 4:i * 4 + 4] == tuple(c * 1000 + g % 1000 for c in range(4))
            g += 1


def test_dac_firmware(fw):
    out = fw("dac_wave", 1, "DACRUN=0", "DACN=18", "DACF=50000", "DACD=0," + ",".join(map(str, range(16))), "DACRUN=1",
             "DACD=16,4095,4096", "DACD=16,4095,7", "DACRUN=1", "DACD=0,1", "DACRUN=0").decode().splitlines()
    assert out[4] == "# ERR DACRUN=1"                                # 数据不全不得启动
    assert out[5].startswith("# ERR")                                # 超过 12 位
    n = next(x for x in out if x.startswith("@DAC n"))
    assert n == "@DAC n=18 psc=0 arr=1439: " + " ".join(map(str, [*range(16), 4095, 7]))
    assert "# ERR DACD=0,1" in out and out[-2:] == ["@DAC stop", "# OK DACRUN=0"]
    assert "@DAC irq" not in out                                      # 循环输出时不得反复进中断，否则收不到停止命令
