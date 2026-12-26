"""多段素材：三段视频（中间一个 15 秒空档、一个紧接）+ 两个机位，机位2 时钟快 80 ppm。

所有声音都取自同一段 source，时间线 0 秒对应 source 的第 10 秒，所以任何输出都能核对。
"""

import re
import subprocess

import numpy as np
import pytest
from scipy.io import wavfile
from scipy.signal import correlate

from bootleg import cli, ffmpeg, levels, project, render, wave
from bootleg.ffmpeg import BootlegError
from test_bootleg import SR, make_video, music, packets

ORIGIN = 10
SEGMENTS = {"A": (0, 30), "B": (45, 30), "C": (75, 20)}  # 时间线起点、时长


@pytest.fixture(scope="module")
def source():
    return music(150, 7)


@pytest.fixture(scope="module")
def folder(tmp_path_factory, source):
    d = tmp_path_factory.mktemp("project")

    def at(begin, seconds, ppm=0, seed=1):
        n = int(seconds * SR)
        pos = (np.arange(n) / SR * (1 - ppm * 1e-6) + begin) * SR
        return (np.interp(pos, np.arange(len(source)), source)
                + np.random.default_rng(seed).normal(0, 0.005, n))

    def stereo(x, right=1.0):
        return np.stack([x, x * right], 1)

    for name, (begin, seconds) in SEGMENTS.items():
        make_video(d / f"{name}.mp4", np.tanh(4 * at(ORIGIN + begin, seconds, seed=ord(name))) * 0.8)
    int16 = lambda x: (np.clip(x, -1, 1) * 32767).astype(np.int16)
    wavfile.write(d / "1a.wav", SR, int16(stereo(at(5, 60), 0.5) * 0.4))
    wavfile.write(d / "1b.wav", SR, int16(stereo(at(70, 50), 0.5) * 3))  # 严重削顶
    wavfile.write(d / "2.wav", SR, (stereo(at(0, 130, 80)) * 2).astype(np.float32))
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=red:s=400x400",
                    "-frames:v", "1", str(d / "poster.png")], check=True)
    return d


@pytest.fixture(scope="module")
def created(folder):
    files = lambda *names: [folder / n for n in names]
    return project.create(folder / "show.toml", files("C.mp4", "A.mp4", "B.mp4"),
                          files("1b.wav", "1a.wav"), files("2.wav"))


@pytest.fixture
def show(created):
    return project.load(created.path)


def probe_lines(path, *args):
    return subprocess.run(["ffprobe", "-v", "error", *args, "-of", "csv=p=0", str(path)],
                          check=True, capture_output=True, text=True).stdout.splitlines()


def frame_times(path):
    rows = probe_lines(path, "-select_streams", "V:0", "-show_entries", "packet=pts_time")
    return sorted(float(r.strip(",")) for r in rows)


def stereo(path, track=0):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-map", f"0:a:{track}",
                          "-af", f"aresample={SR}:async=1:first_pts=0",  # 音轨晚开始时补上空白，与播放时一样
                          "-ac", "2", "-c:a", "pcm_f32le", "-f", "f32le", "-"],
                         check=True, capture_output=True).stdout
    return np.frombuffer(raw, np.float32).reshape(-1, 2)


def error_ms(samples, source, out_time, timeline):
    """输出的 out_time 处的声音，与时间线 timeline 处应有的声音相差多少毫秒。"""
    begin = round(out_time * SR)
    piece = samples[begin:begin + 2 * SR, 0].astype(float)
    origin = round((ORIGIN + timeline - 0.5) * SR)
    around = source[origin:origin + 3 * SR]
    return (correlate(around, piece, "valid").argmax() / SR - 0.5) * 1000


def assert_synced(path, source, track=0, first=0.0, tolerance=1.0):
    """用画面时间戳核对：每段视频开头、结尾前的声音都对得上。"""
    times = frame_times(path)
    samples = stereo(path, track)
    zero = times[0] - first  # 时间线 0 秒在输出里的位置
    for begin, seconds in SEGMENTS.values():
        for timeline in (begin + 0.2, begin + seconds - 2.5):
            if timeline > first and (zero + timeline + 2) * SR < len(samples):
                near = min(times, key=lambda t: abs(t - zero - begin))
                if begin >= first:
                    assert abs(near - zero - begin) < 0.0015  # MKV 时间戳精度 1 ms
                assert abs(error_ms(samples, source, zero + timeline, timeline)) <= tolerance


def test_positions_and_drift(show):
    found = {c.file.name: c for c in show.video + show.mic1 + show.mic2}
    want = {"A.mp4": 0, "B.mp4": 45, "C.mp4": 75, "1a.wav": -5, "1b.wav": 60, "2.wav": -10}
    for name, position in want.items():
        assert abs(found[name].position - position) < 0.001, name
    assert abs(found["2.wav"].drift * 1e6 + 80) < 2
    assert found["1a.wav"].drift == 0
    assert [tuple(round(x, 2) for x in g) for g in show.gap_list()] == [(30, 45)]


@pytest.mark.parametrize("ext", ["mkv", "mp4", "mov"])
def test_export_is_lossless_and_synced(show, folder, source, tmp_path, ext):
    out = render.export(show, tmp_path / f"o.{ext}", "mic1", ["original", "mic2"])
    streams = ffmpeg.probe(out).audio
    assert [s["codec_name"] for s in streams] == ["pcm_s16le", "flac" if ext == "mkv" else "alac", "pcm_f32le"]
    got = packets(out)
    parts = [packets(folder / f"{n}.mp4") for n in "ABC"]
    fill = len(got) - sum(map(len, parts))
    assert got[: len(parts[0])] == parts[0]
    assert got[len(parts[0]) + fill:] == parts[1] + parts[2]
    assert abs(fill - 15 * 25) <= 5
    for track in range(3):
        assert_synced(out, source, track)
    assert abs(ffmpeg.probe(out).duration - 95) < 0.1


def test_export_range_from_middle_and_gap(show, folder, source, tmp_path):
    out = render.export(show, tmp_path / "a.mkv", "mic2", start=9.5, end=80)
    assert packets(out)[0] == packets(folder / "A.mp4")[200]
    assert_synced(out, source, first=8.0)
    out = render.export(show, tmp_path / "b.mkv", "mic2", start=40, end=60)  # 从空档中间开始
    times = frame_times(out)
    assert abs(times[0]) < 0.0015
    assert min(abs(t - 5) for t in times) < 0.0015
    assert abs(error_ms(stereo(out), source, 6, 46)) <= 1


@pytest.mark.parametrize("ext", ["mkv", "ts"])
def test_other_containers(folder, source, tmp_path, ext):
    videos = []
    for name in "ABC":
        videos.append(tmp_path / f"{name}.{ext}")
        subprocess.run(["ffmpeg", "-v", "error", "-i", str(folder / f"{name}.mp4"), "-c", "copy",
                        str(videos[-1])], check=True)
    p = project.create(tmp_path / "p.toml", videos, [folder / "2.wav"])
    assert_synced(render.export(p, tmp_path / "o.mkv", attach=["original"]), source)
    assert_synced(render.export(p, tmp_path / "o2.mp4", start=9.5), source, first=8.0)


HEVC = ["-c:v", "libx265", "-x265-params", "log-level=none", "-pix_fmt", "yuv420p10le"]
X264 = ["-c:v", "libx264", "-profile:v", "high", "-refs", "4", "-pix_fmt", "yuv420p"]


@pytest.mark.parametrize("codec, source_ext, ext", [
    ([*HEVC, "-tag:v", "hvc1"], "mov", "mov"), ([*HEVC, "-tag:v", "hvc1"], "mp4", "mkv"),
    (HEVC, "mkv", "mkv"), (HEVC, "mkv", "mp4"), (HEVC, "ts", "mkv"), (HEVC, "ts", "mp4"),
    (X264, "mp4", "mov"), (X264, "mkv", "mkv"),
    (["-c:v", "prores_ks"], "mov", "mov"),
    (["-c:v", "mjpeg", "-pix_fmt", "yuvj420p"], "mov", "mov"),
])
def test_other_codecs(folder, source, tmp_path, codec, source_ext, ext):
    """空档画面与原片编码参数不同，也必须逐帧解码正确。"""
    videos = []
    for name in "AB":
        videos.append(tmp_path / f"{name}.{source_ext}")
        subprocess.run(["ffmpeg", "-v", "error", "-i", str(folder / f"{name}.mp4"), *codec,
                        "-c:a", "aac" if source_ext == "ts" else "pcm_s16le", str(videos[-1])], check=True)
    p = project.create(tmp_path / "p.toml", videos, [folder / "2.wav"])
    p.gaps["default"] = str(folder / "poster.png")
    out = render.export(p, tmp_path / f"o.{ext}")

    def frames(path):
        result = subprocess.run(
            ["ffmpeg", "-v", "error", "-i", str(path), "-map", "0:V:0", "-f", "framemd5", "-"],
            check=True, capture_output=True, text=True)
        assert not result.stderr
        return [x.split(",")[5].strip() for x in result.stdout.splitlines() if x[0] != "#"]
    got, a, b = frames(out), frames(videos[0]), frames(videos[1])
    assert got[: len(a)] == a and got[-len(b):] == b and len(got) > len(a) + len(b)
    assert center_and_corner(out, 35) == ("red", "black")
    assert_synced(out, source)


def center_and_corner(path, time):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", str(time), "-i", str(path), "-frames:v",
                          "1", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"],
                         check=True, capture_output=True).stdout
    image = np.frombuffer(raw, np.uint8).reshape(120, 160, 3).astype(int)
    name = lambda c: ("red" if c[0] > 180 and max(c[1:]) < 70 else
                      "black" if max(c) < 40 else str(c))
    return name(image[60, 80]), name(image[60, 3])


def test_starting_late_does_not_read_from_the_beginning(show, tmp_path):
    """真实视频有几十 GB，从后面开始时必须直接跳过去。"""
    entries = [(c.zero, c.file.resolve()) for c in show.segments]
    listing = tmp_path / "list.ffconcat"
    listing.write_text(render._concat_list(entries, show.end))
    log = subprocess.run(["ffmpeg", "-v", "verbose", "-ss", "90", "-f", "concat", "-safe", "0", "-i", str(listing),
                          "-map", "0:V:0", "-c", "copy", "-f", "null", "-"], capture_output=True, text=True).stderr
    read = int(re.search(r"Input stream #0:0 \(video\): (\d+) packets read", log)[1])
    assert 100 < read < 250  # 从头读会超过 1700


def test_gap_picture_and_black(show, folder, tmp_path):
    assert center_and_corner(render.export(show, tmp_path / "a.mkv"), 35) == ("black", "black")
    assert cli.main(["gap", str(show.path), "1", "--image", str(folder / "poster.png")]) == 0
    p = project.load(show.path)
    # 图片 1:1、画面 4:3：等比缩放后左右补黑
    assert center_and_corner(render.export(p, tmp_path / "b.mkv"), 35) == ("red", "black")
    assert cli.main(["gap", str(show.path), "--black"]) == 0
    assert project.load(show.path).gap_picture(1) is None


def test_level_is_shared_by_all_files(show, tmp_path):
    levels.adjust(show, "mic1", gain="auto", balance="auto")
    level = show.levels["mic1"]
    before = render.export(show, tmp_path / "x.mkv", overwrite=True)
    show.levels["mic1"] = project.Level()
    plain = render.export(show, tmp_path / "y.mkv")
    a, b = stereo(before), stereo(plain)
    # 1a 段与 1b 段的左右增益完全一致
    for begin in (10, 65):
        part = slice(begin * SR, (begin + 5) * SR)
        for channel, gain in enumerate(levels.channel_gains(level)):
            assert np.allclose(a[part, channel], b[part, channel] * gain, atol=1e-5)
    peaks, difference, _ = levels.summary(show, "mic1")
    assert abs(difference + level.left - level.right) < 0.01
    assert abs(levels.db((peaks * levels.channel_gains(level)).max()) + 1) < 0.01


def test_manual_level_and_persistence(show):
    path = str(show.path)
    assert cli.main(["level", path, "mic2", "--gain", "-6", "--left", "-1.5"]) == 0
    level = project.load(path).levels["mic2"]
    assert (level.gain, level.left, level.right, level.auto) == (-6, -1.5, 0, [])
    assert cli.main(["level", path, "mic2", "--gain", "0", "--balance", "off"]) == 0
    assert project.load(path).levels["mic2"] == project.Level()


def test_clipping_is_reported_and_repaired(show, source, tmp_path):
    _, _, times = levels.summary(show, "mic1")
    assert times and min(times) > 59.99  # 只有 1b 削顶
    assert not levels.summary(show, "original")[2]
    clipped = render.export(show, tmp_path / "a.mkv", start=76, end=90)
    levels.adjust(show, "mic1", gain="auto", declip=True)
    fixed = render.export(show, tmp_path / "b.mkv", start=76, end=90)

    def error_at_clipped(path):
        """只看被削掉的采样点：与真实波形相差多少（相对值）。"""
        x = stereo(path)[SR:9 * SR, 0].astype(float)
        begin = round((ORIGIN + 75 + 1 - frame_times(path)[0]) * SR)
        y = source[begin:begin + len(x)]
        lost, intact = abs(y * 3) > 1.02, abs(y * 3) < 0.9
        assert lost.sum() > 100
        scale = (x[intact] @ y[intact]) / (y[intact] @ y[intact])
        return np.sqrt(((x - scale * y)[lost] ** 2).mean()) / scale
    before, after = error_at_clipped(clipped), error_at_clipped(fixed)
    print(f"削顶处误差 {before:.4f} → {after:.4f}")
    assert after < before * 0.9  # 类噪声素材最难推算，实测约降低两成
    assert abs(stereo(fixed)).max() <= 10 ** (-0.9 / 20)


def test_float_overload_survives_lowering(show, source, tmp_path):
    assert levels.db(levels.summary(show, "mic2")[0].max()) > 0
    levels.adjust(show, "mic2", gain="auto")
    out = render.export(show, tmp_path / "o.mkv", "mic2")
    x = stereo(out)[:20 * SR, 0]
    assert np.corrcoef(x, source[ORIGIN * SR:][: len(x)])[0, 1] > 0.95
    top = abs(x) > abs(x).max() * 0.999  # 没有被削平的峰顶
    assert not (top[2:] & top[1:-1] & top[:-2]).any()
    assert abs(x).max() <= 10 ** (-0.9 / 20)


def test_mix_does_not_clip(show, source, tmp_path):
    out = render.export(show, tmp_path / "o.mkv", "mix", ["mic1"], {"mic1": 0, "mic2": -3})
    assert abs(stereo(out)).max() < 1
    assert_synced(out, source)


def test_recording_gap_is_silent_or_filled(show, source, tmp_path):
    # mic1 在 55~60 秒没有录音
    quiet = stereo(render.export(show, tmp_path / "a.mkv"))
    assert not quiet[round(55.1 * SR):round(59.9 * SR)].any()
    filled = stereo(render.export(show, tmp_path / "b.mkv", fill=True))
    assert abs(error_ms(filled, source, 56, 56)) <= 1


def test_preview_matches_export(show, tmp_path, monkeypatch):
    kept = tmp_path / "preview.mkv"
    real = subprocess.run

    def fake(cmd, *args, **kwargs):
        if cmd[0] == "ffplay":
            kept.write_bytes(open(cmd[-1], "rb").read())
            return None
        return real(cmd, *args, **kwargs)
    monkeypatch.setattr(render.subprocess, "run", fake)
    render.preview(show, at=48, duration=10)
    part = stereo(kept)
    whole = stereo(render.export(show, tmp_path / "o.mkv"))
    begin = round((47 - frame_times(kept)[0]) * SR)  # 48 秒退到 47 秒的关键帧
    best = min(abs(whole[begin + s:begin + s + len(part)] - part).max() for s in range(-48, 49))
    assert best < 1e-4
    assert len(ffmpeg.probe(kept).audio) == 3


def test_wave(show):
    lines = wave.draw(show, "mic1", 0, 95, 80)
    assert len(lines) == 8 and all(len(line) <= 82 for line in lines)
    marks = lines[6][2:]
    assert "|" in marks and "!" in marks
    assert "!" not in marks[: int(60 / 95 * 80) - 1]
    silent = {line[2 + int(57 / 95 * 80)] for line in lines[:6]}
    assert silent <= {"⠀", "⠶"}


def test_mic_only_inside_gap_is_placed_by_other_mic(folder, source, tmp_path):
    wavfile.write(tmp_path / "gap.wav", SR,
                  (source[(ORIGIN + 31) * SR:(ORIGIN + 44) * SR] * 30000).astype(np.int16))
    p = project.create(tmp_path / "p.toml", [folder / "A.mp4", folder / "B.mp4"],
                       [folder / "2.wav"], [tmp_path / "gap.wav"])
    assert abs(p.mic2[0].position - 31) < 0.002


def test_unmatched_file_needs_manual_position(folder, tmp_path):
    wavfile.write(tmp_path / "other.wav", SR, (music(40, 99) * 30000).astype(np.int16))
    p = project.create(tmp_path / "p.toml", [folder / "A.mp4"], [folder / "1a.wav"],
                       [tmp_path / "other.wav"])
    assert p.mic2[0].position is None
    p = project.load(p.path)
    with pytest.raises(BootlegError, match="other.wav"):
        render.export(p, tmp_path / "o.mkv")
    p.path.write_text(p.path.read_text().replace("# position = 0.0  #", "position = 3.0  #"))
    assert project.load(p.path).mic2[0].position == 3


def test_mismatched_video_accepted_and_overlapping_rejected(show, folder, tmp_path):
    show.video[2].position = 20.0
    with pytest.raises(BootlegError, match="重叠"):
        show.check()
    small = tmp_path / "small.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(folder / "B.mp4"), "-vf", "scale=80:60",
                    str(small)], check=True)
    show.video[2] = project.Clip(small, 45.0)
    show.check()  # 规格不同不再拒绝，导出时转换
    assert show.converted == [show.video[2]]


def test_cli_show_wave_export(show, tmp_path, capsys):
    path = str(show.path)
    assert cli.main(["show", path]) == 0
    text = capsys.readouterr().out
    assert "空档 1（15.0 秒）" in text and "爆音" in text
    assert cli.main(["wave", path, "--track", "mic1", "--start", "10", "--end", "20"]) == 0
    out = tmp_path / "o.mkv"
    assert cli.main(["export", path, "--audio", "mix", "--mix", "mic1=0", "mic2=-3",
                     "-o", str(out), "--dry-run"]) == 0
    assert not out.exists()
    assert cli.main(["export", path, "--audio", "mic1", "--attach", "mic1", "-o", str(out)]) == 1


def test_late_audio_in_ts(folder, source, tmp_path):
    """MPEG-TS 里声音比画面晚开始时，位置不能算错。"""
    late = tmp_path / "late.ts"
    cam = str(folder / "A.mp4")
    subprocess.run(["ffmpeg", "-v", "error", "-i", cam, "-ss", "0.5", "-i", cam, "-map", "0:v",
                    "-map", "1:a", "-c:v", "copy", "-c:a", "aac", "-af", "asetpts=PTS+0.5/TB",
                    str(late)], check=True)
    media = ffmpeg.probe(late)
    assert ffmpeg.audio_start(media) > 0.3
    p = project.create(tmp_path / "p.toml", [late], [folder / "2.wav"])
    assert_synced(render.export(p, tmp_path / "o.mkv", attach=["original"]), source, 1)
    assert_synced(tmp_path / "o.mkv", source, 0)


def mic_project(tmp_path, *clips):
    """clips：(文件名, 开始, 时长, 采样率, 手动指定的机位或 None)。"""
    p = project.Project(tmp_path / "m.toml", [], [], [])
    for name, position, seconds, rate, manual in clips:
        wavfile.write(tmp_path / name, rate, np.zeros(int(seconds * rate), np.int16))
        clip = project.Clip(tmp_path / name, position, auto_mic=manual is None)
        (p.mic2 if manual == 2 else p.mic1).append(clip)
    messages = []
    project.assign(p, messages.append)
    return [[c.file.name for c in m] for m in (p.mic1, p.mic2)], messages


def test_mics_are_told_apart(tmp_path):
    mics = lambda *clips: mic_project(tmp_path, *clips)[0]
    # 重叠的分开；不重叠的 zoom3 按文件名归到 zoom
    assert mics(("zoom1.wav", 0, 30, 8000, None), ("tascam1.wav", 5, 40, 8000, None),
                ("zoom2.wav", 31, 30, 8000, None), ("zoom3.wav", 100, 10, 8000, None)) == [
        ["zoom1.wav", "zoom2.wav", "zoom3.wav"], ["tascam1.wav"]]
    assert mics(("zoom1.wav", 0, 30, 8000, None), ("tascam1.wav", 5, 20, 8000, None),
                ("tascam2.wav", 100, 10, 8000, None)) == [["zoom1.wav"], ["tascam1.wav", "tascam2.wav"]]
    # 首尾相接、略有重叠的自动分段仍是同一机位
    assert mics(("r1.wav", 0, 30, 8000, None), ("r2.wav", 29.8, 30, 8000, None)) == [["r1.wav", "r2.wav"], []]
    # 格式和名字都不同，才当作另一个机位
    assert mics(("开场.wav", 0, 9, 8000, None), ("安可.wav", 20, 9, 8000, None))[1] == []
    assert mics(("开场.wav", 0, 9, 8000, None), ("tascam.wav", 20, 9, 16000, None))[1] == ["tascam.wav"]
    # 手动指定的不动，其他的围绕它安排
    assert mics(("zoom1.wav", 0, 30, 8000, 2), ("tascam1.wav", 5, 40, 8000, None)) == [
        ["tascam1.wav"], ["zoom1.wav"]]


def test_describe(show, tmp_path):
    levels.measure_all(show)
    rows = dict(render.describe(show, tmp_path / "o.mkv", "mic1", ["original"]))
    assert rows["总长"] == "0:01:35" and rows["空档"].startswith("1 个，共 0:00:15")
    assert rows["无录音"] == "机位1 0:00:05，静音"
    assert "float 会保留" in dict(render.describe(show, tmp_path / "o.mkv", "mic2"))["峰值"]
    assert "会削顶" in dict(render.describe(show, tmp_path / "o.mkv", "mic2", sound={"codec": "flac"}))["峰值"]
    with pytest.raises(BootlegError, match="时间范围"):
        render.describe(show, tmp_path / "o.mkv", start=50, end=40)


def test_inverted_and_split_recording(folder, source, tmp_path):
    """录音机与相机极性相反，且中途自动分成首尾相接的两个文件。"""
    n = np.arange(100 * SR)
    whole = -np.interp((n / SR * (1 - 60e-6) + ORIGIN - 3) * SR, np.arange(len(source)), source)
    whole = (np.stack([whole, whole], 1) * 0.8).astype(np.float32)
    cut = 62 * SR + 12345
    wavfile.write(tmp_path / "r1.wav", SR, whole[:cut])
    wavfile.write(tmp_path / "r2.wav", SR, whole[cut:])
    p = project.create(tmp_path / "p.toml", [folder / "A.mp4", folder / "B.mp4", folder / "C.mp4"],
                       [tmp_path / "r2.wav", tmp_path / "r1.wav"])
    p = project.load(p.path)
    first, second = p.clips("mic1")
    assert abs(first.position + 3) < 0.0005  # 找到的是真正的峰，不是旁边的副峰
    assert first.inverted and second.inverted
    assert first.drift == second.drift and abs(first.drift * 1e6 + 60) < 3
    assert abs(first.to_timeline(first.media.duration) - second.position) < 3e-6
    # 接缝处与没有分段的录音完全一样
    joined = stereo(render.export(p, tmp_path / "o.mkv"))
    wavfile.write(tmp_path / "whole.wav", SR, whole)
    p.mic1 = [project.Clip(tmp_path / "whole.wav", first.position, first.drift)]
    single = stereo(render.export(p, tmp_path / "w.mkv"))
    seam = round(second.position * SR)
    part = slice(seam - 2000, seam + 2000)
    assert abs(joined[part] - single[part]).max() < 1e-3


def loudness(x):
    return np.sqrt((x.astype(float) ** 2).mean())


@pytest.fixture
def inverted_show(folder, source, tmp_path):
    """机位1 极性相反，中间断了 10 秒（15~25 秒）；机位2 正常。"""
    for name, a, b in (("x.wav", -3, 15), ("y.wav", 25, 60)):
        part = -source[(ORIGIN + a) * SR:(ORIGIN + b) * SR] * 0.5
        wavfile.write(tmp_path / name, SR, np.stack([part, part], 1).astype(np.float32))
    return project.create(tmp_path / "p.toml", [folder / "A.mp4", folder / "B.mp4"],
                          [tmp_path / "x.wav", tmp_path / "y.wav"], [folder / "2.wav"])


def test_mix_unifies_polarity(inverted_show, tmp_path):
    p = project.load(inverted_show.path)
    assert [c.inverted for c in p.mic1 + p.mic2 + p.video] == [True, True, False, False, False]
    mix = {"mic1": 0, "mic2": -12}
    good = stereo(render.export(p, tmp_path / "a.mkv", "mix", mix=mix))[SR:14 * SR]
    for clip in p.mic1:
        clip.inverted = False  # 不统一极性时会互相抵消
    bad = stereo(render.export(p, tmp_path / "b.mkv", "mix", mix=mix))[SR:14 * SR]
    assert loudness(good) > 2 * loudness(bad)


def test_fill_follows_recording_polarity(inverted_show, source, tmp_path):
    p = inverted_show
    plain = stereo(render.export(p, tmp_path / "a.mkv", "mic1"))
    filled = stereo(render.export(p, tmp_path / "b.mkv", "mic1", fill=True))
    same = lambda x, t: np.corrcoef(x[t * SR:(t + 3) * SR, 0], source[(ORIGIN + t) * SR:(ORIGIN + t + 3) * SR])[0, 1]
    assert same(plain, 5) < -0.95 and same(filled, 5) < -0.95  # 录音本身不动
    assert not plain[17 * SR:20 * SR].any()
    assert same(filled, 17) < -0.5  # 补进来的原声也翻过来


@pytest.mark.parametrize("line", ['audio = "mic9"', 'format = "avi"', 'attach = ["x"]', "start = 5", "mix = 3", "typo = 1"])
def test_bad_export_section_is_reported(show, tmp_path, line):
    path = tmp_path / "bad.toml"
    path.write_text(show.path.read_text() + f"\n[export]\n{line}\n")
    with pytest.raises(BootlegError, match="无法读取工程文件"):
        project.load(path)


def test_default_container(tmp_path):
    clip = project.Clip(tmp_path / "camera.mp4", 0)
    clip.media = ffmpeg.Media(clip.file, "mp4", 1, 0, [
        {"codec_type": "video", "disposition": {"attached_pic": 0}, "codec_name": "h264"}])
    p = project.Project(tmp_path / "show.toml", [clip], [], [])
    assert p.cut_only and p.default_output == tmp_path / "camera_cut.mov"
    clip.media.video["codec_name"] = "vp9"
    assert p.format == "mkv"
    p.export.video = {"codec": "h265"}
    assert p.cut_only and p.default_output.name == "camera_synced.mov"
    p.export.format = "mp4"
    p.export.video = {}
    assert p.extension == "mp4"
    p.export.sound = {"codec": "aac"}
    assert p.cut_only and p.default_output.name == "camera_synced.mp4"
    p.levels["original"].gain = 1
    assert not p.cut_only
    p.levels["original"] = project.Level()
    p.mic1.append(project.Clip(tmp_path / "mic.wav", 0))
    assert not p.cut_only
    p.mic1.clear()
    p.video2.append(project.Clip(tmp_path / "other.mp4"))
    assert not p.cut_only
    p.export = project.Export()
    assert p.extension == "mkv"  # 第二段还没定位


def test_audio_extensions(tmp_path):
    mic = project.Clip(tmp_path / "mic.wav", 0)
    mic.media = ffmpeg.Media(mic.file, "wav", 1, 0, [{"codec_type": "audio"}])
    p = project.Project(tmp_path / "show.toml", [], [mic], [])
    assert p.sound_only and p.default_output.name == "mic_synced.wav"
    assert p.video_format == "mov"
    p.export.video = {"codec": "h264", "software": True}
    for codec, ext in (("flac", "flac"), ("alac", "m4a"), ("aac", "m4a"), ("pcm", "wav")):
        p.export.sound = {"codec": codec, "rate": 44100}
        assert p.default_output.name == f"mic_synced.{ext}"
        p.follow_output(f"x.{ext.upper()}")
        assert p.export.sound == {"codec": codec, "rate": 44100}
        assert p.export.format == "wav" and "video" not in p.export_options()
    p.follow_output("x.flac")
    assert p.extension == "flac" and p.export.sound["codec"] == "flac"
    p.follow_output("x.m4a", {"kbps": 192})
    assert p.export.sound == {"codec": "aac", "kbps": 192}
    p.follow_output("x.wav")
    assert p.extension == "wav" and not p.export.sound
    p.follow_output("x.mov")
    assert not p.sound_only and p.export_options()["video"] == p.export.video


@pytest.mark.parametrize("fmt", ["mkv", "mov", "mp4", "wav"])
def test_export_compatibility(tmp_path, fmt):
    path = tmp_path / "show.toml"
    old = f'''[[video]]
file = "camera.mp4"
[export]
format = "{fmt}"
video = {{ codec = "h264", rate = 6.5, height = 720 }}
sound = {{}}
fast = false
'''
    p = project.load(path, old)
    assert p.format == fmt and not p.export.fast and p.export.sound == {}
    assert project.Video(**p.export.video) == project.Video("h264", 6.5, 720)
    assert project.load(path, p.text()).export == p.export
    aac = project.load(path, old.replace("sound = {}", "sound = { kbps = 192 }"))
    assert aac.extension == ("m4a" if fmt == "wav" else fmt)
    assert project.load(path, aac.text()).export.sound == {"kbps": 192}
    p.export.video.update(depth="422-10", half=True, software=True)
    p.export.sound = {"codec": "alac", "depth": 16, "rate": 44100}
    p.save()
    assert project.load(path).export == p.export


@pytest.mark.parametrize("line", ['video = { depth = "444-10" }', 'video = { half = 1 }',
                                  'video = { software = "yes" }', 'sound = { codec = "alac", depth = 32 }'])
def test_invalid_encoding(tmp_path, line):
    with pytest.raises(BootlegError):
        project.load(tmp_path / "show.toml", f'[[video]]\nfile = "a.mp4"\n[export]\n{line}')
