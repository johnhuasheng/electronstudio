"""主题：由一组语义色生成整套 QSS；深色为默认，另有浅色。"""
from __future__ import annotations

from dataclasses import dataclass

import pyqtgraph as pg
from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QColor, QFont, QFontDatabase, QPalette
from PySide6.QtWidgets import QApplication

from ..core.settings import settings


@dataclass(frozen=True)
class Palette:
    name: str
    bg: str           # 主窗口
    panel: str        # 面板
    raised: str       # 按钮、表头
    field: str        # 输入框
    border: str
    text: str
    muted: str
    accent: str
    accent_soft: str
    on_accent: str
    ok: str
    warn: str
    err: str
    plot: str         # 波形区背景
    grid: str
    plot_text: str


DARK = Palette("dark", "#1c1e22", "#23262b", "#2d3137", "#191b1f", "#383d45", "#d9dde3", "#8d96a3",
               "#3d8bf2", "#263a55", "#ffffff", "#3fb768", "#e0a43a", "#e5605a", "#0d0f12", "#9aa4b2", "#c4cbd5")
LIGHT = Palette("light", "#eef0f3", "#f9fafb", "#e6e9ee", "#ffffff", "#cfd5dd", "#20262e", "#5d6775",
                "#1f6fd6", "#d7e6fa", "#ffffff", "#1f8f4a", "#a86c00", "#c93a34", "#ffffff", "#5a6472", "#39424e")

# 示波器 16 通道颜色：深色底用高亮度，浅色底用加深版本
CH_DARK = ["#f5d90a", "#22d3ee", "#5be37d", "#c58af9", "#ff9f43", "#ff6b81", "#7aa2ff", "#b8e04a",
           "#f48fd0", "#4fd1b5", "#e8c39e", "#9ad0f5", "#ffb3a7", "#a3a8f0", "#d6d6d6", "#e0b400"]
CH_LIGHT = ["#b08900", "#0787a0", "#1d8a3c", "#8439c6", "#c4620a", "#cc2f48", "#2f58c9", "#5f8a00",
            "#b83f90", "#0f8a70", "#8a5a2b", "#3178a8", "#b65445", "#5257b8", "#5c5c5c", "#8c7000"]


class ThemeBus(QObject):
    changed = Signal()


_bus = ThemeBus()
_cur = DARK


def bus() -> ThemeBus:
    return _bus


def cur() -> Palette:
    return _cur


def is_dark() -> bool:
    return _cur is DARK


def ch_colors() -> list[str]:
    return CH_DARK if is_dark() else CH_LIGHT


def map_color(c: str) -> str:
    """把默认通道色映射到当前主题的对应色；用户自定义色保持不变。"""
    c = c.lower()
    a, b = (CH_LIGHT, CH_DARK) if is_dark() else (CH_DARK, CH_LIGHT)
    return b[a.index(c)] if c in a else c


UI_FONTS = ["Microsoft YaHei UI", "Microsoft YaHei", "PingFang SC", "Noto Sans CJK SC", "Source Han Sans SC", "WenQuanYi Zen Hei"]
MONO_FONTS = ["Cascadia Mono", "Consolas", "DejaVu Sans Mono", "Noto Sans Mono CJK SC"]


def _pick(cands: list[str]) -> str:
    have = set(QFontDatabase.families())
    return next((f for f in cands if f in have), cands[0])


def mono(size: float = 9.5) -> QFont:
    f = QFont(_pick(MONO_FONTS))
    f.setFamilies([_pick(MONO_FONTS), _pick(UI_FONTS)])
    f.setPointSizeF(size)
    f.setStyleHint(QFont.StyleHint.Monospace)
    return f


def ui_font(size: float = 9.5, bold: bool = False) -> QFont:
    f = QFont(_pick(UI_FONTS))
    f.setPointSizeF(size)
    f.setBold(bold)
    return f


def qss(p: Palette) -> str:
    from .icons import icon_file
    down, up_, check = (icon_file(n, c) for n, c in (("chev-down", p.muted), ("chev-up", p.muted), ("check", p.on_accent)))
    right = icon_file("chev-right", p.muted)
    left = icon_file("left", p.muted)
    close, floating = icon_file("close", p.muted), icon_file("popout", p.muted)
    return f"""
* {{ outline: 0; }}
QWidget {{ background: {p.bg}; color: {p.text}; }}
QMainWindow::separator {{ background: {p.bg}; width: 5px; height: 5px; }}
QMainWindow::separator:hover {{ background: {p.accent}; }}
QLabel, QCheckBox, QRadioButton {{ background: transparent; }}
QLabel[role="muted"] {{ color: {p.muted}; }}
QLabel[role="title"] {{ font-size: 13pt; font-weight: 600; }}
QLabel[role="h2"] {{ font-size: 10.5pt; font-weight: 600; }}
QLabel[role="warn"] {{ color: {p.warn}; }}
QLabel[role="err"] {{ color: {p.err}; }}
QLabel[role="ok"] {{ color: {p.ok}; }}
QLabel[role="sim"] {{ color: {p.warn}; border: 1px solid {p.warn}; border-radius: 3px; padding: 1px 6px; }}
QLabel[role="real"] {{ color: {p.ok}; border: 1px solid {p.ok}; border-radius: 3px; padding: 1px 6px; }}
QToolTip {{ background: {p.raised}; color: {p.text}; border: 1px solid {p.border}; padding: 4px; }}
QMenuBar {{ background: {p.panel}; border-bottom: 1px solid {p.border}; }}
QMenuBar::item {{ padding: 5px 10px; background: transparent; }}
QMenuBar::item:selected, QMenu::item:selected {{ background: {p.accent_soft}; }}
QMenu {{ background: {p.panel}; border: 1px solid {p.border}; padding: 4px; }}
QMenu::item {{ padding: 5px 26px 5px 22px; border-radius: 3px; }}
QMenu::item:disabled {{ color: {p.muted}; }}
QMenu::separator {{ height: 1px; background: {p.border}; margin: 4px 6px; }}
QToolBar {{ background: {p.panel}; border: 0; border-bottom: 1px solid {p.border}; spacing: 3px; padding: 3px 6px; }}
QToolBar::separator {{ width: 1px; background: {p.border}; margin: 4px 5px; }}
QStatusBar {{ background: {p.panel}; border-top: 1px solid {p.border}; }}
QStatusBar::item {{ border: 0; }}
QStatusBar QLabel {{ color: {p.muted}; padding: 0 6px; }}
QPushButton, QToolButton {{ background: {p.raised}; border: 1px solid {p.border}; border-radius: 4px; padding: 4px 11px; }}
QToolButton {{ padding: 4px 7px; }}
QToolBar QToolButton {{ background: transparent; border-color: transparent; }}
QPushButton:hover, QToolButton:hover {{ border-color: {p.accent}; }}
QPushButton:pressed, QToolButton:pressed {{ background: {p.accent_soft}; }}
QPushButton:checked, QToolButton:checked {{ background: {p.accent_soft}; border-color: {p.accent}; }}
QPushButton:disabled, QToolButton:disabled {{ color: {p.muted}; border-color: {p.border}; background: {p.panel}; }}
QPushButton[kind="primary"] {{ background: {p.accent}; color: {p.on_accent}; border-color: {p.accent}; }}
QPushButton[kind="primary"]:disabled {{ background: {p.raised}; color: {p.muted}; border-color: {p.border}; }}
QPushButton[kind="danger"] {{ background: {p.err}; color: #ffffff; border-color: {p.err}; }}
QPushButton[kind="danger"]:disabled {{ background: {p.raised}; color: {p.muted}; border-color: {p.border}; }}
QToolButton::menu-indicator {{ image: none; }}
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit, QTextEdit, QTextBrowser, QDateTimeEdit {{
  background: {p.field}; border: 1px solid {p.border}; border-radius: 4px; padding: 3px 6px;
  selection-background-color: {p.accent}; selection-color: {p.on_accent}; }}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus, QPlainTextEdit:focus, QTextEdit:focus {{ border-color: {p.accent}; }}
QLineEdit[invalid="true"], QDoubleSpinBox[invalid="true"] {{ border-color: {p.err}; }}
QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QComboBox:disabled {{ color: {p.muted}; background: {p.panel}; }}
QComboBox::drop-down {{ border: 0; width: 20px; }}
QComboBox::down-arrow {{ image: url({down}); width: 12px; height: 12px; }}
QComboBox QAbstractItemView {{ background: {p.panel}; border: 1px solid {p.border}; selection-background-color: {p.accent_soft}; selection-color: {p.text}; }}
QSpinBox, QDoubleSpinBox {{ padding-right: 18px; }}
QSpinBox::up-button, QDoubleSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::down-button {{ background: transparent; border: 0; width: 16px; }}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{ image: url({up_}); width: 9px; height: 9px; }}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{ image: url({down}); width: 9px; height: 9px; }}
QCheckBox::indicator, QTreeView::indicator, QTableView::indicator, QListView::indicator {{ width: 14px; height: 14px; border: 1px solid {p.muted}; border-radius: 3px; background: {p.field}; }}
QCheckBox::indicator:checked, QTreeView::indicator:checked, QTableView::indicator:checked, QListView::indicator:checked {{ background: {p.accent}; border-color: {p.accent}; image: url({check}); }}
QRadioButton::indicator {{ width: 13px; height: 13px; border: 1px solid {p.muted}; border-radius: 7px; background: {p.field}; }}
QRadioButton::indicator:checked {{ background: {p.accent}; border: 3px solid {p.field}; }}
QTabWidget::pane {{ border: 1px solid {p.border}; top: -1px; }}
QTabBar {{ background: transparent; qproperty-drawBase: 0; }}
QTabBar::tab {{ background: transparent; color: {p.muted}; padding: 6px 14px; border: 0; border-bottom: 2px solid transparent; }}
QTabBar::tab:selected {{ color: {p.text}; border-bottom-color: {p.accent}; }}
QTabBar::tab:hover {{ color: {p.text}; }}
QTabBar::close-button {{ image: url({close}); width: 12px; height: 12px; }}
QTabBar::close-button:hover {{ background: {p.border}; border-radius: 3px; }}
QTabBar QToolButton {{ background: {p.panel}; border: 1px solid {p.border}; border-radius: 0; padding: 0; }}
QTabBar QToolButton::left-arrow {{ image: url({left}); width: 12px; height: 12px; }}
QTabBar QToolButton::right-arrow {{ image: url({right}); width: 12px; height: 12px; }}
QTabWidget#main::pane {{ border: 0; border-top: 1px solid {p.border}; }}
QTabWidget#main > QTabBar {{ background: {p.panel}; }}
QTabWidget#main > QTabBar::tab {{ padding: 7px 14px; border-right: 1px solid {p.border}; border-bottom: 0; border-top: 2px solid transparent; }}
QTabWidget#main > QTabBar::tab:selected {{ background: {p.bg}; border-top-color: {p.accent}; }}
QDockWidget {{ titlebar-close-icon: url({close}); titlebar-normal-icon: url({floating}); font-weight: 600; }}
QDockWidget::title {{ background: {p.panel}; padding: 6px 8px; border: 1px solid {p.border}; border-bottom: 0; }}
QDockWidget > QWidget {{ background: {p.panel}; }}
QDockWidget::close-button, QDockWidget::float-button {{ background: transparent; border: 0; padding: 1px; }}
QScrollArea {{ border: 0; }}
QScrollArea#panel {{ background: {p.panel}; border: 1px solid {p.border}; border-top: 0; }}
QWidget#panelBody, QWidget#panelBody QWidget#row {{ background: {p.panel}; }}
QGroupBox {{ background: {p.panel}; border: 1px solid {p.border}; border-radius: 5px; margin-top: 24px; padding: 4px 4px 4px 4px; font-weight: 600; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 1px; top: 2px; padding: 0 2px; color: {p.muted}; background: transparent; }}
QGroupBox QWidget {{ font-weight: normal; }}
QGroupBox QWidget#row {{ background: transparent; }}
QHeaderView {{ background: {p.panel}; }}
QHeaderView::section {{ background: {p.raised}; color: {p.text}; border: 0; border-right: 1px solid {p.border}; border-bottom: 1px solid {p.border}; padding: 4px 7px; }}
QTableCornerButton::section {{ background: {p.raised}; border: 0; }}
QTableView, QTreeView, QListView {{ background: {p.field}; alternate-background-color: {p.panel}; gridline-color: {p.border}; border: 1px solid {p.border}; selection-background-color: {p.accent_soft}; selection-color: {p.text}; }}
QTableView QLineEdit {{ padding: 0 2px; border-radius: 0; }}
QTreeView::item, QListView::item {{ padding: 3px; }}
QTreeView::branch:has-children:closed {{ image: url({right}); }}
QTreeView::branch:has-children:open {{ image: url({down}); }}
QScrollBar:vertical {{ background: transparent; width: 11px; margin: 0; }}
QScrollBar:horizontal {{ background: transparent; height: 11px; margin: 0; }}
QScrollBar::handle {{ background: {p.border}; border-radius: 4px; margin: 2px; }}
QScrollBar::handle:vertical {{ min-height: 28px; }}
QScrollBar::handle:horizontal {{ min-width: 28px; }}
QScrollBar::handle:hover {{ background: {p.muted}; }}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; border: 0; width: 0; height: 0; }}
QSlider::groove:horizontal {{ height: 4px; background: {p.border}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {p.accent}; border-radius: 2px; }}
QSlider::handle:horizontal {{ width: 14px; height: 14px; margin: -5px 0; border-radius: 7px; background: {p.text}; }}
QSlider::handle:horizontal:disabled {{ background: {p.muted}; }}
QProgressBar {{ background: {p.field}; border: 1px solid {p.border}; border-radius: 4px; text-align: center; height: 16px; }}
QProgressBar::chunk {{ background: {p.accent}; border-radius: 3px; }}
QSplitter::handle {{ background: {p.bg}; }}
QSplitter::handle:hover {{ background: {p.accent}; }}
QFrame#nav {{ background: {p.panel}; border-right: 1px solid {p.border}; }}
QFrame#nav QToolButton {{ background: transparent; border: 0; border-left: 3px solid transparent; border-radius: 0; padding: 7px 10px; text-align: left; color: {p.muted}; }}
QFrame#nav QToolButton:hover {{ background: {p.raised}; color: {p.text}; }}
QFrame#nav QToolButton:checked {{ background: {p.accent_soft}; border-left-color: {p.accent}; color: {p.text}; }}
QFrame#nav QLabel {{ color: {p.muted}; font-size: 8pt; padding: 9px 12px 3px 12px; }}
QFrame#card {{ background: {p.panel}; border: 1px solid {p.border}; border-radius: 6px; }}
QFrame#card QLabel, QFrame#card QWidget#row {{ background: transparent; }}
"""


def apply(name: str | None = None) -> None:
    global _cur
    if name:
        settings().set("theme", name)
    _cur = LIGHT if settings().get("theme", "dark") == "light" else DARK
    p, app = _cur, QApplication.instance()
    pg.setConfigOptions(background=p.plot, foreground=p.plot_text)
    q = QPalette()
    for r, c in ((QPalette.ColorRole.Window, p.bg), (QPalette.ColorRole.WindowText, p.text), (QPalette.ColorRole.Base, p.field),
                 (QPalette.ColorRole.AlternateBase, p.panel), (QPalette.ColorRole.Text, p.text), (QPalette.ColorRole.Button, p.raised),
                 (QPalette.ColorRole.ButtonText, p.text), (QPalette.ColorRole.Highlight, p.accent),
                 (QPalette.ColorRole.HighlightedText, p.on_accent), (QPalette.ColorRole.PlaceholderText, p.muted),
                 (QPalette.ColorRole.Link, p.accent), (QPalette.ColorRole.ToolTipBase, p.raised), (QPalette.ColorRole.ToolTipText, p.text)):
        q.setColor(r, QColor(c))
    app.setPalette(q)
    app.setFont(ui_font(9.5))
    app.setStyleSheet(qss(p))
    _bus.changed.emit()
