"""Ctrl+Z：回到上一次改动之前，工程文件也跟着回去。"""

import pytest

from bootleg import project, tui
from test_project import folder, source  # noqa: F401
from test_tui import (  # noqa: F401
    SIZE, aligned, assert_palette, change, drop, file_menu, files, finish, row, type_in, write,
)


async def undo(app, pilot):
    await pilot.press("ctrl+z")
    await finish(app, pilot)


def saved(app):
    return app.project.path.read_text()


@pytest.mark.parametrize("size", [SIZE, (80, 24)])
async def test_every_kind_of_change(files, size):
    app = tui.BootlegApp()
    async with app.run_test(size=size) as pilot:
        await undo(app, pilot)
        assert "没有可撤销" in app.messages[-1]
        await aligned(app, pilot, files, "A.mp4", "B.mp4", "1a.wav", "2.wav")
        states = [saved(app)]

        def changed():
            assert saved(app) != states[-1]
            states.append(saved(app))

        app.go(tui.LEVELS)
        await type_in(app, pilot, "gain", "-7")
        changed()
        await pilot.press("left", "left", "left")  # 连续调整算一步
        await pilot.pause()
        changed()
        app.go(tui.TIMELINE)
        await pilot.press("n")
        await drop(app, pilot, files / "poster.png")
        changed()
        app.go(tui.EXPORT)
        await change(app, pilot, "vcodec", "H.264")
        changed()
        await type_in(app, pilot, "range", "- 0:30")
        changed()
        await change(app, pilot, "attach", "原声")
        changed()
        await file_menu(app, pilot, "2.wav", "移出工程")
        await finish(app, pilot)
        changed()
        await file_menu(app, pilot, "1a.wav", "起始位置")
        await write(pilot, app, "0:05")
        await finish(app, pilot)
        changed()

        page = 0
        for state in reversed(states[:-1]):
            app.go(page % 4)  # 在哪一页都能撤销，而且留在那一页
            await pilot.pause()
            await undo(app, pilot)
            assert saved(app) == state == app.project.text() and app.page == page % 4 and app.ready
            assert_palette(app)
            page += 1
        await undo(app, pilot)
        assert "没有可撤销" in app.messages[-1] and saved(app) == states[0]
        app.go(tui.EXPORT)
        assert row(app, "range").value == f"0:00–{tui.brief(app.project.end)}" and row(app, "attach").value == "无"
        assert not app.project.export.video and app.project.levels["mic1"].gain == 0

        await type_in(app, pilot, "range", "- 0:20")  # 撤销之后接着改，再撤销
        await undo(app, pilot)
        assert saved(app) == states[0] and row(app, "range").value == f"0:00–{tui.brief(app.project.end)}"
    assert project.load(app.project.path).text() == states[0]


async def test_text_being_typed_and_added_files(files):
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await aligned(app, pilot, files, "A.mp4", "1a.wav")
        app.go(tui.EXPORT)
        await type_in(app, pilot, "output", str(files / "名字.mkv"))
        state = saved(app)
        await pilot.press("up", "enter")
        await pilot.pause()
        assert app.focused.id == "edit"
        await pilot.press("9")
        await undo(app, pilot)  # 还没生效的文字：只取消编辑
        assert app.focused.id == "options" and saved(app) == state
        await change(app, pilot, "vcodec", "H.264")
        await change(app, pilot, "format", "MOV")
        await undo(app, pilot)
        assert app.output.name == "名字.mkv" and app.project.export.video

        await drop(app, pilot, files / "2.wav")  # 加进来还没对齐的文件也能撤销
        assert len(app.project.files) == 3 and not app.ready
        await undo(app, pilot)
        assert len(app.project.files) == 2 and app.ready


async def test_not_while_working_and_not_across_projects(files):
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await aligned(app, pilot, files, "A.mp4", "1a.wav")
        app.go(tui.LEVELS)
        await type_in(app, pilot, "gain", "-7")
        app.busy = True
        await pilot.press("ctrl+z")
        assert app.project.levels["mic1"].gain == -7
        app.busy = False
        app.open_project(app.project.path)
        await finish(app, pilot)
        await undo(app, pilot)
        assert "没有可撤销" in app.messages[-1] and app.project.levels["mic1"].gain == -7


async def test_codec_steps(files):
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await aligned(app, pilot, files, "A.mp4", "1a.wav")
        app.go(tui.EXPORT)
        await change(app, pilot, "format", "MKV")
        before = saved(app)
        steps = len(app.history)
        await pilot.press("home", "right", "right", "left", "left")
        assert saved(app) == before and len(app.history) == steps
        await pilot.press("right", "right", "right")
        assert app.project.sound_only and len(app.history) == steps + 1
        await undo(app, pilot)
        assert saved(app) == before and row(app, "format").value == "MKV"
