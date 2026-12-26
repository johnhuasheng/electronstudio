"""模块注册表与插件加载。

每个功能页都是一个 ``ModuleSpec``。内置模块与外部插件走同一条注册路径：
外部插件是放在 ``<数据目录>/plugins`` 或程序目录 ``plugins`` 下的 .py 文件，
需要实现 ``register(registry)``。插件以完整权限运行，只应安装可信来源的插件。
"""
from __future__ import annotations

import importlib
import importlib.util
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import logbus, paths

log = logbus.get("plugin")


@dataclass(frozen=True)
class ModuleSpec:
    id: str
    title: str
    icon: str
    category: str
    factory: Callable[[], object]
    order: int = 100
    tip: str = ""


class Registry:
    def __init__(self) -> None:
        self._m: dict[str, ModuleSpec] = {}

    def add(self, spec: ModuleSpec) -> None:
        if spec.id in self._m:
            raise ValueError(f"模块 id 重复：{spec.id}")
        self._m[spec.id] = spec

    def get(self, mid: str) -> ModuleSpec | None:
        return self._m.get(mid)

    def all(self) -> list[ModuleSpec]:
        return sorted(self._m.values(), key=lambda s: s.order)


def lazy(module: str, cls: str) -> Callable[[], object]:
    """延迟导入，加快启动。"""
    def make():
        return getattr(importlib.import_module(module), cls)()
    return make


def load_external(reg: Registry) -> list[str]:
    loaded = []
    dirs = {paths.program_dir() / "plugins", paths.data_dir() / "plugins"}
    for d in dirs:
        if not d.is_dir():
            continue
        for f in sorted(Path(d).glob("*.py")):
            if f.name.startswith("_"):
                continue
            try:
                sp = importlib.util.spec_from_file_location(f"es_plugin_{f.stem}", f)
                mod = importlib.util.module_from_spec(sp)
                sp.loader.exec_module(mod)
                mod.register(reg)
                loaded.append(f.stem)
                log.info("已加载插件：%s", f.name)
            except Exception as e:  # noqa: BLE001 —— 插件故障不能影响主程序
                log.error("插件 %s 加载失败：%s", f.name, e)
    return loaded
