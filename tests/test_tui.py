"""用模拟按键驱动界面。素材与 test_project 相同：三段视频、一个空档、两个机位。"""

import shutil
import subprocess
import threading
import time

import numpy as np
import pytest
from scipy.io import wavfile
from textual import events
from textual.widgets import DataTable

from bootleg import cli, ffmpeg, levels, project, tui
from test_bootleg import SR, music, packets
from test_project import ORIGIN, assert_synced, center_and_corner, folder, source, stereo  # noqa: F401

SIZE = (110, 32)
VIDEOS = ("A.mp4", "B.mp4", "C.mp4")
MICS = ("1a.wav", "1b.wav", "2.wav")


@pytest.fixture
def files(folder, tmp_path):
    """放在带空格的文件夹里，顺便覆盖终端拖入时的转义。"""
    d = tmp_path / "my show"
    d.mkdir()
    for name in (*VIDEOS, *MICS, "poster.png"):
        shutil.copy(folder / name, d / name)
    return d


async def drop(app, pilot, *paths):
    text = " ".join(str(p).replace(" ", "\\ ") for p in paths)
    app.post_message(events.Paste(text))  # 与真实终端一样，由 App 转给焦点控件
    await pilot.pause()
    await pilot.pause()


async def finish(app, pilot):
    await pilot.pause(0.1)
    while app.busy:
        await pilot.pause(0.05)
    await pilot.pause()


async def aligned(app, pilot, folder, *names):
    await drop(app, pilot, *(folder / n for n in names))
    await pilot.press("f5")
    await finish(app, pilot)


async def type_in(app, pilot, id, text):
    app.query_one(f"#{id}").focus()
    app.query_one(f"#{id}").value = text
    await pilot.press("enter")
    await pilot.pause()


def screen_text(app):
    return "\n".join("".join(s.text for s in strip)
                     for strip in app.screen._compositor.render_strips())


def assert_no_color(app):
    for strip in app.screen._compositor.render_strips():
        for segment in strip:
            style = segment.style
            for color in (style and style.color, style and style.bgcolor):
                assert color is None or color.is_default, (segment.text, color)


@pytest.mark.parametrize("size", [SIZE, (80, 24)])
async def test_whole_flow(files, source, size):
    app = tui.BootlegApp()
    async with app.run_test(size=size) as pilot:
        assert_no_color(app)
        await pilot.press("f3")  # 还没有素材，不能换页
        assert app.page == tui.FILES
        await aligned(app, pilot, files, "C.mp4", "2.wav", "1b.wav", "A.mp4", "1a.wav", "B.mp4")
        assert app.ready and app.page == tui.FILES
        mics = {frozenset(c.file.name for c in m) for m in (app.project.mic1, app.project.mic2)}
        assert mics == {frozenset(["1a.wav", "1b.wav"]), frozenset(["2.wav"])}
        assert "机位1 自动" in screen_text(app) and "00:00:45.000" in screen_text(app)
        assert_no_color(app)

        await pilot.press("f3")
        await pilot.pause()
        text = screen_text(app)
        assert "├A.mp4" in text and "空档1" in text and "机位2" in text
        assert_no_color(app)
        await pilot.press("n")
        assert abs(app.cursor_time - 30) < 0.01
        await drop(app, pilot, files / "poster.png")
        assert app.project.gap_picture(1).name == "poster.png"

        await pilot.press("f3")
        await pilot.pause()
        assert "-6" in screen_text(app) and "0 dB" in screen_text(app)
        assert_no_color(app)
        rec1 = "mic1" if len(app.project.mic1) == 2 else "mic2"
        app.press("track", tui.TRACKS.index(rec1))
        await pilot.pause()
        app.query_one("#waves").focus()
        await pilot.press("n")
        assert 59.99 < app.cursor_time < 95  # 爆音都在 1b.wav
        await pilot.click("#autobalance")
        await pilot.click("#autogain")
        await pilot.pause()
        level = app.project.levels[rec1]
        assert abs(level.left + 6) < 0.1 and level.right == 0
        assert abs(levels.peak_after(app.project, rec1) + 1) < 0.01

        await pilot.press("f3")
        await pilot.pause()
        app.press("audio", tui.TRACKS.index(rec1))
        app.query_one("#attach-original").value = True
        await pilot.pause()
        summary = str(app.query_one("#summary").render())
        assert "0:01:35" in summary and "3 段" in summary and "图片" in summary and "-1.0 dB" in summary
        assert_no_color(app)
        await pilot.press("f6")
        await finish(app, pilot)
    out = files / "A_synced.mkv"
    assert app.outputs == [out]
    got = packets(out)
    assert got[:750] == packets(files / "A.mp4") and got[-1250:] == packets(files / "B.mp4") + packets(files / "C.mp4")
    assert_synced(out, source)
    assert len(ffmpeg.probe(out).audio) == 2
    assert center_and_corner(out, 35)[0] == "red"
    assert abs(abs(stereo(out)).max() - 10 ** (-1 / 20)) < 0.01


async def test_changes_are_saved_and_reopened(files):
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await aligned(app, pilot, files, *VIDEOS, *MICS)
        app.go(tui.LEVELS)
        await type_in(app, pilot, "gain", "-4.5")
        await type_in(app, pilot, "right", "abc")  # 无效输入恢复原值
        assert app.query_one("#right").value == "0.0" and "无效数值" in app.messages[-1]
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await drop(app, pilot, files / "A.toml")
        await finish(app, pilot)
        assert app.ready and app.project.levels["mic1"].gain == -4.5
        assert [c.auto_mic for c in app.project.mic1] == [True, True]


async def test_export_settings_are_remembered(files, monkeypatch):
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await aligned(app, pilot, files, *VIDEOS, *MICS)
        app.go(tui.EXPORT)
        assert "[export]" not in (files / "A.toml").read_text()  # 什么都没改就不写
        app.press("audio", tui.SOUNDS.index("mix"))
        app.press("fill", 1)
        app.press("format", 1)
        app.query_one("#attach-original").value = True
        await pilot.pause()
        await type_in(app, pilot, "mix-mic2", "-3.5")
        await type_in(app, pilot, "start", "0:09.5")
        await type_in(app, pilot, "end", "abc")  # 无效的不保存
        want = app.project.export
    assert want == project.Export("mix", ["original"], {"mic1": 0, "mic2": -3.5, "mic3": 0, "mic4": 0},
                                  True, "0:09.5", "", "mp4")
    cli.main(["level", str(files / "A.toml"), "mic1", "--gain", "-2"])  # 命令行改工程不会丢掉这些设置
    assert project.load(files / "A.toml").export == want

    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await drop(app, pilot, files / "A.toml")
        await finish(app, pilot)
        app.go(tui.EXPORT)
        options = app.export_options()
        assert options == dict(output=files / "A_synced.mp4", audio="mix", mix={"mic1": 0, "mic2": -3.5},
                               attach=["original"], fill=True, fast=True, start=9.5, end=None)
        # 再打开一个没有这些设置的工程，全部回到默认
        plain = (files / "A.toml").read_text().split("# 界面导出页的设置")[0]
        (files / "plain.toml").write_text(plain)
        await drop(app, pilot, files / "plain.toml")
        await finish(app, pilot)
        app.go(tui.EXPORT)
        assert app.export_options() == dict(output=files / "A_synced.mkv", audio="mic1", mix=None,
                                            attach=[], fill=False, fast=True, start=None, end=None)
        assert_no_color(app)


async def test_adding_recording_later_switches_default_sound(files):
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await aligned(app, pilot, files, "A.mp4")
        assert app.project.sound == "original"
        await aligned(app, pilot, files, "2.wav")
        app.go(tui.EXPORT)
        assert app.project.sound == "mic1"


async def test_change_mic_and_remove(files):
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await aligned(app, pilot, files, *VIDEOS, *MICS)
        app.query_one(DataTable).move_cursor(row=4)
        await pilot.pause()
        assert app.clip.file.name == "1b.wav"
        app.press("mic", 1)
        await finish(app, pilot)
        assert {c.file.name for c in app.project.mic2} == {"1b.wav", "2.wav"}
        assert "机位2 手动" in screen_text(app)
        # 重新对齐也不会改回去：1b 留在机位2，与它重叠的 2.wav 换到机位1，1a 跟 1b 一起
        await pilot.press("f5")
        await finish(app, pilot)
        assert {c.file.name for c in app.project.mic2} == {"1a.wav", "1b.wav"}

        app.query_one(DataTable).move_cursor(row=2)
        await pilot.pause()
        await pilot.click("#remove")
        await finish(app, pilot)
        assert app.ready and abs(app.project.end - 75) < 0.1 and (files / "C.mp4").exists()


async def test_unmatched_file_gets_manual_position(files):
    wavfile.write(files / "other.wav", SR, (music(40, 99) * 30000).astype(np.int16))
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await aligned(app, pilot, files, "A.mp4", "1a.wav", "other.wav")
        assert not app.ready and "other.wav" in app.messages[-1]
        await pilot.press("f3")
        assert app.page == tui.FILES
        app.query_one(DataTable).move_cursor(row=2)
        await pilot.pause()
        assert app.clip.file.name == "other.wav"
        await type_in(app, pilot, "position", "-0:03.5")
        await finish(app, pilot)
        assert app.ready
        await pilot.press("f5")  # 重新对齐保留手动位置
        await finish(app, pilot)
        clip = next(c for c in app.project.mic1 + app.project.mic2 if c.file.name == "other.wav")
        assert abs(clip.position + 3.5) < 0.001 and clip.match == "手动"


async def test_repair_mix_and_format(files):
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await aligned(app, pilot, files, "A.mp4", "1a.wav", "2.wav")
        app.go(tui.LEVELS)
        app.query_one("#declip").value = True
        await finish(app, pilot)
        assert app.project.levels["mic1"].declip
        app.go(tui.EXPORT)
        app.press("audio", tui.SOUNDS.index("mix"))
        app.press("format", 2)
        await pilot.pause()
        await type_in(app, pilot, "mix-mic2", "-6")
        await type_in(app, pilot, "start", "9.5")
        assert app.query_one("#output").value.endswith("A_synced.mov")
        assert app.export_options()["mix"] == {"mic1": 0, "mic2": -6}
        assert_no_color(app)
        await pilot.press("f6")
        await finish(app, pilot)
    assert app.outputs == [files / "A_synced.mov"]
    assert packets(app.outputs[0]) == packets(files / "A.mp4")[200:]


async def test_preview_starts_at_cursor(files, monkeypatch):
    played = []

    class Player:
        def __init__(self, command, **options):
            played.append((command[0], ffmpeg.probe(command[-1]).duration))
            self.stopped = False

        def poll(self):
            return 0 if self.stopped else None

        def terminate(self):
            self.stopped = True

        def wait(self):
            pass

    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await aligned(app, pilot, files, *VIDEOS, "2.wav")
        await pilot.press("f3")
        app.move_cursor(80)
        await pilot.press("space")
        real = tui.subprocess.Popen
        monkeypatch.setattr(tui.subprocess, "Popen",
                            lambda c, **o: Player(c, **o) if c[0] == "ffplay" else real(c, **o))
        await finish(app, pilot)
        first = app.player
        assert played[0][0] == "ffplay" and 14 < played[0][1] < 21  # 80 秒到结尾，起点退到关键帧
        await pilot.press("space")  # 再次预览会先关掉上一个
        await finish(app, pilot)
        assert first.stopped and len(played) == 2
        folder = app.preview_folder.name
    assert app.player.stopped and not tui.Path(folder).exists()


async def test_zoom_and_cursor(files):
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await aligned(app, pilot, files, *VIDEOS, "2.wav")
        await pilot.press("f3")
        await pilot.press("minus")
        assert abs(app.view[1] - app.project.end) < 1e-6 and app.view[0] == 0
        app.move_cursor(50)
        await pilot.press("plus", "plus", "plus", "plus", "plus", "plus")
        a, b = app.view
        assert abs(b - a - tui.MIN_VIEW) < 1e-6 and a <= 50 <= b
        await pilot.press("end")
        assert abs(app.view[1] - app.project.end) < 1e-6
        await pilot.press("home", "left")
        assert app.view[0] == 0 and app.cursor_time == 0
        await pilot.press("f3")  # 两页共用光标
        assert app.cursor_time == 0
        assert_no_color(app)


async def test_overwrite_asks_first(files):
    (files / "A.toml").write_text("keep")
    out = files / "A_synced.mkv"
    out.write_text("keep")
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await drop(app, pilot, files / "A.mp4", files / "1a.wav")
        await pilot.press("f5")
        await pilot.pause()
        assert isinstance(app.screen, tui.Confirm)
        assert_no_color(app)
        await pilot.press("escape")
        await finish(app, pilot)
        assert (files / "A.toml").read_text() == "keep" and not app.ready
        await pilot.press("f5")
        await pilot.pause()
        await pilot.click("#yes")
        await finish(app, pilot)
        assert app.ready

        await pilot.press("f6")  # 先到导出页看摘要
        await pilot.pause()
        assert app.page == tui.EXPORT and not app.busy
        await pilot.press("f6")
        await pilot.pause()
        assert isinstance(app.screen, tui.Confirm) and out.read_text() == "keep"
        await pilot.click("#yes")
        await finish(app, pilot)
    assert app.outputs == [out] and packets(out)


@pytest.mark.parametrize("sound", [True, False])
async def test_cut_only(files, sound):
    if not sound:
        subprocess.run(["ffmpeg", "-v", "error", "-i", str(files / "A.mp4"), "-an", "-c", "copy",
                        str(files / "silent.mp4")], check=True)
    name = "A" if sound else "silent"
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await aligned(app, pilot, files, f"{name}.mp4")
        assert app.page == tui.EXPORT  # 没有录音，直接到导出页
        await pilot.press("f6")  # 没填时间段：只提示
        await finish(app, pilot)
        assert not app.outputs and "时间" in app.messages[-1]
        for page in (tui.TIMELINE, tui.LEVELS, tui.EXPORT):
            app.go(page)
            await pilot.pause()
            assert_no_color(app)
        app.query_one("#end").value = "10"
        await pilot.press("f6")
        await finish(app, pilot)
    assert app.outputs == [files / f"{name}_cut.mkv"]
    assert packets(app.outputs[0])[:250] == packets(files / "A.mp4")[:250]


async def test_cancel_and_quit_while_busy(files, monkeypatch):
    def endless(p, log, on_progress):
        p.video.clear()
        while True:
            on_progress(0.5)
            time.sleep(0.01)

    monkeypatch.setattr(tui.project, "locate", endless)
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await drop(app, pilot, files / "A.mp4", files / "2.wav")
        await pilot.press("f5")
        await pilot.pause(0.1)
        await drop(app, pilot, files / "B.mp4")  # 处理期间不能加文件
        await pilot.press("escape")
        await finish(app, pilot)
        assert not app.busy and not app.ready and len(app.project.video) == 1
        assert not (files / "A.toml").exists()
        await pilot.press("f5", "ctrl+q")
        await finish(app, pilot)
    assert not app.is_running


async def test_picker_and_log(files):
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await drop(app, pilot, files / "2.wav")
        await pilot.click("#browse")
        await pilot.pause(0.3)
        assert isinstance(app.screen, tui.Picker)
        assert_no_color(app)
        await pilot.press("down", "down", "down", "enter")  # 按文件名排序：1a.wav 1b.wav 2.wav A.mp4
        await pilot.pause()
        assert len(app.project.video) + len(app.project.mic1) >= 1
        app.query_one(DataTable).focus()
        await pilot.press("l")
        await pilot.pause()
        assert isinstance(app.screen, tui.LogView)
        assert_no_color(app)
        await pilot.press("escape")
        await pilot.pause()
        assert len(app.screen_stack) == 1


def test_run_quiet_progress_and_cancel(tmp_path):
    out = tmp_path / "o.mkv"
    cmd = ["ffmpeg", "-v", "error", "-re", "-f", "lavfi", "-i", "testsrc=d=3", "-y", str(out)]
    seen = []
    ffmpeg.run_quiet(cmd, out, 3, on_progress=lambda f, step: seen.append(f), cancel=threading.Event())
    assert out.exists() and seen == sorted(seen) and seen[-1] == 1
    assert any(0 < x < 1 for x in seen)

    cancel = threading.Event()
    threading.Timer(1, cancel.set).start()
    with pytest.raises(ffmpeg.Cancelled):
        ffmpeg.run_quiet(cmd, out, 3, on_progress=lambda f, step: None, cancel=cancel)
    assert not out.exists()
