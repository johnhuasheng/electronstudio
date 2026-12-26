"""报告所用中文字体的查找。图形用 matplotlib，PDF 用 ReportLab（需要 TrueType 轮廓）。"""
from __future__ import annotations

import os
import sys
from functools import lru_cache
from pathlib import Path

FAMILIES = ["SimSun", "Microsoft YaHei", "SimHei", "Songti SC", "PingFang SC", "Noto Serif CJK SC", "Noto Sans CJK SC", "Noto Sans CJK JP", "WenQuanYi Zen Hei", "WenQuanYi Micro Hei"]
FILES = ["simsun.ttc", "msyh.ttc", "simhei.ttf", "Deng.ttf", "wqy-zenhei.ttc", "wqy-microhei.ttc", "SourceHanSerifSC-Regular.ttf"]
BOLD = ["simhei.ttf", "msyhbd.ttc", "Dengb.ttf"]


@lru_cache(maxsize=1)
def families() -> list[str]:
    from matplotlib import font_manager
    have = {f.name for f in font_manager.fontManager.ttflist}
    return [f for f in FAMILIES if f in have] + ["DejaVu Sans"]


def _dirs() -> list[Path]:
    if sys.platform == "win32":
        return [Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts", Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft/Windows/Fonts"]
    return [Path("/usr/share/fonts/truetype/wqy"), Path("/usr/share/fonts"), Path("/Library/Fonts"), Path("/System/Library/Fonts")]


def _find(names: list[str]) -> Path | None:
    for n in names:
        for d in _dirs():
            if (d / n).is_file():
                return d / n
    return None


@lru_cache(maxsize=1)
def pdf_fonts() -> tuple[str, str, bool]:
    """注册并返回 (正文字体, 标题字体, 是否已嵌入)。找不到 TrueType 中文字体时用 Acrobat 内置宋体（不嵌入）。"""
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    from reportlab.pdfbase.ttfonts import TTFError, TTFont
    a, b = _find(FILES), _find(BOLD)
    try:
        if a:
            pdfmetrics.registerFont(TTFont("ESBody", str(a), subfontIndex=0))
            if b:
                pdfmetrics.registerFont(TTFont("ESHead", str(b), subfontIndex=0))
            return "ESBody", "ESHead" if b else "ESBody", True
    except (TTFError, OSError):
        pass
    pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
    return "STSong-Light", "STSong-Light", False
