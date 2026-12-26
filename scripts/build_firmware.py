"""用 ARM 编译器和 ST 官方 F1 HAL 库编译 firmware/ 中的例程。只编译和检查，不连接、不烧录芯片。

用法：python scripts/build_firmware.py [例程名…] [--opt=-O0]
结果：build/firmware/<例程名>/<例程名>.elf、.hex、.bin、.map

编译器取自 STM32CubeIDE，HAL 库取自 CubeMX 的下载目录；也可以用环境变量指定：
ES_ARM_GCC=arm-none-eabi-gcc 的完整路径，ES_STM32F1_HAL=STM32Cube_FW_F1_Vx.y.z 目录。
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FW = ROOT / "firmware"
OUT = ROOT / "build" / "firmware"
EXE = ".exe" if sys.platform == "win32" else ""
CPU = ["-mcpu=cortex-m3", "-mthumb"]
WARN = ["-Wall", "-Wextra", "-Wshadow", "-Wdouble-promotion", "-Werror"]
_POOL = ThreadPoolExecutor(max(2, min(12, (os.cpu_count() or 4) // 2)))   # 编译进程，全部例程共用
_LIB_LOCK = threading.Lock()


@dataclass(frozen=True)
class Target:
    chip: str
    define: str
    flash_kb: int
    ram_kb: int
    modules: tuple[str, ...]        # 与 firmware/README.md 要求勾选的 HAL 模块一致


BASE = ("CORTEX", "DMA", "FLASH", "GPIO", "PWR", "RCC", "UART")
TARGETS = {
    "hx711_scale": Target("STM32F103C8T6", "STM32F103xB", 63, 20, BASE),      # 最后 1 KB 保存标定系数，不放程序
    "motor_pid": Target("STM32F103C8T6", "STM32F103xB", 64, 20, (*BASE, "TIM", "IWDG")),
    "adc_scope": Target("STM32F103C8T6", "STM32F103xB", 64, 20, (*BASE, "TIM", "ADC")),
    "dac_wave": Target("STM32F103RCT6", "STM32F103xE", 256, 48, (*BASE, "TIM", "DAC")),
}

LINK = """ENTRY(Reset_Handler)
MEMORY
{{
  FLASH (rx) : ORIGIN = 0x08000000, LENGTH = {flash}K
  RAM (rwx)  : ORIGIN = 0x20000000, LENGTH = {ram}K
}}
_estack = ORIGIN(RAM) + LENGTH(RAM);
SECTIONS
{{
  .isr_vector : {{ KEEP(*(.isr_vector)) . = ALIGN(4); }} >FLASH
  .text : {{ *(.text .text*) KEEP(*(.init)) KEEP(*(.fini)) *(.rodata .rodata*) . = ALIGN(4); }} >FLASH
  .ARM.extab : {{ *(.ARM.extab*) }} >FLASH
  .ARM.exidx : {{ __exidx_start = .; *(.ARM.exidx*) __exidx_end = .; }} >FLASH
  .init_array : {{
    __preinit_array_start = .; KEEP(*(.preinit_array*)) __preinit_array_end = .;
    __init_array_start = .; KEEP(*(SORT(.init_array.*))) KEEP(*(.init_array)) __init_array_end = .;
    __fini_array_start = .; KEEP(*(.fini_array*)) __fini_array_end = .;
    . = ALIGN(4);
  }} >FLASH
  .data : {{ _sdata = .; *(.data .data*) . = ALIGN(4); _edata = .; }} >RAM AT> FLASH
  _sidata = LOADADDR(.data);
  .bss (NOLOAD) : {{ _sbss = .; __bss_start__ = .; *(.bss .bss*) *(COMMON) . = ALIGN(4); _ebss = .; __bss_end__ = .; }} >RAM
  .stack (NOLOAD) : {{ . = ALIGN(8); end = .; _end = .; . += 0x600; . = ALIGN(8); }} >RAM   /* 堆 512 字节、栈 1 KB，不足时链接报错 */
}}
"""


class BuildError(RuntimeError):
    pass


def _version(p: Path) -> tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d+", p.name.split("_V")[-1]))


def find_gcc() -> Path | None:
    if v := os.environ.get("ES_ARM_GCC"):
        return Path(v) if Path(v).is_file() else None
    if v := shutil.which("arm-none-eabi-gcc"):
        return Path(v)
    tool = f"plugins/*externaltools.gnu-tools-for-stm32*/tools/bin/arm-none-eabi-gcc{EXE}"
    found: list[Path] = []
    for root, pat in ((Path("C:/"), "STM32CubeIDE*"), (Path("C:/ST"), "STM32CubeIDE*"), (Path("/opt/st"), "stm32cubeide*")):
        for ide in root.glob(pat) if root.is_dir() else ():
            found += [*ide.glob(tool), *ide.glob("STM32CubeIDE/" + tool)]
    return max(found, key=str, default=None)


def find_hal() -> Path | None:
    if v := os.environ.get("ES_STM32F1_HAL"):
        return Path(v) if (Path(v) / "Drivers/STM32F1xx_HAL_Driver/Src").is_dir() else None
    repo = Path.home() / "STM32Cube" / "Repository"
    found = [p for p in repo.glob("STM32Cube_FW_F1_V*") if (p / "Drivers/STM32F1xx_HAL_Driver/Src").is_dir()]
    return max(found, key=_version, default=None)


def _run(cmd: list) -> str:
    r = subprocess.run([str(c) for c in cmd], capture_output=True, text=True, encoding="utf-8", errors="replace",
                       env={**os.environ, "LC_ALL": "C"})
    if r.returncode:
        raise BuildError((r.stderr or r.stdout).strip())
    return (r.stdout + r.stderr).strip()


def _hal_conf(hal: Path, modules: tuple[str, ...]) -> str:
    """由官方模板生成配置：只启用需要的模块，与 CubeMX 只勾选这些模块时相同。"""
    template = hal / "Drivers/STM32F1xx_HAL_Driver/Inc/stm32f1xx_hal_conf_template.h"
    keep = {"HAL_MODULE_ENABLED", *(f"HAL_{m}_MODULE_ENABLED" for m in modules)}

    def sub(m: re.Match) -> str:
        return m[0] if m[1] in keep else f"/* {m[0]} */"
    return re.sub(r"^#define (HAL_(?:\w+_)?MODULE_ENABLED)\b", sub, template.read_text("utf-8", "replace"), flags=re.M)


def _check_vectors(nm: str, sources: list[Path]) -> list[str]:
    """源码中启用的每个中断都必须有自己的处理函数，否则触发后会停在 Default_Handler。返回已核对的函数名。"""
    addr = {f[2]: f[0] for f in (ln.split() for ln in nm.splitlines()) if len(f) == 3}
    names = {"SysTick_Handler"}
    for s in sources:
        names |= {f"{n}_IRQHandler" for n in re.findall(r"HAL_NVIC_EnableIRQ\((\w+)_IRQn\)", s.read_text("utf-8"))}
    bad = [n for n in sorted(names) if addr.get(n) in (None, addr["Default_Handler"])]
    if bad:
        raise BuildError("中断没有处理函数：" + "、".join(bad))
    return sorted(names)


def _flags(gcc: Path, hal: Path, define: str, opt: str, conf_dir: Path) -> list:
    drv = hal / "Drivers"
    return [gcc, *CPU, "-std=gnu11", opt, "-g", "-ffunction-sections", "-fdata-sections", f"-D{define}", "-DUSE_HAL_DRIVER",
            "-isystem", conf_dir, "-isystem", drv / "STM32F1xx_HAL_Driver/Inc",
            "-isystem", drv / "CMSIS/Device/ST/STM32F1xx/Include", "-isystem", drv / "CMSIS/Include"]


def _compile(cc: list, sources: list[Path], out: Path) -> list[Path]:
    def one(s: Path) -> Path:
        o, tmp = out / (s.stem + ".o"), out / (s.stem + ".tmp.o")
        _run([*cc, "-c", s, "-o", tmp])
        tmp.replace(o)              # 中途被打断时不留下半个文件
        return o
    return list(_POOL.map(one, sources))


def _library(gcc: Path, hal: Path, define: str, opt: str, out: Path) -> list[Path]:
    """官方库按芯片只编译一次。目录名包含编译器、HAL 路径、参数和配置的摘要，任何一项改变都会重新编译。"""
    modules = tuple(sorted({m for t in TARGETS.values() if t.define == define for m in t.modules}))
    src, tpl = hal / "Drivers/STM32F1xx_HAL_Driver/Src", hal / "Drivers/CMSIS/Device/ST/STM32F1xx/Source/Templates"
    conf = _hal_conf(hal, modules)
    key = hashlib.sha256("\n".join([str(gcc), str(hal), define, opt, *CPU, conf]).encode()).hexdigest()[:12]
    d = out / "_hal" / f"{define}{opt}-{key}"
    files = [src / "stm32f1xx_hal.c", tpl / "system_stm32f1xx.c", tpl / f"gcc/startup_{define.lower()}.s"]
    for m in modules:
        files += [p for p in (src / f"stm32f1xx_hal_{m.lower()}{x}.c" for x in ("", "_ex")) if p.exists()]
    with _LIB_LOCK:
        d.mkdir(parents=True, exist_ok=True)
        (d / "stm32f1xx_hal_conf.h").write_text(conf, "utf-8")
        _compile([*_flags(gcc, hal, define, opt, d), "-w"], [f for f in files if not (d / (f.stem + ".o")).exists()], d)
    return [d / (f.stem + ".o") for f in files]


def build(name: str, gcc: Path, hal: Path, out: Path = OUT, opt: str = "-Os") -> dict:
    """编译一个例程。例程代码的任何警告都视为错误。返回占用与核对结果。"""
    t, d = TARGETS[name], out / name
    lib = _library(gcc, hal, t.define, opt, out)
    shutil.rmtree(d, ignore_errors=True)
    d.mkdir(parents=True, exist_ok=True)
    # 例程自己的配置只启用 README 要求勾选的模块，缺少模块时在这里就会报错
    (d / "stm32f1xx_hal_conf.h").write_text(_hal_conf(hal, t.modules), "utf-8")
    (d / "link.ld").write_text(LINK.format(flash=t.flash_kb, ram=t.ram_kb), "utf-8")
    own = [*sorted((FW / "common").glob("*.c")), *sorted((FW / name).glob("*.c"))]
    objs = _compile([*_flags(gcc, hal, t.define, opt, d), f"-I{FW / 'common'}", f"-I{FW / name}", *WARN], own, d)

    elf = d / f"{name}.elf"
    notes = _run([gcc, *CPU, *objs, *lib, "-T", d / "link.ld", "-specs=nano.specs", "-specs=nosys.specs", "-Wl,--gc-sections",
                  "-Wl,--no-warn-rwx-segments", f"-Wl,-Map={d / (name + '.map')}", "-lm", "-o", elf])
    # nosys 为没有操作系统的芯片提供空的 _write、_read 等函数，例程不使用；其他链接警告一律视为错误
    if bad := [ln for ln in notes.splitlines() if "warning:" in ln and "is not implemented and will always fail" not in ln]:
        raise BuildError("\n".join(bad))

    def tool(n: str) -> Path:
        return gcc.with_name(gcc.name.replace("gcc", n))
    for fmt, ext in (("ihex", "hex"), ("binary", "bin")):
        _run([tool("objcopy"), "-O", fmt, elf, elf.with_suffix("." + ext)])
    text, data, bss = (int(x) for x in _run([tool("size"), elf]).splitlines()[1].split()[:3])
    return {"name": name, "chip": t.chip, "flash": text + data, "flash_max": t.flash_kb * 1024,
            "ram": data + bss, "ram_max": t.ram_kb * 1024, "irq": _check_vectors(_run([tool("nm"), elf]), own), "elf": elf}


def main() -> int:
    ap = argparse.ArgumentParser(description="编译 STM32 例程（不烧录）")
    ap.add_argument("names", nargs="*", metavar="例程名", help="、".join(TARGETS) + "；默认全部")
    ap.add_argument("--opt", default="-Os", help="优化级别，默认 -Os")
    a = ap.parse_args()
    if bad := [n for n in a.names if n not in TARGETS]:
        ap.error("没有这个例程：" + "、".join(bad))
    gcc, hal = find_gcc(), find_hal()
    if not gcc or not hal:
        print("缺少" + "和".join(x for x, ok in (("ARM 编译器（安装 STM32CubeIDE）", gcc), ("F1 HAL 库（在 CubeMX 中下载 STM32CubeF1）", hal)) if not ok)
              + "，也可以用环境变量指定，见本文件开头。")
        return 1
    print(f"编译器：{gcc}\nHAL 库：{hal.name}\n", flush=True)

    def one(name: str) -> tuple[bool, str]:
        try:
            r = build(name, gcc, hal, opt=a.opt)
        except BuildError as e:
            return False, f"[失败] {name}\n{e}\n"
        return True, (f"[通过] {name}（{r['chip']}）  Flash {r['flash'] / 1024:.1f}/{r['flash_max'] // 1024} KB  "
                      f"内存 {r['ram'] / 1024:.1f}/{r['ram_max'] // 1024} KB\n"
                      f"       中断：{'、'.join(r['irq'])}\n")
    with ThreadPoolExecutor(4) as ex:
        res = list(ex.map(one, a.names or TARGETS))
    print("\n".join(s for _, s in res))
    ok = all(x for x, _ in res)
    print(f"结果在 {OUT}" if ok else "有例程没有编译通过。")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
