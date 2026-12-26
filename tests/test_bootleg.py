"""用合成素材做端到端验证：精度、无重编码、裁剪后仍同步。"""

import subprocess

import numpy as np
import pytest
from scipy.io import wavfile
from scipy.signal import butter, correlate, sosfilt, sosfiltfilt

from bootleg import align, cli, ffmpeg, pipeline, render
from bootleg.ffmpeg import BootlegError
from bootleg.project import Clip, Project

SR = 48000
LEAD = 7.3456  # 录音比视频早开始的秒数


def music(seconds, seed):
    n = int(seconds * SR)
    noise = np.random.default_rng(seed).standard_normal(n)
    x = sosfilt(butter(2, [150, 6000], "band", fs=SR, output="sos"), noise)
    return x / abs(x).max() * (0.3 + 0.7 * np.exp(-4 * ((np.arange(n) / SR) % 0.5)))


def camera_sound(source, seconds, lead, ppm=0.0):
    """机内音：从 source 的 lead 秒处开始，过载并叠加噪声，时钟相差 ppm。"""
    n = int(seconds * SR)
    pos = (np.arange(n) / SR * (1 - ppm * 1e-6) + lead) * SR
    x = np.interp(pos, np.arange(len(source)), source)
    x = np.tanh(4 * x) + np.random.default_rng(99).normal(0, 0.15, n)
    return x / abs(x).max()


def write_wav(path, x):
    wavfile.write(path, SR, (x * 32000).astype(np.int16))


def make_video(path, sound, codec=("-c:a", "aac", "-b:a", "192k")):
    wav = path.with_suffix(".cam.wav")
    write_wav(wav, sound)
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi",
         "-i", f"testsrc=s=160x120:r=25:d={len(sound) / SR}", "-i", str(wav),
         "-c:v", "libx264", "-preset", "ultrafast", "-bf", "2", "-g", "50",
         "-pix_fmt", "yuv420p", *codec, str(path)],
        check=True,
    )


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    d = tmp_path_factory.mktemp("media")
    source = music(60, 1)
    write_wav(d / "rec.wav", source)
    make_video(d / "cam.mp4", camera_sound(source, 40, LEAD))
    write_wav(d / "other.wav", music(60, 2))
    for ext in ("mkv", "ts"):
        subprocess.run(["ffmpeg", "-v", "error", "-i", str(d / "cam.mp4"), "-c", "copy",
                        str(d / f"cam.{ext}")], check=True)
    return d


def sound_packets(path, track=0):
    """每个声音包的内容哈希；复制过去的声音应当与原片一样。"""
    out = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-map", f"0:a:{track}", "-c", "copy",
                          "-bsf:a", "aac_adtstoasc",
                          "-f", "framemd5", "-"], check=True, capture_output=True, text=True).stdout
    return [line.split(",")[5].strip() for line in out.splitlines() if line[0] != "#"]


def between_tracks_ms(out, at):
    """原声与外部录音在成片 at 秒处相差多少。"""
    a, b = (decode(out, track).astype(float) for track in (1, 0))
    piece = b[round(at * SR):][: 4 * SR]
    return (correlate(a[round((at - 0.5) * SR):][: 5 * SR], piece, "valid").argmax() / SR - 0.5) * 1000


def packets(path):
    """每个视频包的内容哈希（统一转成 Annex B，排除容器差异）。"""
    out = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-map", "0:V:0", "-c", "copy",
         "-bsf:v", "h264_mp4toannexb,filter_units=remove_types=6-9", "-f", "framemd5", "-"],
        check=True, capture_output=True, text=True).stdout
    return [line.split(",")[5].strip() for line in out.splitlines() if line[0] != "#"]


def decode(path, track=0, rate=SR):
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-map", f"0:a:{track}",
         "-af", f"aresample={rate}:async=1:first_pts=0", "-ac", "1", "-f", "s16le", "-"],
        check=True, capture_output=True).stdout
    return np.frombuffer(raw, np.int16)


def sync_error_ms(out, rec, first_frame):
    """外部录音相对画面的误差：输出的第一帧（原视频第 first_frame 帧）应对应录音的已知位置。"""
    pts = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "V:0", "-show_entries", "packet=pts_time",
         "-read_intervals", "%+#1", "-of", "csv=p=0", str(out)],
        check=True, capture_output=True, text=True).stdout.strip(" ,\n")
    _, source = wavfile.read(rec)
    at_frame = decode(out)[round(float(pts) * SR):][: 5 * SR]
    position = correlate(source.astype(float), at_frame.astype(float), "valid").argmax() / SR
    return (position - (LEAD + first_frame / 25)) * 1000


@pytest.mark.parametrize("keep", [True, False])
@pytest.mark.parametrize("name", ["cam.mp4", "cam.mkv", "cam.ts"])
def test_sync_is_lossless_and_aligned(media, tmp_path, name, keep):
    out = tmp_path / "out.mkv"
    pipeline.sync(media / name, media / "rec.wav", out, keep_original=keep)
    assert packets(out) == packets(media / name)
    assert abs(sync_error_ms(out, media / "rec.wav", 0)) <= 1
    assert len(ffmpeg.probe(out).audio) == (2 if keep else 1)
    if keep:
        kept, original = sound_packets(out, 1), sound_packets(media / name)
        assert kept == original[-len(kept):] and len(original) - len(kept) <= 1  # 第一帧画面之前的那一包可以不要
        assert abs(between_tracks_ms(out, 5)) <= 1 and abs(between_tracks_ms(out, 30)) <= 1


@pytest.mark.parametrize("name", ["cam.mp4", "cam.mkv", "cam.ts"])
def test_sync_with_cut_stays_aligned(media, tmp_path, name):
    out = tmp_path / "out.mkv"
    pipeline.sync(media / name, media / "rec.wav", out, keep_original=True, start=9.5, end=30)
    source, result = packets(media / name), packets(out)
    # 25 fps、每 50 帧一个关键帧：9.5 秒退到第 200 帧（8 秒）
    assert result[0] == source[200]
    assert result == source[200 : 200 + len(result)]
    assert abs(len(result) / 25 - 22) < 0.2
    assert abs(sync_error_ms(out, media / "rec.wav", 200)) <= 1
    kept, original = sound_packets(out, 1), sound_packets(media / name)
    first = original.index(kept[0])
    assert kept == original[first:first + len(kept)] and abs(len(kept) * 1024 / SR - len(result) / 25) < 0.1
    assert abs(between_tracks_ms(out, 5)) <= 1.5 and abs(between_tracks_ms(out, 15)) <= 1.5  # mkv 的时间只精确到毫秒


@pytest.mark.parametrize("name", ["cam.mp4", "cam.mkv", "cam.ts"])
def test_cut(media, tmp_path, name):
    out = pipeline.cut(media / name, tmp_path / "out.mkv", start=9.5, end=20)
    result = packets(out)
    assert result == packets(media / name)[200 : 200 + len(result)]


def test_external_audio_is_bit_exact(media, tmp_path):
    out = pipeline.sync(media / "cam.mp4", media / "rec.wav", tmp_path / "o.mkv", offset_ms=-1000)
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(out), "-map", "0:a:0",
                          "-f", "s16le", "-"], check=True, capture_output=True).stdout
    _, source = wavfile.read(media / "rec.wav")
    for got in np.frombuffer(raw, np.int16).reshape(-1, 2).T:  # 单声道录音放到左右两边
        assert np.array_equal(got, source[SR : SR + len(got)])


def test_positive_offset_pads_silence(media, tmp_path):
    out = pipeline.sync(media / "cam.mp4", media / "rec.wav", tmp_path / "o.mp4", offset_ms=1500)
    assert ffmpeg.probe(out).audio[0]["codec_name"] == "pcm_s16le"
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(out), "-map", "0:a:0",
                          "-f", "s16le", "-"], check=True, capture_output=True).stdout
    _, source = wavfile.read(media / "rec.wav")
    pad = int(1.5 * SR)
    for got in np.frombuffer(raw, np.int16).reshape(-1, 2).T:
        assert not got[:pad].any()
        assert np.array_equal(got[pad : pad + SR], source[:SR])


def test_drift_corrected(tmp_path):
    source = music(330, 3)
    write_wav(tmp_path / "rec.wav", source)
    make_video(tmp_path / "cam.mp4", camera_sound(source, 300, LEAD, ppm=200))
    out = pipeline.sync(tmp_path / "cam.mp4", tmp_path / "rec.wav", tmp_path / "o.mkv",
                        keep_original=True)
    result = align.align(decode(out, 1, align.RATE), decode(out, 0, align.RATE))
    assert abs(result.offset_at(0)) < 0.001
    assert abs(result.offset_at(300)) < 0.001


def test_long_drift_accuracy():
    """2 小时、50 ppm 漂移。直接测算法，省去生成两小时视频。"""
    rate, seconds = align.RATE, 7200
    noise = np.random.default_rng(4).standard_normal((seconds + 60) * rate).astype(np.float32)
    source = sosfilt(butter(2, [150, 3000], "band", fs=rate, output="sos"), noise)
    pos = (np.arange(seconds * rate) / rate * (1 - 50e-6) + LEAD) * rate
    camera = np.interp(pos, np.arange(len(source)), source)
    to16 = lambda x: (x / abs(x).max() * 30000).astype(np.int16)
    result = align.align(to16(camera), to16(source))
    assert result.confidence == "高"
    assert abs(result.offset_at(0) + LEAD) < 0.005
    assert abs(result.offset_at(seconds) + LEAD - 50e-6 * seconds) < 0.005


def test_short_recording_in_long_video():
    """很短的录音落在长视频的任何位置都要找得到，极性相反也一样。"""
    rate = align.RATE
    video = (np.random.default_rng(5).normal(0, 0.2, 1500 * rate).clip(-1, 1) * 32000).astype(np.int16)
    for begin, sign in ((95, 1), (640, -1), (1460, -1)):  # 最后一段超出视频结尾
        part = video[begin * rate:(begin + 70) * rate]
        part = np.concatenate([part, np.zeros(70 * rate - len(part), np.int16)])
        noise = np.random.default_rng(begin).normal(0, 3000, len(part))
        result = align.align(video, (sign * 0.5 * part + noise).astype(np.int16))
        assert abs(result.offset - begin) < 0.0005 and result.confidence == "高"


def test_polarity_needs_all_bands():
    """只有中频反相（常见于两个位置的声场差异）不算极性相反。"""
    rate = align.RATE
    x = np.random.default_rng(8).normal(0, 4000, 120 * rate)
    middle = sosfiltfilt(butter(2, [150, 600], "band", fs=rate, output="sos"), x)
    whole = lambda y: np.asarray(y).clip(-32768, 32767).astype(np.int16)
    late = np.interp(np.arange(len(x)) - 4000.4, np.arange(len(x)), x)  # 非整数采样的偏移
    for audio, polarity in ((x, 1), (-x, -1), (late, 1), (-late, -1), (x - 4 * middle, 0)):
        assert align.align(whole(x), whole(audio)).polarity == polarity


def test_unrelated_audio_is_rejected(media, tmp_path):
    with pytest.raises(BootlegError, match="置信度过低"):
        pipeline.sync(media / "cam.mp4", media / "other.wav", tmp_path / "o.mkv")
    assert not (tmp_path / "o.mkv").exists()


def test_dry_run_and_overwrite(media, tmp_path, capsys):
    out = tmp_path / "o.mkv"
    args = ["sync", str(media / "cam.mp4"), str(media / "rec.wav"), "-o", str(out)]
    assert cli.main([*args, "--offset", "-100", "--dry-run"]) == 0
    assert "-c:v copy" in capsys.readouterr().out and not out.exists()
    out.write_text("keep")
    assert cli.main([*args, "--offset", "-100"]) == 1
    assert out.read_text() == "keep"


def test_float_recording(media, tmp_path, capsys):
    """float 录音超过 0 dB 的部分默认完整保留；也可以自己选格式。"""
    _, source = wavfile.read(media / "rec.wav")
    loud = source / 32768 * 4
    wavfile.write(tmp_path / "loud.wav", SR, loud.astype(np.float32))
    top = abs(loud[round(LEAD * SR):][:40 * SR]).max()  # 只算视频拍到的部分
    args = ["sync", str(media / "cam.mp4"), str(tmp_path / "loud.wav"), "-y"]
    for name, extra, codec, peak in (("a.mkv", [], "pcm_f32le", top), ("a.mp4", [], "pcm_f32le", top),
                                     ("b.mkv", ["--audio-codec", "lossless"], "flac", 1),
                                     ("c.mov", ["--audio-depth", "24"], "pcm_s24le", 1),
                                     ("d.mp4", ["--audio-codec", "aac"], "aac", None)):
        capsys.readouterr()
        assert cli.main([*args, "-o", str(tmp_path / name), *extra]) == 0
        assert ("会削顶" in capsys.readouterr().out) == (codec != "pcm_f32le")
        assert ffmpeg.probe(tmp_path / name).audio[0]["codec_name"] == codec
        assert abs(sync_error_ms(tmp_path / name, media / "rec.wav", 0)) <= 1
        raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(tmp_path / name), "-map", "0:a:0", "-f", "f32le", "-"],
                             check=True, capture_output=True).stdout
        assert peak is None or abs(abs(np.frombuffer(raw, np.float32)).max() - peak) < 0.01
    assert cli.main([*args, "-o", str(tmp_path / "e.mkv"), "--audio-depth", "24", "--audio-codec", "aac"]) == 1


def test_when_the_original_is_copied(media, tmp_path):
    """选了 AAC、16/24 bit PCM，调过电平，或视频不止一段时，附带的原声不能直接复制。"""
    p = Project(tmp_path / "p.toml", [Clip(media / "cam.mp4", 0.0)], [Clip(media / "rec.wav", 0.0)], [])
    out = tmp_path / "o.mkv"

    def second(**options):
        text = dict(render.describe(p, out, attach=["original"], end=8, **options))["音轨"]
        render.export(p, out, attach=["original"], end=8, overwrite=True, log=lambda text: None, **options)
        codec = ffmpeg.probe(out).audio[1]["codec_name"]
        assert ("原样复制" in text) == (codec == "aac")
        return codec

    assert second() == "aac"
    assert second(sound={"codec": "pcm", "depth": 32}) == "aac"
    assert second(video={"codec": "h264"}) == "aac"  # 画面重新编码时，声音照样复制
    assert second(sound={"codec": "pcm", "depth": 24}) == "pcm_s24le"
    p.levels["original"].gain = -3
    assert second() == "flac"
    p.levels["original"].gain = 0.0
    p.video.append(Clip(media / "cam.mkv", 45.0))
    assert second() == "flac"


def test_same_as_a_project(media, tmp_path):
    """sync 与建工程再导出，得到同样的画面和声音。"""
    a = pipeline.sync(media / "cam.mp4", media / "rec.wav", tmp_path / "a.mkv", start=9.5, end=30)
    toml = str(tmp_path / "p.toml")
    assert cli.main(["new", toml, str(media / "cam.mp4"), str(media / "rec.wav")]) == 0
    assert cli.main(["export", toml, "-o", str(tmp_path / "b.mkv"), "--start", "9.5", "--end", "30"]) == 0
    assert packets(a) == packets(tmp_path / "b.mkv") and np.array_equal(decode(a), decode(tmp_path / "b.mkv"))


def test_range_errors(media, tmp_path):
    args = media / "cam.mp4", media / "rec.wav", tmp_path / "o.mkv"
    with pytest.raises(BootlegError, match="时间范围无效"):
        pipeline.sync(*args, offset_ms=0, start=50)
    with pytest.raises(BootlegError, match="没有重叠"):
        pipeline.sync(*args, offset_ms=35000, end=20)
    assert list(tmp_path.iterdir()) == []


def test_container_checks():
    from pathlib import Path
    ffmpeg.check_container(Path("a.mkv"), "prores", ["pcm_s24le"])
    with pytest.raises(BootlegError):
        ffmpeg.check_container(Path("a.mp4"), "prores", [])
    with pytest.raises(BootlegError):
        ffmpeg.check_container(Path("a.webm"), "h264", [])


def test_parse_time():
    assert cli.parse_time("01:02:03.5") == 3723.5
    assert cli.parse_time("90") == 90
    with pytest.raises(Exception):
        cli.parse_time("1:x")


@pytest.mark.parametrize("ppm", [-80, -5.127, -0.7, 0.3, 5.127, 23.4])
def test_small_drift_is_corrected_precisely(ppm):
    """漂移很小时也不能过头：两小时累计误差要小于 4 毫秒。"""
    a, b = ffmpeg._speed_ratio(1 + ppm * 1e-6)
    assert abs(a / b - (1 + ppm * 1e-6)) * 7200 < 0.004


def test_long_recording_keeps_time(tmp_path):
    """真的让 ffmpeg 变速半小时，结尾的位置仍然准确。"""
    rate, seconds, ppm = 48000, 1800, 5.127
    x = np.zeros(rate * seconds, np.int16)
    at = rate * (seconds - 10)
    x[at:at + 48] = 20000
    write_wav(tmp_path / "long.wav", x / 32768)
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(tmp_path / "long.wav"), "-af",
                          ffmpeg.audio_filter(rate, seconds, 1 + ppm * 1e-6), "-f", "f32le", "-ac", "1", "-"],
                         check=True, capture_output=True).stdout
    got = np.abs(np.frombuffer(raw, np.float32)).argmax()
    assert abs(got - (at + 24) / (1 + ppm * 1e-6)) < 48  # 1 毫秒
