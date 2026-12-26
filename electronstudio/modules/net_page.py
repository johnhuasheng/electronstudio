"""网络调试助手：TCP 客户端 / TCP 服务器 / UDP，复用串口助手的收发与解析界面。"""
from __future__ import annotations

from PySide6.QtWidgets import QLineEdit

from ..io.link import TcpClientTransport, TcpServerTransport, UdpTransport
from ..ui.widgets import combo, group, label, set_combo, spin
from .serial_page import SerialPage, Session


class NetSession(Session):
    IDLE = "未连接。选择 TCP 客户端、TCP 服务器或 UDP，填写地址和端口后点击“打开”。"
    def _build_config(self, c: dict) -> None:
        self.e_host = QLineEdit(c.get("host", "192.168.1.100"))
        self.e_host.setPlaceholderText("IP 地址或主机名")
        self.s_rport = spin(1, 65535, c.get("rport", 8080))
        self.c_bind = combo([("所有网卡", "0.0.0.0"), ("仅本机", "127.0.0.1")], None, c.get("bind", "0.0.0.0"), True)
        self.s_lport = spin(0, 65535, c.get("lport", 8080))
        self.s_lport.setToolTip("0 表示由系统分配")
        self.g_remote = group("远端", ("地址", self.e_host), ("端口", self.s_rport))
        self.g_local = group("本机", ("监听地址", self.c_bind), ("端口", self.s_lport))
        self.l_net = label("", "muted", True)
        super()._build_config({**c, "kind": "real"})
        self.c_kind.blockSignals(True)
        self.c_kind.clear()
        for t, k in (("TCP 客户端", "tcpc"), ("TCP 服务器", "tcps"), ("UDP", "udp")):
            self.c_kind.addItem(t, k)
        set_combo(self.c_kind, c.get("kind", "tcpc"))
        self.c_kind.blockSignals(False)
        for i, w in enumerate((self.g_remote, self.g_local, self.l_net)):
            self.cfg_panel.widget().layout().insertWidget(1 + i, w)
        self._kind()

    def _kind(self) -> None:
        self.g_real.hide()
        self.g_virt.hide()
        k = self.c_kind.currentData()
        self.g_remote.setVisible(k in ("tcpc", "udp"))
        self.g_local.setVisible(k in ("tcps", "udp"))
        self.l_net.setText({"tcps": "收到的数据会标注来源地址，发送时发给所有已连接的客户端。", "udp": "地址留空时，发送给最近一次收到数据的来源；广播可填 255.255.255.255。"}.get(k, ""))
        self.l_net.setVisible(k != "tcpc")

    def _transport(self):
        k, h, rp, lp = self.c_kind.currentData(), self.e_host.text().strip(), self.s_rport.value(), self.s_lport.value()
        if k == "tcpc":
            if not h:
                raise ValueError("请填写远端地址。")
            return TcpClientTransport(h, rp), f"TCP {h}:{rp}"
        b = self.c_bind.currentData() if self.c_bind.currentText() in ("所有网卡", "仅本机") else self.c_bind.currentText().strip()
        if k == "tcps":
            return TcpServerTransport(b, lp), f"TCP 服务器 :{lp}"
        return UdpTransport(lp, h, rp if h else 0, b), f"UDP :{lp}"

    def _state(self, *_):
        super()._state()
        on = self.conn is not None and self.conn.state != "closed"
        for w in (self.g_remote, self.g_local):
            w.setEnabled(not on)

    def attach(self, conn) -> None:
        t = conn.transport
        set_combo(self.c_kind, "tcpc" if isinstance(t, TcpClientTransport) else "tcps" if isinstance(t, TcpServerTransport) else "udp")
        super().attach(conn)

    def dump(self) -> dict:
        return {**super().dump(), "kind": self.c_kind.currentData(), "host": self.e_host.text(), "rport": self.s_rport.value(), "lport": self.s_lport.value(), "bind": self.c_bind.currentText() if self.c_bind.currentData() is None else self.c_bind.currentData()}


class NetPage(SerialPage):
    SESSION = NetSession
    TYPES = (TcpClientTransport, TcpServerTransport, UdpTransport)
    KEY, TITLE = "net_sessions", "网络"
