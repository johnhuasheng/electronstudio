"""统一线性图标：24×24 网格、1.7 px 描边，按主题着色。"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QByteArray, QRectF, QSize, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

from ..core import paths

_P: dict[str, str] = {
    "serial": '<path d="M4 8h16l-2 8H6z"/><path d="M8.5 11h.01M12 11h.01M15.5 11h.01M10.2 13.6h.01M13.8 13.6h.01"/>',
    "scope": '<rect x="3" y="4" width="18" height="14" rx="2"/><path d="M6 11h2.5l1.8-4 3 8 1.9-4H18"/><path d="M8 21h8"/>',
    "spectrum": '<path d="M3 20h18M5.5 20V9M9 20V5M12.5 20v-7M16 20v-4M19.5 20v-2"/>',
    "siggen": '<path d="M3 12c2.2-8 5-8 7 0"/><path d="M10 12v5h4V7h4v5h3"/>',
    "logic": '<path d="M3 9h3V5h5v4h4V5h6"/><path d="M3 19h5v-4h4v4h6v-4h3"/>',
    "calc": '<rect x="5" y="3" width="14" height="18" rx="2"/><path d="M8 7h8M8.5 12h.01M12 12h.01M15.5 12h.01M8.5 16.5h.01M12 16.5h.01M15.5 16.5h.01"/>',
    "hmi": '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M12 15a4 4 0 1 0-4-4"/><path d="M8 11l2.6 1M15 16h3"/>',
    "pid": '<path d="M3 17h18"/><path d="M3 17c4 0 4-11 7.5-11 3 0 2.5 5 4.5 5s2-1.6 6-1.6"/><path d="M3 9.5h2M7 9.5h1" opacity=".6"/>',
    "calib": '<path d="M4 20V4M4 20h16"/><path d="M6 17L19 6"/><circle cx="8.5" cy="13.5" r="1.3"/><circle cx="12.5" cy="12.8" r="1.3"/><circle cx="16" cy="7.2" r="1.3"/>',
    "report": '<path d="M6 3h8l4 4v14H6z"/><path d="M14 3v4h4M9 12h6M9 15.5h6M9 8.5h2"/>',
    "tools": '<path d="M14.5 6.5a4 4 0 0 1 5-1l-2.4 2.4 1.5 1.5L21 7a4 4 0 0 1-5.4 4.8L8 19.4a2 2 0 1 1-2.8-2.8l7.6-7.6a4 4 0 0 1 1.7-2.5z"/>',
    "net": '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c3 3 3 15 0 18M12 3c-3 3-3 15 0 18"/>',
    "modbus": '<rect x="3" y="4" width="7" height="6" rx="1"/><rect x="14" y="14" width="7" height="6" rx="1"/><path d="M6.5 10v7H14M10 7h7.5v7"/>',
    "hash": '<path d="M9 4L7 20M17 4l-2 16M4 9h16M3.5 15h16"/>',
    "home": '<path d="M4 11l8-7 8 7v9h-5v-6H9v6H4z"/>',
    "play": '<path d="M7 4.5l12 7.5-12 7.5z"/>', "pause": '<path d="M8 5v14M16 5v14"/>', "stop": '<rect x="6" y="6" width="12" height="12" rx="1"/>',
    "single": '<path d="M5 5l9 7-9 7zM18 5v14"/>', "auto": '<path d="M4 12a8 8 0 0 1 14-5.3L20 9M20 4v5h-5M20 12a8 8 0 0 1-14 5.3L4 15M4 20v-5h5"/>',
    "camera": '<path d="M4 8h3.5L9 5.5h6L16.5 8H20v11H4z"/><circle cx="12" cy="13" r="3.3"/>',
    "save": '<path d="M5 4h11l3 3v13H5z"/><path d="M8 4v5h7V4M8 20v-6h8v6"/>', "open": '<path d="M3 19V6h6l2 2h8v3"/><path d="M3 19l3-8h16l-3 8z"/>',
    "export": '<path d="M12 15V4M8 7.5L12 3.5l4 4M5 13v7h14v-7"/>', "import": '<path d="M12 4v11M8 11.5l4 4 4-4M5 16v4h14v-4"/>',
    "full": '<path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"/>', "cursor": '<path d="M8 3v18M16 3v18"/><path d="M8 12h8M10 10l-2 2 2 2M14 10l2 2-2 2"/>',
    "ref": '<path d="M3 14c3-9 6-9 9 0s6 9 9 0"/><path d="M3 10c3-9 6-9 9 0s6 9 9 0" opacity=".45"/>',
    "history": '<path d="M4 12a8 8 0 1 0 2.5-5.8L4 8.5"/><path d="M4 4v4.5h4.5M12 8v4.5l3 2"/>',
    "plus": '<path d="M12 5v14M5 12h14"/>', "minus": '<path d="M5 12h14"/>', "trash": '<path d="M4 7h16M9 7V4h6v3M6.5 7l1 13h9l1-13M10 11v5M14 11v5"/>',
    "copy": '<rect x="8" y="8" width="12" height="12" rx="1.5"/><path d="M16 8V4H4v12h4"/>', "undo": '<path d="M8 5L4 9l4 4"/><path d="M4 9h10a5.5 5.5 0 0 1 0 11H9"/>',
    "redo": '<path d="M16 5l4 4-4 4"/><path d="M20 9H10a5.5 5.5 0 0 0 0 11h5"/>', "refresh": '<path d="M20 12a8 8 0 1 1-2.5-5.8L20 8.5"/><path d="M20 4v4.5h-4.5"/>',
    "send": '<path d="M4 12l16-8-6 17-3-7z"/><path d="M11 14l9-10"/>', "clear": '<path d="M4 20h16M7 16l-3-3 9-9 6 6-7 7H8z"/>',
    "search": '<circle cx="10.5" cy="10.5" r="6"/><path d="M15 15l5.5 5.5"/>', "gear": '<circle cx="12" cy="12" r="3"/><path d="M12 3v3M12 18v3M3 12h3M18 12h3M5.6 5.6l2.1 2.1M16.3 16.3l2.1 2.1M18.4 5.6l-2.1 2.1M7.7 16.3l-2.1 2.1"/>',
    "theme": '<circle cx="12" cy="12" r="8.5"/><path d="M12 3.5v17a8.5 8.5 0 0 0 0-17z" fill="COLOR"/>', "link": '<path d="M9 15l6-6"/><path d="M11 6.5l1.6-1.6a4.6 4.6 0 0 1 6.5 6.5L17.5 13M13 17.5l-1.6 1.6a4.6 4.6 0 0 1-6.5-6.5L6.5 11"/>',
    "plug": '<path d="M9 3v5M15 3v5M6 8h12v3a6 6 0 0 1-12 0zM12 17v4"/>', "chip": '<rect x="7" y="7" width="10" height="10" rx="1"/><path d="M10 3v4M14 3v4M10 17v4M14 17v4M3 10h4M3 14h4M17 10h4M17 14h4"/>',
    "zoomin": '<circle cx="10.5" cy="10.5" r="6"/><path d="M15 15l5.5 5.5M10.5 8v5M8 10.5h5"/>', "zoomout": '<circle cx="10.5" cy="10.5" r="6"/><path d="M15 15l5.5 5.5M8 10.5h5"/>',
    "grid": '<path d="M4 4h16v16H4zM4 9.3h16M4 14.7h16M9.3 4v16M14.7 4v16"/>', "edit": '<path d="M4 20l1-4L16.5 4.5l3 3L8 19z"/><path d="M14 7l3 3"/>',
    "help": '<circle cx="12" cy="12" r="9"/><path d="M9.5 9.5a2.5 2.5 0 1 1 3.6 2.2c-.8.4-1.1.9-1.1 1.8M12 16.8h.01"/>', "log": '<path d="M4 5h16v14H4z"/><path d="M7 9l3 3-3 3M12 15h5"/>',
    "popout": '<path d="M13 4h7v7M20 4l-9 9M10 5H4v15h15v-6"/>', "layout": '<rect x="3" y="4" width="18" height="16" rx="1.5"/><path d="M8 4v16M16 4v16"/>',
    "chev-down": '<path d="M6 9l6 6 6-6"/>', "chev-up": '<path d="M6 15l6-6 6 6"/>', "chev-right": '<path d="M9 6l6 6-6 6"/>',
    "check": '<path d="M5 12.5l4.5 4.5L19 7.5" stroke-width="3"/>', "close": '<path d="M6 6l12 12M18 6L6 18"/>',
    "warn": '<path d="M12 4l9 16H3z"/><path d="M12 10v5M12 17.5h.01"/>', "scale": '<path d="M4 20h16M6 20l1.5-9h9L18 20M5 8h14M12 11V8"/><circle cx="12" cy="15.5" r="1.8"/>',
    "wave-sine": '<path d="M3 12c3-10 6-10 9 0s6 10 9 0"/>', "left": '<path d="M15 6l-6 6 6 6"/>', "logo": '<rect x="2.5" y="2.5" width="19" height="19" rx="4.5"/><path d="M5.5 13h3l2-6.5 3.2 11 2-6.5h2.8"/>',
}


def svg(name: str, color: str) -> bytes:
    body = _P[name].replace("COLOR", color)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{color}" '
            f'stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">{body}</svg>').encode()


def pixmap(name: str, color: str, size: int = 20, dpr: float = 1.0) -> QPixmap:
    pm = QPixmap(QSize(round(size * dpr), round(size * dpr)))
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    QSvgRenderer(QByteArray(svg(name, color))).render(p, QRectF(0, 0, pm.width(), pm.height()))
    p.end()
    pm.setDevicePixelRatio(dpr)
    return pm


@lru_cache(maxsize=512)
def _icon(name: str, color: str, muted: str) -> QIcon:
    ic = QIcon()
    for s in (16, 20, 24, 32, 48, 64):
        ic.addPixmap(pixmap(name, color, s))
        ic.addPixmap(pixmap(name, muted, s), QIcon.Mode.Disabled)
    return ic


def icon(name: str, color: str | None = None) -> QIcon:
    from . import theme
    p = theme.cur()
    return _icon(name, color or p.text, p.border)


def icon_file(name: str, color: str) -> str:
    """QSS 只能引用文件，按需写入缓存目录。"""
    f: Path = paths.sub_dir("cache") / f"{name}-{color.lstrip('#')}.svg"
    data = svg(name, color)
    if not f.exists() or f.read_bytes() != data:
        f.write_bytes(data)
    return f.as_posix()
