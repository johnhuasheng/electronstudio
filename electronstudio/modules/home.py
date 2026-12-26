"""起始页：常用入口、无硬件快速体验、最近日志提示。"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QGridLayout, QLabel, QMessageBox, QScrollArea, QVBoxLayout, QWidget

from .. import APP_NAME, APP_NAME_CN, __version__
from ..io.link import hub
from ..ui import theme
from ..ui.icons import pixmap
from ..ui.widgets import ModulePage, button, label, row

DEMOS = [
    ("四通道实时波形", "软件模拟信号源，体验触发、游标与自动测量", "scope", "demo_scope"),
    ("串口收发与解析", "启动虚拟串口，查看 CSV 数据解析", "serial", "demo_serial"),
    ("高速 ADC 二进制帧", "10 kSa/s × 4 通道，经虚拟串口送入示波器", "chip", "demo_adc"),
    ("STM32 电子秤上位机", "组态画面连接虚拟 HX711，放砝码、去皮", "hmi", "demo_hmi"),
    ("逻辑协议解码", "UART、SPI、I²C、CAN、PWM 合成信号", "logic", "demo_logic"),
    ("称重传感器标定", "载入示例数据，计算灵敏度与各项误差", "calib", "demo_calib"),
]


class HomePage(ModulePage):
    def __init__(self) -> None:
        super().__init__()
        self._icons: list[tuple[QLabel, str, int]] = []
        body = QWidget()
        self.l = QVBoxLayout(body)
        self.l.setContentsMargins(36, 28, 36, 28)
        self.l.setSpacing(14)
        s = QScrollArea()
        s.setWidget(body)
        s.setWidgetResizable(True)
        self.setCentralWidget(s)
        self._built = False

    def _pm(self, name: str, size: int) -> QLabel:
        w = QLabel()
        self._icons.append((w, name, size))
        w.setPixmap(pixmap(name, theme.cur().accent, size, self.devicePixelRatioF()))
        w.setFixedWidth(size + 6)
        return w

    def on_shown(self, visible: bool) -> None:
        if visible and not self._built:
            self._built = True
            self._build()

    def _card(self, ic: str, title: str, desc: str, slot, action: str = "打开") -> QFrame:
        f = QFrame()
        f.setObjectName("card")
        g = QGridLayout(f)
        g.setContentsMargins(14, 12, 14, 12)
        g.setHorizontalSpacing(10)
        g.addWidget(self._pm(ic, 26), 0, 0, 2, 1, Qt.AlignmentFlag.AlignTop)
        g.addWidget(label(title, "h2"), 0, 1)
        g.addWidget(label(desc, "muted", True), 1, 1)
        g.addWidget(button(action, slot), 0, 2, 2, 1, Qt.AlignmentFlag.AlignVCenter)
        g.setColumnStretch(1, 1)
        return f

    def _build(self) -> None:
        self.l.addWidget(row(self._pm("logo", 40), label(f"<span style='font-size:18pt;font-weight:600'>{APP_NAME}</span>"
                                                         f"<span style='color:{theme.cur().muted}'>　{APP_NAME_CN}　{__version__}</span>"), None))
        demos = [d for d in DEMOS if self.main.reg.get({"demo_adc": "scope"}.get(d[3], d[2]))]
        self.l.addWidget(label("无需硬件，快速体验", "h2"))
        g = QGridLayout()
        g.setSpacing(12)
        for i, (t, d, ic, fn) in enumerate(demos):
            g.addWidget(self._card(ic, t, d, getattr(self, fn), "启动"), i // 3, i % 3)
        for c in range(3):
            g.setColumnStretch(c, 1)
        self.l.addLayout(g)
        cats: dict[str, list] = {}
        for s in self.main.reg.all():
            if s.id != "home":
                cats.setdefault(s.category, []).append(s)
        for c, ms in cats.items():
            self.l.addWidget(label(c, "h2"))
            g = QGridLayout()
            g.setSpacing(12)
            for i, s in enumerate(ms):
                g.addWidget(self._card(s.icon, s.title, s.tip, lambda x=s.id: self.main.open_page(x)), i // 3, i % 3)
            for k in range(3):
                g.setColumnStretch(k, 1)
            self.l.addLayout(g)
        self.l.addWidget(label("快捷键：F5 启动/停止采集　F11 全屏　Ctrl+1…9 切换模块　Ctrl+` 日志　F1 说明书。双击标签页可弹出为独立窗口。", "muted", True))
        self.l.addStretch(1)

    def demo_scope(self) -> None:
        from ..ui.widgets import set_combo
        p = self.main.open_page("scope")
        set_combo(p.c_src, "sim")
        p.apply_source(True)

    def demo_serial(self) -> None:
        self.main.open_page("serial")
        hub().ensure_virtual("csv")

    def demo_adc(self) -> None:
        from PySide6.QtCore import QTimer
        c = hub().ensure_virtual("adcbin")
        p = self.main.open_page("scope")

        def go():
            p.use_connection(c, 10000)
            p.view.tdiv = 5e-3
            p._time_changed()
            p.apply_source(True)
        QTimer.singleShot(700, go)

    def demo_hmi(self) -> None:
        p = self.main.open_page("hmi")
        if p.cv.running:
            return
        p.open_case("STM32 电子秤")
        if p.cv.d["name"] == "STM32 电子秤":          # 用户可能选择保留未保存的工程
            p.run_virtual()

    def demo_logic(self) -> None:
        self.main.open_page("logic").load_demo()

    def demo_calib(self) -> None:
        from ..core import paths
        p = self.main.open_page("calib")
        if p.r is not None and QMessageBox.question(self, "载入示例", "标定页已有数据，载入示例会将其覆盖，是否继续？") != QMessageBox.StandardButton.Yes:
            return
        p.load_file(str(paths.resource_dir() / "examples" / "3-传感器标定" / "称重传感器_5kg_三次循环.csv"))

    def on_theme(self) -> None:
        for w, n, s in self._icons:
            w.setPixmap(pixmap(n, theme.cur().accent, s, self.devicePixelRatioF()))
