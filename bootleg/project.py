"""多段素材工程：数据结构、show.toml 的读写、全部文件的统一对齐。

时间线以第一段画面为 0 秒，走视频的时钟；没有视频时以最早的录音为准。文件内时间 e（从文件开头算）与时间线时间 T 的关系：
    e = (T - zero) * (1 - drift)
"""

import difflib
import json
import os
import re
import tomllib
from dataclasses import dataclass, field
from datetime import date
from functools import cached_property
from pathlib import Path

import numpy as np

from . import align, ffmpeg
from .ffmpeg import BootlegError

TRACKS = ("original", "mic1", "mic2")
TRACK_NAMES = {"original": "原声", "mic1": "机位1", "mic2": "机位2"}
GAP = 0.5  # 秒；短于此的画面空档直接停在上一帧，不插入画面
OVERLAP = 0.05  # 秒；画面重叠超过此值视为位置有误
MIC_OVERLAP = 1.0  # 秒；两个录音重叠超过此值，说明来自不同机位
SEAMLESS = 0.02  # 秒；两个录音首尾相距小于此值，说明是录音机自动分段，按无缝衔接处理
CONVERTIBLE = ("h264", "hevc", "prores", "mjpeg")  # 能编码成与原片相同规格的编码
PICTURE_SIZES = ("1920x1080", "3840x2160", "photo")  # 没有视频时可选的尺寸，photo 为照片原尺寸
STAMPED = "时间戳"  # 按录音机写入的时间定位
NAMED = "按文件名"  # 没有任何依据，按文件名顺序首尾相接
ALONE = "单独"  # 只有这一个录音，就是时间线本身
MANUAL = "手动"  # match 为此值的文件，重新对齐时保留位置
NEGLIGIBLE_DRIFT = 0.001  # 秒；文件全长累计漂移小于此值就不重采样


@dataclass
class Clip:
    file: Path
    position: float | None = None  # 视频：第一帧画面的时间线位置；录音：文件开头的位置
    drift: float = 0.0
    match: str = ""
    inverted: bool = False  # 声音极性与相机相反；混音和用原声补空时会统一
    mixed_phase: bool = False  # 与相机只有部分频段反相，混音会变薄
    auto_mic: bool = False  # 机位由程序判断，用户改过后为 False

    @cached_property
    def media(self):
        return ffmpeg.probe(self.file)

    @cached_property
    def frames(self):
        """画面的起止（文件内时间）。"""
        return ffmpeg.video_span(self.media)

    @property
    def zero(self):
        return self.position - (self.frames[0] if self.media.video else 0.0)

    def to_file(self, time):
        return (time - self.zero) * (1 - self.drift)

    def to_timeline(self, time):
        return self.zero + time / (1 - self.drift)


def rotation(stream):
    return next((int(d["rotation"]) for d in stream.get("side_data_list", ()) if "rotation" in d), 0) % 360


def look(clip):
    """画面规格：编码、尺寸、方向、像素格式、像素比例。不同就必须重新编码才能接在一起。"""
    s = clip.media.video
    sar = s.get("sample_aspect_ratio", "1:1")
    return (s["codec_name"], s["width"], s["height"], rotation(s), s.get("pix_fmt"),
            "1:1" if sar in ("0:1", "N/A") else sar)


def _shown_size(key):
    """look() 的结果 → 观看时的尺寸。"""
    _, width, height, turned, *_ = key
    return f"{height}x{width}" if turned in (90, 270) else f"{width}x{height}"


def stream_format(clip):
    """画面规格相同时，还有这些不同：重新封装就能接上，不用重新编码。"""
    s = clip.media.video
    # H.264 拼接时会自动带上各自的解码参数，H.265 不会
    return look(clip), s["time_base"], s.get("extradata_hash") if s["codec_name"] == "hevc" else None


@dataclass
class Level:
    gain: float = 0.0
    left: float = 0.0
    right: float = 0.0
    declip: bool = False
    auto: list = field(default_factory=list)  # 由程序计算的项："gain"、"balance"


@dataclass
class Picture:
    """没有视频时的画面：从 start 起显示，直到下一张。"""

    start: float = 0.0
    image: str = "black"


@dataclass
class Export:
    """界面导出页的设置，下次打开时恢复；命令行导出以参数为准，不读这里。"""

    audio: str = ""  # 空表示没有特意选过，用默认的
    attach: list = field(default_factory=list)
    mix: dict = field(default_factory=lambda: {"mic1": 0.0, "mic2": 0.0})
    fill: bool = False
    start: str = ""
    end: str = ""
    format: str = ""  # 空表示没有特意选过；wav 表示只要声音


@dataclass
class Project:
    path: Path
    video: list
    mic1: list
    mic2: list
    levels: dict = field(default_factory=dict)
    gaps: dict = field(default_factory=lambda: {"default": "black"})
    export: Export = field(default_factory=Export)
    pictures: list = field(default_factory=lambda: [Picture()])
    size: str = "auto"  # 成片尺寸，见 sizes

    def __post_init__(self):
        for track in TRACKS:
            self.levels.setdefault(track, Level())

    def clips(self, track):
        """某条音轨的文件，按时间线排序。"""
        clips = self.video if track == "original" else getattr(self, track)
        return sorted((c for c in clips if c.media.audio), key=lambda c: c.position)

    @property
    def tracks(self):
        return [t for t in TRACKS if self.clips(t)]

    @property
    def segments(self):
        return sorted(self.video, key=lambda c: c.position)

    @property
    def end(self):
        if not self.video:
            return max(c.to_timeline(c.media.duration) for c in self.mic1 + self.mic2)
        last = self.segments[-1]
        return last.to_timeline(last.frames[1])

    def gap_list(self):
        """画面空档：[(开始, 结束)]。没有视频时不算空档。"""
        out = []
        for a, b in zip(self.segments, self.segments[1:]):
            start = a.to_timeline(a.frames[1])
            if b.position - start >= GAP:
                out.append((start, b.position))
        return out

    def gap_picture(self, number):
        """第 number 个空档（从 1 开始）的图片路径；黑场为 None。"""
        value = self.gaps.get(str(number), self.gaps["default"])
        return None if value == "black" else self.path.parent / value

    def visuals(self):
        """可以换图片的部分：[(开始, 结束, 图片路径或 None)]，None 为黑场。"""
        if self.video:
            return [(a, b, self.gap_picture(i)) for i, (a, b) in enumerate(self.gap_list(), 1)]
        self.pictures.sort(key=lambda p: p.start)
        self.pictures[0].start = 0.0
        ends = [*(p.start for p in self.pictures[1:]), self.end]
        return [(p.start, min(b, self.end), None if p.image == "black" else self.path.parent / p.image)
                for p, b in zip(self.pictures, ends) if p.start < self.end]

    def change_picture(self, at, image):
        """没有视频时，从 at 秒起换成 image（None 为黑场）；同一时间原有的画面被替换。"""
        self.pictures = [p for p in self.pictures if abs(p.start - at) >= 0.05]
        self.pictures.append(Picture(at, self.relative(image) if image else "black"))
        self.visuals()  # 顺便按时间排好

    def check(self):
        """确认工程可以用来渲染，并把时间线 0 秒对到第一段画面。"""
        missing = [c.file.name for c in self.video + self.mic1 + self.mic2 if c.position is None]
        if missing:
            raise BootlegError(f"这些文件还没有位置：{'、'.join(missing)}。"
                               f"请在 {self.path.name} 里填写 position（秒）")
        shift = (self.segments[0].position if self.video
                 else min(c.position for c in self.mic1 + self.mic2))
        if shift:
            for clip in self.video + self.mic1 + self.mic2:
                clip.position -= shift
        for a, b in zip(self.segments, self.segments[1:]):
            overlap = a.to_timeline(a.frames[1]) - b.position
            if overlap > OVERLAP:
                raise BootlegError(f"{a.file.name} 与 {b.file.name} 的画面重叠了 {overlap:.3f} 秒，请检查 position")
        if self.video and self.converted and self.reference.media.video["codec_name"] not in CONVERTIBLE:
            raise BootlegError("各段视频规格不同，又都不是能转换的编码（H.264、H.265、ProRes、MJPEG）")

    @property
    def formats(self):
        """素材里的画面规格：[(名称, 代表片段, 总时长)]，总时长最长的在前。"""
        def total(clips):
            return sum(c.frames[1] - c.frames[0] for c in clips)

        groups = {}
        for clip in ([c for c in self.segments if c.media.video["codec_name"] in CONVERTIBLE]
                     or self.segments):
            groups.setdefault(look(clip), []).append(clip)
        sizes = [_shown_size(key) for key in groups]
        out = []
        for (codec, *_, pixels, _), clips, size in zip(groups, groups.values(), sizes):
            name = size if sizes.count(size) == 1 else f"{size} {codec} {pixels}"
            same = lambda c: total(x for x in clips if stream_format(x) == stream_format(c))
            out.append((name, max(clips, key=same), total(clips)))
        return sorted(out, key=lambda f: -f[2])

    @property
    def sizes(self):
        """成片可选的尺寸，第一个是默认的。"""
        return [name for name, *_ in self.formats] if self.video else list(PICTURE_SIZES)

    @property
    def chosen_size(self):
        """素材变了、选过的尺寸不再存在时，回到默认。"""
        return self.size if self.size in self.sizes else self.sizes[0]

    @property
    def reference(self):
        """成片的画面规格以它为准：选定的规格，默认是总时长最长的。"""
        return next(clip for name, clip, _ in self.formats if name == self.chosen_size)

    @property
    def converted(self):
        """画面规格与 reference 不同、导出时必须重新编码的片段。"""
        reference = look(self.reference)
        return [c for c in self.segments if look(c) != reference]

    # ---- 读写 ----

    def relative(self, path):
        """工程文件夹里的素材存相对路径，整个文件夹可以一起搬走。"""
        base, path = self.path.parent.resolve(), Path(path).resolve()
        return str(path.relative_to(base)) if path.is_relative_to(base) else str(path)

    def save(self):
        lines = [
            "# bootleg 工程文件，可以手动修改；用 bootleg 命令调整后会重写，自己加的注释不会保留",
            "# position：在时间线上的位置（秒）。视频指第一帧画面，录音指文件开头",
        ]
        if self.size != "auto":
            lines += ["", f"size = {_toml(self.size)}  # 成片尺寸；删掉这行恢复默认"]
        for name in ("video", "mic1", "mic2"):
            for clip in getattr(self, name):
                lines += ["", f"[[{name}]]", f"file = {_toml(self.relative(clip.file))}"]
                if clip.position is None:
                    lines.append("# position = 0.0  # 自动对齐失败，请手动填写并去掉开头的 #")
                else:
                    lines.append(f"position = {clip.position:.6f}")
                if clip.drift:
                    lines.append(f"drift_ppm = {clip.drift * 1e6:.4f}")
                if clip.match:
                    lines.append(f"match = {_toml(clip.match)}")
                if clip.inverted:
                    lines.append("inverted = true  # 声音极性与相机相反")
                if clip.mixed_phase:
                    lines.append("mixed_phase = true  # 与相机只有部分频段反相，不适合混音")
                if clip.auto_mic:
                    lines.append("auto_mic = true")
        for track, level in self.levels.items():
            if level != Level():
                lines += ["", f"[levels.{track}]"]
                lines += [f"{k} = {_toml(v)}" for k, v in vars(level).items()]
        lines += ["", "# 画面空档：black 为黑场，也可以写图片路径；用编号单独指定某个空档", "[gaps]"]
        lines += [f"{k} = {_toml(v)}" for k, v in self.gaps.items()]
        if self.pictures != [Picture()]:
            lines += ["", "# 没有视频时的画面：从 start（秒）起显示，直到下一张"]
            for picture in self.pictures:
                lines += ["[[picture]]", f"start = {_toml(float(picture.start))}", f"image = {_toml(picture.image)}"]
        if self.export != Export():
            lines += ["", "# 界面导出页的设置", "[export]"]
            lines += [f"{k} = {_toml(v)}" for k, v in vars(self.export).items()]
        temp = self.path.with_name(self.path.name + ".tmp")
        temp.write_text("\n".join(lines) + "\n", encoding="utf-8")
        os.replace(temp, self.path)


def _toml(value):
    if isinstance(value, dict):
        return "{ " + ", ".join(f"{k} = {_toml(v)}" for k, v in value.items()) + " }"
    if isinstance(value, float):
        return repr(round(value, 6))
    return json.dumps(value, ensure_ascii=False)  # 字符串、布尔、字符串列表的写法与 TOML 相同


def load(path):
    path = Path(path)
    if not path.is_file():
        raise BootlegError(f"工程文件不存在：{path}")
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        clips = {
            name: [Clip(path.parent / c["file"],
                        None if c.get("position") is None else float(c["position"]),
                        float(c.get("drift_ppm", 0)) / 1e6, c.get("match", ""),
                        c.get("inverted", False), c.get("mixed_phase", False), c.get("auto_mic", False))
                   for c in data.get(name, [])]
            for name in ("video", "mic1", "mic2")
        }
        levels = {t: Level(**v) for t, v in data.get("levels", {}).items()}
        gaps = {"default": "black", **data.get("gaps", {})}
        export = Export(**data.get("export", {}))
        export.mix = {t: float(v) for t, v in export.mix.items()}
        if (export.audio not in ("", *TRACKS, "mix") or export.format not in ("", "mkv", "mp4", "mov", "wav")
                or (set(export.attach) | set(export.mix)) - set(TRACKS)
                or not isinstance(export.start, str) or not isinstance(export.end, str)):
            raise ValueError("[export] 的内容无效")
        pictures = [Picture(float(x["start"]), str(x.get("image", "black")))
                    for x in data.get("picture", [])] or [Picture()]
    except (tomllib.TOMLDecodeError, AttributeError, KeyError, TypeError, ValueError) as e:
        raise BootlegError(f"无法读取工程文件 {path}：{e}") from e
    if not any(clips.values()) or set(levels) - set(TRACKS):
        raise BootlegError(f"工程文件 {path} 没有素材，或 levels 中有未知音轨")
    return Project(path, **clips, levels=levels, gaps=gaps, export=export, pictures=pictures,
                   size=str(data.get("size", "auto")))


# ---- 对齐 ----


def create(path, video, mic1, mic2=(), overwrite=False, log=print):
    path = Path(path)
    if path.exists() and not overwrite:
        raise BootlegError(f"工程文件已存在：{path}（加 -y 覆盖）")
    if not path.parent.is_dir():
        raise BootlegError(f"目录不存在：{path.parent}")
    project = Project(path, *([Clip(Path(f)) for f in files] for files in (video, mic1, mic2)))
    for clip in project.video:
        if not clip.media.video:
            raise BootlegError(f"{clip.file} 中没有视频轨")
    for clip in project.mic1 + project.mic2:
        if not clip.media.audio:
            raise BootlegError(f"{clip.file} 中没有音轨")
    files = [c.file.resolve() for c in project.video + project.mic1 + project.mic2]
    if len(set(files)) < len(files):
        raise BootlegError("同一个文件被指定了多次")
    locate(project, log)
    project.save()
    return project


def locate(project, log=print, on_progress=lambda fraction: None):
    """两两比对，再把所有结果放进一个最小二乘问题，一次解出全部位置和漂移。

    每个文件的时间线时间是 T = u * e + v（视频的 u 固定为 1）。两个文件里相匹配的
    时刻对应同一个 T，于是每个匹配窗口给出一个关于 u、v 的线性方程。
    没有视频时各录音互相比对；声音无从比对的，依次用录音机时间戳、文件名顺序定位。
    """
    videos, mics = project.video, project.mic1 + project.mic2
    clips = videos + mics
    for c in clips:
        if c.match in (STAMPED, NAMED, ALONE):  # 上次的退路，这次重新来过
            c.position, c.match = None, ""
    total = max(1, len(videos) * len(mics) or len(mics) * (len(mics) - 1) // 2)
    log("分析    正在解码音频…")
    samples = []
    for k, c in enumerate(clips):
        on_progress(0.3 * k / len(clips))
        samples.append(ffmpeg.decode_mono(c.media, align.RATE) if c.media.audio else None)
    edges = []  # (i, j, [(文件 i 的时间, 文件 j 的时间)])
    signs = []  # (i, j, 极性相同为正、相反为负、说不清为 0，大小是一致的窗口数)
    best = {}
    done = 0

    def compare(i, j):
        nonlocal done
        done += 1
        if samples[i] is None or samples[j] is None:
            return
        try:
            result = align.align(samples[i], samples[j], lambda fraction: on_progress(
                0.3 + 0.7 * min(1.0, (done - 1 + fraction) / total)))
        except align.AlignError:
            return
        if result.confidence == "低":
            return
        log(f"匹配    {clips[i].file.name} ↔ {clips[j].file.name}："
            f"{result.agreeing}/{result.windows} 个窗口一致")
        signs.append((i, j, result.polarity * result.agreeing))
        edges.append((i, j, [(t, t - offset) for t, offset in result.points]))
        for k in (i, j):
            best[k] = max(best.get(k, (0, "")), (
                result.agreeing, f"{result.confidence} {result.agreeing}/{result.windows}"))

    n = len(videos)
    for i in range(n):
        for j in range(n, len(clips)):
            compare(i, j)
    # 整段落在画面空档里的录音，靠别的录音定位；没有视频时全靠互相比对
    for i in range(n, len(clips)):
        for j in range(i + 1, len(clips)):
            if not videos or (i in best) != (j in best):
                compare(i, j)

    placed = _largest_group(len(clips), n, edges)
    edges = [e for e in edges if e[0] in placed]
    if edges:
        u, v = _solve(clips, n, edges)
        links = _seamless(clips, n, placed, u, v)
        if links:
            u, v = _solve(clips, n, edges, links)
            for i, j in links:
                log(f"衔接    {clips[i].file.name} → {clips[j].file.name}：连续录音，无缝衔接")
        frame = [v[i] + clips[i].frames[0] for i in range(n) if i in placed] or [v[i] for i in placed]
        polarity = _polarity(n, signs)
        shift = 0.0  # 时间线 0 秒移动了多少，手动定位的文件要跟着移
        for i in placed:
            clip = clips[i]
            if clip.match == MANUAL:
                continue
            position = float(v[i] + (clip.frames[0] if i < n else 0) - min(frame))
            if clip.position is not None:
                shift = position - clip.position
            clip.position = position
            clip.drift = float(1 - 1 / u[i])
            clip.match = best[i][1]
            clip.inverted = polarity.get(i, 1) < 0
            if clip.inverted:
                log(f"极性    {clip.file.name} 与{'相机' if videos else '其他录音'}相反，混音和用原声补空时会自动统一")
            clip.mixed_phase = not clip.inverted and any(k < n and j == i and s == 0 for k, j, s in signs)
            if clip.mixed_phase:
                log(f"注意    {clip.file.name} 与相机只有部分频段反相，翻转极性也无法统一；"
                    "与原声混音时有的频段会变薄，建议单独使用")
        for clip in clips:
            if clip.match == MANUAL:
                clip.position += shift
        error = max(abs(u[i] * a + v[i] - u[j] * b - v[j]) for i, j, ps in edges for a, b in ps)
        if error > 0.02:
            log(f"注意    各文件的对齐结果互相矛盾，最大相差 {error * 1000:.0f} ms，请用预览仔细核对")
    if len(videos) == 1 and videos[0].position is None:
        videos[0].position = 0.0
    _by_recorder_clock(mics, anchor=not videos)
    if mics and not videos and all(c.position is None for c in mics):
        cursor = 0.0
        for clip in sorted(mics, key=lambda c: _natural(c.file.name)):
            clip.position, clip.match = cursor, NAMED if len(mics) > 1 else ALONE
            cursor += clip.media.duration
    for clip in clips:
        if clip.position is None:
            log(f"注意    {clip.file.name} 对不上，请在工程文件里手动填写 position")


def _by_recorder_clock(mics, anchor):
    """对不上的录音，按录音机写入的时间（BWF time_reference）相对同一台机器的其他文件定位。

    anchor 为真时，即使没有任何文件已经定位，也以时间最早的一个为起点。
    """
    def clock(clip):
        stream, tags = clip.media.audio[0], clip.media.tags
        samples = int(tags.get("time_reference") or 0)
        machine = tags.get("encoded_by"), stream["codec_name"], stream["sample_rate"]
        return (machine, samples / int(stream["sample_rate"])) if samples else None

    clocks = {id(c): clock(c) for c in mics}
    known = [c for c in mics if clocks[id(c)]]
    if anchor and known and all(c.position is None for c in mics):
        first = min(known, key=lambda c: clocks[id(c)][1])
        first.position, first.match = 0.0, STAMPED
    for clip in known:
        machine, time = clocks[id(clip)]
        near = [c for c in known if c.position is not None and clocks[id(c)][0] == machine]
        if clip.position is None and near:
            other = min(near, key=lambda c: abs(clocks[id(c)][1] - time))
            # 时间从午夜算起。有日期就连日期一起算，没有则取 12 小时以内的差，跨过午夜也正确
            passed = time - clocks[id(other)][1]
            try:
                passed += 86400 * (_date(clip) - _date(other)).days
            except (KeyError, ValueError):
                passed = (passed + 43200) % 86400 - 43200
            if abs(passed) > 43200:  # 不是同一场
                continue
            clip.position = other.position + passed / (1 - other.drift)
            clip.drift, clip.match = other.drift, STAMPED


def _date(clip):
    return date.fromisoformat(clip.media.tags["date"][:10])


def _natural(name):
    """文件名里的数字按大小排，2 在 10 前面。"""
    return [int(x) if x.isdigit() else x.lower() for x in re.split(r"(\d+)", name)]


def assign_mics(project, log=print):
    """判断 auto_mic 的录音属于哪个机位；手动指定过的不动。需要先对齐。

    时间重叠的一定是不同机位；互不重叠的按格式和文件名归到最相近的机位。
    """
    clips = project.mic1 + project.mic2
    order = {id(c): i for i, c in enumerate(clips)}
    mic = {id(c): m for m, track in enumerate((project.mic1, project.mic2))
           for c in track if not c.auto_mic}

    def overlap(a, b):
        if a.position is None or b.position is None:
            return False
        return (min(a.to_timeline(a.media.duration), b.to_timeline(b.media.duration))
                - max(a.position, b.position)) > MIC_OVERLAP

    def fit(clip, m):
        known = [_likeness(clip, c) for c in clips if mic.get(id(c)) == m]
        return sum(known) / len(known) if known else 0.49

    # 重叠关系连成的每一组里，机位交替，只有“谁是机位1”需要判断
    groups, seen = [], set()
    for first in clips:
        if id(first) in seen:
            continue
        seen.add(id(first))
        group, side = [first], {id(first): 0}
        for a in group:
            for b in clips:
                if id(b) not in seen and overlap(a, b):
                    seen.add(id(b))
                    side[id(b)] = 1 - side[id(a)]
                    group.append(b)
        groups.append((group, side))
    # 先放有把握的：手动指定过的，然后是同时有两个机位的
    groups.sort(key=lambda g: (not any(id(c) in mic for c in g[0]), len(set(g[1].values())) == 1))
    for group, side in groups:
        fixed = [c for c in group if id(c) in mic]
        if fixed:
            flip = side[id(fixed[0])] != mic[id(fixed[0])]
        else:
            scores = [sum(fit(c, side[id(c)] ^ swap) for c in group) for swap in (0, 1)]
            flip = scores[1] > scores[0]
        for c in group:
            mic.setdefault(id(c), side[id(c)] ^ int(flip))
    project.mic1 = [c for c in clips if mic[id(c)] == 0]
    project.mic2 = [c for c in clips if mic[id(c)] == 1]
    for track in (project.mic1, project.mic2):
        clash = [f"{a.file.name} 与 {b.file.name}" for a in track for b in track
                 if order[id(a)] < order[id(b)] and overlap(a, b)]
        if clash:
            log(f"注意    同一机位的录音时间重叠：{'、'.join(clash)}。"
                "最多支持两个机位，请移除多余的录音或改归属")


def _likeness(a, b):
    """两个录音有多像同一台设备录的，0~1；格式相同就至少 0.5。"""
    def kind(clip):
        s = clip.media.audio[0]
        return s["codec_name"], s["sample_rate"], s["channels"], s.get("sample_fmt")

    x, y = (re.sub(r"\d+", "0", c.file.stem.lower()) for c in (a, b))
    return (kind(a) == kind(b)) * 0.5 + difflib.SequenceMatcher(None, x, y).ratio() * 0.5


def _largest_group(count, videos, edges):
    """匹配关系连成的各组中，视频最多的一组。"""
    group = list(range(count))
    for i, j, _ in edges:
        old, new = group[j], group[i]
        group = [new if g == old else g for g in group]
    members = [{i for i in range(count) if group[i] == g} for g in set(group)]
    best = max(members, key=lambda m: (sum(i < videos for i in m), len(m)))
    return best if len(best) > 1 else set()


def _polarity(videos, signs):
    """各文件相对相机的极性：{编号: 1 或 -1}。与多段视频匹配时按窗口数投票。"""
    out = dict.fromkeys(range(videos), 1)
    if not videos and signs:
        out[signs[0][0]] = 1
    for j in {j for i, j, _ in signs if i < videos}:
        out[j] = -1 if sum(s for i, k, s in signs if k == j and i < videos) < 0 else 1
    for i, j, s in signs:  # 靠别的录音定位的，跟着那个录音推算
        s = -1 if s < 0 else 1
        if i in out:
            out.setdefault(j, out[i] * s)
        elif j in out:
            out[i] = out[j] * s
    return out


def _seamless(clips, videos, placed, u, v):
    """录音机自动分段的文件：[(前一个, 后一个)]，按时间排列。"""
    order = sorted((i for i in placed if i >= videos), key=lambda i: v[i])
    kind = lambda i: [clips[i].media.audio[0].get(k) for k in ("codec_name", "sample_rate", "channels")]
    return [(i, j) for i in order for j in order
            if i != j and kind(i) == kind(j) and MANUAL not in (clips[i].match, clips[j].match)
            and abs(u[i] * clips[i].media.duration + v[i] - v[j]) < SEAMLESS]


def _solve(clips, videos, edges, links=()):
    """links 里的文件视为同一段录音：漂移相同，首尾精确相接。"""
    count = len(clips)
    length = [c.media.duration for c in clips]  # 所在整段连续录音的总长
    for i, j in links:
        length[j] += length[i]
    for i, j in reversed(links):
        length[i] = length[j]
    # 没有视频时，以最长的录音为时钟基准
    fixed = set(range(videos)) or {max(edges[0][:2], key=lambda i: clips[i].media.duration)}
    while True:
        rows, values = [], []

        def add(entries, value):
            row = np.zeros(2 * count)
            for column, x in entries:
                row[column] += x
            rows.append(row)
            values.append(value)

        for i in range(count):
            # 视频的 u 固定为 1；录音的 u 只给很弱的约束，避免很短的文件拟合出离谱的漂移
            weight = 1e6 if i in fixed else 2.0
            add([(i, weight)], weight)
        add([(count + edges[0][0], 1.0)], 0.0)
        for i, j, points in edges:
            for a, b in points:
                add([(i, a), (count + i, 1), (j, -b), (count + j, -1)], 0.0)
        for i, j in links:
            add([(i, 1e6), (j, -1e6)], 0.0)
            add([(i, 1e6 * clips[i].media.duration), (count + i, 1e6), (count + j, -1e6)], 0.0)
        solution = np.linalg.lstsq(np.array(rows), np.array(values), rcond=None)[0]
        u, v = solution[:count], solution[count:]
        steady = {i for i in range(videos, count)
                  if abs(u[i] - 1) * length[i] < NEGLIGIBLE_DRIFT} - fixed
        if not steady:
            u[list(fixed)] = 1.0
            for i, j in links:
                u[j], v[j] = u[i], u[i] * clips[i].media.duration + v[i]
            return u, v
        fixed |= steady  # 漂移可以忽略的文件按无漂移重新求解，导出时就不必重采样
