"""打包并自检。用虚拟环境中的 Python 运行；由 打包EXE.bat 调用。

EXE 必须在 Windows 上生成，PyInstaller 不支持交叉打包。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main() -> int:
    from electronstudio import __version__
    print("[1/3] PyInstaller 打包……", flush=True)
    r = subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--log-level", "WARN",
                        "--distpath", str(ROOT / "dist"), "--workpath", str(ROOT / "build"), str(ROOT / "scripts" / "electronstudio.spec")])
    if r.returncode:
        print("打包失败，请查看上方信息。")
        return 1
    out = ROOT / "dist" / "ElectronStudio"
    exe = out / ("ElectronStudio.exe" if sys.platform == "win32" else "ElectronStudio")
    print("[2/3] 启动自检：打开全部功能页……", flush=True)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as home:
        try:
            code = subprocess.run([str(exe), "--selftest"], timeout=180, env={**os.environ, "ELECTRONSTUDIO_HOME": home}).returncode
        except subprocess.TimeoutExpired:
            code = -1
        if code:
            log = Path(home) / "logs" / "electronstudio.log"
            print(log.read_text("utf-8", "replace")[-4000:] if log.exists() else "没有生成日志")
            print(f"自检未通过（返回码 {code}）。")
            return 1
    print("[3/3] 压缩……", flush=True)
    z = shutil.make_archive(str(ROOT / "dist" / f"ElectronStudio-{__version__}-{sys.platform}"), "zip", out.parent, out.name)
    size = sum(f.stat().st_size for f in out.rglob("*") if f.is_file()) / 1e6
    print(f"\n打包完成，自检通过。\n程序目录：{out}（{size:.0f} MB）\n压缩包：{z}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
