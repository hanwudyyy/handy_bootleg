"""导出页：分别选择画面、声音和容器。"""

import pytest

from bootleg import compress, ffmpeg, levels, project, tui
from test_multicam import cameras, show, source  # noqa: F401
from test_tui import SIZE, aligned, assert_palette, change, color_of, drop, finish, reach, row, screen_text


@pytest.mark.parametrize("size", [SIZE, (80, 24)])
async def test_parameters(show, size):
    app = tui.BootlegApp()
    async with app.run_test(size=size) as pilot:
        await aligned(app, pilot, show, "A.mp4", "mic.wav")
        app.go(tui.EXPORT)
        await pilot.pause()
        assert app.focused.id == "options" and app.focused.current.id == "vcodec"
        assert [r.label for r in app.focused.items if not r.id] == ["视频", "音频", "容器"]
        assert row(app, "vcodec").value == "无重编码" and row(app, "vcodec").note == "源 H.264"
        assert [row(app, k).value for k in ("vdepth", "vheight", "vfps")] == ["8-bit 4:2:0", "160×120", "25p"]
        assert all(not row(app, k).usable for k in ("vdepth", "vheight", "vfps", "vrate"))
        assert [row(app, k).value for k in ("acodec", "adepth", "arate", "format")] == ["PCM", "16-bit", "48 kHz", "MOV"]
        assert row(app, "adepth").note == row(app, "arate").note == "同源"
        assert row(app, "output").value.endswith("A_synced.mov") and "可用" in screen_text(app)
        assert row(app, "peak") is None and "A_synced.mov" in screen_text(app)
        assert_palette(app)
        await pilot.press("right")
        assert row(app, "vcodec").value == "H.265" and row(app, "vcodec").note == "源 H.264"
        assert row(app, "vrate").usable and row(app, "vrate").note.startswith("源 ")
        assert not row(app, "vfps").usable and row(app, "vfps").note == "同源"
        assert row(app, "fast") is None and not app.project.export.sound
        await change(app, pilot, "format", "MKV")
        await change(app, pilot, "attach", "原声")
        await change(app, pilot, "vcodec", "不输出")
        assert row(app, "vdepth") is row(app, "attach") is None and app.export_options()["attach"] == []
        assert not row(app, "format").usable and row(app, "format").value == "WAV"
        for codec, ext in (("FLAC", "flac"), ("ALAC", "m4a"), ("AAC", "m4a")):
            await change(app, pilot, "acodec", codec)
            assert app.target.suffix == "." + ext and row(app, "format").value == ext.upper()
        await change(app, pilot, "akbps", "192 kbps")
        await change(app, pilot, "vcodec", "H.264")
        assert row(app, "vcodec").note == "同源" and app.project.format == "mkv"
        assert row(app, "attach").value == "原声" and row(app, "akbps").value == "192 kbps"
        await change(app, pilot, "acodec", "FLAC")
        await change(app, pilot, "format", "MOV")
        assert row(app, "acodec").value == "ALAC"
        await change(app, pilot, "acodec", "AAC")
        assert row(app, "akbps").value == "192 kbps"
        assert_palette(app)


async def test_each_part_can_be_left_alone(show):
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await aligned(app, pilot, show, "A.mp4", "mic.wav")
        app.go(tui.EXPORT)
        await change(app, pilot, "acodec", "AAC")
        assert not app.project.export.video and app.focused.id == "options"
        await pilot.press("f6")
        await finish(app, pilot)
    assert app.outputs, app.messages[-1]
    made = ffmpeg.probe(app.outputs[0])
    assert (made.video["codec_name"], made.audio[0]["codec_name"]) == ("h264", "aac")
    assert made.video["extradata_hash"] == ffmpeg.probe(show / "A.mp4").video["extradata_hash"]  # 画面是原来的


async def test_recordings_only(show):
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await aligned(app, pilot, show, "mic.wav")
        app.go(tui.EXPORT)
        await pilot.pause()
        assert app.project.sound_only and row(app, "vcodec").value == "不输出"
        await pilot.press("enter")
        assert [label for _, label, _ in app.screen.options] == ["H.264", "不输出"]
        await pilot.press("escape")
        assert "无重编码" not in screen_text(app)
        await change(app, pilot, "vcodec", "H.264")
        assert app.project.format == "mov" and not app.project.export.video and row(app, "pictures").value == "黑场"
        assert_palette(app)


async def test_bitrate_steps(show):
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await aligned(app, pilot, show, "A.mp4", "mic.wav")
        app.go(tui.EXPORT)
        await change(app, pilot, "vcodec", "H.264")
        app.compress("video", rate=7.5)
        await change(app, pilot, "vrate", "8 Mbps")
        assert app.project.export.video["rate"] == 8
        steps = len(app.history)
        await pilot.press("right", "right", "right")
        await pilot.pause()
        assert row(app, "vrate").value == "16 Mbps" and len(app.history) == steps  # 连续调整算一步
        await pilot.press("ctrl+z")
        await finish(app, pilot)
        assert app.project.export.video["codec"] == "h264" and app.project.export.video["rate"] == 7.5
        assert compress.Video(**app.project.export.video)


async def test_encoder_and_source(show, monkeypatch):
    monkeypatch.setattr(compress, "_encoders", lambda: ["hevc_videotoolbox", "h264_videotoolbox"])
    app = tui.BootlegApp()
    async with app.run_test(size=(80, 24)) as pilot:
        await aligned(app, pilot, show, "A.mp4", "mic.wav")
        stream = app.project.reference.media.video
        stream.update(width=3840, height=2160, avg_frame_rate="50/1", pix_fmt="yuv422p10le", bit_rate="200000000")
        app.go(tui.EXPORT)
        assert row(app, "vrate").value == "200 Mbps"
        await pilot.press("right")
        assert row(app, "vrate").note == "源 200 Mbps" and row(app, "vrate").value == "32 Mbps"
        assert row(app, "vdepth").value == "10-bit 4:2:2"
        assert row(app, "encoder").note.startswith("VideoToolbox · 约 ")
        await change(app, pilot, "vdepth", "10-bit 4:2:0")
        await change(app, pilot, "vheight", "1920×1080")
        await change(app, pilot, "vfps", "25p")
        assert row(app, "vfps").note == "源 50p"
        app.compress("video", rate=12.5)
        await reach(app, pilot, "vcodec")
        await pilot.press("right")
        assert row(app, "vdepth").value == "8-bit 4:2:0" and not row(app, "vdepth").usable
        await change(app, pilot, "encoder", "软件编码")
        assert row(app, "vdepth").usable and row(app, "encoder").note.startswith("x264 · ")
        app.compress("video", rate=20)
        await reach(app, pilot, "vcodec")
        await pilot.press("right", "left", "left", "left", "right")
        assert app.project.export.video == vars(compress.Video("h265", 12.5, 1080, "420-10", True))
        monkeypatch.setattr(compress, "_encoders", lambda: [])
        app.show_export()
        assert not row(app, "encoder").usable and row(app, "encoder").note == "x265"
        await pilot.press("down")
        assert app.focused.current.id == "vdepth"


async def test_encoder_labels(show, monkeypatch):
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await aligned(app, pilot, show, "A.mp4", "mic.wav")
        app.go(tui.EXPORT)
        monkeypatch.setattr(compress, "_probe", lambda *args: True)
        for family, name in (("nvenc", "NVIDIA"), ("qsv", "Intel"), ("amf", "AMD")):
            monkeypatch.setattr(compress, "_encoders", lambda: [f"h264_{family}"])
            app.compress("video", codec="h264")
            app.show_export()
            assert row(app, "encoder").value == f"硬件编码（{name}）"
            assert row(app, "encoder").note == family.upper()
            assert "用时" not in dict(tui.pipeline.summary(app.project, **app.export_options()))


async def test_old_settings(show):
    p = project.create(show / "old.toml", [show / "A.mp4"], [show / "mic.wav"])
    p.export = project.Export(format="mkv", fast=False, video={"rate": 3.5}, sound={"kbps": 192, "rate": 32000})
    p.save()
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await drop(app, pilot, p.path)
        await finish(app, pilot)
        app.go(tui.EXPORT)
        assert [row(app, k).value for k in ("vcodec", "vrate", "acodec", "akbps", "arate", "format")] == [
            "H.265", "3.5 Mbps", "AAC", "192 kbps", "32 kHz", "MKV"]
        assert not app.export_options()["fast"] and row(app, "fast") is None
        await pilot.press("left", "right")
        assert row(app, "vrate").value == "3.5 Mbps"


async def test_audio_defaults_and_clipping(show, monkeypatch):
    app = tui.BootlegApp()
    async with app.run_test(size=(80, 24)) as pilot:
        await aligned(app, pilot, show, "A.mp4", "mic.wav")
        app.project.levels["mic1"].gain = 3
        monkeypatch.setattr(levels, "peak_after", lambda *args: 1.2)
        app.go(tui.EXPORT)
        await pilot.pause()
        assert row(app, "adepth").value == "24-bit" and row(app, "adepth").note == "源 16-bit"
        assert "音频将削波 +1.2 dBFS" in screen_text(app)
        assert color_of(app, "音频将削波")[0] == "amber"
        await change(app, pilot, "adepth", "32-bit float")
        assert "音频将削波" not in screen_text(app)
        await change(app, pilot, "acodec", "ALAC")
        assert row(app, "adepth").value == "24-bit" and "音频将削波" in screen_text(app)
        await change(app, pilot, "acodec", "PCM")
        assert row(app, "adepth").value == "32-bit float"
        await change(app, pilot, "adepth", "16-bit")
        await change(app, pilot, "audio", "混音")
        await reach(app, pilot, "mix-original")
        await pilot.press("right")
        await pilot.pause()
        assert app.export_options()["mix"] == {"original": 0, "mic1": 0}
        assert "音频将削波" not in screen_text(app) and "可用" in screen_text(app)


async def test_source_defaults_and_extensions(show):
    app = tui.BootlegApp()
    async with app.run_test(size=(80, 24)) as pilot:
        await aligned(app, pilot, show, "A.mp4", "mic.wav")
        p = app.project
        p.reference.media.video["codec_name"] = "vp9"
        app.go(tui.EXPORT)
        assert row(app, "format").value == "MKV"
        await change(app, pilot, "audio", "原声")
        assert row(app, "acodec").value == "FLAC"
        await change(app, pilot, "format", "MP4")
        assert row(app, "acodec").value == "ALAC"
        await change(app, pilot, "vcodec", "不输出")
        assert not p.export.sound and row(app, "adepth").value == "24-bit" and app.target.suffix == ".wav"
        app.set_output(str(show / "own.flac"))
        assert row(app, "acodec").value == row(app, "format").value == "FLAC"
        app.set_output(str(show / "own.m4a"))
        assert row(app, "acodec").value == "AAC"
        await pilot.press("left")
        assert app.target.name == "own.mp4" and row(app, "acodec").value == "AAC"


async def test_pcm_source(show):
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await aligned(app, pilot, show, "mic.wav")
        stream = app.project.mic1[0].media.audio[0]
        stream.update(codec_name="pcm_f32le", sample_fmt="flt", sample_rate="96000")
        app.go(tui.EXPORT)
        assert [row(app, k).value for k in ("acodec", "adepth", "arate")] == ["PCM", "32-bit float", "96 kHz"]
        await change(app, pilot, "acodec", "AAC")
        assert row(app, "arate").value == "48 kHz" and row(app, "arate").note == "源 96 kHz"
        await change(app, pilot, "acodec", "PCM")
        assert row(app, "arate").value == "96 kHz"
        stream.update(sample_rate="44100")
        app.show_export()
        assert row(app, "arate").value == "44.1 kHz" and not row(app, "arate").usable
