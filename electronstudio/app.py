"""应用入口：初始化日志、主题、模块注册，创建主窗口。"""
from __future__ import annotations

import os
import sys


def create_app():
    from PySide6.QtCore import QLibraryInfo, QLocale, Qt, QTranslator
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtWidgets import QApplication

    os.environ.setdefault("PYQTGRAPH_QT_LIB", "PySide6")
    # 数学库默认按处理器线程数各预留约 30 MB，28 线程的电脑一启动就占用 1.5 GB 提交内存；须在导入 numpy 之前设置
    os.environ.setdefault("OPENBLAS_NUM_THREADS", "4")
    sys.setswitchinterval(0.001)     # 默认 5 ms，采集线程繁忙时界面线程会被拖慢到掉帧
    # 125%/150% 等非整数缩放按实际比例渲染，文字和波形不发虚
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    if sys.platform == "win32":
        import ctypes
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("ElectronStudio.Desktop")
        except (AttributeError, OSError):
            pass
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName("ElectronStudio")
    app.setStyle("Fusion")
    tr = QTranslator(app)
    if tr.load(QLocale(QLocale.Language.Chinese, QLocale.Country.China), "qtbase", "_",
               QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)):
        app.installTranslator(tr)
    from .core import logbus
    from .ui import theme
    from .ui.icons import icon
    logbus.setup()
    theme.apply()
    app.setWindowIcon(icon("logo", "#3d8bf2"))
    return app


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    app = create_app()
    from .ui.mainwindow import MainWindow
    win = MainWindow()
    win.show()
    if "--selftest" in argv:                 # 打包后冒烟测试：打开全部模块后退出
        from PySide6.QtCore import QTimer

        def run():
            failed = win.open_all()
            try:
                _selftest_exports()
            except Exception:  # noqa: BLE001 —— 自检需要报告任何错误
                import logging
                logging.getLogger("es").exception("自检：导出失败")
                failed.append("export")
            print("SELFTEST", "FAIL " + ",".join(failed) if failed else "OK", flush=True)
            win.close()
            app.exit(1 if failed else 0)
        QTimer.singleShot(300, run)
    return app.exec()


def _selftest_exports() -> None:
    """验证打包后仍能找到 Word 模板、字体与绘图后端，并能导入数据文件。"""
    import tempfile
    from pathlib import Path

    from .calib import core, fileio
    from .report import build, export, model
    d = core.Dataset([0, 1, 2, 3, 4], [(core.UP, 1), (core.DOWN, 1)], [[0, 0.1], [1, 1.1], [2, 2.2], [3, 3.1], [4, 4]], simulated=True)
    r = model.new("自检")
    model.insert(r, build.calib(core.analyze(d)))
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as t:
        for ext, f in (("docx", export.to_docx), ("pdf", export.to_pdf), ("xlsx", export.to_xlsx)):
            p = Path(t) / f"r.{ext}"
            f(r, str(p))
            if p.stat().st_size < 2000:
                raise RuntimeError(f"{ext} 文件过小")
        fileio.save(Path(t) / "c.xlsx", d)
        fileio.load(Path(t) / "c.xlsx")
