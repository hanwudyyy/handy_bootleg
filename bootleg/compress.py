"""重编码的设置：成片的画面和声音各自压到多小、用什么编码器。"""

import math
import subprocess
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from .ffmpeg import BootlegError, Media, frame_rate, rotation
from .lang import T

RATES = {"high": 16, "mid": 8, "low": 4}  # 1080p 50 帧用 H.265 时的 Mbps，其他画面按比例换算
HEIGHTS = (2160, 1080, 720)
KBPS = (320, 256, 192, 128)
DEPTHS = (16, 24, 32)  # 32 是浮点，超过 0 dB 也能完整保留
SAMPLE_RATES = (96000, 48000, 44100)
NAMES = {"h265": "hevc", "h264": "h264"}
SPEED = {True: 6.8e8, False: 4.6e8}  # Apple M5 每秒大约能处理多少像素，速度优先和标准；只用来估计时间
HDR = ("arib-std-b67", "smpte2084")


@dataclass(frozen=True)
class Video:
    codec: str = "h265"
    rate: str | float = "mid"  # RATES 里的一档，或 Mbps
    height: int = 0  # 短边的像素数，0 为原尺寸；比原片大时不放大

    def __post_init__(self):
        if self.codec not in NAMES or self.height not in (0, *HEIGHTS):
            raise BootlegError(T("视频重编码的设置无效"))
        if self.rate not in RATES and not (isinstance(self.rate, (int, float)) and 0.1 <= self.rate <= 500):
            raise BootlegError(T("视频码率应在 0.1 到 500 Mbps 之间"))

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
        hdr = s.get("color_transfer") in HDR and self.codec == "h264"  # H.264 只用 8 bit，HDR 转成普通画面
        ten = self.codec == "h265" and any(x in s.get("pix_fmt", "") for x in ("10", "12", "16"))
        fps = int(s["avg_frame_rate"].split("/")[0])
        stream = {
            "codec_type": "video", "disposition": {"attached_pic": 0}, "codec_name": NAMES[self.codec],
            "width": round(width * scale / 2) * 2, "height": round(height * scale / 2) * 2,
            "avg_frame_rate": s["avg_frame_rate"], "time_base": f"1/{fps * math.ceil(10000 / fps)}",
            "pix_fmt": ("p010le" if hardware() else "yuv420p10le") if ten else "yuv420p",
            "color_range": s.get("color_range", "tv")}
        for key in ("color_space", "color_primaries", "color_transfer"):
            if hdr or key in s:
                stream[key] = "bt709" if hdr else s[key]
        return Media(Path(T("成片.mp4")), "mp4", 0.0, 0.0, [stream])

    def encoder(self, stream, fast=True):
        """fast 让硬件编码器以速度优先：4K 快三分之一，画质几乎不变。"""
        rate = ["-b:v", f"{round(self.mbps(stream) * 1e6)}"]
        if hardware():
            profile = "high" if self.codec == "h264" else "main10" if "10" in stream["pix_fmt"] else "main"
            return [f"{NAMES[self.codec]}_videotoolbox", "-allow_sw", "1", "-profile:v", profile, "-bf", "0",
                    *(["-prio_speed", "1"] if fast else []), *rate]
        if self.codec == "h264":
            return ["libx264", "-preset", "fast", "-bf", "0", *rate]
        return ["libx265", "-preset", "fast", *rate, "-x265-params", "bframes=0:open-gop=0:log-level=none"]


@dataclass(frozen=True)
class Sound:
    codec: str = "aac"
    kbps: int = 256  # AAC 用
    depth: int = 24  # PCM 用
    rate: int = 0  # 采样率，0 为原样；比录音高时不提高

    def __post_init__(self):
        if (self.codec not in ("aac", "pcm") or self.kbps not in KBPS or self.depth not in DEPTHS
                or self.rate not in (0, *SAMPLE_RATES)):
            raise BootlegError(T("音频重编码的设置无效"))

    def sample_rate(self, source):
        rate = min(self.rate or source, source)
        return min(rate, 48000) if self.codec == "aac" else rate  # 更高采样率的 AAC 很多播放器不认

    def bits(self, source):
        """每秒的 bit 数（双声道）。"""
        return self.kbps * 1000 if self.codec == "aac" else self.sample_rate(source) * 2 * self.depth

    def describe(self, source):
        size = f"AAC {self.kbps} kbps" if self.codec == "aac" else f"PCM {self.depth} bit{' float' if self.float else ''}"
        rate = "" if self.codec == "aac" else T("，{:g} kbps", self.bits(source) / 1000)
        return T("{}，{:g} kHz{}", size, self.sample_rate(source) / 1000, rate)

    @property
    def float(self):
        return self.codec == "pcm" and self.depth == 32

    def filter(self, source):
        # 降到 16 bit 时加抖动，轻的地方才不会有颗粒声
        short = "s16:dither_method=triangular"
        if self.codec == "pcm":
            form = {16: short, 24: "s32", 32: "flt"}[self.depth]
        else:
            form = short if _has("aac_at") else "fltp"
        return f"aresample={self.sample_rate(source)}:osf={form}"

    def encoder(self, number):
        if self.codec == "pcm":
            return ["pcm_f32le" if self.float else f"pcm_s{self.depth}le"]
        return ["aac_at" if _has("aac_at") else "aac", f"-b:a:{number}", f"{self.kbps}k"]


def hardware():
    return _has("hevc_videotoolbox")


@lru_cache(maxsize=1)
def _encoders():
    return subprocess.run(["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True).stdout.split()


def _has(encoder):
    return encoder in _encoders()
