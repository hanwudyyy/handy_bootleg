"""没有视频的工程、只导出声音、配图，以及检查结果。"""

import shutil
import subprocess

import numpy as np
import pytest
from scipy.io import wavfile
from textual.widgets import DataTable

from bootleg import cli, ffmpeg, findings, levels, project, render, tui
from bootleg.ffmpeg import BootlegError
from test_bootleg import SR, music
from test_project import folder, show, created, source, stereo  # noqa: F401
from test_tui import SIZE, aligned, assert_no_color, drop, files, finish, screen_text, type_in  # noqa: F401


def pcm(path, start=0.0, duration=None):
    cut = ["-ss", str(start)] + (["-t", str(duration)] if duration else [])
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), *cut, "-f", "s32le", "-"],
                         capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.int32)


def center(path, time):
    """画面正中的颜色。"""
    raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", str(time), "-i", str(path), "-frames:v", "1",
                          "-vf", "scale=160:90", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                         capture_output=True, check=True).stdout
    r, g, b = np.frombuffer(raw, np.uint8).reshape(90, 160, 3)[45, 80].astype(int)
    return "red" if r > 150 and g < 90 else "black" if max(r, g, b) < 40 else (r, g, b)


def stamped(path, seconds, samples, date="2026-12-24"):
    """写一个带录音机时间戳的 24 bit wav，和真实录音机一样。"""
    plain = path.with_suffix(".tmp.wav")
    wavfile.write(plain, SR, samples)
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(plain), "-c:a", "pcm_s24le", "-write_bext", "1",
                    "-metadata", f"time_reference={round(seconds * SR)}", "-metadata", "encoded_by=REC",
                    "-metadata", f"origination_date={date}", str(path)], check=True)
    plain.unlink()
    return path


@pytest.fixture
def split(tmp_path):
    """一次录音被录音机分成两个文件，跨过午夜；声音没有任何重叠。"""
    x = (music(40, 5) * 20000).astype(np.int16)
    cut = 25 * SR + 123
    begin = 86400 - 10.0
    a = stamped(tmp_path / "b.wav", begin, x[:cut])
    b = stamped(tmp_path / "a.wav", (begin + cut / SR) % 86400, x[cut:], "2026-12-25")
    return a, b, x


def marks(p):
    levels.measure_all(p, lambda _: None)
    return [(f.mark, f.text, f.action[:1]) for f in findings.collect(p)]


def test_split_recording_is_joined_by_clock(split, tmp_path):
    a, b, x = split
    p = project.create(tmp_path / "p.toml", [], [b, a])  # 文件名顺序是反的，以时间戳为准
    p.check()
    at = {c.file.name: c.position for c in p.mic1}
    assert at["b.wav"] == 0 and abs(at["a.wav"] - (25 + 123 / SR)) < 1e-6
    found = marks(p)
    assert any(m == "✓" and "无缝衔接" in t for m, t, _ in found) and all(m != "!" for m, *_ in found)
    out = render.export(p, tmp_path / "out.wav")
    stream = ffmpeg.probe(out).streams[0]
    assert stream["codec_name"] == "pcm_s24le" and int(stream["sample_rate"]) == SR
    assert np.array_equal(pcm(out)[::2], x.astype(np.int32) << 16)  # 单声道录音导出为双声道


def test_recording_from_another_day_is_not_placed(split, tmp_path):
    a, *_ = split
    other = stamped(tmp_path / "c.wav", 86400 - 5.0, (music(20, 77) * 20000).astype(np.int16), "2026-12-20")
    p = project.create(tmp_path / "p.toml", [], [a, other])
    assert p.mic1[1].position is None
    assert [f.action[0] for f in findings.collect(p)] == ["clip"]


def test_names_are_the_last_resort(tmp_path):
    for name, seed in (("take10", 1), ("take2", 2)):
        wavfile.write(tmp_path / f"{name}.wav", SR, (music(20, seed) * 20000).astype(np.int16))
    p = project.create(tmp_path / "p.toml", [], [tmp_path / "take10.wav", tmp_path / "take2.wav"])
    assert {c.file.name: c.position for c in p.mic1} == {"take2.wav": 0, "take10.wav": 20}
    assert marks(p)[0][0] == "!" and "按文件名" in marks(p)[0][1]


def test_single_recording_is_placed_again_when_video_arrives(folder, tmp_path):
    p = project.create(tmp_path / "p.toml", [], [folder / "2.wav"])
    assert p.mic1[0].position == 0
    p.video = [project.Clip(folder / "A.mp4")]
    project.locate(p, lambda _: None)
    assert abs(p.mic1[0].position + 10) < 0.01  # 不是停在 0


@pytest.fixture
def mics(folder, tmp_path):
    for name in ("1a.wav", "1b.wav", "2.wav", "poster.png"):
        shutil.copy(folder / name, tmp_path / name)
    return project.create(tmp_path / "m.toml", [], [tmp_path / "1a.wav", tmp_path / "1b.wav"],
                          [tmp_path / "2.wav"])


def test_mics_align_without_video(mics):
    at = {c.file.name: c.position for c in mics.mic1 + mics.mic2}
    assert at["2.wav"] == 0 and abs(at["1a.wav"] - 5) < 0.002 and abs(at["1b.wav"] - 70) < 0.02


@pytest.mark.parametrize("ext", ["mp4", "mkv"])
def test_pictures(mics, tmp_path, ext):
    path = str(mics.path)
    assert cli.main(["picture", path, "--at", "0:12", "--image", str(tmp_path / "poster.png")]) == 0
    assert cli.main(["picture", path, "--at", "0:27.5", "--black"]) == 0
    p = project.load(path)
    out = render.export(p, tmp_path / f"o.{ext}", "mic1", ["mic2"], start=4, end=40)
    media = ffmpeg.probe(out)
    assert abs(media.duration - 36) < 0.05 and len(media.audio) == 2
    assert (media.video["width"], media.video["height"]) == (1920, 1080)
    assert [center(out, t) for t in (7.5, 8.5, 23, 24)] == ["black", "red", "red", "black"]
    decoded = subprocess.run(["ffmpeg", "-v", "error", "-i", str(out), "-f", "null", "-"],
                             capture_output=True, text=True)
    assert decoded.returncode == 0 and not decoded.stderr
    wav = render.export(p, tmp_path / "o.wav", "mic1", start=4, end=40)
    a, b = stereo(out), stereo(wav)
    n = min(len(a), len(b))
    assert n > 35.9 * SR and abs(a[:n] - b[:n]).max() < 1e-4  # 视频里的声音与 wav 相同
    assert cli.main(["picture", path, "--at", "0:12", "--remove"]) == 0
    assert [x.start for x in project.load(path).pictures] == [0, 27.5]


def test_wav_from_project_with_video(show, tmp_path):
    out = render.export(show, tmp_path / "o.wav", "mic1", start=10, end=20)
    whole = render.export(show, tmp_path / "w.wav", "mic1")
    assert ffmpeg.probe(out).video is None and abs(ffmpeg.probe(out).duration - 10) < 1e-3
    assert abs(ffmpeg.probe(whole).duration - show.end) < 0.01
    with pytest.raises(BootlegError, match="一条音轨"):
        render.export(show, tmp_path / "x.wav", "mic1", ["mic2"])


def test_missing_picture_and_wrong_command(mics, show, tmp_path, capsys):
    mics.pictures[0].image = "gone.png"
    with pytest.raises(BootlegError, match="找不到图片"):
        render.export(mics, tmp_path / "o.mp4")
    assert cli.main(["gap", str(mics.path), "1", "--black"]) == 1
    assert cli.main(["picture", str(show.path), "--black"]) == 1


def test_show_lists_findings(show, capsys):
    assert cli.main(["show", str(show.path)]) == 0
    text = capsys.readouterr().out
    assert "检查结果" in text and "画面空档 1" in text


@pytest.mark.parametrize("size", [SIZE, (80, 24)])
async def test_findings_lead_to_the_fix(files, size):
    app = tui.BootlegApp()
    async with app.run_test(size=size) as pilot:
        await aligned(app, pilot, files, "A.mp4", "B.mp4", "1a.wav", "1b.wav", "2.wav")
        table = app.query_one("#findings")
        assert app.found[0].action == ("gain", "mic2") or app.found[0].action == ("gain", "mic1")
        assert "削顶" in screen_text(app) and "增益设为自动" in screen_text(app)
        assert "需要处理" in app.messages[-1]
        assert app.query_one("#align").region.bottom <= size[1] - 3  # 小窗口里按钮也没被挤掉
        assert_no_color(app)
        track = app.found[0].action[1]
        table.focus()
        await pilot.press("home", "enter")
        await pilot.pause()
        assert abs(levels.peak_after(app.project, track) + 1) < 0.01 and app.page == tui.FILES
        assert ("gain", track) not in [f.action for f in app.found]
        gap = next(i for i, f in enumerate(app.found) if f.action[:1] == ("gap",))
        table.move_cursor(row=gap)
        await pilot.press("enter")
        await pilot.pause()
        assert app.page == tui.TIMELINE and abs(app.cursor_time - 30) < 0.01


async def test_audio_only_flow(files):
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await aligned(app, pilot, files, "1a.wav", "1b.wav", "2.wav")
        assert app.ready and app.project.path.name == "1a.toml"
        await pilot.press("f6")
        await pilot.pause()
        assert app.project.format == "wav" and not app.query_one("#formatrow").display
        assert "只要声音" in str(app.query_one("#summary").render())
        assert_no_color(app)
        await pilot.press("f6")
        await finish(app, pilot)
        wav = app.outputs[0]
        assert wav.name == "1a_synced.wav" and ffmpeg.probe(wav).video is None

        app.go(tui.TIMELINE)
        await pilot.pause()
        assert "黑场" in screen_text(app)
        await drop(app, pilot, files / "poster.png")
        app.move_cursor(20)
        await pilot.click("#split")
        await pilot.pause()
        assert app.gap == 2 and [x.image for x in app.project.pictures] == ["poster.png", "black"]
        await drop(app, pilot, files / "poster.png", files / "poster.png")
        assert "一张" in app.messages[-1]
        app.move_cursor(40)
        await pilot.click("#split")
        await pilot.pause()
        await pilot.click("#merge")
        await pilot.pause()
        assert len(app.project.pictures) == 2 and app.gap == 2
        assert_no_color(app)

        app.go(tui.EXPORT)
        app.press("kind", 1)
        await pilot.pause()
        assert app.project.format == "mp4" and app.query_one("#output").value.endswith(".mp4")
        assert app.query_one("#picturerow").display and "1 张图片、黑场" in str(app.query_one("#summary").render())
        await type_in(app, pilot, "end", "30")
        await pilot.press("f6")
        await finish(app, pilot)
    out = app.outputs[1]
    assert [center(out, t) for t in (19, 21)] == ["red", "black"]
    assert project.load(files / "1a.toml").export.format == "mp4"


async def test_wav_from_video_only(files):
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await aligned(app, pilot, files, "A.mp4")
        app.press("kind", 0)
        await pilot.pause()
        await pilot.press("f6")  # 不裁剪也可以
        await finish(app, pilot)
        await type_in(app, pilot, "output", str(files / "own.mov"))
        assert app.project.format == "mov" and app.project.cut_only
    assert app.outputs[0].suffix == ".wav" and abs(ffmpeg.probe(app.outputs[0]).duration - 30) < 0.1


@pytest.mark.parametrize("ext", ["gif", "jpg", "heic"])
def test_picture_kinds_and_photo_size(mics, tmp_path, ext):
    """HEIC 由许多小块拼成，GIF 不能循环读取，都要能当图片用。"""
    photo = tmp_path / f"photo.{ext}"
    made = tmp_path / "made.png"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=red:s=1301x867", "-frames:v", "1",
                    str(made)], check=True)
    if ext == "heic":
        if not shutil.which("sips"):
            pytest.skip("只有 macOS 能生成 HEIC")
        subprocess.run(["sips", "-s", "format", "heic", str(made), "--out", str(photo)], check=True,
                       capture_output=True)
    else:
        subprocess.run(["ffmpeg", "-v", "error", "-i", str(made), str(photo)], check=True)
    mics.change_picture(0, photo)
    for size, want in (("auto", (1920, 1080)), ("photo", (1300, 866))):
        mics.size = size
        out = render.export(mics, tmp_path / f"{size}.mp4", end=2)
        video = ffmpeg.probe(out).video
        assert (video["width"], video["height"]) == want and center(out, 1) == "red"


async def test_picture_size_in_ui(files):
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await aligned(app, pilot, files, "2.wav")
        app.details = True
        app.go(tui.EXPORT)
        app.press("kind", 1)
        await pilot.pause()
        assert "1080p" in screen_text(app) and "照片原尺寸" not in screen_text(app)  # 还没有照片
        await drop(app, pilot, files / "poster.png")
        assert "照片原尺寸" in screen_text(app)
        app.press("size", 2)
        await pilot.pause()
        assert app.project.size == "photo" and "400x400" in str(app.query_one("#summary").render())
        app.press("size", 1)
        await pilot.pause()
        assert "3840x2160" in str(app.query_one("#summary").render())
        assert_no_color(app)


async def test_one_picture_in_several_narrow_gaps(files):
    """空档占不满一格时，点它那一格也要选中，同一张图才能放进每一个空档。"""
    p = project.Project(files / "gaps.toml", [], [], [])
    for i, start in enumerate((0, 31, 62.5, 1000, 1030.7, 2000)):
        shutil.copy(files / "A.mp4", files / f"v{i}.mp4")
        p.video.append(project.Clip(files / f"v{i}.mp4", float(start)))
    p.save()
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await drop(app, pilot, p.path)
        await finish(app, pilot)
        app.go(tui.TIMELINE)
        await pilot.pause()
        canvas, gaps = app.query_one("#timeline"), app.project.gap_list()
        for number, (a, b) in enumerate(gaps, 1):
            if canvas.column(a) in [canvas.column(x) for x, _ in gaps[:number - 1]]:
                continue  # 与前一个空档在同一格，只能放大或按 N
            await pilot.click("#timeline", offset=(tui.MARGIN + canvas.column(a), 0))
            await pilot.pause()
            assert app.gap == number and a <= app.cursor_time < b
            await drop(app, pilot, files / "poster.png")
        app.query_one("#timeline").focus()
        await pilot.press("home")
        for number in range(1, len(gaps) + 1):
            await pilot.press("n")
            assert app.gap == number
            await drop(app, pilot, files / "poster.png")
        assert [app.project.gap_picture(i).name for i in range(1, len(gaps) + 1)] == ["poster.png"] * len(gaps)
        assert "可以用在多处" in app.messages[-1]
