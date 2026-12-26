"""JSON 设置存储：原子写入，损坏时回退到默认值并保留坏文件。"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any

from . import paths


def write_json_atomic(path: Path, obj: Any) -> None:
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


class Settings:
    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path else paths.data_dir() / "settings.json"
        self._lock = threading.RLock()
        self._d: dict[str, Any] = {}
        if self.path.exists():
            try:
                self._d = json.loads(self.path.read_text(encoding="utf-8"))
                if not isinstance(self._d, dict):
                    raise ValueError("设置文件格式错误")
            except (ValueError, OSError):
                self._d = {}
                try:
                    os.replace(self.path, self.path.with_suffix(".bad.json"))
                except OSError:
                    pass

    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            return self._d.get(key, default)

    def set(self, key: str, value: Any, save: bool = True) -> None:
        with self._lock:
            self._d[key] = value
            if save:
                self.save()

    def save(self) -> None:
        with self._lock:
            write_json_atomic(self.path, self._d)


_inst: Settings | None = None


def settings() -> Settings:
    global _inst
    if _inst is None:
        _inst = Settings()
    return _inst
