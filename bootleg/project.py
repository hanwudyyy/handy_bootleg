"""多段素材工程：数据结构、show.toml 的读写、全部文件的统一对齐。

时间线以第一段画面为 0 秒，走视频的时钟；没有视频时以最早的录音为准。文件内时间 e（从文件开头算）与时间线时间 T 的关系：
    e = (T - zero) * (1 - drift)
"""

import copy
import difflib
import itertools
import json
import math
import os
import re
import tomllib
from dataclasses import dataclass, field
from datetime import date
from functools import cached_property
from pathlib import Path

import numpy as np

from . import align, cache, ffmpeg, temp
from .compress import Sound, Video
from .ffmpeg import BootlegError, rotation
from .levels import measuring

VIDEOS = ("video", "video2", "video3", "video4")  # 各路视频在工程里的名字
MICS = ("mic1", "mic2", "mic3", "mic4")
ORIGINALS = ("original", "original2", "original3", "original4")  # 各路视频自己的声音
TRACKS = ("original", *MICS, *ORIGINALS[1:])
TRACK_NAMES = {"original": "原声", **{m: f"机位{i}" for i, m in enumerate(MICS, 1)},
               **{o: f"原声{i}" for i, o in enumerate(ORIGINALS[1:], 2)}}
GAP = 0.5  # 秒；短于此的画面空档直接停在上一帧，不插入画面
OVERLAP = 0.05  # 秒；同一路的画面重叠超过此值视为位置有误
EARLY = 5.0  # 秒；为了从关键帧接入，前一段最多提前这么久结束，再远就等下一个关键帧
PARALLEL = 1.0  # 秒；两个文件重叠超过此值，说明来自不同机位
SEAMLESS = 0.02  # 秒；两个录音首尾相距小于此值，说明是录音机自动分段，按无缝衔接处理
IMAGES = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff", ".heic", ".heif",
          ".avif", ".gif", ".jfif"}
CONVERTIBLE = ("h264", "hevc", "prores", "mjpeg")  # 能编码成与原片相同规格的编码
PICTURE_SIZES = ("1920x1080", "3840x2160", "photo")  # 没有视频时可选的尺寸，photo 为照片原尺寸
STAMPED = "时间戳"  # 按录音机写入的时间定位
NAMED = "按文件名"  # 没有任何依据，按文件名顺序首尾相接
ALONE = "单独"  # 只有这一个录音，就是时间线本身
MANUAL = "手动"  # match 为此值的文件，重新对齐时保留位置
PRESETS = {  # 导出页的预设和说明
    "原样存档": "画面不重编码，声音无损",
    "上传分享": "mp4，H.264 + AAC，网站和手机都能放",
    "只要声音": "wav，24 bit 无损",
}
NEGLIGIBLE_DRIFT = 0.001  # 秒；文件全长累计漂移小于此值就不重采样


@dataclass
class Clip:
    file: Path
    position: float | None = None  # 视频：第一帧画面的时间线位置；录音：文件开头的位置
    drift: float = 0.0
    match: str = ""
    inverted: bool = False  # 声音极性与相机相反；混音和用原声补空时会统一
    mixed_phase: bool = False  # 与相机只有部分频段反相，混音会变薄
    auto_mic: bool = False  # 属于第几路视频、第几个机位由程序判断，用户改过后为 False

    @cached_property
    def media(self):
        return ffmpeg.probe(self.file)

    @cached_property
    def frames(self):
        """画面的起止（文件内时间）。"""
        return ffmpeg.video_span(self.media)

    @cached_property
    def _keyframes(self):
        return {}

    def keyframes(self, time):
        """时间线上 time 前后最近的关键帧，见 ffmpeg.keyframes_around。界面反复用到，记住结果。"""
        key = round(self.to_file(time), 4)
        if key not in self._keyframes:
            self._keyframes[key] = ffmpeg.keyframes_around(self.media, key)
        return tuple(None if t is None else self.to_timeline(t) for t in self._keyframes[key])

    @property
    def end(self):
        """画面结束的时间线位置。"""
        return self.to_timeline(self.frames[1])

    @property
    def zero(self):
        return self.position - (self.frames[0] if self.media.video else 0.0)

    def to_file(self, time):
        return (time - self.zero) * (1 - self.drift)

    def to_timeline(self, time):
        return self.zero + time / (1 - self.drift)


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


def parse_time(text):
    """接受 秒、MM:SS、HH:MM:SS，均可带小数。"""
    try:
        parts = [float(p) for p in text.split(":")]
    except ValueError:
        parts = []
    if not 1 <= len(parts) <= 3 or not all(math.isfinite(p) and p >= 0 for p in parts):
        raise BootlegError(f"无效时间 {text!r}，格式如 90、01:30 或 00:01:30.5")
    seconds = 0.0
    for p in parts:
        seconds = seconds * 60 + p
    return seconds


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
class Cut:
    """从 start 起用第 video 路视频，直到下一个切换点。"""

    start: float
    video: int


@dataclass
class Scene:
    """成片里连续的一段画面：第 video 路的 clip，占时间线 [start, end)。"""

    start: float
    end: float
    video: int
    clip: Clip

    @property
    def whole(self):
        """整个文件都用上，没有从中间切开。"""
        return self.start == self.clip.position and self.end == self.clip.end


@dataclass
class Export:
    """导出设置，由界面的导出页保存；命令行导出时没写的参数用这里的。"""

    audio: str = ""  # 空表示没有特意选过，用默认的
    attach: list = field(default_factory=list)
    mix: dict = field(default_factory=lambda: dict.fromkeys(MICS, 0.0))
    fill: bool = False
    start: str = ""
    end: str = ""
    format: str = ""  # 空表示没有特意选过；wav 表示只要声音
    fast: bool = True  # 画面需要编码时速度优先
    video: dict = field(default_factory=dict)  # 降编码，compress.Video 的各项；空表示原样复制
    sound: dict = field(default_factory=dict)  # 降编码，compress.Sound 的各项；空表示无损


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
    mic3: list = field(default_factory=list)
    mic4: list = field(default_factory=list)
    video2: list = field(default_factory=list)
    video3: list = field(default_factory=list)
    video4: list = field(default_factory=list)
    cuts: list = field(default_factory=list)

    def __post_init__(self):
        for track in TRACKS:
            self.levels.setdefault(track, Level())

    def clips(self, track):
        """某条音轨的文件，按时间线排序。"""
        clips = getattr(self, VIDEOS[ORIGINALS.index(track)] if track in ORIGINALS else track)
        return sorted((c for c in clips if c.media.audio), key=lambda c: c.position)

    @property
    def tracks(self):
        return [t for t in TRACKS if self.clips(t)]

    @property
    def videos(self):
        """各路视频的全部文件。"""
        return [c for name in VIDEOS for c in getattr(self, name)]

    @property
    def mics(self):
        return [c for name in MICS for c in getattr(self, name)]

    @property
    def files(self):
        return self.videos + self.mics

    @property
    def lanes(self):
        """有文件的各路视频：{第几路: [按时间排列的文件]}；还没有位置的排在最后。"""
        return {i: sorted(clips, key=lambda c: math.inf if c.position is None else c.position)
                for i, name in enumerate(VIDEOS, 1) if (clips := getattr(self, name))}

    @property
    def segments(self):
        return sorted(self.videos, key=lambda c: c.position)

    @property
    def end(self):
        if not self.videos:
            return max(c.to_timeline(c.media.duration) for c in self.mics)
        return max(c.end for c in self.videos)

    def cut_at(self, time):
        """time 处生效的切换点；没有则为 None，用视频1。"""
        return max((c for c in self.cuts if c.start <= time + 1e-6), key=lambda c: c.start, default=None)

    def scenes(self):
        """成片的画面：[Scene]，按时间排列。

        每一刻用切换点指定的那一路；它没有画面时，按 1 到 4 的顺序用有画面的。
        从文件中间接入时只能从关键帧开始，前一段就用到那个关键帧为止。
        """
        lanes = self.lanes
        if len(lanes) < 2:
            return [Scene(c.position, c.end, lane, c) for lane, clips in lanes.items() for c in clips]
        until = {}  # 每个文件可以用到什么时候；同一路里很短的间隙停在上一帧，不切走
        for clips in lanes.values():
            for a, b in itertools.zip_longest(clips, clips[1:]):
                until[id(a)] = b.position if b and b.position - a.end < GAP else a.end
        times = sorted({t for c in self.videos for t in (c.position, until[id(c)])}
                       | {c.start for c in self.cuts})
        wanted = []
        for a, b in zip(times, times[1:]):
            cut = self.cut_at(a)
            first = cut.video if cut else 1
            for lane in sorted(lanes, key=lambda n: (n != first, n)):
                clip = next((c for c in lanes[lane] if c.position <= a < until[id(c)]), None)
                if clip:
                    if wanted and wanted[-1].clip is clip and wanted[-1].end == a:
                        wanted[-1].end = b
                    else:
                        wanted.append(Scene(a, b, lane, clip))
                    break
        out = []
        standard = look(self.reference)
        for scene in wanted:
            last = out[-1] if out and out[-1].end >= scene.start - 1e-6 else None
            if last and last.clip is scene.clip:  # 中间那段太短，没能切走
                last.end = scene.end
                continue
            if scene.start > scene.clip.position and look(scene.clip) == standard:
                # 前一段最多能往后延长到 spare，往前不能退过它的开头
                spare, floor = ((until[id(last.clip)], max(last.start, scene.start - EARLY)) if last
                                else (scene.start, scene.start - 0.001))
                choices = [t for t in scene.clip.keyframes(scene.start) if t is not None and floor < t < scene.end]
                if not choices:
                    if last:
                        last.end = min(spare, scene.end)
                    continue
                near = min([t for t in choices if t <= spare + 1e-6] or choices, key=lambda t: abs(t - scene.start))
                scene.start = scene.clip.position if abs(near - scene.clip.position) < 0.001 else near
                if last:
                    last.end = min(spare, scene.start)
            out.append(scene)
        for scene in out:  # 很短的间隙不算在画面里
            scene.end = min(scene.end, scene.clip.end)
        return out

    def switch(self, time, video):
        """从 time 起改用第 video 路视频，返回实际的切换时间（挪到了关键帧上）。"""
        time = next((c.start for c in self.cuts if abs(c.start - time) <= 0.001), time)  # 显示只到毫秒
        if not any(c.position <= time < c.end for c in self.lanes.get(video, ())):
            raise BootlegError(f"视频{video} 在这里没有画面")
        before = self.scenes()
        if any(s.video == video and s.start <= time < s.end for s in before):
            raise BootlegError(f"这里用的已经是视频{video}")
        old = self.cuts
        self.cuts = [c for c in old if c.start != time] + [Cut(time, video)]
        after = self.scenes()
        scene = next((s for s in after if s.video == video and s.end > time), None)
        # 与切换点前面的画面连成了一段：不需要接入，从 time 起就是它
        joined = scene and any(s.clip is scene.clip and s.start == scene.start for s in before)
        if scene is None or after == before or joined and scene.start > time:
            self.cuts = old
            raise BootlegError(f"视频{video} 在这附近没有可以接入的关键帧")
        start = self.cuts[-1].start = time if joined else scene.start
        self._tidy_cuts()
        return start

    def unswitch(self, time):
        """取消 time 处生效的切换点，前一段延续下来。"""
        self.cuts.remove(self.cut_at(time))
        self._tidy_cuts()

    def _tidy_cuts(self):
        """按时间排好；与前一个切换点相同的已经多余。"""
        cuts = sorted(self.cuts, key=lambda c: c.start)
        self.cuts = [c for i, c in enumerate(cuts) if c.video != (cuts[i - 1].video if i else 1)]

    def gap_list(self):
        """画面空档：[(开始, 结束)]。没有视频时不算空档。"""
        scenes = self.scenes()
        return [(a.end, b.start) for a, b in zip(scenes, scenes[1:]) if b.start - a.end >= GAP]

    def gap_picture(self, number):
        """第 number 个空档（从 1 开始）的图片路径；黑场为 None。"""
        value = self.gaps.get(str(number), self.gaps["default"])
        return None if value == "black" else self.path.parent / value

    def visuals(self):
        """可以换图片的部分：[(开始, 结束, 图片路径或 None)]，None 为黑场。"""
        if self.videos:
            return [(a, b, self.gap_picture(i)) for i, (a, b) in enumerate(self.gap_list(), 1)]
        self.pictures.sort(key=lambda p: p.start)
        self.pictures[0].start = 0.0
        ends = [*(p.start for p in self.pictures[1:]), self.end]
        return [(p.start, min(b, self.end), None if p.image == "black" else self.path.parent / p.image)
                for p, b in zip(self.pictures, ends) if p.start < self.end]

    def set_gap(self, image, number=None):
        """第 number 个空档显示 image（None 为黑场）；不给 number 就是全部空档。"""
        value = self._image(image)
        if number is None:
            self.gaps = {"default": value}
        elif 1 <= number <= (count := len(self.gap_list())):
            self.gaps[str(number)] = value
        else:
            raise BootlegError(f"没有第 {number} 个空档（共 {count} 个）")

    def change_picture(self, at, image):
        """没有视频时，从 at 秒起换成 image（None 为黑场）；同一时间原有的画面被替换。"""
        if at >= self.end:
            raise BootlegError(f"超出总长 {self.end:.3f} 秒")
        new = Picture(at, self._image(image))
        self.pictures = [p for p in self.pictures if abs(p.start - at) >= 0.05] + [new]
        self.visuals()  # 顺便按时间排好

    def _image(self, path):
        if path is None:
            return "black"
        if not Path(path).is_file():
            raise BootlegError(f"找不到图片：{path}")
        if Path(path).suffix.lower() not in IMAGES:
            raise BootlegError(f"不是图片：{Path(path).name}")
        return self.relative(path)

    # ---- 增减和移动文件，改完要重新 check ----

    def add(self, path):
        """加入一个文件，先放在第一路，对齐后由 assign 判断归属。"""
        clip = Clip(Path(path), auto_mic=True)
        if clip.file.suffix.lower() in IMAGES:
            raise BootlegError(f"{clip.file.name} 是图片，请在时间线页（命令行用 gap、picture）设置")
        if any(clip.file.resolve() == c.file.resolve() for c in self.files):
            raise BootlegError(f"已经添加过：{clip.file.name}")
        if not clip.media.video and not clip.media.audio:
            raise BootlegError(f"没有音视频内容：{clip.file.name}")
        (self.video if clip.media.video else self.mic1).append(clip)
        return clip

    def remove(self, clip):
        for name in (*VIDEOS, *MICS):
            setattr(self, name, [c for c in getattr(self, name) if c is not clip])

    def move(self, clip, index):
        """手动指定属于第几路视频、第几个机位，从 0 开始；以后不再自动判断。"""
        self.remove(clip)
        getattr(self, (VIDEOS if clip.media.video else MICS)[index]).append(clip)
        clip.auto_mic = False

    def find(self, name):
        """按文件名（可以不写扩展名）或路径找工程里的文件。"""
        found = [c for c in self.files if name in (c.file.name, c.file.stem)
                 or c.file.resolve() == Path(name).resolve()]
        if len(found) != 1:
            raise BootlegError(f"有几个文件都叫 {name}，请写完整路径" if found else
                               f"工程里没有 {name}。现有：{'、'.join(c.file.name for c in self.files)}")
        return found[0]

    def place(self, clip, seconds):
        clip.position, clip.match = seconds, MANUAL

    # ---- 按保存的设置导出 ----

    @property
    def sound(self):
        """要导出的声音；没有特意选过，或选过的音轨已经移除，就用默认的。"""
        tracks, chosen = self.tracks, self.export.audio
        if chosen in tracks or (chosen == "mix" and len(tracks) > 1):
            return chosen
        return next((t for t in (*MICS, *ORIGINALS) if t in tracks), "original")

    @property
    def video_format(self):
        """没有特意选过时的视频格式。图片视频多半要拿去发布，用 mp4。"""
        return "mkv" if self.videos else "mp4"

    @property
    def format(self):
        """导出格式；wav 表示只要声音。"""
        return self.export.format or ("mkv" if self.videos else "wav")

    def presets(self):
        """{预设: 要改的导出设置}，只列出适用的。"""
        keep = self.export.format if self.export.format in ("mkv", "mp4", "mov") else self.video_format
        found = {"原样存档": dict(format=keep, video={}, sound={})} if self.videos else {}
        share = {"codec": "h264"}
        if not self.videos or all(self._light(c, Video(**share)) for c in self.videos):
            share = {}  # 画面是生成的，或者本来就不大，再压一遍没有好处
        found["上传分享"] = dict(format="mp4", video=share, sound={"codec": "aac"})
        found["只要声音"] = dict(format="wav", video=self.export.video, sound={})
        return found

    def _light(self, clip, video):
        """已经是 H.264，码率也不比降编码后的高。"""
        s = clip.media.video
        return (clip not in self.converted and s["codec_name"] == "h264" and s.get("pix_fmt") in ("yuv420p", "yuvj420p")
                and clip.file.stat().st_size * 8 / clip.media.duration <= video.mbps(s) * 1.1e6)

    @property
    def preset(self):
        """现在的设置是哪个预设；都不是就返回 None。"""
        full = lambda video, sound: (video and Video(**video), sound and Sound(**sound))
        return next((name for name, want in self.presets().items() if self.format == want["format"]
                     and full(self.export.video, self.export.sound) == full(want["video"], want["sound"])), None)

    def follow_output(self, output, aac=None):
        """按输出文件的扩展名改格式；aac 是换成 .m4a 时用的设置。"""
        ext = Path(output).suffix.lower()[1:]
        if ext == "m4a":
            self.export.sound = {**(aac or {}), "codec": "aac"} if self.export.sound.get("codec") != "aac" else self.export.sound
        elif ext == "wav" and self.export.sound.get("codec") == "aac":
            self.export.sound = {}
        self.export.format = "wav" if ext == "m4a" else ext

    @property
    def cut_only(self):
        """只有一段视频、没有录音也没调过电平：声音画面都能原样复制。"""
        return (len(self.videos) == 1 and not self.mics and all(self.levels[t] == Level() for t in ORIGINALS)
                and self.format != "wav" and not self.export.video and not self.export.sound)

    @property
    def extension(self):
        return "m4a" if self.format == "wav" and self.export.sound.get("codec") == "aac" else self.format

    @property
    def default_output(self):
        """放在工程旁边，用主视频第一段的文件名；没有视频时用文件名排第一的录音。"""
        first = next(iter(self.lanes.values()))[0] if self.videos else min(self.mics, key=lambda c: c.file.name)
        name = first.file.resolve().stem
        if self.path.stem.startswith(name):  # 同名的素材，工程叫“名字 2”，成片也要分开
            name = self.path.stem
        return self.path.resolve().with_name(f"{name}{'_cut' if self.cut_only else '_synced'}.{self.extension}")

    def export_options(self):
        """保存的设置 → render.export 的参数。"""
        saved, tracks, audio, mix = self.export, self.tracks, self.sound, None
        if audio == "mix":
            mix = {t: saved.mix[t] for t in tracks if t in saved.mix}
            if len(mix) < 2:
                raise BootlegError("混音至少需要两条音轨，请填写它们的 dB 数")
        picture = self.videos and self.format != "wav"
        return dict(
            audio=audio, mix=mix, fill=saved.fill, fast=saved.fast,
            attach=[] if self.format == "wav" else [t for t in tracks if t != audio and t in saved.attach],
            start=parse_time(saved.start) if saved.start else None,
            end=parse_time(saved.end) if saved.end else None,
            **{k: v for k, v in (("video", picture and saved.video), ("sound", saved.sound)) if v})

    def check(self):
        """确认工程可以用来渲染，并把时间线 0 秒对到第一段画面。"""
        missing = [c.file.name for c in self.files if c.position is None]
        if missing:
            raise BootlegError(f"这些文件还没有位置：{'、'.join(missing)}。"
                               "请先填写位置（命令行用 bootleg clip 工程 文件 --position 时间）")
        shift = min(c.position for c in self.videos or self.mics)
        if shift:
            for clip in self.files:
                clip.position -= shift
            for cut in self.cuts:
                cut.start -= shift
        for clips in self.lanes.values():
            for a, b in zip(clips, clips[1:]):
                overlap = a.end - b.position
                if overlap > OVERLAP:
                    raise BootlegError(f"{a.file.name} 与 {b.file.name} 的画面重叠了 {overlap:.3f} 秒，"
                                       "请检查 position；如果是两台相机同时拍的，请放到不同的视频轨")
        if self.videos and self.converted and self.reference.media.video["codec_name"] not in CONVERTIBLE:
            raise BootlegError("各段视频规格不同，又都不是能转换的编码（H.264、H.265、ProRes、MJPEG）")

    @property
    def formats(self):
        """素材里的画面规格：[(名称, 代表片段, 总时长)]，在主视频里总时长最长的在前。"""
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
        main = next(iter(self.lanes.values()))
        return sorted(out, key=lambda f: (-total(c for c in main if look(c) == look(f[1])), -f[2]))

    @property
    def sizes(self):
        """成片可选的尺寸，第一个是默认的。"""
        return [name for name, *_ in self.formats] if self.videos else list(PICTURE_SIZES)

    @property
    def chosen_size(self):
        """素材变了、选过的尺寸不再存在时，回到默认。"""
        return self.size if self.size in self.sizes else self.sizes[0]

    @property
    def reference(self):
        """成片的画面规格以它为准：选定的规格，默认是主视频里总时长最长的。"""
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

    def text(self):
        """工程文件的内容。"""
        lines = [
            "# bootleg 工程文件，可以手动修改；用 bootleg 命令调整后会重写，自己加的注释不会保留",
            "# position：在时间线上的位置（秒）。视频指第一帧画面，录音指文件开头",
        ]
        if self.size != "auto":
            lines += ["", f"size = {_toml(self.size)}  # 成片尺寸；删掉这行恢复默认"]
        for name in (*VIDEOS, *MICS):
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
        if self.cuts:
            lines += ["", "# 画面切换：从 start（秒）起用第几路视频，直到下一个切换点"]
            for cut in self.cuts:
                lines += ["[[cut]]", f"start = {cut.start:.6f}", f"video = {cut.video}"]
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
        return "\n".join(lines) + "\n"

    def save(self):
        new = self.path.with_name(self.path.name + ".tmp")
        new.write_text(self.text(), encoding="utf-8")
        os.replace(new, self.path)


def _toml(value):
    if isinstance(value, dict):
        return "{ " + ", ".join(f"{k} = {_toml(v)}" for k, v in value.items()) + " }"
    if isinstance(value, float):
        return repr(round(value, 6))
    return json.dumps(value, ensure_ascii=False)  # 字符串、布尔、字符串列表的写法与 TOML 相同


def load(path, text=None):
    """text 是工程文件的内容，不给就从文件读。"""
    path = Path(path)
    if text is None and not path.is_file():
        raise BootlegError(f"工程文件不存在：{path}")
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8") if text is None else text)
        clips = {
            name: [Clip(path.parent / c["file"],
                        None if c.get("position") is None else float(c["position"]),
                        float(c.get("drift_ppm", 0)) / 1e6, c.get("match", ""),
                        c.get("inverted", False), c.get("mixed_phase", False), c.get("auto_mic", False))
                   for c in data.get(name, [])]
            for name in (*VIDEOS, *MICS)
        }
        levels = {t: Level(**v) for t, v in data.get("levels", {}).items()}
        gaps = {"default": "black", **data.get("gaps", {})}
        export = Export(**data.get("export", {}))
        export.mix = {t: float(v) for t, v in export.mix.items()}
        if (export.audio not in ("", *TRACKS, "mix") or export.format not in ("", "mkv", "mp4", "mov", "wav")
                or (set(export.attach) | set(export.mix)) - set(TRACKS)
                or not isinstance(export.start, str) or not isinstance(export.end, str)
                or not isinstance(export.fast, bool)):
            raise ValueError("[export] 的内容无效")
        Video(**export.video), Sound(**export.sound)  # 检查内容
        pictures = [Picture(float(x["start"]), str(x.get("image", "black")))
                    for x in data.get("picture", [])] or [Picture()]
        cuts = sorted((Cut(float(x["start"]), x["video"]) for x in data.get("cut", [])), key=lambda c: c.start)
        if any(c.video not in range(1, len(VIDEOS) + 1) for c in cuts):
            raise ValueError("[[cut]] 的 video 只能是 1 到 4")
    except (tomllib.TOMLDecodeError, AttributeError, KeyError, TypeError, ValueError) as e:
        raise BootlegError(f"无法读取工程文件 {path}：{e}") from e
    if not any(clips.values()) or set(levels) - set(TRACKS):
        raise BootlegError(f"工程文件 {path} 没有素材，或 levels 中有未知音轨")
    return Project(path, **clips, levels=levels, gaps=gaps, export=export, pictures=pictures,
                   size=str(data.get("size", "auto")), cuts=cuts)


# ---- 对齐 ----


def create(path, video=(), mic1=(), mic2=(), overwrite=False, log=print, files=(), **more):
    """files 自动判断归属；其余参数直接指定，more 是 video2、mic3 等。"""
    path = Path(path)
    if path.exists() and not overwrite:
        raise BootlegError(f"工程文件已存在：{path}（加 -y 覆盖）")
    if not path.parent.is_dir():
        raise BootlegError(f"目录不存在：{path.parent}")
    project = Project(path, *([Clip(Path(f)) for f in files] for files in (video, mic1, mic2)),
                      **{name: [Clip(Path(f)) for f in files] for name, files in more.items()})
    for clip in project.videos:
        if not clip.media.video:
            raise BootlegError(f"{clip.file} 中没有视频轨")
    for clip in project.mics:
        if not clip.media.audio:
            raise BootlegError(f"{clip.file} 中没有音轨")
    given = [c.file.resolve() for c in project.files]
    if len(set(given)) < len(given):
        raise BootlegError("同一个文件被指定了多次")
    for path in files:
        project.add(path)
    if not project.files:
        raise BootlegError("请给出视频或录音文件")
    realign(project, log)
    project.save()
    return project


def realign(project, log=print, on_progress=lambda fraction: None):
    """对齐全部文件，再判断归属；手动填写的位置和归属不变。"""
    with temp.Space(project.path.parent), measuring(project, log):  # 对齐后马上要用电平，趁这时先测好
        locate(project, log, on_progress)
    assign(project, log)


def locate(project, log=print, on_progress=lambda fraction: None):
    """两两比对，再把所有结果放进一个最小二乘问题，一次解出全部位置和漂移。

    每个文件的时间线时间是 T = u * e + v（主视频的 u 固定为 1）。两个文件里相匹配的
    时刻对应同一个 T，于是每个匹配窗口给出一个关于 u、v 的线性方程。
    没有视频时各录音互相比对；声音无从比对的，依次用录音机时间戳、文件名顺序定位。
    """
    videos, mics = project.videos, project.mics
    clips = videos + mics
    for c in clips:
        if c.match in (STAMPED, NAMED, ALONE):  # 上次的退路，这次重新来过
            c.position, c.match = None, ""
    total = max(1, len(videos) * len(mics) or len(clips) * (len(clips) - 1) // 2)
    samples = {}  # {编号: 解码后的声音}，只解码要比对的
    edges = []  # (i, j, [(文件 i 的时间, 文件 j 的时间)])
    signs = []  # (i, j, 极性相同为正、相反为负、说不清为 0，大小是一致的窗口数)
    best = {}
    tried = set()

    def compare(pairs):
        pairs = [(i, j) for i, j in pairs if clips[i].media.audio and clips[j].media.audio]
        saved = {(i, j): cache.path(project, [clips[i], clips[j]], f"align{align.VERSION}", ".json") for i, j in pairs}
        todo = [pair for pair in pairs if not saved[pair].exists()]
        if len(todo) < len(pairs):
            log(f"比对    {len(pairs) - len(todo)} 对文件沿用上次的结果")
        done = len(tried) + len(pairs) - len(todo)
        start = 0.7 * min(1.0, done / total)
        tried.update(pairs)
        if need := sorted({i for pair in todo for i in pair} - samples.keys()):
            log("分析    正在解码音频…")
            samples.update(zip(need, ffmpeg.parallel(
                lambda i, _: ffmpeg.decode_mono(clips[i].media, align.RATE), need,
                lambda fraction: on_progress(start + 0.3 * fraction))))
        results = align.align_all(samples, todo, lambda fraction: on_progress(
            0.3 + 0.7 * min(1.0, (done + fraction * len(todo)) / total)))
        for i, j in pairs:
            path = saved[i, j]
            if (i, j) in todo:
                result = next(results)
                text = json.dumps(result and vars(result), default=lambda x: x.item())
                cache.save(path, lambda temp: temp.write_text(text))
            else:
                known = json.loads(path.read_text())
                result = known and align.Alignment(**known)
            if result is None or result.confidence == "低":
                continue
            log(f"匹配    {clips[i].file.name} ↔ {clips[j].file.name}："
                f"{result.agreeing}/{result.windows} 个窗口一致")
            if j >= n:
                signs.append((i, j, result.polarity * result.agreeing))
            edges.append((i, j, [(t, t - offset) for t, offset in result.points]))
            for k in (i, j):
                best[k] = max(best.get(k, (0, "")), (
                    result.agreeing, f"{result.confidence} {result.agreeing}/{result.windows}"))

    def rescue(group, everything):
        """用已经对上的文件去找还没对上的，直到找不出新的；everything 表示全部互相比对。"""
        while pairs := [p for p in itertools.combinations(group, 2) if p not in tried and (
                everything or (p[0] in best) != (p[1] in best))]:
            known = len(best)
            compare(pairs)
            if everything or len(best) == known:
                break

    n = len(videos)
    compare([(i, j) for i in range(n) for j in range(n, len(clips))])
    # 整段落在画面空档里的录音，靠别的录音定位；没有视频时全靠互相比对
    rescue(range(n, len(clips)), not videos)
    # 只有原声的多台相机，或者没有与任何录音重叠的视频，靠别的视频定位
    rescue(range(n), not mics)

    placed = _largest_group(len(clips), n, edges)
    edges = [e for e in edges if e[0] in placed]
    if edges:
        clock = set(range(n))
        u, v = solve(clips, clock, edges)
        if len(videos) > 1:
            # 先用大致的位置分出各路视频。每台相机的时钟快慢不同，只能以主视频为准
            trial = [copy.copy(c) for c in videos]
            for i, clip in enumerate(trial):
                clip.position = float(v[i] + clip.frames[0]) if i in placed else None
            rest = iter(trial)
            lanes = _assign_videos([[next(rest) for _ in getattr(project, name)] for name in VIDEOS])
            main = next(([t for t in lane if t.position is not None] for lane in lanes
                         if any(t.position is not None for t in lane)), [])
            rest = {i for i, t in enumerate(trial) if not any(t is x for x in main)}
            if main and rest & placed:
                clock -= rest
                u, v = solve(clips, clock, edges)
        links = _seamless(clips, n, placed, u, v)
        if links:
            u, v = solve(clips, clock, edges, links)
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
        for cut in project.cuts:
            cut.start += shift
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
            log(f"注意    {clip.file.name} 对不上，请手动填写位置")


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


def assign(project, log=print):
    """判断 auto_mic 的文件属于第几路视频、第几个机位；手动指定过的不动。需要先对齐。"""
    lanes = _assign_videos([getattr(project, name) for name in VIDEOS])
    # 录音即使不重叠，看起来不像同一台设备录的，也分到两个机位
    for names, tracks, title in ((VIDEOS, lanes, "同一路视频的画面"),
                                 (MICS, _assign([getattr(project, name) for name in MICS], 2), "同一机位的录音")):
        for name, track in zip(names, tracks):
            setattr(project, name, track)
            clash = [f"{a.file.name} 与 {b.file.name}" for a, b in itertools.combinations(track, 2)
                     if _parallel(a, b)]
            if clash:
                log(f"注意    {title}时间重叠：{'、'.join(clash)}。"
                    f"最多支持 {len(names)} 路，请移除多余的文件或改归属")


def _assign_videos(tracks):
    lanes = _assign(tracks, 1)
    if all(c.auto_mic for lane in lanes for c in lane):  # 总时长最长的是视频1
        lanes.sort(key=lambda lane: -sum(c.media.duration for c in lane))
    return lanes


def _assign(tracks, least):
    """把各轨里 auto_mic 的文件重新分配，返回新的各轨。

    时间重叠的一定在不同的轨；互不重叠的按格式和文件名归到最相近的轨。至少可以用 least 轨，
    不够时才多开。
    """
    clips = [c for track in tracks for c in track]
    lane = {id(c): m for m, track in enumerate(tracks) for c in track if not c.auto_mic}

    def fit(clip, m):
        known = [_likeness(clip, c) for c in clips if lane.get(id(c)) == m]
        return sum(known) / len(known) if known else 0.49

    # 重叠关系连成的每一组里，先分出谁与谁不同轨，再判断各是第几轨
    groups, seen = [], set()
    for first in clips:
        if id(first) in seen:
            continue
        seen.add(id(first))
        group, side = [first], {}
        for a in group:
            for b in clips:
                if id(b) not in seen and _parallel(a, b):
                    seen.add(id(b))
                    group.append(b)
        for a in sorted(group, key=lambda c: c.position or 0.0):
            taken = {side[id(b)] for b in group if id(b) in side and _parallel(a, b)}
            side[id(a)] = next((m for m in range(len(tracks)) if m not in taken), 0)
        order = list(dict.fromkeys(side[id(c)] for c in group))  # 看不出差别时，先添加的在前
        groups.append((group, {k: order.index(m) for k, m in side.items()}))
    # 先放有把握的：手动指定过的，然后是同时有几个机位的
    groups.sort(key=lambda g: (not any(id(c) in lane for c in g[0]), len(set(g[1].values())) == 1))
    used = max([least, *(m + 1 for m in lane.values()), *(max(side.values()) + 1 for _, side in groups)])
    for group, side in groups:
        def score(order):
            fixed = sum(order[side[id(c)]] == lane[id(c)] for c in group if id(c) in lane)
            return fixed, sum(fit(c, order[side[id(c)]]) for c in group)

        sides = max(side.values()) + 1
        order = max(itertools.permutations(range(used), sides), key=score)
        for c in group:
            lane.setdefault(id(c), order[side[id(c)]])
    for c in clips:  # 与手动指定的撞在一起时，换到空着的轨
        if c.auto_mic:
            taken = {lane[id(b)] for b in clips if b is not c and _parallel(b, c)}
            if lane[id(c)] in taken:
                lane[id(c)] = next((m for m in range(len(tracks)) if m not in taken), lane[id(c)])
    return [[c for c in clips if lane[id(c)] == m] for m in range(len(tracks))]


def _parallel(a, b):
    """两个文件在时间上重叠。"""
    if a.position is None or b.position is None:
        return False
    return (min(a.to_timeline(a.media.duration), b.to_timeline(b.media.duration))
            - max(a.position, b.position)) > PARALLEL


def _likeness(a, b):
    """两个文件有多像同一台设备录的，0~1；格式相同就至少 0.5。"""
    def kind(clip):
        if clip.media.video:
            return look(clip)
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


def solve(clips, clock, edges, links=()):
    """clock 是时间以它们为准的文件；links 里的文件视为同一段录音：漂移相同，首尾精确相接。"""
    count = len(clips)
    length = [c.media.duration for c in clips]  # 所在整段连续录音的总长
    for i, j in links:
        length[j] += length[i]
    for i, j in reversed(links):
        length[i] = length[j]
    # 没有视频时，以最长的录音为时钟基准
    fixed = set(clock) or {max(edges[0][:2], key=lambda i: clips[i].media.duration)}
    while True:
        rows, values = [], []

        def add(entries, value):
            row = np.zeros(2 * count)
            for column, x in entries:
                row[column] += x
            rows.append(row)
            values.append(value)

        for i in range(count):
            # 主视频的 u 固定为 1；其余的 u 只给很弱的约束，避免很短的文件拟合出离谱的漂移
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
        steady = {i for i in range(count)
                  if abs(u[i] - 1) * length[i] < NEGLIGIBLE_DRIFT} - fixed
        if not steady:
            u[list(fixed)] = 1.0
            for i, j in links:
                u[j], v[j] = u[i], u[i] * clips[i].media.duration + v[i]
            return u, v
        fixed |= steady  # 漂移可以忽略的文件按无漂移重新求解，导出时就不必重采样
