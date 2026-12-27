"""电平：测量峰值、左右响度和爆音位置，计算自动增益与平衡。

测量结果会存起来，见 cache.py。
"""

import math
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from functools import lru_cache

import numpy as np

from . import cache, ffmpeg
from .ffmpeg import BootlegError, Cancelled
from .lang import T

TARGET_PEAK = -1.0  # dBFS
BINS_PER_SECOND = 100
CLIP_LEVEL = 0.988  # 约 -0.1 dBFS；连续 3 个采样停在这以上且几乎不变，视为削顶

# 修复滤镜对满刻度信号没有余量，先降 12 dB，修完再加回来
DECLIP = ("aformat=sample_fmts=dblp,volume=-12dB:precision=double,adeclip,"
          "volume=12dB:precision=double")


@dataclass
class Measure:
    start: float  # 音轨在文件内的起点（秒）
    rate: float  # 每秒多少格
    peaks: np.ndarray  # (格数, 2)，每格左右声道的峰值，线性
    clipped: np.ndarray  # (格数,)，这一格是否有削顶
    power: np.ndarray  # (2,)，左右声道的平方和


def stereo_filter(channels):
    if channels == 1:
        return "pan=stereo|c0=c0|c1=c0"
    return "aformat=channel_layouts=stereo"


@lru_cache(maxsize=32)
def _load(path):
    with np.load(path) as data:
        return Measure(float(data["start"]), float(data["rate"]), data["peaks"],
                       data["clipped"], data["power"])


def measure(project, clip, declip=False, log=print, on_progress=lambda fraction: None):
    saved = cache.path(project, [clip], declip, ".npz")
    if saved.exists():
        return _load(saved)
    log(T("测量    {}{}", clip.file.name, T("（含爆音修复，较慢）") if declip else ""))
    result = _measure(clip.media, declip, on_progress)
    cache.save(saved, lambda temp: np.savez(temp, **vars(result)))
    return result


def measure_all(project, log=print, on_progress=lambda fraction: None):
    """把工程需要的测量一次做完，之后调整电平、画波形都直接用缓存。"""
    jobs = {(c.file.resolve(), d): (c, d) for t in project.tracks for c in project.clips(t)
            for d in ((False, True) if project.levels[t].declip else (False,))}
    _measure_jobs(project, [*jobs.values()], log, on_progress)


def _measure_jobs(project, jobs, log, on_progress):
    ffmpeg.parallel(lambda job, report: measure(project, *job, log, report), jobs, on_progress)


@contextmanager
def measuring(project, log=print):
    """with 里做别的事时，在后台把全部文件的电平测好；里面出错或取消，测量也跟着停。"""
    stop = threading.Event()

    def check(fraction):
        if stop.is_set():
            raise Cancelled(T("已取消"))

    # 这时文件可能还没有位置，所以不按时间线，直接逐个文件测
    jobs = [(clip, False) for clip in project.files if clip.media.audio]
    with ThreadPoolExecutor(1) as pool:
        job = pool.submit(_measure_jobs, project, jobs, log, check)
        try:
            yield
        except BaseException:
            stop.set()
            raise
    if error := job.exception():
        log(T("注意    {}", error))  # 真正用到时会再测一次，那时再报错


def _measure(media, declip, on_progress):
    stream = media.audio[0]
    rate = int(stream["sample_rate"])
    size = max(1, round(rate / BINS_PER_SECOND))
    chain = ([DECLIP] if declip else []) + [stereo_filter(stream["channels"])]
    process = subprocess.Popen(
        ["ffmpeg", "-v", "error", "-i", str(media.path), "-map", "0:a:0",
         "-af", ",".join(chain), "-c:a", "pcm_f32le", "-f", "f32le", "-"],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    peaks, clipped, power = [], [], np.zeros(2)
    total = max(1.0, media.duration * rate / size)
    with process:
        while block := process.stdout.read(size * 8 * 2000):
            x = np.frombuffer(block[: len(block) // 8 * 8], np.float32).reshape(-1, 2)
            power += (x.astype(float) ** 2).sum(axis=0)
            loud = abs(x) >= CLIP_LEVEL
            flat = np.zeros(len(x), bool)
            still = abs(np.diff(x, axis=0)) < 1e-4
            flat[2:] = (loud[2:] & still[1:] & still[:-1]).any(axis=1)
            pad = -len(x) % size
            x = np.pad(abs(x), ((0, pad), (0, 0)))
            peaks.append(x.reshape(-1, size, 2).max(axis=1))
            clipped.append(np.pad(flat, (0, pad)).reshape(-1, size).any(axis=1))
            on_progress(min(1.0, 2000 * len(peaks) / total))
    if process.returncode or not peaks:
        raise BootlegError(T("无法测量 {} 的音频", media.path))
    return Measure(ffmpeg.audio_start(media), rate / size, np.concatenate(peaks),
                   np.concatenate(clipped), power)


def db(value):
    return 20 * math.log10(value) if value > 0 else -math.inf


def signed(value):
    """带正负号的 dB 文字，避免出现 -0.0。"""
    return f"{round(value, 1) + 0.0:+.1f}"


def channel_gains(level):
    """左右声道的线性增益。"""
    return np.array([10 ** ((level.gain + x) / 20) for x in (level.left, level.right)])


def summary(project, track, log=print):
    """整条音轨（全部文件合并）处理前的统计：峰值 dB、左减右 dB、各文件爆音时刻（时间线秒）。"""
    level = project.levels[track]
    results = [(c, measure(project, c, level.declip, log)) for c in project.clips(track)]
    peaks = np.max([m.peaks.max(axis=0) for _, m in results], axis=0)
    power = np.sum([m.power for _, m in results], axis=0)
    difference = db(math.sqrt(power[0])) - db(math.sqrt(power[1])) if power.all() else 0.0
    times = []
    for clip in project.clips(track):
        m = measure(project, clip, False, log)
        times += [clip.to_timeline(m.start + i / m.rate) for i in np.flatnonzero(m.clipped)]
    return peaks, difference, times


def clip_spots(times):
    """相距 1 秒以内的爆音合并成一处，返回每处的开始时间。"""
    return [t for i, t in enumerate(times) if i == 0 or t - times[i - 1] > 1]


def peak_after(project, track, log=print):
    """调整后的峰值（dB）。"""
    peaks = summary(project, track, log)[0]
    return db(float((peaks * channel_gains(project.levels[track])).max()))


def adjust(project, track, gain=None, balance=None, left=None, right=None, declip=None, log=print):
    """修改一条音轨的电平设置。所有文件共用同一组数值，接缝处不会忽大忽小。"""
    if not project.clips(track):
        raise BootlegError(T("工程里没有音轨 {}", track))
    if balance and (left is not None or right is not None):
        raise BootlegError(T("--balance 不能与 --left / --right 同时使用"))
    level = project.levels[track]
    if declip is not None:
        level.declip = declip
    if left is not None or right is not None or balance == "off":
        level.auto = [a for a in level.auto if a != "balance"]
        if balance == "off":
            level.left = level.right = 0.0
        level.left = level.left if left is None else left
        level.right = level.right if right is None else right
    if balance == "auto" and "balance" not in level.auto:
        level.auto.append("balance")
    if gain is not None:
        level.auto = [a for a in level.auto if a != "gain"] + (["gain"] if gain == "auto" else [])
        if gain != "auto":
            level.gain = gain
    # 修复会抬高峰值，平衡会改变声道峰值，所以自动项每次都按 修复 → 平衡 → 增益 重算
    if level.auto:
        peaks, difference, _ = summary(project, track, log)
        if "balance" in level.auto:
            level.left, level.right = min(0.0, -difference), min(0.0, difference)
        if "gain" in level.auto:
            level.gain = 0.0
            top = float((peaks * channel_gains(level)).max())
            if top > 0:
                level.gain = TARGET_PEAK - db(top)
    return level


def loudness(project, track, start, end, count, log=print):
    """时间线 [start, end) 分成 count 格，返回每格声音的大小，1 为这条音轨里响的段落；用来看出哪里是歌、哪里是间隙。"""
    out, top = np.zeros(count), 0.0
    edges = np.linspace(start, end, count + 1)
    for clip in project.clips(track):
        m = measure(project, clip, project.levels[track].declip, log)
        total = np.concatenate([[0.0], np.cumsum(m.peaks.max(axis=1), dtype=float)])
        second = max(1, round(m.rate))
        top = max(top, np.percentile(np.diff(total[::second]), 95) / second if len(total) > second else total[-1] / len(total))
        index = ((clip.to_file(edges) - m.start) * m.rate).astype(int)
        low, high = index[:-1].clip(0, len(m.peaks)), (index[1:] + 1).clip(0, len(m.peaks))
        some = high > low
        out[some] = np.maximum(out[some], (total[high] - total[low])[some] / (high - low)[some])
    return out / (top or 1.0)


def envelope(project, track, start, end, count, log=print):
    """时间线 [start, end) 分成 count 格，返回处理后的峰值 (count, 2) 和削顶标记 (count,)。"""
    level = project.levels[track]
    peaks, clipped = np.zeros((count, 2)), np.zeros(count, bool)
    edges = np.linspace(start, end, count + 1)
    for clip in project.clips(track):
        m = measure(project, clip, level.declip, log)
        raw = measure(project, clip, False, log)
        index = ((clip.to_file(edges) - m.start) * m.rate).astype(int)
        low, high = index[:-1].clip(0, len(m.peaks)), (index[1:] + 1).clip(0, len(m.peaks))
        # reduceat 取每对 [low, high) 内的最大值；末尾补一格，让 high 可以等于总长
        pairs, some = np.stack([low, high], 1).ravel(), high > low
        top = np.maximum.reduceat(np.pad(m.peaks, ((0, 1), (0, 0))), pairs)[::2]
        flat = np.logical_or.reduceat(np.pad(raw.clipped, (0, 1)), pairs)[::2]
        peaks[some] = np.maximum(peaks[some], top[some])
        clipped[some] |= flat[some]
    return peaks * channel_gains(level), clipped
