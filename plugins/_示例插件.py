"""插件示例。去掉文件名开头的下划线后重启软件即可加载。"""
from PySide6.QtWidgets import QLabel

from electronstudio.core.plugin import ModuleSpec
from electronstudio.ui.widgets import ModulePage


class DemoPage(ModulePage):
    def __init__(self):
        super().__init__()
        self.setCentralWidget(QLabel("这是一个外部插件页面"))


def register(registry):
    registry.add(ModuleSpec("demo_plugin", "示例插件", "chip", "插件", DemoPage, 900, "外部插件演示"))
