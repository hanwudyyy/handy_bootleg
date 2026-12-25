"""与 macOS 桌面打交道：系统通知、在访达里显示。其他系统上什么也不做。"""

import subprocess
import sys

MAC = sys.platform == "darwin"


def notify(text):
    _open(["osascript", "-e", "on run argv", "-e",
           'display notification (item 1 of argv) with title "handy_bootleg" sound name "Glass"', "-e", "end run", text])


def reveal(path):
    _open(["open", "-R", str(path)])


def dark():
    """macOS 现在是不是深色外观；其他系统按深色。"""
    return not MAC or subprocess.run(["defaults", "read", "-g", "AppleInterfaceStyle"],
                                     capture_output=True, text=True).stdout.strip() == "Dark"


def _open(command):
    if MAC:
        subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
