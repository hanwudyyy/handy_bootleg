"""给 MP4/MOV 补登第二份视频编码说明。

H.265 的解码参数存放在索引（moov）的 stsd 表里。插入的空档画面与原片参数不同，需要各用
各的说明，而 ffmpeg 拼接时只写第一份，苹果的解码器会因此报错。这里把空档画面的说明追加进
stsd，并在 stsc 表里标明哪些帧用它。只改文件末尾的索引，不动任何音视频数据。
"""

import struct

import numpy as np

from .lang import T

_CONTAINERS = {b"moov", b"trak", b"mdia", b"minf", b"stbl", b"edts"}


def _boxes(data, start=0, end=None):
    end = len(data) if end is None else end
    while start + 8 <= end:
        size, kind = struct.unpack_from(">I4s", data, start)
        yield kind, start, start + size
        start += size


def _parse(data):
    """[(类型, 内容)]；容器的内容是同样结构的列表。"""
    return [[k, _parse(data[a + 8:b]) if k in _CONTAINERS else data[a + 8:b]]
            for k, a, b in _boxes(data)]


def _build(tree):
    out = b""
    for kind, body in tree:
        body = _build(body) if isinstance(body, list) else body
        out += struct.pack(">I4s", len(body) + 8, kind) + body
    return out


def _get(tree, *path):
    for kind in path:
        tree = next((b for k, b in tree if k == kind), None)
        if tree is None:
            return None
    return tree


def _read_moov(file):
    """返回 (moov 的位置, 之后是否还有内容, 解析结果)。"""
    file.seek(0, 2)
    total, at = file.tell(), 0
    while at < total:
        file.seek(at)
        size, kind = struct.unpack(">I4s", file.read(8))
        header = 8
        if size == 1:
            size, header = struct.unpack(">Q", file.read(8))[0], 16
        if kind == b"moov":
            return at, at + size < total, _parse(file.read(size - header))
        at += size
    raise ValueError(T("找不到 moov"))


def _video_track(moov):
    return next(b for k, b in moov if k == b"trak" and _get(b, b"mdia", b"hdlr")[8:12] == b"vide")


def _table(body, columns):
    count = struct.unpack_from(">I", body, 4)[0]
    return np.frombuffer(body, ">u4", count * columns, 8).reshape(-1, columns).astype(np.int64)


def _pack(rows, kind=">u4"):
    rows = np.asarray(rows)
    return struct.pack(">II", 0, len(rows)) + rows.astype(kind).tobytes()


def add_descriptions(path, fills):
    """fills：[(开始秒, 结束秒, 空档画面的 MP4 文件)]，时间以成片为准。"""
    with open(path, "r+b") as file:
        position, followed, moov = _read_moov(file)
        if followed:
            raise ValueError(T("moov 不在文件末尾"))
        track = _video_track(moov)
        stbl = _get(track, b"mdia", b"minf", b"stbl")
        table = {k: b for k, b in stbl}
        header = _get(track, b"mdia", b"mdhd")
        scale = struct.unpack_from(">I", header, 20 if header[0] else 12)[0]

        stts = _table(table[b"stts"], 2)
        deltas = np.repeat(stts[:, 1], stts[:, 0])
        times = np.concatenate([[0], np.cumsum(deltas)[:-1]])
        if b"ctts" in table:
            ctts = _table(table[b"ctts"], 2)
            offsets = np.where(ctts[:, 1] >= 2**31, ctts[:, 1] - 2**32, ctts[:, 1])
            times = times + np.repeat(offsets, ctts[:, 0])
        times = (times - times.min()) / scale
        count = len(times)

        # 每一帧用第几份说明（从 1 开始）
        entries, which = [table[b"stsd"][8:]], np.ones(count, np.int64)
        for start, end, source in fills:
            with open(source, "rb") as f:
                stsd = _get(_video_track(_read_moov(f)[2]), b"mdia", b"minf", b"stbl", b"stsd")
            if stsd[8:] not in entries:
                entries.append(stsd[8:])
            # 空档之前的帧时间戳都更早、之后的都更晚，所以按数量就能定位（表按解码顺序排列）
            low, high = (int((times < t - 0.001).sum()) for t in (start, end))
            which[low:high] = entries.index(stsd[8:]) + 1

        sizes = table[b"stsz"]
        fixed = struct.unpack_from(">I", sizes, 4)[0]
        sizes = (np.full(count, fixed) if fixed
                 else np.frombuffer(sizes, ">u4", count, 12).astype(np.int64))
        wide = b"co64" in table
        chunks = (np.frombuffer(table[b"co64"], ">u8", -1, 8).astype(np.int64) if wide
                  else _table(table[b"stco"], 1)[:, 0])
        stsc = _table(table[b"stsc"], 3)
        spans = np.diff(np.append(stsc[:, 0], len(chunks) + 1))
        per_chunk = np.repeat(stsc[:, 1], spans)

        # 在说明切换处把数据块一分为二，再重写 stsc 和块位置表
        new_chunks, rows, sample = [], [], 0
        for offset, n in zip(chunks, per_chunk):
            part = which[sample:sample + n]
            cuts = [0, *(np.flatnonzero(np.diff(part)) + 1), n]
            for a, b in zip(cuts, cuts[1:]):
                new_chunks.append(offset + sizes[sample:sample + a].sum())
                if not rows or rows[-1][1:] != (b - a, part[a]):
                    rows.append((len(new_chunks), b - a, part[a]))
            sample += n

        replace = {
            b"stsd": struct.pack(">II", 0, len(entries)) + b"".join(entries),
            b"stsc": _pack(rows),
            b"co64" if wide else b"stco": _pack(new_chunks, ">u8" if wide else ">u4"),
        }
        for box in stbl:
            box[1] = replace.get(box[0], box[1])
        file.seek(position)
        file.write(_build([[b"moov", moov]]))
        file.truncate()
