"""重编码的设置：成片的画面和声音各自压到多小、用什么编码器。"""

import math
import re
import subprocess
from dataclasses import dataclass, replace
from fractions import Fraction
from functools import lru_cache
from pathlib import Path
from threading import Lock, Thread, local

from .ffmpeg import BootlegError, Media, frame_rate, rotation
from .lang import T

RATES = {"high": 16, "mid": 8, "low": 4}  # 1080p 50 帧用 H.265 时的 Mbps，其他画面按比例换算
HEIGHTS = (2160, 1080, 720)
KBPS = (320, 256, 192, 128)
DEPTHS = (16, 24, 32)  # 32 是浮点，超过 0 dB 也能完整保留
SAMPLE_RATES = (96000, 48000, 44100)
NAMES = {"h265": "hevc", "h264": "h264"}
SPEED = {True: 6.8e8, False: 4.6e8}  # Apple M5 每秒大约能处理多少像素，速度优先和标准；只用来估计时间
PIXELS = {"422-10": ("p210le", "yuv422p10le"), "420-10": ("p010le", "yuv420p10le"),
          "420-8": ("yuv420p", "yuv420p")}  # 硬件、软件
HDR = ("arib-std-b67", "smpte2084")
FAMILIES = {"videotoolbox": "Apple", "nvenc": "NVIDIA", "qsv": "Intel", "amf": "AMD"}


@dataclass(frozen=True)
class Video:
    codec: str = "h265"
    rate: str | float = "mid"  # RATES 里的一档，或 Mbps
    height: int = 0  # 短边的像素数，0 为原尺寸；比原片大时不放大
    depth: str = ""  # 空为最接近原片的规格
    half: bool = False
    software: bool = False

    def __post_init__(self):
        if (self.codec not in NAMES or self.height not in (0, *HEIGHTS) or self.depth not in ("", *PIXELS)
                or not isinstance(self.half, bool) or not isinstance(self.software, bool)):
            raise BootlegError(T("视频重编码的设置无效"))
        if self.rate not in RATES and not (isinstance(self.rate, (int, float)) and 0.1 <= self.rate <= 500):
            raise BootlegError(T("视频码率应在 0.1 到 500 Mbps 之间"))

    @property
    def soft(self):
        return self.software or not hardware(self.codec)

    def depths(self, stream):
        pixels = stream.get("pix_fmt", "")
        if (self.codec == "h264" and not self.soft) or not re.search(r"(10|12|14|16)(le|be)?$", pixels):
            return ["420-8"]
        choices = ["420-10", "420-8"] if pixels.startswith(("yuv420", "yuva420", "p0")) else list(PIXELS)
        family = None if self.software else hardware(self.codec)
        return [d for d in choices if not family or supports(family, self.codec, d)]

    def picked_depth(self, stream):
        choices = self.depths(stream)
        return self.depth if self.depth in choices else choices[0]

    def mbps(self, stream):
        """stream 是成片的画面规格。"""
        if self.rate not in RATES:
            return float(self.rate)
        rate = (RATES[self.rate] * stream["width"] * stream["height"] / (1920 * 1080)
                * math.sqrt(frame_rate(stream) / 50) * (1.5 if self.codec == "h264" else 1))
        return float(round(rate)) if rate >= 10 else max(0.1, round(rate, 1))

    def media(self, source):
        """成片的画面规格：以原片为准，摆正方向，换成重编码后的编码和尺寸。"""
        s = source.video
        num, den = map(int, s.get("sample_aspect_ratio", "1:1").replace("N/A", "1:1").split(":"))
        width, height = s["width"] * (num / den if num and den else 1), s["height"]
        if rotation(s) in (90, 270):
            width, height = height, width
        scale = min(1, self.height / min(width, height)) if self.height else 1
        depth = self.picked_depth(s)
        hdr = s.get("color_transfer") in HDR and depth == "420-8"
        fps = Fraction(s["avg_frame_rate"])
        if self.half and fps >= 47:
            fps /= 2
        ticks = fps.numerator * math.ceil(10000 / fps.numerator)
        stream = {
            "codec_type": "video", "disposition": {"attached_pic": 0}, "codec_name": NAMES[self.codec],
            "width": round(width * scale / 2) * 2, "height": round(height * scale / 2) * 2,
            "avg_frame_rate": f"{fps.numerator}/{fps.denominator}", "time_base": f"1/{ticks}",
            "pix_fmt": PIXELS[depth][self.soft],
            "color_range": s.get("color_range", "tv")}
        for key in ("color_space", "color_primaries", "color_transfer"):
            if hdr or key in s:
                stream[key] = "bt709" if hdr else s[key]
        return Media(Path(T("成片.mp4")), "mp4", 0.0, 0.0, [stream])

    def encoder(self, stream, fast=True):
        """fast 让硬件编码器以速度优先：4K 快三分之一，画质几乎不变。"""
        bits = round(self.mbps(stream) * 1e6)
        rate = ["-b:v", str(bits)]
        family = None if self.software else hardware(self.codec)
        if family and family != "videotoolbox":
            return _args(family, self.codec, self.picked_depth(stream), bits, fast)
        if family:
            profile = "high" if self.codec == "h264" else {
                "422-10": "main42210", "420-10": "main10", "420-8": "main"}[self.picked_depth(stream)]
            return [f"{NAMES[self.codec]}_videotoolbox", "-allow_sw", "1", "-profile:v", profile, "-bf", "0",
                    *(["-prio_speed", "1"] if fast else []), *rate]
        if self.codec == "h264":
            return ["libx264", "-preset", "fast", "-bf", "0", *rate]
        return ["libx265", "-preset", "fast", *rate, "-x265-params", "bframes=0:open-gop=0:log-level=none"]


@dataclass(frozen=True)
class Sound:
    codec: str = "aac"
    kbps: int = 256  # AAC 用
    depth: int = 0  # 0 按原声和处理方式决定
    rate: int = 0  # 采样率，0 为原样；比录音高时不提高

    def __post_init__(self):
        if (self.codec not in ("aac", "pcm", "flac", "alac") or self.kbps not in KBPS
                or self.depth not in (0, *DEPTHS)
                or type(self.rate) is not int or self.rate < 0):
            raise BootlegError(T("音频重编码的设置无效"))
        if self.depth == 32 and self.codec in ("flac", "alac"):
            raise BootlegError(T("{} 只支持 16-bit 或 24-bit", self.codec.upper()))

    def sample_rate(self, source):
        rate = min(self.rate or source, source)
        return min(rate, 48000) if self.codec == "aac" else rate  # 更高采样率的 AAC 很多播放器不认

    def bits(self, source):
        """每秒的 bit 数（双声道）。"""
        return self.kbps * 1000 if self.codec == "aac" else self.sample_rate(source) * 2 * self.depth

    def describe(self, source):
        size = (f"AAC {self.kbps} kbps" if self.codec == "aac" else
                f"{self.codec.upper()} {self.depth} bit{' float' if self.float else ''}")
        rate = "" if self.codec != "pcm" else T("，{:g} kbps", self.bits(source) / 1000)
        return T("{}，{:g} kHz{}", size, self.sample_rate(source) / 1000, rate)

    @property
    def float(self):
        return self.codec == "pcm" and self.depth == 32

    def filter(self, source):
        # 降到 16 bit 时加抖动，轻的地方才不会有颗粒声
        short = "s16:dither_method=triangular"
        if self.codec != "aac":
            form = {16: short, 24: "s32", 32: "flt"}[self.depth]
        else:
            form = short if _has("aac_at") else "fltp"
        return f"aresample={self.sample_rate(source)}:osf={form}"

    def encoder(self, number):
        if self.codec == "pcm":
            return ["pcm_f32le" if self.float else f"pcm_s{self.depth}le"]
        if self.codec in ("flac", "alac"):
            form = "s16" if self.depth == 16 else "s32"
            return [self.codec, f"-sample_fmt:a:{number}", form + ("p" if self.codec == "alac" else "")]
        return ["aac_at" if _has("aac_at") else "aac", f"-b:a:{number}", f"{self.kbps}k"]


def sound_for(saved, source, ext, touched=False):
    """把工程设置和原声规格换算为这条音轨实际使用的编码参数。"""
    name = source["codec_name"]
    pcm = name.startswith("pcm_")
    lossless = {".mkv": "flac", ".mov": "alac", ".mp4": "alac"}
    if saved:
        sound = Sound(**saved)
    else:
        codec = {".flac": "flac", ".m4a": "aac"}.get(ext, "pcm" if pcm else lossless.get(ext, "pcm"))
        sound = Sound(codec)
    codec = lossless.get(ext, sound.codec) if sound.codec in ("flac", "alac") else sound.codec
    source_rate = int(source["sample_rate"])
    rate = sound.sample_rate(source_rate)
    depth = sound.depth
    if not depth:
        depth = 24
        if name.startswith("pcm_f") and codec == "pcm":
            depth = 32
        elif name.startswith("pcm_s16") and not touched and rate == source_rate:
            depth = 16
    return replace(sound, codec=codec, depth=depth, rate=rate)


def _pixels(family, depth):
    if family == "qsv" and depth == "422-10":
        return "y210le"
    if family in ("qsv", "amf") and depth == "420-8":
        return "nv12"
    return PIXELS[depth][0]


def _args(family, codec, depth, bits, fast):
    profile = "high" if codec == "h264" else {"420-8": "main", "420-10": "main10", "422-10": "rext"}[depth]
    if family == "nvenc":
        options = ["-preset", "p3" if fast else "p5", "-rc", "vbr", "-forced-idr", "1"]
    elif family == "qsv":
        # QSV 的峰值高于平均码率时用 VBR。
        options = ["-preset", "veryfast" if fast else "medium", "-idr_interval", "0", "-forced_idr", "1"]
    else:
        options = ["-quality", "speed" if fast else "balanced", "-rc", "vbr_peak", "-forced_idr", "1"]
        if codec == "h265":
            options += ["-gops_per_idr", "1", "-header_insertion_mode", "idr"]
    peak = str(round(bits * 1.5))
    return [f"{NAMES[codec]}_{family}", "-pix_fmt", _pixels(family, depth), "-profile:v", profile,
            "-bf", "0", "-flags:v", "+cgop-global_header", *options,
            "-b:v", str(bits), "-maxrate", peak, "-bufsize", peak]


def gop(encoder, frames):
    # AMF 的 H.264 要让参数集与 IDR 同步插入。
    return ["-g", str(frames), *(["-header_spacing", str(frames)] if encoder == "h264_amf" else [])]


@lru_cache(maxsize=None)
def _probe(family, codec, depth):
    # 禁止自动换格式，否则不支持 10-bit 的编码器也可能成功。
    source = f"color=s=640x360:r=25,format={_pixels(family, depth)}"
    encoder = _args(family, codec, depth, 1000000, True)
    cmd = ["ffmpeg", "-noauto_conversion_filters", "-f", "lavfi", "-i", source, "-frames:v", "3",
           "-c:v", *encoder, *gop(encoder[0], 50), "-f", "null", "-"]
    try:
        return subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, timeout=5).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


_probe_lock = Lock()
_ui = local()


def supports(family, codec, depth):
    if (codec == "h264" and depth != "420-8") or (family == "amf" and depth == "422-10"):
        return False
    if family == "videotoolbox":
        return True
    with _probe_lock:  # 缓存未命中时也只试一次
        return _probe(family, codec, depth)


def hardware(codec="h265"):
    if codec in getattr(_ui, "pending", ()):  # 界面先显示软件编码，导出线程仍等探测结果
        return None
    for family in FAMILIES:
        if _has(f"{NAMES[codec]}_{family}") and supports(family, codec, "420-8"):
            return family


def warm_up(refresh):
    def check():
        for codec in pending:
            family = hardware(codec)
            if family and codec == "h265":
                for depth in PIXELS:
                    supports(family, codec, depth)
        pending.clear()
        refresh()

    pending = [codec for codec, name in NAMES.items() if not _has(f"{name}_videotoolbox")
               and any(_has(f"{name}_{family}") for family in FAMILIES)]
    if pending:
        _ui.pending = pending
        Thread(target=check, daemon=True).start()


@lru_cache(maxsize=1)
def _encoders():
    try:
        return subprocess.run(["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True,
                              stdin=subprocess.DEVNULL, timeout=20).stdout.split()
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return []


def _has(encoder):
    return encoder in _encoders()
