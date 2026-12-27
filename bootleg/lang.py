"""决定程序用中文还是英文。源码里写中文，英文在 english.py 里按中文原文查。"""

import os
import subprocess

from .english import ENGLISH
from .windows import WINDOWS, language

LANGUAGES = ("zh", "en")
current = "zh"


def use(name):
    """换成 zh 或 en；其他为跟随系统。"""
    global current
    current = name if name in LANGUAGES else system()


def system():
    """系统的语言：先看终端的 LC_ALL、LC_MESSAGES、LANG，都没有时看 macOS、Windows 的首选语言。"""
    for key in ("LC_ALL", "LC_MESSAGES", "LANG"):
        locale = os.environ.get(key, "")
        if locale and not locale.startswith("C") and locale != "POSIX":
            break
    else:
        if WINDOWS:
            return "zh" if language().lower().startswith("zh") else "en"
        try:
            shown = subprocess.run(["defaults", "read", "-g", "AppleLanguages"], capture_output=True, text=True)
            locale = shown.stdout.strip('( \n"')
        except OSError:
            locale = ""
    return "zh" if locale.lower().startswith("zh") else "en"


def T(text, *values):
    """text 在当前语言里的写法，没有译文就用原文；有 values 时按 str.format 填进去。"""
    if current == "en":
        text = ENGLISH.get(text, text)
    return text.format(*values) if values else text
