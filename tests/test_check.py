"""检查对齐：左耳原声，右耳录音。"""

import subprocess

import numpy as np
import pytest
from scipy.io import wavfile

from bootleg import cli, project, render, tui
from bootleg.ffmpeg import BootlegError
from test_multicam import cameras, show, source  # noqa: F401
from test_tui import SIZE, aligned, assert_no_color, finish, screen_text


def lag(path, begin, end):
    """这一段里右耳比左耳晚多少毫秒，以及相像的程度（反相为负）。"""
    rate, sound = wavfile.read(path)
    left, right = (sound[int(begin * rate):int(end * rate), i].astype(float) for i in (0, 1))
    n = 2 * len(left)
    c = np.fft.irfft(np.conj(np.fft.rfft(left, n)) * np.fft.rfft(right, n))
    at = int(np.argmax(np.abs(c)))
    return (at if at < n / 2 else at - n) / rate * 1000, c[at] / np.sqrt((left ** 2).sum() * (right ** 2).sum())


@pytest.fixture
def p(show):
    return project.create(show / "p.toml", [show / "A.mp4", show / "B.mp4"], [show / "mic.wav"], log=lambda text: None)


def test_three_places_and_both_ears(p, tmp_path):
    said = []
    command = render.render_check(p, tmp_path, log=said.append)
    assert command[0] == "ffplay" and command[-1] == str(tmp_path / "check.wav") and "左耳原声" in said[0]
    rate, sound = wavfile.read(command[-1])
    assert len(sound) == round(15.8 * rate) and np.abs(sound).max() <= 0.91
    loud = np.sqrt((sound[: 5 * rate] ** 2).mean(0))
    assert loud[0] == pytest.approx(loud[1], rel=0.3)
    for begin in (0, 5.4, 10.8):
        late, alike = lag(command[-1], begin, begin + 5)
        assert abs(late) < 1 and alike > 0.8
    p.mic1[0].position += 0.1  # 错开了就要听得出来
    late, _ = lag(render.render_check(p, tmp_path, log=said.append)[-1], 0, 5)
    assert late == pytest.approx(100, abs=1)


@pytest.mark.parametrize("channels,rate", [(1, 44100), (2, 96000)])
def test_other_recording_formats(show, tmp_path, channels, rate):
    """常见的录音机格式：96k 浮点、单声道。"""
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(show / "mic.wav"), "-ar", str(rate), "-ac", str(channels),
                    "-c:a", "pcm_f32le", str(show / "float.wav")], check=True)
    p = project.create(show / "f.toml", [show / "A.mp4"], [show / "float.wav"], log=lambda text: None)
    command = render.render_check(p, tmp_path, log=lambda text: None)
    late, alike = lag(command[-1], 0, 5)
    assert abs(late) < 1 and alike > 0.8


def test_only_one_file(p, tmp_path, monkeypatch):
    heard = []
    monkeypatch.setattr(render, "clock", lambda t: heard.append(t) or "")
    b = p.videos[1]
    render.render_check(p, tmp_path, only=b, log=lambda text: None)
    assert heard and all(b.position <= t < b.end for t in heard)
    b.position = p.end + 500
    with pytest.raises(BootlegError, match="没有与原声重叠"):
        render.render_check(p, tmp_path, only=b)


def test_command_line(p, monkeypatch, capsys):
    played = []
    monkeypatch.setattr(render.subprocess, "run", lambda c, **o: played.append(c) if c[0] == "ffplay" else real(c, **o))
    assert cli.main(["preview", str(p.path), "--check"]) == 0
    assert played[0][-1].endswith("check.wav") and "右耳" in capsys.readouterr().out
    assert not (p.path.parent / ".bootleg-tmp").exists()


real = render.subprocess.run


@pytest.mark.parametrize("size", [SIZE, (80, 24)])
async def test_in_the_interface(show, monkeypatch, size):
    played = []

    class Player:
        def __init__(self, command, **options):
            played.append(command)

        def poll(self):
            return 0

    popen = tui.subprocess.Popen
    monkeypatch.setattr(tui.subprocess, "Popen", lambda c, **o: Player(c, **o) if c[0] == "ffplay" else popen(c, **o))
    app = tui.BootlegApp()
    async with app.run_test(size=size) as pilot:
        await pilot.press("f7")
        assert not played and "对齐" in app.messages[-1] and "检查对齐" not in screen_text(app)
        await aligned(app, pilot, show, "A.mp4", "B.mp4", "mic.wav")
        assert "[检查对齐 F7]" in screen_text(app) and "F7" in app.messages[-1]
        assert_no_color(app)
        for page in range(4):
            app.go(page)
            await pilot.press("f7")
            await finish(app, pilot)
            assert len(played) == page + 1 and "左耳原声" in screen_text(app)
    assert not (show / ".bootleg-tmp").exists()


async def test_nothing_to_compare(show):
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await aligned(app, pilot, show, "mic.wav")
        assert "[检查对齐 F7]" not in screen_text(app)
        await pilot.press("f7")
        await finish(app, pilot)
        assert "无法用听的方式检查" in app.messages[-1]
