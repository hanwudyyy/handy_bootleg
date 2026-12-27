"""重编码：画面压小后每一帧仍是原来那一帧，声音的格式按要求变，时间都不变。"""

import subprocess

import numpy as np
import pytest
from scipy.io import wavfile

from bootleg import cli, compress, ffmpeg, findings, levels, project, render, tui
from bootleg.compress import Sound, Video
from bootleg.ffmpeg import BootlegError
from test_multicam import cameras, multicam, show, shown  # noqa: F401
from test_project import error_ms, source, stereo  # noqa: F401
from test_tui import (  # noqa: F401
    SIZE, aligned, assert_palette, change, drop, finish, row, screen_text, type_in,
)

SHAPE = (60, 80)


def pictures(path):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-map", "0:V:0", "-fps_mode", "passthrough",
                          "-vf", f"scale={SHAPE[1]}:{SHAPE[0]}", "-pix_fmt", "gray", "-f", "rawvideo", "-"],
                         check=True, capture_output=True)
    assert not raw.stderr, raw.stderr
    return np.frombuffer(raw.stdout, np.uint8).reshape(-1, *SHAPE).astype(float)


def assert_same_frames(out, p, start=0.0, end=None):
    """每一帧都最像计划中那个文件、那个时刻的画面；帧与帧之间没有缺漏。"""
    end = end or p.end
    times, got = np.array([t for t, _ in shown(out)]), pictures(out)
    assert len(times) == len(got) and abs(len(times) - (end - start) * 25) <= 2
    assert np.diff(times).min() > 0.018 and np.diff(times).max() < 0.062
    originals = {id(c): pictures(c.file) for c in p.videos}
    scenes, checked = p.scenes(), 0
    for t, frame in zip(times - times[0] + start, got):
        scene = next((s for s in scenes if s.start - 0.001 <= t < s.end - 0.08), None)
        if scene is None:
            continue
        n = round((t - scene.clip.zero) * 25)
        near = {k: np.abs(originals[id(scene.clip)][k] - frame).mean()
                for k in range(max(0, n - 4), min(len(originals[id(scene.clip)]), n + 5))}
        best = min(near, key=near.get)
        assert abs(best - n) <= 1 and near[best] < 12, (t, scene.clip.file.name, n, near)
        checked += 1
    assert checked > (end - start) * 25 * 0.7


@pytest.mark.parametrize("codec, target, ext", [("h264", "h265", "mkv"), ("h264", "h264", "mp4"),
                                                ("hevc", "h265", "mp4"), ("hevc", "h264", "mov")])
def test_every_frame_is_kept(cameras, source, tmp_path, codec, target, ext):
    p = multicam(cameras[codec], tmp_path)
    p.switch(52, 2)
    p.switch(61, 1)
    out = render.export(p, tmp_path / f"o.{ext}", video={"codec": target, "rate": 2.0},
                        sound={"codec": "aac", "kbps": 192})
    made = ffmpeg.probe(out)
    assert made.video["codec_name"] == compress.NAMES[target] and made.audio[0]["codec_name"] == "aac"
    assert_same_frames(out, p)
    assert all(abs(error_ms(stereo(out), source, t, t)) <= 1 for t in (0.5, 40, 51, 60, 90))


@pytest.mark.parametrize("codec", ["h264", "hevc"])
@pytest.mark.parametrize("ext", ["mkv", "mp4"])
def test_gap_and_exact_start(cameras, source, tmp_path, codec, ext):
    """空档的图片也压成同样的规格；起点不用退到关键帧。"""
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=white:s=160x120", "-frames:v", "1",
                    str(tmp_path / "w.png")], check=True)
    p = multicam(cameras[codec], tmp_path, ["A", "B", "C"])
    p.gaps["1"] = "w.png"
    out = render.export(p, tmp_path / f"o.{ext}", start=3.28, end=80, video={"rate": 2.0}, sound={"codec": "pcm"})
    assert_same_frames(out, p, 3.28, 80)
    times, got = [t for t, _ in shown(out)], pictures(out)
    assert all(frame.mean() > 225 for t, frame in zip(times, got) if 30.1 < t + 3.28 < 44.9)
    assert abs(error_ms(stereo(out), source, 0.5, 3.78)) <= 1 and abs(error_ms(stereo(out), source, 60, 63.28)) <= 1


def test_software_encoder(cameras, source, tmp_path, monkeypatch):
    """没有硬件编码的电脑用 x265。"""
    monkeypatch.setattr(compress, "_encoders", lambda: ["libx265", "libx264", "aac"])
    p = multicam(cameras["h264"], tmp_path)
    out = render.export(p, tmp_path / "o.mkv", video={"rate": 1.0}, sound={"kbps": 128})
    assert_same_frames(out, p)
    assert abs(error_ms(stereo(out), source, 50, 50)) <= 1


def test_attached_tracks_and_formats(cameras, source, tmp_path):
    """画面原样、只降声音；主音轨和附带音轨都变。"""
    p = multicam(cameras["h264"], tmp_path)
    before = shown(render.export(p, tmp_path / "a.mkv"))
    for ext in ("mkv", "mp4", "mov"):
        for sound, name, rate, depth in (({"codec": "aac", "rate": 44100}, "aac", "44100", None),
                                         ({"codec": "pcm", "depth": 16}, "pcm_s16le", "48000", 16),
                                         ({"codec": "pcm", "depth": 32}, "pcm_f32le", "48000", 32),
                                         ({"codec": "pcm", "rate": 44100}, "pcm_s24le", "44100", 24)):
            out = render.export(p, tmp_path / f"o.{ext}", attach=["original"], sound=sound, overwrite=True)
            made = ffmpeg.probe(out)
            assert [h for _, h in shown(out)] == [h for _, h in before]
            assert [(s["codec_name"], s["sample_rate"]) for s in made.audio] == [(name, rate)] * 2
            assert not depth or int(made.audio[0]["bits_per_sample"]) == depth
            zero = shown(out)[0][0]
            assert all(abs(error_ms(stereo(out, n), source, zero + 25, 25)) <= 1 for n in (0, 1))


def test_sound_only_files(cameras, source, tmp_path):
    p = multicam(cameras["h264"], tmp_path)
    for name, sound, codec in (("a.m4a", None, "aac"), ("b.m4a", {"kbps": 320}, "aac"),
                               ("c.wav", {"codec": "pcm", "depth": 16, "rate": 44100}, "pcm_s16le"),
                               ("d.wav", None, "pcm_s16le"), ("e.wav", {"codec": "pcm", "depth": 32}, "pcm_f32le")):
        out = render.export(p, tmp_path / name, sound=sound)
        made = ffmpeg.probe(out)
        assert not made.video and made.audio[0]["codec_name"] == codec
        assert abs(made.duration - p.end) < 0.05 and abs(error_ms(stereo(out), source, 40, 40)) <= 1
    for name, sound in (("x.m4a", {"codec": "pcm"}), ("x.wav", {"codec": "aac"})):
        with pytest.raises(BootlegError, match="m4a"):
            render.export(p, tmp_path / name, sound=sound)


@pytest.mark.parametrize("ext", ["wav", "mkv", "mp4", "mov"])
def test_float_keeps_what_is_over_zero(cameras, tmp_path, ext):
    """超过 0 dB 的部分：float 完整保留，24 bit 削到 0 dB。"""
    p = multicam(cameras["h264"], tmp_path)
    levels.adjust(p, "mic1", gain="auto")
    p.levels["mic1"].gain += 13  # 峰值 +12 dB
    peaks, said = {}, []
    for depth in (32, 24):
        out = render.export(p, tmp_path / f"{depth}.{ext}", end=30, sound={"codec": "pcm", "depth": depth}, log=said.append)
        raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(out), "-map", "0:a:0", "-f", "f32le", "-"],
                             check=True, capture_output=True).stdout
        peaks[depth] = 20 * np.log10(abs(np.frombuffer(raw, np.float32)).max())
    assert 10 < peaks[32] < 12.5 and peaks[24] < 0.01
    summary = lambda depth: dict(render.describe(p, tmp_path / f"x.{ext}", sound={"codec": "pcm", "depth": depth}))
    assert "float 会保留" in summary(32)["峰值"] and "会削顶" in summary(24)["峰值"]
    assert summary(32)["编码"] == "PCM 32 bit float，48 kHz，3072 kbps"
    p.export.sound = {"codec": "pcm", "depth": 32}
    assert not any(f.mark == "!" for f in findings.collect(p))
    p.export.sound = {"codec": "pcm", "depth": 24}
    assert any(f.mark == "!" and "削顶" in f.text for f in findings.collect(p))


def test_shape_of_the_picture(monkeypatch):
    monkeypatch.setattr(compress, "hardware", lambda codec="h265": "videotoolbox")

    def media(**changes):
        stream = {"codec_name": "hevc", "width": 3840, "height": 2160, "pix_fmt": "yuv422p10le",
                  "avg_frame_rate": "60000/1001", "color_transfer": "bt709", **changes}
        return ffmpeg.Media("x", "mp4", 1.0, 0.0, [{**stream, "codec_type": "video", "disposition": {"attached_pic": 0}}])

    def shape(video, **changes):
        s = video.media(media(**changes)).video
        return s["width"], s["height"], "10" in s["pix_fmt"], s["color_transfer"]

    assert shape(Video()) == (3840, 2160, True, "bt709")
    assert shape(Video(height=1080)) == (1920, 1080, True, "bt709")
    assert shape(Video("h264", height=720)) == (1280, 720, False, "bt709")
    turned = {"side_data_list": [{"rotation": -90}], "width": 1920, "height": 1080, "pix_fmt": "yuv420p"}
    assert shape(Video(), **turned) == (1080, 1920, False, "bt709")
    assert shape(Video(height=2160), **turned) == (1080, 1920, False, "bt709")  # 不放大
    assert shape(Video(height=720), **turned) == (720, 1280, False, "bt709")
    assert shape(Video(), color_transfer="arib-std-b67")[3] == "arib-std-b67"
    assert shape(Video("h264"), color_transfer="arib-std-b67")[2:] == (False, "bt709")
    assert shape(Video(), sample_aspect_ratio="4:3", width=1440, height=1080)[:2] == (1920, 1080)

    small = Video().media(media(width=1920, height=1080, avg_frame_rate="50/1")).video
    assert [Video(rate=r).mbps(small) for r in ("high", "mid", "low", 5)] == [16, 8, 4, 5]
    assert Video("h264").mbps(small) == 12


def test_sample_rate_is_never_raised():
    assert Sound("pcm").sample_rate(96000) == 96000 and Sound("aac").sample_rate(96000) == 48000
    assert Sound("pcm", rate=48000).sample_rate(44100) == 44100
    assert Sound("pcm", depth=16).bits(48000) == 1536000 and Sound(kbps=128).bits(96000) == 128000


def test_rotated_phone_and_hdr(cameras, tmp_path):
    """竖拍的 HDR 视频压成 H.264 后方向正确、不再是 HDR。"""
    d = tmp_path / "in"
    d.mkdir()
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(cameras["h264"] / "A.mp4"), "-t", "10", "-vf",
                    "format=yuv420p10le,setparams=color_trc=arib-std-b67:color_primaries=bt2020:colorspace=bt2020nc",
                    "-c:v", "libx265", "-preset", "ultrafast", "-x265-params", "log-level=none",
                    "-tag:v", "hvc1", "-c:a", "copy", str(d / "flat.mp4")], check=True)
    subprocess.run(["ffmpeg", "-v", "error", "-display_rotation", "90", "-i", str(d / "flat.mp4"), "-c", "copy",
                    str(d / "A.mp4")], check=True)
    assert ffmpeg.probe(d / "A.mp4").video["color_transfer"] == "arib-std-b67"
    p = project.create(tmp_path / "m.toml", [d / "A.mp4"], [])
    out = render.export(p, tmp_path / "o.mp4", audio="original", video={"codec": "h264", "rate": 2.0, "depth": "420-8"})
    made = ffmpeg.probe(out).video
    assert (made["width"], made["height"], ffmpeg.rotation(made)) == (120, 160, 0)
    assert made["pix_fmt"] == "yuv420p" and made["color_transfer"] == "bt709"
    old, new = pictures(d / "A.mp4"), pictures(out)  # ffmpeg 读原片时会自动转正
    assert len(old) == len(new) and np.corrcoef(old[100].ravel(), new[100].ravel())[0, 1] > 0.9


def test_command_line(cameras, tmp_path, capsys):
    p = multicam(cameras["h264"], tmp_path)
    toml, out = str(p.path), str(tmp_path / "o.mp4")
    assert cli.main(["export", toml, "-o", out, "--end", "5", "--video-bitrate", "1.5", "--audio-rate", "44100",
                     "--audio-codec", "aac"]) == 0
    made = ffmpeg.probe(out)
    assert (made.video["codec_name"], made.audio[0]["codec_name"], made.audio[0]["sample_rate"]) == ("hevc", "aac", "44100")
    assert cli.main(["export", toml, "-o", str(tmp_path / "o.wav"), "--end", "5", "--audio-rate", "44100"]) == 0
    assert ffmpeg.probe(tmp_path / "o.wav").audio[0]["sample_rate"] == "44100"
    capsys.readouterr()
    for extra, message in ((["--audio-rate", "44100"], "--audio-codec"), (["--video-bitrate", "0"], "码率"),
                           (["--audio-codec", "pcm", "--audio-bitrate", "256"], "只用于 AAC"),
                           (["--audio-codec", "aac", "--audio-depth", "16"], "只用于 PCM")):
        assert cli.main(["export", toml, "-o", out, "-y", *extra]) == 1
        assert message in capsys.readouterr().err
    assert cli.main(["export", toml, "-o", out, "-y", "--dry-run", "--video-height", "720"]) == 0


def test_settings_in_the_project_file(cameras, tmp_path):
    p = multicam(cameras["h264"], tmp_path)
    p.export.video, p.export.sound = {"codec": "h264", "rate": 6.5, "height": 720}, {"codec": "pcm", "depth": 16}
    p.save()
    assert project.load(p.path).export == p.export
    p.path.write_text(p.path.read_text().replace('"h264"', '"h266"'))
    with pytest.raises(BootlegError):
        project.load(p.path)


@pytest.mark.parametrize("size", [SIZE, (80, 24)])
async def test_export_page(show, source, size):
    app = tui.BootlegApp()
    async with app.run_test(size=size) as pilot:
        await aligned(app, pilot, show, "A.mp4", "B.mp4", "mic.wav")
        app.go(tui.EXPORT)
        await pilot.pause()
        assert "video" not in app.export_options()
        await change(app, pilot, "vcodec", "H.265")
        assert not row(app, "vheight").usable  # 原片比 720p 小
        await type_in(app, pilot, "vrate", "2.5")
        for bad in ("abc", "0"):  # 无效的不生效
            await type_in(app, pilot, "vrate", bad)
            assert app.focused.id == "edit" and "Mbps" in app.messages[-1]
            await pilot.press("escape")
            assert row(app, "vrate").value == "2.5 Mbps"
        await change(app, pilot, "acodec", "AAC")
        await change(app, pilot, "akbps", "192 kbps")
        await change(app, pilot, "arate", "44.1 kHz")
        options = app.export_options()
        assert options["video"] == vars(compress.Video("h265", 2.5))
        assert options["sound"] == vars(compress.Sound("aac", 192, rate=44100))
        assert row(app, "arate").note == "源 48 kHz"
        assert_palette(app)
        await pilot.press("f6")
        await finish(app, pilot)
        out = show / "A_synced.mov"
        assert app.outputs == [out], app.messages[-1]
        assert_same_frames(out, app.project)
        assert abs(error_ms(stereo(out), source, 50, 50)) <= 1

        await change(app, pilot, "vcodec", "不输出")
        assert "video" not in app.export_options() and app.export_options()["sound"] == options["sound"]
        await change(app, pilot, "acodec", "PCM")
        await change(app, pilot, "adepth", "32-bit float")
        assert app.export_options()["sound"]["depth"] == 32 and row(app, "abits") is None
        await type_in(app, pilot, "output", str(show / "mine.m4a"))
        assert app.project.export.sound["codec"] == "aac" and app.project.format == "wav"
        await change(app, pilot, "acodec", "PCM")
        assert app.target == show / "mine.wav"
        await change(app, pilot, "vcodec", "H.265")

    app = tui.BootlegApp()
    async with app.run_test(size=size) as pilot:
        await drop(app, pilot, show / "A.toml")
        await finish(app, pilot)
        app.go(tui.EXPORT)
        await pilot.pause()
        assert app.export_options()["video"]["rate"] == 2.5 and row(app, "vrate").value == "2.5 Mbps"
        assert_palette(app)


async def test_single_video_without_recording(show):
    """只有一个视频时，不填时间段也可以只为了压小而导出。"""
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await aligned(app, pilot, show, "A.mp4")
        app.go(tui.EXPORT)
        assert app.project.cut_only
        await change(app, pilot, "vcodec", "H.264")
        assert app.project.cut_only and row(app, "acodec").value == "无重编码"
        await pilot.press("f6")
        await finish(app, pilot)
        assert app.outputs, app.messages[-1]
        made = ffmpeg.probe(app.outputs[0])
        assert made.video["codec_name"] == "h264" and made.audio[0]["codec_name"] == "aac"


def test_speed_first(cameras, tmp_path, capsys, monkeypatch):
    """硬件编码默认速度优先，可以改回标准；没有硬件编码时没有这个选项。"""
    stream = {"codec_name": "hevc", "pix_fmt": "yuv420p10le", "width": 3840, "height": 2160, "avg_frame_rate": "30/1"}
    if compress.hardware() == "videotoolbox":
        assert "-prio_speed" in render._convert_encoder(stream) and "-prio_speed" not in render._convert_encoder(stream, False)
    monkeypatch.setattr(compress, "hardware", lambda codec="h265": None)
    assert "-prio_speed" not in compress.Video().encoder(stream)
    monkeypatch.undo()

    p = multicam(cameras["h264"], tmp_path)
    p.save()
    used = []
    encoder = compress.Video.encoder
    monkeypatch.setattr(compress.Video, "encoder", lambda self, stream, fast=True: used.append(fast) or encoder(self, stream, fast))
    args = ["export", str(p.path), "-o", str(tmp_path / "o.mp4"), "--end", "4", "--video-codec", "h264", "-y"]
    assert cli.main(args) == 0 and used == [True]
    assert cli.main([*args, "--video-speed", "standard"]) == 0 and used == [True, False]
    assert project.load(p.path).export.fast  # 只管这一次


@pytest.mark.skipif(compress.hardware("h264") != "videotoolbox", reason="没有硬件编码")
@pytest.mark.parametrize("size", [(110, 34), (80, 24)])
async def test_speed_in_the_interface(show, size):
    app = tui.BootlegApp()
    async with app.run_test(size=size) as pilot:
        await aligned(app, pilot, show, "A.mp4", "mic.wav")
        app.go(tui.EXPORT)
        await pilot.pause()
        assert row(app, "fast") is None  # 无重编码时用不到
        await change(app, pilot, "vcodec", "H.264")
        assert row(app, "fast") is None and app.export_options()["fast"]
        assert row(app, "encoder").note.startswith("VideoToolbox · 约 ")
        await change(app, pilot, "encoder", "软件编码")
        assert row(app, "encoder").note.startswith("x264 · 约 ")
        await type_in(app, pilot, "range", "0:01 -")
        assert project.load(app.project.path).export.video["software"]


@pytest.mark.parametrize("codec,depth,pixels", [
    ("h264", "422-10", "yuv422p10le"), ("h265", "420-10", "yuv420p10le"), ("h264", "420-8", "yuv420p")])
def test_half_rate_with_gap(tmp_path, codec, depth, pixels):
    """两段 50p 的闪白与 96 kHz 脉冲同步，空档也按 25p 输出。"""
    camera, mic = tmp_path / "camera.mov", tmp_path / "mic.wav"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=black:s=160x120:r=50:d=3",
                    "-vf", "drawbox=color=white:t=fill:enable='between(n,50,51)',format=yuv422p10le,"
                    "setparams=color_trc=arib-std-b67:color_primaries=bt2020:colorspace=bt2020nc",
                    "-c:v", "libx264", str(camera)], check=True)
    samples = np.zeros(7 * 96000, np.float32)
    samples[[96000, 5 * 96000]] = 1.5
    wavfile.write(mic, 96000, samples)
    p = project.Project(tmp_path / "show.toml", [project.Clip(camera, 0), project.Clip(camera, 4)],
                        [project.Clip(mic, 0)], [])
    p.save()
    out = tmp_path / "out.mov"
    assert cli.main(["export", str(p.path), "-o", str(out), "--video-codec", codec, "--video-fps", "half",
                     "--video-depth", depth, "--video-encoder", "software", "--video-bitrate", "2"]) == 0
    made = ffmpeg.probe(out)
    s = made.video
    assert (s["codec_name"], s["pix_fmt"], s["avg_frame_rate"]) == (compress.NAMES[codec], pixels, "25/1")
    assert s["color_transfer"] == ("bt709" if depth == "420-8" else "arib-std-b67")
    assert (made.audio[0]["codec_name"], made.audio[0]["sample_rate"]) == ("pcm_f32le", "96000")
    assert abs(made.duration - 7) < 0.001
    keys = [t for t, key in ffmpeg._packets(made, 0, 7) if key]
    assert keys[0] == 0 and max(np.diff([*keys, 7])) <= 2
    frames = pictures(out)
    assert len(frames) == 175 and np.flatnonzero(frames.mean((1, 2)) > 100).tolist() == [25, 125]
    assert np.allclose([t for t, _ in shown(out)], np.arange(175) / 25)
    raw = subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(out), "-f", "f32le", "-"])
    assert np.array_equal(np.frombuffer(raw, np.float32).reshape(-1, 2)[:, 0], samples)


def test_speed_and_bitrate(tmp_path, monkeypatch):
    monkeypatch.setattr(compress, "_encoders", lambda: ["hevc_videotoolbox", "h264_videotoolbox"])
    clip = project.Clip(tmp_path / "source.mov", 0)
    clip.file.write_bytes(bytes(10000))
    clip.frames = (0, 10)
    clip.media = ffmpeg.Media(clip.file, "mov", 10, 0, [
        {"codec_type": "video", "disposition": {"attached_pic": 0}, "codec_name": "hevc", "width": 3840, "height": 2160,
         "avg_frame_rate": "50/1", "pix_fmt": "yuv422p10le", "time_base": "1/10000", "bit_rate": "5000"},
        {"codec_type": "audio", "codec_name": "aac", "sample_rate": "48000", "bit_rate": "1000"},
        {"codec_type": "data", "bit_rate": "1200"}])
    p = project.Project(tmp_path / "p.toml", [clip], [], [])
    assert render.video_bitrate(clip) == 5000
    assert render.realtime(p, Video(), False) < render.realtime(p, Video(), True)
    assert render.realtime(p, Video(software=True), False) == render.realtime(p, Video(software=True), True)
    assert render.sizes(p, tmp_path / "out.mov", audio="original") == (7500, 7500, 0)
    del clip.media.video["bit_rate"]
    assert render.video_bitrate(clip) == 5800
    for video, speed in [(Video(), 1.28), (Video("h264", software=True, depth="420-8"), 0.41),
                         (Video("h264", software=True), 0.30), (Video(software=True), 0.13),
                         (Video(software=True, depth="420-8"), 0.16),
                         (Video(software=True, depth="420-8", height=1080, half=True), 0.87)]:
        assert render.realtime(p, video, True) == pytest.approx(speed)
        assert render.encode_time(p, 2, 7, video, True) == pytest.approx(5 / speed)
