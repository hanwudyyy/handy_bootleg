"""在终端里用盲文点阵画波形，不使用颜色。"""

import numpy as np

from . import levels

ROWS = 3  # 命令行里每个声道占几行
# 盲文字符里 (列, 行) 对应的点
DOTS = np.array([[0x01, 0x02, 0x04, 0x40], [0x08, 0x10, 0x20, 0x80]])


def draw(project, track, start, end, width, log=print):
    """返回多行文字：左右声道波形、标记行（! 爆音，| 文件接缝）、时间轴。"""
    peaks, clipped = levels.envelope(project, track, start, end, width * 2, log)
    lines = []
    for channel, name in enumerate("LR"):
        for i, row in enumerate(braille(peaks[:, channel], ROWS)):
            lines.append(f"{name if i == ROWS // 2 else ' '} {row}")
    marks = [" "] * width
    for clip in project.clips(track):
        length = clip.media.duration
        for time in (clip.to_timeline(0), clip.to_timeline(length)):
            if start < time < end:
                marks[min(width - 1, int((time - start) / (end - start) * width))] = "|"
    for column in range(width):
        if clipped[column * 2:column * 2 + 2].any():
            marks[column] = "!"
    if any(m != " " for m in marks):
        lines.append("  " + "".join(marks).rstrip())
    lines.append("  " + axis(start, end, width))
    return lines


def braille(peaks, rows):
    """每个峰值占半格宽；返回 rows 行文字。"""
    height = rows * 4
    middle = (height - 1) / 2
    distance = abs(np.arange(height) - middle)
    # 每一列从中线向上下伸展；静音也保留中线
    filled = distance[None, :] <= np.maximum(0.5, peaks.clip(0, 1) * height / 2)[:, None]
    for row in range(rows):
        cells = filled[:, row * 4:row * 4 + 4].reshape(-1, 2, 4)
        yield "".join(chr(0x2800 + int((cell * DOTS).sum())) for cell in cells)


def axis(start, end, width):
    line = [" "] * width
    for column in range(0, width - 8, 16):
        seconds = int(start + (end - start) * column / width)
        text = f"{seconds // 3600}:{seconds // 60 % 60:02}:{seconds % 60:02}"
        line[column:column + len(text)] = text
    return "".join(line).rstrip()
