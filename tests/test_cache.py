"""存下的比对和测量结果：只做没做过的部分，结果与从头做一样。"""

import os
import shutil
import time

import pytest

from bootleg import align, ffmpeg, levels, project
from test_project import folder, source  # noqa: F401


@pytest.fixture
def compared(monkeypatch):
    """真正比对过几对。"""
    seen, original = [], align.align_all

    def align_all(samples, pairs, on_progress=lambda fraction: None):
        seen.append(len(pairs))
        return original(samples, pairs, on_progress)
    monkeypatch.setattr(align, "align_all", align_all)
    return seen


def places(p):
    return {c.file.name: (c.position, c.drift, c.match, c.inverted, c.mixed_phase) for c in p.files}


def test_only_new_files_are_compared(folder, tmp_path, compared):
    a, b, one, two = (folder / n for n in ("A.mp4", "B.mp4", "1a.wav", "2.wav"))
    p = project.create(tmp_path / "p.toml", files=[a, b, two])
    assert sum(compared) == 2
    compared.clear()
    p.add(one)
    said = []
    project.realign(p, said.append)
    assert sum(compared) == 2 and any("2 对文件沿用" in x for x in said)

    other = tmp_path / "other"
    other.mkdir()
    fresh = project.create(other / "p.toml", files=[a, b, two, one])
    assert places(p) == places(fresh)

    compared.clear()
    decoded = []
    original, ffmpeg.decode_mono = ffmpeg.decode_mono, lambda *a: decoded.append(a)
    try:
        project.realign(p)  # 什么都没变，不解码也不比对
    finally:
        ffmpeg.decode_mono = original
    assert not decoded and not sum(compared) and places(p) == places(fresh)


def test_changed_file_is_compared_again(folder, tmp_path, compared):
    copy = shutil.copy(folder / "2.wav", tmp_path / "2.wav")
    p = project.create(tmp_path / "p.toml", files=[folder / "A.mp4", folder / "B.mp4", copy])
    compared.clear()
    os.utime(copy, (1, 1))
    project.realign(p)
    assert sum(compared) == 2


def test_unmatched_result_is_remembered(folder, tmp_path, compared):
    p = project.create(tmp_path / "p.toml", files=[folder / "A.mp4", folder / "1b.wav"])  # 完全不重叠
    before = places(p)
    compared.clear()
    project.realign(p)
    assert not sum(compared) and places(p) == before


def test_levels_are_ready_after_aligning(folder, tmp_path, monkeypatch):
    p = project.create(tmp_path / "p.toml", files=[folder / "A.mp4", folder / "2.wav"])
    monkeypatch.setattr(levels, "_measure", None)  # 再测就会出错
    levels.measure_all(p)
    assert levels.summary(p, "mic1")


def test_measuring_stops_with_the_alignment(folder, tmp_path, monkeypatch):
    p = project.Project(tmp_path / "p.toml", [project.Clip(folder / "A.mp4")], [project.Clip(folder / "2.wav")], [])

    def endless(media, declip, on_progress):
        while True:
            time.sleep(0.01)
            on_progress(0.5)
    monkeypatch.setattr(levels, "_measure", endless)
    begin = time.time()
    with pytest.raises(ffmpeg.Cancelled):
        with levels.measuring(p):
            raise ffmpeg.Cancelled("已取消")
    assert time.time() - begin < 1 and not list(tmp_path.glob(".bootleg-cache/*"))


def test_failed_measuring_does_not_stop_aligning(folder, tmp_path, monkeypatch):
    def broken(*args):
        raise ffmpeg.BootlegError("无法测量")
    monkeypatch.setattr(levels, "_measure", broken)
    said = []
    p = project.create(tmp_path / "p.toml", files=[folder / "A.mp4", folder / "2.wav"], log=said.append)
    assert all(c.position is not None for c in p.files) and "注意    无法测量" in said
