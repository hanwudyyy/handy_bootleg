"""标记选段、移动边界，逐段或合并导出。"""

import pytest

from bootleg import cli, ffmpeg, pipeline, project, render
from bootleg.ffmpeg import BootlegError
from bootleg.project import Pick
from test_audio_only import folder, mics  # noqa: F401
from test_multicam import assert_follows_plan, cameras, multicam, plan, shown, source  # noqa: F401


def test_mark(cameras, tmp_path):
    p = multicam(cameras["h264"], tmp_path)
    p.mark_in(5.8)
    assert not p.picks and p.range == pytest.approx((6, 95), abs=0.002)
    p.mark_out(12)
    assert not p.picks and p.range == (6, 12)
    p.mark_in(20)
    assert p.picks == [Pick(6, 12), Pick(20, p.end)]
    assert p.split and p.export.start == p.export.end == ""
    p.mark_in(8)
    p.mark_out(26)
    assert p.picks == [Pick(8, 12), Pick(20, 26)]
    p.mark_out(13)
    assert p.picks == [Pick(8, 13), Pick(20, 26)]
    p.mark_in(15.8)
    assert p.picks == [Pick(8, 13), Pick(16, 20), Pick(20, 26)]
    p.unmark(1)
    p.unmark(0)
    assert not p.picks and not p.split and p.range == (20, 26)


def test_edges(cameras, tmp_path):
    p = multicam(cameras["h264"], tmp_path)
    p.picks = [Pick(6, 19.9), Pick(20, 38)]
    assert [(round(t, 2), k, i) for t, k, i in p.edges()] == [
        (6, "in", 0), (19.9, "out", 0), (20, "in", 1), (30, "part", 1), (38, "out", 1)]
    assert p.move_edge("in", 0, 1) == 8
    assert p.move_edge("out", 0, 0.5) == 20
    for kind, index, step in (("in", 1, -1), ("out", 0, 1)):
        with pytest.raises(BootlegError):
            p.move_edge(kind, index, step)
    assert p.picks == [Pick(8, 20), Pick(20, 38)]
    assert p.move_edge("part", 1, -1) == pytest.approx(28, abs=0.002)
    assert plan(p)[:2] == [("A", 0, 28), ("P", 28, 45)]


@pytest.fixture
def songs(mics):
    mics.export.format = "wav"
    mics.picks = [Pick(6, 8.5, "a/b:c"), Pick(12, 16)]
    mics.save()
    return mics


def test_save(songs):
    songs.export.merge = True
    songs.save()
    p = project.load(songs.path)
    assert p.picks == songs.picks and p.export.merge and not p.split
    assert p.range == (6, 16)
    assert [path.name for _, path in p.pick_files(p.default_output)] == ["01 a-b-c.wav", "02.wav"]


@pytest.mark.parametrize("start, end", [(8, 10), (12, 12), (14, 13)])
def test_invalid(songs, start, end):
    songs.picks[1] = Pick(start, end)
    songs.save()
    with pytest.raises(BootlegError, match="pick"):
        project.load(songs.path)


@pytest.mark.parametrize("codec", ["h264", "hevc"])
def test_video(cameras, tmp_path, codec):
    p = multicam(cameras[codec], tmp_path)
    p.switch(24, 2)
    p.mark_in(12)
    p.mark_out(32.35)
    p.mark_in(40)
    p.mark_out(48)
    output = tmp_path / "o.mkv"
    options = p.export_options()
    sizes = [pipeline.needs(p, path, **dict(options, start=s.start, end=s.end)) for s, path in p.pick_files(output)]
    assert pipeline.picks_needs(p, output, **options) == (sum(a for a, _ in sizes), max(b for _, b in sizes))
    assert pipeline.export_picks(p, output, dry_run=True, **options) == tmp_path / "o"
    assert not (tmp_path / "o").exists()
    assert pipeline.export_picks(p, output, **options) == tmp_path / "o"
    for (s, path), (name, at) in zip(p.pick_files(output), [("A", 12), ("P", 20)]):
        assert shown(path)[0][1] == dict(shown(cameras[codec] / f"{name}.mp4"))[at]
        assert_follows_plan(path, p, s.start, s.end)
    p.export.merge = True
    pipeline.export(p, output, **p.export_options())
    assert_follows_plan(output, p, *p.range)


def test_cut(cameras, tmp_path):
    p = project.create(tmp_path / "one.toml", [cameras["h264"] / "A.mp4"])
    p.picks = [Pick(2, 6), Pick(12, 18)]
    logs = []
    pipeline.export_picks(p, p.default_output, log=logs.append, **p.export_options())
    for s, path in p.pick_files(p.default_output):
        assert shown(path)[0][1] == dict(shown(p.video[0].file))[s.start]
    assert sum("起点" in line for line in logs) == 2


def test_audio(songs):
    output = songs.default_output
    logs, steps = [], []

    def run(cmd, output, duration, step=""):
        steps.append(step)
        ffmpeg.run(cmd, output, duration, step)

    rows = pipeline.picks_summary(songs, output, **songs.export_options())
    assert [name for name, _ in rows] == ["01 a-b-c.wav", "02.wav"]
    assert rows[0][1] == "0:06.000 → 0:08.500  (0:02.500)"
    pipeline.export_picks(songs, output, run=run, log=logs.append, **songs.export_options())
    assert steps == ["1/2 合成", "2/2 合成"]
    for i, (s, path) in enumerate(songs.pick_files(output), 1):
        assert f"选段 {i:02}/02 {path.name}" in logs
        assert path.suffix == ".wav"
        assert ffmpeg.probe(path).duration == pytest.approx(s.end - s.start, abs=0.001)


def test_preflight(songs, monkeypatch):
    output = songs.default_output
    (_, first), (_, second) = songs.pick_files(output)
    options = songs.export_options()
    bad = dict(options, audio="mix", mix={"mic1": 0})
    with pytest.raises(BootlegError, match="混音"):
        pipeline.picks_summary(songs, output, **bad)
    with pytest.raises(BootlegError, match="混音"):
        pipeline.export_picks(songs, output, force=True, **bad)
    size, extra = pipeline.picks_needs(songs, output, **options)
    monkeypatch.setattr(render, "free_space", lambda path: size + extra - 1)
    with pytest.raises(BootlegError, match="空间不够"):
        pipeline.export_picks(songs, output, **options)
    assert not first.parent.exists()
    first.parent.mkdir()
    second.write_bytes(b"old")
    assert not pipeline.shortage(songs, output, split=True, **options)
    with pytest.raises(BootlegError, match="已存在"):
        pipeline.export_picks(songs, output, **options)
    assert not first.exists() and second.read_bytes() == b"old"


@pytest.mark.parametrize("cancel", [1, 2])
def test_cancel(songs, cancel):
    def run(cmd, output, duration, step=""):
        if step.startswith(f"{cancel}/"):
            raise ffmpeg.Cancelled()
        ffmpeg.run(cmd, output, duration, step)

    output = songs.default_output
    with pytest.raises(ffmpeg.Cancelled):
        pipeline.export_picks(songs, output, run=run, **songs.export_options())
    (_, first), (_, second) = songs.pick_files(output)
    assert first.parent.exists() == first.exists() == (cancel == 2)
    assert not second.exists()


def test_cli(songs, tmp_path, capsys, monkeypatch):
    output = tmp_path / "songs.wav"
    args = ["export", str(songs.path), "-o", str(output)]
    assert cli.main(["info", str(songs.path)]) == 0
    assert "01  00:00:06.000 → 00:00:08.500  a/b:c" in capsys.readouterr().out
    assert cli.main([*args, "--dry-run"]) == 0
    assert "02.wav" in capsys.readouterr().out and not (tmp_path / "songs").exists()
    assert cli.main(args) == 0
    assert all(path.is_file() for _, path in songs.pick_files(output)) and not output.exists()
    monkeypatch.setattr(render, "free_space", lambda path: 0)
    assert cli.main([*args, "-y", "--force"]) == 0
    for flags, duration in [(["--merge"], 10), (["--start", "0"], 16), (["--end", "9"], 3)]:
        assert cli.main([*args, "-y", "--force", *flags]) == 0
        assert ffmpeg.probe(output).duration == pytest.approx(duration, abs=0.001)
