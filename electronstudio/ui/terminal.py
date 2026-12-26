"""收发显示终端：以“记录”为单位缓存原始字节，切换 HEX/编码/过滤时可重新渲染。"""
from __future__ import annotations

import codecs
import re
import time
from collections import deque

from PySide6.QtCore import QTimer
from PySide6.QtGui import QColor, QTextCharFormat, QTextCursor, QTextDocument
from PySide6.QtWidgets import QPlainTextEdit, QTextEdit

from . import theme

MAX_BYTES = 8 << 20
VIEW_BLOCKS = 5000
OVERHEAD = 200          # 每条记录的对象开销；短行数据的实际内存远大于内容字节数，须计入上限


_CTRL = {i: f"\\x{i:02X}" for i in (*range(32), *range(127, 161), 0xAD) if i not in (9, 10)}


class Record:
    __slots__ = ("t", "tx", "data", "src", "open")

    def __init__(self, t: float, tx: bool, data: bytes, src: str = "", open_: bool = False):
        self.t, self.tx, self.data, self.src, self.open = t, tx, data, src, open_


class Terminal(QPlainTextEdit):
    """接收数据按行（或按停顿间隔）切成记录；总缓存有上限，先进先出。"""

    def __init__(self) -> None:
        super().__init__()
        self.setReadOnly(True)
        self.setUndoRedoEnabled(False)
        self.setMaximumBlockCount(VIEW_BLOCKS)
        self.setFont(theme.mono(9.5))
        self.hex, self.encoding, self.stamp, self.show_tx, self.newline = False, "utf-8", True, True, True
        self.auto_scroll, self.paused = True, False
        self.pattern: re.Pattern | None = None
        self.max_bytes = MAX_BYTES
        self.recs: deque[Record] = deque()
        self.bytes = 0
        self._pend: deque[Record] = deque()
        self._last_rx = 0.0
        self._line_open = False         # 末行未结束，后续数据接在同一行
        self._t = QTimer(self)
        self._t.timeout.connect(self._flush)
        self._t.start(33)
        theme.bus().changed.connect(self.rerender)

    # ---- 数据 ----
    def add_rx(self, chunks) -> None:
        for t, d, src in chunks:
            tail = self.recs[-1] if self.recs else None
            if tail is not None and tail.open and (t - self._last_rx > 0.05 or tail.tx or tail.src != src):
                tail.open = False
                tail = None
            self._last_rx = t
            parts = d.split(b"\n")
            for i, p in enumerate(parts):
                last = i == len(parts) - 1
                if last and not p:
                    break
                seg = p if last else p + b"\n"
                if tail is not None and tail.open and len(tail.data) + len(seg) <= 4096:
                    self._push_more(tail, seg, last)
                else:
                    tail = Record(t, False, seg, src, last)
                    self._push(tail)

    def _push(self, r: Record) -> None:
        self.recs.append(r)
        self.bytes += len(r.data) + OVERHEAD
        while self.bytes > self.max_bytes and len(self.recs) > 1:
            self.bytes -= len(self.recs.popleft().data) + OVERHEAD
        if not self.paused:
            self._pend.append(r)
            while len(self._pend) > VIEW_BLOCKS:       # 比显示能力更快时只渲染最近内容，缓存仍完整
                self._pend.popleft()

    def _push_more(self, r: Record, seg: bytes, still: bool) -> None:
        """追加到未结束的记录；若该记录已经画到屏幕上，则以增量方式续写。"""
        shown = not (self._pend and self._pend[-1] is r)
        r.data += seg
        r.open = still
        self.bytes += len(seg)
        if shown and not self.paused:
            x = Record(r.t, r.tx, seg, "\0cont", still)
            self._pend.append(x)

    def add_tx(self, t: float, d: bytes) -> None:
        self._push(Record(t, True, d))

    def clear_all(self) -> None:
        self.recs.clear()
        self._pend.clear()
        self.bytes = 0
        self.clear()
        self._line_open = False

    def raw_rx(self) -> bytes:
        return b"".join(r.data for r in self.recs if not r.tx)

    # ---- 渲染 ----
    def _text(self, r: Record) -> str:
        if self.hex:
            return r.data.hex(" ").upper()
        s = codecs.decode(r.data, self.encoding, "replace")
        s = s.rstrip("\r\n") if self.newline else s.replace("\r\n", "\n").rstrip("\n")
        s = s.translate(_CTRL)
        if s.isprintable():
            return s
        return "".join(c if c.isprintable() or c in "\t\n" else f"\\x{ord(c):02X}" if ord(c) < 256 else "\ufffd" for c in s)

    def _fmt(self, r: Record) -> QTextCharFormat:
        f, p = QTextCharFormat(), theme.cur()
        f.setForeground(QColor(p.accent if r.tx else p.text))
        return f

    def _flush(self) -> None:
        if not self._pend or self.paused or not self.isVisible():      # 不可见时只缓存，显示时一次补画
            return
        batch, self._pend = self._pend, deque()
        self._render(batch)

    def showEvent(self, e) -> None:
        super().showEvent(e)
        self._flush()

    def _render(self, batch) -> None:
        bar = self.verticalScrollBar()
        keep = bar.value()
        cur = QTextCursor(self.document())
        cur.movePosition(QTextCursor.MoveOperation.End)
        cur.beginEditBlock()
        gray = QTextCharFormat()
        gray.setForeground(QColor(theme.cur().muted))
        for r in batch:
            cont = r.src == "\0cont"
            if r.tx and not self.show_tx:
                continue
            s = self._text(r)
            if self.pattern is not None:
                if cont or not self.pattern.search(s):
                    continue
            if cont and self._line_open:
                cur.insertText((" " if self.hex else "") + s, self._fmt(r))
            else:
                pre = "" if self.document().isEmpty() else "\n"
                if self.stamp:
                    lt = time.localtime(r.t)
                    pre += time.strftime("%H:%M:%S", lt) + f".{int(r.t % 1 * 1000):03d} " + ("→ " if r.tx else "← ")
                    if r.src and not cont:
                        pre += f"[{r.src}] "
                if pre:
                    cur.insertText(pre, gray)
                cur.insertText(s, self._fmt(r))
            self._line_open = r.open
        cur.endEditBlock()
        bar.setValue(bar.maximum() if self.auto_scroll else min(keep, bar.maximum()))

    def rerender(self) -> None:
        self.clear()
        self._line_open = False
        self._pend.clear()
        n = 0
        out = []
        for r in reversed(self.recs):
            out.append(r)
            n += 1
            if n >= VIEW_BLOCKS and self.pattern is None:
                break
        out.reverse()
        if self.pattern is not None:           # 过滤后再取最近若干条
            out = [r for r in out if self.pattern.search(self._text(r))][-VIEW_BLOCKS:]
        self._render(out)

    def set_filter(self, text: str, regex: bool) -> str:
        """返回错误信息，空串表示成功。"""
        try:
            self.pattern = re.compile(text if regex else re.escape(text), re.IGNORECASE) if text else None
        except re.error as e:
            return f"正则表达式错误：{e}"
        self.rerender()
        return ""

    def set_paused(self, on: bool) -> None:
        self.paused = on
        if not on:
            self.rerender()

    def find_text(self, s: str, back: bool = False) -> int:
        """查找并高亮全部匹配，返回匹配数。"""
        sels = []
        if s:
            p, c = theme.cur(), QTextCursor(self.document())
            f = QTextCharFormat()
            f.setBackground(QColor(p.warn))
            f.setForeground(QColor("#101010"))
            while len(sels) < 2000:
                c = self.document().find(s, c)
                if c.isNull():
                    break
                x = QTextEdit.ExtraSelection()
                x.cursor, x.format = c, f
                sels.append(x)
            flag = QTextDocument.FindFlag.FindBackward if back else QTextDocument.FindFlag(0)
            if sels and not self.find(s, flag):
                self.moveCursor(QTextCursor.MoveOperation.End if back else QTextCursor.MoveOperation.Start)
                self.find(s, flag)
        self.setExtraSelections(sels)
        return len(sels)
