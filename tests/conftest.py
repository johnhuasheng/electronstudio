import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["ELECTRONSTUDIO_HOME"] = tempfile.mkdtemp(prefix="es-test-")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import logging  # noqa: E402

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def no_unhandled_exceptions():
    """界面回调中的异常会被主程序的全局钩子记入日志，这里让测试失败而不是悄悄放过。"""
    seen = []

    class H(logging.Handler):
        def emit(self, r):
            if "未处理的异常" in r.getMessage() or r.getMessage().startswith("模块“"):
                seen.append(self.format(r))
    h = H()
    logging.getLogger("es").addHandler(h)
    yield
    logging.getLogger("es").removeHandler(h)
    assert not seen, seen[0]


@pytest.fixture(autouse=True, scope="module")
def fresh_session():
    """上一个测试文件关闭窗口时会保存工作区，不能带到下一个文件。"""
    (Path(os.environ["ELECTRONSTUDIO_HOME"]) / "session.json").unlink(missing_ok=True)
    yield


@pytest.fixture(autouse=True)
def no_modal_boxes(monkeypatch):
    """没有预期的弹窗会让测试永远等待点击，这里直接报错。需要弹窗的测试自行替换这些函数。"""
    from PySide6.QtWidgets import QMessageBox
    for n in ("warning", "critical", "information", "question"):
        def box(*a, _n=n, **k):
            raise AssertionError(f"未预期的弹窗 {_n}：{a[1:3]}")
        monkeypatch.setattr(QMessageBox, n, box)
