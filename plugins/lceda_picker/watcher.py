"""联动启动：跟随 KiCad 自动启停选择器服务。

登录时由启动项运行 `run_server.pyw --follow-kicad`，本进程常驻但不占端口：
每秒检查一次 KiCad（kicad / eeschema / pcbnew）进程，
  * KiCad 启动 → 立即在本进程内启动 HTTP 服务（模块已预先导入，远程符号面板打开时服务已就绪）；
  * KiCad 全部退出 GRACE 秒后 → 停止服务、释放端口，继续等待下次启动。
端口被其他实例占用（手动启动的服务、PCB 编辑器内的服务）时不抢占，等它释放后再接手。

同一用户只运行一个监视进程；`stop_watcher()` 通知已运行的监视进程退出（安装/卸载时使用）。
"""

import os
import sys
import threading
import time

from . import server

GRACE = 10  # KiCad 退出后多久停止服务（秒），给“关闭后马上重开”留余地
INTERVAL = 1.0

if sys.platform == "win32":
    KICAD_PROCESSES = {"kicad.exe", "eeschema.exe", "pcbnew.exe"}
else:
    KICAD_PROCESSES = {"kicad", "eeschema", "pcbnew"}


def log(msg):
    try:
        print(time.strftime("%Y-%m-%d %H:%M:%S"), "[联动]", msg, flush=True)
    except (OSError, ValueError, AttributeError):  # 日志写不出去不能影响监视
        pass


# ------------------------------------------------------------------ 进程检测 / 单实例

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)

    class _PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", ctypes.c_wchar * 260),
        ]

    _k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    _k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    _k32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
    _k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
    _k32.CloseHandle.argtypes = [wintypes.HANDLE]
    _k32.CreateMutexW.restype = wintypes.HANDLE
    _k32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
    _k32.OpenMutexW.restype = wintypes.HANDLE
    _k32.OpenMutexW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    _k32.CreateEventW.restype = wintypes.HANDLE
    _k32.CreateEventW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
    _k32.OpenEventW.restype = wintypes.HANDLE
    _k32.OpenEventW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    _k32.SetEvent.argtypes = [wintypes.HANDLE]
    _k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]

    _INVALID = wintypes.HANDLE(-1).value
    _MUTEX = "Local\\KiCadLcedaPickerWatcher"
    _QUIT = "Local\\KiCadLcedaPickerWatcherQuit"

    def running_kicad():
        """返回正在运行的 KiCad 进程名集合。"""
        snap = _k32.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
        if not snap or snap == _INVALID:
            return set()
        found = set()
        try:
            e = _PROCESSENTRY32W()
            e.dwSize = ctypes.sizeof(e)
            ok = _k32.Process32FirstW(snap, ctypes.byref(e))
            while ok:
                name = e.szExeFile.lower()
                if name in KICAD_PROCESSES:
                    found.add(name)
                ok = _k32.Process32NextW(snap, ctypes.byref(e))
        finally:
            _k32.CloseHandle(snap)
        return found

    class _Instance:
        def __init__(self):
            self.mutex = _k32.CreateMutexW(None, False, _MUTEX)
            self.primary = bool(self.mutex) and ctypes.get_last_error() != 183  # ERROR_ALREADY_EXISTS
            self.quit = _k32.CreateEventW(None, True, False, _QUIT) if self.primary else None

        def wait(self, seconds):
            """等待 seconds 秒；收到退出通知返回 True。"""
            return _k32.WaitForSingleObject(self.quit, int(seconds * 1000)) == 0

        def close(self):
            for h in (self.quit, self.mutex):
                if h:
                    _k32.CloseHandle(h)

    def watcher_running():
        h = _k32.OpenMutexW(0x00100000, False, _MUTEX)  # SYNCHRONIZE
        if h:
            _k32.CloseHandle(h)
            return True
        return False

    def _signal_quit():
        h = _k32.OpenEventW(0x0002, False, _QUIT)  # EVENT_MODIFY_STATE
        if not h:
            return False
        _k32.SetEvent(h)
        _k32.CloseHandle(h)
        return True

else:
    import signal
    import subprocess

    _PIDFILE = os.path.join(os.path.expanduser("~"), ".lceda_picker.watch.pid")

    def running_kicad():
        try:
            out = subprocess.run(["ps", "-A", "-o", "comm="], capture_output=True, text=True, timeout=5).stdout
        except (OSError, subprocess.SubprocessError):
            return set()
        return {os.path.basename(line.strip()).lower() for line in out.splitlines()} & KICAD_PROCESSES

    def _pid_alive(pid):
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False

    def _read_pid():
        try:
            with open(_PIDFILE) as f:
                return int(f.read().strip() or 0)
        except (OSError, ValueError):
            return 0

    class _Instance:
        def __init__(self):
            pid = _read_pid()
            self.primary = not (pid and pid != os.getpid() and _pid_alive(pid))
            self.event = threading.Event()
            if self.primary:
                with open(_PIDFILE, "w") as f:
                    f.write(str(os.getpid()))
                signal.signal(signal.SIGTERM, lambda *a: self.event.set())

        def wait(self, seconds):
            return self.event.wait(seconds)

        def close(self):
            if self.primary and _read_pid() == os.getpid():
                try:
                    os.remove(_PIDFILE)
                except OSError:
                    pass

    def watcher_running():
        pid = _read_pid()
        return bool(pid and _pid_alive(pid))

    def _signal_quit():
        pid = _read_pid()
        if pid and _pid_alive(pid):
            os.kill(pid, signal.SIGTERM)
            return True
        return False


def stop_watcher(timeout=5.0):
    """通知已运行的监视进程退出（会顺带停止它启动的服务）。返回是否有进程被停止。"""
    if not _signal_quit():
        return False
    end = time.monotonic() + timeout
    while watcher_running() and time.monotonic() < end:
        time.sleep(0.1)
    return True


# ------------------------------------------------------------------ 主循环

def run(port=server.DEFAULT_PORT, grace=GRACE, interval=INTERVAL):
    inst = _Instance()
    if not inst.primary:
        inst.close()
        log("监视进程已在运行，退出")
        return
    srv = thread = None
    last_seen = 0.0
    retry_at = 0.0
    seen = set()
    log("等待 KiCad 启动（端口 %d，KiCad 退出 %d 秒后停止服务）" % (port, grace))
    try:
        while True:
            now = time.monotonic()
            procs = running_kicad()
            if procs:
                last_seen = now
            if procs != seen:
                log("KiCad 进程: %s" % (", ".join(sorted(procs)) or "无"))
                seen = procs

            if thread is not None and not thread.is_alive():
                # 服务被 /api/shutdown 关掉（例如 PCB 编辑器接管端口），稍后再接手
                srv.server_close()
                srv = thread = None
                retry_at = now + 3
                log("服务已被其他进程接管/关闭")

            if procs and srv is None and now >= retry_at:
                try:
                    srv = server.Server(("127.0.0.1", port), server.Handler)
                except OSError:
                    srv = None
                    retry_at = now + 5  # 端口被其他实例占用：不抢，过会儿再看
                else:
                    thread = threading.Thread(target=srv.serve_forever, name="lceda-picker", daemon=True)
                    thread.start()
                    log("检测到 KiCad，服务已启动: http://127.0.0.1:%d" % port)
            elif srv is not None and not procs and now - last_seen >= grace:
                srv.shutdown()
                srv.server_close()
                srv = thread = None
                log("KiCad 已退出，服务已停止")

            if inst.wait(interval):
                log("收到退出通知")
                break
    finally:
        if srv is not None:
            srv.shutdown()
            srv.server_close()
        inst.close()
