"""导出方式：无重编码、重编码、仅音频，以及各自列出的参数。"""

import pytest

from bootleg import compress, ffmpeg, tui
from test_multicam import cameras, show, source  # noqa: F401
from test_tui import SIZE, aligned, assert_palette, change, finish, method, row, screen_text


@pytest.mark.parametrize("size", [SIZE, (80, 24)])
async def test_each_method_lists_its_parameters(show, size):
    app = tui.BootlegApp()
    async with app.run_test(size=size) as pilot:
        await aligned(app, pilot, show, "A.mp4", "mic.wav")
        app.go(tui.EXPORT)
        await pilot.pause()
        text = screen_text(app)
        assert all(name in text for name in ("无重编码", "重编码", "仅音频")) and app.project.method == "copy"
        assert row(app, "vcodec").value == "复制" and row(app, "vcodec").note.startswith("H.264 · 160×120 · 25p · ")
        assert not row(app, "vcodec").usable and not row(app, "acodec").usable and row(app, "vrate") is None
        assert (row(app, "acodec").value, row(app, "acodec").note) == ("FLAC", "无损 · 16-bit · 48 kHz")
        assert row(app, "output").value.endswith("A_synced.mkv") and "可用" in text
        assert_palette(app)

        await method(app, pilot, "重编码")
        e = app.project.export
        assert e.format == "mp4" and e.video["codec"] == "h264" and e.sound["codec"] == "aac"
        assert [row(app, id).value for id in ("vcodec", "vheight", "acodec", "akbps", "arate", "format")] == [
            "H.264", "160×120", "AAC", "256 kbps", "48 kHz", "MP4"]
        assert row(app, "vrate").value.endswith("Mbps") and row(app, "vrate").note.startswith("源 ")
        assert row(app, "output").value.endswith("A_synced.mp4")
        assert_palette(app)
        await change(app, pilot, "acodec", "PCM")
        await change(app, pilot, "adepth", "16-bit")
        assert app.project.export.sound["depth"] == 16

        await method(app, pilot, "仅音频")
        assert row(app, "vcodec") is None and row(app, "output").value.endswith("A_synced.wav") and not e.sound
        assert [row(app, id).value for id in ("acodec", "adepth", "arate", "format")] == ["PCM", "24-bit", "48 kHz", "WAV"]
        await change(app, pilot, "acodec", "AAC")
        assert row(app, "format").value == "M4A" and row(app, "output").value.endswith(".m4a")

        await method(app, pilot, "重编码")  # 改过的参数还在
        assert row(app, "acodec").value == "PCM" and row(app, "adepth").value == "16-bit"
        await method(app, pilot, "无重编码")
        assert app.project.format == "mkv" and not app.project.export.sound
        await change(app, pilot, "format", "MOV")  # 只换容器仍然是无重编码
        assert app.project.method == "copy" and row(app, "acodec").value == "ALAC"


async def test_each_part_can_be_left_alone(show):
    """重编码时，视频和音频可以只动一项；两项都不动就是无重编码。"""
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await aligned(app, pilot, show, "A.mp4", "mic.wav")
        app.go(tui.EXPORT)
        await method(app, pilot, "重编码")
        await change(app, pilot, "acodec", "ALAC")
        assert app.project.method == "encode" and not app.project.export.sound and row(app, "akbps") is None
        await change(app, pilot, "vcodec", "复制")
        assert app.project.method == "copy" and app.focused.id == "options"
        await method(app, pilot, "重编码")
        await change(app, pilot, "vcodec", "复制")
        await pilot.press("f6")
        await finish(app, pilot)
    made = ffmpeg.probe(app.outputs[0])
    assert (made.video["codec_name"], made.audio[0]["codec_name"]) == ("h264", "aac")
    assert made.video["extradata_hash"] == ffmpeg.probe(show / "A.mp4").video["extradata_hash"]  # 画面是原来的


async def test_recordings_only(show):
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await aligned(app, pilot, show, "mic.wav")
        app.go(tui.EXPORT)
        await pilot.pause()
        assert app.project.methods == ["encode", "sound"] and app.project.method == "sound"
        assert "无重编码" not in screen_text(app)
        await method(app, pilot, "重编码")
        assert app.project.format == "mp4" and not app.project.export.video and row(app, "pictures").value == "黑场"
        assert_palette(app)


async def test_bitrate_steps(show):
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await aligned(app, pilot, show, "A.mp4", "mic.wav")
        app.go(tui.EXPORT)
        await method(app, pilot, "重编码")
        app.compress("video", rate=7.5)
        await change(app, pilot, "vrate", "8 Mbps")
        assert app.project.export.video["rate"] == 8
        steps = len(app.history)
        await pilot.press("right", "right", "right")
        await pilot.pause()
        assert row(app, "vrate").value == "16 Mbps" and len(app.history) == steps  # 连续调整算一步
        await pilot.press("ctrl+z")
        await finish(app, pilot)
        assert app.project.export.video["codec"] == "h264" and app.project.export.video["rate"] != 16
        assert compress.Video(**app.project.export.video)
