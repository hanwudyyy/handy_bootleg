"""新工程放在哪里、最近的工程。"""

import json
import shutil

import pytest

from bootleg import cli, settings, tui
from bootleg.windows import WINDOWS
from test_multicam import cameras, show, source  # noqa: F401
from test_tui import SIZE, aligned, assert_palette, drop, finish, reach, row, screen_text, type_in


async def wait_dialog(app, pilot):
    while len(app.screen_stack) == 1:
        await pilot.pause(0.02)


@pytest.mark.parametrize("size", [SIZE, (80, 24)])
async def test_asks_once_and_leaves_the_footage_alone(show, tmp_path, size):
    settings.set_folder(None)
    home = tmp_path / "我的工程"
    before = sorted(show.iterdir())
    app = tui.BootlegApp()
    async with app.run_test(size=size) as pilot:
        await drop(app, pilot, show / "A.mp4", show / "mic.wav")
        await pilot.press("f5")
        await wait_dialog(app, pilot)
        assert "工程目录" in screen_text(app) and app.screen.query_one("#folder").value == settings.suggested(show / "A.mp4")
        await pilot.press("escape")  # 取消就不对齐，下次还会问
        await pilot.pause()
        assert app.project.path is None and not app.busy and settings.folder() is None

        await pilot.press("f5")
        await wait_dialog(app, pilot)
        app.screen.query_one("#folder").value = str(home)
        await pilot.press("enter")
        await pilot.pause()
        await finish(app, pilot)
        await pilot.press("enter")
        assert app.project.path == home / "A.toml" and app.ready
        app.go(tui.EXPORT)
        await type_in(app, pilot, "range", "- 0:05")
        await pilot.press("f6")
        await finish(app, pilot)
        assert app.outputs == [home / "A_synced.mov"] and app.outputs[0].exists()
    assert sorted(show.iterdir()) == before  # 素材文件夹里什么都没多
    assert settings.folder() == str(home) and settings.recent() == [home / "A.toml"]


async def test_continue_a_recent_project(show, tmp_path):
    for name in ("one", "two"):
        assert cli.main(["new", str(tmp_path / f"{name}.toml"), str(show / "A.mp4"), str(show / "mic.wav")]) == 0
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        text = screen_text(app)
        assert "最近工程" in text and text.index("two") < text.index("one") and "素材所在目录" in text
        assert app.query_one("#files").current.label == "two"  # 直接回车就能接着做
        assert_palette(app)
        await pilot.press("down", "enter")
        await finish(app, pilot)
        assert app.project.path == tmp_path / "one.toml" and app.ready
    assert [p.stem for p in settings.recent()] == ["one", "two"]
    (tmp_path / "one.toml").unlink()
    assert [p.stem for p in settings.recent()] == ["two"]  # 已经不在的不列


async def test_change_the_folder(tmp_path):
    app = tui.BootlegApp()
    async with app.run_test(size=(80, 24)) as pilot:
        await reach(app, pilot, "folder")
        await pilot.press("enter")
        await wait_dialog(app, pilot)
        app.screen.query_one("#folder").value = str(tmp_path / "x")
        await pilot.click("#here")
        await pilot.pause()
        assert settings.folder() == str(tmp_path / "x") and row(app, "folder").value.endswith("x")


async def test_same_names_from_different_shows(show, tmp_path):
    """相机的文件名常常重复，集中放时不能互相覆盖。"""
    home, other = tmp_path / "home", tmp_path / "other"
    settings.set_folder(str(home))
    other.mkdir()
    for name in ("A.mp4", "mic.wav"):
        shutil.copy(show / name, other / name)
    for folder, want in ((show, "A"), (other, "A 2")):
        app = tui.BootlegApp()
        async with app.run_test(size=SIZE) as pilot:
            await aligned(app, pilot, folder, "A.mp4", "mic.wav")
            assert app.project.path == home / f"{want}.toml" and app.project.default_output == home / f"{want}_synced.mov"
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:  # 同一个素材再来一次，先问
        await drop(app, pilot, other / "A.mp4", other / "mic.wav")
        await pilot.press("f5")
        await wait_dialog(app, pilot)
        assert "A 2.toml" in screen_text(app)
        await pilot.press("escape")


async def test_folder_that_cannot_be_used(show, tmp_path):
    (tmp_path / "file").write_text("")
    settings.set_folder(str(tmp_path / "file" / "x"))
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await drop(app, pilot, show / "A.mp4", show / "mic.wav")
        await pilot.press("f5")
        await pilot.pause(0.2)
        assert "不可用" in app.messages[-1] and app.project.path is None and settings.folder() is None


@pytest.mark.skipif(WINDOWS, reason="盘符的写法在 test_windows 里测")
def test_suggests_the_disk_the_footage_is_on(monkeypatch):
    monkeypatch.setattr(settings.os, "access", lambda path, mode: str(path) == "/Volumes/card")
    assert settings.suggested("/Volumes/card/show/A.mp4") == "/Volumes/card/bootleg"
    assert settings.suggested("/Volumes/readonly/A.mp4") == settings.suggested() == "~/Movies/bootleg"


def test_broken_settings_are_ignored(tmp_path):
    settings._file().write_text("{坏了")
    assert settings.folder() is None and settings.recent() == []
    settings.remember(tmp_path / "a.toml")
    assert json.loads(settings._file().read_text())["recent"] == [str((tmp_path / "a.toml").resolve())]
