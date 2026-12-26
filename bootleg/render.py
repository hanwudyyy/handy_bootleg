"""把工程渲染成一个文件：视频原样拼接，空档插入黑场或图片，音轨按时间线合成。"""

import math
import shlex
import shutil
import subprocess
import tempfile
from functools import lru_cache
from pathlib import Path

import numpy as np
from scipy.io import wavfile

from . import ffmpeg, levels, mp4, temp
from .compress import SPEED, Sound, Video, hardware, sound_for
from .ffmpeg import SEEK_MARGIN, BootlegError, frame_rate, rotation
from .lang import T
from .project import GAP, MICS, ORIGINALS, TRACK_NAMES, Level, look

SOUND_ONLY = {".wav": ("pcm",), ".flac": ("flac",), ".m4a": ("aac", "alac")}
FILL_SECONDS = 10  # 空档画面只编码这么长，更长的空档重复使用
FILL_ENCODERS = {
    "h264": ["libx264", "-preset", "veryfast", "-bf", "0"],
    "hevc": ["libx265", "-preset", "ultrafast", "-x265-params",
             "bframes=0:open-gop=0:log-level=none"],
    "prores": ["prores_ks"],
    "mjpeg": ["mjpeg", "-q:v", "3"],
}
CONVERT_ENCODERS = {  # 转换真实画面，画质优先
    **FILL_ENCODERS,
    "h264": ["libx264", "-preset", "fast", "-crf", "16", "-bf", "0"],
    "hevc": ["libx265", "-preset", "veryfast", "-crf", "16", "-x265-params",
             "bframes=0:open-gop=0:log-level=none"],
    "mjpeg": ["mjpeg", "-q:v", "2"],
}


def export(project, output, audio="mic1", attach=(), mix=None, fill=False, start=None, end=None,
           video=None, sound=None, fast=True, dry_run=False, overwrite=False, log=print, run=ffmpeg.run):
    """audio 为音轨名（original、mic1 等，见 project.TRACKS）或 mix；mix 是 {音轨: dB}；fill 用原声补录音空档。

    输出 .wav、.flac、.m4a 时只要声音；没有视频时画面用工程里设置的黑场或图片。
    video、sound 是重编码的设置（compress.Video、compress.Sound 的各项），不给就原样复制画面、无损保存声音。
    fast 是硬件编码以速度优先，重编码和转换规格时都用。
    """
    project.check()
    output = Path(output)
    sound_only = output.suffix.lower() in SOUND_ONLY
    video, sound = _compression(project, output, attach, video, sound)
    mix = _check_audio(project, audio, attach, mix)
    codec = None
    if not sound_only:
        target = video.media(_source(project)) if video else _source(project)
        codec = target.video["codec_name"]
        ffmpeg.check_container(output, codec, [])
    ffmpeg.check_output(output, [c.file for c in project.files], overwrite, dry_run)
    stop = min(end, project.end) if end is not None else project.end
    if (start or 0) >= stop:
        raise BootlegError(T("时间范围无效：起点必须早于终点，且在总长 {:.3f} 秒以内", project.end))

    with temp.Space(None if dry_run else output.parent) as tmp:
        cmd = ["ffmpeg", "-hide_banner", "-v", "error"]
        inputs, filters, maps, fills, listing = [], [], [], [], ""
        base, trimmed = start or 0.0, False
        if not sound_only:
            if video:
                entries, begin = _compress(project, video, target, base, stop, Path(tmp), dry_run, log, run, fast), base
            else:
                entries, fills, begin, trimmed = (_video_entries if project.videos else _picture_entries)(
                    project, base, stop, Path(tmp), dry_run, log, run, output.suffix.lower(), fast)
            listing = _concat_list(entries, stop, project.reference.file.resolve()
                                   if project.videos and not video else None)
            list_path = Path(tmp, "list.ffconcat")
            list_path.write_text(listing, encoding="utf-8")
            # 从关键帧前一点开始，避免取整误差跳过该关键帧
            base = begin - SEEK_MARGIN if trimmed else begin
            origin = 0.0 if dry_run else _concat_start(list_path)
            seek = base - entries[0][0] - origin
            if seek > 1e-6:
                inputs += ["-ss", f"{seek:.6f}"]
            elif seek < -1e-6:
                # 没有声音的文件以第一个关键帧为 0 秒，但相机文件开头可能还有更早显示的几帧，要移回来
                inputs += ["-itsoffset", f"{-seek:.6f}"]
            inputs += ["-f", "concat", "-safe", "0", "-i", str(list_path)]
            maps = ["-map", "0:V:0", "-c:v", "copy"]
        tracks = [audio, *attach] if project.tracks else []
        for n, track in enumerate(tracks):
            title = [f"-metadata:s:a:{n}", f"title={T(TRACK_NAMES.get(track, '混音'))}",
                     f"-disposition:a:{n}", "0" if n else "default"]
            if clip := _copied(project, track, output, sound, n):
                number, seek = inputs.count("-i"), clip.to_file(base)
                if "mpegts" in clip.media.format and (late := ffmpeg.audio_start(clip.media) - seek) > 0:
                    inputs += ["-itsoffset", f"{late:.6f}"]  # 只取声音时，ffmpeg 会把 0 秒改到声音的起点
                inputs += ["-ss", f"{seek:.6f}", "-i", str(clip.file)]
                maps += ["-map", f"{number}:a:0", f"-c:a:{n}", "copy", *title]
                if start:
                    maps += [f"-copypriorss:a:{n}", "0"]  # 丢弃起点之前的包；从头导出时开头那个包要留着
                continue
            chosen = _sound(project, track, output, sound, mix, fill)
            if track == "mix":
                _mix(project, mix, base, stop, fill, inputs, filters, f"out{n}", log)
            else:
                rate = int(project.clips(track)[0].media.audio[0]["sample_rate"])
                _track(project, track, base, stop, rate, fill, inputs, filters, f"out{n}")
                if not chosen.float:
                    _warn_overload(project, track, log)
            # 未处理的 16 bit 原声无需再加抖动。
            if (chosen.depth == 16 and chosen.codec != "aac" and track != "mix"
                    and _is_sixteen_bit(project, track, chosen.rate, fill)):
                label = f"out{n}"
            else:
                label = f"small{n}"
                filters.append(f"[out{n}]{chosen.filter(chosen.rate)}[{label}]")
            maps += ["-map", f"[{label}]", f"-c:a:{n}", *chosen.encoder(n)]
            if output.suffix.lower() == ".wav":
                maps += ["-rf64", "auto"]  # 超过 4 GB 时自动换用 RF64
            if not sound_only:
                maps += title
        cmd += inputs
        if filters:
            cmd += ["-filter_complex", ";".join(filters)]
        cmd += maps
        # H.265 的空档画面与原片解码参数不同：MKV 让每个关键帧自带参数，MP4/MOV 事后补登说明
        hevc_fill = codec == "hevc" and fills
        if hevc_fill and output.suffix.lower() == ".mkv":
            cmd += ["-bsf:v", "hevc_mp4toannexb"]
        if trimmed:
            cmd += ["-copypriorss", "0"]
        if output.suffix.lower() in (".mp4", ".mov"):
            # 不用 +faststart：写完后要把整个文件再搬一遍，几十 GB 的成片会长时间停在 100%
            if codec in ("h264", "hevc"):
                cmd += ["-tag:v", "avc1" if codec == "h264" else "hvc1"]
        cmd += ["-t", f"{stop - base:.6f}", "-y", str(output)]
        if dry_run:
            log(T("命令    {}", shlex.join(cmd)))
            if listing:
                log(T("拼接列表\n") + listing.rstrip())
            log(T("未生成文件（--dry-run）"))
            return output
        run(cmd, output, stop - base, T("合成"))
        if hevc_fill and output.suffix.lower() != ".mkv":
            try:
                mp4.add_descriptions(output, [(a - begin, b - begin, f) for a, b, f in fills])
            except BaseException:
                output.unlink(missing_ok=True)
                raise
    log(T("输出    {}", output))
    return output


def render_preview(project, folder, at=0.0, duration=30.0, audio="mic1", mix=None, fill=False,
                   log=print, run=ffmpeg.run):
    """渲染一小段到 folder 里，走的就是正式导出的流程；返回播放它的命令。"""
    _need_player()
    others = [t for t in project.tracks if t != audio]
    # 要转换规格的画面用原尺寸编码太慢，整段改用小画面
    small = any(s.clip in project.converted and s.start < at + duration and s.end > at for s in project.scenes())
    if small:
        log(T("预览    这一段有画面要转换规格，先用 720p 显示，导出时仍是原尺寸"))
    path = export(project, Path(folder, "preview.mkv"), audio, others, mix, fill,
                  start=at, end=at + duration, overwrite=True, run=run,
                  video={"codec": "h264", "rate": "high", "height": 720} if small else None,
                  log=lambda text: None if text.startswith(T("输出")) else log(text))
    names = " → ".join(T(TRACK_NAMES.get(t, "混音")) for t in [audio, *others])
    log(T("预览    按 a 切换音轨（{}），左右方向键快进快退，q 关闭", names))
    return ["ffplay", "-v", "error", "-nostats", "-autoexit", "-window_title", T("handy_bootleg 预览"),
            str(path)]


def _need_player():
    if not shutil.which("ffplay"):
        raise BootlegError(T("找不到 ffplay，请安装完整版 FFmpeg（macOS：brew install ffmpeg）"))


def render_check(project, folder, track=None, only=None, seconds=5.0, log=print):
    """检查对齐：开头、中间、结尾各取几秒，左耳原声、右耳录音；返回播放它的命令。

    track 是要听的机位，不给就用要导出的；only 是只听某个文件。
    """
    _need_player()
    if only:
        track = next((t for t in MICS if any(c is only for c in project.clips(t))), None)
    if track not in MICS:
        track = project.sound if project.sound in MICS else next((t for t in MICS if t in project.tracks), None)
    spots = [] if track is None else [
        (max(a, x), min(b, y), original) for original in ORIGINALS if original in project.tracks
        for x, y, _, camera in _pieces(project, original, 0.0, project.end, False) if camera
        for a, b, _, clip in _pieces(project, track, 0.0, project.end, False)
        if clip and min(b, y) - max(a, x) >= 1 and (only is None or only is clip or only is camera)]
    if not spots:
        raise BootlegError(T("{}没有与原声重叠的部分，无法试听对齐", only.file.name if only else T("录音")))
    spots.sort()
    total, windows = sum(b - a for a, b, _ in spots), []
    for share in (0.03, 0.5, 0.97):
        at = share * total
        for a, b, original in spots:
            if at < b - a:
                begin = max(a, min(a + at, b - seconds))
                windows.append((begin, min(b, begin + seconds), original))
                break
            at -= b - a
    windows = [w for i, w in enumerate(windows) if i == 0 or w[0] >= windows[i - 1][1]]  # 太短时不重复听

    inputs, filters = [], []
    for n, (a, b, original) in enumerate(windows):
        for name, source in (("left", original), ("right", track)):
            _track(project, source, a, b, 48000, False, inputs, filters, f"{name}{n}", mixing=True)
            filters.append(f"[{name}{n}]pan=mono|c0=0.5*c0+0.5*c1,aformat=sample_fmts=fltp:channel_layouts=mono[{name}ear{n}]")
        filters.append(f"[leftear{n}][rightear{n}]join=inputs=2:channel_layout=stereo[both{n}]")
    filters.append("".join(f"[both{n}]" for n in range(len(windows))) + f"concat=n={len(windows)}:v=0:a=1[out]")
    sound = np.frombuffer(ffmpeg._output(
        ["ffmpeg", "-v", "error", *inputs, "-filter_complex", ";".join(filters), "-map", "[out]", "-f", "f32le", "-"],
        T("无法准备要听的声音")), np.float32).reshape(-1, 2)
    parts, start = [], 0
    for a, b, _ in windows:
        part = sound[start:start + round((b - a) * 48000)]
        start += len(part)
        loud, peak = np.sqrt((part ** 2).mean(0)) + 1e-9, np.abs(part).max(0) + 1e-9
        parts += [part * np.minimum(0.1 / loud, 0.9 / peak), np.zeros((19200, 2), np.float32)]  # 两耳一样响
    path = Path(folder, "check.wav")
    wavfile.write(path, 48000, np.concatenate(parts[:-1]).astype(np.float32))
    log(T("试听    L 原声，R {}：{}", T(TRACK_NAMES[track]), T("、").join(clock(a) for a, *_ in windows)))
    return ["ffplay", "-v", "error", "-nostats", "-autoexit", "-showmode", "waves",
            "-window_title", T("handy_bootleg 对齐试听：L 原声，R 录音"), str(path)]


def check(project, track=None):
    with temp.Space(project.path.parent) as tmp:
        subprocess.run(render_check(project, tmp, track))


def preview(project, **options):
    with temp.Space(project.path.parent) as tmp:
        subprocess.run(render_preview(project, tmp, **options))


def describe(project, output, audio="mic1", attach=(), mix=None, fill=False, start=None, end=None,
             video=None, sound=None, fast=True):
    """导出前的摘要：[(项目, 内容)]。需要先测量过电平。"""
    project.check()
    mix = _check_audio(project, audio, attach, mix)
    start, stop = start or 0.0, min(end or project.end, project.end)
    if start >= stop:
        raise BootlegError(T("时间范围无效：起点必须早于终点，且在总长 {:.3f} 秒以内", project.end))
    sound_only = Path(output).suffix.lower() in SOUND_ONLY
    size, before, extra = sizes(project, output, audio, attach, mix, fill, start, stop, video, sound)
    video, sound = _compression(project, Path(output), attach, video, sound)
    stream = (video.media(_source(project)) if video else _source(project)).video
    count, converted, lanes = 0, [], {}
    for scene in () if sound_only else project.scenes():
        clip, used = scene.clip, min(stop, scene.end) - max(start, scene.start)
        if used > 0:
            count += 1
            lanes[scene.video] = lanes.get(scene.video, 0.0) + used
            if clip in project.converted:
                converted.append(used)
    gaps = [(min(b, stop) - max(a, start), p) for a, b, p in project.visuals() if a < stop and b > start]
    pictures = {T("图片") if p else T("黑场") for _, p in gaps}
    shape = f"{stream['codec_name']} {stream['width']}x{stream['height']}"
    if sound_only:
        scene = [(T("输出"), T("只要声音，{}", Path(output).suffix.lower()[1:]))]
    elif not project.videos:
        images = len({p for _, p in gaps if p})
        scene = [(T("画面"), T("、").join(x for x in (T("{} 张图片", images) if images else "",
                                              T("黑场") if T("黑场") in pictures else "") if x) + T("，{}", shape))]
    if stream["codec_name"] not in FILL_ENCODERS:
        pictures = {T("停在上一帧")}
    if project.videos and not sound_only:
        scene = [(T("画面"), T("{} 段，{}，", count, shape) + (
                     T("约 {:g} Mbps，全部重新编码", video.mbps(stream)) if video else
                     T("{} 段规格不同需转换（{}），其余不重编码", len(converted), clock(sum(converted)))
                     if converted else T("不重编码"))),
                 (T("空档"), T("{} 个，共 {}，{}", len(gaps), clock(sum(g for g, _ in gaps)), T("、").join(sorted(pictures)))
                  if gaps else T("无"))]
        if len(project.lanes) > 1:
            scene.insert(1, (T("来源"), T("，").join(T("视频{} {}", n, clock(t)) for n, t in sorted(lanes.items()))))
        if video:
            scene.insert(1, (T("用时"), T("大约 {}，视电脑而定", clock(encode_time(project, start, stop, video, fast)))))
    sources = lambda track: list(mix) if track == "mix" else [track]
    if not project.tracks:
        return [(T("总长"), clock(stop - start)), *scene, (T("大小"), T("约 {}", show_size(size)))]
    peaks, names, encoding = [], [], []
    for n, track in enumerate((audio, *attach)):
        copied = _copied(project, track, Path(output), sound, n)
        chosen = _sound(project, track, output, sound, mix, fill)
        if not n and not copied:
            encoding.append((T("编码"), chosen.describe(chosen.rate)))
        names.append(T(TRACK_NAMES.get(track, "混音")) + (T("（主）") if attach and not n else T("（原样复制）") if copied else ""))
        if track == "mix":
            peak = _mix_peak(project, mix, lambda text: None)
            peak = min(peak, levels.TARGET_PEAK) if peak > 0 else peak
        else:
            peak = levels.peak_after(project, track)
        peaks.append(f"{T(TRACK_NAMES.get(track, '混音'))} {levels.signed(peak)} dB"
                     f"{'' if peak <= 0.05 or copied else T('（超过 0 dB，float 会保留）') if chosen.float else T('（会削顶）')}")
    silent = [f"{T(TRACK_NAMES[t])} {clock(missing)}" for t in sources(audio) if (missing := sum(
        b - a for a, b, _, clip in _pieces(project, t, start, stop, False) if clip is None)) >= 0.5]
    free = free_space(output) if output.parent.is_dir() else None
    return [
        (T("总长"), clock(stop - start)),
        *scene,
        (T("音轨"), T("、").join(names)),
        *encoding,
        (T("峰值"), T("，").join(peaks)),
        (T("无录音"), (T("，").join(silent) + (T("，用原声补上") if fill and audio not in ORIGINALS else T("，静音")))
         if silent else T("无")),
        (T("大小"), T("约 {}", show_size(size))
         + (T("（不重编码约 {}{}）", show_size(before), T("，不会变小") if size >= before else "") if video else "")
         + (T("，中间文件约 {}", show_size(extra)) if extra else "")
         + (T("，磁盘剩余 {}", show_size(free)) if free is not None else "")
         + (T("（空间不够）") if free is not None and free < size + extra else "")),
    ]


def realtime(project, video, fast=True):
    """按参考画面估算编码速度（倍实时）。"""
    source = _source(project)
    return 1 / _seconds(source.video, video.media(source).video, video, fast)


def _seconds(source, target, video, fast):
    """每秒画面的用时。以 M5 上的 4K 50p 为基准，解码按原片、编码按成片的像素量换算。"""
    pixels = lambda s: s["width"] * s["height"] * frame_rate(s)
    base = 3840 * 2160 * 50
    if not video.soft:
        return (pixels(source) + 2 * pixels(target)) / (3 * base * 1.28) * SPEED[True] / SPEED[fast]
    ten = target["pix_fmt"] != "yuv420p"
    speed = (0.30 if ten else 0.41) if video.codec == "h264" else (0.13 if ten else 0.16)
    # x265 8-bit 缩到 1080p 25p（编码量 1/8）实测 0.87 倍，由此分离解码用时。
    decode = (8 / 0.87 - 1 / 0.16) / 7
    return (pixels(source) * decode + pixels(target) * (1 / speed - decode)) / base


def encode_time(project, start, stop, video, fast=True):
    target = video.media(_source(project)).video
    return sum(max(0.0, min(stop, scene.end) - max(start, scene.start))
               * _seconds(scene.clip.media.video, target, video, fast) for scene in project.scenes())


def video_bitrate(clip):
    """只计画面；流没有标明码率时，用文件总码率扣除声音和附加数据。"""
    media = clip.media
    if rate := int(media.video.get("bit_rate", 0)):
        return rate
    other = sum(int(s.get("bit_rate", 0)) for s in media.streams if s is not media.video)
    return max(0, clip.file.stat().st_size * 8 / media.duration - other)


def free_space(output):
    """output 所在的盘还能用多少；要覆盖的旧文件会让出来。"""
    return shutil.disk_usage(output.parent).free + (output.stat().st_size if output.exists() else 0)


def sizes(project, output, audio="mic1", attach=(), mix=None, fill=False, start=None, end=None,
          video=None, sound=None, fast=True):
    """估算 (成片, 不重编码时的成片, 导出过程中的中间文件) 的字节数。"""
    start, stop = start or 0.0, min(end or project.end, project.end)
    video, sound = _compression(project, output, attach, video, sound)
    mix = _check_audio(project, audio, attach, mix)
    size = extra = 0.0
    if output.suffix.lower() not in SOUND_ONLY and project.videos:
        reference, scenes = project.reference.media.video, []
        for scene in project.scenes():
            if (used := min(stop, scene.end) - max(start, scene.start)) > 0:
                media = scene.clip.media
                part = video_bitrate(scene.clip) / 8 * used
                size += part
                scenes.append((scene, media.video, part))
        # 转换、截取、重新封装的画面要先写成中间文件；H.265 的 MKV 里参数不一致时，全部都要重新封装
        other = [s.get("extradata_hash") != reference.get("extradata_hash") for _, s, _ in scenes]
        every = reference["codec_name"] == "hevc" and output.suffix.lower() == ".mkv" and any(other)
        extra = sum(part for (scene, s, part), differs in zip(scenes, other)
                    if every or scene.clip in project.converted or not scene.whole
                    or s["time_base"] != reference["time_base"] or (differs and s["codec_name"] == "hevc"))
    before = size
    if video:
        size = extra = video.mbps(video.media(_source(project)).video) * 1e6 / 8 * (stop - start)

    def audio_size(track, saved, attached):
        if clip := _copied(project, track, output, saved, attached):
            if rate := int(clip.media.audio[0].get("bit_rate", 0)):
                return rate * (stop - start) / 8
        chosen = _sound(project, track, output, saved, mix, fill)
        return chosen.bits(chosen.rate) * (stop - start) / 8

    for n, track in enumerate((audio, *attach) if project.tracks else ()):
        original = audio_size(track, None, n)
        before += original
        size += audio_size(track, sound, n) if sound else original
    return size, before, extra


def clock(seconds):
    seconds = round(seconds)
    return f"{seconds // 3600}:{seconds // 60 % 60:02}:{seconds % 60:02}"


def show_size(count):
    return f"{count / 1e9:.1f} GB" if count >= 1e9 else f"{count / 1e6:.1f} MB"


def _check_audio(project, audio, attach, mix):
    if not project.tracks and audio == "original" and not attach and not mix:
        return None
    for track in [t for t in (audio, *attach, *(mix or {})) if t != "mix"]:
        if track not in project.tracks:
            raise BootlegError(T("工程里没有音轨 {}（现有：{}）", track, T("、").join(project.tracks)))
    if "mix" in attach or audio in attach or len(set(attach)) < len(attach):
        raise BootlegError(T("附带的音轨不能是 mix，也不能重复"))
    if audio != "mix":
        if mix:
            raise BootlegError(T("--mix 需要与 --audio mix 一起使用"))
        return None
    mix = mix or {t: 0.0 for t in project.tracks if t not in ORIGINALS}
    if len(mix) < 2:
        raise BootlegError(T("混音至少需要两条音轨，例如 --mix mic1=0 original=-6"))
    return mix


def _compression(project, output, attach, video, sound):
    """检查重编码的设置与输出格式是否相配，返回 (Video 或 None, Sound 或 None)。"""
    ext = output.suffix.lower()
    video, sound = Video(**video) if video else None, Sound(**sound) if sound else None
    if ext in SOUND_ONLY:
        if attach:
            raise BootlegError(T("{} 只能放一条音轨，不能附带其他音轨", ext[1:]))
        if not project.tracks:
            raise BootlegError(T("工程里没有音轨"))
        if sound and sound.codec not in SOUND_ONLY[ext]:
            raise BootlegError(T("仅音频请将 PCM 保存为 .wav，FLAC 保存为 .flac，ALAC 或 AAC 保存为 .m4a"))
        return None, sound
    if video and not project.videos and video.codec != "h264":
        raise BootlegError(T("图片画面只能使用 H.264"))
    return video, sound


# ---- 视频 ----


def _compress(project, video, target, start, stop, tmp, dry_run, log, run, fast):
    """重编码：把 [start, stop) 的每一段画面、空档都编码成 target 的规格，返回 entries。"""
    parts = [(max(s.start, start), min(s.end, stop), s.clip, None) for s in project.scenes()]
    parts += [(max(a, start), min(b, stop), None, picture) for a, b, picture in project.visuals()]
    parts = sorted((p for p in parts if p[1] - p[0] > 0.001), key=lambda p: p[0])
    encoder, fps, entries = video.encoder(target.video, fast), frame_rate(target.video), []
    log(T("重编码  画面 {} {}x{}，约 {:g} Mbps",
          target.video["codec_name"], target.video["width"], target.video["height"], video.mbps(target.video)))
    for n, (a, b, clip, picture) in enumerate(parts, 1):
        # 所有边界在同一条成片时间线上取整，避免每段各自舍入而多一帧或少一帧。
        first, last = round((a - start) * fps), round((b - start) * fps)
        frames = last - first
        if frames <= 0:
            continue
        zero = start + first / fps
        step, path = T("压缩 {}/{}", n, len(parts)), tmp / f"part{n}.mp4"
        if clip:
            if not dry_run:
                _convert(clip, target, a - clip.zero, frames / fps, path, run, encoder, f"{step} {clip.file.name}")
            entries.append((zero, path))
            continue
        if picture and not picture.is_file():
            raise BootlegError(T("找不到空档图片：{}", picture))
        log(T("空档    {} 起（{:.1f} 秒）：{}", clock(a), b - a, picture.name if picture else T("黑场")))
        size = round(FILL_SECONDS * fps)
        for offset in range(0, frames, size):
            count = min(size, frames - offset)
            path = tmp / f"part{n}-{count}.mp4"
            if not dry_run and not path.exists():
                _encode_fill(target, picture, count, path, run, T("{} 空档", step), encoder=encoder)
            entries.append((zero + offset / fps, path))
    if not entries:
        raise BootlegError(T("这个时间范围里没有画面"))
    return entries


def _video_entries(project, start, stop, tmp, dry_run, log, run, suffix, fast):
    """返回 (entries, fills, 实际起点, 是否从中间切入)。

    entries 是 [(该文件 0 秒在时间线上的位置, 路径)]。H.265 各处解码参数可能不同，fills 列出
    与 reference 不同的部分：[(开始, 结束, 带编码说明的 MP4)]。
    """
    reference = project.reference
    hevc = reference.media.video["codec_name"] == "hevc"
    entries, fills, begin, trimmed = [], [], None, False
    pieces = []  # H.265 用：(entries 里的编号, 开始, 结束, 解码参数)
    previous_end = None
    gap_number = 0
    for n, scene in enumerate(project.scenes()):
        clip, first, last = scene.clip, scene.start, scene.end
        if previous_end is not None and first - previous_end >= GAP:
            gap_number += 1
            a, b = max(previous_end, start), min(first, stop)
            if b > a and begin is None and reference.media.video["codec_name"] not in ("h264", "prores", "mjpeg"):
                log(T("注意    起点落在画面空档里，这种编码只能从下一段画面开始"))
            elif b > a:
                more, description = _gap_entries(project, gap_number, a, b, tmp, dry_run, log, run)
                entries += more
                if more:
                    fills.append((a, b, description))
                    begin = a if begin is None else begin
        previous_end = last
        if last <= start or first >= stop:
            continue
        a, b = max(first, start), min(last, stop)
        if clip in project.converted:
            log(T("转换    {}：{}（{}）", clip.file.name, difference(clip, reference), clock(b - a)))
            path = tmp / f"clip{n}{reference.file.suffix}"
            if not dry_run:
                _convert(clip, reference.media, a - clip.zero, b - a, path, run,
                         _convert_encoder(reference.media.video, fast))
            begin = a if begin is None else begin
            pieces.append((len(entries), a, b, path))
            entries.append((a, path))
            continue
        if not scene.whole:
            # 只用到文件的一部分：先把这部分画面原样取出来，拼接时才不会带进多余的画面
            head = tail = clip.to_file(first) if first > clip.position else clip.frames[0]
            if begin is None and start > first:
                head = max(head, ffmpeg.keyframe_before(clip.media, head + start - first))
                log(T("起点    {:.3f} 秒（指定 {:.3f} 秒，已退到前一个关键帧）", first + head - tail, start))
            first, tail = first + head - tail, tail + b - first
            path = tmp / f"clip{n}{reference.file.suffix}"
            if not dry_run:
                # 成片到此为止时多取一点，由最后的合成来截断
                _extract(clip, reference.media.video, head, tail + 1 if b < last else tail, path, run)
            begin = first if begin is None else begin
            pieces.append((len(entries), first, b, clip.media.video.get("extradata_hash")))
            entries.append((first, path))
            continue
        if begin is None:
            begin = first
            if start > first:
                key = ffmpeg.keyframe_before(clip.media, start - clip.zero)
                if key > clip.frames[0] + SEEK_MARGIN:
                    begin, trimmed = clip.zero + key, True
                log(T("起点    {:.3f} 秒（指定 {:.3f} 秒，已退到前一个关键帧）", begin, start))
        pieces.append((len(entries), a, b, clip.media.video.get("extradata_hash")))
        if clip.media.video["time_base"] == reference.media.video["time_base"]:
            entries.append((clip.zero, clip.file.resolve()))
        else:
            path = tmp / f"clip{n}{reference.file.suffix}"
            if not dry_run:
                _rewrap(clip.file, reference.media.video, path, run, b - first)
            entries.append((first, path))
    if begin is None or not entries:
        raise BootlegError(T("这个时间范围里没有画面"))
    if hevc:
        # 列表开头的参数总是 reference 的；与它不同的，每个关键帧要自带参数
        others = [p for p in pieces if p[3] != reference.media.video.get("extradata_hash")]
        # MKV 只能存一份参数，封装时会给每个关键帧都补上；原片的画面跨关键帧引用时会因此解错，
        # 只好让所有片段都自带参数，不再补
        every = suffix == ".mkv" and any(isinstance(p[3], str) for p in others)
        for index, a, b, parameters in pieces if every else others:
            time, source = entries[index]
            path, description = tmp / f"own{index}{reference.file.suffix}", tmp / f"own{index}.desc.mp4"
            if not dry_run:
                _rewrap(source, reference.media.video, path, run, b - a, parameters=True)
                ffmpeg._output(["ffmpeg", "-v", "error", "-i", str(source), "-map", "0:V:0", "-c", "copy",
                                "-tag:v", "hvc1", "-frames:v", "1", "-y", str(description)],
                               T("无法读取 {} 的编码参数", source))
                if source.parent == tmp:
                    source.unlink()
            # 重新封装后只剩画面，文件 0 秒就是第一帧
            clip = next((c for c in project.videos if c.file.resolve() == source), None)
            entries[index] = (clip.position if clip else time, path)
            fills.append((a, b, description))
        if every:
            fills = []
    return entries, sorted(fills, key=lambda f: f[0]), begin, trimmed


def difference(clip, reference):
    """一段视频与成片规格的差别，给人看。"""
    def parts(c):
        s = c.media.video
        turned = rotation(s) in (90, 270)
        size = T("{}x{} 竖拍", s['height'], s['width']) if turned else f"{s['width']}x{s['height']}"
        return s["codec_name"], size, s.get("pix_fmt"), T("旋转 {}°", rotation(s)), look(c)[5]
    pairs = [(a, b) for a, b in zip(parts(clip), parts(reference)) if a != b]
    if len(pairs) > 1 and parts(clip)[1] != parts(reference)[1]:  # 尺寸已经说明了方向
        pairs = [(a, b) for a, b in pairs if "°" not in a]
    return f"{' '.join(a for a, _ in pairs)} → {' '.join(b for _, b in pairs)}"


def _rewrap(source, stream, output, run, duration, parameters=False):
    """只取画面，原样重新封装成原片的时间基；parameters 为真时让每个关键帧自带解码参数。"""
    extra = []
    if parameters:
        extra = ["-bsf:v", "hevc_mp4toannexb"]
        if output.suffix.lower() in (".mp4", ".mov"):
            extra += ["-tag:v", "hev1"]
    run(["ffmpeg", "-v", "error", "-i", str(source), "-map", "0:V:0", "-c", "copy", *extra,
         *_timescale(stream, output), "-y", str(output)], output, duration, T("重新封装 {}", source.name))


def _extract(clip, stream, start, end, output, run):
    """原样取出 [start, end)（文件内时间，start 是关键帧）的画面，第一帧的时间为 0。"""
    offset, (num, den) = clip.media.start_time, map(int, clip.media.video["time_base"].split("/"))
    # 关键帧之后可能还有属于前一组的画面，结尾可能有还没轮到显示的画面，都不能带进来
    low, high = start + offset - 0.0005, ffmpeg.clean_end(clip.media, end) + offset - 0.0005
    zero = round((start + offset) * den / num)
    lead = max(0.0, start - 1)
    run(["ffmpeg", "-v", "error", "-copyts", "-ss", f"{lead:.6f}", "-t", f"{end - lead + 1:.6f}",
         "-i", str(clip.file), "-map", "0:V:0", "-c", "copy",
         "-bsf:v", f"noise=drop='lt(pts*tb\\,{low:.6f})+gte(pts*tb\\,{high:.6f})',"
                   f"setts=pts=PTS-{zero}:dts=DTS-{zero}",
         *_timescale(stream, output), "-y", str(output)], output, end - start, T("取出 {}", clip.file.name))


def _convert(clip, media, start, duration, output, run, encoder, step=None):
    """把一段视频的 [start, start + duration)（文件内时间）转换成 media 的规格。"""
    fps = frame_rate(media.video)
    here, there = (s.get("color_transfer") for s in (clip.media.video, media.video))
    color = ""
    if here != there and {here, there} & {"arib-std-b67", "smpte2084"}:  # HDR 与普通画面混用
        color = f":out_transfer={there or 'bt709'}:out_primaries={media.video.get('color_primaries', 'bt709')}"
    # TS 等文件跳转可能落在后面的关键帧，所以从前一个关键帧之前开始解码，再裁到准确的起点
    lead = start - max(0.0, ffmpeg.keyframe_before(clip.media, start) - 1)
    direct = "videotoolbox" in encoder[0] and _same_picture(clip.media.video, media.video)
    source = [*(["-hwaccel", "videotoolbox"] if "videotoolbox" in encoder[0] else []),
              *(["-hwaccel_output_format", "videotoolbox_vld"] if direct else []),
              *(["-ss", f"{start - lead:.6f}"] if start > lead else []), "-i", str(clip.file)]
    chain = (f"trim=start={max(0.0, lead - 0.001):.6f},setpts=PTS-{lead:.6f}/TB,"
             f"fps={media.video['avg_frame_rate']}:start_time=0,tpad=stop_mode=clone:stop=1,")
    chain += "setsar=1/1" if direct else "scale=iw*sar:ih,setsar=1,"
    cmd = _encoder(media, source, chain, output, encoder, 2, color, direct=direct)
    if direct and media.video.get("color_range") == "pc":  # 编码器从显存取帧时总标成普通范围，数据没变，只改标记
        cmd += ["-bsf:v", "hevc_metadata=video_full_range_flag=1"]
    run([*cmd, "-map", "0:V:0", "-frames:v", str(max(1, round(duration * fps))), "-y", str(output)],
        output, duration, step or T("转换 {}", clip.file.name))


def _same_picture(source, target):
    """10-bit 4:2:2 的画面只需重新编码，尺寸、方向、颜色都不变：解码出的帧可以留在显存里直接交给编码器。

    成片与经过内存处理的一样，索尼 4K 50p 快一成多，CPU 占用减半。4:2:0 的素材这样做反而更慢；
    显卡也能缩放，但画质不如 scale 滤镜，所以都不用。
    """
    def shape(s):
        sar = s.get("sample_aspect_ratio", "1:1")
        return (s["width"], s["height"], rotation(s), "1:1" if sar in ("0:1", "N/A") else sar,
                s.get("color_range", "tv"), *(s.get(k) for k in ("color_space", "color_primaries", "color_transfer")))
    here = shape(source)
    return (here == shape(target) and here[2:4] == (0, "1:1")
            and source.get("pix_fmt") == "yuv422p10le" and target["pix_fmt"] == "p210le")


def _convert_encoder(stream, fast=True):
    """转换真实画面用的编码器：能用硬件就用硬件，画质相近，4K 快十倍。"""
    codec, pixels = stream["codec_name"], stream["pix_fmt"]
    if hardware() and pixels in {"h264": ["yuv420p"], "hevc": ["yuv420p", "yuv420p10le"]}.get(codec, ()):
        return Video({"hevc": "h265"}.get(codec, codec), "high").encoder(stream, fast)
    return CONVERT_ENCODERS[codec]


def _source(project):
    """成片的画面规格；没有视频时是自己生成的画面。"""
    if project.videos:
        return project.reference.media
    if project.chosen_size == "photo":
        sizes = [_photo_size(p, p.stat().st_mtime) for *_, p in project.visuals() if p and p.is_file()]
        width, height = max(sizes, key=lambda s: s[0] * s[1], default=(1920, 1080))
    else:
        width, height = map(int, project.chosen_size.split("x"))
    return ffmpeg.Media(Path(T("画面.mp4")), "mp4", 0.0, 0.0, [{
        "codec_type": "video", "disposition": {"attached_pic": 0}, "codec_name": "h264",
        "width": width // 2 * 2, "height": height // 2 * 2, "avg_frame_rate": "25/1", "pix_fmt": "yuv420p",
        "time_base": "1/12800", "color_range": "tv", "color_space": "bt709",
        "color_primaries": "bt709", "color_transfer": "bt709"}])


def _still(picture, output):
    """转成 PNG：HEIC 是许多小块拼成的，GIF 等又不能循环读取，统一转一次才都能用；方向标记也一并生效。"""
    if output.exists():
        return output
    ffmpeg._output(["ffmpeg", "-v", "error", "-i", str(picture), "-frames:v", "1", "-update", "1",
                    "-compression_level", "1", "-y", str(output)], T("无法读取图片 {}", picture))
    return output


@lru_cache(maxsize=256)
def _photo_size(picture, modified):
    with tempfile.TemporaryDirectory(dir=temp.SYSTEM) as tmp:
        stream = ffmpeg.probe(_still(picture, Path(tmp, "still.png"))).video
    return stream["width"], stream["height"]


def _picture_entries(project, start, stop, tmp, dry_run, log, run, suffix, fast):
    """没有视频时，用黑场和图片排满 [start, stop)。返回值与 _video_entries 相同。"""
    fps, size = 25, FILL_SECONDS * 25
    entries, files, canvas = [], {}, _source(project)
    for number, (a, b, picture) in enumerate(project.visuals(), 1):
        first = round((max(a, start) - start) * fps)
        last = math.ceil((b - start) * fps) if b >= stop else round((b - start) * fps)
        last = min(last, math.ceil((stop - start) * fps))
        if last <= first:
            continue
        if picture and not picture.is_file():
            raise BootlegError(T("找不到图片：{}", picture))
        log(T("画面    {} 起：{}", clock(max(a, start)), picture.name if picture else T("黑场")))
        for offset in range(first, last, size):
            key = picture, min(size, last - offset)
            if key not in files:
                files[key] = tmp / f"picture{len(files)}.mp4"
                if not dry_run:
                    _encode_fill(canvas, *key, files[key], run, T("第 {} 段画面", number), FILL_SECONDS)
            entries.append((start + offset / fps, files[key]))
    return entries, [], start, False


def _concat_list(entries, stop, lead=None):
    """每个文件都要写时长（不会因此截断）；缺了任何一个，ffmpeg 就无法跳转，只能从头读起。"""
    lines = ["ffconcat version 1.0"]
    if lead and entries[0][1] != lead:
        # 解码参数、旋转标记都取自第一个文件，而它可能是临时生成的；先放一个不输出任何画面的原片
        lines += [_listed(lead), "outpoint -10", "duration 0"]
    for i, (zero, path) in enumerate(entries):
        lines.append(_listed(path))
        following = entries[i + 1][0] if i + 1 < len(entries) else stop
        lines.append(f"duration {following - zero:.6f}")
    return "\n".join(lines) + "\n"


def _listed(path):
    return "file '" + str(path).replace("'", "'\\''") + "'"


def _concat_start(list_path):
    """ffmpeg 会把输入里最早的时间戳当作 0；AAC 前导采样会让它早于第一帧，需要补偿。"""
    out = ffmpeg._output(
        ["ffprobe", "-v", "error", "-f", "concat", "-safe", "0", "-show_entries",
         "format=start_time", "-of", "csv=p=0", str(list_path)], T("无法读取拼接列表")).decode()
    return float(out.strip())


def _gap_entries(project, number, start, end, tmp, dry_run, log, run):
    """返回 (entries, 任一画面文件)。"""
    clip = project.reference
    stream = clip.media.video
    picture = project.gap_picture(number)
    if picture and not picture.is_file():
        raise BootlegError(T("找不到空档图片：{}", picture))
    label = T("第 {} 个空档（{:.1f} 秒）", number, end - start)
    if stream["codec_name"] not in FILL_ENCODERS:
        log(T("注意    {} 视频不支持插入画面，{}停在上一帧", stream["codec_name"], label))
        # 没有画面条目时，上一段的 duration 会自然延长到下一段
        return [], None
    fps = frame_rate(stream)
    # 末尾留 4 帧空，给下一段 B 帧的解码时间戳让位；期间停在填充画面上，看不出来
    frames = int((end - start) * fps) - 4
    if frames < 1:
        return [], None
    log(T("空档    {}：{}", label, picture.name if picture else T("黑场")))
    size = max(1, round(FILL_SECONDS * fps))
    entries, files, description = [], {}, None
    for offset in range(0, frames, size):
        count = min(size, frames - offset)
        if count not in files:
            files[count] = tmp / f"gap{number}-{count}{clip.file.suffix}"
            description = files[count]
            if stream["codec_name"] == "hevc":
                description = files[count].with_suffix(".desc.mp4")
            if not dry_run:
                _encode_fill(clip.media, picture, count, description, run, T("空档 {} 的画面", number))
                if description != files[count]:  # 再做一份关键帧自带参数的，用来拼接
                    tag = ["-tag:v", "hev1"] if clip.file.suffix.lower() in (".mp4", ".mov") else []
                    ffmpeg._output(
                        ["ffmpeg", "-v", "error", "-i", str(description), "-c", "copy",
                         "-bsf:v", "hevc_mp4toannexb", *tag, *_timescale(stream, files[count]),
                         "-y", str(files[count])], T("无法生成空档画面"))
        entries.append((start + offset / fps, files[count]))
    return entries, description


def _encode_fill(media, picture, frames, output, run, step, keyframe=2, encoder=None):
    """编码一段与原片规格相同的黑场或图片，每 keyframe 秒一个关键帧。"""
    s, repeat = media.video, ""
    if picture:
        still = output.with_name(f"still-{hash(picture)}.png")  # 同一张图只转一次
        source, chain = ["-i", str(_still(picture, still))], ""
        # 缩放好之后再重复，大照片只解码、缩放一次
        fps = s["avg_frame_rate"]
        repeat = f",loop=loop=-1:size=1,settb=AVTB,setpts=N/({fps})/TB,fps={fps}"
    else:
        source = ["-f", "lavfi", "-i", f"color=black:s={s['width']}x{s['height']}:r={s['avg_frame_rate']}"]
        chain = None
    cmd = _encoder(media, source, chain, output, encoder or FILL_ENCODERS[s["codec_name"]], keyframe,
                   after=repeat)
    run([*cmd, "-frames:v", str(frames), "-y", str(output)], output, frames / frame_rate(s), step)


def _encoder(media, source, chain, output, encoder, keyframe, color="", after="", direct=False):
    """把 source 编码成 media 规格的命令（不含输出文件）。

    chain 是先做的滤镜，为 None 时画幅已经一致；after 是最后做的滤镜；direct 为真时只用 chain。
    """
    s = media.video
    width, height = s["width"], s["height"]
    sar = s.get("sample_aspect_ratio", "1:1")
    num, den = map(int, sar.split(":"))
    if not num or not den:
        sar, num, den = "1:1", 1, 1
    if chain is not None and not direct:
        # 先按观看时的画幅排好，再反向旋转、压回存储尺寸
        turned = rotation(s)
        w, h = round(width * num / den), height
        if turned in (90, 270):
            w, h = h, w
        turn = {0: "", 90: "transpose=clock,", 180: "hflip,vflip,", 270: "transpose=cclock,"}
        chain += (f"scale={w}:{h}:force_original_aspect_ratio=decrease,"
                  f"pad={w}:{h}:-1:-1:black,{turn.get(turned, '')}")
    matrix = {"bt709": "bt709", "bt2020nc": "bt2020", "smpte170m": "smpte170m"}.get(
        s.get("color_space"))
    if not direct:
        chain = (chain or "") + f"scale={width}:{height}:out_range={'pc' if s.get('color_range') == 'pc' else 'tv'}"
        chain += (f":out_color_matrix={matrix}" if matrix else "") + color
        chain += f",setsar={sar.replace(':', '/')},format={s['pix_fmt']}{after}"
    cmd = ["ffmpeg", "-v", "error", *source, "-vf", chain,
           "-c:v", *encoder, "-g", str(max(1, round(frame_rate(s) * keyframe)))]
    for option, key in (("-color_range", "color_range"), ("-color_primaries", "color_primaries"),
                        ("-color_trc", "color_transfer"), ("-colorspace", "color_space")):
        if s.get(key) not in (None, "unknown", "reserved"):
            cmd += [option, s[key]]
    cmd += _timescale(s, output)
    if s["codec_name"] == "hevc":
        cmd += ["-tag:v", "hvc1"]
    return cmd


def _timescale(stream, output):
    if output.suffix.lower() not in (".mp4", ".mov", ".m4v"):
        return []
    return ["-video_track_timescale", stream["time_base"].split("/")[1]]


# ---- 音频 ----


def _pieces(project, track, start, stop, fill):
    """把 [start, stop) 切成 [(开始, 结束, 音轨, 文件)]；没有录音的部分文件为 None。

    fill 为真时用原声补上：依次用视频1、视频2……的（内部以列表传递还没试过的）。
    """
    out, cursor = [], start
    if fill is True:
        fill = [] if track in ORIGINALS else [t for t in project.tracks if t in ORIGINALS]

    def gap(a, b):
        if b - a < 1e-6:
            return
        if fill:
            out.extend(_pieces(project, fill[0], a, b, fill[1:]))
        else:
            out.append((a, b, track, None))

    for clip in project.clips(track):
        stream = clip.media.audio[0]
        begin = ffmpeg.audio_start(clip.media)
        finish = begin + float(stream["duration"]) if "duration" in stream else clip.media.duration
        a = max(cursor, clip.to_timeline(begin))
        if a - cursor < 1e-5:  # 无缝衔接的文件只差取整误差，不能夹进静音
            a = cursor
        b = min(stop, clip.to_timeline(finish))
        if b - a < 0.001:
            continue
        gap(cursor, a)
        out.append((a, b, track, clip))
        cursor = b
    gap(cursor, stop)
    return out


def _join(pieces):
    """把首尾相接的录音文件并成一段 [(开始, 结束, 音轨, [文件…])]，先拼接再重采样，接缝才没有痕迹。"""
    kind = lambda c: (c.drift, c.inverted, *(c.media.audio[0].get(k) for k in ("codec_name", "sample_rate", "channels")))
    out = []
    for a, b, source, clip in pieces:
        last = out[-1] if out else None
        if (clip and last and last[3] and last[1] == a and last[2] == source and source not in ORIGINALS
                and kind(clip) == kind(last[3][-1]) and clip.media.audio[0]["codec_name"] != "mp3"
                and abs(clip.to_file(a)) < 1e-5):
            out[-1] = (last[0], b, source, [*last[3], clip])
        else:
            out.append((a, b, source, [clip] if clip else []))
    return out


def _track(project, track, start, stop, rate, fill, inputs, filters, label, mixing=False):
    """为一条音轨添加输入和滤镜，输出为 [label]。所有拼接点都按整条音轨的采样序号取整。"""
    names = []
    # 混音时全部以相机的极性为准；单独输出时录音保持原样，补进来的原声跟着录音走
    reference = False if mixing else project.clips(track)[0].inverted
    for a, b, source, clips in _join(_pieces(project, track, start, stop, fill)):
        samples = round((b - start) * rate) - round((a - start) * rate)
        if samples < 1:
            continue
        name = f"{label}p{len(names)}"
        names.append(f"[{name}]")
        if not clips:
            filters.append(f"anullsrc=r={rate}:cl=stereo,atrim=end_sample={samples},"
                           f"aformat=sample_fmts=dblp[{name}]")
            continue
        clip, number = clips[0], inputs.count("-i")
        stream = clip.media.audio[0]
        level = project.levels[source]
        seek = max(0.0, clip.to_file(a))
        steps = []
        if stream["codec_name"] == "mp3":  # MP3 跳转不精确，从头解码再裁
            steps += [f"atrim=start={seek:.6f}", "asetpts=PTS-STARTPTS"]
        elif seek > 1e-6:
            inputs += ["-ss", f"{seek:.6f}"]
        for c in clips:
            inputs += ["-i", str(c.file)]
        if len(clips) > 1:
            steps.append(f"concat=n={len(clips)}:v=0:a=1")
        if source in ORIGINALS:
            steps.append("aresample=async=1:first_pts=0")
        if level.declip:
            steps.append(levels.DECLIP)
        steps += [levels.stereo_filter(stream["channels"]), "aformat=sample_fmts=dblp"]
        left, right = levels.channel_gains(level)
        if clip.inverted != reference and (mixing or source != track):
            left, right = -left, -right
        if left != 1 or right != 1:
            steps.append(f"pan=stereo|c0={left:.9f}*c0|c1={right:.9f}*c1")
        if int(stream["sample_rate"]) != rate:
            steps.append(f"aresample={rate}")
        steps.append(ffmpeg.audio_filter(rate, samples / rate, 1 - clip.drift))
        pads = "".join(f"[{number + i}:a:0]" for i in range(len(clips)))
        filters.append(f"{pads}{','.join(steps)}[{name}]")
    filters.append(f"{''.join(names)}concat=n={len(names)}:v=0:a=1[{label}]")


def _mix_rate(project, mix):
    return int(project.clips(next(iter(mix)))[0].media.audio[0]["sample_rate"])


def _mix(project, mix, start, stop, fill, inputs, filters, label, log):
    rate = _mix_rate(project, mix)
    names = []
    for track, gain in mix.items():
        name = f"{label}{track}"
        _track(project, track, start, stop, rate, fill, inputs, filters, name, mixing=True)
        filters.append(f"[{name}]volume={gain}dB:precision=double[{name}g]")
        names.append(f"[{name}g]")
    peak = _mix_peak(project, mix, log)
    lower = min(0.0, levels.TARGET_PEAK - peak) if peak > 0 else 0.0
    if lower:
        log(T("混音    相加后峰值可能到 {:+.1f} dB，整体拉低 {:.1f} dB", peak, -lower))
    filters.append(f"{''.join(names)}amix=inputs={len(names)}:normalize=0,"
                   f"volume={lower:.4f}dB:precision=double[{label}]")


def _mix_peak(project, mix, log):
    """用各音轨逐格峰值之和估计混音峰值（只会偏高），按整个工程计算，预览与导出才一致。"""
    count = max(1, int(project.end * levels.BINS_PER_SECOND))
    total = sum(levels.envelope(project, t, 0.0, project.end, count, log)[0] * 10 ** (g / 20)
                for t, g in mix.items())
    return levels.db(float(total.max()))


def _sound(project, track, output, sound, mix, fill):
    source = project.clips(next(iter(mix)) if track == "mix" else track)[0].media.audio[0]
    touched = track == "mix" or not _is_sixteen_bit(project, track, int(source["sample_rate"]), fill)
    return sound_for(vars(sound) if sound else {}, source, output.suffix.lower(), touched)


def _copied(project, track, output, sound, attached=True):
    """原声可复制时返回文件。主音轨只在单片未指定声音设置时复制。"""
    if output.suffix.lower() in SOUND_ONLY or (not attached and (not project.cut_only or sound)):
        return None
    if (track in ORIGINALS and len(project.videos) == 1 and project.levels[track] == Level()
            and (not sound or sound.float)):
        clip = project.clips(track)[0]
        allowed = ffmpeg.AUDIO_CODECS.get(output.suffix.lower())
        if not allowed or clip.media.audio[0]["codec_name"] in allowed:
            return clip
    return None


def _is_sixteen_bit(project, track, rate, fill):
    """全部来源都是 16 bit 且没有任何处理时，输出也用 16 bit。"""
    return not fill and project.levels[track] == Level() and all(
        c.media.audio[0]["codec_name"].startswith("pcm_s16") and not c.drift
        and int(c.media.audio[0]["sample_rate"]) == rate for c in project.clips(track))


def _warn_overload(project, track, log):
    """浮点录音和 AAC、MP3 解码后可以超过 0 dB，但导出为浮点以外的格式时会削掉。"""
    if project.levels[track] != Level() or any(
            c.media.audio[0]["sample_fmt"].startswith(("flt", "dbl")) for c in project.clips(track)):
        top = levels.peak_after(project, track, log)
        if top > 0:
            log(T("注意    {}峰值 {:+.1f} dB，超出部分会削顶；建议把 {} 的增益设为自动（level --gain auto）", T(TRACK_NAMES[track]), top, track))
