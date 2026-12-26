"""主窗口：导航栏、多标签工作区、日志、状态栏、工作区保存与恢复。"""
from __future__ import annotations

import base64
import json
import time
from pathlib import Path

import psutil
from PySide6.QtCore import QByteArray, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QActionGroup, QColor, QDesktopServices, QKeySequence, QTextCharFormat
from PySide6.QtWidgets import (QButtonGroup, QDockWidget, QFrame, QLabel, QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QScrollArea,
                               QTabWidget, QToolButton, QVBoxLayout, QWidget)

from .. import APP_NAME, APP_NAME_CN, __version__
from ..core import logbus, paths
from ..core.plugin import Registry, load_external
from ..core.settings import settings, write_json_atomic
from ..io.link import hub, watcher
from ..modules import register_builtin
from ..scope.engine import engine
from . import theme
from .icons import icon
from .widgets import ModulePage, ask_open, ask_save, error

log = logbus.get("app")


class FloatWindow(QMainWindow):
    """从标签页弹出的独立窗口，关闭时回到主窗口。"""

    def __init__(self, main: "MainWindow", mid: str, page: ModulePage):
        super().__init__(None)
        self.main, self.mid, self.page = main, mid, page
        self.setWindowTitle(f"{main.reg.get(mid).title} - {APP_NAME}")
        self.setCentralWidget(page)
        self.resize(1100, 720)

    def closeEvent(self, e):
        self.takeCentralWidget()
        self.main.dock_back(self)
        e.accept()


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(f"{APP_NAME} · {APP_NAME_CN}")
        self.reg = Registry()
        register_builtin(self.reg)
        load_external(self.reg)
        self.pages: dict[str, ModulePage] = {}
        self.floats: dict[str, FloatWindow] = {}
        self._saved_pages: dict[str, dict] = {}
        self._todo: list[str] = []          # 启动后待恢复的标签页
        self._order: list[str] = []
        self._proc = psutil.Process()
        self._proc.cpu_percent()

        self.tabs = QTabWidget()
        self.tabs.setObjectName("main")
        self.tabs.setDocumentMode(True)
        self.tabs.setMovable(True)
        self.tabs.setTabsClosable(True)
        self.tabs.setIconSize(QSize(16, 16))
        self.tabs.tabCloseRequested.connect(lambda i: self.close_page(self.tabs.widget(i).mid))
        self.tabs.currentChanged.connect(self._on_tab)
        self.tabs.tabBarDoubleClicked.connect(lambda i: i >= 0 and self.pop_out(self.tabs.widget(i).mid))
        self.tabs.setToolTip("")

        self.nav = self._make_nav()
        self.nav_dock = QDockWidget("功能导航")
        self.nav_dock.setObjectName("nav")
        self.nav_dock.setTitleBarWidget(QWidget())
        self.nav_dock.setFeatures(QDockWidget.DockWidgetFeature.NoDockWidgetFeatures)
        self.nav_dock.setWidget(self.nav)
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, self.nav_dock)
        self.setCentralWidget(self.tabs)
        self.setCorner(Qt.Corner.BottomLeftCorner, Qt.DockWidgetArea.LeftDockWidgetArea)

        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(3000)
        self.log_view.setFont(theme.mono(9))
        self.log_dock = QDockWidget("运行日志")
        self.log_dock.setObjectName("log")
        self.log_dock.setWidget(self.log_view)
        self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, self.log_dock)
        self.log_dock.hide()
        logbus.bus().record.connect(self._on_log)

        self._make_actions()
        self._make_status()
        theme.bus().changed.connect(self._retheme)

        self.setMinimumSize(980, 620)
        scr = self.screen().availableGeometry()
        self.resize(min(1600, int(scr.width() * .92)), min(960, int(scr.height() * .9)))
        self._restore_session()
        watcher().start()
        hub().changed.connect(self._update_conn)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(1000)
        self._tick()
        log.info("%s %s 已启动，数据目录：%s", APP_NAME, __version__, paths.data_dir())

    # ---- 构建 ----
    def _make_nav(self) -> QWidget:
        f = QFrame()
        f.setObjectName("nav")
        l = QVBoxLayout(f)
        l.setContentsMargins(0, 6, 0, 6)
        l.setSpacing(0)
        self.nav_btns: dict[str, QToolButton] = {}
        self.nav_labels: list[QLabel] = []
        self._nav_group = QButtonGroup(self)
        self._nav_group.setExclusive(False)
        cat = None
        for s in self.reg.all():
            if s.category != cat:
                cat = s.category
                if cat:
                    t = QLabel(cat)
                    self.nav_labels.append(t)
                    l.addWidget(t)
            b = QToolButton()
            b.setText("  " + s.title)
            b.setIcon(icon(s.icon))
            b.setIconSize(QSize(19, 19))
            b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            b.setCheckable(True)
            b.setToolTip(s.tip or s.title)
            b.setSizePolicy(b.sizePolicy().Policy.Expanding, b.sizePolicy().Policy.Fixed)
            b.clicked.connect(lambda _=False, m=s.id: self.open_page(m))
            l.addWidget(b)
            self.nav_btns[s.id] = b
        l.addStretch(1)
        sc = QScrollArea()
        sc.setWidget(f)
        sc.setWidgetResizable(True)
        sc.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        sc.setFixedWidth(178)
        return sc

    def set_nav_compact(self, on: bool) -> None:
        for b in self.nav_btns.values():
            b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly if on else Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        for t in self.nav_labels:
            t.setVisible(not on)
        self.nav.setFixedWidth(50 if on else 178)
        settings().set("nav_compact", on)

    def _act(self, text: str, slot, key: str | None = None, ic: str | None = None, checkable: bool = False) -> QAction:
        a = QAction(text, self)
        if ic:
            a.setIcon(icon(ic))
            a.setProperty("ic", ic)
        if key:
            a.setShortcut(QKeySequence(key))
        a.setCheckable(checkable)
        a.triggered.connect((lambda v: slot(v)) if checkable else (lambda *_: slot()))
        return a

    def _make_actions(self) -> None:
        mb = self.menuBar()
        m = mb.addMenu("文件(&F)")
        a_open = self._act("打开工作区…", self.open_workspace, "Ctrl+Shift+O", "open")
        a_save = self._act("保存工作区…", self.save_workspace, "Ctrl+Shift+S", "save")
        a_shot = self._act("保存当前页面截图…", self.screenshot, "Ctrl+Shift+P", "camera")
        m.addActions([a_open, a_save])
        m.addSeparator()
        m.addAction(a_shot)
        m.addSeparator()
        m.addAction(self._act("退出", self.close, "Ctrl+Q"))

        m = mb.addMenu("模块(&M)")
        for i, s in enumerate(self.reg.all()):
            m.addAction(self._act(s.title, lambda x=s.id: self.open_page(x), f"Ctrl+{i}" if i < 10 else None, s.icon))

        m = mb.addMenu("视图(&V)")
        g = QActionGroup(self)
        for t, n in (("深色主题", "dark"), ("浅色主题", "light")):
            a = self._act(t, lambda _=True, x=n: theme.apply(x), checkable=True)
            a.setChecked(theme.cur().name == n)
            a.setData(n)
            g.addAction(a)
            m.addAction(a)
        self._theme_group = g
        m.addSeparator()
        a_log = self.log_dock.toggleViewAction()
        a_log.setText("运行日志")
        a_log.setShortcut("Ctrl+`")
        m.addAction(a_log)
        self.a_nav = self._act("紧凑导航栏", self.set_nav_compact, "Ctrl+B", checkable=True)
        m.addAction(self.a_nav)
        a_full = self._act("全屏", self.toggle_full, "F11", "full")
        a_reset = self._act("重置当前页面布局", self.reset_page_layout, ic="layout")
        a_pop = self._act("当前页弹出为独立窗口", lambda: self._cur() and self.pop_out(self._cur().mid), ic="popout")
        m.addActions([a_pop, a_reset, a_full])

        m = mb.addMenu("帮助(&H)")
        m.addAction(self._act("使用说明书", self.open_manual, "F1", "help"))
        m.addAction(self._act("打开数据目录", lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(paths.data_dir())))))
        m.addAction(self._act("打开示例目录", lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(paths.resource_dir() / "examples")))))
        m.addSeparator()
        m.addAction(self._act("关于", self.about))

        tb = self.addToolBar("快捷操作")
        tb.setObjectName("tb")
        tb.setMovable(False)
        tb.setIconSize(QSize(18, 18))
        tb.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.a_run = self._act("采集", self._toggle_run, "F5", "play")
        self.a_run.setToolTip("启动/停止示波器采集（F5）")
        a_theme = self._act("主题", lambda: theme.apply("light" if theme.is_dark() else "dark"), ic="theme")
        a_theme.setToolTip("切换深色/浅色主题")
        self.dev_btn = QToolButton()
        self.dev_btn.setText("虚拟设备")
        self.dev_btn.setIcon(icon("chip"))
        self.dev_btn.setProperty("ic", "chip")
        self.dev_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.dev_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.dev_btn.setToolTip("没有硬件时，启动软件模拟的下位机")
        dm = QMenu(self.dev_btn)
        from ..io.virtual import DEVICES
        for k, d in DEVICES.items():
            a = dm.addAction(d.title)
            a.setToolTip(d.desc)
            a.triggered.connect(lambda _=False, x=k: hub().ensure_virtual(x))
        dm.addSeparator()
        dm.addAction("关闭全部虚拟设备").triggered.connect(lambda *_: [hub().remove(c) for c in list(hub().items) if c.is_sim])
        dm.setToolTipsVisible(True)
        self.dev_btn.setMenu(dm)
        tb.addAction(self.a_run)
        tb.addWidget(self.dev_btn)
        tb.addSeparator()
        tb.addActions([a_open, a_save, a_shot])
        tb.addSeparator()
        tb.addActions([a_theme, a_full])
        self.toolbar = tb
        for t, x in ((a_open, "打开工作区"), (a_save, "保存工作区"), (a_shot, "截图"), (a_full, "全屏")):
            t.setIconText(x)
        engine().stateChanged.connect(lambda *_: self._update_run())

    def _make_status(self) -> None:
        sb = self.statusBar()
        sb.setSizeGripEnabled(False)
        self.st_conn, self.st_rate, self.st_scope, self.st_perf = QLabel(), QLabel(), QLabel(), QLabel()
        self.st_msg = QLabel()
        for w in (self.st_conn, self.st_rate, self.st_scope):
            sb.addWidget(w)
        sb.addWidget(self.st_msg, 1)
        b = QToolButton()
        b.setText("日志")
        b.setCheckable(True)
        b.setStyleSheet("padding:1px 8px;")
        b.toggled.connect(self.log_dock.setVisible)
        self.log_dock.visibilityChanged.connect(lambda v: b.setChecked(self.log_dock.isVisible()))
        sb.addPermanentWidget(self.st_perf)
        sb.addPermanentWidget(b)

    # ---- 页面 ----
    def _cur(self) -> ModulePage | None:
        return self.tabs.currentWidget()

    def open_page(self, mid: str, activate: bool = True) -> ModulePage | None:
        if mid in self.floats:
            self.floats[mid].raise_()
            self.floats[mid].activateWindow()
            self._sync_nav()
            return self.pages[mid]
        if mid not in self.pages:
            spec = self.reg.get(mid)
            if spec is None:
                return None
            try:
                page = spec.factory()
            except Exception as e:  # noqa: BLE001 —— 单个模块故障不应拖垮主程序
                log.exception("模块“%s”打开失败：%s", spec.title, e)
                self._sync_nav()
                return None
            page.mid, page.main = mid, self
            page._default_dock = page.saveState()
            if mid in self._saved_pages:
                try:
                    page.restore(self._saved_pages[mid])
                except Exception as e:  # noqa: BLE001
                    log.warning("模块“%s”的保存状态无法恢复：%s", spec.title, e)
            self.pages[mid] = page
            self.tabs.addTab(page, icon(spec.icon), spec.title)
        if not activate:
            return self.pages[mid]
        self.tabs.setCurrentWidget(self.pages[mid])
        self._sync_nav()
        return self.pages[mid]

    def open_all(self) -> list[str]:
        """自检：依次打开全部模块，返回失败的模块。"""
        from PySide6.QtWidgets import QApplication
        bad = []
        for s in self.reg.all():
            if self.open_page(s.id) is None:
                bad.append(s.id)
            QApplication.processEvents()
        return bad

    def close_page(self, mid: str) -> None:
        p = self.pages.pop(mid, None)
        if p is None:
            return
        self._saved_pages[mid] = p.dump()
        p.shutdown()
        self.tabs.removeTab(self.tabs.indexOf(p))
        p.deleteLater()
        self._sync_nav()

    def pop_out(self, mid: str) -> None:
        p = self.pages[mid]
        self.tabs.removeTab(self.tabs.indexOf(p))
        w = FloatWindow(self, mid, p)
        self.floats[mid] = w
        p.show()
        w.show()
        p.on_shown(True)

    def dock_back(self, w: FloatWindow) -> None:
        self.floats.pop(w.mid, None)
        if w.mid in self.pages:
            s = self.reg.get(w.mid)
            self.tabs.addTab(w.page, icon(s.icon), s.title)
            self.tabs.setCurrentWidget(w.page)

    def _on_tab(self, _i: int) -> None:
        cur = self._cur()
        for m, p in self.pages.items():
            if m not in self.floats:
                p.on_shown(p is cur)
        self._sync_nav()

    def _sync_nav(self) -> None:
        cur = self._cur()
        for m, b in self.nav_btns.items():
            b.setChecked(cur is not None and cur.mid == m)

    def reset_page_layout(self) -> None:
        p = self._cur()
        if p:
            p.restoreState(p._default_dock)

    # ---- 工作区 ----
    def workspace(self) -> dict:
        order = [self.tabs.widget(i).mid for i in range(self.tabs.count())] + list(self.floats) + [m for m in self._todo if m not in self.pages]
        if self._todo:                           # 尚未补开完就退出：保留上次的顺序
            order.sort(key=lambda m: self._order.index(m) if m in self._order else len(self._order))
        return {"format": "ElectronStudio-workspace", "version": 1, "theme": theme.cur().name, "tabs": order,
                "current": self._cur().mid if self._cur() else None,
                "geometry": base64.b64encode(bytes(self.saveGeometry())).decode(),
                "window": base64.b64encode(bytes(self.saveState())).decode(),
                "pages": {**self._saved_pages, **{m: p.dump() for m, p in self.pages.items()}}}

    def load_workspace(self, d: dict, geometry: bool = True) -> None:
        if d.get("format") != "ElectronStudio-workspace":
            raise ValueError("不是 ElectronStudio 工作区文件")
        self._todo = []
        for w in list(self.floats.values()):
            w.close()
        for m in list(self.pages):
            self.close_page(m)
        self._saved_pages = dict(d.get("pages") or {})
        if geometry and d.get("geometry"):
            self.restoreGeometry(QByteArray(base64.b64decode(d["geometry"])))
        if d.get("window"):
            self.restoreState(QByteArray(base64.b64decode(d["window"])))
        for m in d.get("tabs") or []:
            self.open_page(m)
        if d.get("current") in self.pages:
            self.open_page(d["current"])

    def save_workspace(self) -> None:
        f = ask_save(self, "保存工作区", "我的工作区.eswork", "工作区 (*.eswork)")
        if f:
            write_json_atomic(Path(f), self.workspace())
            log.info("工作区已保存：%s", f)

    def open_workspace(self) -> None:
        f = ask_open(self, "打开工作区", "工作区 (*.eswork)")
        if f:
            try:
                self.load_workspace(json.loads(Path(f).read_text(encoding="utf-8")))
            except (ValueError, OSError, KeyError) as e:
                error(self, f"工作区打开失败：{e}")

    def _session_file(self) -> Path:
        return paths.data_dir() / "session.json"

    def _restore_session(self) -> None:
        if settings().get("nav_compact"):
            self.a_nav.setChecked(True)
            self.set_nav_compact(True)
        try:
            d = json.loads(self._session_file().read_text(encoding="utf-8"))
            tabs = list(d.get("tabs") or [])
            cur = d.get("current") if d.get("current") in tabs else (tabs[0] if tabs else None)
            self.load_workspace({**d, "tabs": [cur] if cur else []})      # 先显示当前页，其余页面在窗口出现后逐个补开
            self._order, self._todo = tabs, [m for m in tabs if m != cur]
            QTimer.singleShot(150, self, self._open_next)
        except (OSError, ValueError, KeyError, AttributeError):
            pass
        if not self.pages:
            self.open_page("home")

    def _open_next(self) -> None:
        """在后台逐个恢复上次打开的标签页，保持原有顺序，不切换当前页。"""
        if not self._todo:
            return
        m = self._todo.pop(0)
        if m not in self.pages and self.open_page(m, activate=False) is not None:
            have = [self.tabs.widget(i).mid for i in range(self.tabs.count() - 1)]
            before = set(self._order[:self._order.index(m)])
            at = max((i + 1 for i, k in enumerate(have) if k in before), default=0)
            self.tabs.tabBar().moveTab(self.tabs.count() - 1, at)
            bar = self.tabs.tabBar()
            bar.setTabText(bar.currentIndex(), bar.tabText(bar.currentIndex()))     # moveTab 不会滚动标签栏；重设文字触发重排，让当前标签保持可见
        QTimer.singleShot(30, self, self._open_next)

    # ---- 杂项 ----
    def _toggle_run(self) -> None:
        e = engine()
        if e.source is None:
            self.open_page("scope")
            return
        e.stop() if e.running else e.run()

    def _update_run(self) -> None:
        r = engine().running
        self.a_run.setIcon(icon("stop" if r else "play", theme.cur().err if r else None))
        self.a_run.setText("停止" if r else "采集")

    def toggle_full(self) -> None:
        p = self._cur()
        if p is not None and hasattr(p, "toggle_full"):
            p.toggle_full()
        else:
            self.showNormal() if self.isFullScreen() else self.showFullScreen()

    def screenshot(self) -> None:
        p = self._cur()
        if not p:
            return
        f = ask_save(self, "保存截图", f"{self.reg.get(p.mid).title}_{time.strftime('%Y%m%d_%H%M%S')}.png", "PNG 图片 (*.png)")
        if f:
            p.grab().save(f)
            log.info("截图已保存：%s", f)

    def open_manual(self) -> None:
        f = paths.resource_dir() / "docs" / "使用说明书.html"
        if not f.exists():
            f = f.with_suffix(".md")
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(f)))

    def about(self) -> None:
        QMessageBox.about(self, f"关于 {APP_NAME}", f"<b>{APP_NAME} {__version__}</b><br>{APP_NAME_CN}<br><br>"
                          "核心功能完全离线运行，不上传任何数据。<br>模拟数据在界面和导出文件中均有标注。")

    def _on_log(self, level: int, name: str, msg: str, t: float) -> None:
        p = theme.cur()
        f = QTextCharFormat()
        f.setForeground(QColor(p.err if level >= 40 else p.warn if level >= 30 else p.text))
        c = self.log_view.textCursor()
        c.movePosition(c.MoveOperation.End)
        first = self.log_view.document().isEmpty()
        c.insertText(("" if first else "\n") + time.strftime("%H:%M:%S  ", time.localtime(t)) + msg, f)
        sb = self.log_view.verticalScrollBar()
        sb.setValue(sb.maximum())
        self.st_msg.setText(msg if len(msg) < 90 else msg[:88] + "…")
        self.st_msg.setStyleSheet(f"color:{p.err if level >= 40 else p.warn if level >= 30 else p.muted}")

    def _update_conn(self) -> None:
        cs = [c for c in hub().items if c.is_open]
        real, sim = sum(not c.is_sim for c in cs), sum(c.is_sim for c in cs)
        lost = sum(c.state == "lost" for c in hub().items)
        s = "未连接设备" if not cs else "  ".join(x for x in (f"真实设备 {real}" if real else "", f"虚拟设备 {sim}" if sim else "") if x)
        self.st_conn.setText("● " + s + (f"  重连中 {lost}" if lost else ""))
        p = theme.cur()
        self.st_conn.setStyleSheet(f"color:{p.err if lost else p.ok if real else p.warn if sim else p.muted}")

    def _tick(self) -> None:
        self._update_conn()
        rx = sum(c.rx_rate for c in hub().items if c.is_open)
        tx = sum(c.tx_rate for c in hub().items if c.is_open)
        self.st_rate.setText(f"↓ {rx / 1024:.1f} KB/s  ↑ {tx / 1024:.1f} KB/s" if any(c.is_open for c in hub().items) else "")
        e = engine()
        self.st_scope.setText(f"采集：{e.source_text}{'（模拟）' if e.is_sim else ''}" if e.running else "")
        try:
            mem = self._proc.memory_info().rss / 1048576
            self.st_perf.setText(f"CPU {self._proc.cpu_percent() / (psutil.cpu_count() or 1):.0f}%   内存 {mem:.0f} MB")
        except psutil.Error:
            pass

    def _retheme(self) -> None:
        for a in self.findChildren(QAction):
            if a.property("ic"):
                a.setIcon(icon(a.property("ic")))
        self.dev_btn.setIcon(icon("chip"))
        for s in self.reg.all():
            self.nav_btns[s.id].setIcon(icon(s.icon))
            if s.id in self.pages and s.id not in self.floats:
                self.tabs.setTabIcon(self.tabs.indexOf(self.pages[s.id]), icon(s.icon))
        for a in self._theme_group.actions():
            a.setChecked(a.data() == theme.cur().name)
        self._update_run()
        self._update_conn()

    def closeEvent(self, e) -> None:
        self._timer.stop()
        try:
            write_json_atomic(self._session_file(), self.workspace())
        except Exception as ex:  # noqa: BLE001 —— 保存失败不能阻止退出
            log.error("工作区自动保存失败：%s", ex)
        for w in list(self.floats.values()):
            w.takeCentralWidget()
            w.hide()
        self.floats.clear()
        for p in self.pages.values():
            try:
                p.shutdown()
            except Exception as ex:  # noqa: BLE001
                log.error("模块关闭异常：%s", ex)
        engine().shutdown()
        hub().close_all()
        watcher().stop()
        settings().save()
        super().closeEvent(e)
