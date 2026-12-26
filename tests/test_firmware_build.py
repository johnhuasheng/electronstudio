"""用官方 F1 HAL 库和 ARM 编译器编译全部例程。只检查能否生成正确的固件，不代表真机验证。"""
import struct
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import build_firmware as B  # noqa: E402

GCC, HAL = B.find_gcc(), B.find_hal()


@pytest.mark.skipif(not (GCC and HAL), reason="需要 STM32CubeIDE 的编译器和 STM32CubeF1 库")
@pytest.mark.parametrize("name", B.TARGETS)
def test_official_hal_build(name):
    r = B.build(name, GCC, HAL)
    img = r["elf"].with_suffix(".bin").read_bytes()
    sp, reset = struct.unpack("<II", img[:8])
    assert sp == 0x20000000 + r["ram_max"] and sp % 8 == 0            # 栈顶在芯片实际内存的末尾
    assert reset & 1 and 0x08000000 < reset < 0x08000000 + len(img)
    assert len(img) <= r["flash_max"] and r["ram"] < r["ram_max"]
    assert {"SysTick_Handler", "USART1_IRQHandler"} <= set(r["irq"])


def test_every_example_is_built():
    assert set(B.TARGETS) == {p.parent.name for p in B.FW.glob("*/main.c")}


def test_missing_irq_handler_is_rejected(tmp_path):
    src = tmp_path / "main.c"
    src.write_text("HAL_NVIC_EnableIRQ(DMA1_Channel4_IRQn);", "utf-8")
    nm = "08000100 T Default_Handler\n08000200 T SysTick_Handler\n{} W DMA1_Channel4_IRQHandler\n"
    assert B._check_vectors(nm.format("08000300"), [src]) == ["DMA1_Channel4_IRQHandler", "SysTick_Handler"]
    with pytest.raises(B.BuildError, match="DMA1_Channel4"):
        B._check_vectors(nm.format("08000100"), [src])
