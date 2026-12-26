"""创建独立虚拟环境并安装依赖。只使用标准库，由 安装.bat 调用。"""
from __future__ import annotations

import struct
import subprocess
import sys
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENV = ROOT / ".venv"
PY = ENV / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
MIRROR = "https://pypi.tuna.tsinghua.edu.cn/simple"
CHECK = "import PySide6.QtWidgets, pyqtgraph, numpy, scipy, sympy, pandas, serial, pymodbus, openpyxl, reportlab, docx, matplotlib, psutil"


def usable() -> bool:
    return PY.exists() and subprocess.run([str(PY), "-c", "pass"], capture_output=True).returncode == 0


def pip(*args: str) -> bool:
    cmd = [str(PY), "-m", "pip", "install", "--disable-pip-version-check", *args]
    if subprocess.run(cmd).returncode == 0:
        return True
    print("\n默认软件源下载失败，改用清华大学 PyPI 镜像重试……\n", flush=True)
    return subprocess.run([*cmd, "-i", MIRROR]).returncode == 0


def main() -> int:
    v = sys.version_info
    print(f"Python {v.major}.{v.minor}.{v.micro}，{struct.calcsize('P') * 8} 位：{sys.executable}", flush=True)
    if v < (3, 10) or struct.calcsize("P") != 8:
        print("需要 64 位 Python 3.10 或更高版本，请到 https://www.python.org/downloads/ 下载。")
        return 1
    if not usable():
        print("[1/3] 创建虚拟环境 .venv ……", flush=True)
        venv.EnvBuilder(with_pip=True, clear=ENV.exists()).create(ENV)
    else:
        print("[1/3] 已有可用的虚拟环境 .venv", flush=True)
    print("[2/3] 安装依赖（约 300 MB，需要联网）……", flush=True)
    req = "requirements-dev.txt" if "--dev" in sys.argv else "requirements.txt"
    if not pip("-r", str(ROOT / req)):
        print("\n依赖安装失败。请检查网络或代理设置后重新运行；如果提示没有适合的版本，请改用 Python 3.12。")
        return 1
    print("[3/3] 检查安装结果……", flush=True)
    r = subprocess.run([str(PY), "-c", CHECK], capture_output=True, text=True, errors="replace")
    if r.returncode:
        print(r.stderr)
        print("依赖已安装但无法导入。Windows 上通常是缺少 VC++ 运行库：https://aka.ms/vs/17/release/vc_redist.x64.exe")
        return 1
    print("\n安装完成。请双击 启动.bat 运行程序。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
