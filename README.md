# 电子工具箱 · ElectronStudio

把串口调试、虚拟示波器、信号发生、频谱分析和传感器标定放进同一个 Windows 实验工作台。

[手机与电脑浏览](https://johnhuasheng.github.io/project-gallery/electronstudio/) · [作品目录](https://johnhuasheng.github.io/project-gallery/)

## 从这里开始

- [界面预览](https://github.com/johnhuasheng/electronstudio/tree/main/docs/img)
- [示例项目](https://github.com/johnhuasheng/electronstudio/tree/main/examples)
- [配套固件](https://github.com/johnhuasheng/electronstudio/tree/main/firmware)

手机可阅读说明并查看项目资料。完整功能需要在电脑上安装依赖或连接相应设备。

[MIT 许可](./LICENSE) · MIT 仅适用于 johnhuasheng 有权许可的原创程序代码。第三方代码、教程与示例、课程文档、数据、模型、硬件设计、字体和影音图片均保留各自权利及原许可。

---

## 原项目文档

# ElectronStudio · 电子工程综合开发平台

面向电子工程师与高校实验室的 Windows 桌面工具箱：串口调试、虚拟示波器、频谱分析、信号发生、逻辑分析、
电路计算、STM32 可视化上位机、PID 调参、传感器标定与实验报告。核心功能完全离线，不依赖付费服务。

## 快速开始（Windows 10/11 64 位）

1. 安装 [Python 3.10 – 3.14](https://www.python.org/downloads/)（64 位），勾选 “Add python.exe to PATH”。
2. 双击 `安装.bat`：在程序目录内创建独立虚拟环境 `.venv` 并安装依赖（首次需要联网）。
3. 双击 `启动.bat`。

开发者也可以手动执行：

```
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python run.py
```

打包 EXE：双击 `打包EXE.bat`，结果在 `dist\ElectronStudio\`，脚本会自动启动一次作为自检。EXE 只能在 Windows 上生成。

没有硬件时，起始页的“快速体验”和工具栏的“虚拟设备”可以运行全部主要功能。

## 目录

| 路径 | 内容 |
|---|---|
| `electronstudio/` | 程序源码，结构见 [ARCHITECTURE.md](ARCHITECTURE.md) |
| `docs/使用说明书.md` | 中文使用说明书 |
| `examples/` | 示例工程与测试数据（模拟数据均有标注） |
| `firmware/` | 配套 STM32 HAL 示例代码 |
| `scripts/` | 安装、打包、示例数据与说明书生成脚本 |
| `plugins/` | 外部插件目录 |
| `tests/` | 自动化测试：`python -m pytest tests` |

## 验证情况

- 自动化测试在 Linux、Python 3.12 上全部通过，计算结果与已知数学结果或独立算法对比。
- 打包配置在 Linux 上试打包并通过自检；Windows 依赖包的可用性已检查（Python 3.10 – 3.14）。
- 1.0.1 于 2026-12-23 在 Windows 11、Python 3.13、150% 缩放下验证：启动、打包和 EXE 自检通过；自动化测试 536 通过、0 失败、13 跳过（缺 gcc 或类 Unix 伪终端）。详见 [项目交接](docs/项目交接.md)。
- 尚未在 Windows 上验证真实串口收发和热插拔。
- **没有连接过真实硬件**。STM32 例程已用官方 HAL 库编译通过，并做过电脑端仿真，没有烧录。

## 数据诚信

- 软件模拟数据在界面、导出文件和报告中都有“模拟数据”标注。
- 采样不足、非周期或时间轴未标定时，测量值显示为“—”并说明原因，不给出猜测值。
