"""数据解析格式编辑器：串口页、网络页共用。"""
from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QCheckBox, QComboBox, QLineEdit, QTableWidgetItem, QVBoxLayout, QWidget

from ..io.parsers import CHECKS, TYPES, Field, FrameParser, ParserConfig
from .widgets import button, combo, group, label, row, set_combo, table

KINDS = [("不解析", "none"), ("CSV / 自定义分隔文本", "csv"), ("名称:数值 文本", "kv"), ("JSON（每行一个对象）", "json"),
         ("固定长度二进制帧", "fixed"), ("帧头帧尾二进制帧", "framed"), ("分隔符二进制帧", "delim")]
CK_CN = {"none": "无", "sum8": "累加和 8 位", "xor8": "异或 8 位", "crc8": "CRC-8", "crc16_modbus": "CRC16-Modbus（低字节在前）",
         "crc16_ccitt": "CRC16-CCITT-FALSE（高字节在前）", "crc32": "CRC-32（低字节在前）"}
HINT = {
    "none": "只显示原始收发内容，不提取变量。",
    "csv": "每行一帧，例如：1.23,4.56,7.89。列名留空时自动命名为 ch1、ch2…，首行为表头时自动采用。以 # 开头的行按注释处理。",
    "kv": "每行若干“名称:数值”或“名称=数值”，例如：temp:25.3,humi:60。",
    "json": "每行一个 JSON 对象，例如：{\"temp\":25.3,\"acc\":[1,2,3]}；嵌套键展开为 a.b，数组展开为 acc1、acc2。",
    "fixed": "没有帧头，按字段总长度依次切分。中途丢字节会错位，仅适合可靠链路。",
    "framed": "帧头 + [长度] + 载荷 + [校验] + [帧尾]。校验失败的帧会被丢弃并计数。",
    "delim": "用固定字节序列分隔每一帧，载荷中不能出现该序列。",
}


class ParserEditor(QWidget):
    applied = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("row")
        self.kind = combo(KINDS, self._sync, "csv")
        self.sep = QComboBox()
        self.sep.setEditable(True)
        self.sep.addItems([",", ";", "\\t", " ", "|"])
        self.names = QLineEdit()
        self.names.setPlaceholderText("可留空；例如 电压,电流,温度")
        self.header, self.footer, self.delim = QLineEdit("AA 55"), QLineEdit(""), QLineEdit("0D 0A")
        self.lenm = combo([("固定长度", "fixed"), ("帧头后 1 字节为载荷长度", "u8")])
        self.check = combo([(CK_CN[k], k) for k in CHECKS])
        self.scope = combo([("从帧头开始", "frame"), ("仅载荷", "payload")])
        self.repeat = QCheckBox("载荷含多条记录（批量上传）")
        self.repeat.setToolTip("适合 DMA 批量发送：一帧内连续放多组采样，每组字段相同")
        self.t = table(["字段名", "类型", "字节序", "比例", "偏移"], 0, True)
        self.t.setMinimumHeight(170)
        self.hint = label("", "muted", True)
        self.msg = label("", "err", True)
        self.g_text = group("文本格式", ("分隔符", self.sep), ("列名", self.names))
        self.g_frame = group("帧结构", ("帧头 HEX", self.header), ("长度方式", self.lenm), ("校验", self.check), ("校验范围", self.scope),
                             ("帧尾 HEX", self.footer))
        self.g_delim = group("分隔符", ("HEX", self.delim))
        self.g_fields = group("数据字段（按顺序排列）", self.t, row(button("添加", self._add, "plus"), button("删除", self._del, "trash"), None),
                              self.repeat)
        l = QVBoxLayout(self)
        l.setContentsMargins(0, 0, 0, 0)
        for w in (group("解析格式", self.kind, self.hint), self.g_text, self.g_frame, self.g_delim, self.g_fields, self.msg,
                  row(button("应用解析格式", self._apply, "check", "primary"), None)):
            l.addWidget(w)
        self.set_config(ParserConfig("csv"))

    def _sync(self) -> None:
        k = self.kind.currentData()
        self.hint.setText(HINT[k])
        self.g_text.setVisible(k == "csv")
        self.g_frame.setVisible(k == "framed")
        self.g_delim.setVisible(k == "delim")
        self.g_fields.setVisible(k in ("fixed", "framed", "delim"))
        self.repeat.setVisible(k != "fixed")

    def _add(self, f: Field | None = None) -> None:
        r = self.t.rowCount()
        f = f or Field(f"ch{r + 1}")
        self.t.insertRow(r)
        self.t.setItem(r, 0, QTableWidgetItem(f.name))
        self.t.setCellWidget(r, 1, combo(list(TYPES), None, f.type))
        self.t.setCellWidget(r, 2, combo([("小端", "little"), ("大端", "big")], None, f.endian))
        self.t.setItem(r, 3, QTableWidgetItem(f"{f.scale:.10g}"))
        self.t.setItem(r, 4, QTableWidgetItem(f"{f.bias:.10g}"))

    def _del(self) -> None:
        if self.t.currentRow() >= 0:
            self.t.removeRow(self.t.currentRow())

    def config(self) -> ParserConfig:
        fs = []
        for r in range(self.t.rowCount()):
            try:
                sc, bi = float(self.t.item(r, 3).text()), float(self.t.item(r, 4).text())
            except (ValueError, AttributeError):
                raise ValueError(f"第 {r + 1} 个字段的比例或偏移不是数值") from None
            name = (self.t.item(r, 0).text() if self.t.item(r, 0) else "").strip()
            if not name or name in [f.name for f in fs]:
                raise ValueError(f"第 {r + 1} 个字段名为空或重复")
            fs.append(Field(name, self.t.cellWidget(r, 1).currentData(), self.t.cellWidget(r, 2).currentData(), sc, bi))
        names = [s.strip() for s in self.names.text().replace("，", ",").split(",") if s.strip()]
        c = ParserConfig(self.kind.currentData(), self.sep.currentText() or ",", names, fs, self.header.text(), self.footer.text(),
                         self.lenm.currentData(), self.check.currentData(), self.scope.currentData(), self.repeat.isChecked(), self.delim.text())
        FrameParser(c)                       # 触发合法性检查
        return c

    def set_config(self, c: ParserConfig) -> None:
        set_combo(self.kind, c.kind)
        self.sep.setCurrentText(c.separator)
        self.names.setText(",".join(c.names))
        self.header.setText(c.header)
        self.footer.setText(c.footer)
        self.delim.setText(c.delimiter)
        set_combo(self.lenm, c.length_mode)
        set_combo(self.check, c.check)
        set_combo(self.scope, c.check_scope)
        self.repeat.setChecked(c.repeat)
        self.t.setRowCount(0)
        for f in c.fields:
            self._add(f)
        self._sync()

    def _apply(self) -> None:
        try:
            c = self.config()
        except ValueError as e:
            self.msg.setText(str(e))
            return
        self.msg.setText("")
        self.applied.emit(c)
