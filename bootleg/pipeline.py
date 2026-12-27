"""命令行和界面共用的流程：导出工程、sync、cut。log 用来接收进度文字。"""

import shlex
from contextlib import suppress
from pathlib import Path

from . import align, ffmpeg, render, temp
from .ffmpeg import SEEK_MARGIN, BootlegError
from .lang import T
from .project import Clip, Project, _stamp, solve


def _copy_all(project, output, options):
    return (project.cut_only and Path(output).suffix.lower() not in render.SOUND_ONLY
            and not options.get("video") and not options.get("sound"))


def export(project, output, overwrite=False, dry_run=False, log=print, run=ffmpeg.run, force=False, **options):
    """导出工程；options 来自 project.export_options()。单段视频且声画都原样复制时走裁剪流程。

    空间不够时不开始，除非 force。
    """
    if not dry_run and not force and (short := shortage(project, output, **options)):
        raise BootlegError(T("{}。确定要继续请加 --force", short))
    if not _copy_all(project, output, options):
        return render.export(project, output, dry_run=dry_run, overwrite=overwrite, log=log, run=run, **options)
    return cut(project.videos[0].file, output, options["start"], options["end"], dry_run, overwrite, log, run)


def export_picks(project, output, overwrite=False, dry_run=False, log=print, run=ffmpeg.run, force=False, **options):
    """每个选段导出成一个文件，放在与 output 同名的文件夹里；先检查完全部再开始。返回文件夹。"""
    project.check()
    files = project.pick_files(Path(output))
    folder, sources = files[0][1].parent, [c.file for c in project.files]
    ffmpeg.check_output(folder, sources, overwrite=folder.is_dir())
    for _, path in files if folder.is_dir() else ():
        ffmpeg.check_output(path, sources, overwrite, dry_run)
    if not dry_run and not force and (short := shortage(project, output, split=True, **options)):
        raise BootlegError(T("{}。确定要继续请加 --force", short))
    picks_summary(project, output, **options)

    created = not folder.exists()
    folder.mkdir(exist_ok=True)
    try:
        for i, (pick, path) in enumerate(files, 1):
            log(T("选段 {:02}/{:02} {}", i, len(files), path.name))
            numbered = lambda cmd, output, duration, step="": run(cmd, output, duration, f"{i}/{len(files)} {step}")
            export(project, path, overwrite, dry_run, log, numbered, force=True, **{**options, "start": pick.start, "end": pick.end})
    finally:
        if created:
            with suppress(OSError):
                folder.rmdir()  # 试运行，或第一个就没做成：不留空文件夹
    return folder


def picks_summary(project, output, **options):
    """逐段检查导出设置：[(文件名, 起止和时长)]。"""
    project.check()
    rows = []
    for pick, path in project.pick_files(Path(output)):
        summary(project, path, **{**options, "start": pick.start, "end": pick.end})
        rows.append((path.name, f"{_stamp(pick.start)} → {_stamp(pick.end)}  ({_stamp(pick.end - pick.start)})"))
    return rows


def picks_needs(project, output, **options):
    """成片全部保留，中间文件只需留出最大一段的空间。"""
    project.check()
    sizes = [needs(project, path, **{**options, "start": pick.start, "end": pick.end})
             for pick, path in project.pick_files(Path(output))]
    return sum(size for size, _ in sizes), max(extra for _, extra in sizes)


def needs(project, output, **options):
    """估算 (成片, 中间文件) 的字节数。"""
    project.check()
    if _copy_all(project, output, options):
        clip = project.videos[0]
        part = min(options["end"] or project.end, project.end) - (options["start"] or 0)
        rate = render.video_bitrate(clip) + sum(int(s.get("bit_rate", 0)) for s in clip.media.audio)
        return rate * max(0, part) / 8, 0
    size, _, extra = render.sizes(project, output, **options)
    return size, extra


def shortage(project, output, split=False, **options):
    """空间不够时返回说明，否则返回空文字；split 为每个选段一个文件。都是估算。"""
    output = Path(output)
    if not output.parent.is_dir():
        return ""  # 导出时会说明
    size, extra = (picks_needs if split else needs)(project, output, **options)
    free = render.free_space(output.with_suffix("") if split else output)
    if split:  # 要覆盖的旧文件会让出来
        free += sum(path.stat().st_size for _, path in project.pick_files(output) if path.is_file())
    return "" if size + extra <= free else (
        T("空间不够：大约需要 {}", render.show_size(size + extra))
        + (T("（其中中间文件 {}，用完就删）", render.show_size(extra)) if extra else "")
        + T("，磁盘只剩 {}", render.show_size(free)))


def summary(project, output, **options):
    """导出前的摘要：[(项目, 内容)]。"""
    if _copy_all(project, output, options):
        part = min(options["end"] or project.end, project.end) - (options["start"] or 0)
        if part <= 0:
            raise BootlegError(T("时间范围无效：起点必须早于终点，且在总长 {:.3f} 秒以内", project.end))
        return [(T("总长"), render.clock(part)), (T("处理"), T("只裁剪，画面和声音都原样复制"))]
    return render.describe(project, output, **options)


def cut(video, output=None, start=None, end=None, dry_run=False, overwrite=False, log=print,
        run=ffmpeg.run):
    media = ffmpeg.probe(video)
    if media.video is None:
        raise BootlegError(T("{} 中没有视频轨", media.path))
    if start is None and end is None:
        raise BootlegError(T("请填写要保留的开始或结束时间（--start、--end）"))
    ext = media.path.suffix.lower()
    output = Path(output or media.path.with_name(
        f"{media.path.stem}_cut{ext if ext in ffmpeg.VIDEO_CODECS else '.mkv'}"))
    ffmpeg.check_container(output, media.video["codec_name"],
                           [s["codec_name"] for s in media.audio])
    base, duration = _time_range(media, start, end, log)

    cmd = ["ffmpeg", "-hide_banner", "-v", "error"]
    if base:
        cmd += ["-ss", f"{base:.6f}"]
    cmd += ["-i", str(media.path), "-map", "0:V:0", "-map", "0:a?", "-c", "copy"]
    if start:
        cmd += ["-copypriorss", "0"]  # 丢弃关键帧之前的包
    if output.suffix.lower() in (".mp4", ".mov"):
        cmd += ["-movflags", "+faststart"]
        if media.video["codec_name"] == "hevc":
            cmd += ["-tag:v", "hvc1"]  # 否则 QuickTime 无法播放
    cmd += ["-t", f"{duration:.6f}", "-y", str(output)]

    ffmpeg.check_output(output, [media.path], overwrite, dry_run)
    if dry_run:
        log(T("命令    {}", shlex.join(cmd)))
        log(T("未生成文件（--dry-run）"))
        return output
    run(cmd, output, duration)
    log(T("输出    {}", output))
    return output


def _time_range(media, start, end, log):
    """返回 (实际起点, 时长)。起点会退到前一个关键帧。"""
    stop = min(end, media.duration) if end is not None else media.duration
    if (start or 0) >= stop:
        raise BootlegError(T("时间范围无效：起点必须早于终点，且在视频时长 {:.3f} 秒以内", media.duration))
    if not start:
        # 从第一帧画面开始，原声可能早几十毫秒
        first = max(0.0, float(media.video.get("start_time", 0)) - media.start_time)
        return first, stop - first
    key = ffmpeg.keyframe_before(media, start)
    log(T("起点    {:.3f} 秒（指定 {:.3f} 秒，已退到前一个关键帧）", key, start))
    base = max(0.0, key - SEEK_MARGIN)
    return base, stop - base


def sync(video, audio, output=None, offset_ms=None, fix_drift=False, keep_original=False,
         start=None, end=None, force=False, dry_run=False, overwrite=False, log=print,
         run=ffmpeg.run, adjust=lambda project: None):
    """一个视频配一个录音：相当于一个用完就丢的工程。

    漂移总会修正，fix_drift 只为兼容以前的命令。adjust 可以在比对之前改工程的导出设置。
    """
    video, audio = Clip(Path(video), 0.0), Clip(Path(audio))
    if video.media.video is None:
        raise BootlegError(T("{} 中没有视频轨", video.file))
    if not audio.media.audio:
        raise BootlegError(T("{} 中没有音轨", audio.file))
    if keep_original and not video.media.audio:
        raise BootlegError(T("视频没有原声音轨，无法使用 --keep-original"))
    if fix_drift and offset_ms is not None:
        raise BootlegError(T("--fix-drift 需要自动对齐，不能与 --offset 同时使用"))
    first = video.frames[0]  # 时间线从第一帧画面开始，命令行的时间从文件开头算起
    start, end = (None if t is None else max(0.0, t - first) for t in (start, end))

    with temp.Space(None if dry_run else Path(output or video.file).parent) as tmp:
        project = Project(Path(tmp, "sync.toml"), [video], [audio], [])
        project.export.attach = ["original"] if keep_original else []
        if output:
            project.follow_output(output)
        adjust(project)
        output = Path(output or video.file.with_name(f"{video.file.stem}_synced.{project.extension}"))

        if offset_ms is not None:
            audio.position = offset_ms / 1000 - first
            log(T("偏移    {:+.1f} ms（手动指定）", offset_ms))
        else:
            _align(video, audio, force, log)
        _report_coverage(audio, start or 0.0, min(project.end, end or project.end), log)
        options = {**project.export_options(), "start": start, "end": end}
        return export(project, output, overwrite, dry_run, log, run, force, **options)


def _align(video, audio, force, log):
    """比对声音，填写录音的位置和漂移；算法与工程相同。"""
    if not video.media.audio:
        raise BootlegError(T("视频没有原声音轨，无法自动对齐，请手动指定偏移（--offset）"))
    log(T("分析    正在比对音频…"))
    try:
        result = align.align(*ffmpeg.parallel(lambda clip, _: ffmpeg.decode_mono(clip.media, align.RATE),
                                              [video, audio], lambda fraction: None))
    except align.AlignError as e:
        raise BootlegError(T("{}。可以手动指定偏移（--offset）", e)) from e
    log(T("置信度  {}（{}/{} 个窗口一致）", T(result.confidence), result.agreeing, result.windows))
    if result.confidence == "低" and not force:
        raise BootlegError(
            T("置信度过低，已停止（计算出的偏移为 {:+.1f} ms，很可能不对）。请确认两个文件是同一场演出，"
              "或用 --offset 手动指定，或加 --force 强制继续", result.offset * 1000)
        )
    u, v = solve([video, audio], {0}, [(0, 1, [(t, t - offset) for t, offset in result.points])])
    offset = float(v[1])
    audio.position, audio.drift = offset - video.frames[0], float(1 - 1 / u[1])
    log(T("偏移    {:+.1f} ms（录音比视频{}开始 {:.3f} 秒）", offset * 1000, T("晚") if offset > 0 else T("早"), abs(offset)))
    if audio.drift:
        log(T("漂移    {:+.1f} ppm，全程累计 {:.1f} ms，已修正", audio.drift * 1e6,
              abs(audio.drift) * (result.end - result.start) * 1000))
    else:
        log(T("漂移    可以忽略，不需要修正"))


def _report_coverage(audio, start, end, log):
    if start >= end:
        return  # 时间范围无效，导出时会说明
    head = max(0.0, audio.position - start)
    tail = max(0.0, end - audio.to_timeline(audio.media.duration))
    if max(head, tail) >= end - start:
        raise BootlegError(T("按这个偏移，录音与要导出的视频段落完全没有重叠"))
    if head > 0.1:
        log(T("注意    录音没有覆盖视频开头 {:.1f} 秒，这一段为静音", head))
    if tail > 0.1:
        log(T("注意    录音没有覆盖视频结尾 {:.1f} 秒，这一段为静音", tail))
