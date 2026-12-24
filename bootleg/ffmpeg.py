"""ffmpeg / ffprobe 封装：探测、解码分析音频、构造并执行命令。"""

import json
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path

import numpy as np

# 每种输出容器能装、且常见播放器能读的编码；None 表示不限制
VIDEO_CODECS = {
    ".mkv": None,
    ".mp4": {"h264", "hevc", "av1", "vp9", "mpeg4"},
    ".mov": {"h264", "hevc", "mpeg4", "prores", "dnxhd", "mjpeg"},
}
_PCM = {"pcm_s16le", "pcm_s16be", "pcm_s24le", "pcm_s24be"}
AUDIO_CODECS = {
    ".mkv": None,
    ".mp4": {"aac", "alac", "mp3", "ac3", "eac3", "flac", "opus"} | _PCM,
    ".mov": {"aac", "alac", "mp3", "ac3", "eac3", "pcm_s32le", "pcm_f32le"} | _PCM,
}


class BootlegError(Exception):
    """给用户看的错误。"""


class Cancelled(BootlegError):
    """用户中途取消。"""


@dataclass
class Media:
    path: Path
    format: str
    duration: float
    start_time: float
    streams: list  # ffprobe 的原始 stream 字典
    tags: dict = field(default_factory=dict)  # 文件级标签，键为小写

    @property
    def video(self):
        for s in self.streams:
            if s["codec_type"] == "video" and not s["disposition"]["attached_pic"]:
                return s
        return None

    @property
    def audio(self):
        return [s for s in self.streams if s["codec_type"] == "audio"]


def check_tools():
    missing = [t for t in ("ffmpeg", "ffprobe") if not shutil.which(t)]
    if missing:
        raise BootlegError(
            f"找不到 {' 和 '.join(missing)}，请先安装 FFmpeg（macOS：brew install ffmpeg）"
        )


def probe(path):
    path = Path(path)
    if not path.is_file():
        raise BootlegError(f"文件不存在：{path}")
    data = json.loads(
        _output(["ffprobe", "-v", "error", "-show_format", "-show_streams",
                 "-show_data_hash", "md5",
                 "-of", "json", str(path)], f"无法读取 {path}")
    )
    fmt = data["format"]
    return Media(
        path=path,
        format=fmt["format_name"],
        duration=float(fmt.get("duration", 0)),
        start_time=float(fmt.get("start_time", 0)),
        streams=data["streams"],
        tags={k.lower(): v for k, v in fmt.get("tags", {}).items()},
    )


def audio_start(media):
    """第一条音轨相对文件开头的起点（秒）。"""
    return max(0.0, float(media.audio[0].get("start_time", 0)) - media.start_time)


def decode_mono(media, rate):
    """解码第一条音轨为单声道 int16；开头补齐，使第 0 个采样对应文件的 0 秒。"""
    path = media.path
    raw = _output(
        ["ffmpeg", "-v", "error", "-i", str(path), "-map", "0:a:0",
         "-af", f"aresample={rate}:async=1:first_pts=0", "-ac", "1", "-f", "s16le", "-"],
        f"无法解码 {path} 的音频",
    )
    samples = np.frombuffer(raw, np.int16)
    if "mpegts" in media.format:
        # 只选音轨时，ffmpeg 会把 MPEG-TS 的 0 秒改到音轨起点，需自行补回
        samples = np.concatenate([np.zeros(round(audio_start(media) * rate), np.int16), samples])
    return samples


def keyframe_before(media, time):
    """time 处或之前最近的关键帧（秒，从文件开头算起）。"""
    absolute = time + media.start_time
    for lookback in (30, 300, absolute):
        begin = max(0.0, absolute - lookback)
        out = _output(
            ["ffprobe", "-v", "error", "-select_streams", "V:0",
             "-read_intervals", f"{begin:.6f}%{absolute + 1:.6f}",
             "-show_entries", "packet=pts_time,flags", "-of", "csv=p=0", str(media.path)],
            f"无法读取 {media.path} 的关键帧",
        ).decode()
        rows = [line.split(",") for line in out.splitlines()]
        times = [float(r[0]) for r in rows if len(r) > 1 and "K" in r[1] and r[0] != "N/A"]
        times = [t for t in times if t <= absolute + 1e-6]
        if times:
            return max(times) - media.start_time
    return 0.0


def video_span(media):
    """第一帧画面的开始与最后一帧的结束（秒，从文件开头算起）。"""
    first = max(0.0, float(media.video.get("start_time", 0)) - media.start_time)
    for lookback in (10, media.duration):
        begin = max(0.0, media.start_time + media.duration - lookback)
        out = _output(
            ["ffprobe", "-v", "error", "-select_streams", "V:0",
             "-read_intervals", f"{begin:.6f}%",
             "-show_entries", "packet=pts_time,duration_time", "-of", "csv=p=0", str(media.path)],
            f"无法读取 {media.path} 的画面时长",
        ).decode()
        rows = [line.split(",") for line in out.splitlines()]
        ends = [float(r[0]) + (float(r[1]) if r[1] != "N/A" else 0)
                for r in rows if len(r) > 1 and r[0] != "N/A"]
        if ends:
            return first, max(ends) - media.start_time
    return first, media.duration


def same_file(a, b):
    """是否同一个文件；macOS 默认不分大小写，只比路径会漏掉 a.mp4 和 A.mp4。"""
    return a.exists() and b.exists() and a.samefile(b)


def check_container(output, video_codec, audio_codecs):
    ext = output.suffix.lower()
    if ext not in VIDEO_CODECS:
        raise BootlegError(f"不支持输出 {ext or '无扩展名的文件'}，请使用 .mkv、.mp4 或 .mov")
    allowed = VIDEO_CODECS[ext]
    if allowed and video_codec not in allowed:
        raise BootlegError(f"{ext} 不适合封装 {video_codec} 视频，请改用 .mkv 输出")
    allowed = AUDIO_CODECS[ext]
    for codec in audio_codecs:
        if allowed and codec not in allowed:
            raise BootlegError(f"{ext} 不适合封装 {codec} 音轨，请改用 .mkv 输出")


def audio_encoder(ext, stream, resampled):
    """为外部录音选择无损编码参数。"""
    codec, fmt = stream["codec_name"], stream["sample_fmt"]
    if codec.startswith(("pcm_f", "pcm_s32")) and ext != ".mp4":
        return ["-c:a:0", "pcm_f32le" if codec.startswith("pcm_f") else "pcm_s32le"]
    # 只有 16 bit 源且未重采样时用 16 bit，其余用 24 bit
    bits16 = fmt.startswith("s16") and not resampled
    if ext == ".mkv":
        return ["-c:a:0", "flac", "-sample_fmt:a:0", "s16" if bits16 else "s32"]
    return ["-c:a:0", "alac", "-sample_fmt:a:0", "s16p" if bits16 else "s32p"]


def audio_filter(rate, delay, duration, speed=1.0):
    """把外部录音放到输出时间轴上：变速 → 延迟或裁头 → 补静音或裁尾到 duration。"""
    steps = []
    if speed != 1.0:
        a, b = _speed_ratio(speed)
        steps += ["aformat=sample_fmts=dblp", f"asetrate={a}", f"aresample={b}",
                  f"asetrate={rate}"]
    samples = round(delay * rate)
    if samples > 0:
        steps.append(f"adelay={samples}S:all=1")
    elif samples < 0:
        steps += [f"atrim=start_sample={-samples}", "asetpts=PTS-STARTPTS"]
    steps += ["apad", f"atrim=end_sample={round(duration * rate)}"]
    return ",".join(steps)


def _speed_ratio(speed):
    """asetrate 只接受整数，用两个整数之比逼近；误差不超过百万分之 0.5，两小时累计不到 4 毫秒。"""
    ratio = Fraction(speed).limit_denominator(1_000_000)
    return ratio.numerator, ratio.denominator


def run(cmd, output, duration, step=""):
    """执行 ffmpeg，进度直接显示在终端；失败或中断时删除不完整的输出。"""
    stats = ["-stats"] if duration > 10 else []  # 空档画面等小片段一闪而过，不显示
    try:
        code = subprocess.run([cmd[0], *stats, *cmd[1:]]).returncode
    except KeyboardInterrupt:
        output.unlink(missing_ok=True)
        raise
    if code:
        output.unlink(missing_ok=True)
        raise BootlegError(f"ffmpeg 执行失败（退出码 {code}）")


def run_quiet(cmd, output, duration, step="", *, on_progress, cancel):
    """供图形界面使用：不碰终端，用 on_progress(0~1, 步骤名) 上报进度，cancel（Event）置位即中止。"""
    on_progress(0.0, step)
    with tempfile.TemporaryDirectory() as tmp:
        progress, errors = Path(tmp, "progress"), Path(tmp, "errors")
        progress.touch()
        with open(errors, "wb") as err:
            process = subprocess.Popen(
                [cmd[0], "-nostats", "-progress", str(progress), *cmd[1:]],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=err)
            try:
                while process.poll() is None:
                    if cancel.wait(0.1):
                        raise Cancelled("已取消")
                    times = re.findall(r"out_time_us=(\d+)", progress.read_text())
                    if times:
                        on_progress(min(1.0, int(times[-1]) / 1e6 / duration), step)
            except BaseException:
                process.kill()
                process.wait()
                output.unlink(missing_ok=True)
                raise
        if process.returncode:
            output.unlink(missing_ok=True)
            message = errors.read_text(errors="replace").strip()
            raise BootlegError(f"ffmpeg 执行失败：{message}")
    on_progress(1.0, step)


def _output(cmd, message):
    result = subprocess.run(cmd, capture_output=True)
    if result.returncode:
        raise BootlegError(f"{message}：{result.stderr.decode(errors='replace').strip()}")
    return result.stdout
