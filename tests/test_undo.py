"""Ctrl+Z：回到上一次改动之前，工程文件也跟着回去。"""

import pytest

from bootleg import project, tui
from test_project import folder, source  # noqa: F401
from test_tui import SIZE, aligned, assert_no_color, drop, files, finish, screen_text, type_in  # noqa: F401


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
        assert "没有可以撤销" in app.messages[-1]
        await aligned(app, pilot, files, "A.mp4", "B.mp4", "1a.wav", "2.wav")
        states = [saved(app)]
        assert "Ctrl+Z 撤销" in screen_text(app)

        def changed():
            assert saved(app) != states[-1]
            states.append(saved(app))

        app.go(tui.LEVELS)
        await type_in(app, pilot, "gain", "-7")
        changed()
        app.go(tui.TIMELINE)
        app.set_picture(files / "poster.png")
        changed()
        app.go(tui.EXPORT)
        app.press("vcodec", 1)
        await pilot.pause()
        changed()
        await type_in(app, pilot, "end", "0:30")
        changed()
        app.query_one("#attach-original").focus()
        await pilot.press("enter")
        await pilot.pause()
        changed()
        app.go(tui.FILES)
        app.clip = app.project.clips("mic2")[0]
        app.action_remove()
        await finish(app, pilot)
        changed()
        app.clip = app.project.clips("mic1")[0]
        app.show_files()
        await type_in(app, pilot, "position", "0:05")
        await finish(app, pilot)
        changed()

        page = 0
        for state in reversed(states[:-1]):
            app.go(page % 4)  # 在哪一页都能撤销，而且留在那一页
            await pilot.pause()
            await undo(app, pilot)
            assert saved(app) == state == app.project.text() and app.page == page % 4 and app.ready
            assert_no_color(app)
            page += 1
        await undo(app, pilot)
        assert "没有可以撤销" in app.messages[-1] and saved(app) == states[0]
        app.go(tui.EXPORT)
        assert app.query_one("#end").value == "" and not app.query_one("#attach-original").value
        assert app.query_one("#vcodec").pressed_index == 0 and app.project.levels["mic1"].gain == 0

        await type_in(app, pilot, "end", "0:20")  # 撤销之后接着改，再撤销
        await undo(app, pilot)
        assert saved(app) == states[0] and app.query_one("#end").value == ""
    assert project.load(app.project.path).text() == states[0]


async def test_text_being_typed_and_added_files(files):
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await aligned(app, pilot, files, "A.mp4", "1a.wav")
        state = saved(app)
        app.go(tui.EXPORT)
        app.query_one("#output").value = str(files / "名字.mkv")
        await pilot.pause()
        app.query_one("#end").focus()
        await pilot.pause()
        app.query_one("#end").value = "0:3"
        await undo(app, pilot)  # 还没生效的文字：只清掉文字
        assert app.query_one("#end").value == "" and saved(app) == state
        app.press("vcodec", 1)
        await pilot.pause()
        app.press("format", 1)
        await pilot.pause()
        await undo(app, pilot)
        assert app.query_one("#output").value.endswith("名字.mkv") and app.project.export.video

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
        assert "没有可以撤销" in app.messages[-1] and app.project.levels["mic1"].gain == -7
