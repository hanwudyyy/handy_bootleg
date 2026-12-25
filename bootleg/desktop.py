"""与 macOS 桌面打交道：系统通知、在访达里显示。其他系统上什么也不做。"""

import subprocess
import sys

MAC = sys.platform == "darwin"


def notify(text):
    _open(["osascript", "-e", "on run argv", "-e",
           'display notification (item 1 of argv) with title "bootleg" sound name "Glass"', "-e", "end run", text])


def reveal(path):
    _open(["open", "-R", str(path)])


def _open(command):
    if MAC:
        subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
