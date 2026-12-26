# STM32 通信例程（HAL 库）

| 目录 | 芯片 | 功能 | 上位机页面 |
|---|---|---|---|
| `hx711_scale` | F103C8T6 | HX711 码值上报、去皮、标定系数存 Flash（SCK=PA0，DT=PA1） | HX711 电子秤、传感器标定 |
| `motor_pid` | F103C8T6 | 编码器测速、PID 调速、限幅、心跳超时停机、看门狗 | PID 调参助手、可视化上位机 |
| `adc_scope` | F103C8T6 | 4 通道 10 kSa/s，DMA 双缓冲，二进制帧 | 虚拟示波器 |
| `dac_wave` | F103RCT6 | 接收波形表，DAC + TIM6 + DMA 输出 | 信号发生器 |

## 直接编译（推荐）
电脑上装有 STM32CubeIDE，并在 CubeMX 中下载过 STM32CubeF1 库时，在项目目录运行：

```powershell
.venv\Scripts\python.exe scripts\build_firmware.py
```

固件生成在 `build/firmware/<例程名>/`，有 `.elf`、`.hex`、`.bin` 三种格式。脚本只编译，不连接也不烧录芯片。

## 手动建工程（STM32CubeIDE 或 Keil）
1. 用 CubeMX 新建对应芯片的空工程，勾选 HAL 模块：GPIO、RCC、UART、FLASH，以及例程用到的 TIM、ADC、DMA、DAC、IWDG。外设不需要在图形界面配置，代码中已全部初始化。
2. 删除自动生成的 `main.c`，加入例程目录和 `common` 目录中的全部 `.c`、`.h`，并把两个目录加入包含路径。
3. 删除 `stm32f1xx_it.c` 中的 `SysTick_Handler`（以及已生成的 `USART1_IRQHandler`），避免重复定义。
4. `dac_wave` 需要宏 `STM32F103xE`，其余例程为 `STM32F103xB`。`hx711_scale` 使用最后 1 KB Flash 保存系数。

默认使用 8 MHz 外部晶振。没有晶振时，把 `common/es_board.c` 中的时钟源改为 HSI。

## 验证情况
- 协议解析、数值格式化、CRC、PID 在电脑上编译，并与上位机的 Python 实现逐点对比（`tests/test_firmware.py`）。
- `main()` 在电脑端 HAL 仿真（`test/fake_hal.c`）上运行，检查命令、上报和保护逻辑。
- 已与官方 STM32CubeF1 库 1.8.4、1.8.6、1.8.7 一起编译和链接（GCC 13.3，`-O0`、`-O2`、`-Os`），例程代码无警告；没有用 Keil 编译过。
- **没有在真实芯片上运行过**。首次使用请先空载测试。
