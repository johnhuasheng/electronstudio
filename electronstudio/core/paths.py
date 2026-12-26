"""应用目录管理。

- 资源目录：随程序分发的只读文件（示例、固件、说明书），兼容 PyInstaller。
- 数据目录：设置、数据库、工作区。程序旁存在 ``portable.txt`` 时为便携模式。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path


def resource_dir() -> Path:
    base = getattr(sys, "_MEIPASS", None)
    return Path(base) if base else Path(__file__).resolve().parents[2]


def program_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


def data_dir() -> Path:
    env = os.environ.get("ELECTRONSTUDIO_HOME")
    if env:
        p = Path(env)
    elif (program_dir() / "portable.txt").exists():
        p = program_dir() / "userdata"
    elif sys.platform == "win32":
        p = Path(os.environ.get("APPDATA", str(Path.home()))) / "ElectronStudio"
    else:
        p = Path.home() / ".local" / "share" / "ElectronStudio"
    p.mkdir(parents=True, exist_ok=True)
    return p


def sub_dir(name: str) -> Path:
    p = data_dir() / name
    p.mkdir(parents=True, exist_ok=True)
    return p


def documents_dir() -> Path:
    """导出文件的默认目录。"""
    p = Path.home() / "Documents"
    base = p if p.exists() else Path.home()
    return base
