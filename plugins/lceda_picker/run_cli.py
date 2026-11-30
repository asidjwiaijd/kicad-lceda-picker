"""不依赖 PYTHONPATH 的命令行入口：python <插件目录>/lceda_picker/run_cli.py search STM32F103 --json"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from lceda_picker.cli import main  # noqa: E402

sys.exit(main())
