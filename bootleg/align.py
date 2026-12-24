"""音频对齐：由 audalign 计算每个窗口的偏移，再汇总出整体偏移、漂移和置信度。

约定：offset 是外部录音的开头在视频时间轴上的位置（秒）。
正值 = 录音比视频晚开始，负值 = 录音先开始。
"""

import contextlib
import io
import math
import multiprocessing
import os
import signal
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor, wait
from dataclasses import dataclass
from itertools import combinations
from pathlib import Path

import numpy as np

RATE = 8000  # 分析用采样率，一个采样点 = 0.125 ms
COARSE_RATE = 4000

COARSE_WINDOWS = 8
COARSE_SECONDS = 60
COARSE_SPACING = 180  # 秒；长视频至少每隔这么久搜索一次，以免漏掉只覆盖一小段的录音
COARSE_ENOUGH = 4  # 这么多窗口认同即可结束粗搜
COARSE_TOLERANCE = 1.5  # 秒；长录像的漂移会让各窗口的粗略偏移略有差异

FINE_WINDOWS = 20
FINE_SECONDS = 20
FINE_MARGIN = 2.0  # 秒；在粗略偏移前后各搜索这么远
FINE_TOLERANCE = 0.003  # 秒；与拟合直线相差在此以内算一致
DRIFT_WARNING = 0.02  # 秒；全程累计漂移超过这个值就建议修正
PARALLEL_FROM = 600  # 秒；素材总长不到这么多就不必并行，启动进程也要时间
WORKERS = 4  # 再多也不会更快
MAX_DRIFT = 500e-6  # 超过 500 ppm 不可能是正常的时钟漂移


class AlignError(Exception):
    pass


@dataclass
class Alignment:
    """offset(t) = intercept + drift * t，t 为视频时间（秒）。"""

    intercept: float
    drift: float
    start: float  # 视频与录音重叠区间
    end: float
    points: list  # 结果一致的窗口：(视频时间, 该处的偏移)
    windows: int
    polarity: int = 1  # 1 相同，-1 相反，0 各频段不一致

    @property
    def agreeing(self):
        return len(self.points)

    def offset_at(self, t):
        return self.intercept + self.drift * t

    @property
    def offset(self):
        """不修正漂移时的最佳固定偏移：取重叠区间中点，让首尾误差最小。"""
        return self.offset_at((self.start + self.end) / 2)

    @property
    def total_drift(self):
        return self.drift * (self.end - self.start)

    @property
    def drift_ppm(self):
        return round(self.drift * 1e6, 1) + 0.0  # 加 0.0 避免显示成 -0.0

    @property
    def drift_matters(self):
        return abs(self.total_drift) > DRIFT_WARNING

    @property
    def confidence(self):
        if self.agreeing < max(3, 0.3 * self.windows):
            return "低"
        return "高" if self.agreeing >= 0.6 * self.windows else "中"


def align(video, audio, on_progress=lambda fraction: None):
    """video、audio 是 RATE 采样率的单声道 int16 数组。"""
    candidates = _coarse_offsets(video, audio, on_progress)
    if len(candidates) > 1:
        # 没有哪个偏移得到多个窗口认同（重叠很短时会这样），逐个快速验证后取最好的
        checks = [_fine(video, audio, c, 6, passes=1) for c in candidates]
        checks = [c for c in checks if c]
        if not checks:
            raise AlignError("视频与录音的重叠部分不足 5 秒，无法自动对齐")
        candidates = [max(checks, key=lambda c: c.agreeing).offset]
    result = _fine(video, audio, candidates[0], FINE_WINDOWS, 2, on_progress)
    if result is None:
        raise AlignError("视频与录音的重叠部分不足 5 秒，无法自动对齐")
    on_progress(1.0)
    return result


def align_all(samples, pairs, on_progress=lambda fraction: None):
    """比对 samples 里的多对录音，按 pairs 的顺序逐个给出 Alignment；重叠太短的给出 None。"""
    seconds = [len(samples[i]) / RATE for i in {i for pair in pairs for i in pair}]
    workers = 1
    if len(pairs) > 1 and sum(seconds) > PARALLEL_FROM:
        # 每小时录音大约占 1.4 GB 内存，合计不超过内存的三分之一
        memory = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 3
        workers = min(WORKERS, len(pairs), int(memory / (max(seconds) / 3600 * 1.4e9 + 0.3e9)))
    if workers < 2:
        for n, (i, j) in enumerate(pairs):
            yield _try(samples[i], samples[j], lambda fraction: on_progress((n + fraction) / len(pairs)))
        return

    context = multiprocessing.get_context("spawn")
    done = context.RawArray("d", len(pairs) + 1)  # 各对的进度；最后一格不为 0 表示取消
    with tempfile.TemporaryDirectory(prefix="bootleg-") as tmp:
        for i in {i for pair in pairs for i in pair}:
            np.save(Path(tmp, f"{i}.npy"), samples[i])  # 各进程共用同一份，不必各自复制
        with contextlib.redirect_stderr(sys.__stderr__):  # 界面换掉的 stderr 不能交给子进程
            pool = ProcessPoolExecutor(workers, context, _start, (tmp, done))
            jobs = [pool.submit(_job, n, i, j) for n, (i, j) in enumerate(pairs)]
        try:
            for job in jobs:
                while not job.done():
                    on_progress(sum(done[:-1]) / len(pairs))
                    wait([job], timeout=0.2)
                yield job.result()
        finally:
            done[-1] = 1
            pool.shutdown(cancel_futures=True)


def _try(video, audio, on_progress):
    try:
        return align(video, audio, on_progress)
    except AlignError:
        return None


def _start(folder, done):
    global _folder, _done
    _folder, _done = folder, done
    signal.signal(signal.SIGINT, signal.SIG_IGN)  # Ctrl+C 由主进程处理


def _job(n, i, j):
    def on_progress(fraction):
        _done[n] = fraction
        if _done[-1]:
            raise InterruptedError
    return _try(*(np.load(Path(_folder, f"{k}.npy"), mmap_mode="r") for k in (i, j)), on_progress)


def _fine(video, audio, coarse, windows, passes, on_progress=lambda fraction: None):
    """在粗略偏移附近逐窗口精确比对；重叠太短时返回 None。"""
    start = max(0.0, coarse)
    end = min(len(video) / RATE, coarse + len(audio) / RATE)
    length = min(FINE_SECONDS, (end - start) / 5)
    if length < 1:
        return None
    count = min(windows, int((end - start) / length))

    # 漂移会在窗口内部抹平相关峰，所以第二遍先按估出的漂移校正录音，再比对一次
    drift = 0.0
    for turn in range(passes):
        points = []
        for i, t in enumerate(np.linspace(start, end - length, count)):
            on_progress(0.5 + (turn + i / count) / 4)
            ref_start = max(0.0, t - coarse - FINE_MARGIN)
            ref = _slice(audio, ref_start, t - coarse + length + FINE_MARGIN)
            if drift:
                positions = np.arange(int(len(ref) / (1 - drift))) * (1 - drift)
                ref = np.interp(positions, np.arange(len(ref)), ref).astype(np.int16)
            found = _find(_slice(video, t, t + length), ref, RATE)
            if found is not None:
                middle = ref_start + (found + length / 2) * (1 - drift)
                points.append((t + length / 2, t + length / 2 - middle))
        intercept, drift, points = _fit_line(points)
    return Alignment(intercept, drift, start, end, points, count,
                     _polarity(video, audio, points, length))


def _polarity(video, audio, points, length):
    """逐频段比较相位。只有各频段都相反才是极性相反；声场和麦克风的差异常会只让部分频段相反。"""
    size = 4096
    window = np.hanning(size)
    frequency = np.fft.rfftfreq(size, 1 / RATE)
    cross, power = 0, [0, 0]
    for t, offset in points:
        begin = t - length / 2
        x = _slice(video, begin, begin + length)
        first = max(0, round((begin - offset) * RATE))
        y = audio[first:first + len(x)]
        # 两边按整数采样截取，剩下的零头在频域里补偿
        rest = first / RATE + offset - round(begin * RATE) / RATE
        ramp = np.exp(-2j * np.pi * frequency * rest)
        for i in range(0, min(len(x), len(y)) - size + 1, size):
            a, b = (np.fft.rfft(z[i:i + size] * window) for z in (x, y))
            cross = cross + b * ramp * a.conj()
            power = [power[0] + abs(a) ** 2, power[1] + abs(b) ** 2]
    signs = set()
    for low, high in ((40, 80), (80, 150), (150, 600), (600, 1200), (1200, 3000)):
        band = (frequency >= low) & (frequency < high)
        scale = np.sqrt(np.sum(power[0] * band) * np.sum(power[1] * band))
        same = np.sum(cross * band).real / scale if scale else 0.0
        if abs(same) > 0.1:  # 太弱说明这个频段两边不相关，不参与判断
            signs.add(1 if same > 0 else -1)
    return 0 if len(signs) > 1 else signs.pop() if signs else 1


def _coarse_offsets(video, audio, on_progress):
    """从较短的一方取若干窗口，在较长的一方里搜索，返回候选偏移。

    有多个窗口认同的偏移就只返回它；否则返回每个窗口各自的结果。
    """
    from scipy.signal import resample_poly

    step = RATE // COARSE_RATE
    video, audio = (
        resample_poly(x.astype(np.float32), 1, step).clip(-32768, 32767).astype(np.int16)
        for x in (video, audio)
    )
    # 反过来找的话，很短的录音可能正好落在两个窗口之间
    swap = len(audio) < len(video)
    short, long = (audio, video) if swap else (video, audio)
    duration = len(short) / COARSE_RATE
    length = min(COARSE_SECONDS, duration)
    most = max(1, math.ceil(2 * duration / length) - 1)
    count = min(most, max(COARSE_WINDOWS, int(duration / COARSE_SPACING)))
    starts = np.linspace(0, duration - length, count)
    # 跳着搜索，使前几个窗口就分布在全程；足够多的窗口认同后提前结束
    order = [i for k in range(4) for i in range(k, count, 4)]

    offsets = []
    for done, i in enumerate(order):
        on_progress(done / count / 2)
        t = starts[i]
        found = _find(_slice(short, t, t + length, COARSE_RATE), long, COARSE_RATE)
        if found is None:
            continue
        offsets.append(found - t if swap else t - found)
        group = [o for o in offsets if abs(o - offsets[-1]) <= COARSE_TOLERANCE]
        if len(group) >= COARSE_ENOUGH:
            return [float(np.median(group))]
    if not offsets:
        raise AlignError("找不到匹配的内容，音轨可能是静音")
    values = np.array(offsets)
    best = max((values[abs(values - o) <= COARSE_TOLERANCE] for o in values), key=len)
    return [float(np.median(best))] if len(best) > 1 else offsets


def _find(window, ref, rate):
    """调用 audalign，返回 window 的开头在 ref 中的位置（秒）。"""
    if not window.any() or not ref.any():
        return None

    import audalign
    from audalign.recognizers.correcognize import CorrelationRecognizer
    from scipy.io import wavfile

    recognizer = CorrelationRecognizer()
    recognizer.config.sample_rate = rate
    recognizer.config.filter_matches = 0.5  # 只保留强峰，否则长录音会产生上千万个候选

    with tempfile.TemporaryDirectory() as tmp:
        window_path, ref_path = Path(tmp, "window.wav"), Path(tmp, "ref.wav")
        wavfile.write(ref_path, rate, ref)
        # audalign 只认正的相关峰，而有些录音与相机的声音反相。它的得分是相对
        # 绝对值最大的峰，所以得分不到 1 就说明真正的峰是负的，反相后再找一次
        for samples in (window, -np.maximum(window, -32767)):
            wavfile.write(window_path, rate, samples)
            # audalign 会直接 print 过程信息
            with contextlib.redirect_stdout(io.StringIO()):
                result = audalign.recognize(
                    str(window_path), str(ref_path), recognizer=recognizer
                )
            if result and result["match_info"]["ref.wav"]["confidence"][0] > 0.999:
                return result["match_info"]["ref.wav"]["offset_seconds"][0]
    return None


def _slice(samples, start, end, rate=RATE):
    return samples[round(start * rate) : round(end * rate)]


def _fit_line(points):
    """找出最多窗口认同的直线，再只用这些窗口做最小二乘拟合。返回 (截距, 斜率, 这些窗口)。"""
    if len(points) < 2:
        return (points[0][1] if points else 0.0), 0.0, points

    t, y = np.array(points).T
    best = np.zeros(len(t), bool)
    for i, j in combinations(range(len(t)), 2):
        slope = (y[j] - y[i]) / (t[j] - t[i])
        if abs(slope) <= MAX_DRIFT:
            agree = abs(y[i] + slope * (t - t[i]) - y) <= FINE_TOLERANCE
            if agree.sum() > best.sum():
                best = agree
    if best.sum() < 2:
        return float(np.median(y)), 0.0, points[:1]
    drift, intercept = np.polyfit(t[best], y[best], 1)
    return float(intercept), float(drift), [p for p, ok in zip(points, best) if ok]
