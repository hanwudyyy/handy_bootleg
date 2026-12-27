"""常驻播放器：用真的 mpv，画面和声音不送到屏幕和扬声器。"""

import os
import shutil
import signal
import subprocess
import threading
import time

import numpy as np
import pytest
from scipy.io import wavfile
from scipy.signal import butter, sosfilt

from bootleg import cli, levels, player, project, render, tui
from test_multicam import cameras, show as two_cameras  # noqa: F401
from test_project import ORIGIN, SR, created, error_ms, folder, show, source, stereo  # noqa: F401
from test_tui import SIZE, VIDEOS, aligned, files, finish, screen_text  # noqa: F401

pytestmark = pytest.mark.skipif(not shutil.which("mpv"), reason="没有安装 mpv")
QUIET = ["--vo=null", "--ao=null", "--force-window=no"]


@pytest.fixture(autouse=True)
def quiet_window(monkeypatch, no_window):
    monkeypatch.setattr(player, "available", lambda: True)
    monkeypatch.setattr(player, "OPTIONS", player.OPTIONS + QUIET)


def until(test, seconds=10):
    stop = time.time() + seconds
    while not test():
        assert time.time() < stop, "等太久了"
        time.sleep(0.01)


def record(p, folder, at, seconds, *options, **sound):
    """不按时间，尽快放完这一段就退出。"""
    live = player.Player("--untimed", f"--length={seconds}", "--keep-open=no", "--idle=once", *options)
    try:
        live.show(p, folder, at=at, **sound)
        live.wait()
        live.play()
        until(lambda: not live.alive, 30)
    finally:
        live.close()


@pytest.mark.parametrize("at,sound", [
    (5, {"audio": "original"}), (28, {"audio": "mic1"}), (52, {"audio": "mic1"}), (52, {"audio": "mic1", "fill": True}),
    (52, {"audio": "mix", "mix": {"mic1": 0.0, "mic2": -3.0}, "fill": True}),
    (32, {"audio": "mix", "mix": {"mic1": 0.0, "mic2": -3.0}}),  # 空档中间，正好是关键帧
])
def test_sound_is_what_export_gives(show, source, tmp_path, at, sound):
    show.levels["mic1"].gain, show.levels["mic1"].left = -4.0, -2.0
    show.clips("mic1")[0].inverted = sound["audio"] == "mic1"  # 补进来的原声要跟着反过来
    out = tmp_path / "heard.wav"
    record(show, tmp_path, at, 10, "--ao=pcm", f"--ao-pcm-file={out}", "--audio-format=float", f"--audio-samplerate={SR}", **sound)
    rate, heard = wavfile.read(out)
    exported = stereo(render.export(show, tmp_path / "out.wav", start=at, end=at + 10, **sound))
    assert rate == SR and abs(len(heard) / SR - 10) < 0.1
    if sound.get("fill") or sound["audio"] == "original" or at == 28:
        assert abs(error_ms(heard, source, 5, at + 5)) < 30  # 从最近的一帧画面开始，差不到一帧
    # 换文件的接缝处允许差 4 个采样（0.1 毫秒）；测试里两条音轨的声音相同，混音的高频会放大这点误差，只比低频
    if sound["audio"] == "mix":
        low = butter(4, 1000, fs=SR, output="sos")
        heard, exported = (sosfilt(low, x, axis=0) for x in (heard, exported))
    # 每 0.5 秒的音量，左右分别比；录音中断处两边都应该是静音
    size = SR // 2
    a, b = (np.array([np.sqrt((x[i:i + size].astype(float) ** 2).mean(0)) for i in range(size, 9 * SR, size)])
            for x in (heard, exported))
    assert np.abs(a - b).max() < 0.05 * b.max()
    if at == 52:  # 正好从一帧画面开始，可以逐个采样比，正负也要相同
        for i in range(size, 9 * SR, size):
            y = exported[i:i + size, 0].astype(float)
            shifted = [heard[i + k:i + k + size, 0].astype(float) for k in range(-4, 5)]
            assert not y.any() or max((x * y).sum() / np.sqrt((x ** 2).sum() * (y ** 2).sum()) for x in shifted) > 0.95


def test_mixed_tracks_stay_together_after_seeking(show, source, tmp_path):
    """mpv 混音时不看时间戳；在程序里、在播放窗口里跳转后，两条音轨都要对齐到同一刻。"""
    show.mic2[0].inverted = True
    for heard, sign in (("mic1", 1), ("mic2", -1)):
        out = tmp_path / f"{heard}.wav"
        live = player.Player("--untimed", "--length=20", "--keep-open=no", "--idle=once", "--ao=pcm",
                             f"--ao-pcm-file={out}", "--audio-format=float", f"--audio-samplerate={SR}")
        try:
            live.show(show, tmp_path, "mix", {t: 0.0 if t == heard else -80.0 for t in ("mic1", "mic2")}, at=10)
            live.wait()
            live.seek(15.3)
            until(lambda: live.settled)
            live.send("seek", 22.013, "absolute+exact")
            until(lambda: live.aligned > 22 and live.settled)
            begin = live.time
            live.play()
            until(lambda: not live.alive, 30)
        finally:
            live.close()
        sound = sign * wavfile.read(out)[1].astype(float)
        assert abs(error_ms(sound, source, 1, begin + 1)) < 0.1
        expected = source[round((ORIGIN + begin + 1) * SR):][:SR]
        assert (sound[SR:2 * SR, 0] * expected).sum() > 0  # 极性已经统一


def test_commands_do_not_run_into_each_other(show, tmp_path):
    """播放列表很长，发送要分好几次；这时别的线程发的命令不能插到中间。"""
    show.clips("mic1")[0].drift = 5e-5  # 切成很多小段，列表就长了
    live = player.Player()
    try:
        live.show(show, tmp_path, "original")
        live.wait()
        os.kill(live.process.pid, signal.SIGSTOP)  # mpv 忙，暂时不收
        show.mic1[0].drift = 6e-5
        threads = [threading.Thread(target=live.show, args=(show, tmp_path, "mic1")), threading.Thread(target=live.play)]
        for thread in threads:
            thread.start()
            time.sleep(0.3)
        os.kill(live.process.pid, signal.SIGCONT)
        for thread in threads:
            thread.join(10)
        until(lambda: live.tracks and live.settled and live.time > 0.2)
    finally:
        live.close()


def test_gap_shows_the_picture(show, folder, tmp_path):
    a, b = show.gap_list()[0]

    def brightness():
        shutil.rmtree(tmp_path / "img", ignore_errors=True)
        record(show, tmp_path, a + 0.5, 0.3, "--vo=image", f"--vo-image-outdir={tmp_path / 'img'}", audio="mic1")
        first = sorted((tmp_path / "img").iterdir())[0]
        return np.frombuffer(subprocess.run(["ffmpeg", "-v", "error", "-i", str(first), "-vf", "scale=16:9,format=gray",
                             "-f", "rawvideo", "-"], check=True, capture_output=True).stdout, np.uint8).max()

    show.set_gap(None)
    assert brightness() < 5
    show.set_gap(folder / "poster.png")
    assert brightness() > 40


async def ticks(pilot, test, seconds=10):
    stop = time.time() + seconds
    while not test():
        assert time.time() < stop, "等太久了"
        await pilot.pause(0.02)


async def test_cursor_and_window_follow_each_other(files):
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await aligned(app, pilot, files, *VIDEOS, "1a.wav", "2.wav")
        app.go(tui.TIMELINE)
        app.move_cursor(20)
        await pilot.press("space")
        await finish(app, pilot)
        live, folder = app.live, app.preview_folder.name
        await ticks(pilot, lambda: app.cursor_time > 20.5)
        await pilot.press("space")
        assert live.paused
        await pilot.pause(0.4)
        stopped = app.cursor_time
        assert abs(stopped - live.time) < 0.01 and stopped < 24
        await pilot.pause(0.3)
        assert app.cursor_time == stopped
        for time in (30, 41, 52.013, 63):  # 连续移动，只去最后一处
            app.move_cursor(time)
        await ticks(pilot, lambda: live.settled and live.next is None)
        await pilot.pause(0.3)
        assert app.cursor_time == 63 and abs(live.time - 63) < 0.1  # 光标不被取整到帧
        live.send("seek", 10, "absolute+exact")  # 在播放窗口里跳转
        await ticks(pilot, lambda: abs(app.cursor_time - 10) < 0.1)
        await pilot.press("space")
        app.move_cursor(app.project.end)  # 放到结尾停住，再按从最后一秒开始
        await ticks(pilot, lambda: live.ended and live.paused)
        await pilot.press("space")
        await ticks(pilot, lambda: not live.ended and not live.paused)
        await pilot.press("space")

        before = live.sound
        app.go(tui.LEVELS)
        app.project.levels["mic1"].gain -= 6
        app.save()
        await ticks(pilot, lambda: live.sound != before)
        assert app.project.sound == "mic1" and live.sound[0][0][0] == "mic1"
        live.send("keypress", "a")
        await ticks(pilot, lambda: live.sound[0][0][0] == "mic2")
        app.project.export.audio = "original"  # 换了要导出的声音，就听新选的
        app.save()
        await ticks(pilot, lambda: live.sound[0][0][0] == "original")
        app.project.export.audio, app.project.export.mix = "mix", {"mic1": 0.0, "mic2": -3.0}
        app.save()
        await ticks(pilot, lambda: [t for t, _ in live.sound[0]] == ["mic1/0", "mic2/0"])
        assert app.live is live and live.alive

        live.send("quit")
        await ticks(pilot, lambda: app.live is None)
        await pilot.press("space")
        await finish(app, pilot)
        assert app.live.alive and app.live is not live
        live = app.live
    assert not live.alive and not tui.Path(folder).exists()


async def test_switching_while_playing(two_cameras):
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await aligned(app, pilot, two_cameras, "P.mp4", "C.mp4", "A.mp4", "B.mp4", "mic.wav")
        app.go(tui.TIMELINE)
        app.move_cursor(52)
        await pilot.press("space")
        await finish(app, pilot)
        live, before = app.live, app.live.list
        await ticks(pilot, lambda: app.cursor_time > 52.3)
        await pilot.press("enter")  # 选单打开时光标不动，画面继续
        at = app.cursor_time
        await pilot.pause(0.5)
        assert app.cursor_time == at and live.time > at
        await pilot.press("escape", "2")
        await ticks(pilot, lambda: live.list != before and live.settled)
        cut = app.project.cuts[-1].start
        assert abs(app.cursor_time - at) < 3  # 没有跳到别处
        await ticks(pilot, lambda: app.cursor_time > cut + 0.3)
        assert app.cursor_time < cut + 5 and not live.paused
        # 微调刚才的切换点：不管光标过没过去，都不打断播放
        for key, forwarded in ((",", False), (".", True), (".", True)):
            was, shown = app.project.cuts[-1].start, live.list
            live.send("keypress", key) if forwarded else await pilot.press("comma")  # 在播放窗口里按也一样
            await ticks(pilot, lambda: live.list != shown and live.settled)
            assert abs(abs(app.project.cuts[-1].start - was) - 2) < 0.01 and not live.paused
            assert abs(app.cursor_time - app.project.cuts[-1].start) > 0.05
        app.project.cuts.clear()
        app.save()
        await ticks(pilot, lambda: live.list == before)
        await pilot.press("f7")  # 试听对齐时播放窗口先停
        assert live.paused


async def test_window_does_not_open(files, monkeypatch):
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await aligned(app, pilot, files, "A.mp4", "1a.wav")
        monkeypatch.setattr(player, "OPTIONS", ["--no-such-option"])
        app.go(tui.TIMELINE)
        await pilot.press("space")
        await finish(app, pilot)
        assert app.live is None and "没有打开" in app.messages[-1]


def test_command_line(show, capsys, monkeypatch):
    begin = time.time()
    assert cli.main(["preview", str(show.path), "--at", "20", "--duration", "1", "--audio", "mic2"]) == 0
    assert 1 <= time.time() - begin < 8 and "a 切换音轨" in capsys.readouterr().out
    assert cli.main(["preview", str(show.path), "--at", str(show.end - 1)]) == 0  # 放到结尾自己结束
    assert cli.main(["preview", str(show.path), "--at", str(show.end + 1)]) != 0
    assert not (show.path.parent / ".bootleg-tmp").exists()
