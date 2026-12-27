"""命令行入口。"""

import argparse
import os
import shutil
import sys
from pathlib import Path

from rich.cells import cell_len, set_cell_size

from . import compress, ffmpeg, findings, lang, levels, pipeline, player, project, render, settings, wave
from .lang import T
from .windows import WINDOWS


def parse_time(text):
    try:
        return project.parse_time(text)
    except ffmpeg.BootlegError as e:
        raise argparse.ArgumentTypeError(str(e)) from None


def format_time(seconds):
    ms = round(seconds * 1000)
    return f"{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02}.{ms % 1000:03}"


def print_info(path):
    if Path(path).suffix.lower() == ".toml":
        return print_project(project.load(path))
    media = ffmpeg.probe(path)
    print(media.path)
    print(T("  容器  {}", media.format))
    print(T("  时长  {}", format_time(media.duration)))
    for s in media.streams:
        parts = [s.get("codec_name", T("未知编码"))]
        if s["codec_type"] == "video":
            parts += [f"{s['width']}x{s['height']}", s.get("pix_fmt", "")]
            num, den = map(int, s["avg_frame_rate"].split("/"))
            if num and den:
                parts.append(f"{num / den:.3f} fps")
            if s["disposition"]["attached_pic"]:
                parts.append(T("封面图"))
        elif s["codec_type"] == "audio":
            bits = int(s.get("bits_per_raw_sample") or s.get("bits_per_sample") or 0)
            parts += [f"{s['sample_rate']} Hz", T("{} 声道", s['channels'])]
            if bits:
                parts.append(f"{bits} bit")
        if s.get("bit_rate"):
            parts.append(f"{int(s['bit_rate']) // 1000} kb/s")
        print(f"  #{s['index']} {s['codec_type']:<8} " + ", ".join(p for p in parts if p))


def build_parser():
    parser = argparse.ArgumentParser(prog="bootleg", description=T("现场录播无重编码音视频同步与剪辑。不带参数运行可打开交互界面"))
    commands = parser.add_subparsers(dest="command", required=True)

    info = commands.add_parser("info", help=T("查看媒体轨道信息"))
    info.add_argument("files", nargs="+")

    output = argparse.ArgumentParser(add_help=False)
    output.add_argument("--start", type=parse_time, metavar="TIME", help=T("起始时间，以原视频为准"))
    output.add_argument("--end", type=parse_time, metavar="TIME", help=T("结束时间，以原视频为准"))
    output.add_argument("--dry-run", action="store_true", help=T("只计算并打印 ffmpeg 命令"))
    output.add_argument("-y", "--overwrite", action="store_true", help=T("覆盖已有输出文件"))

    cut = commands.add_parser("cut", parents=[output], help=T("按关键帧无损裁剪"))
    cut.add_argument("video")
    cut.add_argument("-o", "--output", help=T("输出路径（.mkv / .mp4 / .mov）"))

    sync = commands.add_parser("sync", parents=[output, _encoding()], help=T("对齐外部录音并合并，默认无损"))
    sync.add_argument("video")
    sync.add_argument("audio")
    sync.add_argument("-o", "--output", help=T("输出路径，默认 .mov；.wav、.flac、.m4a 只要声音"))
    sync.add_argument("--offset", type=float, metavar="MS", dest="offset_ms",
                      help=T("手动指定偏移（毫秒）；正值 = 录音比视频晚开始"))
    sync.add_argument("--fix-drift", action="store_true", help=T("漂移现在总会修正，保留这个参数只为兼容以前的命令"))
    sync.add_argument("--keep-original", action="store_true", help=T("保留原声为第二音轨"))
    sync.add_argument("--force", action="store_true", help=T("置信度低，或磁盘空间不够时仍然继续"))
    _add_project_commands(commands)
    return parser


def _gain(text):
    return text if text == "auto" else float(text)


def _mix_entry(text):
    track, _, gain = text.partition("=")
    if track not in project.TRACKS:
        raise argparse.ArgumentTypeError(T("未知音轨 {!r}", track))
    try:
        return track, float(gain or 0)
    except ValueError:
        raise argparse.ArgumentTypeError(T("无效增益 {!r}，格式如 mic2=-3", text)) from None


def _add_project_commands(commands):
    new = commands.add_parser("new", help=T("对齐全部文件并建立工程"))
    new.add_argument("project", help=T("工程文件，如 show.toml"))
    new.add_argument("files", nargs="*", metavar="FILE", help=T("全部视频和录音，自动判断是第几路视频、第几个机位"))
    new.add_argument("--video", nargs="+", default=[], metavar="FILE", help=T("不用自动判断时，直接指定各段视频"))
    new.add_argument("--mic1", nargs="+", default=[], metavar="FILE", help=T("直接指定机位1 的录音文件"))
    new.add_argument("--mic2", nargs="+", default=[], metavar="FILE", help=T("机位2 的录音文件；还有 --mic3、--mic4"))
    new.add_argument("--video2", nargs="+", default=[], metavar="FILE",
                     help=T("另一台相机同时拍的视频；还有 --video3、--video4"))
    for name in ("mic3", "mic4", "video3", "video4"):
        new.add_argument(f"--{name}", nargs="+", default=[], help=argparse.SUPPRESS)
    new.add_argument("-y", "--overwrite", action="store_true", help=T("覆盖已有工程"))

    add = commands.add_parser("add", help=T("工程：添加文件并重新对齐"))
    add.add_argument("project")
    add.add_argument("files", nargs="+", metavar="FILE")

    clip = commands.add_parser("clip", help=T("工程：改一个文件的归属、位置，或移出工程"))
    clip.add_argument("project")
    clip.add_argument("file", metavar="FILE", help=T("文件名，可以不写扩展名"))
    clip.add_argument("--track", choices=["video1", *project.VIDEOS[1:], *project.MICS],
                      help=T("属于第几路视频、第几个机位"))
    clip.add_argument("--position", type=_position, metavar="TIME",
                      help=T("在时间线上的位置；早于开头的写成 --position=-0:05"))
    clip.add_argument("--remove", action="store_true", help=T("移出工程，不删除文件"))

    show = commands.add_parser("show", help=T("工程：查看时间线、空档、电平和爆音"))
    show.add_argument("project")

    draw = commands.add_parser("wave", help=T("工程：在终端里看波形"))
    draw.add_argument("project")
    draw.add_argument("--track", choices=project.TRACKS, help=T("默认显示全部音轨"))
    draw.add_argument("--start", type=parse_time, metavar="TIME")
    draw.add_argument("--end", type=parse_time, metavar="TIME")

    level = commands.add_parser("level", help=T("工程：调整一条音轨的电平与左右平衡"))
    level.add_argument("project")
    level.add_argument("track", choices=project.TRACKS)
    level.add_argument("--gain", type=_gain, metavar="DB|auto", help=T("整轨增益；auto 把最高峰值调到 -1 dB"))
    level.add_argument("--balance", choices=["auto", "off"], help=T("auto 按平均响度降低较响的一侧"))
    level.add_argument("--left", type=float, metavar="DB", help=T("左声道增减"))
    level.add_argument("--right", type=float, metavar="DB", help=T("右声道增减"))
    level.add_argument("--declip", action=argparse.BooleanOptionalAction, help=T("修复爆音（较慢）"))

    switch = commands.add_parser("switch", help=T("工程：有几路视频时，从某个时间起改用另一路画面"))
    switch.add_argument("project")
    switch.add_argument("at", type=parse_time, metavar="TIME", help=T("从哪里开始，会挪到最近的关键帧"))
    choice = switch.add_mutually_exclusive_group(required=True)
    choice.add_argument("video", nargs="?", type=int, choices=range(1, len(project.VIDEOS) + 1), help=T("第几路视频"))
    choice.add_argument("--remove", action="store_true", help=T("取消这个时间生效的切换"))

    gap = commands.add_parser("gap", help=T("工程：设置画面空档显示什么"))
    gap.add_argument("project")
    gap.add_argument("number", nargs="?", type=int, help=T("第几个空档；省略表示全部"))
    choice = gap.add_mutually_exclusive_group(required=True)
    choice.add_argument("--image", metavar="FILE", help=T("显示图片"))
    choice.add_argument("--black", action="store_true", help=T("显示黑场"))

    picture = commands.add_parser("picture", help=T("工程：没有视频时，设置从某个时间起显示的画面"))
    picture.add_argument("project")
    picture.add_argument("--at", type=parse_time, default=0.0, metavar="TIME", help=T("从哪里开始显示（默认开头）"))
    choice = picture.add_mutually_exclusive_group(required=True)
    choice.add_argument("--image", metavar="FILE", help=T("显示图片，直到下一张"))
    choice.add_argument("--black", action="store_true", help=T("显示黑场"))
    choice.add_argument("--remove", action="store_true", help=T("取消从这里开始的画面，上一张延续下来"))

    audio = argparse.ArgumentParser(add_help=False)
    audio.add_argument("project")
    audio.add_argument("--audio", choices=[*project.TRACKS, "mix"], 
                       help=T("输出哪条声音"))
    audio.add_argument("--mix", nargs="+", type=_mix_entry, metavar="TRACK=DB",
                       help=T("混音，并指定比例，如 mic1=0 mic2=-3"))
    audio.add_argument("--fill", choices=["original", "silence"], help=T("录音中断处用视频原声补上，还是静音"))
    audio.add_argument("--size", metavar="SIZE",
                       help=T("成片尺寸：视频规格不同时从素材里选一种，如 1920x1080；没有视频时可选 "
                              "1920x1080、3840x2160 或 photo（照片原尺寸）；auto 为默认"))
    preview = commands.add_parser("preview", parents=[audio], help=T("工程：弹窗预览合成效果"))
    preview.add_argument("--at", type=parse_time, default=0.0, metavar="TIME", help=T("从哪里开始"))
    preview.add_argument("--duration", type=parse_time, metavar="TIME",
                         help=T("播放多长，默认到结尾"))
    preview.add_argument("--check", action="store_true",
                         help=T("检查对齐：开头、中间、结尾各听几秒，左耳原声、右耳录音（用 --audio 选机位）"))

    export = commands.add_parser("export", parents=[audio, _encoding()], help=T("工程：导出成片"),
                                 description=T("没写的参数用工程里保存的设置（在界面的导出页调整）；写了的只管这一次。"))
    export.add_argument("-o", "--output", help=T("输出路径，默认在工程旁边（.mov / .mkv / .mp4；.wav、.flac、.m4a 只要声音）"))
    export.add_argument("--attach", nargs="+", choices=[*project.TRACKS, "none"],
                        help=T("附带的其他音轨，可在播放器里切换；none 为不附带"))
    export.add_argument("--start", type=parse_time, metavar="TIME", help=T("起始时间，以时间线为准"))
    export.add_argument("--end", type=parse_time, metavar="TIME", help=T("结束时间，以时间线为准"))
    export.add_argument("--merge", action="store_true", help=T("从第一段开头到最后一段结尾导出成一个文件"))
    export.add_argument("--dry-run", action="store_true", help=T("只打印 ffmpeg 命令"))
    export.add_argument("-y", "--overwrite", action="store_true", help=T("覆盖已有输出文件"))
    export.add_argument("--force", action="store_true", help=T("磁盘空间不够时仍然继续"))


def _encoding():
    """sync 和 export 共用的重编码参数。"""
    parser = argparse.ArgumentParser(add_help=False)
    small = parser.add_argument_group(T("视频重编码"))
    small.add_argument("--video-codec", choices=[*compress.NAMES, "copy"], help=T("copy 为原样复制"))
    small.add_argument("--video-bitrate", type=_bitrate, metavar="RATE",
                       help=T("high、mid（默认）、low，按画面大小换算；或 Mbps 数，如 12"))
    small.add_argument("--video-height", type=int, choices=compress.HEIGHTS, help=T("缩小到 4K、1080p 或 720p"))
    small.add_argument("--video-depth", choices=compress.PIXELS, help=T("位深和色度采样，默认尽量与源相同"))
    small.add_argument("--video-fps", choices=("source", "half"), help=T("原帧率，或在原片至少 47 fps 时减半"))
    small.add_argument("--video-encoder", choices=("hardware", "software"), help=T("默认优先使用硬件编码"))
    small.add_argument("--video-speed", choices=("fast", "standard"),
                       help=T("画面需要编码时：fast（默认）速度优先，standard 为编码器的标准设置"))
    small = parser.add_argument_group(T("音频重编码"))
    small.add_argument("--audio-codec", choices=("pcm", "flac", "alac", "aac", "lossless", "source"),
                       help=T("lossless 按容器选择 FLAC 或 ALAC；source 与源同规格，不用工程里保存的设置"))
    small.add_argument("--audio-bitrate", type=int, choices=compress.KBPS, help=T("AAC 的 kbps，默认 256"))
    small.add_argument("--audio-depth", type=int, choices=compress.DEPTHS,
                       help=T("PCM、FLAC、ALAC 的位深；仅 PCM 支持 32 位浮点"))
    small.add_argument("--audio-rate", type=int, choices=compress.SAMPLE_RATES, help=T("采样率，只降不升"))
    return parser


def _bitrate(text):
    if text in compress.RATES:
        return text
    try:
        return float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(T("无效码率 {!r}，请用 high、mid、low 或 Mbps 数", text)) from None


def _position(text):
    return -parse_time(text[1:]) if text.startswith("-") else parse_time(text)


def _options(p, args):
    """保存的设置加上命令行里写了的参数 → 导出参数。只改内存里的 p，不写进工程文件。"""
    given = {k: v for k in ("audio", "attach", "mix", "fill", "start", "end") if (v := args.get(k)) is not None}
    if "mix" in given:
        given["mix"] = p.export.mix = dict(given["mix"])
        given.setdefault("audio", "mix")
    if "fill" in given:
        given["fill"] = given["fill"] == "original"
    if given.get("attach") == ["none"]:
        given["attach"] = []
    p.export.audio = given.get("audio", p.export.audio)
    if args["size"] not in (None, "auto", *p.sizes):
        raise ffmpeg.BootlegError(T("没有这种尺寸：{}（可选 auto、{}）", args["size"], T("、").join(p.sizes)))
    p.size = args["size"] or p.size
    return {**p.export_options(), **given}


def _compression(p, args):
    """把重编码的参数并进 p.export；没给编码时从其他参数推断。"""
    take = lambda **names: {k: v for k, name in names.items() if (v := args[name]) is not None}
    video = take(codec="video_codec", rate="video_bitrate", height="video_height", depth="video_depth")
    if args["video_fps"]:
        video["half"] = args["video_fps"] == "half"
    if args["video_encoder"]:
        video["software"] = args["video_encoder"] == "software"
    sound = take(codec="audio_codec", kbps="audio_bitrate", depth="audio_depth", rate="audio_rate")
    codec = sound.get("codec")
    if "kbps" in sound and ("depth" in sound or codec not in (None, "aac")):
        raise ffmpeg.BootlegError(T("--audio-bitrate 只用于 AAC"))
    if codec == "aac" and "depth" in sound:
        raise ffmpeg.BootlegError(T("--audio-depth 只用于 PCM、FLAC、ALAC"))
    if video.get("codec") == "copy" and len(video) > 1:
        raise ffmpeg.BootlegError(T("copy 不能与其他视频重编码参数一起使用"))
    if codec == "source" and len(sound) > 1:
        raise ffmpeg.BootlegError(T("source 不能与其他音频重编码参数一起使用"))
    if args["video_speed"]:
        p.export.fast = args["video_speed"] == "fast"
    if video:
        if video.get("codec") == "copy":
            if not p.videos:
                raise ffmpeg.BootlegError(T("图片画面只能使用 H.264"))
            p.export.video = {}
        else:
            p.export.video = {"codec": "h265" if p.videos else "h264", **p.export.video, **video}
    if codec == "source":
        p.export.sound = {}
    elif sound:
        saved = p.export.sound.get("codec") or ("pcm" if p.format == "wav" else None)
        if codec == "lossless":
            codec = "alac" if p.extension in ("mov", "mp4", "m4a") else "flac"
        if not codec:
            if "kbps" in sound:
                codec = "aac"
            elif "depth" in sound and saved not in ("flac", "alac"):
                codec = "pcm"
            else:
                codec = saved
        if not codec:
            raise ffmpeg.BootlegError(T("--audio-rate 需要与 --audio-codec 一起使用"))
        saved_sound = dict(p.export.sound)
        if codec in ("flac", "alac") and saved_sound.get("depth") == 32:
            saved_sound.pop("depth")
        p.export.sound = {**saved_sound, **sound, "codec": codec}


def print_project(p):
    p.check()
    levels.measure_all(p)  # 先测量完，免得进度文字夹在表格中间
    print(T("{}    总长 {}", p.path, format_time(p.end)))
    print(T("画面") if p.videos else T("画面（没有视频，导出成视频时使用）"))
    for a, b, picture in () if p.videos else p.visuals():
        print(f"  {format_time(a)} → {format_time(b)}  {picture.name if picture else T('黑场')}")
    if len(p.formats if p.videos else ()) > 1:
        print(T("  成片尺寸 {}（可选 {}）", p.chosen_size, T("、").join(p.sizes)))
    if len(p.lanes) > 1:
        for video, clips in p.lanes.items():
            for clip in clips:
                print(T("  视频{}  {} → {}  {}  {}",
                        video, format_time(max(0, clip.position)), format_time(clip.end), clip.file.name, clip.matching))
        print(T("成片"))
    print_scenes(p)
    if p.picks:
        print(T("选段"))
        for i, pick in enumerate(p.picks, 1):
            print(f"  {i:02}  {format_time(pick.start)} → {format_time(pick.end)}  {pick.name}".rstrip())
    for track in p.tracks:
        print(f"{T(project.TRACK_NAMES[track])} {track}")
        if track not in project.ORIGINALS:
            for clip in p.clips(track):
                a, b = clip.to_timeline(0), clip.to_timeline(clip.media.duration)
                sign = "-" if a < 0 else ""
                print(T("  {}{} → {}  {}  {}  漂移 {:+.1f} ppm{}",
                        sign, format_time(abs(a)), format_time(b), clip.file.name, clip.matching,
                        clip.drift * 1e6 + 0.0, T("  极性与相机相反") if clip.inverted else ""))
        print_level(p, track)
    print(T("检查结果"))
    for finding in findings.collect(p):
        print(f"  {finding.mark} {finding.text}")


def print_scenes(p):
    """成片依次是哪些画面和空档。"""
    several = len(p.lanes) > 1
    rows = [(s.start, s.end, T("视频{} {}", s.video, s.clip.file.name) if several
             else f"{s.clip.file.name}  {s.clip.matching}") for s in p.scenes()]
    if p.videos:
        rows += [(a, b, T("空档 {}（{:.1f} 秒）：{}", i, b - a, picture.name if picture else T("黑场")))
                 for i, (a, b, picture) in enumerate(p.visuals(), 1)]
    for a, b, text in sorted(rows):
        print(f"  {format_time(max(0, a))} → {format_time(b)}  {text}")


def print_level(p, track):
    level = p.levels[track]
    peaks, difference, clipped = levels.summary(p, track)
    after = levels.peak_after(p, track)
    print(T("  峰值 {:+.1f} dB → {:+.1f} dB（增益 {:+.1f}，左 {:+.1f}，右 {:+.1f}{}）",
            levels.db(float(peaks.max())), after, level.gain, level.left, level.right,
            T("，已修复爆音") if level.declip else ""))
    if abs(difference) >= 0.1:
        print(T("  {}声道原本响 {:.1f} dB", T("左") if difference > 0 else T("右"), abs(difference)))
    spots = levels.clip_spots(clipped)
    if spots:
        shown = T("、").join(format_time(max(0, t)) for t in spots[:8])
        print(T("  爆音 {} 处：{}{}", len(spots), shown, " …" if len(spots) > 8 else ""))


def run_project_command(command, args):
    path = args.pop("project")
    if command == "new":
        print_project_summary(project.create(path, **args))
        settings.remember(path)
        return
    p = project.load(path)
    if command == "show":
        print_project(p)
    elif command == "add":
        for file in args["files"]:
            p.add(file)
        project.realign(p)
        p.save()
        print_project_summary(p)
    elif command == "clip":
        change_clip(p, **args)
    elif command == "wave":
        p.check()
        start, end = args["start"] or 0.0, min(args["end"] or p.end, p.end)
        if start >= end:
            raise ffmpeg.BootlegError(T("时间范围无效：起点必须早于终点"))
        for track in [args["track"]] if args["track"] else p.tracks:
            if track not in p.tracks:
                raise ffmpeg.BootlegError(T("工程里没有音轨 {}", track))
            print(f"{T(project.TRACK_NAMES[track])} {track}")
            width = max(20, min(200, shutil.get_terminal_size().columns - 3))
            print("\n".join(wave.draw(p, track, start, end, width)))
        print(T("! 爆音   | 文件接缝"))
    elif command == "level":
        p.check()
        track = args.pop("track")
        if all(v is None for v in args.values()):
            raise ffmpeg.BootlegError(T("请指定 --gain、--balance、--left、--right 或 --declip"))
        levels.adjust(p, track, **args)
        p.save()
        print_level(p, track)
    elif command == "switch":
        p.check()
        if len(p.lanes) < 2:
            raise ffmpeg.BootlegError(T("这个工程只有一路视频，没有可以切换的画面"))
        if args["remove"]:
            cut = p.cut_at(args["at"])
            if not cut:
                raise ffmpeg.BootlegError(T("这个时间没有切换点"))
            p.unswitch(args["at"])
            print(T("已取消 {} 的切换", format_time(cut.start)))
        else:
            time = p.switch(args["at"], args["video"])
            print(T("{} 起用视频{}", format_time(time), args["video"]))
        p.save()
        print_scenes(p)
    elif command == "picture":
        p.check()
        set_picture(p, **args)
    elif command == "gap":
        p.check()
        if not p.videos:
            raise ffmpeg.BootlegError(T("这个工程没有视频，请用 bootleg picture 设置画面"))
        number, image = args["number"], args["image"]
        p.set_gap(image, number)
        p.save()
        print(T("已设置{}：{}", T("全部空档") if number is None else T("第 {} 个空档", number), image or T("黑场")))
    else:
        p.check()
        if command == "preview":
            if args["check"]:
                render.check(p, args["audio"])
                return
            options = {k: v for k, v in _options(p, args).items() if k in ("audio", "mix", "fill")}
            player.play(p, args["at"], args["duration"], **options)
            return
        if args["output"]:
            p.follow_output(args["output"])
        _compression(p, args)
        options = _options(p, args)
        output = Path(args["output"] or p.default_output)
        split = p.split and not args["merge"] and args["start"] is None and args["end"] is None
        levels.measure_all(p)
        export, summary = (pipeline.export_picks, pipeline.picks_summary) if split else (pipeline.export, pipeline.summary)
        rows = summary(p, output, **options)
        width = max(cell_len(name) for name, _ in rows) + 2 if split else 12 if lang.current == "en" else 8
        for name, text in rows:
            print(f"{set_cell_size(name, width)}{text}")
        export(p, output, args["overwrite"], args["dry_run"], force=args["force"], **options)


def change_clip(p, file, track, position, remove):
    clip = p.find(file)
    if remove == (track is not None or position is not None):
        raise ffmpeg.BootlegError(T("请指定 --track、--position，或单独用 --remove"))
    if remove:
        if len(p.files) == 1:
            raise ffmpeg.BootlegError(T("这是工程里最后一个文件，不能移除"))
        p.remove(clip)
    if track:
        if track.startswith("video") != bool(clip.media.video):
            raise ffmpeg.BootlegError(T("{} 是{}，不能放到 {}",
                                      clip.file.name, T("视频") if clip.media.video else T("录音"), track))
        p.move(clip, int(track[-1]) - 1)
    if position is not None:
        p.place(clip, position)
    p.save()
    print_project_summary(p)


def set_picture(p, at, image, black, remove):
    if p.videos:
        raise ffmpeg.BootlegError(T("这个工程有视频，请用 bootleg gap 设置画面空档"))
    same = [x for x in p.pictures if abs(x.start - at) < 0.05]
    if remove and (not same or at < 0.05):
        raise ffmpeg.BootlegError(T("这个时间没有换画面，或者它是开头的画面，不能取消"))
    if remove:
        p.pictures.remove(same[0])
    else:
        p.change_picture(at, image)
    p.save()
    for a, b, picture in p.visuals():
        print(f"  {format_time(a)} → {format_time(b)}  {picture.name if picture else T('黑场')}")


def print_project_summary(p):
    print(T("工程    {}", p.path))
    missing = [c.file.name for c in p.files if c.position is None]
    if missing:
        print(T("对不上  {}\n        填写位置：bootleg clip {} 文件名 --position 1:23.5", T("、").join(missing), p.path))
    else:
        print_project(p)


def open_tui():
    try:
        ffmpeg.check_tools()
    except ffmpeg.BootlegError as e:
        print(T("错误：{}", e), file=sys.stderr)
        return 1
    from . import tui  # 只在需要界面时才加载

    return tui.main()


def main(argv=None):
    if WINDOWS:  # 重定向到文件时按系统代码页写，写不了的字换成问号，不要中断
        sys.stdout.reconfigure(errors="replace")
        sys.stderr.reconfigure(errors="replace")
    lang.use(os.environ.get("BOOTLEG_LANG") or settings.language())
    if not (sys.argv[1:] if argv is None else argv) and sys.stdin.isatty() and sys.stdout.isatty():
        return open_tui()
    args = vars(build_parser().parse_args(argv))
    command = args.pop("command")
    try:
        ffmpeg.check_tools()
        if command == "info":
            for path in args["files"]:
                print_info(path)
        elif command == "cut":
            pipeline.cut(**args)
        elif command == "sync":
            encoding = {k: args.pop(k) for k in list(args) if k.startswith(("video_", "audio_"))}
            pipeline.sync(**args, adjust=lambda p: _compression(p, encoding))
        else:
            run_project_command(command, args)
    except ffmpeg.BootlegError as e:
        print(T("错误：{}", e), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print(T("\n已取消"), file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
