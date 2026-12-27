"""中间文件写在成片（对齐时是工程）旁边的 .bootleg-tmp 里：同一块盘，不占系统盘。"""

import os
import re
import shutil
import tempfile
from pathlib import Path

from . import settings
from .windows import WINDOWS, running

NAME = ".bootleg-tmp"
SYSTEM = tempfile.gettempdir()


class Space(tempfile.TemporaryDirectory):
    """放中间文件的文件夹，名字里有进程号。folder 为 None 或不能写时用系统的临时文件夹。

    用 with 打开时，这期间其他代码（包括子进程）的临时文件也都写到这里。
    """

    def __init__(self, folder=None):
        try:
            if folder is None:
                raise OSError
            parent = Path(folder).resolve() / NAME
            parent.mkdir(exist_ok=True)
            super().__init__(prefix=f"{os.getpid()}-", dir=parent, ignore_cleanup_errors=WINDOWS)  # 刚关掉的程序可能还占着文件
            settings.note_place(parent.parent)
        except OSError:
            super().__init__(prefix=f"bootleg-{os.getpid()}-", dir=SYSTEM, ignore_cleanup_errors=WINDOWS)

    def __enter__(self):
        self.before = tempfile.tempdir, os.environ.get("TMPDIR")
        tempfile.tempdir = os.environ["TMPDIR"] = self.name
        return self.name

    def __exit__(self, *error):
        tempfile.tempdir, folder = self.before
        if folder is None:
            del os.environ["TMPDIR"]
        else:
            os.environ["TMPDIR"] = folder
        self.cleanup()

    def cleanup(self):
        super().cleanup()
        _remove_empty(Path(self.name).parent)


def leftovers():
    """中途被强行结束的 bootleg 留下的文件夹；还在运行的不算。"""
    found = [path for place in settings.places() for path in Path(place, NAME).glob("*-*")]
    found += Path(SYSTEM).glob("bootleg-*-*")
    return [path for path in found if (m := re.match(r"(?:bootleg-)?(\d+)-", path.name))
            and path.is_dir() and not _running(int(m[1]))]


def size(folders):
    return sum(f.lstat().st_size for folder in folders for f in folder.rglob("*") if f.is_file())


def clean(folders):
    for folder in folders:
        shutil.rmtree(folder, ignore_errors=True)
        _remove_empty(folder.parent)


def _remove_empty(parent):
    if parent.name == NAME:
        try:
            parent.rmdir()
        except OSError:  # 别的 bootleg 还在用
            pass


def _running(pid):
    if WINDOWS:
        return running(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        pass
    return True
