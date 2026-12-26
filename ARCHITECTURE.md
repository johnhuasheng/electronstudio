# 架构说明

```
run.py → electronstudio/app.py → ui/mainwindow.py
core/      设置、日志、线程池、环形缓冲、降采样、单位、SQLite、插件注册
io/        link.py 设备连接（串口/虚拟/TCP/UDP）、parsers.py 帧解析、virtual.py 虚拟下位机、datafile.py 数据文件
scope/     engine.py 采集与触发引擎、sources.py 数据源
dsp/       测量、触发、信号合成、频谱、逻辑协议
calc/ embedded/ control/ calib/ report/ hmi/   各领域算法，不依赖界面
ui/        主题、图标、通用控件、示波器屏幕、解析编辑器、终端
modules/   功能页（每个页面一个 ModulePage）
firmware/  STM32 HAL 例程：common/ 为与芯片无关的协议与 PID，test/ 为电脑端 HAL 仿真；用 scripts/build_firmware.py 编译
```

## 数据流

```
设备 → 读线程(Connection._loop) → FrameParser → Batch ─┬→ sink（读线程内直接写入示波器环形缓冲）
                                                      └→ 约 25 ms 合并一次 → Qt 信号 → 各界面
```

- 每个连接一个读线程、一个写线程。界面队列有 16 MB 上限，界面卡顿时丢弃显示数据而不是撑大内存。
- 环形缓冲用绝对采样序号寻址，float32，内存 = 通道 × 深度 × 4 字节，恒定。
- 串口页的变量历史用 `io/parsers.py` 的 `RowHistory`：小批次合并成块，最多 20 万行或 32 MB。低速设备每批只有一行，不能逐批保存对象。
- `create_app()` 在导入 numpy 之前把数学库线程数限制为 4，避免按处理器线程数预留大量内存。
- 长时间运行的内存测试：`scripts/soak.py run` 采集，`scripts/soak.py report` 判断是否仍在增长。
- 触发对每个新样本恰好扫描一次（带跨块状态），所以界面刷新率不影响单次触发是否被捕获。
- 显示采用与绝对序号对齐的 min/max 峰值抽取：窄脉冲不丢失，滚动不闪烁。
- 示波器与频谱仪共享 `scope.engine.engine()` 里的同一份数据。

## 三种速率

| 名称 | 含义 | 来源 |
|---|---|---|
| ADC 采样率 | 采集端每秒采样次数，决定时间轴与奈奎斯特频率 | 用户填写或文件给出 |
| 实际到达/链路速率 | 每秒收到的行数、字节数 | 实测 |
| 界面刷新率 | 屏幕重绘次数 | 实测，只影响观感 |

## 控制安全

- `control/session.py`：真实设备须显式启用；先下发限幅再启动；300 ms 心跳；超时、越界、超限停机并重发 STOP。
- `hmi/canvas.py` 的 `command()` 是上位机唯一的命令出口，未勾选“允许控制真机”时拦截发往真实设备的命令。
- 固件侧另有 1 s 心跳超时和独立看门狗。

## 标定与报告

- `calib/core.py` 的 `analyze()` 返回带定义式、代入式和原因的 `Item`，界面、报告、导出使用同一份结果。
- `report/build.py` 把各页面的结果转换为内容块，`report/export.py` 输出 Word、PDF、Excel；公式由 `report/tex.py` 转换为 OMML。

## 性能要点

- 不可见的页面不重绘，终端隐藏时只缓存，显示时一次补画。
- 密集波形按像素列做 min/max 抽取，使用 1 像素笔绘制，光栅引擎画宽笔折线会慢上百倍。
- `sys.setswitchinterval(0.001)` 减少采集线程占用 GIL 引起的掉帧。

## 打包

`scripts/electronstudio.spec` 用目录模式打包。功能页按名称延迟导入，因此用 `collect_submodules` 收集。`--selftest` 会打开全部页面并导出 Word、PDF、Excel。

## 插件

在程序目录或数据目录的 `plugins/` 放置 `.py` 文件并实现 `register(registry)`，示例见 `plugins/_示例插件.py`。
插件以完整权限运行，只安装可信来源的插件。

## 设备命令协议（虚拟设备与 firmware 示例一致）

一行一条：`KEY=VALUE\n` 或 `CMD\n`；应答行以 `#` 开头，解析器会忽略。
