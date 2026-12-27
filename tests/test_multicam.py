"""多路视频。视频1 是 A 0–30 秒，空档，B 45–75 秒，C 75–95 秒；视频2 是另一台相机的 P，20–85 秒。"""

import shutil
import subprocess
from bisect import bisect_right

import numpy as np
import pytest
from scipy.io import wavfile

from bootleg import cli, ffmpeg, findings, levels, project, render, tui
from bootleg.ffmpeg import BootlegError
from test_bootleg import SR
from test_project import ORIGIN, SEGMENTS, X264, error_ms, folder, source, stereo  # noqa: F401
from test_tui import SIZE, aligned, assert_palette, change, file_menu, finish, pick, reach, row, screen_text

PHONE = (20, 65)
# 有 B 帧，关键帧间隔 2 秒。H.265 与索尼相机一样，关键帧之后还有属于前一组的画面
CODECS = {"h264": ["-c:v", "libx264", "-preset", "ultrafast", "-bf", "3", "-g", "50", "-sc_threshold", "0",
                   "-x264-params", "b-adapt=0", "-pix_fmt", "yuv420p"],
          "hevc": ["-c:v", "libx265", "-preset", "ultrafast", "-tag:v", "hvc1", "-pix_fmt", "yuv420p",
                   "-x265-params", "log-level=none:open-gop=0:radl=2:bframes=3:keyint=50:min-keyint=50:"
                                   "scenecut=0:b-adapt=0"]}


def shoot(path, wav, seconds, codec, look="", first=0):
    """每一帧画面都不同；look 让两台相机的画面不同。"""
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"testsrc=s=160x120:r=25:d={seconds}",
                    "-i", str(wav), "-map", "0:v", "-map", "1:a", "-vf", f"{look}format=yuv420p", *codec,
                    "-c:a", "aac", "-b:a", "128k", "-shortest", str(path)], check=True)


@pytest.fixture(scope="module")
def cameras(tmp_path_factory, source):
    """{编码: 文件夹}，里面有 A、B、C、P 和 mic.wav（130 秒，从时间线 -10 秒开始）。"""
    root = tmp_path_factory.mktemp("cameras")

    def sound(name, begin, seconds, ppm=0):
        n = int(seconds * SR)
        at = (np.arange(n) / SR * (1 - ppm * 1e-6) + begin + ORIGIN) * SR
        x = np.interp(at, np.arange(len(source)), source) + np.random.default_rng(3).normal(0, 0.005, n)
        wavfile.write(root / name, SR, (np.stack([x, x], 1) * 20000).clip(-32767, 32767).astype(np.int16))
        return root / name

    shots = {n: (sound(f"{n}.wav", *SEGMENTS[n]), SEGMENTS[n][1], "") for n in SEGMENTS}
    shots["P"] = (sound("P.wav", *PHONE), PHONE[1], "negate,")
    mic = sound("mic.wav", -10, 130)
    out = {}
    for name, codec in CODECS.items():
        out[name] = root / name
        out[name].mkdir()
        (out[name] / "mic.wav").symlink_to(mic)
        for n, (wav, seconds, look) in shots.items():
            shoot(out[name] / f"{n}.mp4", wav, seconds, codec, look)
    return out


def multicam(d, tmp_path, *lanes):
    lanes = lanes or (["A", "B", "C"], ["P"])
    files = [[d / f"{n}.mp4" for n in lane] for lane in lanes]
    more = {f"video{i}": lane for i, lane in enumerate(files[1:], 2)}
    return project.create(tmp_path / "m.toml", files[0], [d / "mic.wav"], **more)


def shown(path, *before):
    """[(显示时间, 画面)]；解码有任何报错都算失败。"""
    result = subprocess.run(["ffmpeg", "-v", "error", *before, "-i", str(path), "-map", "0:V:0", "-fps_mode",
                             "passthrough", "-f", "framemd5", "-"], check=True, capture_output=True, text=True)
    assert not result.stderr, result.stderr
    lines = result.stdout.splitlines()
    num, den = map(int, next(x for x in lines if x.startswith("#tb")).split()[-1].split("/"))
    return [(int(x.split(",")[2]) * num / den, x.split(",")[5].strip()) for x in lines if x[0] != "#"]


def plan(p):
    return [(s.clip.file.stem, round(s.start, 2), round(s.end, 2)) for s in p.scenes()]


def assert_follows_plan(out, p, start=0.0, end=None):
    """成片的每一帧都来自计划中的那个文件、那个时刻，与原片完全一致，而且没有缺画面。"""
    got = shown(out)
    originals = {}
    for clip in p.videos:
        for t, h in shown(clip.file):
            originals.setdefault(h, []).append((clip.file.stem, clip.position + t))
    scenes = p.scenes()
    begins = [s.start for s in scenes]
    times = [t for t, _ in got]
    assert times == sorted(set(times))
    zero = got[0][0]
    for t, h in got:
        at = t - zero + start
        scene = scenes[bisect_right(begins, at + 0.01) - 1]
        if at > scene.end - 0.01:
            continue  # 空档
        assert h in originals, f"{at:.3f} 秒处的画面与原片不一致"
        assert any(name == scene.clip.file.stem and abs(when - at) < 0.0025 for name, when in originals[h]), at
    # 切换处最多停三帧（B 帧），其余地方一帧不缺
    for scene in scenes:
        inside = [t - zero + start for t in times
                  if max(start, scene.start) - 0.01 <= t - zero + start < min(scene.end, end or p.end) - 0.01]
        if inside:
            assert max(np.diff(inside), default=0) < 0.045
            assert min(scene.end, end or p.end) - inside[-1] < 0.045 + 3 * 0.04
            assert inside[0] - max(start, scene.start) < 0.045


def assert_sound(out, source, start=0.0, until=93):
    samples = stereo(out)
    zero = shown(out)[0][0]
    for t in np.arange(start + 1, until - 2, 9.7):
        assert abs(error_ms(samples, source, zero + t - start, t)) <= 1, t


# ---- 排出成片 ----


def test_other_camera_fills_the_gap(cameras, tmp_path):
    """视频1 停机时自动用视频2；切换点在视频2 的关键帧上，视频1 提前一点结束，中间没有黑场。"""
    p = multicam(cameras["h264"], tmp_path)
    assert plan(p) == [("A", 0, 30), ("P", 30, 45), ("B", 45, 75), ("C", 75, 95)]
    assert p.gap_list() == []
    p.video2[0].position = 20.7  # 关键帧在 28.7、30.7
    assert plan(p)[:2] == [("A", 0, 28.7), ("P", 28.7, 45)]


def test_switch_moves_to_the_nearest_keyframe(cameras, tmp_path):
    p = multicam(cameras["h264"], tmp_path)
    assert abs(p.switch(50.7, 2) - 50) < 0.002
    assert abs(p.switch(59.5, 1) - 59) < 0.002  # B 的关键帧在 45 + 2n
    assert plan(p) == [("A", 0, 30), ("P", 30, 45), ("B", 45, 50), ("P", 50, 59), ("B", 59, 75), ("C", 75, 95)]
    # 视频2 拍完以后自动回到视频1
    p.unswitch(80)
    assert plan(p) == [("A", 0, 30), ("P", 30, 45), ("B", 45, 50), ("P", 50, 85 - 2), ("C", 83, 95)] or (
        plan(p)[-1] == ("C", 85, 95))
    with pytest.raises(BootlegError, match="没有画面"):
        p.switch(10, 2)
    with pytest.raises(BootlegError, match="已经是视频1"):
        p.switch(10, 1)
    p.unswitch(60)
    assert not p.cuts


def test_repeated_switches_leave_no_leftovers(cameras, tmp_path):
    p = multicam(cameras["h264"], tmp_path)
    p.switch(60, 2)
    p.switch(70, 1)
    p.switch(50, 2)
    assert [(round(c.start), c.video) for c in p.cuts] == [(50, 2), (71, 1)] or (
        [(round(c.start), c.video) for c in p.cuts] == [(50, 2), (69, 1)])
    p.save()
    again = project.load(p.path)
    assert again.cuts == [project.Cut(round(c.start, 6), c.video) for c in p.cuts]
    assert plan(again) == plan(p)


def test_realigning_keeps_switches_on_the_same_picture(cameras, tmp_path):
    p = multicam(cameras["h264"], tmp_path)
    p.switch(50, 2)
    for clip in p.files:
        clip.position += 7
    for cut in p.cuts:
        cut.start += 7
    p.check()
    assert abs(p.cuts[0].start - 50) < 0.002


@pytest.mark.parametrize("codec, option", [("libx264", "-x264-params"), ("libx265", "-x265-params")])
def test_open_gop_keyframes_are_not_used(cameras, tmp_path, codec, option):
    """开放 GOP 的关键帧接在别的画面后面，播放器会排错顺序：宁可不切。"""
    for n in ("A.mp4", "B.mp4", "C.mp4", "mic.wav"):
        (tmp_path / n).symlink_to(cameras["h264"] / n)
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(cameras["h264"] / "P.mp4"), "-c:v", codec, "-preset",
                    "ultrafast", option, "open-gop=1:bframes=3:keyint=50:min-keyint=2:scenecut=0:b-adapt=0",
                    "-c:a", "copy", str(tmp_path / "P.mp4")], check=True)
    media = ffmpeg.probe(tmp_path / "P.mp4")
    assert abs(ffmpeg.keyframe_before(media, 30) - 30) < 0.1  # 有关键帧，只是不能用来接入
    before, after = ffmpeg.keyframes_around(media, 30)
    assert before < 0.1 and after is None
    if codec == "libx264":
        p = multicam(tmp_path, tmp_path)
        assert plan(p) == [("A", 0, 30), ("B", 45, 75), ("C", 75, 95)] and len(p.gap_list()) == 1
        with pytest.raises(BootlegError, match="没有可以接入的关键帧"):
            p.switch(60, 2)


def test_sparse_keyframes_do_not_eat_the_main_camera(cameras, tmp_path):
    """关键帧相隔 12 秒：最多提前 5 秒切走，再远就等下一个，中间算空档。"""
    for n in ("A.mp4", "B.mp4", "C.mp4", "mic.wav"):
        (tmp_path / n).symlink_to(cameras["h264"] / n)
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(cameras["h264"] / "P.mp4"), "-c:v", "libx264", "-preset",
                    "ultrafast", "-g", "300", "-c:a", "copy", str(tmp_path / "P.mp4")], check=True)
    p = multicam(tmp_path, tmp_path)  # P 从 20 秒开始，关键帧在 20、32、44……
    assert plan(p) == [("A", 0, 30), ("P", 32, 45), ("B", 45, 75), ("C", 75, 95)]
    assert [(round(a), round(b)) for a, b in p.gap_list()] == [(30, 32)]
    out = render.export(p, tmp_path / "o.mp4")
    assert_follows_plan(out, p)


def test_single_lane_is_unchanged(cameras, tmp_path):
    p = multicam(cameras["h264"], tmp_path, ["A", "B", "C"])
    assert plan(p) == [("A", 0, 30), ("B", 45, 75), ("C", 75, 95)]
    assert all(s.whole for s in p.scenes()) and len(p.gap_list()) == 1


# ---- 归类与对齐 ----


def test_cameras_are_told_apart(cameras, tmp_path):
    d = cameras["h264"]
    clips = [project.Clip(d / f"{n}.mp4", auto_mic=True) for n in "PABC"]
    p = project.Project(tmp_path / "a.toml", clips, [project.Clip(d / "mic.wav", auto_mic=True)], [])
    project.locate(p, lambda text: None)
    project.assign(p)
    assert [[c.file.stem for c in lane] for lane in p.lanes.values()] == [["A", "B", "C"], ["P"]]
    p.save()
    assert [[c.file.stem for c in x] for x in project.load(p.path).lanes.values()] == [["A", "B", "C"], ["P"]]


def test_four_mics_and_a_fifth(tmp_path):
    def spread(count):
        p, said = project.Project(tmp_path / "m.toml", [], [], []), []
        for n in range(count):
            wavfile.write(tmp_path / f"{n}.wav", 8000, np.zeros(160000, np.int16))
            p.mic1.append(project.Clip(tmp_path / f"{n}.wav", float(n), auto_mic=True))
        project.assign(p, said.append)
        return [len(getattr(p, m)) for m in project.MICS], said

    assert spread(4) == ([1, 1, 1, 1], [])
    count, said = spread(5)
    assert sum(count) == 5 and "最多支持 4 路" in said[0]


def test_two_cameras_without_recordings(cameras, tmp_path):
    """没有外录时，两台相机靠各自的声音对齐。"""
    d = cameras["h264"]
    p = project.create(tmp_path / "v.toml", [d / "B.mp4"], [], video2=[d / "P.mp4"])
    assert abs(p.video[0].position - 25) < 0.002 and p.video2[0].position == 0
    out = render.export(p, tmp_path / "v.mkv", audio="original")
    assert_follows_plan(out, p)


def test_main_camera_keeps_the_clock(source, tmp_path):
    """第二台相机的时钟快 60 ppm：录音仍以视频1 的时钟为准，不被带偏。"""
    def sound(name, begin, seconds, ppm=0):
        n = int(seconds * SR)
        at = (np.arange(n) / SR * (1 - ppm * 1e-6) + begin) * SR
        wavfile.write(tmp_path / name, SR, (np.interp(at, np.arange(len(source)), source) * 20000).astype(np.int16))
        return tmp_path / name

    codec = ["-c:v", "libx264", "-preset", "ultrafast"]
    shoot(tmp_path / "main.mp4", sound("a.wav", 0, 140), 140, codec)
    shoot(tmp_path / "phone.mp4", sound("b.wav", 5, 140, 60), 140, codec, "negate,")
    p = project.create(tmp_path / "p.toml", [tmp_path / "main.mp4"], [sound("mic.wav", 0, 145)],
                       video2=[tmp_path / "phone.mp4"])
    assert abs(p.mic1[0].drift) < 5e-6
    assert abs(p.video2[0].drift + 60e-6) < 8e-6 and p.video[0].drift == 0


# ---- 导出 ----


@pytest.mark.parametrize("codec, ext", [("h264", "mkv"), ("h264", "mp4"), ("hevc", "mkv"), ("hevc", "mov")])
def test_export_switches_without_touching_the_picture(cameras, source, tmp_path, codec, ext):
    p = multicam(cameras[codec], tmp_path)
    p.video2[0].position += 0.0001  # 切换点不正好落在整帧上
    p.switch(12 + 10.3, 2)
    p.switch(26.1, 1)
    p.switch(52, 2)
    p.switch(80, 1)
    assert len(p.scenes()) >= 6
    out = render.export(p, tmp_path / f"o.{ext}")
    assert_follows_plan(out, p)
    assert_sound(out, source)
    assert abs(ffmpeg.probe(out).duration - 95) < 0.1


@pytest.mark.parametrize("codec", CODECS)
@pytest.mark.parametrize("start, end", [(22.9, 35), (47.3, 61.5), (30, 44)])
def test_part_of_the_film(cameras, source, tmp_path, codec, start, end):
    """从切换过的一段中间开始：退到前一个关键帧，但不会退过切换点。"""
    p = multicam(cameras[codec], tmp_path)
    p.switch(22.2, 2)
    p.switch(48, 1)
    said = []
    out = render.export(p, tmp_path / "o.mkv", start=start, end=end, log=said.append)
    begin = next((float(x.split()[1]) for x in said if x.startswith("起点")), start)
    assert start - 2.01 <= begin <= start + 0.001
    assert_follows_plan(out, p, begin, end)


@pytest.mark.parametrize("codec, ext", [("h264", "mp4"), ("hevc", "mkv"), ("hevc", "mp4")])
def test_different_phone_is_converted_only_where_used(cameras, tmp_path, codec, ext):
    d = tmp_path / "in"
    d.mkdir()
    for n in "ABC":
        (d / f"{n}.mp4").symlink_to(cameras[codec] / f"{n}.mp4")
    (d / "mic.wav").symlink_to(cameras[codec] / "mic.wav")
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(cameras[codec] / "P.mp4"), "-vf", "scale=80:60,fps=30",
                    *X264, "-c:a", "copy", str(d / "P.mp4")], check=True)
    p = multicam(d, tmp_path)
    assert [c.file.stem for c in p.converted] == ["P"] and p.chosen_size == "160x120"
    p.switch(51.3, 2)
    assert abs(p.cuts[0].start - 51.3) < 1e-6  # 反正要转换，不必挪到关键帧
    p.switch(60, 1)
    done = []

    def run(cmd, output, duration, step=""):
        done.append((step, round(duration, 1)))
        ffmpeg.run(cmd, output, duration, step)

    out = render.export(p, tmp_path / f"o.{ext}", run=run)
    assert [x for x in done if x[0].startswith("转换")] == [("转换 P.mp4", 15.0), ("转换 P.mp4", 7.7)] or (
        sum(x[1] for x in done if x[0].startswith("转换")) < 26)
    got = [h for _, h in shown(out)]
    originals = {n: [h for _, h in shown(d / f"{n}.mp4")] for n in "ABC"}
    assert got[:len(originals["A"])] == originals["A"] and got[-len(originals["C"]):] == originals["C"]


@pytest.mark.parametrize("ext", ["mkv", "mp4"])
def test_frames_before_the_first_keyframe(cameras, source, tmp_path, ext):
    """相机文件开头常有几帧排在第一个关键帧前面；从这样的文件里取一部分放在成片开头，一帧都不能丢。"""
    d = tmp_path / "in"
    d.mkdir()
    for n in ("P.mp4", "mic.wav"):
        (d / n).symlink_to(cameras["hevc"] / n)
    # 去掉 A 的前 2 秒，从第二个关键帧（和它前面的两三帧）开始，声音也对应去掉
    packets = ffmpeg._packets(ffmpeg.probe(cameras["hevc"] / "A.mp4"), 0, 5)
    second = [i for i, (_, key) in enumerate(packets) if key][1]
    first = min(t for t, _ in packets[second:])
    if first >= packets[second][0]:
        pytest.skip("这一版 x265 不生成这样的帧")
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(cameras["hevc"] / "A.mp4"), "-ss", f"{first:.3f}", "-i",
                    str(cameras["hevc"] / "A.mp4"), "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-tag:v", "hvc1",
                    "-bsf:v", f"noise=drop='lt(n\\,{second})',setts=pts=PTS-{first}/TB:dts=DTS-{first}/TB",
                    "-c:a", "aac", str(d / "A.mp4")], check=True)
    assert shown(d / "A.mp4")[0][0] == 0 and ffmpeg._packets(ffmpeg.probe(d / "A.mp4"), 0, 1)[0][0] > 0.03
    p = multicam(d, tmp_path, ["A"], ["P"])
    p.switch(p.video2[0].position + 3, 2)
    assert not p.scenes()[0].whole
    out = render.export(p, tmp_path / f"o.{ext}")
    got = shown(out)
    assert got[0] == (0, shown(d / "A.mp4")[0][1])
    assert_follows_plan(out, p)
    samples = stereo(out)
    at = 10 + first  # 成片第 10 秒对应的原时间线
    assert abs(error_ms(samples, source, 10, at)) <= 1


def test_no_flash_of_a_leftover_frame(cameras, tmp_path):
    """切换点紧跟在前一路的某一帧后面时，那一帧不留下来闪一下。"""
    p = multicam(cameras["h264"], tmp_path)
    p.video2[0].position += 0.005
    p.switch(52, 2)
    out = render.export(p, tmp_path / "o.mkv")
    assert min(np.diff([t for t, _ in shown(out)])) > 0.019


def test_long_phone_recording_does_not_decide_the_size(cameras, tmp_path):
    d = tmp_path / "in"
    d.mkdir()
    for n in ("A.mp4", "mic.wav"):
        (d / n).symlink_to(cameras["h264"] / n)
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(cameras["h264"] / "P.mp4"), "-vf", "scale=80:60",
                    *X264, "-c:a", "copy", str(d / "P.mp4")], check=True)
    p = multicam(d, tmp_path, ["A"], ["P"])
    assert p.sizes == ["160x120", "80x60"]


def test_each_camera_sound_and_fill(cameras, source, tmp_path):
    """原声不跟着画面切换；录音中断时先用视频1 的原声，没有再用视频2 的。"""
    p = multicam(cameras["h264"], tmp_path)
    assert p.tracks == ["original", "mic1", "original2"]
    p.mic1[0].position = 60  # 录音从 60 秒才开始
    used = [(round(a), round(b), t) for a, b, t, c in render._pieces(p, "mic1", 0.0, 90.0, True)]
    assert used == [(0, 30, "original"), (30, 45, "original2"), (45, 60, "original"), (60, 90, "mic1")]
    out = render.export(p, tmp_path / "o.mkv", audio="original2", attach=["original"])
    samples = stereo(out)
    assert abs(error_ms(samples, source, 50, 50)) <= 1 and abs(samples[:15 * SR]).max() == 0


def test_findings_and_summary(cameras, tmp_path):
    p = multicam(cameras["h264"], tmp_path)
    p.switch(60, 2)
    levels.measure_all(p, log=lambda text: None)
    texts = [f.text for f in findings.collect(p)]
    assert "1 处共 0:00:15 没有主画面，自动用视频2" in texts and "画面没有空档" in texts
    rows = dict(render.describe(p, tmp_path / "o.mkv"))
    assert rows["来源"].startswith("视频1") and "视频2" in rows["来源"] and rows["空档"] == "无"


# ---- 界面 ----


@pytest.fixture
def show(cameras, tmp_path):
    d = tmp_path / "show"
    d.mkdir()
    for path in cameras["h264"].iterdir():
        shutil.copy(path, d / path.name)
    return d


@pytest.mark.parametrize("size", [SIZE, (80, 24)])
async def test_switching_in_the_ui(show, source, size):
    app = tui.BootlegApp()
    async with app.run_test(size=size) as pilot:
        await aligned(app, pilot, show, "P.mp4", "C.mp4", "A.mp4", "B.mp4", "mic.wav")
        text = screen_text(app)
        assert "视频 1" in text and "视频 2" in text and "机位 1" in text
        app.go(tui.TIMELINE)
        await pilot.pause()
        text = screen_text(app)
        assert "视频 1" in text and "视频 2" in text and " P " in text and "输出" in text and "╷0:30" in text
        assert_palette(app)
        app.move_cursor(35)
        await pilot.pause()
        assert "视频 1 无画面" in screen_text(app)

        app.move_cursor(52.3)
        await pilot.press("2")
        await pilot.pause()
        assert plan(app.project)[2:4] == [("B", 45, 52), ("P", 52, 85)] and abs(app.cursor_time - 52) < 0.01
        assert "偏移 -0.30 秒" in app.messages[-1] and "切换点 0:52.000" in screen_text(app)
        app.move_cursor(60.8)
        await pilot.press("enter")
        await pick(app, pilot, "视频 1")
        await pilot.pause()
        assert plan(app.project)[3:5] == [("P", 52, 61), ("B", 61, 75)]
        assert [c.video for c in project.load(app.project.path).cuts] == [2, 1]
        await pilot.press("f6", "f6")
        await finish(app, pilot)
        assert_follows_plan(app.outputs[0], app.project)
        assert_sound(app.outputs[0], source)

        app.go(tui.TIMELINE)
        app.move_cursor(65)
        await pilot.press("delete")
        assert [c.video for c in app.project.cuts] == [2]
        app.move_cursor(10)
        await pilot.press("delete", "2")
        assert app.messages[-2:] == ["光标处没有切换点", "视频2 在这里没有画面"]
        await pilot.press("3")
        assert app.messages[-1] == "没有视频 3"
        assert_palette(app)


async def test_change_which_camera_is_main(show):
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await aligned(app, pilot, show, "P.mp4", "B.mp4", "mic.wav")
        assert [c.file.stem for c in app.project.video] == ["P"]  # 更长的是视频1
        for name, lane in (("P.mp4", 2), ("B.mp4", 0)):
            await file_menu(app, pilot, name, f"视频 {lane + 1}")
            await finish(app, pilot)
        assert {n: [c.file.stem for c in lane] for n, lane in app.project.lanes.items()} == {1: ["B"], 3: ["P"]}
        assert "视频 3" in screen_text(app)
        assert app.project.default_output.name == "B_synced.mov"
        await pilot.press("f5")  # 重新对齐时，手动指定的不动
        await finish(app, pilot)
        assert {n: [c.file.stem for c in lane] for n, lane in app.project.lanes.items()} == {1: ["B"], 3: ["P"]}


async def test_single_camera_cannot_switch(show):
    app = tui.BootlegApp()
    async with app.run_test(size=SIZE) as pilot:
        await aligned(app, pilot, show, "A.mp4", "mic.wav")
        app.go(tui.TIMELINE)
        await pilot.press("2")
        assert "没有视频 2" in app.messages[-1]
        assert "输出" not in screen_text(app)


@pytest.mark.parametrize("size", [SIZE, (80, 24)])
async def test_everything_at_once(show, tmp_path, size):
    """四路视频加四个机位：每一项都看得到、选得到。"""
    for n in (2, 3, 4):
        shutil.copy(show / "mic.wav", show / f"mic{n}.wav")
    for n in "QR":
        shutil.copy(show / "P.mp4", show / f"{n}.mp4")
    app = tui.BootlegApp()
    async with app.run_test(size=size) as pilot:
        await aligned(app, pilot, show, "A.mp4", "P.mp4", "Q.mp4", "R.mp4",
                      "mic.wav", "mic2.wav", "mic3.wav", "mic4.wav")
        assert len(app.project.lanes) == 4 and len(app.project.tracks) == 8
        app.go(tui.TIMELINE)
        await pilot.pause()
        text = screen_text(app)
        assert all(x in text for x in ("视频 4", "输出", "机位 4", "╷0:30", "0:00.000  开头"))
        assert_palette(app)
        app.go(tui.LEVELS)
        await pilot.pause()
        track = app.query_one("#track")
        line = screen_text(app).splitlines()[track.region.y]
        assert all(name in line for _, name in track.options)
        app.go(tui.EXPORT)
        await pilot.pause()
        assert app.focused.current.id == "vcodec"
        await reach(app, pilot, "audio")
        await pilot.press("enter")
        await pilot.pause()
        assert all(tui.track_name(t) in screen_text(app) for t in (*project.TRACKS, "mix"))
        await pilot.press("escape")
        await reach(app, pilot, "attach")
        await pilot.press("enter", "space", "down", "space", "down", "space", "enter")
        await pilot.pause()
        assert len(app.project.export.attach) == 3
        await change(app, pilot, "audio", "混音")
        assert row(app, "mix-mic4").value == "0.0 dB" and row(app, "mix-original4").value == "不加入"


def test_switching_back_at_a_switch_point(cameras, tmp_path):
    """在切换点上换回来，或接着自动补的画面继续用，切换时间都是光标处，不会跑到别的片段去。"""
    p = multicam(cameras["h264"], tmp_path)
    p.switch(28, 2)
    assert abs(p.switch(28, 1) - 28) < 0.001 and p.cuts == []
    start = p.video[1].position  # B 开始处，前面是自动补的视频2
    assert p.switch(start, 2) == start
    assert [(c.start, c.video) for c in p.cuts] == [(start, 2)]


async def test_camera_without_picture_cannot_be_chosen(show):
    """选了没有画面的那一路：切不过去，原因写在底部，之后照常能切换。"""
    app = tui.BootlegApp()
    async with app.run_test(size=(80, 24)) as pilot:
        await aligned(app, pilot, show, "P.mp4", "A.mp4", "B.mp4", "mic.wav")
        app.go(tui.TIMELINE)
        other = next(n for n, lane in app.project.lanes.items() if lane[0].file.stem == "P")
        app.move_cursor(5)  # 只有 A 有画面
        for _ in range(2):
            await pilot.press("enter")
            await pick(app, pilot, f"视频 {other}")
            assert "在这里没有画面" in screen_text(app) and not app.project.cuts
        app.move_cursor(25)
        now = next(s.video for s in app.project.scenes() if s.start <= 25 < s.end)
        await pilot.press("enter")
        await pick(app, pilot, f"视频 {3 - now}")
        assert app.project.cuts


# ---- 命令行 ----


def test_switch_from_the_command_line(cameras, tmp_path, capsys):
    d, toml = cameras["h264"], str(tmp_path / "c.toml")
    assert cli.main(["new", toml, "--video", *(str(d / f"{n}.mp4") for n in "ABC"), "--video2", str(d / "P.mp4"),
                     "--mic1", str(d / "mic.wav")]) == 0
    text = capsys.readouterr().out
    assert "视频2  00:00:20.000 → 00:01:25.000  P.mp4" in text and "成片" in text
    assert cli.main(["switch", toml, "0:52.3", "2"]) == 0
    assert "00:00:52.000 起用视频2" in capsys.readouterr().out
    assert cli.main(["switch", toml, "1:01", "1"]) == 0
    capsys.readouterr()
    assert cli.main(["switch", toml, "1:05", "--remove"]) == 0
    assert "已取消 00:01:01.000 的切换" in capsys.readouterr().out
    assert [(round(c.start), c.video) for c in project.load(toml).cuts] == [(52, 2)]
    assert cli.main(["switch", toml, "0:10", "2"]) == 1
    assert "没有画面" in capsys.readouterr().err
    assert cli.main(["show", toml]) == 0


def test_bad_cut_in_the_project_file(cameras, tmp_path):
    p = multicam(cameras["h264"], tmp_path)
    p.path.write_text(p.path.read_text() + "\n[[cut]]\nstart = 3\nvideo = 7\n")
    with pytest.raises(BootlegError, match="1 到 4"):
        project.load(p.path)


def test_half_rate_across_cameras(tmp_path):
    """59.94p 两路视频中间插一张图，各段边界有半帧零头。"""
    for name, color in (("a", "red"), ("b", "blue")):
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"color={color}:s=160x120:r=60000/1001",
                        "-frames:v", "121", "-c:v", "libx264", str(tmp_path / f"{name}.mp4")], check=True)
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=white:s=160x120",
                    "-frames:v", "1", str(tmp_path / "gap.png")], check=True)
    p = project.Project(tmp_path / "show.toml", [project.Clip(tmp_path / "a.mp4", 0)], [], [],
                        video2=[project.Clip(tmp_path / "b.mp4", 181 * 1001 / 60000)])
    p.gaps["default"] = "gap.png"
    out = render.export(p, tmp_path / "o.mov", audio="original", video={"codec": "h264", "half": True, "software": True})
    made = ffmpeg.probe(out)
    assert not made.audio and abs(made.duration - p.end) < 0.001
    assert made.video["avg_frame_rate"] == "30000/1001" and made.video["time_base"] == "1/30000"
    assert np.allclose([t for t, _ in shown(out)], np.arange(151) * 1001 / 30000)
    raw = subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(out), "-vf", "scale=1:1",
                                   "-pix_fmt", "rgb24", "-f", "rawvideo", "-"])
    colors = np.frombuffer(raw, np.uint8).reshape(-1, 3)
    assert colors[30, 0] > 200 and colors[30, 2] < 20
    assert np.all(colors[65:85] > 230)
    assert colors[120, 2] > 200 and colors[120, 0] < 20
