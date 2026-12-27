"""只在 Windows 上用到的系统调用。其他系统也能导入，调用时才需要 Windows。"""

import ctypes
import io
import os
import re
import time

WINDOWS = os.name == "nt"


class Pipe(io.RawIOBase):
    """mpv 的命名管道，用法与 socket 相同。

    必须用异步方式打开：同步的管道上，读取线程在等消息时，另一个线程写不进去。
    """

    handle = None  # 没有连上时

    def __init__(self, name, alive):
        import _winapi
        self.api = _winapi
        late = time.monotonic() + 10
        while True:
            try:
                self.handle = _winapi.CreateFile(name, _winapi.GENERIC_READ | _winapi.GENERIC_WRITE, 0, 0,
                                                 _winapi.OPEN_EXISTING, _winapi.FILE_FLAG_OVERLAPPED, 0)
                return
            except OSError:  # mpv 还没有准备好
                if not alive() or time.monotonic() > late:
                    raise
                time.sleep(0.02)

    def readable(self):
        return True

    def readinto(self, buffer):
        try:
            job, _ = self.api.ReadFile(self.handle, len(buffer), overlapped=True)
            count, _ = job.GetOverlappedResult(True)
        except OSError:  # 窗口关了
            return 0
        buffer[:count] = job.getbuffer()[:count]
        return count

    def sendall(self, data):
        job, _ = self.api.WriteFile(self.handle, data, overlapped=True)
        job.GetOverlappedResult(True)

    def makefile(self, mode):
        return io.BufferedReader(self)

    def close(self):
        if self.handle and not self.closed:
            self.api.CloseHandle(self.handle)
        super().close()


def running(pid):
    """os.kill(pid, 0) 在 Windows 上是发送 Ctrl+C，不能用来查。"""
    import _winapi
    try:
        handle = _winapi.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    except PermissionError:  # 别的用户的进程
        return True
    except OSError:
        return False
    try:
        return _winapi.GetExitCodeProcess(handle) == _winapi.STILL_ACTIVE
    finally:
        _winapi.CloseHandle(handle)


def memory():
    """内存的字节数。"""
    class Status(ctypes.Structure):
        _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong),
                    *((name, ctypes.c_ulonglong) for name in ("total", "free", "a", "b", "c", "d", "e"))]
    status = Status(length=ctypes.sizeof(Status))
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status))
    return status.total


def language():
    """界面语言，如 zh-CN。"""
    name = ctypes.create_unicode_buffer(85)
    ctypes.windll.kernel32.LCIDToLocaleName(ctypes.windll.kernel32.GetUserDefaultUILanguage(), name, 85, 0)
    return name.value


def drives():
    return [f"{letter}:\\" for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ" if os.path.exists(f"{letter}:\\")]


def split_paths(text):
    """拖入的几个路径：有空格的带双引号，反斜杠不是转义。"""
    return [quoted or plain for quoted, plain in re.findall(r'"([^"]*)"|(\S+)', text)]


def safe_name(name):
    """去掉文件名里不能用的字符。"""
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "-", name).rstrip(". ")
