"""工程旁的 .bootleg-cache：电平测量和声音比对的结果。删掉也没关系，需要时会重新计算。"""

import hashlib
import os


def path(project, clips, detail, suffix):
    """结果存在哪里。文件的位置、大小、修改时间有一样变了，就是另一个结果。"""
    parts = []
    for clip in clips:
        stat = clip.file.stat()
        parts.append(f"{clip.file.resolve()}|{stat.st_size}|{stat.st_mtime_ns}")
    key = "|".join([*parts, str(detail)])
    return project.path.parent / ".bootleg-cache" / (hashlib.sha1(key.encode()).hexdigest() + suffix)


def save(path, write):
    """write(临时文件) 写完才换上去，其他线程不会读到半个文件。"""
    path.parent.mkdir(exist_ok=True)
    temp = path.with_suffix(".tmp" + path.suffix)
    write(temp)
    os.replace(temp, path)
