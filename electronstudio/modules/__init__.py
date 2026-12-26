"""内置功能模块清单。"""
from ..core.plugin import ModuleSpec, Registry, lazy

_M = "electronstudio.modules."
BUILTIN = [
    ModuleSpec("home", "起始页", "home", "", lazy(_M + "home", "HomePage"), 0, "快速入口与示例"),
    ModuleSpec("serial", "串口调试助手", "serial", "采集与通信", lazy(_M + "serial_page", "SerialPage"), 10, "多串口收发、协议解析"),
    ModuleSpec("scope", "虚拟示波器", "scope", "采集与通信", lazy(_M + "scope_page", "ScopePage"), 20, "1–16 通道实时波形"),
    ModuleSpec("spectrum", "FFT 频谱分析仪", "spectrum", "采集与通信", lazy(_M + "spectrum_page", "SpectrumPage"), 30, "频谱、谐波、瀑布图、时频分析"),
    ModuleSpec("siggen", "信号发生器", "siggen", "采集与通信", lazy(_M + "siggen_page", "SiggenPage"), 40, "波形合成、预览与导出"),
    ModuleSpec("logic", "逻辑分析仪", "logic", "采集与通信", lazy(_M + "logic_page", "LogicPage"), 50, "UART / SPI / I²C / PWM / CAN 解码"),
    ModuleSpec("net", "网络调试助手", "net", "采集与通信", lazy(_M + "net_page", "NetPage"), 60, "TCP 客户端 / 服务器、UDP"),
    ModuleSpec("modbus", "Modbus 调试", "modbus", "采集与通信", lazy(_M + "modbus_page", "ModbusPage"), 70, "RTU / TCP 主站与从站模拟"),
    ModuleSpec("hmi", "可视化上位机", "hmi", "控制与监控", lazy(_M + "hmi_page", "HmiPage"), 80, "拖拽式 STM32 组态界面"),
    ModuleSpec("pid", "PID 调参助手", "pid", "控制与监控", lazy(_M + "pid_page", "PidPage"), 90, "仿真、联机调参、多组对比"),
    ModuleSpec("calib", "传感器标定", "calib", "实验与标定", lazy(_M + "calib_page", "CalibPage"), 95, "拟合、线性度、迟滞、重复性"),
    ModuleSpec("scale", "HX711 电子秤", "scale", "实验与标定", lazy(_M + "scale_page", "ScalePage"), 96, "去皮、标定、实时重量、历史"),
    ModuleSpec("report", "实验报告", "report", "实验与标定", lazy(_M + "report_page", "ReportPage"), 97, "汇总结果，导出 Word、PDF、Excel"),
    ModuleSpec("calc", "电路计算器", "calc", "设计与计算", lazy(_M + "calc_page", "CalcPage"), 100, "36 种计算：基础、模拟、电力电子、嵌入式、PCB"),
    ModuleSpec("tools", "辅助工具箱", "tools", "设计与计算", lazy(_M + "tools_page", "ToolsPage"), 110, "进制、CRC、单位、元件查询、科学计算"),
]


def register_builtin(reg: Registry) -> None:
    for m in BUILTIN:
        reg.add(m)
