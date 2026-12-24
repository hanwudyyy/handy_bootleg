"""ffmpeg / ffprobe 封装：探测、解码分析音频、构造并执行命令。"""

import json
import re
import shutil
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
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


SEEK_MARGIN = 0.001  # 秒；从关键帧前一点开始，避免取整误差跳过该关键帧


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


def rotation(stream):
    return next((int(d["rotation"]) for d in stream.get("side_data_list", ()) if "rotation" in d), 0) % 360


def frame_rate(stream):
    num, den = map(int, stream["avg_frame_rate"].split("/"))
    return num / den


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


def parallel(work, items, on_progress):
    """同时处理几个文件，按原来的顺序返回结果。work(item, 上报该文件进度的函数)。"""
    done = [0.0] * len(items)

    def one(n):
        def report(fraction):
            done[n] = fraction
            on_progress(sum(done) / len(items))
        result = work(items[n], report)
        report(1.0)
        return result

    with ThreadPoolExecutor(4) as pool:
        jobs = [pool.submit(one, n) for n in range(len(items))]
        try:
            return [job.result() for job in jobs]
        except BaseException:
            pool.shutdown(cancel_futures=True)
            raise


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


def _packets(media, begin, end):
    """[begin, end]（秒，从文件开头算起）附近的画面，按解码顺序：[(显示时间, 是否关键帧)]。"""
    begin, end = (max(0.0, t + media.start_time) for t in (begin, end))
    out = _output(
        ["ffprobe", "-v", "error", "-select_streams", "V:0",
         "-read_intervals", f"{begin:.6f}%{end:.6f}",
         "-show_entries", "packet=pts_time,flags", "-of", "csv=p=0", str(media.path)],
        f"无法读取 {media.path} 的关键帧",
    ).decode()
    rows = [line.split(",") for line in out.splitlines()]
    return [(float(r[0]) - media.start_time, "K" in r[1]) for r in rows if len(r) > 1 and r[0] != "N/A"]


def keyframe_before(media, time):
    """time 处或之前最近的关键帧（秒，从文件开头算起）。"""
    for lookback in (30, 300, time + media.start_time):
        times = [t for t, key in _packets(media, time - lookback, time + 1) if key and t <= time + 1e-6]
        if times:
            return max(times)
    return 0.0


def _entries(media, begin, end):
    """[begin, end]（秒，从文件开头算起）里可以接在别的画面后面的关键帧。

    开放 GOP 的关键帧不算：它的画面序号沿用前面的，接在别的画面后面时，播放器会把前后几帧排错。
    """
    codec = media.video["codec_name"]
    if codec not in ("h264", "hevc"):
        return [t for t, key in _packets(media, begin, end) if key]
    begin = max(0.0, begin)
    out = _output(
        ["ffmpeg", "-v", "error", "-copyts", "-ss", f"{begin:.6f}", "-t", f"{end - begin:.6f}",
         "-i", str(media.path), "-map", "0:V:0", "-c", "copy",
         "-bsf:v", f"filter_units=pass_types={'5' if codec == 'h264' else '16-20'}", "-f", "framecrc", "-"],
        f"无法读取 {media.path} 的关键帧").decode().splitlines()
    num, den = map(int, next(x for x in out if x.startswith("#tb")).split()[-1].split("/"))
    return [int(x.split(",")[2]) * num / den - media.start_time for x in out if x[0] != "#"]


def keyframes_around(media, time):
    """time 前后最近的、能从中间接入的关键帧：(正好或之前, 之后)，秒，从文件开头算起；没有则为 None。"""
    before = after = None
    for reach in (2, 30, 300):
        times = _entries(media, time - reach, time + reach)
        before = max((t for t in times if t <= time + 0.001), default=None)
        after = min((t for t in times if t > time + 0.001), default=None)
        if before is not None and (after is not None or time + reach >= media.duration):
            break
    return before, after


def clean_end(media, time):
    """在 time 处切断时，第一帧不要的画面的时间（秒，从文件开头算起）。

    B 帧要参考它后面的画面，切在中间会解码出错，所以可能提前一两帧。显示不到半帧的零头也不要。
    """
    num, den = map(int, media.video["avg_frame_rate"].split("/"))
    times = [t for t, _ in _packets(media, time - 2, time + 1)]
    following = min((t for t in times if t >= time - 0.5 * den / num), default=None)
    if following is None:
        return time
    for end in sorted({t for t in times if t <= following}, reverse=True):
        first = next(i for i, t in enumerate(times) if t >= end)
        if min(times[first:]) >= end:
            return end
    return time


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


def check_output(output, sources, overwrite=False, dry_run=False):
    """输出路径能不能写；sources 是素材，绝不能覆盖。"""
    if any(same_file(output, path) for path in sources):
        raise BootlegError("输出文件不能与素材相同")
    if output.exists() and not (overwrite or dry_run):
        raise BootlegError(f"输出文件已存在：{output}（加 -y 覆盖）")
    if not output.parent.is_dir():
        raise BootlegError(f"输出目录不存在：{output.parent}")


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
