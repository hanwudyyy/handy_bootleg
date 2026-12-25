"""导出页的三个预设，以及收起来的细项。"""

import pytest

from bootleg import ffmpeg, project, tui
from bootleg.compress import Video
from test_keyboard import choose, press, reach
from test_multicam import cameras, show, source  # noqa: F401
from test_tui import SIZE, aligned, assert_no_color, finish, screen_text


def preset(app):
    return app.query_one("#preset").pressed_index


@pytest.mark.parametrize("size", [SIZE, (80, 24)])
async def test_presets_by_keyboard(show, size, monkeypatch):
    monkeypatch.setattr(project.Project, "_light", lambda self, clip, video: False)
    app = tui.BootlegApp()
    async with app.run_test(size=size) as pilot:
        await aligned(app, pilot, show, "A.mp4", "mic.wav")
        app.go(tui.EXPORT)
        await pilot.pause()
        text = screen_text(app)
        assert preset(app) == 0 and app.focused.id == "preset" and "画面不重编码" in text
        assert all(name in text for name in tui.PRESETS) and "视频编码" not in text and "保存到" in text
        assert_no_color(app)
        await choose(app, pilot, "preset", 1)
        e = app.project.export
        assert e.format == "mp4" and Video(**e.video).codec == "h264" and e.sound["codec"] == "aac"
        assert app.query_one("#output").value.endswith("A_synced.mp4") and "Mbps" in screen_text(app)
        await choose(app, pilot, "preset", 2)
        assert app.query_one("#output").value.endswith("A_synced.wav") and not e.sound

        await reach(app, pilot, "more")
        await press(pilot, "enter")
        assert app.query_one("#details").display and str(app.query_one("#more").label) == "[收起]"
        app.query_one("#preset").focus()
        await choose(app, pilot, "preset", 0)
        await choose(app, pilot, "format", 2)  # 换成 mov 仍然是原样存档，再点一次预设也不改回去
        assert preset(app) == 0 and app.project.format == "mov"
        app.query_one("#preset").focus()
        await choose(app, pilot, "acodec", 1)
        assert preset(app) == -1 and "自己调的设置" in str(app.query_one("#presethint").render())
        app.query_one("#preset").focus()
        await choose(app, pilot, "preset", 0)
        assert app.project.format == "mov" and not app.project.export.sound
        await choose(app, pilot, "acodec", 1)
    app = tui.BootlegApp()
    async with app.run_test(size=size) as pilot:  # 不是预设的工程，打开就能看到细项
        app.open_project(show / "A.toml")
        await finish(app, pilot)
        app.go(tui.EXPORT)
        await pilot.pause()
        assert preset(app) == -1 and app.query_one("#details").display and app.query_one("#acodec").pressed_index == 1
        assert_no_color(app)


async def test_sharing_leaves_a_small_file_alone(show, monkeypatch):
    monkeypatch.setattr(Video, "mbps", lambda self, stream: 50.0)  # 测试视频的画面太小，换算出的码率不到它本来的
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await aligned(app, pilot, show, "A.mp4", "mic.wav")
        app.go(tui.EXPORT)
        app.press("preset", 1)
        await pilot.pause()
        light = ffmpeg.probe(show / "A.mp4").video["codec_name"] == "h264"
        assert light and preset(app) == 1 and not app.project.export.video and "不重编码" in screen_text(app)
        await pilot.press("f6")
        await finish(app, pilot)
    made = ffmpeg.probe(app.outputs[0])
    assert (made.video["codec_name"], made.audio[0]["codec_name"]) == ("h264", "aac")


async def test_recordings_only(show):
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await aligned(app, pilot, show, "mic.wav")
        app.go(tui.EXPORT)
        await pilot.pause()
        assert preset(app) == 2 and "原样存档" not in screen_text(app)
        app.press("preset", 1)
        await pilot.pause()
        assert app.project.format == "mp4" and preset(app) == 1 and not app.project.export.video
