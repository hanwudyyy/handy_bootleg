"""中间文件放在哪里、残留的清理、空间不够、导出后的提醒。"""

import subprocess
import sys
import tempfile
from collections import namedtuple
from pathlib import Path

import pytest

from bootleg import cli, ffmpeg, pipeline, project, render, temp, tui
from bootleg.windows import WINDOWS
from test_multicam import cameras, show, source  # noqa: F401
from test_settings import wait_dialog
from test_tui import SIZE, aligned, assert_palette, reach, row, finish, screen_text


@pytest.fixture
def system(tmp_path, monkeypatch):
    """系统的临时文件夹换成一个空的，看有没有东西写进去。"""
    folder = tmp_path / "system"
    folder.mkdir()
    monkeypatch.setattr(temp, "SYSTEM", str(folder))
    monkeypatch.setattr(tempfile, "tempdir", str(folder))
    monkeypatch.setenv("TMPDIR", str(folder))
    return folder


@pytest.fixture
def dead():
    process = subprocess.Popen([sys.executable, "-c", ""])
    process.wait()
    return process.pid


def test_space_is_beside_the_output(tmp_path, system):
    with temp.Space(tmp_path) as folder:
        assert Path(folder).parent == tmp_path.resolve() / temp.NAME
        with tempfile.TemporaryDirectory() as inner:
            assert Path(inner).parent == Path(folder)
        child = subprocess.run([sys.executable, "-c", "import tempfile; print(tempfile.gettempdir())"],
                               capture_output=True, text=True).stdout.strip()
        assert Path(child) == Path(folder)
        assert temp.leftovers() == []  # 正在用的不算残留
    assert not (tmp_path / temp.NAME).exists() and tempfile.gettempdir() == str(system)
    with temp.Space(tmp_path / "没有这个文件夹") as folder:
        assert Path(folder).parent == system
    assert system.exists() and not list(system.iterdir())


def test_leftovers_only_from_dead_processes(tmp_path, system, dead):
    alive = temp.Space(tmp_path)
    old = tmp_path / temp.NAME / f"{dead}-abc"
    fallback, other = system / f"bootleg-{dead}-abc", system / "bootleg-notes-x"
    for folder in (old, fallback, other):
        folder.mkdir()
        (folder / "clip.mkv").write_bytes(b"0" * 1000)
    found = temp.leftovers()
    assert sorted(found) == sorted([old.resolve(), fallback]) and temp.size(found) == 2000
    temp.clean(found)
    assert Path(alive.name).exists() and other.exists() and not old.exists() and not fallback.exists()
    alive.cleanup()
    assert not (tmp_path / temp.NAME).exists()


async def test_start_page_offers_to_clean(tmp_path, system, dead):
    old = system / f"bootleg-{dead}-abc"
    old.mkdir()
    (old / "clip.mkv").write_bytes(b"0" * 3_000_000)
    app = tui.BootlegApp()
    async with app.run_test(size=(80, 24)) as pilot:
        assert "残留临时文件" in screen_text(app) and "3.0 MB" in screen_text(app) and old.exists()
        assert_palette(app)
        await reach(app, pilot, "leftovers")
        await pilot.press("enter")
        await pilot.pause()
        assert not old.exists() and row(app, "leftovers") is None


@pytest.fixture
def work(show, tmp_path):
    (tmp_path / "work").mkdir()
    return project.create(tmp_path / "work" / "w.toml", [show / "A.mp4"], [show / "mic.wav"], log=lambda text: None)


def test_everything_stays_on_the_output_disk(show, tmp_path, system, work):
    """对齐、预览、转换规格、重编码都不碰系统的临时文件夹。"""
    seen = []

    def run(cmd, output, duration, step=""):
        seen.append(output)
        assert not list(system.iterdir())
        subprocess.run(cmd, check=True)

    out = tmp_path / "elsewhere"
    out.mkdir()
    render.export(work, out / "o.mp4", video={"codec": "h264"}, end=4, log=lambda text: None, run=run)
    assert len(seen) > 1 and all(out.resolve() in p.resolve().parents for p in seen)
    pipeline.sync(show / "A.mp4", show / "mic.wav", out / "s.mkv", log=lambda text: None, run=run)
    assert sorted(p.name for p in out.iterdir()) == ["o.mp4", "s.mkv"]
    assert not list(system.iterdir()) and [p.name for p in work.path.parent.glob(".bootleg-tmp")] == []


def full(monkeypatch, free=1000):
    monkeypatch.setattr(render.shutil, "disk_usage",
                        lambda path: namedtuple("usage", "total used free")(10 ** 12, 0, free))


def test_estimate_counts_the_working_files(work, tmp_path):
    out = tmp_path / "o.mp4"
    plain, before, extra = render.sizes(work, out)
    assert extra == 0 and plain == before
    small, before, extra = render.sizes(work, out, video={"codec": "h264", "rate": 2})
    assert before == plain and small > extra == pytest.approx(2e6 / 8 * work.end)
    out.write_bytes(b"0" * 5000)  # 覆盖时旧文件会让出来
    free = render.free_space(tmp_path / "p.mp4")
    assert abs(render.free_space(out) - free - 5000) < 50e6


def test_command_line_stops_when_the_disk_is_full(work, tmp_path, monkeypatch, capsys):
    full(monkeypatch)
    out = tmp_path / "o.mkv"
    assert cli.main(["export", str(work.path), "-o", str(out)]) == 1
    assert "空间不够" in capsys.readouterr().err and not out.exists()
    assert cli.main(["export", str(work.path), "-o", str(out), "--dry-run"]) == 0
    assert cli.main(["export", str(work.path), "-o", str(out), "--force"]) == 0 and out.exists()


async def test_interface_asks_when_the_disk_is_full(show, monkeypatch, desktop_calls):
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await aligned(app, pilot, show, "A.mp4", "mic.wav")
        app.go(tui.EXPORT)
        full(monkeypatch)
        await pilot.press("f6")
        await wait_dialog(app, pilot)
        assert "空间不够" in screen_text(app) and "仍然导出" in screen_text(app)
        await pilot.press("escape")
        await pilot.pause()
        assert not app.busy and not app.outputs and not app.query_one("#reveal").display
        await pilot.press("f6")
        await wait_dialog(app, pilot)
        await pilot.click("#yes")
        await finish(app, pilot)
        assert len(app.outputs) == 1 and "导出完成：A_synced.mov" in desktop_calls[-1]
        assert app.focused.id == "reveal" and ("在资源管理器中显示" if WINDOWS else "在访达中显示") in screen_text(app)
        assert_palette(app)
        await pilot.press("enter")
        assert desktop_calls[-1] == ["open", "-R", str(app.outputs[0])]


async def test_failed_export_is_announced(show, monkeypatch, desktop_calls):
    def broken(*args, **options):
        raise ffmpeg.BootlegError("坏了")

    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await aligned(app, pilot, show, "A.mp4", "mic.wav")
        app.go(tui.EXPORT)
        monkeypatch.setattr(pipeline, "export", broken)
        await pilot.press("f6")
        await finish(app, pilot)
        assert "没有完成" in desktop_calls[-1][-1] and not app.query_one("#reveal").display
