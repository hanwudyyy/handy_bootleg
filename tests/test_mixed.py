"""各段视频规格不同：只转换不同的那几段，其余逐帧原样。A 0–30 秒，空档，B 45–75 秒，C 紧接 75–95 秒。"""

import subprocess

import numpy as np
import pytest

from bootleg import ffmpeg, findings, levels, project, render, tui
from test_project import HEVC, SEGMENTS, X264, assert_synced, folder, source  # noqa: F401
from test_tui import SIZE, aligned, assert_no_color, files, screen_text  # noqa: F401

SMALL = [*X264, "-vf", "scale=80:60,fps=15"]
PRORES = ["-c:v", "prores_ks"]
BT709 = "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p,setparams=colorspace=bt709:color_primaries=bt709:color_trc=bt709"
HLG = ("scale=out_transfer=arib-std-b67:out_primaries=bt2020:out_color_matrix=bt2020:out_range=tv,"
       "format=yuv420p10le")


def make(folder, d, formats, ext):
    """formats：{名字: 编码参数}，返回 (工程, {名字: 路径})。"""
    paths = {}
    for name, codec in formats.items():
        paths[name] = d / f"{name}.{ext}"
        before = []
        if "ROTATE" in codec:
            codec, before = codec[1:], ["-display_rotation:v:0", "90"]
        subprocess.run(["ffmpeg", "-v", "error", *before, "-i", str(folder / f"{name}.mp4"), *codec,
                        "-c:a", "pcm_s16le" if ext == "mov" else "aac", str(paths[name])], check=True)
    return project.create(d / "p.toml", list(paths.values()), [folder / "2.wav"]), paths


def frames(path, *cut):
    result = subprocess.run(["ffmpeg", "-v", "error", *cut, "-i", str(path), "-map", "0:V:0",
                             "-f", "framemd5", "-"], check=True, capture_output=True, text=True)
    assert not result.stderr
    return [x.split(",")[5].strip() for x in result.stdout.splitlines() if x[0] != "#"]


def picture(path, time, filters=""):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{time:.3f}", "-i", str(path), "-frames:v", "1",
                          "-vf", f"{filters}scale=40:30,format=rgb24", "-f", "rawvideo", "-"],
                         check=True, capture_output=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(30, 40, 3).astype(int)


def assert_same_picture(out, path, begin, filters="", tolerance=6):
    """转换过的画面与原片同一时刻的内容一致（testsrc 每一帧都不同）。"""
    for t in (0.5, 10.5, 19.5):
        assert abs(picture(out, begin + t) - picture(path, t, filters)).mean() < tolerance, t


@pytest.mark.parametrize("codec, odd, at, ext, out_ext", [
    (X264, SMALL, "A", "mp4", "mp4"), (X264, SMALL, "B", "mp4", "mkv"), (X264, SMALL, "B", "mov", "mov"),
    (X264, HEVC, "A", "mp4", "mkv"), (X264, SMALL, "A", "ts", "mp4"),
    ([*HEVC, "-tag:v", "hvc1"], SMALL, "A", "mp4", "mp4"),
    ([*HEVC, "-tag:v", "hvc1"], SMALL, "B", "mov", "mov"),
    ([*HEVC, "-tag:v", "hvc1"], SMALL, "A", "mp4", "mkv"), (HEVC, SMALL, "B", "mkv", "mkv"),
    (PRORES, SMALL, "A", "mov", "mov"),
])
def test_only_the_odd_one_is_converted(folder, source, tmp_path, codec, odd, at, ext, out_ext):
    p, paths = make(folder, tmp_path, {n: odd if n == at else codec for n in "ABC"}, ext)
    assert [c.file.name for c in p.converted] == [f"{at}.{ext}"]
    out = render.export(p, tmp_path / f"o.{out_ext}")
    got = frames(out)
    a, b, c = (frames(paths[n]) for n in "ABC")
    assert got[-len(c):] == c
    if at == "A":
        assert got[-len(c) - len(b):-len(c)] == b
    else:
        assert got[:len(a)] == a
    assert_same_picture(out, folder / f"{at}.mp4", SEGMENTS[at][0])
    assert_synced(out, source)


@pytest.mark.parametrize("start", [9.3, 13.3])
@pytest.mark.parametrize("ext", ["mp4", "ts"])
def test_start_inside_converted_clip_is_exact(folder, source, tmp_path, ext, start):
    p, paths = make(folder, tmp_path, {"A": SMALL, "B": X264, "C": X264}, ext)
    out = render.export(p, tmp_path / "o.mp4", start=start, end=50)
    assert abs(ffmpeg.probe(out).duration - (50 - start)) < 0.1  # 不用退到关键帧
    for t in (0.1, 1, 8):
        assert abs(picture(out, t) - picture(folder / "A.mp4", start + t)).mean() < 6
    want = frames(paths["B"])[:100]
    got = frames(out)
    assert any(got[i:i + 100] == want for i in range(len(got) - 99))


@pytest.mark.parametrize("ext", ["mp4", "mov", "mkv"])
@pytest.mark.parametrize("change", ["parameters", "time base"])
def test_same_picture_format_is_never_reencoded(folder, source, tmp_path, ext, change):
    """只有 H.265 解码参数或时间基不同时，每一帧都原样保留。"""
    if change == "parameters":
        other = [*HEVC[:3], "log-level=none:ref=1:ctu=32:bframes=0", *HEVC[4:]]
        formats = {n: [*c, "-tag:v", "hvc1"] for n, c in (("A", other), ("B", HEVC), ("C", HEVC))}
    else:
        formats = {"A": X264, "B": [*X264, "-video_track_timescale", "90000"], "C": X264}
    p, paths = make(folder, tmp_path, formats, "mp4")
    assert not p.converted
    out = render.export(p, tmp_path / f"o.{ext}")
    got, (a, b, c) = frames(out), (frames(paths[n]) for n in "ABC")
    assert got[:len(a)] == a and got[-len(b) - len(c):] == b + c
    assert_synced(out, source)


@pytest.mark.parametrize("portrait", ["A", "BC"])
def test_portrait_clips(folder, source, tmp_path, portrait):
    """竖拍的文件尺寸相同，只有旋转标记不同；成片每一段都要正着放。"""
    p, paths = make(folder, tmp_path, {
        n: ["ROTATE", "-c:v", "copy"] if n in portrait else ["-c:v", "copy"]
        for n in "ABC"}, "mp4")
    assert [c.file.name for c in p.converted] == ["A.mp4"]
    out = render.export(p, tmp_path / "o.mp4")
    turned = project.rotation(ffmpeg.probe(out).video)
    assert turned == (90 if portrait == "BC" else 0)
    shape = "scale=120:160,setsar=1," if turned else "scale=160:120,setsar=1,"
    fit = shape.replace(",setsar", ":force_original_aspect_ratio=decrease,pad="
                        + ("120:160" if turned else "160:120") + ":-1:-1,setsar")
    assert_same_picture(out, paths["A"], 0, fit)
    assert_same_picture(out, paths["B"], 45)
    assert_synced(out, source)


def test_hdr_phone_clip_keeps_its_look(folder, tmp_path):
    p, paths = make(folder, tmp_path, {
        "A": [*HEVC[:-2], "-vf", BT709 + "," + HLG, "-pix_fmt", "yuv420p10le"],
        "B": [*X264, "-vf", BT709], "C": [*X264, "-vf", BT709]}, "mp4")
    assert ffmpeg.probe(paths["A"]).video["color_transfer"] == "arib-std-b67"
    out = render.export(p, tmp_path / "o.mp4", end=25)
    assert ffmpeg.probe(out).video["color_transfer"] == "bt709"
    assert_same_picture(out, folder / "A.mp4", 0, tolerance=15)  # 不转换色彩会差 49


def test_unsupported_codecs_are_reported(folder, tmp_path):
    with pytest.raises(ffmpeg.BootlegError, match="规格不同"):
        p, _ = make(folder, tmp_path, {"A": ["-c:v", "mpeg4"], "B": ["-c:v", "mpeg4", "-vf", "scale=80:60"]}, "mp4")
        p.check()


async def test_mixed_clips_reach_the_timeline(files):
    small = files / "A2.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(files / "A.mp4"), *SMALL, "-c:a", "copy", str(small)],
                   check=True)
    app = tui.BootlegApp()
    async with app.run_test(size=(130, 32)) as pilot:
        await aligned(app, pilot, files, "A2.mp4", "B.mp4", "C.mp4", "2.wav")
        assert app.ready and "80x60 → 160x120" in screen_text(app)
        app.go(tui.TIMELINE)
        await pilot.pause()
        assert "├A2.mp4" in screen_text(app)
        app.go(tui.EXPORT)
        await pilot.pause()
        assert "1 段规格不同需转换（0:00:30）" in str(app.query_one("#summary").render())
        assert_no_color(app)
