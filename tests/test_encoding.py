"""导出设置只用流信息来推算；只有最后一项会启动编码器。"""

import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from types import SimpleNamespace

import pytest

from bootleg import compress, ffmpeg, render
from bootleg.compress import Sound, Video, sound_for
from bootleg.ffmpeg import BootlegError, Media


def source(pixels="yuv422p10le", fps="50/1"):
    return Media("x", "mov", 1, 0, [{
        "codec_type": "video", "disposition": {"attached_pic": 0}, "codec_name": "hevc",
        "width": 3840, "height": 2160, "avg_frame_rate": fps, "pix_fmt": pixels,
        "color_transfer": "smpte2084", "color_space": "bt2020nc", "color_primaries": "bt2020"}])


@pytest.mark.parametrize("pixels, choices", [
    ("yuv422p10le", ["422-10", "420-10", "420-8"]), ("yuv444p12le", ["422-10", "420-10", "420-8"]),
    ("yuv420p10le", ["420-10", "420-8"]), ("p010le", ["420-10", "420-8"]),
    ("yuv422p", ["420-8"]), ("yuv420p", ["420-8"])])
def test_depths(monkeypatch, pixels, choices):
    monkeypatch.setattr(compress, "hardware", lambda codec="h265": "videotoolbox")
    stream = source(pixels).video
    for video in (Video(), Video(software=True), Video("h264", software=True)):
        assert video.depths(stream) == choices
        assert video.picked_depth(stream) == choices[0]
    assert Video(depth="422-10").picked_depth(stream) == choices[0]
    assert Video("h264").depths(stream) == ["420-8"]
    monkeypatch.setattr(compress, "hardware", lambda codec="h265": None)
    assert Video("h264").soft and Video("h264").depths(stream) == choices


@pytest.mark.parametrize("depth, pixels, profile", [
    ("422-10", "p210le", "main42210"), ("420-10", "p010le", "main10"), ("420-8", "yuv420p", "main")])
def test_hardware(monkeypatch, depth, pixels, profile):
    monkeypatch.setattr(compress, "hardware", lambda codec="h265": "videotoolbox")
    video = Video(depth=depth)
    stream = video.media(source()).video
    assert stream["pix_fmt"] == pixels
    assert [stream[k] for k in ("color_transfer", "color_space", "color_primaries")] == (
        ["bt709"] * 3 if depth == "420-8" else ["smpte2084", "bt2020nc", "bt2020"])
    args = video.encoder(stream)
    assert args[0] == "hevc_videotoolbox" and args[args.index("-profile:v") + 1] == profile
    assert "-prio_speed" in args and "-prio_speed" not in video.encoder(stream, False)
    for fast in (True, False):
        assert video.encoder(stream, fast) == [
            "hevc_videotoolbox", "-allow_sw", "1", "-profile:v", profile, "-bf", "0",
            *(["-prio_speed", "1"] if fast else []), "-b:v", "32000000"]


def test_mac_command(monkeypatch):
    monkeypatch.setattr(compress, "_encoders", lambda: ["hevc_videotoolbox", "h264_videotoolbox"])
    monkeypatch.setattr(ffmpeg, "keyframe_before", lambda *_: 0)
    media, commands = source(), []
    target = Video().media(media)
    render._convert(SimpleNamespace(media=media, file=Path("x")), target, 0, 1, Path("o.mov"),
                    lambda cmd, *_: commands.append(cmd), Video().encoder(target.video))
    assert commands == [[
        "ffmpeg", "-v", "error", "-hwaccel", "videotoolbox", "-hwaccel_output_format", "videotoolbox_vld",
        "-i", "x", "-vf", "trim=start=0.000000,setpts=PTS-0.000000/TB,fps=50/1:start_time=0,"
        "tpad=stop_mode=clone:stop=1,setsar=1/1", "-c:v", "hevc_videotoolbox", "-allow_sw", "1",
        "-profile:v", "main42210", "-bf", "0", "-prio_speed", "1", "-b:v", "32000000", "-g", "100",
        "-color_range", "tv", "-color_primaries", "bt2020", "-color_trc", "smpte2084", "-colorspace", "bt2020nc",
        "-video_track_timescale", "10000", "-tag:v", "hvc1", "-map", "0:V:0", "-frames:v", "50", "-y", "o.mov"]]
    assert Video("h264").encoder(media.video, False) == [
        "h264_videotoolbox", "-allow_sw", "1", "-profile:v", "high", "-bf", "0", "-b:v", "48000000"]


def test_warm_up(monkeypatch):
    started, resume, done = Event(), Event(), Event()

    def probe(*args):
        started.set()
        return resume.wait(3)

    monkeypatch.setattr(compress, "_encoders", lambda: ["hevc_nvenc"])
    monkeypatch.setattr(compress, "_probe", probe)
    compress.warm_up(done.set)
    assert started.wait(2)
    try:
        assert Video().soft
    finally:
        resume.set()
    assert done.wait(2) and compress.hardware() == "nvenc"
    monkeypatch.setattr(compress, "Thread", lambda **kwargs: pytest.fail("unexpected probe"))
    monkeypatch.setattr(compress, "_encoders", lambda: ["hevc_videotoolbox", "hevc_nvenc"])
    compress.warm_up(done.set)


def test_family_order(monkeypatch):
    listed = ["h264_qsv", "hevc_nvenc", "hevc_qsv", "hevc_amf"]
    calls = []
    monkeypatch.setattr(compress, "_encoders", lambda: listed)
    monkeypatch.setattr(compress, "_probe", lambda *args: calls.append(args) or args[0] == "qsv")
    assert compress.hardware() == "qsv" and compress.hardware("h264") == "qsv"
    assert calls == [("nvenc", "h265", "420-8"), ("qsv", "h265", "420-8"), ("qsv", "h264", "420-8")]
    listed.append("hevc_videotoolbox")
    assert compress.hardware() == "videotoolbox" and len(calls) == 3
    listed.remove("h264_qsv")
    assert Video("h264").soft and not Video().soft


@pytest.mark.parametrize("family,formats,presets", [
    ("nvenc", ["yuv420p", "p010le", "p210le"], ["p3", "p5"]),
    ("qsv", ["nv12", "p010le", "y210le"], ["veryfast", "medium"]),
    ("amf", ["nv12", "p010le"], ["speed", "balanced"])])
def test_gpu(monkeypatch, family, formats, presets):
    monkeypatch.setattr(compress, "_encoders", lambda: [f"hevc_{family}", f"h264_{family}"])
    monkeypatch.setattr(compress, "_probe", lambda *args: True)
    monkeypatch.setattr(ffmpeg, "keyframe_before", lambda *_: 0)
    media = source()
    assert Video().depths(media.video) == list(compress.PIXELS)[3 - len(formats):]
    assert Video("h264").depths(media.video) == ["420-8"]
    for codec in ("h264", "h265"):
        for depth, pixels, profile in zip(reversed(compress.PIXELS), formats if codec == "h265" else formats[:1],
                                          ["main" if codec == "h265" else "high", "main10", "rext"]):
            video = Video(codec, 2, depth=depth)
            target = video.media(media)
            assert target.video["pix_fmt"] == compress.PIXELS[depth][0]
            for fast, preset in zip((True, False), presets):
                args = video.encoder(target.video, fast)
                assert args[:9] == [f"{compress.NAMES[codec]}_{family}", "-pix_fmt", pixels, "-profile:v", profile,
                                    "-bf", "0", "-flags:v", "+cgop-global_header"]
                assert args[10] == preset and args[-6:] == ["-b:v", "2000000", "-maxrate", "3000000", "-bufsize", "3000000"]
                assert args[args.index("-forced-idr" if family == "nvenc" else "-forced_idr") + 1] == "1"
            commands = []
            render._convert(SimpleNamespace(media=media, file=Path("x")), target, 0, 1, Path("o.mov"),
                            lambda cmd, *_: commands.append(cmd), args)
            cmd, = commands
            assert cmd[cmd.index("-hwaccel") + 1] == "auto" and "-hwaccel_output_format" not in cmd
            assert cmd[cmd.index("-g") + 1] == "100"
            if args[0] == "h264_amf":
                assert cmd[cmd.index("-header_spacing") + 1] == "100"
            else:
                assert "-header_spacing" not in cmd


@pytest.mark.parametrize("result", [0, 1, OSError(), subprocess.TimeoutExpired("ffmpeg", 5)])
def test_probe(monkeypatch, result):
    calls = []

    def run(cmd, **kwargs):
        calls.append((cmd, kwargs))
        if isinstance(result, Exception):
            raise result
        return subprocess.CompletedProcess(cmd, result)

    monkeypatch.setattr(subprocess, "run", run)
    compress._probe.cache_clear()
    try:
        with ThreadPoolExecutor(4) as pool:
            assert list(pool.map(lambda _: compress.supports("qsv", "h265", "422-10"), range(8))) == [result == 0] * 8
        (cmd, kwargs), = calls
        assert "color=s=640x360:r=25,format=y210le" in cmd and cmd[-3:] == ["-f", "null", "-"]
        assert cmd[cmd.index("-c:v") + 1:cmd.index("-g")] == compress._args("qsv", "h265", "422-10", 1000000, True)
        assert 0 < kwargs["timeout"] <= 10 and all(kwargs[k] == subprocess.DEVNULL for k in ("stdin", "stdout", "stderr"))
    finally:
        compress._probe.cache_clear()


@pytest.mark.parametrize("codec, encoder", [("h264", "libx264"), ("h265", "libx265")])
def test_software(monkeypatch, codec, encoder):
    for available in (True, False):
        monkeypatch.setattr(compress, "hardware", lambda codec="h265": "videotoolbox" if available else None)
        video = Video(codec, software=available)
        stream = video.media(source()).video
        assert stream["pix_fmt"] == "yuv422p10le" and stream["color_transfer"] == "smpte2084"
        assert video.encoder(stream)[0] == encoder


@pytest.mark.parametrize("fps, expected", [
    ("60000/1001", "30000/1001"), ("50/1", "25/1"), ("47/1", "47/2"), ("469/10", "469/10")])
def test_half(fps, expected):
    video = Video(half=True, software=True)
    stream = video.media(source(fps=fps)).video
    assert stream["avg_frame_rate"] == expected
    assert Video(rate=5.5, half=True).mbps(stream) == 5.5
    if fps == "50/1":
        assert video.mbps(stream) == 23 and Video().mbps(source().video) == 32


@pytest.mark.parametrize("name, touched, depth", [
    ("pcm_f32le", True, 32), ("pcm_s24be", False, 24), ("pcm_s16le", False, 16), ("pcm_s16le", True, 24)])
def test_pcm(name, touched, depth):
    stream = {"codec_name": name, "sample_rate": "96000"}
    for ext in (".mov", ".mkv", ".mp4", ".wav"):
        sound = sound_for({}, stream, ext, touched)
        assert sound == Sound("pcm", depth=depth, rate=96000)
        assert sound.encoder(0) == ["pcm_f32le" if depth == 32 else f"pcm_s{depth}le"]


@pytest.mark.parametrize("name", ["aac", "mp3", "flac"])
def test_compressed_source(name):
    stream = {"codec_name": name, "sample_rate": "32000"}
    for ext, codec in ((".mov", "alac"), (".mp4", "alac"), (".mkv", "flac"), (".wav", "pcm"),
                       (".flac", "flac"), (".m4a", "aac")):
        assert sound_for({}, stream, ext) == Sound(codec, depth=24, rate=32000)


@pytest.mark.parametrize("codec", ["flac", "alac"])
def test_lossless(codec):
    stream = {"codec_name": "pcm_f32le", "sample_rate": "96000"}
    for ext, target in ((".mov", "alac"), (".mp4", "alac"), (".mkv", "flac"),
                        (".flac" if codec == "flac" else ".m4a", codec)):
        for depth, form in ((0, "s32"), (16, "s16")):
            saved = {"codec": codec, "depth": depth, "rate": 44100}
            sound = sound_for(saved, stream, ext)
            assert sound == Sound(target, depth=depth or 24, rate=44100)
            assert sound.encoder(2) == [target, "-sample_fmt:a:2", form + ("p" if target == "alac" else "")]
            assert sound.filter(96000).startswith(f"aresample=44100:osf={form}")
            assert sound.describe(96000).startswith(target.upper())
            assert saved["codec"] == codec
    with pytest.raises(BootlegError):
        Sound(codec, depth=32)


def test_explicit_settings():
    stream = {"codec_name": "pcm_s16le", "sample_rate": "96000"}
    assert sound_for({"codec": "pcm", "rate": 48000}, stream, ".wav").depth == 24
    assert sound_for({"codec": "pcm", "depth": 16}, stream, ".mov", True).depth == 16
    assert sound_for({"kbps": 128}, stream, ".m4a") == Sound("aac", 128, 24, 48000)
    stream["sample_rate"] = "44100"
    assert sound_for({"codec": "flac", "rate": 96000}, stream, ".mkv").rate == 44100


def test_same_picture(monkeypatch):
    monkeypatch.setattr(compress, "hardware", lambda codec="h265": "videotoolbox")

    def direct(video, **changes):
        media = source()
        media.video.update({"sample_aspect_ratio": "1:1", "color_range": "tv", **changes})
        return render._same_picture(media.video, video.media(media).video)
    assert direct(Video()) and direct(Video(half=True)) and direct(Video(), color_range="pc")
    assert not direct(Video(), pix_fmt="yuv420p10le") and not direct(Video(software=True))
    for video in (Video(height=1080), Video(depth="420-10"), Video(depth="420-8"), Video("h264")):
        assert not direct(video)
    for changes in ({"sample_aspect_ratio": "4:3"}, {"pix_fmt": "yuv444p10le"},
                    {"side_data_list": [{"rotation": -90}]}, {"side_data_list": [{"rotation": 180}]}):
        assert not direct(Video(), **changes)


@pytest.mark.skipif(compress.hardware() != "videotoolbox", reason="没有硬件编码器")
@pytest.mark.parametrize("codec, levels", [("libx264", "tv"), ("libx264", "pc"), ("ffv1", "tv")])  # FFV1 只能软件解码
def test_frames_stay_on_gpu(tmp_path, monkeypatch, codec, levels):
    """帧留在显存里编码，成片与经过内存处理的一样。"""
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=640x358:r=25:d=2",
                    "-vf", f"scale=out_range={levels}", "-pix_fmt", "yuv422p10le", "-color_range", levels,
                    "-c:v", codec, "-b:v", "4M", str(tmp_path / "a.mkv")], check=True)
    media, frames, commands = ffmpeg.probe(tmp_path / "a.mkv"), [], []
    target = Video().media(media)

    def run(cmd, *_):
        commands.append(cmd)
        subprocess.run(cmd, check=True)
    for name, same in (("new.mov", render._same_picture), ("old.mov", lambda *_: False)):
        monkeypatch.setattr(render, "_same_picture", same)
        assert media.video.get("color_range", "tv") == levels
        render._convert(SimpleNamespace(media=media, file=media.path), target, 0.6, 1, tmp_path / name, run,
                        Video().encoder(target.video))
        assert ffmpeg.probe(tmp_path / name).video["color_range"] == levels
        frames.append(subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(tmp_path / name),
                                               "-pix_fmt", "gray", "-f", "rawvideo", "-"]))
    assert ["videotoolbox_vld" in c for c in commands] == [True, False]
    assert len(frames[0]) == len(frames[1]) == 640 * 358 * 25
    assert sum(abs(a - b) for a, b in zip(frames[0][::97], frames[1][::97])) / len(frames[0][::97]) < 1
