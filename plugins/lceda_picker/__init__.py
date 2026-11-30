"""KiCad 立创EDA 器件选择器。

* KiCad 10 原理图编辑器：通过“远程符号 (Remote Symbols)”面板使用（见 README）。
* PCB 编辑器：作为 Action 插件加载（工具栏按钮）。
* 独立运行：python -m lceda_picker --open
"""

import os
import sys

__version__ = "0.1.0"

# 只有 KiCad 的 PCB 编辑器加载插件时 pcbnew 才已经被导入；独立运行时不碰 pcbnew。
if "pcbnew" in sys.modules and not os.environ.get("LCEDA_PICKER_NO_REGISTER"):
    try:
        from .action_plugin import LcedaPickerAction

        LcedaPickerAction().register()
    except Exception:  # noqa: BLE001 - 插件错误不能影响 KiCad 启动
        import traceback

        traceback.print_exc()
