"""python -m lceda_picker <命令> ...   命令行（见 cli.py）
python -m lceda_picker [--open] [--register] [--port N]   启动本地服务
"""

import sys

from . import cli

if len(sys.argv) > 1 and (sys.argv[1] in cli.COMMANDS or sys.argv[1] in ("-h", "--help")):
    sys.exit(cli.main())

from .server import main  # noqa: E402

main()
