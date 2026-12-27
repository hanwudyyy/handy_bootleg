"""用户设置，存在 ~/.config/handy-bootleg/settings.json：新工程放在哪里、最近打开过哪些工程、界面外观。"""

import json
import os
from pathlib import Path

from .windows import WINDOWS

RECENT = 8


def _file():
    return Path(os.environ.get("XDG_CONFIG_HOME") or "~/.config").expanduser() / "handy-bootleg" / "settings.json"


def _load():
    try:
        data = json.loads(_file().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(**changes):
    path = _file()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps({**_load(), **changes}, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temp, path)
    except OSError:
        pass  # 记不住只是下次要再选一遍，不影响做事


def folder():
    """新工程的文件夹；None 表示还没选过，空文字表示放在素材旁边。"""
    return _load().get("folder")


def suggested(footage=None):
    """建议的文件夹：素材在外接盘上就用同一块盘，不占主硬盘。"""
    if WINDOWS:
        drive = Path(footage).resolve().drive if footage else ""
        if drive and drive != Path.home().drive and os.access(drive + "\\", os.W_OK):
            return str(Path(drive + "\\", "bootleg"))
        return r"~\Videos\bootleg"
    if footage:
        parts = Path(footage).resolve().parts
        if parts[1] == "Volumes" and os.access(Path(*parts[:3]), os.W_OK):
            return str(Path(*parts[:3], "bootleg"))
    return "~/Movies/bootleg"


def set_folder(text):
    _save(folder=text)


def appearance():
    """auto 跟随系统，或 dark、light。"""
    saved = _load().get("appearance")
    return saved if saved in ("dark", "light") else "auto"


def set_appearance(name):
    _save(appearance=name)


def language():
    """auto 跟随系统，或 zh、en。"""
    saved = _load().get("language")
    return saved if saved in ("zh", "en") else "auto"


def set_language(name):
    _save(language=name)


def places():
    """哪些文件夹里放过中间文件，启动时在这些地方找残留。"""
    return _load().get("places", [])


def note_place(folder):
    if str(folder) not in places():
        _save(places=[str(folder), *places()][:50])


def recent():
    """最近打开过、现在还在的工程，新的在前。"""
    return [p for p in map(Path, _load().get("recent", [])) if p.is_file()]


def remember(path):
    path = str(Path(path).resolve())
    _save(recent=[path, *(p for p in _load().get("recent", []) if p != path)][:RECENT])
