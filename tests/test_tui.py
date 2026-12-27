"""用模拟按键驱动界面。素材与 test_project 相同：三段视频、一个空档、两个机位。"""

import shutil
import subprocess
import threading
import time

import numpy as np
import pytest
from scipy.io import wavfile
from textual import events

from bootleg import cli, ffmpeg, levels, project, settings, tui
from bootleg.windows import WINDOWS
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
    text = " ".join(f'"{p}"' if WINDOWS else str(p).replace(" ", "\\ ") for p in paths)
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
    if isinstance(app.screen, tui.Report):
        await pilot.press("enter")
        await pilot.pause()


def listing(app):
    """这一页的参数列表。"""
    return app.query_one({tui.FILES: "#files", tui.LEVELS: "#level", tui.EXPORT: "#options"}[app.page])


def row(app, id):
    """参数列表里的一行；没有这一项则为 None。"""
    return next((r for r in listing(app).items if r.id == id), None)


async def reach(app, pilot, id):
    """用 ↑↓ 走到某一行。"""
    rows = listing(app)
    rows.focus()
    await pilot.press("home")
    for _ in range(60):
        if app.focused is rows and rows.current.id == id:
            return
        await pilot.press("down")
    raise AssertionError(f"走不到 {id}")


async def change(app, pilot, id, value):
    """用 ←→ 把一行改成要的值。"""
    await reach(app, pilot, id)
    for key in ("left", "right"):
        for _ in range(12):
            if row(app, id).value == value:
                await pilot.pause()
                return
            if not row(app, id).ends[key == "right"]:
                break
            await pilot.press(key)
    raise AssertionError(f"{id} 没有 {value}，现在是 {row(app, id).value}")


async def write(pilot, app, text):
    """在输入框里改成 text，按回车。"""
    await pilot.pause()
    assert app.focused.id == "edit"
    await pilot.press("end", *["backspace"] * len(app.focused.value), *text, "enter")
    await pilot.pause()


async def type_in(app, pilot, id, text):
    await reach(app, pilot, id)
    await pilot.press("enter")
    await write(pilot, app, text)


async def pick(app, pilot, name):
    """在弹出的菜单里选一项。"""
    await pilot.pause()
    assert isinstance(app.screen, tui.Menu)
    menu = app.screen.query_one(tui.Rows)
    await pilot.press("home")
    while menu.current.label != name:
        at = menu.at
        await pilot.press("down")
        assert menu.at != at, f"菜单里没有 {name}"
    await pilot.press("enter")
    await pilot.pause()


async def file_menu(app, pilot, file, name):
    """文件页：在某个文件上按回车，选一项。"""
    app.go(tui.FILES)
    await reach(app, pilot, next(str(c.file) for c in app.project.files if c.file.name == file))
    await pilot.press("enter")
    await pick(app, pilot, name)


def screen_text(app):
    return "\n".join("".join(s.text for s in strip)
                     for strip in app.screen._compositor.render_strips())


def assert_palette(app):
    """只用配色表里的颜色。"""
    allowed = {color.lower() for color in tui.PALETTES[app.theme].values()}
    for strip in app.screen._compositor.render_strips():
        for segment in strip:
            style = segment.style
            for color in (style and style.color, style and style.bgcolor):
                assert color is None or color.name.lower() in allowed, (segment.text, color)


@pytest.mark.parametrize("size", [SIZE, (80, 24)])
async def test_whole_flow(files, source, size):
    app = tui.BootlegApp()
    async with app.run_test(size=size) as pilot:
        assert_palette(app)
        await pilot.press("tab")  # 还没有素材，不能换页
        assert app.page == tui.FILES and "未添加素材" in app.messages[-1]
        await aligned(app, pilot, files, "C.mp4", "2.wav", "1b.wav", "A.mp4", "1a.wav", "B.mp4")
        assert app.ready and app.page == tui.FILES and app.focused.id == "files"
        mics = {frozenset(c.file.name for c in m) for m in (app.project.mic1, app.project.mic2)}
        assert mics == {frozenset(["1a.wav", "1b.wav"]), frozenset(["2.wav"])}
        rec1 = "mic1" if len(app.project.mic1) == 2 else "mic2"
        await reach(app, pilot, str(files / "B.mp4"))
        text = screen_text(app)
        assert "机位 1" in text and "机位 2" in text and "起始 0:45.000" in text and "H.264 · 160×120 · 25p" in text
        assert_palette(app)

        await pilot.press("tab")
        await pilot.pause()
        assert app.page == tui.LEVELS and "输出峰值" in screen_text(app)
        assert_palette(app)
        app.query_one("#track").focus()
        for _ in range(3):
            await pilot.press("left")
        while app.track != rec1:
            await pilot.press("right")
        await pilot.press("down")
        assert app.focused.id == "waves"
        await pilot.press("n")
        assert 59.99 < app.cursor_time < 95  # 削波都在 1b.wav
        for id in ("balance", "gain"):
            await reach(app, pilot, id)
            await pilot.press("a")
        await pilot.pause()
        level = app.project.levels[rec1]
        assert abs(level.left + 6) < 0.1 and level.right == 0
        assert abs(levels.peak_after(app.project, rec1) + 1) < 0.01 and row(app, "gain").note == "自动"

        await pilot.press("tab")
        await pilot.pause()
        text = screen_text(app)
        assert app.page == tui.TIMELINE and " A " in text and "机位 2" in text and "╌" in text
        assert_palette(app)
        app.move_cursor(0)
        await pilot.press("n")
        await pilot.pause()
        assert abs(app.cursor_time - 30) < 0.01 and app.gap == 1 and all(x in screen_text(app) for x in ("0:30.000  空档  黑场 · 0:15", "> 2  黑场"))
        await drop(app, pilot, files / "poster.png")
        assert app.project.gap_picture(1).name == "poster.png" and "poster.png" in screen_text(app)
        assert_palette(app)

        await pilot.press("tab")
        await pilot.pause()
        assert app.page == tui.EXPORT and app.focused.id == "options" and app.focused.current.id == "vcodec"
        assert row(app, "vheight").value == "160×120" and row(app, "vcodec").value == "无重编码"
        await change(app, pilot, "audio", tui.track_name(rec1))
        await change(app, pilot, "attach", "原声")
        assert row(app, "peak") is None and row(app, "acodec").value == "PCM"
        assert_palette(app)
        await pilot.press("f6")
        await finish(app, pilot)
    out = files / "A_synced.mov"
    assert app.outputs == [out]
    got = packets(out)
    assert got[:750] == packets(files / "A.mp4") and got[-1250:] == packets(files / "B.mp4") + packets(files / "C.mp4")
    assert_synced(out, source)
    assert len(ffmpeg.probe(out).audio) == 2
    assert center_and_corner(out, 35)[0] == "red"
    assert abs(abs(stereo(out)).max() - 10 ** (-1 / 20)) < 0.01


async def test_result_is_shown_once(files):
    """对齐结果只在对齐之后弹一次，只列事实；之后任何一页都不再出现。"""
    app = tui.BootlegApp()
    async with app.run_test(size=(80, 24)) as pilot:
        await drop(app, pilot, *(files / n for n in ("A.mp4", "B.mp4", *MICS)))
        assert app.focused.id == "align" and "5 个文件未对齐" in screen_text(app)
        await pilot.press("enter")
        await finish(app, pilot)
        assert isinstance(app.screen, tui.Report)
        text = screen_text(app)
        assert "5/5 已对齐" in text and "dBFS，削波" in text and "空档 1 处，0:00:30–0:00:45" in text
        await pilot.press("enter")
        await pilot.pause()
        for page in range(4):
            app.go(page)
            await pilot.pause()
            assert "对齐结果" not in screen_text(app)
        await file_menu(app, pilot, "2.wav", "起始位置")
        await write(pilot, app, "-0:09")
        await finish(app, pilot)
        assert app.ready and len(app.screen_stack) == 1
        path = app.project.path
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        app.open_project(path)
        await finish(app, pilot)
        assert app.ready and len(app.screen_stack) == 1


async def test_changes_are_saved_and_reopened(files):
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await aligned(app, pilot, files, *VIDEOS, *MICS)
        app.go(tui.LEVELS)
        await type_in(app, pilot, "gain", "-4.5")
        assert row(app, "gain").value == "-4.5 dB"
        await type_in(app, pilot, "balance", "abc")  # 无效的留在输入框里，esc 放弃
        assert app.focused.id == "edit" and "无效数值" in app.messages[-1]
        await pilot.press("escape")
        assert row(app, "balance").value == "L 0.0 dB / R 0.0 dB" and app.focused.id == "level"
        await type_in(app, pilot, "balance", "0 / -1.5")
        assert app.project.levels["mic1"].right == -1.5
        await reach(app, pilot, "balance")
        await pilot.press("right", "right", "right", "right")  # 右边先回到 0，再降左边
        assert (app.project.levels["mic1"].left, app.project.levels["mic1"].right) == (-0.5, 0)
        await reach(app, pilot, "gain")
        await pilot.press("left")
        assert app.project.levels["mic1"].gain == -5
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await drop(app, pilot, files / "A.toml")
        await finish(app, pilot)
        assert app.ready and app.project.levels["mic1"].gain == -5
        assert [c.auto_mic for c in app.project.mic1] == [True, True]


async def test_export_settings_are_remembered(files, monkeypatch):
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await aligned(app, pilot, files, *VIDEOS, *MICS)
        app.go(tui.EXPORT)
        assert "[export]" not in (files / "A.toml").read_text()  # 什么都没改就不写
        await change(app, pilot, "audio", "混音")
        await change(app, pilot, "format", "MP4")
        await change(app, pilot, "attach", "原声")
        await type_in(app, pilot, "mix-mic2", "-3.5")
        await change(app, pilot, "fill", "原声")
        await type_in(app, pilot, "range", "0:09.5 -")
        assert row(app, "range").value == "0:10–1:35" and not row(app, "range").note
        for bad in ("abc", "2:00 - 3:00", "0:20 - 0:10"):
            await type_in(app, pilot, "range", bad)
            assert "无效" in app.messages[-1]
            await pilot.press("escape")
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
        assert app.export_options() == dict(output=files / "A_synced.mp4", audio="mix", mix={"mic1": 0, "mic2": -3.5},
                                            attach=["original"], fill=True, fast=True, start=9.5, end=None)
        # 再打开一个没有这些设置的工程，全部回到默认
        plain = (files / "A.toml").read_text().split("# 界面导出页的设置")[0]
        (files / "plain.toml").write_text(plain)
        await drop(app, pilot, files / "plain.toml")
        await finish(app, pilot)
        app.go(tui.EXPORT)
        assert app.export_options() == dict(output=files / "A_synced.mov", audio="mic1", mix=None,
                                            attach=[], fill=False, fast=True, start=None, end=None)
        await pilot.pause()
        assert_palette(app)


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
        await file_menu(app, pilot, "1b.wav", "机位 2")
        await finish(app, pilot)
        assert {c.file.name for c in app.project.mic2} == {"1b.wav", "2.wav"}
        # 重新对齐也不会改回去：1b 留在机位2，与它重叠的 2.wav 换到机位1，1a 跟 1b 一起
        await pilot.press("f5")
        await finish(app, pilot)
        await pilot.press("enter")
        assert {c.file.name for c in app.project.mic2} == {"1a.wav", "1b.wav"}

        await file_menu(app, pilot, "C.mp4", "移出工程")
        await finish(app, pilot)
        assert app.ready and abs(app.project.end - 75) < 0.1 and (files / "C.mp4").exists()


async def test_unmatched_file_gets_manual_position(files):
    wavfile.write(files / "other.wav", SR, (music(40, 99) * 30000).astype(np.int16))
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await drop(app, pilot, *(files / n for n in ("A.mp4", "1a.wav", "other.wav")))
        await pilot.press("f5")
        await finish(app, pilot)
        assert isinstance(app.screen, tui.Report) and "2/3 已对齐" in screen_text(app)
        await pilot.press("enter")
        await pilot.pause()
        text = screen_text(app)
        assert not app.ready and "未匹配" in text and "1 个文件未匹配" in text
        assert app.focused.id == "files" and app.clip.file.name == "other.wav"
        assert_palette(app)
        await pilot.press("tab")
        assert app.page == tui.FILES and "未对齐" in app.messages[-1]
        await file_menu(app, pilot, "other.wav", "起始位置")
        await write(pilot, app, "-0:03.5")
        await finish(app, pilot)
        assert app.ready and len(app.screen_stack) == 1
        await pilot.press("f5")  # 重新对齐保留手动位置
        await finish(app, pilot)
        clip = next(c for c in app.project.mic1 + app.project.mic2 if c.file.name == "other.wav")
        assert abs(clip.position + 3.5) < 0.001 and clip.match == "手动"


async def test_repair_mix_and_format(files):
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await aligned(app, pilot, files, "A.mp4", "1a.wav", "2.wav")
        app.go(tui.LEVELS)
        await reach(app, pilot, "declip")
        await pilot.press("enter")
        await finish(app, pilot)
        assert app.project.levels["mic1"].declip and row(app, "declip").value == "开"
        app.go(tui.EXPORT)
        await change(app, pilot, "audio", "混音")
        await change(app, pilot, "format", "MOV")
        await type_in(app, pilot, "mix-mic2", "-6")
        await type_in(app, pilot, "range", "9.5 -")
        assert row(app, "output").value.endswith("A_synced.mov") and row(app, "acodec").value == "PCM"
        assert app.export_options()["mix"] == {"mic1": 0, "mic2": -6}
        await type_in(app, pilot, "mix-mic2", "")
        assert row(app, "mix-mic2").value == "不加入" and "至少需要两条" in screen_text(app)
        await reach(app, pilot, "mix-mic2")
        await pilot.press("right", *["left"] * 12)
        assert app.export_options()["mix"] == {"mic1": 0, "mic2": -6}
        await pilot.pause()
        assert_palette(app)
        await pilot.press("f6")
        await finish(app, pilot)
    assert app.outputs == [files / "A_synced.mov"]
    assert packets(app.outputs[0]) == packets(files / "A.mp4")[200:]


async def test_listening_again_stops_the_last(files, monkeypatch):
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
        app.go(tui.TIMELINE)
        real = tui.subprocess.Popen
        monkeypatch.setattr(tui.subprocess, "Popen",
                            lambda c, **o: Player(c, **o) if c[0] == "ffplay" else real(c, **o))
        await pilot.press("f7")
        await finish(app, pilot)
        first = app.player
        assert played[0][0] == "ffplay" and 5 < played[0][1] < 17
        await pilot.press("f7")
        await finish(app, pilot)
        assert first.stopped and len(played) == 2
        folder = app.preview_folder.name
    assert app.player.stopped and not tui.Path(folder).exists()


async def test_zoom_and_cursor(files):
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await aligned(app, pilot, files, *VIDEOS, "2.wav")
        app.go(tui.TIMELINE)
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
        await pilot.press("shift+tab")  # 两页共用光标
        await pilot.pause()
        assert app.page == tui.LEVELS and app.cursor_time == 0
        assert_palette(app)


async def test_overwrite_asks_first(files):
    (files / "A.toml").write_text("keep")
    out = files / "A_synced.mov"
    out.write_text("keep")
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await drop(app, pilot, files / "A.mp4", files / "1a.wav")
        await pilot.press("f5")
        await pilot.pause()
        assert isinstance(app.screen, tui.Confirm)
        await pilot.press("escape")
        await finish(app, pilot)
        assert (files / "A.toml").read_text() == "keep" and not app.ready
        await pilot.press("f5")
        await pilot.pause()
        await pilot.press("right", "enter")
        await finish(app, pilot)
        await pilot.press("enter")
        assert app.ready

        await pilot.press("f6")  # 先到导出页看参数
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
        await pilot.press("enter")
        assert [label for _, label, _ in app.screen.options] == ["无重编码", "H.265", "H.264"] + ["不输出"] * sound
        await pilot.press("escape")
        assert (row(app, "acodec").value == "无重编码") if sound else row(app, "acodec") is None
        await pilot.press("f6")  # 没填时间段：只提示
        await finish(app, pilot)
        assert not app.outputs and "未设定范围" in app.messages[-1]
        for page in (tui.TIMELINE, tui.LEVELS, tui.EXPORT):
            app.go(page)
            await pilot.pause()
            assert_palette(app)
        await type_in(app, pilot, "range", "- 10")
        await pilot.press("f6")
        await finish(app, pilot)
    assert app.outputs == [files / f"{name}_cut.mov"]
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
        assert "取消任务" in screen_text(app)
        await drop(app, pilot, files / "B.mp4")  # 处理期间不能加文件
        await pilot.press("escape")
        await finish(app, pilot)
        assert not app.busy and not app.ready and len(app.project.video) == 1 and "取消任务" not in screen_text(app)
        assert not (files / "A.toml").exists()
        await pilot.press("f5", "ctrl+q")
        await finish(app, pilot)
    assert not app.is_running


async def test_picker_and_log(files):
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await drop(app, pilot, files / "2.wav")
        await pilot.press("a")
        await pilot.pause(0.3)
        assert isinstance(app.screen, tui.Picker)
        await pilot.press("down", "down", "down", "enter")  # 按文件名排序：1a.wav 1b.wav 2.wav A.mp4
        await pilot.pause()
        assert len(app.project.video) + len(app.project.mic1) >= 1
        await pilot.press("a")
        await pilot.pause(0.3)
        await pilot.press("slash", *"nowhere", "enter")
        assert isinstance(app.screen, tui.Picker) and "路径不存在" in app.messages[-1]
        app.focused.value = str(files / "B.mp4")
        await pilot.press("enter")
        await pilot.pause()
        assert "B.mp4" in [c.file.name for c in app.project.files]
        await pilot.press("l")
        await pilot.pause()
        assert isinstance(app.screen, tui.LogView)
        await pilot.press("escape")
        await pilot.pause()
        assert len(app.screen_stack) == 1


async def test_output_path(files, tmp_path):
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await aligned(app, pilot, files, "A.mp4", "1a.wav")
        app.go(tui.EXPORT)
        await type_in(app, pilot, "output", str(files / "own.mov"))
        assert app.project.format == "mov" and app.output == files / "own.mov"
        await change(app, pilot, "format", "MKV")
        assert app.output == files / "own.mkv"
        other = tmp_path / "other place"
        other.mkdir()
        await type_in(app, pilot, "output", str(other) if WINDOWS else str(other).replace(" ", "\\ "))  # 从访达拖入文件夹
        assert app.output == other / "A_synced.mkv"
        await type_in(app, pilot, "output", str(files / "own.avi"))
        assert "不支持的扩展名" in app.messages[-1]
        await pilot.press("escape")
        await type_in(app, pilot, "output", "")
        assert app.output is None and app.target == files / "A_synced.mkv"


async def test_appearance(files):
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        assert app.theme == "dark"
        await pilot.press("t", "t")
        await pilot.pause()
        assert app.theme == "light" == settings.appearance()
        assert_palette(app)
        await aligned(app, pilot, files, "A.mp4", "B.mp4", "1a.wav")
        for page in range(4):
            app.go(page)
            await pilot.pause()
            assert_palette(app)
        await pilot.press("t")
        assert settings.appearance() == "auto" and app.theme == "dark"


async def test_mouse(files):
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await aligned(app, pilot, files, "A.mp4", "B.mp4", "1a.wav")
        await pilot.click("#files", offset=(5, 1))
        assert app.clip.file.name == "A.mp4" and len(app.screen_stack) == 1
        await pilot.click("#files", offset=(5, 1))  # 再点一下才编辑
        await pilot.pause()
        assert isinstance(app.screen, tui.Menu)
        await pilot.press("escape")
        await pilot.click("#tab3")
        await pilot.click("#options", offset=(13, 1))
        await pick(app, pilot, "H.265")
        await pilot.pause()
        assert app.page == tui.EXPORT and app.project.export.video["codec"] == "h265"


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


def color_of(app, text):
    """屏幕上第一处 text 的 (文字颜色, 底色)，用配色表里的名字。"""
    names = {color.lower(): name for name, color in reversed(tui.PALETTES[app.theme].items())}
    for strip in app.screen._compositor.render_strips():
        for segment in strip:
            if text in segment.text:
                return names.get(segment.style.color.name), names.get(segment.style.bgcolor.name)


@pytest.mark.parametrize("theme", ["dark", "light"])
async def test_each_color_has_one_meaning(files, theme):
    settings.set_appearance(theme)
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await drop(app, pilot, files / "A.mp4", files / "2.wav")
        assert color_of(app, "• ")[0] == "muted" and color_of(app, "对齐")[1] == "orchid"  # 未对齐；当前按钮
        await pilot.press("enter")
        await finish(app, pilot)
        await pilot.press("enter")
        await pilot.pause()
        assert color_of(app, "视频 1")[0] == "lavender" and color_of(app, "机位 1")[0] == "glacier"
        assert color_of(app, "✓ ")[0] == "mint" and color_of(app, "> ")[0] == "orchid"

        app.go(tui.EXPORT)
        await pilot.pause()
        assert color_of(app, "无重编码")[0] == "mint"
        assert color_of(app, "‹")[0] == "line" and color_of(app, "›")[0] == "orchid"
        await change(app, pilot, "vcodec", "H.264")
        await reach(app, pilot, "vcodec")
        await pilot.pause()
        assert row(app, "vcodec").ends == (True, True)
        assert color_of(app, "‹")[0] == "orchid" and color_of(app, "›")[0] == "orchid"
        assert color_of(app, "H.264")[0] == "mint" and row(app, "attach").check is False
        await pilot.press("left")
        assert listing(app).flash == -1
        await pilot.pause(0.3)
        assert listing(app).flash == 0 and row(app, "vcodec").value == "H.265"
        assert_palette(app)


async def test_checked_files_are_counted(files, monkeypatch):
    monkeypatch.chdir(files)
    app = tui.BootlegApp()
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.press("a")
        await pilot.pause(0.4)
        await pilot.press("down", "space", "space")
        await pilot.pause()
        assert "✓ 2" in screen_text(app) and screen_text(app).count("✓") == 3 and color_of(app, "✓ ")[0] == "mint"
        await pilot.press("up", "space")
        await pilot.pause()
        assert "✓ 1" in screen_text(app)


async def test_progress_catches_up():
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        status = app.query_one(tui.Status)
        status.progress("导出", 0.0)
        status.progress("导出", 0.8)
        assert status.shown == 0 and "80%" in str(status.render())  # 数字不等动画
        await pilot.pause(1.5)
        assert abs(status.shown - 0.8) < 0.01
        status.progress("导出", 0.2)  # 换了一步
        assert status.shown == 0.2
        status.clear()
        assert status.timer is None
        status.progress("导出", 0.5)  # 下一个任务从头画起
        assert status.shown == 0.5
        status.clear()
