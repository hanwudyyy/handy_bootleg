"""只用键盘走完全部操作：每个测试里都没有鼠标点击，也不直接改控件。"""

import shutil
import subprocess

import pytest
from textual.events import Key

from bootleg import ffmpeg, tui
from test_multicam import cameras, show, source  # noqa: F401
from test_tui import (
    SIZE, aligned, assert_palette, change, file_menu, finish, pick, reach, row, screen_text, type_in, write,
)


async def press(pilot, *keys):
    await pilot.press(*keys)
    await pilot.pause()


@pytest.mark.parametrize("size", [SIZE, (80, 24)])
async def test_whole_film(show, size, monkeypatch):
    """从空白界面开始：添加、对齐、调电平、切换画面、改导出参数、导出。"""
    folder = show / "in"
    folder.mkdir()
    for name in ("A.mp4", "B.mp4", "P.mp4", "mic.wav"):
        shutil.copy(show / name, folder / name)
    monkeypatch.chdir(folder)
    app = tui.BootlegApp()
    async with app.run_test(size=size) as pilot:
        await press(pilot, "enter")  # 添加文件
        await pilot.pause(0.4)
        assert isinstance(app.screen, tui.Picker)
        await press(pilot, "down", "space", "space", "space", "space")
        assert screen_text(app).count("✓") >= 4
        await press(pilot, "enter")
        assert {c.file.name for c in app.project.files} == {"A.mp4", "B.mp4", "P.mp4", "mic.wav"}
        await press(pilot, "enter")  # 焦点已经在“对齐”上
        await finish(app, pilot)
        await press(pilot, "enter")
        assert app.ready and len(app.project.lanes) == 2

        await press(pilot, "tab")  # 电平
        await type_in(app, pilot, "gain", "-2")
        await press(pilot, "tab")  # 时间线：移到两路都有画面的地方，换一路
        both = next(c for c in app.project.videos if c.file.name == "P.mp4")
        while app.cursor_time < both.position + 3:
            await pilot.press("right")
        now = next(x.video for x in app.project.scenes() if x.start <= app.cursor_time < x.end)
        await press(pilot, str(3 - now))
        assert [c.video for c in app.project.cuts] == [3 - now]
        await press(pilot, "tab", "right")  # 导出：重编码
        assert app.project.export.video["codec"] == "h265"
        await change(app, pilot, "acodec", "AAC")
        await change(app, pilot, "format", "MP4")
        await type_in(app, pilot, "vrate", "2")
        assert row(app, "acodec").value == "AAC" and row(app, "format").value == "MP4"
        await press(pilot, "end", "down")
        assert app.focused.id == "export"
        await press(pilot, "enter")
        await finish(app, pilot)
        assert app.outputs, app.messages[-1]
        made = ffmpeg.probe(app.outputs[0])
        assert made.video["codec_name"] == "hevc" and made.audio[0]["codec_name"] == "aac"
        assert app.outputs[0].suffix == ".mp4"


async def test_files_page(show):
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await aligned(app, pilot, show, "A.mp4", "B.mp4", "C.mp4", "P.mp4", "mic.wav")
        assert app.focused.id == "files"
        await press(pilot, "home")
        name = app.clip.file.name
        await file_menu(app, pilot, name, "视频 3")
        await finish(app, pilot)
        assert app.lane(next(c for c in app.project.videos if c.file.name == name)) == 2
        await press(pilot, "end", "enter")  # 最后一个是录音
        assert app.clip.file.name == "mic.wav"
        await pick(app, pilot, "起始位置")
        await write(pilot, app, "0:01.5")
        await finish(app, pilot)
        assert app.project.mic1[0].position == 1.5 and "起始 0:01.500" in screen_text(app)
        before = len(app.project.files)
        await press(pilot, "delete")
        await finish(app, pilot)
        assert len(app.project.files) == before - 1 and app.focused.id == "files"


async def test_timeline_keys(show):
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await aligned(app, pilot, show, "A.mp4", "B.mp4", "P.mp4", "mic.wav")
        await press(pilot, "tab", "tab")
        assert app.focused.id == "timeline"
        app.move_cursor(25)
        now = next(x.video for x in app.project.scenes() if x.start <= 25 < x.end)
        await press(pilot, "enter")
        await pick(app, pilot, f"视频 {3 - now}")
        assert app.project.cuts and "切换点" in screen_text(app)
        await press(pilot, "delete")
        assert not app.project.cuts
        await press(pilot, str(3 - now))
        assert app.project.cuts
        wide = app.view[1] - app.view[0]
        await press(pilot, "plus")
        assert app.view[1] - app.view[0] < wide
        await press(pilot, "enter")
        await pick(app, pilot, "删除切换点")
        assert not app.project.cuts and app.focused.id == "timeline"


async def test_gap_picture(show):
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=red:s=160x120", "-frames:v", "1",
                    str(show / "red.png")], check=True)
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await aligned(app, pilot, show, "A.mp4", "C.mp4", "mic.wav")
        assert app.project.visuals()  # A 和 C 之间没有画面
        app.go(tui.TIMELINE)
        await press(pilot, "enter")
        assert len(app.screen_stack) == 1 and "没有可编辑" in app.messages[-1]
        await press(pilot, "n", "enter")
        await pick(app, pilot, "图片…")
        await pilot.pause(0.3)
        assert isinstance(app.screen, tui.Picker) and "mic.wav" not in screen_text(app)
        await press(pilot, "down", "enter")
        assert app.project.gap_picture(1).name == "red.png"
        await press(pilot, "enter")
        await pick(app, pilot, "黑场")
        assert app.project.gap_picture(1) is None


async def test_levels_and_export(show):
    app = tui.BootlegApp()
    async with app.run_test(size=(80, 24)) as pilot:
        await aligned(app, pilot, show, "A.mp4", "B.mp4", "mic.wav")
        await press(pilot, "tab")
        assert app.page == tui.LEVELS and app.focused.id == "level"
        await type_in(app, pilot, "gain", "-3")
        assert app.project.levels[app.track].gain == -3
        await press(pilot, "a")
        assert app.project.levels[app.track].gain != -3
        await press(pilot, "up", "right")  # 列表往上是波形，再往上是音轨
        assert app.focused.id == "waves" and app.cursor_time > 0
        await press(pilot, "up", "left")
        assert app.focused.id == "track" and app.track == "original"

        await press(pilot, "tab", "tab")
        assert app.page == tui.EXPORT
        assert app.focused.id == "options" and app.query_one("#options").current.id == "vcodec"
        await press(pilot, "down")
        assert app.focused.current.id == "audio"
        await change(app, pilot, "acodec", "AAC")
        await type_in(app, pilot, "range", "0:05 - 0:12")
        await reach(app, pilot, "attach")
        await press(pilot, "enter", "space", "enter")  # 多选
        assert row(app, "attach").value == "原声"
        await press(pilot, "end")
        assert "路径" in screen_text(app)  # 滚到了最后一行
        assert_palette(app)
        options = app.export_options()
        assert options["start"] == 5 and options["end"] == 12 and options["attach"] == ["original"]
        assert "video" not in options and options["sound"]["codec"] == "aac"
        await press(pilot, "f6")
        await finish(app, pilot)
        assert app.outputs, app.messages[-1]
        made = ffmpeg.probe(app.outputs[0])
        assert len(made.audio) == 2 and made.audio[0]["codec_name"] == "aac"


async def test_help_log_and_preview(show, monkeypatch):
    app = tui.BootlegApp()
    async with app.run_test(size=(80, 24)) as pilot:
        await press(pilot, "question_mark")
        assert isinstance(app.screen, tui.LogView) and "通用" in screen_text(app)
        await press(pilot, *["down"] * 40)
        await pilot.pause(0.5)
        assert "功能键" in screen_text(app)
        await press(pilot, "escape")
        assert app.focused.id == "files"
        await aligned(app, pilot, show, "A.mp4", "mic.wav")
        played = []
        monkeypatch.setattr(app, "play", played.append)
        for page in range(4):  # 每一页都能用空格听
            app.go(page)
            await press(pilot, "space")
            await finish(app, pilot)
            assert len(played) == page + 1 and played[-1][-1].endswith("preview.mkv" if page else "check.wav")
        await press(pilot, "escape", "l")
        assert isinstance(app.screen, tui.LogView)


@pytest.mark.parametrize("size", [SIZE, (80, 24)])
async def test_every_control_is_reachable(show, size):
    """每一页的每个控件、每一行参数都能用 ↑↓ 走到，走到时都在屏幕里；焦点从不丢失。"""
    app = tui.BootlegApp()
    async with app.run_test(size=size) as pilot:
        await aligned(app, pilot, show, "A.mp4", "B.mp4", "P.mp4", "mic.wav")
        for page in range(4):
            app.go(page)
            if page == tui.EXPORT:
                await change(app, pilot, "vcodec", "H.264")
                await change(app, pilot, "audio", "混音")
            await pilot.pause()
            root = app.query_one(f"#page{page}")
            wanted = {w.id for w in root.query("*") if w.can_focus and w.region.area}
            wanted |= {r.id for rows in root.query(tui.Rows) for r in rows.items if r.usable}
            await press(pilot, *["up"] * 30)
            seen = set()
            for _ in range(40):
                focus = app.focused
                seen.add(focus.id)
                if isinstance(focus, tui.Rows):
                    seen.add(focus.current.id)
                    line = next(y for y, (i, _) in enumerate(focus.lines()) if i == focus.at)
                    assert app.query_one("#pages").region.contains(focus.region.x, focus.region.y + line), focus.current.id
                await press(pilot, "down")
            assert seen == wanted, page
            assert_palette(app)


async def test_tab_goes_round_to_first_export_parameter(show):
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await aligned(app, pilot, show, "A.mp4", "B.mp4", "mic.wav")
        await press(pilot, "shift+tab")
        assert app.page == tui.EXPORT
        await reach(app, pilot, "range")
        await press(pilot, "tab")
        assert app.page == tui.FILES
        await press(pilot, "shift+tab")
        assert app.focused.id == "options" and app.focused.current.id == "vcodec"
        await press(pilot, "up")  # 最上面再往上是最下面的按钮
        assert app.focused.id == "export"
        await press(pilot, "down")
        assert app.focused.id == "options" and app.focused.current.id == "vcodec"


async def test_typing_numbers(show):
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await aligned(app, pilot, show, "A.mp4", "B.mp4", "mic.wav")
        app.go(tui.EXPORT)
        await change(app, pilot, "vcodec", "H.264")
        await reach(app, pilot, "vrate")
        assert "0–9 输入" in screen_text(app)
        for key in "12.5":  # 连续输入，不等输入框绘制出来
            app.post_message(Key("full_stop" if key == "." else key, key))
        app.post_message(Key("enter", "\r"))
        await pilot.pause()
        assert row(app, "vrate").value == "12.5 Mbps" and app.focused.id == "options"
        await press(pilot, "enter", *"8", "enter")  # 按回车打开时原来的内容是选中的，键入就替换
        assert row(app, "vrate").value == "8 Mbps"
        await press(pilot, "9", "tab", "shift+tab")
        assert not app.editing and app.focused.id == "options" and app.focused.current.id == "vcodec"
        await reach(app, pilot, "vrate")
        await press(pilot, "3", "escape")
        assert row(app, "vrate").value == "9 Mbps"
        await reach(app, pilot, "vcodec")
        await press(pilot, "5")  # 不是数值的行不受影响
        assert app.focused.id == "options" and not app.editing


async def test_moving_along_the_timeline(show):
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await aligned(app, pilot, show, "A.mp4", "C.mp4", "mic.wav")
        app.go(tui.TIMELINE)
        p = app.project
        edges = sorted({0.0, p.end, *(s.start for s in p.scenes()), *(a for a, *_ in p.visuals())})
        assert len(edges) > 3
        await press(pilot, "home")
        seen = [app.cursor_time]
        for _ in edges[1:]:
            await press(pilot, "down")
            seen.append(app.cursor_time)
        assert seen == pytest.approx(edges)
        for t in edges[-2::-1]:
            await press(pilot, "up")
            assert app.cursor_time == pytest.approx(t)
        await press(pilot, "full_stop", "full_stop", "，")  # 中文逗号也算
        assert app.cursor_time == pytest.approx(1)
        await press(pilot, "g", *"0:x", "enter")
        assert isinstance(app.screen, tui.Ask) and "无效时间" in screen_text(app)
        await press(pilot, *["backspace"] * 3, *"0：07.5", "enter")
        assert len(app.screen_stack) == 1 and app.cursor_time == 7.5
        await press(pilot, "G", "escape")
        assert len(app.screen_stack) == 1 and app.focused.id == "timeline"


async def test_wide_punctuation_and_capitals(show):
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await press(pilot, "shift+tab", "tab")
        assert app.page == tui.FILES and app.focused.id == "files"
        for key in "？L":
            await press(pilot, key)
            assert isinstance(app.screen, tui.LogView)
            await press(pilot, key)
            assert len(app.screen_stack) == 1
        await aligned(app, pilot, show, "A.mp4", "mic.wav")
        app.go(tui.TIMELINE)
        wide = app.view
        await press(pilot, "＋")
        assert app.view != wide
        await press(pilot, "－")
        assert app.view == wide


async def test_picker_keys(show, monkeypatch):
    monkeypatch.chdir(show)
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await press(pilot, "a")
        await pilot.pause(0.4)
        tree = app.screen.query_one("MediaTree")
        await press(pilot, "slash", "escape")  # 先从路径框回到列表
        assert isinstance(app.screen, tui.Picker) and app.focused is tree
        await press(pilot, "、", "down")
        assert app.focused is tree
        await press(pilot, "left")  # 到上级目录，焦点还在列表里
        assert tree.path == show.parent and app.focused is tree
        await press(pilot, "escape")
        assert len(app.screen_stack) == 1
