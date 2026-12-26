"""启动入口：python run.py（PyInstaller 也以此文件为入口）。"""
import sys


def _fatal(text: str) -> None:
    """界面尚未建立时的致命错误：pythonw 和 EXE 没有控制台，用系统对话框提示。"""
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, text, "ElectronStudio 无法启动", 0x10)
    elif sys.stderr:
        print(text, file=sys.stderr)


if __name__ == "__main__":
    try:
        from electronstudio.app import main
        code = main()
    except ImportError as e:
        _fatal(f"缺少运行组件：{e}\n\n请重新运行 安装.bat。")
        code = 1
    except Exception:
        import traceback
        _fatal(traceback.format_exc()[-1800:])
        code = 1
    raise SystemExit(code)
