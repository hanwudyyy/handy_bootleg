"""只用键盘走完全部操作：每个测试里都没有鼠标点击，也不直接改控件。"""

import shutil
import subprocess

import pytest
from textual.widgets import Checkbox, Input

from bootleg import ffmpeg, tui
from test_multicam import cameras, show, source  # noqa: F401
from test_tui import SIZE, aligned, assert_no_color, finish, screen_text


async def press(pilot, *keys):
    await pilot.press(*keys)
    await pilot.pause()


async def reach(app, pilot, id, key="tab"):
    """用 Tab 走到某个控件。"""
    for _ in range(40):
        if app.focused is not None and app.focused.id == id:
            return
        await pilot.press(key)
    raise AssertionError(f"走不到 {id}")


async def write(app, pilot, id, text):
    await reach(app, pilot, id)
    await pilot.press("end", *["backspace"] * len(app.focused.value), *text, "enter")
    await pilot.pause()


async def choose(app, pilot, id, index):
    await reach(app, pilot, id)
    for _ in range(12):
        if app.focused._selected == index:
            break
        await pilot.press("right")
    await press(pilot, "enter")
    assert app.query_one(f"#{id}").pressed_index == index


@pytest.mark.parametrize("size", [SIZE, (80, 24)])
async def test_whole_film(show, size, monkeypatch):
    """从空白界面开始：添加、对齐、改归属、切换画面、放图片、调电平、改导出设置、导出。"""
    folder = show / "in"
    folder.mkdir()
    for name in ("A.mp4", "B.mp4", "P.mp4", "mic.wav"):
        shutil.copy(show / name, folder / name)
    monkeypatch.chdir(folder)
    app = tui.BootlegApp()
    async with app.run_test(size=size) as pilot:
        # 路径框里直接按回车打开浏览窗口，勾选四个文件一起添加（图片不在列表里）
        await press(pilot, "enter")
        await pilot.pause(0.4)
        assert isinstance(app.screen, tui.Picker)
        await press(pilot, "down", "space", "space", "space", "space")
        assert screen_text(app).count("[x]") >= 4
        await press(pilot, "enter")
        assert {c.file.name for c in app.project.files} == {"A.mp4", "B.mp4", "P.mp4", "mic.wav"}
        await press(pilot, "f5")
        await finish(app, pilot)
        assert app.ready and len(app.project.lanes) == 2

        await press(pilot, "f3")  # 时间线：移到两路都有画面的地方，换一路
        both = next(c for c in app.project.videos if c.file.name == "P.mp4")
        while app.cursor_time < both.position + 3:
            await pilot.press("right")
        now = next(x.video for x in app.project.scenes() if x.start <= app.cursor_time < x.end)
        await press(pilot, str(3 - now))
        assert [c.video for c in app.project.cuts] == [3 - now]
        await press(pilot, "f3")  # 电平
        await write(app, pilot, "gain", "-2")
        await press(pilot, "f3")  # 导出
        await reach(app, pilot, "more")
        await press(pilot, "enter")
        await choose(app, pilot, "vcodec", 1)
        await choose(app, pilot, "vrate", 3)
        await write(app, pilot, "mbps", "2")
        await choose(app, pilot, "acodec", 1)
        await choose(app, pilot, "format", 1)
        await press(pilot, "f6")
        await finish(app, pilot)
        made = ffmpeg.probe(app.outputs[0])
        assert made.video["codec_name"] == "hevc" and made.audio[0]["codec_name"] == "aac"
        assert app.outputs[0].suffix == ".mp4"


async def test_files_page(show):
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await aligned(app, pilot, show, "A.mp4", "B.mp4", "C.mp4", "P.mp4", "mic.wav")
        await press(pilot, "escape")
        assert app.focused.id == "files"
        await press(pilot, "home", *["up"] * 6, "enter")  # 选中第一个，回车去改归属
        assert app.focused.id == "mic"
        name = app.clip.file.name
        await choose(app, pilot, "mic", 2)
        await finish(app, pilot)
        assert app.lane(next(c for c in app.project.videos if c.file.name == name)) == 2
        await press(pilot, "escape", *["down"] * 6, "enter")  # 最后一个是录音
        assert app.clip.file.name == "mic.wav" and app.focused.id == "mic"
        await write(app, pilot, "position", "0:01.5")
        await finish(app, pilot)
        assert app.project.mic1[0].position == 1.5
        await press(pilot, "escape")
        before = len(app.project.files)
        await press(pilot, "delete")
        await finish(app, pilot)
        assert len(app.project.files) == before - 1 and app.focused is not None


async def test_timeline_keys_work_from_any_control(show):
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await aligned(app, pilot, show, "A.mp4", "B.mp4", "P.mp4", "mic.wav")
        await press(pilot, "f3")
        assert app.focused.id == "timeline"
        app.move_cursor(25)
        await choose(app, pilot, "lane", 1)
        assert app.focused.id == "lane" and app.project.cuts
        await press(pilot, "delete")  # 焦点还在选项上
        assert not app.project.cuts
        await reach(app, pilot, "lane")
        await press(pilot, "2")
        assert app.project.cuts
        wide = app.view[1] - app.view[0]
        await press(pilot, "plus")
        assert app.view[1] - app.view[0] < wide
        await reach(app, pilot, "unswitch")
        await press(pilot, "enter")
        assert not app.project.cuts and app.focused.id == "timeline"


async def test_gap_picture(show):
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=red:s=160x120", "-frames:v", "1",
                    str(show / "red.png")], check=True)
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await aligned(app, pilot, show, "A.mp4", "C.mp4", "mic.wav")
        assert app.project.visuals()  # A 和 C 之间没有画面
        await press(pilot, "f3", "n")
        await write(app, pilot, "image", str(show / "red.png"))
        assert app.project.gap_picture(1).name == "red.png"
        await choose(app, pilot, "picture", 0)
        assert app.project.gap_picture(1) is None


async def test_levels_and_export(show):
    app = tui.BootlegApp()
    async with app.run_test(size=(80, 24)) as pilot:
        await aligned(app, pilot, show, "A.mp4", "B.mp4", "mic.wav")
        await press(pilot, "f3", "f3")
        assert app.page == tui.LEVELS and app.focused.id == "waves"
        await write(app, pilot, "gain", "-3")
        assert app.project.levels[app.track].gain == -3
        await reach(app, pilot, "autogain")
        await press(pilot, "enter")
        assert app.project.levels[app.track].gain != -3
        await choose(app, pilot, "track", 0)
        assert app.track == "original"

        await press(pilot, "f3")
        assert app.page == tui.EXPORT and app.focused.id == "preset"
        await press(pilot, "down")  # 换行：预设 → 声音 → 开始 → 结束 → 更多设置
        assert app.focused.id == "audio"
        await press(pilot, "down", *"0:05", "down", *"0:12", "down", "enter")
        assert app.focused.id == "more" and app.query_one("#details").display
        await press(pilot, "down", "down")  # 导出 → 附带 → 录音中断
        assert app.focused.id == "attach-original"
        await press(pilot, "space", "down")
        assert app.focused.id == "fill" and app.query_one("#attach-original").value
        await press(pilot, "down")
        assert app.focused.id == "vcodec"
        await press(pilot, *["up"] * 5)
        assert app.focused.id == "end"
        await choose(app, pilot, "acodec", 1)
        await choose(app, pilot, "format", 1)
        page = app.query_one("#page3")
        await press(pilot, "home", "pagedown")
        await pilot.pause(0.5)
        assert page.scroll_y > 0
        assert_no_color(app)
        options = app.export_options()
        assert options["start"] == 5 and options["end"] == 12 and options["attach"] == ["original"]
        await press(pilot, "f6")
        await finish(app, pilot)
        made = ffmpeg.probe(app.outputs[0])
        assert len(made.audio) == 2 and made.audio[0]["codec_name"] == "aac"


async def test_help_log_and_preview(show, monkeypatch):
    app = tui.BootlegApp()
    async with app.run_test(size=(80, 24)) as pilot:
        await press(pilot, "f1")
        assert isinstance(app.screen, tui.LogView) and "所有页面" in screen_text(app)
        assert_no_color(app)
        await press(pilot, *["down"] * 25)
        await pilot.pause(0.5)
        assert "导出页" in screen_text(app)
        await press(pilot, "escape")
        assert app.focused.id == "path"
        await aligned(app, pilot, show, "A.mp4", "mic.wav")
        played = []
        monkeypatch.setattr(app, "play", played.append)
        for page in range(3):  # 每一页都能预览，导出页也行
            await press(pilot, "f3", "f4")
            await finish(app, pilot)
            assert len(played) == page + 1
        await press(pilot, "escape", "l")
        assert isinstance(app.screen, tui.LogView)


@pytest.mark.parametrize("size", [SIZE, (80, 24)])
async def test_every_control_is_reachable(show, size):
    """每一页看得见的控件都能用 Tab 走到；页签和底部按钮有功能键，不占位置；焦点从不丢失。"""
    app = tui.BootlegApp()
    async with app.run_test(size=size) as pilot:
        await aligned(app, pilot, show, "A.mp4", "B.mp4", "P.mp4", "mic.wav")
        for page in range(4):
            app.go(page)
            if page == tui.EXPORT:
                app.details = True
                app.press("vcodec", 1)
                app.press("acodec", 2)
                app.press("audio", tui.SOUNDS.index("mix"))
            await pilot.pause()
            root = app.query_one(f"#page{page}")
            wanted = {w.id for w in root.query("Button, Choice, Input, Checkbox, DataTable, Canvas")
                      if w.region.area and not w.disabled and all(a.display for a in (w, *w.ancestors) if a is not app)}
            seen = []
            for _ in range(60):
                await pilot.press("tab")
                assert app.focused is not None
                if app.focused.id in seen:
                    break
                seen.append(app.focused.id)
            assert set(seen) == wanted, page
            for _ in range(60):  # 方向键不会把焦点弄丢
                await pilot.press("down")
                assert app.focused is not None
