"""与 macOS、Windows 桌面打交道：系统通知、在访达或资源管理器里显示。其他系统上什么也不做。"""

import os
import subprocess
import sys

from .windows import WINDOWS

MAC = sys.platform == "darwin"
# 文字从环境变量取，不拼进脚本里
BALLOON = """Add-Type -AssemblyName System.Windows.Forms, System.Drawing
$icon = New-Object System.Windows.Forms.NotifyIcon
$icon.Icon = [System.Drawing.SystemIcons]::Information
$icon.Visible = $true
$icon.ShowBalloonTip(5000, 'handy_bootleg', $env:BOOTLEG_TEXT, 'None')
Start-Sleep 6
$icon.Dispose()"""


def notify(text):
    if MAC:
        _open(["osascript", "-e", "on run argv", "-e",
               'display notification (item 1 of argv) with title "handy_bootleg" sound name "Glass"', "-e", "end run", text])
    elif WINDOWS:
        _open(["powershell", "-NoProfile", "-Command", BALLOON], env={**os.environ, "BOOTLEG_TEXT": text},
              creationflags=subprocess.CREATE_NO_WINDOW)


def reveal(path):
    if MAC:
        _open(["open", "-R", str(path)])
    elif WINDOWS:
        _open(f'explorer /select,"{path}"')  # explorer 只认这种引号写法


def dark():
    """系统现在是不是深色外观；查不到时按深色。"""
    if MAC:
        return subprocess.run(["defaults", "read", "-g", "AppleInterfaceStyle"],
                              capture_output=True, text=True).stdout.strip() == "Dark"
    if WINDOWS:
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as key:
                return not winreg.QueryValueEx(key, "AppsUseLightTheme")[0]
        except OSError:
            pass
    return True


def _open(command, **options):
    subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **options)
