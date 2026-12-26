# ElectronStudio（供 Claude 与其他开发者）

Windows 桌面电子工程工具箱，Python + PySide6，当前版本 1.0.1。本目录是唯一开发版本，直接在这里开发，用本地 git 记录改动，没有远程仓库。

开始工作前先读：
1. `docs/项目交接.md`：来龙去脉、本机情况、常用命令、容易踩的坑、未验证的部分。
2. `TODO.md`：下一步做什么。
3. `docs/原始需求.md`：用户的完整需求，也是验收依据。
4. 需要改代码时再读 `ARCHITECTURE.md`。

用户说“继续”时，从 `TODO.md` 中第一个未完成事项接着做。

# 开发约定

- 界面、文档、注释使用简体中文；目标平台 Windows 10/11，代码保持跨平台。
- 运行测试：`.venv/bin/python -m pytest -q tests`（Linux 自动使用 offscreen；Windows 为 `.venv\Scripts\python`）。
- 自检：`python run.py --selftest` 会打开全部模块后退出，返回码 0 为通过。
- 新增功能页：在 `electronstudio/modules/` 写一个 `ModulePage` 子类，并在 `modules/__init__.py` 注册。
- 计算逻辑放在 `dsp/ calc/ control/ calib/ embedded/`，不得依赖界面，并用已知数学结果写测试。
- 界面不得直接读设备：统一走 `io/link.py` 的 `Connection`；耗时计算走 `core/workers.py`。
- 数据诚信：不得用随机数冒充测量；模拟数据必须带 `is_sim`/`simulated` 标记；测量不可靠时返回 `None` 和原因。
- 颜色与控件只用 `ui/theme.py`、`ui/widgets.py`、`ui/icons.py`，不在页面里另写配色。
- 批处理文件只用 ASCII 字符和 CRLF 换行；中文提示放在 Python 或文本文件中。
- 修改 `docs/使用说明书.md` 后运行 `scripts/build_manual.py`；示例数据由 `scripts/make_examples.py` 生成，不手工修改。
- 固件与虚拟设备（`io/virtual.py`）的命令和上报格式必须一致，改动后运行 `tests/test_firmware.py`。
- 不可见的页面不得做绘制工作。
- 每完成一步更新 `PROGRESS.md` 与 `TODO.md`。
