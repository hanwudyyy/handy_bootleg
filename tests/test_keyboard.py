"""只用键盘走完全部操作：每个测试里都没有鼠标点击，也不直接改控件。"""

import shutil
import subprocess

import pytest
from textual.events import Key, Paste

from bootleg import ffmpeg, project, tui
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
            if page == 0:
                assert played[0][-1].endswith("check.wav")
            else:
                assert not app.live.paused
                await press(pilot, "space")
                assert app.live.paused and len(played) == 1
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
        edges = [*(a for a, *_ in p.parts()), p.end]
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
        await press(pilot, "tab", "tab", "tab", "full_stop", "full_stop", "，")  # 电平页；中文逗号也算
        assert app.page == tui.LEVELS and app.cursor_time == pytest.approx(max(0.2, app.canvas.scale))
        await press(pilot, "tab")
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


def lines(app):
    return app.query_one("#parts").render().plain.splitlines()


def edge(app):
    return app.query_one("#edge").render().plain


async def test_segments_and_trimming(show):
    """列表跟着光标；I、O 裁切开头结尾，逗号句号微调光标处或前面最近的边界，连续按算一步撤销。"""
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await aligned(app, pilot, show, "A.mp4", "B.mp4", "C.mp4", "P.mp4", "mic.wav")  # A 0–30，P 20–85，B 45–75，C 75–95
        app.go(tui.TIMELINE)
        await press(pilot, "home")
        p = app.project
        assert [(s.clip.file.stem, round(a)) for a, _, s, _ in p.parts()] == [("A", 0), ("P", 30), ("B", 45), ("C", 75)]
        assert [line.split() for line in lines(app)] == [
            [">", "1", "视频", "1", "0:00", "0:30"], ["2", "视频", "2", "0:30", "0:15"],
            ["3", "视频", "1", "0:45", "0:30"], ["4", "视频", "1", "1:15", "0:20"]]
        assert edge(app).split() == ["0:00.000", "开头"]
        await press(pilot, "down")
        assert lines(app)[1].startswith("> 2") and "自动切换  视频 1 → 2 · 视频 1 无画面" in edge(app)
        await press(pilot, "comma")  # 自动换过来的，也能提前
        assert app.cursor_time == pytest.approx(28, abs=0.01) and app.row_at == 1 and edge(app).startswith("0:28.000  切换点")
        await press(pilot, "，", "。", "full_stop")
        assert app.cursor_time == pytest.approx(30, abs=0.01)
        await press(pilot, "comma", "comma", "ctrl+z")
        await finish(app, pilot)
        p = app.project
        assert not p.cuts and p.parts()[1][0] == pytest.approx(30, abs=0.01)

        app.move_cursor(11.7)
        await press(pilot, "i")
        assert p.range[0] == pytest.approx(12, abs=0.002) and "偏移 +0.30 秒" in app.messages[-1]
        assert app.row_at == 0 and edge(app) == "0:12.000  开头  裁切 0:12.000"
        await press(pilot, "full_stop")
        assert app.cursor_time == p.range[0] == pytest.approx(14, abs=0.002)
        app.move_cursor(90)
        await press(pilot, "o", "comma", "comma")
        end = 90 - 2 * max(0.2, app.canvas.scale)
        assert app.cursor_time == p.range[1] == pytest.approx(end, abs=0.002)
        assert "结尾  裁切" in edge(app)
        app.go(tui.EXPORT)
        await pilot.pause()
        assert row(app, "range").value == "0:14–1:30"
        app.go(tui.TIMELINE)
        app.move_cursor(3)  # 裁掉的部分
        await press(pilot, "o")
        assert "开始须早于结束" in app.messages[-1] and p.range[1] == pytest.approx(end, abs=0.002)
        await press(pilot, "home", "i", "end", "o")
        assert p.range == (0, p.end) and not p.export.start and not p.export.end
        assert_palette(app)


async def test_cursor_steps(show):
    """逗号句号 1 秒，加 shift 为 0.2 秒；左右键 5 秒，加 shift 为 30 秒；放大后按比例减小；在边界上时逗号句号带着边界走。"""
    app = tui.BootlegApp()
    async with app.run_test(size=(80, 24)) as pilot:
        await aligned(app, pilot, show, "A.mp4", "B.mp4", "C.mp4", "P.mp4", "mic.wav")
        app.go(tui.TIMELINE)
        await pilot.pause()
        app.view = (0.0, 10.0 * app.canvas.columns)  # 一格 10 秒
        app.move_cursor(40)
        text = app.project.text()
        for keys, want in ((["full_stop"], 41), (["》"], 41.2), (["less_than_sign", "，"], 40), (["right"], 45), (["shift+left"], 15), (["greater_than_sign"], 15.2)):
            await press(pilot, *keys)
            assert app.cursor_time == pytest.approx(want), keys
        assert app.project.text() == text and edge(app) == "0:15.200  视频 1"  # 不在边界上，只移动光标
        app.move_cursor(app.project.parts()[1][0])
        await press(pilot, "less_than_sign")
        assert app.project.cuts and app.cursor_time == app.project.parts()[1][0] == pytest.approx(28, abs=0.01)
        await press(pilot, "right", "comma")
        assert app.project.parts()[1][0] == pytest.approx(28, abs=0.01) and app.cursor_time == pytest.approx(32, abs=0.01)
        app.view = (30.0, 30.0 + app.canvas.columns)  # 一格 1 秒
        for key, step in (("right", 1), ("shift+left", -6), ("full_stop", 0.2), ("greater_than_sign", 0.04)):
            before = app.cursor_time
            await press(pilot, key)
            assert app.cursor_time - before == pytest.approx(step, abs=0.001), key
        app.go(tui.LEVELS)
        await pilot.pause()
        app.view = (0.0, 10.0 * app.canvas.columns)
        app.move_cursor(app.project.parts()[1][0])
        await press(pilot, "full_stop")  # 电平页没有边界
        assert app.cursor_time == pytest.approx(29, abs=0.01) and app.project.parts()[1][0] == pytest.approx(28, abs=0.01)


async def test_several_selections(show):
    """I、O 标多处就是选段：V 换列表，回车填名称，粘贴名单，微调不越过相邻的，删除到剩一段时变回裁切。"""
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await aligned(app, pilot, show, "A.mp4", "B.mp4", "C.mp4", "P.mp4", "mic.wav")
        app.go(tui.TIMELINE)
        await press(pilot, "end", "V")
        assert app.listed == "parts" and not app.both  # 没有选段，V 不起作用
        for start, end in ((4, 25), (33, 50), (60, 90)):
            app.move_cursor(start)
            await press(pilot, "i")
            app.move_cursor(end)
            await press(pilot, "o")
        p = app.project
        near = [(k.start, k.end) for k in p.picks]
        assert near == [pytest.approx(x, abs=1.001) for x in ((4, 25), (33, 50), (60, 90))]
        assert app.listed == "picks" and "选段" in lines(app)[0] and "段落" in lines(app)[0]
        assert [line.split()[-3] for line in lines(app)[1:]] == ["未命名"] * 3 and lines(app)[3].startswith("> 03")
        assert "选段 03 结尾" in edge(app)

        app.move_cursor(40)
        await press(pilot, "enter")
        await press(pilot, *"song", "enter")
        assert p.picks[1].name == "song" and "02 song" in screen_text(app)
        app.post_message(Paste("1. First\n02、第二首\nThird\n多的一行"))
        await pilot.pause()
        assert [k.name for k in p.picks] == ["First", "第二首", "Third"] and "多出 1 行" in app.messages[-1]
        app.move_cursor(40)
        app.post_message(Paste("Only this"))
        await pilot.pause()
        assert [k.name for k in p.picks] == ["First", "Only this", "Third"]
        await press(pilot, "enter")
        app.screen.query_one("#answer").value = ""
        await press(pilot, "enter")
        assert p.picks[1].name == ""

        app.move_cursor(p.picks[1].end)
        await press(pilot, "comma")
        assert p.picks[1].end == app.cursor_time == pytest.approx(near[1][1] - max(0.2, app.canvas.scale), abs=0.002)
        await press(pilot, "up")
        assert app.cursor_time < near[1][1] - 1

        app.move_cursor(40)
        await press(pilot, "v")
        assert app.listed == "parts" and lines(app)[1:] and "视频 2" in "".join(lines(app))
        assert_palette(app)
        cuts = len(p.cuts)
        await press(pilot, "v", "delete")
        assert [k.name for k in p.picks] == ["First", "Third"] and len(p.cuts) == cuts
        app.move_cursor(70)
        await press(pilot, "delete")
        assert not p.picks and p.range == pytest.approx(near[0]) and not app.listed  # 只剩一段视频
        await press(pilot, "ctrl+z")
        await finish(app, pilot)
        assert [k.name for k in app.project.picks] == ["First", "Third"]


async def test_one_video_has_no_list(show):
    """一段视频、没有选段：没有列表，声音画得更高。"""
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await aligned(app, pilot, show, "A.mp4", "mic.wav")
        app.go(tui.TIMELINE)
        await pilot.pause()
        assert not app.listed and not app.query_one("#parts").display
        assert app.query_one("#timeline").plan(app.query_one("#timeline").room)[0] > 5
        assert edge(app).split() == ["0:00.000", "开头"]
        for start, end in ((2, 8), (12, 20)):
            app.move_cursor(start)
            await press(pilot, "i")
            app.move_cursor(end)
            await press(pilot, "o")
        assert app.listed == "picks" and not app.both and len(lines(app)) == 2


async def test_exporting_selections(show):
    """导出页：逐段是一个文件夹，合并范围是一个文件；已有的文件先问一次。"""
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await aligned(app, pilot, show, "A.mp4", "B.mp4", "C.mp4", "P.mp4", "mic.wav")
        p = app.project
        p.picks = [project.Pick(4, 10, "One"), project.Pick(40, 50)]
        app.go(tui.EXPORT)
        await pilot.pause()
        assert row(app, "merge").value == "逐段" and row(app, "merge").note == "2 个文件 · 共 0:16"
        assert row(app, "output").value.endswith("_synced/") and not any(r.id == "range" for r in app.query_one("#options").items)
        app.set_output(str(show / "Live 2.5"))
        assert app.target == show / "Live 2.5.mov" and row(app, "output").value.endswith("Live 2.5/")
        await press(pilot, "f6")
        await finish(app, pilot)
        folder = show / "Live 2.5"
        assert sorted(f.name for f in folder.iterdir()) == ["01 One.mov", "02.mov"] and app.outputs == [folder]
        assert ffmpeg.probe(folder / "01 One.mov").duration == pytest.approx(6, abs=0.1)
        await press(pilot, "f6")
        assert "2 个文件已存在" in screen_text(app)
        await press(pilot, "escape")
        await reach(app, pilot, "merge")
        await press(pilot, "right")
        assert p.export.merge and row(app, "merge").value == "合并范围" and row(app, "merge").note == "0:04–0:50"
        assert row(app, "output").value.endswith("Live 2.5.mov")


async def test_segments_can_be_clicked(show):
    app = tui.BootlegApp()
    async with app.run_test(size=(80, 24)) as pilot:
        await aligned(app, pilot, show, "A.mp4", "B.mp4", "C.mp4", "P.mp4", "mic.wav")
        app.go(tui.TIMELINE)
        await pilot.pause()
        await pilot.click("#parts", offset=(6, 2))
        assert app.row_at == 2 and app.cursor_time == app.project.parts()[2][0]
        assert app.focused.id == "timeline"
