"""无窗口启动选择器服务（双击或用 pythonw 运行）。

KiCad 10 原理图编辑器的“远程符号”面板需要此服务在后台运行。
参数与 `python -m lceda_picker` 相同，例如 --open 会顺便打开浏览器。
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

if sys.stderr is None or sys.stdout is None or os.path.basename(sys.executable).lower() == "pythonw.exe":
    # pythonw 没有控制台：日志写到文件
    log = os.path.join(os.path.expanduser("~"), ".lceda_picker.log")
    sys.stdout = sys.stderr = open(log, "a", encoding="utf-8", buffering=1)

from lceda_picker.server import main  # noqa: E402

main()
