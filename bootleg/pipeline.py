"""命令行和界面共用的流程：导出工程、sync、cut。log 用来接收进度文字。"""

import shlex
from pathlib import Path

from . import align, ffmpeg, render
from .ffmpeg import SEEK_MARGIN, BootlegError


def export(project, output, overwrite=False, dry_run=False, log=print, run=ffmpeg.run, **options):
    """导出工程；options 来自 project.export_options()。只有一段视频时等于裁剪，声音画面都原样复制。"""
    if not project.cut_only:
        return render.export(project, output, dry_run=dry_run, overwrite=overwrite, log=log, run=run, **options)
    return cut(project.videos[0].file, output, options["start"], options["end"], dry_run, overwrite, log, run)


def summary(project, output, **options):
    """导出前的摘要：[(项目, 内容)]。"""
    if project.cut_only:
        return [("总长", render.clock(project.end)), ("处理", "只裁剪，画面和声音都原样复制")]
    return render.describe(project, output, **options)


def cut(video, output=None, start=None, end=None, dry_run=False, overwrite=False, log=print,
        run=ffmpeg.run):
    media = _open_video(video)
    if start is None and end is None:
        raise BootlegError("请填写要保留的开始或结束时间（--start、--end）")
    ext = media.path.suffix.lower()
    output = Path(output or default_output(
        media.path, "_cut", ext if ext in ffmpeg.VIDEO_CODECS else ".mkv"))
    ffmpeg.check_container(output, media.video["codec_name"],
                           [s["codec_name"] for s in media.audio])
    base, duration = _time_range(media, start, end, log)

    cmd = [*_input_args(media, base), "-map", "0:V:0", "-map", "0:a?", "-c", "copy"]
    return _finish(cmd, media, bool(start), duration, output, [media.path],
                   dry_run, overwrite, log, run)


def sync(video, audio, output=None, offset_ms=None, fix_drift=False, keep_original=False,
         start=None, end=None, force=False, dry_run=False, overwrite=False, log=print,
         run=ffmpeg.run, alignment=None):
    """alignment 是 analyze() 的结果；传入则不再重新比对。"""
    media = _open_video(video)
    external = ffmpeg.probe(audio)
    if not external.audio:
        raise BootlegError(f"{external.path} 中没有音轨")
    if keep_original and not media.audio:
        raise BootlegError("视频没有原声音轨，无法使用 --keep-original")
    if fix_drift and offset_ms is not None:
        raise BootlegError("--fix-drift 需要自动对齐，不能与 --offset 同时使用")
    output = Path(output or default_output(media.path, "_synced", ".mkv"))
    ffmpeg.check_container(output, media.video["codec_name"],
                           [media.audio[0]["codec_name"]] if keep_original else [])
    base, duration = _time_range(media, start, end, log)

    speed = 1.0
    if offset_ms is not None:
        offset = offset_ms / 1000
        log(f"偏移    {offset_ms:+.1f} ms（手动指定）")
    else:
        result = alignment or analyze(video, audio, log)
        if result.confidence == "低" and not force:
            raise BootlegError(
                f"置信度过低，已停止（计算出的偏移为 {result.offset * 1000:+.1f} ms，很可能不对）。"
                "请确认两个文件是同一场演出，或用 --offset 手动指定，或加 --force 强制继续"
            )
        offset = result.offset
        if fix_drift:
            # 录音时间 = t - offset(t) = (1 - drift) * t - intercept
            speed = 1 - result.drift
            offset = result.intercept / speed
        log(f"偏移    {offset * 1000:+.1f} ms（录音比视频{'晚' if offset > 0 else '早'}开始 "
            f"{abs(offset):.3f} 秒）")
        _report_drift(result, fix_drift, log)

    _report_coverage(offset, external.duration / speed, base, duration, log)

    ext = output.suffix.lower()
    source = external.audio[0]
    if ext == ".mp4" and source["codec_name"].startswith("pcm_f"):
        log("注意    32-bit float 录音在 .mp4 中会转为 24 bit，超过 0 dBFS 的部分会削波；.mkv 可完整保留")
    chain = ffmpeg.audio_filter(int(source["sample_rate"]), offset - base, duration, speed)
    cmd = [*_input_args(media, base), "-i", str(external.path),
           "-filter_complex", f"[1:a:0]{chain}[ext]", "-map", "0:V:0", "-map", "[ext]"]
    if keep_original:
        cmd += ["-map", "0:a:0", "-c:a:1", "copy", "-disposition:a:1", "0"]
    cmd += ["-c:v", "copy", *ffmpeg.audio_encoder(ext, source, speed != 1.0),
            "-disposition:a:0", "default"]
    return _finish(cmd, media, bool(start), duration, output, [media.path, external.path],
                   dry_run, overwrite, log, run)


def analyze(video, audio, log=print, on_progress=lambda fraction: None):
    """只比对音频，返回 align.Alignment。"""
    media, external = _open_video(video), ffmpeg.probe(audio)
    if not media.audio:
        raise BootlegError("视频没有原声音轨，无法自动对齐，请手动指定偏移（--offset）")
    log("分析    正在比对音频…")
    try:
        result = align.align(ffmpeg.decode_mono(media, align.RATE),
                             ffmpeg.decode_mono(external, align.RATE), on_progress)
    except align.AlignError as e:
        raise BootlegError(f"{e}。可以手动指定偏移（--offset）") from e
    log(f"置信度  {result.confidence}（{result.agreeing}/{result.windows} 个窗口一致）")
    return result


def _report_drift(result, fix_drift, log):
    total = abs(result.total_drift)
    text = f"漂移    {result.drift_ppm:+.1f} ppm，全程累计 {total * 1000:.1f} ms"
    if fix_drift:
        text += "，已修正"
    elif result.drift_matters:
        text += "，建议修正（--fix-drift）"
    log(text)


def _report_coverage(offset, audio_duration, base, duration, log):
    head = min(max(0.0, offset - base), duration)
    tail = min(max(0.0, base + duration - offset - audio_duration), duration)
    if head >= duration or tail >= duration:
        raise BootlegError("按这个偏移，录音与要导出的视频段落完全没有重叠")
    if head > 0.1:
        log(f"注意    录音没有覆盖视频开头 {head:.1f} 秒，这一段为静音")
    if tail > 0.1:
        log(f"注意    录音没有覆盖视频结尾 {tail:.1f} 秒，这一段为静音")


def _open_video(path):
    media = ffmpeg.probe(path)
    if media.video is None:
        raise BootlegError(f"{media.path} 中没有视频轨")
    return media


def default_output(video, suffix, ext):
    return video.with_name(video.stem + suffix + ext)


def _time_range(media, start, end, log):
    """返回 (实际起点, 时长)。起点会退到前一个关键帧。"""
    stop = min(end, media.duration) if end is not None else media.duration
    if (start or 0) >= stop:
        raise BootlegError(f"时间范围无效：起点必须早于终点，且在视频时长 {media.duration:.3f} 秒以内")
    if not start:
        # 从第一帧画面开始。原声可能早于画面几十毫秒；若仍从 0 算，MPEG-TS 的原声轨
        # 未被选用时 ffmpeg 会把时间零点改到第一帧，导致录音错位
        first = max(0.0, float(media.video.get("start_time", 0)) - media.start_time)
        return first, stop - first
    key = ffmpeg.keyframe_before(media, start)
    log(f"起点    {key:.3f} 秒（指定 {start:.3f} 秒，已退到前一个关键帧）")
    base = max(0.0, key - SEEK_MARGIN)
    return base, stop - base


def _input_args(media, base):
    cmd = ["ffmpeg", "-hide_banner", "-v", "error"]
    if base:
        cmd += ["-ss", f"{base:.6f}"]
    return cmd + ["-i", str(media.path)]


def _finish(cmd, media, trimmed, duration, output, inputs,
            dry_run, overwrite, log, run):
    if trimmed:
        cmd += ["-copypriorss", "0"]  # 丢弃关键帧之前的包
    if output.suffix.lower() in (".mp4", ".mov"):
        cmd += ["-movflags", "+faststart"]
        if media.video["codec_name"] == "hevc":
            cmd += ["-tag:v", "hvc1"]  # 否则 QuickTime 无法播放
    cmd += ["-t", f"{duration:.6f}", "-y", str(output)]

    ffmpeg.check_output(output, inputs, overwrite, dry_run)
    if dry_run:
        log(f"命令    {shlex.join(cmd)}")
        log("未生成文件（--dry-run）")
        return output
    run(cmd, output, duration)
    log(f"输出    {output}")
    return output
