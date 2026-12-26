# PyInstaller 配置：目录模式（启动快，便于排查）。
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

import docx

ROOT = Path(SPECPATH).parent
datas = [(str(ROOT / d), d) for d in ("docs", "examples", "firmware") if (ROOT / d).exists()]
# python-docx 以 docx/parts/../templates 定位模板，因此 docx/parts 目录必须真实存在
datas.append((str(Path(docx.__file__).parent / "parts" / "__init__.py"), "docx/parts"))
a = Analysis(
    [str(ROOT / "run.py")],
    pathex=[str(ROOT)],
    datas=datas,
    # 功能页按名称延迟导入，静态分析找不到
    hiddenimports=collect_submodules("electronstudio") + ["PySide6.QtSvg", "PySide6.QtPrintSupport"],
    excludes=["tkinter", "PyQt5", "PyQt6", "PySide2", "IPython", "jupyter", "notebook", "pytest", "PyInstaller",
              "PySide6.QtQml", "PySide6.QtQuick"],
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, exclude_binaries=True, name="ElectronStudio", console=False, icon=str(ROOT / "scripts" / "app.ico"))
coll = COLLECT(exe, a.binaries, a.datas, name="ElectronStudio")
