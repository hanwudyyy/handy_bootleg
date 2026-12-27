"""裁切成片的开头结尾，微调中间换画面的时刻。"""

import pytest

from bootleg import project, render
from bootleg.ffmpeg import BootlegError
from test_audio_only import folder, mics  # noqa: F401
from test_multicam import assert_follows_plan, cameras, multicam, plan, shown, source  # noqa: F401


def test_nudge_switch(cameras, tmp_path):
    """原样复制时一次走一个关键帧，后面切回视频1 的时刻不变。"""
    p = multicam(cameras["h264"], tmp_path)
    at = p.switch(50.3, 2)
    p.switch(59, 1)
    assert abs(at - 50) < 0.002
    before = plan(p)
    assert before == [("A", 0, 30), ("P", 30, 45), ("B", 45, 50), ("P", 50, 59), ("B", 59, 75), ("C", 75, 95)]
    at = p.nudge(at, 1)
    assert abs(at - 52) < 0.002
    assert plan(p) == [("A", 0, 30), ("P", 30, 45), ("B", 45, 52), ("P", 52, 59), ("B", 59, 75), ("C", 75, 95)]
    assert abs(p.nudge(at, -1) - 50) < 0.002
    assert plan(p) == before


def test_nudge_encoded_video(cameras, tmp_path):
    """重新编码时可以在两个关键帧之间切换，改回原样复制才挪到关键帧。"""
    p = multicam(cameras["h264"], tmp_path)
    p.export.video = {"codec": "h264", "software": True}
    at = p.switch(50.3, 2)
    assert abs(at - 50.3) < 0.002
    assert abs(p.nudge(at, 0.1) - 50.4) < 0.002
    assert plan(p)[2:4] == [("B", 45, 50.4), ("P", 50.4, 85)]
    p.export.video = {}
    assert plan(p)[2][2] == plan(p)[3][1] == 50


@pytest.mark.parametrize("at, step, want", [(30, -1, 28), (45, 1, 47)])
def test_nudge_automatic_switch(cameras, tmp_path, at, step, want):
    """A 只能提前切走，B 只能推迟接入；再往后仍用原来的画面。"""
    p = multicam(cameras["h264"], tmp_path)
    assert p.cuts == []
    assert plan(p) == [("A", 0, 30), ("P", 30, 45), ("B", 45, 75), ("C", 75, 95)]
    with pytest.raises(BootlegError):
        p.nudge(at, -step)
    assert p.cuts == []
    assert abs(p.nudge(at, step) - want) < 0.002
    a, b = (28, 45) if at == 30 else (30, 47)
    assert plan(p) == [("A", 0, a), ("P", a, b), ("B", b, 75), ("C", 75, 95)]


def test_single_camera_boundaries(cameras, tmp_path):
    """只有一路视频，空档的两头和 B、C 接缝都不能挪。"""
    p = multicam(cameras["h264"], tmp_path, ["A", "B", "C"])
    before = p.text()
    assert [round(a, 2) for a, *_ in p.parts()] == [0, 30, 45, 75]
    for at in (30, 45, 75):
        for step in (-1, 1):
            with pytest.raises(BootlegError):
                p.nudge(at, step)
            assert p.text() == before


def test_trim_and_restore(cameras, tmp_path):
    """开头取最近的关键帧，结尾可以停在任意时刻；恢复全长后不再保存起止时间。"""
    p = multicam(cameras["h264"], tmp_path)
    assert abs(p.trim_start(11.6) - 12) < 0.002
    assert abs(p.trim_end(57.35) - 57.35) < 0.002
    assert p.range == pytest.approx((12, 57.35), abs=0.002)
    assert [(s.clip.file.stem, round(a, 2), round(b, 2)) for a, b, s, _ in p.parts()] == [
        ("A", 12, 30), ("P", 30, 45), ("B", 45, 57.35)]
    p.save()
    assert project.load(p.path).range == p.range
    for end in (12, 11):
        with pytest.raises(BootlegError):
            p.trim_end(end)
    with pytest.raises(BootlegError):
        p.trim_start(59)
    assert p.range == pytest.approx((12, 57.35), abs=0.002)
    p.trim_start(0)
    p.trim_end(p.end)
    assert p.range == pytest.approx((0, 95), abs=0.002)
    assert p.export.start == p.export.end == ""


def test_nudge_first_and_last(cameras, tmp_path):
    """第一段挪的是裁切位置，结尾可以停在任意时刻，最远到 C 拍完。"""
    p = multicam(cameras["h264"], tmp_path)
    p.trim_start(12)
    assert abs(p.nudge(p.parts()[0][0], 1) - 14) < 0.002
    assert p.range == pytest.approx((14, 95), abs=0.002)
    assert not p.cuts and plan(p)[0] == ("A", 0, 30)
    assert abs(p.nudge_end(-0.1) - 94.9) < 0.002
    assert abs(p.parts()[-1][1] - 94.9) < 0.002
    assert abs(p.nudge_end(0.5) - 95) < 0.002
    with pytest.raises(BootlegError):
        p.nudge_end(1)
    assert p.range == pytest.approx((14, 95), abs=0.002)


@pytest.mark.parametrize("codec", ["h264", "hevc"])
def test_export_trimmed_switch(cameras, tmp_path, codec):
    """成片第一帧就是 A 第 12 秒的画面，不再往前退一个关键帧。"""
    p = multicam(cameras[codec], tmp_path)
    p.trim_start(11.6)
    p.trim_end(38.35)
    assert p.range == pytest.approx((12, 38.35), abs=0.002)
    at = p.switch(24, 2)
    assert abs(p.nudge(at, 1) - 26) < 0.002
    assert plan(p)[:2] == [("A", 0, 26), ("P", 26, 85)]
    out = render.export(p, tmp_path / "o.mkv", **p.export_options())
    assert shown(out)[0][1] == dict(shown(cameras[codec] / "A.mp4"))[12]
    assert_follows_plan(out, p, *p.range)


def test_nudge_picture(mics, tmp_path):
    """只有录音和配图时，第二张画面可以提前 0.1 秒，不能把第一张挤掉。"""
    mics.change_picture(0.2, tmp_path / "poster.png")
    at = mics.nudge(0.2, -0.1)
    assert abs(at - 0.1) < 0.002
    assert [p.start for p in mics.pictures] == pytest.approx([0, 0.1], abs=0.002)
    with pytest.raises(BootlegError):
        mics.nudge(at, -0.1)
    assert [p.start for p in mics.pictures] == pytest.approx([0, 0.1], abs=0.002)


def test_nudge_by_time(cameras, tmp_path):
    """原样复制的画面移到目标附近的关键帧，至少一个；过了头尾就停在最后一个能用的。"""
    p = multicam(cameras["h264"], tmp_path)  # 每 2 秒一个关键帧
    p.trim_start(12)
    assert [p.nudge(p.range[0], step) for step in (0.5, 5.4, -0.5, -4)] == pytest.approx([14, 20, 18, 14], abs=0.002)
    assert p.nudge(14, -60) == 0
    at = p.switch(50, 2)
    assert p.nudge(at, 4) == pytest.approx(54, abs=0.002)
