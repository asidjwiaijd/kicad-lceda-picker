"""安装 KiCad 立创EDA 器件选择器。

用法（推荐用 KiCad 自带的 Python 运行，例如 "C:\\Program Files\\KiCad\\10.0\\bin\\python.exe install.py"）：

    python install.py                 安装插件 + 注册到 KiCad 10 远程符号面板 + 联动启动（默认）
    python install.py --autostart kicad   联动启动：登录后常驻一个监视进程，KiCad 运行时自动启动服务、退出后自动停止（默认）
    python install.py --autostart always  开机即启动服务并一直运行
    python install.py --autostart off     不自动启动，需要时双击启动器
    python install.py --no-register   不修改 KiCad 的 eeschema.json
    python install.py --uninstall     卸载

注册远程符号数据源会修改 KiCad 配置文件 eeschema.json（会先备份），运行前请关闭 KiCad。
"""

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = HERE / "plugins" / "lceda_picker"
sys.path.insert(0, str(SRC.parent))

from lceda_picker import library, server  # noqa: E402


def documents_dir():
    if sys.platform == "win32":
        try:
            import ctypes.wintypes

            buf = ctypes.create_unicode_buffer(ctypes.wintypes.MAX_PATH)
            ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buf)  # CSIDL_PERSONAL
            if buf.value:
                return Path(buf.value)
        except Exception:  # noqa: BLE001
            pass
    return Path.home() / "Documents"


def scripting_plugin_dirs(version):
    if sys.platform == "win32" or sys.platform == "darwin":
        base = documents_dir() / "KiCad" / version
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "kicad" / version
    return base / "scripting" / "plugins"


def kicad_running():
    if sys.platform != "win32":
        return False
    try:
        out = subprocess.run(["tasklist"], capture_output=True, text=True, errors="ignore").stdout.lower()
        return any(n in out for n in ("kicad.exe", "eeschema.exe", "pcbnew.exe"))
    except OSError:
        return False


def pythonw():
    exe = Path(sys.executable)
    w = exe.with_name("pythonw.exe")
    return w if w.exists() else exe


def autostart_entry():
    """登录启动项的位置。"""
    if sys.platform == "win32":
        return Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs/Startup/KiCad-LCEDA-Picker.vbs"
    base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return base / "autostart" / "kicad-lceda-picker.desktop"


def _vbs(path, py, script, extra=""):
    args = ' ""%s""' % extra if extra else ""
    path.write_text('CreateObject("WScript.Shell").Run """%s"" ""%s""%s", 0, False\r\n' % (py, script, args),
                    encoding="utf-16")


def write_launchers(dest_pkg, mode):
    """创建手动启动器，并按 mode (kicad/always/off) 设置登录启动项。"""
    py = pythonw()
    script = dest_pkg / "run_server.pyw"
    made = []
    entry = autostart_entry()
    if entry.exists():
        entry.unlink()
    if sys.platform == "win32":
        vbs = dest_pkg / "启动立创选择器服务.vbs"
        _vbs(vbs, py, script)
        made.append(vbs)
        if mode != "off":
            _vbs(entry, py, script, "--follow-kicad" if mode == "kicad" else "")
            made.append(entry)
    else:
        sh = dest_pkg / "start_lceda_picker.sh"
        sh.write_text('#!/bin/sh\nexec "%s" "%s" "$@"\n' % (sys.executable, script), encoding="utf-8")
        sh.chmod(0o755)
        made.append(sh)
        if mode != "off" and sys.platform != "darwin":
            entry.parent.mkdir(parents=True, exist_ok=True)
            entry.write_text("[Desktop Entry]\nType=Application\nName=KiCad LCEDA Picker\nNoDisplay=true\n"
                             "Exec=\"%s\" \"%s\"%s\n" % (sys.executable, script,
                                                          " --follow-kicad" if mode == "kicad" else ""),
                             encoding="utf-8")
            made.append(entry)
    return made


def clear_dir(path, timeout=5.0):
    """删除旧插件目录。刚停止的服务进程可能还没完全退出（目录仍是它的工作目录），稍等重试；
    目录本身删不掉时只清空内容。"""
    import time

    end = time.monotonic() + timeout
    while path.exists():
        try:
            shutil.rmtree(path)
            return
        except OSError:
            if time.monotonic() > end:
                for p in path.iterdir():
                    shutil.rmtree(p) if p.is_dir() else p.unlink()
                return
            time.sleep(0.3)


def stop_running(port):
    """停止旧版本的监视进程和服务，让新安装的代码生效。"""
    from lceda_picker import watcher

    if watcher.stop_watcher():
        print("已停止正在运行的联动监视进程")
    if server.is_running(port) and server.request_shutdown(port):
        import time

        end = time.monotonic() + 5
        while server.is_running(port) and time.monotonic() < end:
            time.sleep(0.2)
        time.sleep(0.5)  # 让进程退出、释放工作目录
        print("已停止正在运行的服务")


def launch(dest_pkg, mode, port):
    """安装后立即按所选模式在后台启动，不必注销重新登录。"""
    if mode == "off":
        return
    cmd = [str(pythonw() if sys.platform == "win32" else sys.executable), str(dest_pkg / "run_server.pyw")]
    if mode == "kicad":
        cmd.append("--follow-kicad")
    if port != server.DEFAULT_PORT:
        cmd += ["--port", str(port)]
    kw = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL,
          "close_fds": True, "cwd": str(dest_pkg.parent)}
    if sys.platform == "win32":
        # 不能继承安装程序的输出管道（安装程序退出后写日志会出错）；pythonw 下日志写到 ~/.lceda_picker.log
        kw["creationflags"] = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    else:
        log = open(Path.home() / ".lceda_picker.log", "a", encoding="utf-8")
        kw.update(stdout=log, stderr=log, start_new_session=True)
    subprocess.Popen(cmd, **kw)
    print("已在后台启动：" + ("联动监视进程（KiCad 运行时自动启动服务）" if mode == "kicad" else "选择器服务"))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--kicad-version", help="KiCad 配置版本，例如 10.0（默认：已安装的最新版本）")
    ap.add_argument("--autostart", nargs="?", const="always", default="kicad", choices=("kicad", "always", "off"),
                    help="自动启动方式：kicad=跟随 KiCad 启停（默认），always=登录后一直运行，off=不自动启动")
    ap.add_argument("--no-register", action="store_true", help="不注册到 KiCad 10 远程符号面板")
    ap.add_argument("--port", type=int, default=server.DEFAULT_PORT)
    ap.add_argument("--uninstall", action="store_true")
    args = ap.parse_args()

    version = args.kicad_version or (library.kicad_versions() or ["10.0"])[0]
    dest = scripting_plugin_dirs(version) / "lceda_picker"

    stop_running(args.port)

    if args.uninstall:
        if dest.exists():
            clear_dir(dest)
            print("已删除", dest)
        t = autostart_entry()
        if t.exists():
            t.unlink()
            print("已删除", t)
        print("如需移除远程数据源，请在 KiCad 远程符号面板的 ⚙ 中删除。")
        return

    dest.parent.mkdir(parents=True, exist_ok=True)
    clear_dir(dest)
    shutil.copytree(SRC, dest, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"), dirs_exist_ok=True)
    print("插件已安装到:", dest)

    for f in write_launchers(dest, args.autostart):
        print("已创建启动器:", f)
    launch(dest, args.autostart, args.port)

    major = int(version.split(".")[0]) if version[0].isdigit() else 0
    url = "http://127.0.0.1:%d" % args.port
    registered = any(p.get("metadata_url", "").rstrip("/") == url
                     for p in library.kicad10_remote_settings(version).get("providers", []))
    if major >= 10 and not args.no_register:
        if registered:
            print("远程符号数据源已注册:", url)
        elif kicad_running():
            print("\n[!] 检测到 KiCad 正在运行：KiCad 退出时会覆盖 eeschema.json。")
            print("    请关闭 KiCad 后重新运行本脚本，或在远程符号面板 ⚙ 中手动添加数据源:")
            print("    http://127.0.0.1:%d" % args.port)
        else:
            path = library.register_remote_provider("http://127.0.0.1:%d" % args.port, version=version)
            print("已注册远程符号数据源 (备份为 eeschema.json.bak-lceda):", path)

    print("\n下一步：")
    if args.autostart == "kicad":
        print("  1. 服务会跟随 KiCad 自动启动/停止（登录后自动生效，无需手动启动）")
    elif args.autostart == "always":
        print("  1. 服务已在后台运行，登录后会自动启动")
    else:
        print("  1. 启动服务：双击启动器，或运行  \"%s\" \"%s\"" % (pythonw(), dest / "run_server.pyw"))
    print("  2. 打开原理图编辑器 → 视图 → 面板 → 远程符号")
    print("  3. PCB 编辑器工具栏会出现“立创EDA 器件选择器”按钮；也可在浏览器打开 http://127.0.0.1:%d/" % args.port)


if __name__ == "__main__":
    main()
